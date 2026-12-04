"""
sera_db/gatekeeper.py
---------------------
Lean Sync G (docv2/Blueprint/sync-lean-g0-gatekeeper-design.md): inside the main app, writes to
master.db / rawPayload.db go through ONE writer thread per database, each owning one long-lived
connection, instead of every caller opening a fresh SQLCipher connection and fighting the others
for the write lock.

API (per database name, "master" | "raw"):
  * ``write(name, fn)``  -> ``fn(conn)`` runs on the writer thread inside BEGIN IMMEDIATE ... COMMIT;
    the caller blocks and gets the return value, or the job's exception re-raised in its own
    thread (so "write, then read" still sees its own data).
  * ``run(name, fn)``    -> like write, but ``fn`` manages its own transactions (the sealer and
    sync apply commit in batches). The connection is in autocommit mode between them.
  * ``post(name, fn, key=None)`` -> queue a ``run`` job without waiting and return it; the
    caller may wait on ``job.started`` / ``job.done`` as it likes (the after-commit seal waits up
    to 0.25 s for its seal to start, then for it to finish).
    A job with the same ``key`` still waiting in the queue is returned instead of a second one.

Rules:
  * Nesting: a job that calls write/run on its OWN database runs inline, on the same connection
    (inside the current transaction, for write). A master job may wait on the raw writer; a raw
    job may not wait on the master writer (master -> raw only, the order the sealer already
    uses), which rules out a cross-database deadlock.
  * Supervisor: when the writer thread dies (a job raised a BaseException that is not an
    Exception), the in-flight job fails with DatabaseError and the next job starts a new thread
    and connection; ``on_event("restarted", name, why)`` is called (also when a connection that
    could not roll back is replaced). After three restarts within five minutes the next death
    stops the writer: every job then fails with DatabaseError and
    ``on_event("stopped", ...)`` asks for a restart of Sera.

No PySide6 imports.
"""

from __future__ import annotations

import collections
import logging
import queue
import threading
import time
from typing import Callable, Optional

from sera_db.common import DatabaseError

_log = logging.getLogger(__name__)

MAX_RESTARTS = 3
RESTART_WINDOW_SECONDS = 300.0
NAMES = ("master", "raw")
ORDER = {"master": 0, "raw": 1}          # a job may wait only on a writer later in this order

_local = threading.local()               # .writing: the database name this thread writes for


class WriterStopped(DatabaseError):
    """The writer gave up after too many restarts: Sera must be restarted."""


class _Job:
    __slots__ = ("fn", "mode", "label", "key", "started", "done", "result", "error", "wait")

    def __init__(self, fn, mode, label, key=None, wait=True):
        self.fn, self.mode, self.label, self.key, self.wait = fn, mode, label, key, wait
        self.started = threading.Event()
        self.done = threading.Event()
        self.result = None
        self.error: Optional[BaseException] = None


class _Stop:
    pass


