"""
database.py
------------
All access to master.db goes through this module. The database is
encrypted at rest with SQLCipher (AES-256). The encryption key is
derived at runtime in security.py and passed in here.

Version 2.0: Removes hardcoded GST/ITR columns in favor of an EAV
schema driven by an admin-configurable Master Column List (MCL).
"""

from sera_db import payload_codec
import sqlcipher3.dbapi2 as sqlite3
import os
import time
import threading
from typing import Optional
from contextlib import contextmanager

# Re-exported: other modules import these from `database`.
from sera_db.common import DB_FILENAME, SKELETON_NAME_REGEX, DatabaseError  # noqa: F401
from sera_db.schema import SchemaMixin
from sera_db.settings import SettingsMixin
from sera_db.mcl_services import MclServicesMixin
from sera_db.clients import ClientsMixin
from sera_db.audit_backup import AuditBackupMixin
from sera_db.srpf import SrpfMixin
from sera_db.tracker_dump import TrackerDumpMixin
from sera_db.maintenance import MaintenanceMixin
from sera_db.sdis import SdisMixin
from sera_db.insights import InsightsMixin
from sera_db.node_settings import NodeSettingsMixin


# Rows changed through master.db in this process, per database file (every SeraDatabase instance
# on the same file shares it - sync_peer opens its own). Screens compare it to skip redrawing
# data that has not changed; it only ever goes up.
_WRITE_GENERATION: dict = {}
_WRITE_GENERATION_LOCK = threading.Lock()

# How long a connection waits for another writer (the capture worker, SGT's outbox, a
# sync sealer) before sqlite3 raises "database is locked". sqlite's own default is 5 s:
# on a slow office disk a WAL checkpoint or a notes save can hold the lock longer, and
# the capture outbox then retries the whole row for ~15 s. Explicit, so it is tunable
# and the same for both databases.
_SQLITE_TIMEOUT_SEC = 10.0

# Lean Sync G (docs/Blueprint/sync-lean-g0-gatekeeper-design.md): sealing and sync apply run on
# one writer thread per database (sera_db/gatekeeper.py), and the after-commit seal is queued
# there instead of running on the committing thread with a 0.25 s lock wait. False: as before.
LEAN_GATEKEEPER = True
AFTER_COMMIT_SEAL_WAIT = 0.25          # seconds the committing thread waits for its queued seal to start

# get_sync_metrics(): display-only counts, recounted in the background at most this often.
SYNC_METRICS_MAX_AGE_SEC = 300.0
_EMPTY_SYNC_METRICS = {
    "client_count": 0,
    "archived_count": 0,
    "log_count": 0,
    "tracker_count": 0,
    "timeline_count": 0,
    "latest_timestamp": "",
    "counted_at": 0.0,
}