class Writer:
    """One database's writer thread and connection."""

    def __init__(self, name: str, open_fn: Callable[[], object],
                 on_event: Optional[Callable[[str, str, str], None]] = None,
                 on_post_error: Optional[Callable[[str, BaseException], None]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.name = name
        self.open_fn = open_fn
        self.on_event = on_event
        self.on_post_error = on_post_error
        self.clock = clock
        self._q: "queue.Queue" = queue.Queue()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._conn = None
        self._queued_keys: dict = {}
        self._restarts: collections.deque = collections.deque()
        self._started_once = False
        self._stopped_why: Optional[str] = None
        self._closing = False
        self.jobs_done = 0

    # ------------------------------------------------------------ caller side

    def _enqueue(self, job) -> None:
        """Puts ``job`` in the queue with a live thread to run it (started or restarted here).
        Holds the lock, as ``_die`` does, so no job lands in a queue whose thread is leaving."""
        with self._lock:
            if self._stopped_why is not None:
                raise WriterStopped(f"The {self.name} database writer stopped ({self._stopped_why}). "
                                    "Restart Sera.")
            if self._closing:
                raise DatabaseError(f"The {self.name} database writer is closed")
            self._q.put(job)
            self._start_locked()

    def _start_locked(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        if self._started_once:
            now = self.clock()
            while self._restarts and now - self._restarts[0] > RESTART_WINDOW_SECONDS:
                self._restarts.popleft()
            self._restarts.append(now)
            if len(self._restarts) > MAX_RESTARTS:
                self._stopped_why = f"{len(self._restarts) - 1} restarts in five minutes"
                self._fail_queued(WriterStopped(f"The {self.name} database writer stopped. Restart Sera."))
                self._emit("stopped", self._stopped_why)
                return
            self._emit("restarted", "the writer thread had stopped")
        self._started_once = True
        self._thread = threading.Thread(target=self._loop, name=f"sera-db-writer-{self.name}", daemon=True)
        self._thread.start()

    def on_writer_thread(self) -> bool:
        return self._thread is not None and threading.current_thread() is self._thread

    def submit(self, fn, mode: str = "write", label: str = ""):
        if self.on_writer_thread():
            # Nesting on the same database: inline, on this connection.
            return fn(self._conn) if mode == "run" or self._conn.in_transaction else self._in_tx(fn)
        holding = getattr(_local, "writing", None)
        if holding is not None and ORDER[holding] > ORDER[self.name]:
            raise RuntimeError(f"a {holding} write job may not wait on the {self.name} writer "
                               "(master -> raw order only)")
        job = _Job(fn, mode, label)
        self._enqueue(job)
        job.done.wait()
        if job.error is not None:
            raise job.error
        return job.result

    def post(self, fn, key=None, label: str = "") -> "_Job":
        """Queues a ``run`` job without waiting and returns it (``job.done`` is an Event). When a
        job with the same ``key`` is still waiting, that job is returned instead: it has not
        started, so it covers what the caller wanted done."""
        with self._lock:
            if key is not None:
                waiting = self._queued_keys.get(key)
                if waiting is not None:
                    return waiting
            job = _Job(fn, "run", label, key=key, wait=False)
            if key is not None:
                self._queued_keys[key] = job
        try:
            self._enqueue(job)
        except Exception:
            with self._lock:
                self._queued_keys.pop(key, None)
            raise
        return job

    def close(self, timeout: float = 5.0) -> None:
        with self._lock:
            self._closing = True
            thread = self._thread
        if thread is not None and thread.is_alive():
            self._q.put(_Stop())
            if not self.on_writer_thread():
                thread.join(timeout)

    @property
    def stopped(self) -> bool:
        return self._stopped_why is not None

    # ------------------------------------------------------------ writer side

    def _loop(self) -> None:
        _local.writing = self.name
        job = None
        try:
            while True:
                job = self._q.get()
                if isinstance(job, _Stop):
                    break
                if job.key is not None:
                    with self._lock:
                        if self._queued_keys.get(job.key) is job:
                            del self._queued_keys[job.key]
                if not self._run_job(job):
                    return                    # the thread dies; the next job restarts it
                job = None
        except BaseException as exc:          # a bug in the loop itself
            _log.error("%s writer thread died: %r", self.name, exc)
            self._die()
            if isinstance(job, _Job) and not job.done.is_set():
                self._finish(job, error=DatabaseError(f"The {self.name} database writer stopped: {exc!r}"))
            return
        self._drop_conn()                     # closed normally (close())

    def _die(self) -> None:
        """This thread is going: drop its connection and let the next job start a new thread
        (before the failed job is answered, so a caller that retries at once finds no thread)."""
        try:
            if self._conn is not None and self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
        except Exception:
            pass
        self._drop_conn()
        with self._lock:
            if self._thread is threading.current_thread():
                self._thread = None
                if not self._q.empty() and not self._closing:
                    self._start_locked()      # jobs already waiting get a new thread now

    def _run_job(self, job: _Job) -> bool:
        """Runs one job; False when the thread must die (a BaseException that is not an
        Exception: the job fails with DatabaseError and the supervisor starts a new thread)."""
        job.started.set()
        try:
            if self._conn is None:
                self._conn = self.open_fn()
            result = job.fn(self._conn) if job.mode == "run" else self._in_tx(job.fn)
        except Exception as exc:
            self._after_error()
            self._finish(job, error=exc)
            return True
        except BaseException as exc:
            _log.error("%s writer thread died: %r", self.name, exc)
            self._die()
            self._finish(job, error=DatabaseError(f"The {self.name} database writer stopped: {exc!r}"))
            return False
        self.jobs_done += 1
        self._finish(job, result=result)
        return True

    def _in_tx(self, fn):
        conn = self._conn
        conn.execute("BEGIN IMMEDIATE")
        try:
            result = fn(conn)
            conn.execute("COMMIT")
            return result
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def _after_error(self) -> None:
        """A job failed: leave no transaction open; a connection that cannot even roll back is
        replaced before the next job."""
        conn = self._conn
        if conn is None:
            return
        try:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            conn.execute("SELECT 1").fetchone()
        except Exception as exc:
            _log.warning("%s writer connection replaced after: %r", self.name, exc)
            self._drop_conn()
            self._emit("restarted", f"connection replaced ({exc})")

    def _finish(self, job: _Job, result=None, error=None) -> None:
        job.result, job.error = result, error
        job.done.set()
        if error is not None and not job.wait:
            cb = self.on_post_error
            if cb is not None:
                try:
                    cb(self.name, error)
                except Exception:
                    pass
            else:
                _log.warning("%s writer: queued job %s failed: %r", self.name, job.label, error)

    def _fail_queued(self, error) -> None:
        while True:
            try:
                job = self._q.get_nowait()
            except queue.Empty:
                return
            if isinstance(job, _Job):
                self._finish(job, error=error)

    def _drop_conn(self) -> None:
        conn, self._conn = self._conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def _emit(self, what: str, why: str) -> None:
        cb = self.on_event
        if cb is not None:
            try:
                cb(what, self.name, why)
            except Exception:
                pass


class Gatekeeper:
    """The writers of one SeraDatabase (threads start on first use)."""

    def __init__(self, openers: dict, on_event=None, on_post_error=None):
        self.writers = {name: Writer(name, opener, on_event, on_post_error) for name, opener in openers.items()}

    def write(self, name: str, fn, label: str = ""):
        return self.writers[name].submit(fn, "write", label)

    def run(self, name: str, fn, label: str = ""):
        return self.writers[name].submit(fn, "run", label)

    def post(self, name: str, fn, key=None, label: str = ""):
        return self.writers[name].post(fn, key=key, label=label)

    def on_writer_thread(self, name: Optional[str] = None) -> bool:
        if name is not None:
            return self.writers[name].on_writer_thread()
        return any(w.on_writer_thread() for w in self.writers.values())

    def close(self) -> None:
        for w in self.writers.values():
            w.close()