class SeraDatabase(SchemaMixin, SettingsMixin, MclServicesMixin, ClientsMixin, AuditBackupMixin, SrpfMixin, TrackerDumpMixin, MaintenanceMixin, SdisMixin, InsightsMixin, NodeSettingsMixin):
    def __init__(self, db_path: str, hex_key: str, raw_db_path: str = None, defer_startup_maintenance: bool = False, key_mode: str = None):
        self.db_path = db_path
        self.hex_key = hex_key
        if key_mode:
            self.key_mode = key_mode
        else:
            db_dir = os.path.dirname(os.path.abspath(db_path))
            try:
                import sera_keys
                self.key_mode = "office" if sera_keys.load_office(db_dir) is not None else "legacy"
            except Exception:
                self.key_mode = "office" if os.path.exists(os.path.join(db_dir, "keys", "office.json")) else "legacy"

        if raw_db_path:
            self.raw_db_path = raw_db_path
        else:
            db_dir = os.path.dirname(os.path.abspath(db_path))
            self.raw_db_path = os.path.join(db_dir, "rawPayload.db")
        self.app_dir = os.path.dirname(os.path.abspath(db_path))

        self._local = threading.local()
        self._last_reresolve_ts = 0.0  # Debounce timestamp for re_resolve_all_tracker_dumps
        self._last_resequence_ts = 0.0  # Debounce timestamp for resequence_client_serial_numbers
        self._resequence_pending = False  # Track debounced pending resequence for clients
        self.raw_db_was_reset = None
        self._master_db_failed = False
        self._sync_mode = "off"  # read from _sync_meta in _init_schema
        self._seal_timer = None
        self._gate = None                      # Lean Sync G writers, started on first use
        self._gate_lock = threading.Lock()
        self._writer_event_callback = None
        try:
            from sera_sync import identity as sync_identity
            self._device_id = sync_identity.load_device_id_cheap(self.app_dir)
        except Exception:
            self._device_id = None
        try:
            self._init_schema()
        except Exception:
            self._master_db_failed = True
            raise
        self._init_raw_schema()
        self._migrate_tracker_dump_to_raw_payload_db()
        if not defer_startup_maintenance:
            self.run_startup_maintenance()

    def is_admin_pc(self, conn=None) -> bool:
        """True if this PC is the office admin PC, or True in legacy mode (blueprint §5 P3-6)."""
        from sera_sync import admin as sync_admin
        return sync_admin.is_admin_pc(self.app_dir, conn=conn, device_id=self._device_id)

    def get_token_letter(self, conn=None) -> Optional[str]:
        """Returns this PC's token letter (e.g. 'A', 'B') from its member record, or None in legacy mode."""
        from sera_sync import admin as sync_admin
        return sync_admin.get_token_letter(self.app_dir, conn=conn, device_id=self._device_id)

    def get_sync_device_id(self) -> Optional[str]:
        return self._device_id

    def set_sync_device_id(self, device_id: str):
        self._device_id = device_id
        from sera_sync import tables as sync_tables
        with self._connect() as conn:
            sync_tables.set_sync_device_id(conn, "master", device_id)
        with self._connect_raw() as conn:
            sync_tables.set_sync_device_id(conn, "raw", device_id)

    def _bump_sync_revision_if_configured(self):
        """No-op, kept for its many call sites. It used to drive the Rev Score / sync_revision
        mechanism (removed in P4-1 with the legacy v2 protocol) and then to clear the
        get_sync_metrics() cache after every write, which made the beacon recount every row of
        tracker_dump nearly every 5 s. The counts are display-only, so they now refresh on
        their own at most every SYNC_METRICS_MAX_AGE_SEC (sync CPU blueprint A1)."""
        return None

    @contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=_SQLITE_TIMEOUT_SEC)
        depth = self._enter_connection()
        try:
            conn.execute(f"PRAGMA key = \"x'{self.hex_key}'\";")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA journal_size_limit = 8388608;")   # cap the write log at 8 MB (Lean Sync Q5)
            conn.execute("PRAGMA synchronous = NORMAL;")
            conn.execute("PRAGMA cache_size = -8000;")        # 8MB RAM page cache
            conn.execute("PRAGMA temp_store = MEMORY;")        # In-memory temporary tables & sorts
            conn.execute("PRAGMA mmap_size = 33554432;")       # 32MB memory-mapped reads
            yield conn
            conn.commit()
            if conn.total_changes:
                self._note_write()
                if not getattr(getattr(self, "_local", None), "bookkeeping", False):
                    self._note_content_write()
                self._mark_seal_needed("master")
        except sqlite3.IntegrityError as e:
            conn.rollback()
            raise e
        except sqlite3.OperationalError as e:
            conn.rollback()
            raise e
        except sqlite3.DatabaseError as e:
            conn.rollback()
            raise DatabaseError(
                "Could not open the database. This almost always means "
                "the master password was typed incorrectly."
            ) from e
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            self._leave_connection()
        if depth == 0:
            self._seal_after_commit()

    def _generation_key(self) -> str:
        return os.path.normcase(os.path.abspath(self.db_path))

    def _note_write(self) -> None:
        key = self._generation_key()
        with _WRITE_GENERATION_LOCK:
            _WRITE_GENERATION[key] = _WRITE_GENERATION.get(key, 0) + 1

    def data_generation(self) -> int:
        """Goes up after every committed change to master.db made in this process. Equal
        numbers = nothing written in between (another program writing the file is not seen -
        callers cap how long they trust it)."""
        return _WRITE_GENERATION.get(self._generation_key(), 0)

    def _note_content_write(self) -> None:
        key = self._generation_key() + "|content"
        with _WRITE_GENERATION_LOCK:
            _WRITE_GENERATION[key] = _WRITE_GENERATION.get(key, 0) + 1

    def content_generation(self) -> int:
        """Like data_generation(), but bookkeeping writes (the audit log, activity breadcrumbs;
        see _bookkeeping_writes) do not move it - for caches of data those writes never change."""
        return _WRITE_GENERATION.get(self._generation_key() + "|content", 0)

    @contextmanager
    def _bookkeeping_writes(self):
        """Commits made on this thread inside the block move data_generation() only."""
        local = self._local
        prev = getattr(local, "bookkeeping", False)
        local.bookkeeping = True
        try:
            yield
        finally:
            local.bookkeeping = prev

    def _raw_generation_key(self) -> str:
        return os.path.normcase(os.path.abspath(self.raw_db_path))

    def _note_raw_write(self) -> None:
        key = self._raw_generation_key()
        with _WRITE_GENERATION_LOCK:
            _WRITE_GENERATION[key] = _WRITE_GENERATION.get(key, 0) + 1

    def raw_generation(self) -> int:
        """Goes up after every committed change to rawPayload.db made in this process. Equal
        numbers = nothing written in between (another program writing the file is not seen -
        callers cap how long they trust it)."""
        return _WRITE_GENERATION.get(self._raw_generation_key(), 0)

    @contextmanager
    def _connect_raw(self):
        """Dedicated connection for rawPayload.db."""
        conn = sqlite3.connect(self.raw_db_path, timeout=_SQLITE_TIMEOUT_SEC)
        depth = self._enter_connection()
        try:
            conn.execute(f"PRAGMA key = \"x'{self.hex_key}'\";")
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA journal_size_limit = 8388608;")   # cap the write log at 8 MB (Lean Sync Q5)
            conn.execute("PRAGMA synchronous = NORMAL;")
            conn.execute("PRAGMA cache_size = -4000;")        # 4MB RAM page cache
            conn.execute("PRAGMA temp_store = MEMORY;")
            payload_codec.register(conn)                      # sera_payload() (Lean Sync P2)
            yield conn
            conn.commit()
            if conn.total_changes:
                self._note_raw_write()
                self._mark_seal_needed("raw")
        except sqlite3.IntegrityError as e:
            conn.rollback()
            raise e
        except sqlite3.OperationalError as e:
            conn.rollback()
            raise e
        except sqlite3.DatabaseError as e:
            conn.rollback()
            raise DatabaseError("Could not open rawPayload.db with provided key.") from e
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
            self._leave_connection()
        if depth == 0:
            self._seal_after_commit()

    # ─── Sera Sync v3 change capture (P3-3) ───────────────────────────────────
    # The capture triggers fill _sync_pending; the sealer (sync_capture.seal) turns it into
    # _sync_changes. It runs when the outermost _connect/_connect_raw of a thread has committed
    # a change (an inner seal would wait on the outer connection's write lock), and every 5 s
    # from SealTimer for writes made by other processes. Only in sync mode shadow/live.

    def _enter_connection(self) -> int:
        depth = getattr(self._local, "conn_depth", 0)
        self._local.conn_depth = depth + 1
        return depth

    def _leave_connection(self) -> None:
        self._local.conn_depth = max(0, getattr(self._local, "conn_depth", 1) - 1)

    def _mark_seal_needed(self, which: str) -> None:
        if getattr(self, "_sync_mode", "off") in ("shadow", "live"):
            dirty = getattr(self._local, "seal_dirty", None)
            if dirty is None:
                dirty = self._local.seal_dirty = set()
            dirty.add(which)

    # ─── Lean Sync G: the database writers ────────────────────────────────────

    def _gatekeeper(self):
        """The writers (sera_db/gatekeeper.py), or None with LEAN_GATEKEEPER off."""
        if not LEAN_GATEKEEPER:
            return None
        gate = self._gate
        if gate is None:
            with self._gate_lock:
                if self._gate is None:
                    self._gate = self._make_gatekeeper()
                gate = self._gate
        return gate

    def _make_gatekeeper(self):
        """The writers hold only a weak reference to this object, and a finalizer closes them
        when it is dropped without close(): no writer thread or open file outlives its database
        object (a restart that swaps the files, a short-lived SeraDatabase)."""
        import weakref
        from sera_db import gatekeeper
        ref = weakref.ref(self)

        def opener(which):
            def open_():
                db = ref()
                if db is None:
                    raise DatabaseError("the database was closed")
                return db._open_writer_conn(which)
            return open_

        def on_event(*args):
            db = ref()
            if db is not None:
                db._on_writer_event(*args)

        def on_post_error(*args):
            db = ref()
            if db is not None:
                db._on_writer_post_error(*args)

        gate = gatekeeper.Gatekeeper({"master": opener("master"), "raw": opener("raw")},
                                     on_event=on_event, on_post_error=on_post_error)
        self._gate_finalizer = weakref.finalize(self, gate.close)
        return gate

    def _open_writer_conn(self, which: str):
        """A writer's long-lived connection: autocommit (jobs run their own transactions),
        foreign keys on, a 2 MB page cache."""
        from sera_sync import capture as sync_capture
        path = self.db_path if which == "master" else self.raw_db_path
        conn = sync_capture._open(path, self.hex_key, _SQLITE_TIMEOUT_SEC)
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA cache_size = -2000;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        if which == "raw":
            payload_codec.register(conn)
        return conn

    def set_writer_event_callback(self, fn) -> None:
        """``fn(what, which, why)``: a writer ``"restarted"`` or ``"stopped"`` (then Sera must be
        restarted). Runs on the thread that noticed; must be quick."""
        self._writer_event_callback = fn

    def _on_writer_event(self, what: str, which: str, why: str) -> None:
        print(f"[database] {which} writer {what}: {why}")
        cb = self._writer_event_callback
        if cb is not None:
            try:
                cb(what, which, why)
            except Exception:
                pass

    def _on_writer_post_error(self, which: str, error: BaseException) -> None:
        # A queued after-commit seal failed: the committed write is safe; the watcher retries.
        print(f"[database] Sync seal after commit deferred ({which}): {error}")
        self.wake_seal_watch()

    def _seal_after_commit(self) -> None:
        dirty = getattr(self._local, "seal_dirty", None)
        if not dirty:
            return
        which = [w for w in ("master", "raw") if w in dirty]
        dirty.clear()
        gate = self._gatekeeper()
        if gate is not None:
            # Queued on the writer (a seal already waiting in the queue covers this write too).
            # As before, the committing thread (often the UI) waits up to AFTER_COMMIT_SEAL_WAIT
            # for the seal to get going (it used to be the lock wait), then for the seal to
            # finish, so a write returns sealed. A writer busy for longer keeps the seal queued:
            # it is not lost, it runs next.
            deadline = time.monotonic() + AFTER_COMMIT_SEAL_WAIT
            for w in which:
                try:
                    job = gate.post(w, lambda conn, w=w: self._timed_seal_job(w, conn), key=("seal", w),
                                    label=f"seal {w}")
                except Exception as e:
                    print(f"[database] Sync seal after commit deferred: {e}")
                    self.wake_seal_watch()
                    continue
                if not gate.on_writer_thread() and job.started.wait(max(0.0, deadline - time.monotonic())):
                    job.done.wait()
            return
        t0 = time.perf_counter()
        try:
            self.seal_pending(which, timeout=0.25)
        except Exception as e:
            # Never break the caller's committed write; the timer seal retries.
            print(f"[database] Sync seal after commit deferred: {e}")
            self.wake_seal_watch()
        finally:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            cb = getattr(self, "_seal_timing_callback", None)
            if cb is not None:
                try:
                    cb(elapsed_ms)
                except Exception:
                    pass

    def set_seal_timing_callback(self, fn) -> None:
        """``fn(duration_ms)`` is called after an after-commit seal completes on the committing thread (P3-8a)."""
        self._seal_timing_callback = fn

    def get_sync_mode(self) -> str:
        return getattr(self, "_sync_mode", "off")

    def set_sync_mode(self, mode: str) -> None:
        """Writes _sync_meta.mode ('off' | 'shadow' | 'live') in both databases."""
        if mode not in ("off", "shadow", "live"):
            raise ValueError(f"unknown sync mode {mode!r}")
        if mode != "off":
            # Without a device id the sealer can't number changes, and pending rows would pile up.
            for opener in (self._connect, self._connect_raw):
                with opener() as conn:
                    row = conn.execute("SELECT value FROM _sync_meta WHERE key = 'device_id'").fetchone()
                if not (row and row[0]):
                    raise ValueError(f"sync mode {mode!r} needs this PC's device id (pair it first)")
        for opener in (self._connect, self._connect_raw):
            with opener() as conn:
                conn.execute(
                    "INSERT INTO _sync_meta(key, value) VALUES ('mode', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (mode,))
        self._sync_mode = mode

    def _admin_signer(self):
        """The office admin private key if this PC holds it, else None (P3-3 admin_lww sealing)."""
        try:
            from sera_sync import admin as sync_admin
            return sync_admin.load_admin_key(os.path.dirname(os.path.abspath(self.db_path)))
        except Exception:
            return None

    def seal_pending(self, which=("master", "raw"), timeout: float = 5.0) -> dict:
        """Seals pending captured changes of master.db and/or rawPayload.db (master first, so
        a tracker row's client is sealed before it). Returns {"master"|"raw": SealResult}.
        With the Lean Sync G writers each seal runs on that database's writer (``timeout`` then
        does not apply: the writer's connection waits up to _SQLITE_TIMEOUT_SEC for other
        processes)."""
        if self.get_sync_mode() not in ("shadow", "live"):
            return {}
        gate = self._gatekeeper()
        results = {}
        for w in ("master", "raw"):
            if w in which:
                if gate is not None:
                    results[w] = gate.run(w, lambda conn, w=w: self._seal_one(w, timeout, conn), label=f"seal {w}")
                else:
                    results[w] = self._seal_one(w, timeout)
        self._notify_seal_listener(results)
        return results

    def _seal_one(self, which: str, timeout: float, conn=None):
        from sera_sync import capture as sync_capture
        seq_state = sync_capture.seq_state_path(self.db_path)
        if which == "master":
            return sync_capture.seal(self.db_path, self.hex_key, "master", get_signer=self._admin_signer,
                                     timeout=timeout, seq_state=seq_state, conn=conn)
        return sync_capture.seal(self.raw_db_path, self.hex_key, "raw", master_path=self.db_path,
                                 get_signer=self._admin_signer, timeout=timeout, seq_state=seq_state,
                                 conn=conn)

    def _timed_seal_job(self, which: str, conn) -> None:
        """The queued after-commit seal (writer thread): seal, tell the listener, report timing."""
        if self.get_sync_mode() not in ("shadow", "live"):
            return
        t0 = time.perf_counter()
        try:
            result = self._seal_one(which, _SQLITE_TIMEOUT_SEC, conn)
        finally:
            cb = getattr(self, "_seal_timing_callback", None)
            if cb is not None:
                try:
                    cb((time.perf_counter() - t0) * 1000.0)
                except Exception:
                    pass
        self._notify_seal_listener({which: result})

    def _notify_seal_listener(self, results: dict) -> None:
        listener = getattr(self, "_seal_listener", None)
        if listener is not None and any(r.changes for r in results.values()):
            try:
                listener(results)
            except Exception as e:
                print(f"[database] Sync seal listener failed: {e}")

    def set_seal_listener(self, fn) -> None:
        """``fn(results)`` is called after a seal that produced changes (P3-5: the sync engine
        pokes the other PCs). Runs on the sealing thread; must be quick. None removes it."""
        self._seal_listener = fn

    def _office_admin_pubkey(self):
        try:
            import sera_keys
            office = sera_keys.load_office(os.path.dirname(os.path.abspath(self.db_path)))
            return office.admin_pubkey if office else None
        except Exception:
            return None

    def apply_changes(self, which: str, changes, admin_pubkey: str = None, now_ms: int = None,
                      retry_parked: bool = True):
        """Applies remote changes to master.db ("master") or rawPayload.db ("raw") in one
        transaction (sync_apply.apply_batch, P3-4). After master.db it finishes any
        rawPayload.db re-pointing left by a client/service merge and retries rawPayload.db's
        parked changes (their client may just have arrived). Returns sync_apply.ApplyResult.

        ``retry_parked=False`` (sync CPU blueprint C5) applies the batch only: parked changes are
        not retried and re-pointing runs only when this batch queued a job. The caller then runs
        ``retry_parked_changes()`` once, e.g. at the end of a sync session."""
        from sera_sync import apply as sync_apply
        from sera_sync import capture as sync_capture
        if which not in ("master", "raw"):
            raise ValueError(f"unknown database {which!r}")
        if admin_pubkey is None:
            admin_pubkey = self._office_admin_pubkey()
        kw = dict(admin_pubkey=admin_pubkey, get_signer=self._admin_signer,
                  seq_state=sync_capture.seq_state_path(self.db_path), now_ms=now_ms)
        if which == "master":
            result = self._apply_on_writer("master", changes, retry_parked=retry_parked, **kw)
            if result.applied or result.unparked or result.merges:
                self._note_write()
            if retry_parked or result.raw_repoints:
                self._run_raw_repoints()
            if retry_parked:
                raw = self._apply_on_writer("raw", [], retry_parked=True, **kw)
                result.tables |= raw.tables
                result.unparked += raw.unparked

            # Blueprint §5 P3-6: resequence on admin PC after an applied batch that inserted clients,
            # debounced to at most once per 10 minutes.
            inserted_clients = any(c.get("op") == "upsert" for c in changes if isinstance(c, dict) and c.get("tbl") == "clients") if isinstance(changes, list) else False
            if (inserted_clients or self._resequence_pending) and self._is_office_mode():
                from sera_sync import admin as sync_admin
                if sync_admin.has_admin_key(self.app_dir) and self.is_admin_pc():
                    now_ts = time.time()
                    if now_ts - self._last_resequence_ts >= 600.0:
                        self._last_resequence_ts = now_ts
                        self._resequence_pending = False
                        try:
                            self.resequence_client_serial_numbers()
                        except Exception as e:
                            print(f"[-] Debounced serial resequence skipped: {e}")
                    elif inserted_clients:
                        self._resequence_pending = True

            return result
        if retry_parked:
            self._run_raw_repoints()
        return self._apply_on_writer("raw", changes, retry_parked=retry_parked, **kw)

    def _apply_on_writer(self, which: str, changes, **kw):
        """sync_apply.apply_batch on that database's writer (Lean Sync G), or on a private
        connection with LEAN_GATEKEEPER off. A raw batch reads master.db through its own
        read-only connection, as before."""
        from sera_sync import apply as sync_apply
        path = self.db_path if which == "master" else self.raw_db_path
        if which == "raw":
            kw["master_path"] = self.db_path
        gate = self._gatekeeper()
        if gate is None:
            return sync_apply.apply_batch(path, self.hex_key, which, changes, **kw)
        return gate.run(which, lambda conn: sync_apply.apply_batch(path, self.hex_key, which, changes,
                                                                   conn=conn, **kw), label=f"apply {which}")

    def _run_raw_repoints(self) -> int:
        """sync_apply.run_raw_repoints, each step on its database's writer (Lean Sync G):
        read the jobs (master), re-point (raw), mark them done (master) -- never nested."""
        from sera_sync import apply as sync_apply
        gate = self._gatekeeper()
        if gate is None:
            return sync_apply.run_raw_repoints(self.db_path, self.raw_db_path, self.hex_key)
        jobs = gate.run("master", sync_apply.repoint_jobs, label="repoint jobs")
        if not jobs:
            return 0
        gate.run("raw", lambda conn: sync_apply.repoint_raw(conn, jobs), label="repoint raw")
        gate.run("master", lambda conn: sync_apply.repoint_done(conn, jobs), label="repoint done")
        return len(jobs)

    def retry_parked_changes(self, admin_pubkey: str = None, now_ms: int = None):
        """Retries the parked changes of both DB files and finishes any rawPayload.db
        re-pointing (sync CPU blueprint C5): what ``apply_changes`` does after every batch,
        run once after a sync session that applied batches with ``retry_parked=False``.
        Returns a sync_apply.ApplyResult (``unparked``, ``tables``)."""
        from sera_sync import apply as sync_apply
        from sera_sync import capture as sync_capture
        if admin_pubkey is None:
            admin_pubkey = self._office_admin_pubkey()
        kw = dict(admin_pubkey=admin_pubkey, get_signer=self._admin_signer,
                  seq_state=sync_capture.seq_state_path(self.db_path), now_ms=now_ms)
        result = self._apply_on_writer("master", [], retry_parked=True, **kw)
        if result.unparked or result.merges:
            self._note_write()
        self._run_raw_repoints()
        raw = self._apply_on_writer("raw", [], retry_parked=True, **kw)
        result.tables |= raw.tables
        result.unparked += raw.unparked
        result.emitted += raw.emitted
        return result

    def start_seal_timer(self, interval: float = None) -> None:
        """Seals writes by DOM_Parser/SDC_Parser and other processes. Idempotent. Lean Sync Q3:
        a data_version watcher on kept-open connections (seals only when another connection left
        pending changes); with sync_capture.LEAN_EVENT_SEAL off, a plain seal every 5 s."""
        if self._seal_timer is not None:
            return
        from sera_sync import capture as sync_capture
        if sync_capture.LEAN_EVENT_SEAL:
            self._seal_timer = sync_capture.DataVersionWatcher(
                {"master": self.db_path, "raw": self.raw_db_path}, self.hex_key,
                lambda which: self.seal_pending(which), interval or sync_capture.WATCH_SECONDS)
        else:
            self._seal_timer = sync_capture.SealTimer(
                self.seal_pending, interval or sync_capture.SEAL_TIMER_SECONDS)
        self._seal_timer.start()

    def wake_seal_watch(self) -> None:
        """Asks the seal watcher to look now (e.g. another process said it wrote)."""
        timer = self._seal_timer
        if timer is not None and hasattr(timer, "wake"):
            timer.wake()

    def stop_seal_timer(self) -> None:
        timer, self._seal_timer = self._seal_timer, None
        if timer is not None:
            timer.stop()

    def close(self):
        gate, self._gate = self._gate, None
        if gate is not None:
            finalizer = getattr(self, "_gate_finalizer", None)
            if finalizer is not None:
                finalizer()                    # gate.close(), once
            else:
                gate.close()

    def flush_writes(self) -> None:
        """Waits until the writers have run every job queued before this call (the queued
        after-commit seals, for one). No-op with LEAN_GATEKEEPER off."""
        gate = self._gate
        if gate is None:
            return
        for name in ("master", "raw"):
            if not gate.on_writer_thread(name):
                gate.run(name, lambda conn: None, label="flush")

    def _is_office_mode(self) -> bool:
        return getattr(self, "key_mode", "legacy") == "office"

    def get_sync_metrics(self, wait: bool = False) -> dict:
        """
        Returns database structural metrics used by the Sera Sync beacon and panel:
        - client_count: Total active non-deleted client records
        - archived_count: Total archived client records
        - log_count: Total SSAL audit log entries
        - tracker_count: Total tracker dump captures in rawPayload.db
        - timeline_count: Total SDC session timelines in rawPayload.db
        - latest_timestamp: ISO timestamp of most recent audit log / capture entry
        - counted_at: time.time() when these counts were taken (0.0 = not counted yet)

        The counts are display-only (the "Data Counts" column), so this never counts on the
        caller's thread: it returns the last result at once and, when that is older than
        SYNC_METRICS_MAX_AGE_SEC, starts one background recount (sync CPU blueprint A1). Before
        the first count finishes it returns zeros. ``wait=True`` counts now, on this thread.
        """
        import threading
        import time
        if wait:
            return self._count_sync_metrics()
        cached = getattr(self, "_sync_metrics_cache", None)
        ts = getattr(self, "_sync_metrics_cache_ts", 0.0)
        if cached is None or time.time() - ts >= SYNC_METRICS_MAX_AGE_SEC:
            lock = self.__dict__.setdefault("_sync_metrics_lock", threading.Lock())
            with lock:
                start = not getattr(self, "_sync_metrics_refreshing", False)
                if start:
                    self._sync_metrics_refreshing = True
            if start:
                def _refresh():
                    try:
                        self._count_sync_metrics()
                    finally:
                        self._sync_metrics_refreshing = False
                threading.Thread(target=_refresh, name="sera-sync-metrics", daemon=True).start()
        if cached is None:
            return dict(_EMPTY_SYNC_METRICS)
        return cached

    def _count_sync_metrics(self) -> dict:
        """Counts the get_sync_metrics() values now and caches them. Slow on a large rawPayload.db."""
        import time
        now = time.time()
        try:
            with self._connect() as conn:
                cur = conn.execute("SELECT COUNT(*) FROM clients WHERE is_archived = 0")
                client_count = cur.fetchone()[0]

                cur = conn.execute("SELECT COUNT(*) FROM clients WHERE is_archived = 1")
                archived_count = cur.fetchone()[0]

                cur = conn.execute("SELECT COUNT(*), MAX(ts) FROM audit_log")
                row = cur.fetchone()
                log_count = row[0] if row and row[0] else 0
                latest_ts = row[1] if row and row[1] else ""

            tracker_count = 0
            timeline_count = 0
            latest_dump_ts = ""
            try:
                with self._connect_raw() as r_conn:
                    from core.dataset_key import NOT_CARRIER_SQL     # SDIS carrier rows are not captures
                    cur = r_conn.execute("SELECT COUNT(*), MAX(created_at) FROM tracker_dump WHERE " + NOT_CARRIER_SQL)
                    r_row = cur.fetchone()
                    tracker_count = r_row[0] if r_row and r_row[0] else 0
                    latest_dump_ts = r_row[1] if r_row and r_row[1] else ""

                    cur = r_conn.execute("SELECT COUNT(*), MAX(last_updated) FROM sdc_session_timelines")
                    t_row = cur.fetchone()
                    timeline_count = t_row[0] if t_row and t_row[0] else 0
            except Exception:
                pass

            if latest_dump_ts and latest_dump_ts > latest_ts:
                latest_ts = latest_dump_ts

            res = {
                "client_count": client_count,
                "archived_count": archived_count,
                "log_count": log_count,
                "tracker_count": tracker_count,
                "timeline_count": timeline_count,
                "latest_timestamp": latest_ts,
                "counted_at": now,
            }
            self._sync_metrics_cache = res
            self._sync_metrics_cache_ts = now
            return res
        except Exception as e:
            print(f"[database] get_sync_metrics failed: {e}")
            # Wait a full period before trying again instead of retrying on every beacon.
            if getattr(self, "_sync_metrics_cache", None) is None:
                self._sync_metrics_cache = dict(_EMPTY_SYNC_METRICS)
            self._sync_metrics_cache_ts = now
            return dict(_EMPTY_SYNC_METRICS)

    def make_snapshot(self, dest_path: str) -> str:
        """Creates a consistent snapshot of this database at dest_path using sqlcipher_export."""
        return make_snapshot(self, dest_path)

    # ---------------- Sync Conflict Detection ----------------

    def get_sync_conflicts(self) -> list[str]:
        """Scans the database directory for unresolved sync conflict files:
        both legacy Syncthing markers (master.db.sync-conflict-*) for any
        machine mid-migration, and the built-in LAN sync's own markers
        (master.db.conflict-*) written by sera_sync/peer.py when two machines
        genuinely diverge. Does NOT flag master.db.pre-sync-* or
        master.db.pre-restore-* files, since those are routine safety
        copies made on every clean sync/restore, not conflict evidence."""
        db_dir = os.path.dirname(self.db_path)
        if not os.path.exists(db_dir):
            return []
        conflicts = []
        for filename in os.listdir(db_dir):
            if "sync-conflict" in filename or ".conflict-" in filename:
                conflicts.append(os.path.join(db_dir, filename))
        return sorted(conflicts)





def make_snapshot(db, dest_path: str) -> str:
    """
    Creates a consistent snapshot of the database at dest_path using sqlcipher_export('snap').
    Copies PRAGMA user_version to the snapshot.
    Escapes dest_path (single quotes doubled).
    """
    if hasattr(db, "db_path") and hasattr(db, "hex_key"):
        db_path = db.db_path
        hex_key = db.hex_key
    elif isinstance(db, (list, tuple)) and len(db) >= 2:
        db_path, hex_key = db[0], db[1]
    else:
        raise ValueError("db must be a SeraDatabase instance or (db_path, hex_key) tuple")

    dest_path = os.path.abspath(str(dest_path))
    dest_dir = os.path.dirname(dest_path)
    if dest_dir:
        os.makedirs(dest_dir, exist_ok=True)
    if os.path.exists(dest_path):
        raise FileExistsError(f"Snapshot destination already exists: {dest_path}")

    conn = sqlite3.connect(db_path)
    try:
        conn.execute(f"PRAGMA key = \"x'{hex_key}'\";")
        uv_res = conn.execute("PRAGMA user_version;").fetchone()
        user_version = int(uv_res[0]) if uv_res and uv_res[0] is not None else 0

        escaped_dest = dest_path.replace("'", "''")
        conn.execute(f"ATTACH DATABASE '{escaped_dest}' AS snap KEY \"x'{hex_key}'\";")
        try:
            conn.execute("SELECT sqlcipher_export('snap');")
            conn.execute(f"PRAGMA snap.user_version = {user_version};")
        finally:
            try:
                conn.execute("DETACH DATABASE snap;")
            except Exception:
                pass
    finally:
        conn.close()

    return dest_path


