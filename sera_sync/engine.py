"""
sera_sync/engine.py
--------------
Sera Sync v3 session protocol and scheduler (blueprint §5, WP P3-5).

A session runs over a mutual-TLS ``sync_transport.Session`` (P2-3). Frames (``"t"``):

  hello   {proto, schema_version, device_id, office_tag, vectors: {stream: max_seq},
           members_rev, addresses: [...], mode, accepts}
  bye     {reason, ...}              reason: done | schema | proto | office | identity | busy |
                                             bad_batch | apply_failed | protocol
  members {records: [...]}           signed member / office_admin records (P2-2)
  changes {stream: "master"|"raw", items: [...]}   at most 500 changes / about 256 KB
  ack     {vectors}                  after each applied batch
  done    {}                         end of one side's changes
  need_snapshot {streams: [...]}     peer is below our compaction floor (P4-4)
  digest_request {}                  shadow-mode replica convergence check (P3-7a)
  digest_reply   {vectors, digest} | {busy: true}

Order: both HELLO (initiator first) -> MEMBERS both ways if ``members_rev`` differs -> the
initiator's CHANGES batches (each waits for an ACK), DONE -> the responder's, DONE -> BYE both
ways with the final vectors. The peer's final vectors go to ``_sync_peer_vectors`` and the
address that worked to ``_local_addresses`` (P2-5).

What is sent: ``_sync_changes`` rows (own and forwarded) with ``origin_seq`` above the peer's
vector for that stream, ordered by ``(hlc, origin, origin_seq)``, ``data`` as stored. Only streams
where this PC holds more than the peer's vector are read (``held_tops``, sync CPU blueprint D1),
each with a range read on ``(origin, origin_seq)``, merged in HLC order (D2). Each batch
is applied in one transaction (P3-4 ``apply_batch``) together with the vector update, so an
interrupted session resumes from the vectors at the next round. The sender walks a cursor
instead of re-reading the peer's vector after each ACK, so a change the receiver can't take
(e.g. a forged admin change it rejects) is sent once per session, not forever. The vectors in
each ACK only narrow what is still to send: a change the peer got from another PC meanwhile is
not sent again (sync CPU blueprint C1).

The receiver drops changes at or below its own vector before opening a transaction (C2), waits
and retries a batch that hit a locked database up to ``LOCK_RETRIES`` times in the same session
instead of failing it (C3), and retries parked changes once per session, after the last batch,
instead of after every batch (C5).

Remote changes are applied only in mode ``live``. In ``shadow`` they go to ``shadow_apply``
(P3-7 provides it); without one this PC doesn't accept changes (HELLO ``accepts: false``) and
peers don't send any. In mode ``off`` sessions still exchange HELLO and membership records.

Scheduler: every 20 s +- 5 s each reachable member, one at a time; a UDP poke after a local seal
(``{"magic":"sera-sync-v3","office":tag,"dev":id,"poke":true}``) makes the member sync with this
PC within 1 s (debounced 1 s). At most one session per peer and 3 in total, both directions.
When both PCs dial each other at once, the one with the smaller device id keeps its session.

Compaction (P4-4, ``sync_compaction``): in mode live, ``compact()`` runs after a scheduler round
at most every ``COMPACTION_INTERVAL_SECONDS``. A peer whose vector for a stream is below our floor
gets ``need_snapshot`` and no changes. The PC told so has sent its own changes in the same
session; if the peer's final vectors show they arrived, it downloads a snapshot from that peer on
a background thread and stages it (``sync_compaction.download_catch_up``); the event
``catch_up_staged`` asks for a restart, and the snapshot is installed at the next start-up.

A stream whose vector can't advance (this PC holds later changes of it, but not the next one,
for ``STALL_SECONDS``) is reported by ``stalled_streams()`` and an ``on_event("stalled", ...)``,
and nothing is skipped (owner decision 2026-09-25).

Peer digest exchange (P3-7a, blueprint §7 "must be done before P3-9"): both HELLOs carry
``digest: true``. When both this PC and the peer are in mode ``shadow`` (from HELLO's ``mode``)
and both advertised ``digest: true``, the session **initiator** may send ``digest_request`` right
before its final BYE, at most once per peer every ``DIGEST_MIN_INTERVAL_SECONDS``. The responder
answers any ``digest_request`` it sees while waiting for the initiator's final BYE (so only the
initiator decides whether to run it each session; since initiator alternates across rounds, both
sides eventually get to run their own check -- a deliberate simplification over a fully symmetric
double-request, avoiding a second layer of per-session negotiation). Each side computes its own
replica's ``{origin: max_seq}`` vectors and digest in one read transaction
(``sync_shadow.replica_snapshot``), off the session thread with a bounded wait so a slow
computation replies ``busy`` instead of blocking the session past its timeouts. The requester
compares the reply's vectors to its own (read the same way, after receiving the reply): only
when they match exactly does it trust the digest comparison (``sync_shadow.convergence_check``)
and log OK/MISMATCH; a mismatch in the vectors themselves (either a race between the two reads, or
this round simply not leaving both PCs fully caught up with each other) is logged as "skipped:
vectors differ", never as a digest mismatch. A malformed reply, or a replica read that didn't
finish in time, is also logged as "skipped" with its own reason -- never silently dropped. At
most one ``digest_request`` is answered (computed) per session; a peer sending more gets an
immediate ``busy`` for each extra one. All logged to ``logs/sync_shadow.log`` (peer name,
OK/MISMATCH/skipped, seconds since this PC's last own local seal -- not bumped by applying a
remote batch), never change contents (§0 rule 12).

No PySide6 (§0 rule 7). Never logs change contents.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import socket
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Optional

from sera_sync import transport as sync_transport
from sera_sync.transport import Session, TransportError

_log = logging.getLogger("sera.sync.engine")

PROTO = 3
SYNC_INTERVAL_SECONDS = 20.0
SYNC_JITTER_SECONDS = 5.0
POKE_DEBOUNCE_SECONDS = 1.0
POKE_MIN_GAP_SECONDS = 0.2
POKE_PORT = 49156                 # the beacon port (P2-5); DiscoveryService passes pokes on
POKE_MAGIC = "sera-sync-v3"
MAX_POKE_BYTES = 512
MAX_BATCH_CHANGES = 500
MAX_BATCH_BYTES = 256 * 1024      # Lean Sync Q4: row data per frame, and in memory across all streams
MIN_REFILL_BYTES = 16 * 1024      # least a stream reads ahead per refill (a row bigger than this still goes)
MAX_RECEIVED_BATCH = 1000         # accepted from a peer (a sender sends at most 500)
MAX_TOTAL_SESSIONS = 3
MAX_VECTOR_ENTRIES = 10000
MAX_MEMBER_RECORDS = 5000
MAX_GOSSIP_ENTRIES = 500
ACK_WAIT_SECONDS = 120.0          # applying a batch can take a while
RESPONDER_WAIT_SECONDS = 5.0      # tie-break wait for our own outgoing session to the same peer
BAD_BATCH_BACKOFF_SECONDS = 300.0
STALL_SECONDS = 600.0
MAX_ADDRESSES_PER_ROUND = 3
ONLINE_SECONDS = 60.0
DIGEST_MIN_INTERVAL_SECONDS = 600.0     # at most once per peer every 10 minutes (P3-7a)
DIGEST_COMPUTE_TIMEOUT = 5.0            # a slower replica read replies "busy" instead of blocking
UNREACHABLE_BACKOFF_MAX_SECONDS = 600.0  # an unreachable PC is dialled 40 s, 80 s, ... up to 10 min apart (A4)
ACTIVITY_LOG_SECONDS = 300.0             # one "sync activity" line in sync.log this often (Part E)
# Sync only when something changed (sync CPU blueprint Part B).
FINGERPRINT_REFRESH_SECONDS = 5.0        # the scheduler re-reads this PC's fingerprint this often (B1)
# Lean Sync Q3: the fingerprint is recomputed when something changed it (a local seal, a session
# that moved data) and otherwise only this often, as a safety check. LEAN_EVENT_FINGERPRINT = False
# restores the 5 s refresh.
LEAN_EVENT_FINGERPRINT = True
FINGERPRINT_SAFETY_SECONDS = 60.0
FINGERPRINT_BEACON_MAX_AGE_SECONDS = 30.0  # a peer's fingerprint counts only from a beacon this fresh (B2)
SAFETY_NET_SECONDS = 300.0               # a full session with every PC at least this often, matching or not (B4)
LOCK_RETRIES = 3                         # a batch that hit a locked database is retried this often (C3)
LOCK_RETRY_DELAY_SECONDS = (1.0, 2.0)    # ... this far apart (uniform)

DBS = ("master", "raw")
_STREAM_SUFFIX = {"master": ":m", "raw": ":r"}

F_HELLO, F_BYE, F_MEMBERS, F_CHANGES, F_ACK, F_DONE, F_NEED_SNAPSHOT = (
    "hello", "bye", "members", "changes", "ack", "done", "need_snapshot")
F_DIGEST_REQUEST, F_DIGEST_REPLY = "digest_request", "digest_reply"

_CHANGE_COLS = ("origin", "origin_seq", "hlc", "tbl", "row_key", "op", "data", "sig")


class SessionAborted(Exception):
    """The session ended early: we or the peer sent ``bye`` with ``reason``."""

    def __init__(self, reason: str, detail: str = "", by_peer: bool = False):
        super().__init__("%s%s" % (reason, (": " + detail) if detail else ""))
        self.reason = reason
        self.by_peer = by_peer


@dataclass
class SessionResult:
    device_id: str
    initiator: bool
    sent: int = 0                 # changes sent
    received: int = 0             # changes received
    applied: int = 0              # of those, applied (not already here)
    emitted: int = 0              # merge decisions this PC added while applying
    members_exchanged: bool = False    # member lists differed, so both sides sent theirs
    members_changed: bool = False      # this PC stored a new member / office_admin record
    need_snapshot: list = field(default_factory=list)   # streams the peer said we're behind on
    tables: set = field(default_factory=set)
    peer_vectors: dict = field(default_factory=dict)
    error: Optional[str] = None   # None = completed; else the bye reason / transport error
    parked_retry_due: bool = False     # batches applied without retrying parked changes (C5)

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def moved(self) -> int:
        return self.sent + self.received


def stream_db(stream: str) -> Optional[str]:
    """"master" for ``<device>:m``, "raw" for ``<device>:r``, else None."""
    if isinstance(stream, str):
        for which, suffix in _STREAM_SUFFIX.items():
            if stream.endswith(suffix):
                return which
    return None


def make_poke(office_tag: str, device_id: str) -> bytes:
    return json.dumps({"magic": POKE_MAGIC, "office": office_tag, "dev": device_id, "poke": True},
                      separators=(",", ":")).encode("utf-8")


def parse_poke(data) -> Optional[dict]:
    """``{"office", "dev"}`` of a well-formed poke datagram, else None (not a poke / malformed)."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MAX_POKE_BYTES:
        return None
    try:
        obj = json.loads(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(obj, dict) or obj.get("magic") != POKE_MAGIC or obj.get("poke") is not True:
        return None
    office, dev = obj.get("office"), obj.get("dev")
    if not (isinstance(office, str) and len(office) == 16 and _is_hex(office)):
        return None
    if not (isinstance(dev, str) and len(dev) == 32 and _is_hex(dev)):
        return None
    return {"office": office, "dev": dev}


def _is_hex(text: str) -> bool:
    return all(c in "0123456789abcdef" for c in text)


def _valid_vectors(obj) -> Optional[dict]:
    if not isinstance(obj, dict) or len(obj) > MAX_VECTOR_ENTRIES:
        return None
    out = {}
    for k, v in obj.items():
        if not isinstance(k, str) or not k or len(k) > 128:
            return None
        if isinstance(v, bool) or not isinstance(v, int) or v < 0:
            return None
        out[k] = v
    return out


def _small_int(value):
    """``value`` if it is a plain int of sane size (for versions a peer reports), else None."""
    if isinstance(value, int) and not isinstance(value, bool) and -10**9 < value < 10**9:
        return value
    return None


class _SendCursor:
    """Where ``_next_batch`` is in each stream the peer is behind on (D2): the highest
    ``origin_seq`` read so far, rows read but not sent yet, and the streams read to the end."""

    def __init__(self, start: dict):
        self.read_to = dict(start)                  # origin -> highest origin_seq read (or the peer's)
        self.buf = {o: deque() for o in start}      # origin -> rows read, not sent, in origin_seq order
        self.ended = set()                          # origins with nothing left above read_to

    def narrow(self, theirs: dict) -> None:
        """The peer now has up to ``theirs`` (an ACK, C1): never send it those again."""
        for origin in self.read_to:
            have = theirs.get(origin, 0)
            if have > self.read_to[origin]:
                self.read_to[origin] = have
            if self.buf[origin] and self.buf[origin][0]["origin_seq"] <= have:
                self.buf[origin] = deque(r for r in self.buf[origin] if r["origin_seq"] > have)

    def streams(self) -> list:
        return [o for o in self.read_to if self.buf[o] or o not in self.ended]

    def to_refill(self) -> list:
        return [o for o in self.read_to if not self.buf[o] and o not in self.ended]

    def fill(self, origin: str, rows: list, limit: int, complete: Optional[bool] = None) -> None:
        """``complete``: the read reached the end of the stream (default: fewer rows than ``limit``).
        A read stopped early by the byte budget (Q4) is not complete."""
        self.buf[origin] = deque(rows)
        if rows:
            self.read_to[origin] = rows[-1]["origin_seq"]
        if len(rows) < limit if complete is None else complete:
            self.ended.add(origin)

    def peek(self) -> Optional[dict]:
        heads = [b[0] for b in self.buf.values() if b]
        if not heads:
            return None
        return min(heads, key=lambda r: (r["hlc"] or "", r["origin"], r["origin_seq"]))

    def pop(self, item: dict) -> None:
        self.buf[item["origin"]].popleft()


def _is_locked(exc: BaseException) -> bool:
    """A database another writer holds ("database is locked" / "database table is locked" /
    "busy"), as opposed to a real failure (C3)."""
    if type(exc).__name__ != "OperationalError":
        return False
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class SyncEngine:
    """Runs v3 sync sessions for one PC. Thread-safe.

    ``db``: the ``SeraDatabase`` (office mode). ``transport``: this PC's ``SyncTransport``; serve
    ``engine.handle_session`` on it. ``connect(ip, port, device_id) -> Session`` replaces
    ``transport.connect`` (tests). ``beacon_sighting(device_id) -> (ip, port) | None`` adds the
    beacon address to the connect order (``DiscoveryService.get_beacon_sighting``).
    ``poke_port_for(device_id, sync_port) -> udp port`` (default: ``POKE_PORT``).
    ``poke_listen=(host, port)`` opens a UDP socket for pokes here; in the app the beacon socket
    of ``DiscoveryService`` passes them to ``handle_poke`` instead (``on_poke``).
    ``on_event(kind, info)`` is told about: synced, sync_failed, needs_update, need_snapshot,
    members_changed, admin_named_here, clock_ahead, stalled, parked.
    ``shadow_apply(which, changes) -> ApplyResult`` receives remote changes in mode shadow (P3-7).
    """

    def __init__(self, db, transport, *, app_dir=None, office_tag: Optional[str] = None,
                 admin_pubkey: Optional[str] = None,
                 connect: Optional[Callable[[str, int, str], Session]] = None,
                 beacon_sighting: Optional[Callable[[str], Optional[tuple]]] = None,
                 poke_port_for: Optional[Callable[[str, int], int]] = None,
                 poke_listen: Optional[tuple] = None,
                 on_event: Optional[Callable[[str, dict], None]] = None,
                 shadow_apply: Optional[Callable[[str, list], object]] = None,
                 own_cert_pem: Optional[str] = None,
                 peer_fingerprint: Optional[Callable[..., Optional[str]]] = None,
                 on_fingerprint_changed: Optional[Callable[[], None]] = None,
                 interval: float = SYNC_INTERVAL_SECONDS, jitter: float = SYNC_JITTER_SECONDS,
                 poke_debounce: float = POKE_DEBOUNCE_SECONDS, rng: Optional[random.Random] = None):
        import sera_keys
        from sera_sync import admin as sync_admin
        from sera_sync import discovery as sync_discovery
        self.db = db
        self.transport = transport
        self.app_dir = str(app_dir or os.path.dirname(os.path.abspath(db.db_path)))
        self.device_id = transport.members.own_device_id
        if office_tag is None:
            office_tag = sync_discovery.compute_office_tag(bytes.fromhex(db.hex_key))
        self.office_tag = office_tag
        if admin_pubkey is None:
            office = sera_keys.load_office(self.app_dir)
            admin_pubkey = office.admin_pubkey if office else None
        if not admin_pubkey:
            raise ValueError("the office has no admin public key (office mode needed)")
        self.admin_pubkey = admin_pubkey
        self._connect_fn = connect or (lambda ip, port, dev: transport.connect(ip, port, dev))
        self._beacon_sighting = beacon_sighting
        self._poke_port_for = poke_port_for or (lambda dev, port: POKE_PORT)
        self._poke_listen = poke_listen
        self._on_event = on_event
        self.shadow_apply = shadow_apply
        self._own_pem = own_cert_pem
        # Part B: peer_fingerprint(device_id, max_age_seconds) -> the "vh" of that PC's latest
        # beacon (DiscoveryService.get_beacon_fingerprint); on_fingerprint_changed() asks for an
        # early beacon (DiscoveryService.send_beacon_soon).
        self._peer_fingerprint = peer_fingerprint
        self._on_fingerprint_changed = on_fingerprint_changed
        self._fingerprint: Optional[str] = None
        self._fp_master = None                      # (connection, stamp, members_rev, schema) memo
        self._fp_soon = False                       # Lean Sync Q3: refresh_fingerprint_soon() asked
        self.hub_policy = None                      # Lean Sync H3: sync_hub.HubPolicy, None = mesh
        self._last_full: dict[str, float] = {}      # device_id -> last completed session (monotonic)
        self.interval = interval
        self.jitter = jitter
        self.poke_debounce = poke_debounce
        self._rng = rng or random.Random()

        self._lock = threading.Lock()
        self._peer_locks: dict[str, threading.Lock] = {}
        self._outgoing: set[str] = set()
        self._slots = threading.BoundedSemaphore(MAX_TOTAL_SESSIONS)
        self._apply_locks = {w: threading.Lock() for w in DBS}
        self._peers: dict[str, dict] = {}
        self._backoff: dict[str, float] = {}
        # device_id -> (failures in a row, last failure, next timer try), all time.monotonic() (A4)
        self._unreachable: dict[str, tuple] = {}
        # A session received changes since the last stall check (A5). True at start-up so gaps
        # already in the change log get timed.
        self._stalls_due = True
        # Counters for the periodic "sync activity" line (sync CPU blueprint Part E): sessions
        # that move nothing are otherwise never logged, so their rate couldn't be measured.
        self._activity = self._new_activity()
        self._gaps: dict[str, tuple] = {}          # stream -> (vector, first_seen, have_up_to)
        self._stall_reported: set[tuple] = set()
        self._digest_last: dict[str, float] = {}   # device_id -> last digest exchange (monotonic)
        self._last_local_change_at: Optional[float] = None
        self._last_compaction: Optional[float] = None
        self._catch_up_thread: Optional[threading.Thread] = None

        self._cond = threading.Condition()
        self._poke_due: dict[str, float] = {}
        self._stop = threading.Event()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._poke_thread: Optional[threading.Thread] = None
        self._poke_sock: Optional[socket.socket] = None
        self._poke_dests: list[tuple] = []
        self._poke_dests_at = 0.0
        self._poke_out = threading.Event()
        self._poke_sender: Optional[threading.Thread] = None

        # Per-thread kept-open connections and own-vector cache (A2/A3). Bumping _conn_gen
        # retires every thread's connections at its next use.
        self._local = threading.local()
        self._conn_gen = 0

        with self._conn("master") as conn:
            sync_discovery.ensure_address_book_table(conn)
            sync_admin.ensure_members_table(conn)

    # ------------------------------------------------------------ database access

    @contextmanager
    def _conn(self, which: str):
        """Private autocommit connection (never runs the sealer).

        Inside ``_keeping_conns()`` (the scheduler thread for its whole life, and any thread for
        the length of one session) there is one connection per thread and DB file, kept open so
        its page cache survives between queries (sync CPU blueprint A2: opening an encrypted
        connection per query was ~18% of the app's CPU). Outside it, as before, each block opens
        and closes its own connection, so nothing holds the DB files open between sessions
        (start-up swaps, go-live and restore move them). A transaction a caller left open is
        rolled back here, as closing the connection used to do. A connection that raised is
        closed and reopened on next use. A nested ``_conn`` for the same file on the same thread
        gets its own short-lived connection, so it can never end the outer block's transaction."""
        busy = getattr(self._local, "busy", None)
        if busy is None:
            busy = self._local.busy = set()
        if which in busy or not self._keeping():
            from sera_sync import capture as sync_capture
            conn = sync_capture._open(self._db_path(which), self.db.hex_key, 5.0)
            try:
                yield conn
            finally:
                conn.close()
            return
        conn = self._thread_conn(which)
        busy.add(which)
        ok = False
        try:
            yield conn
            ok = True
        finally:
            busy.discard(which)
            if ok:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                except Exception:
                    ok = False
            if not ok:
                self._drop_thread_conn(which)

    def _keeping(self) -> bool:
        return getattr(self._local, "keep", 0) > 0

    @contextmanager
    def _keeping_conns(self):
        """While inside, this thread's ``_conn`` blocks share kept-open connections; they are
        closed when the outermost block on this thread ends (A2)."""
        local = self._local
        local.keep = getattr(local, "keep", 0) + 1
        try:
            yield
        finally:
            local.keep -= 1
            if local.keep == 0:
                self._close_thread_conns()

    def _db_path(self, which: str) -> str:
        return self.db.db_path if which == "master" else self.db.raw_db_path

    def _thread_conn(self, which: str):
        from sera_sync import capture as sync_capture
        local = self._local
        if getattr(local, "gen", None) != self._conn_gen:
            self._close_thread_conns()
            local.conns = {}
            local.gen = self._conn_gen
        path = self._db_path(which)
        entry = local.conns.get(which)
        if entry is not None and entry[0] != path:
            self._drop_thread_conn(which)
            entry = None
        if entry is None:
            entry = (path, sync_capture._open(path, self.db.hex_key, 5.0))
            local.conns[which] = entry
        return entry[1]

    def _drop_thread_conn(self, which: str) -> None:
        conns = getattr(self._local, "conns", None) or {}
        entry = conns.pop(which, None)
        if entry is not None:
            try:
                entry[1].close()
            except Exception:
                pass
        cache = getattr(self._local, "vectors", None)
        if cache is not None:
            cache.pop(which, None)
            cache.pop(("tops", which), None)

    def _close_thread_conns(self) -> None:
        """Closes this thread's connections (other threads close theirs on next use or exit)."""
        for which in list((getattr(self._local, "conns", None) or {}).keys()):
            self._drop_thread_conn(which)
        self._local.vectors = {}

    def _mode(self) -> str:
        return self.db.get_sync_mode()

    def _accepts(self) -> bool:
        mode = self._mode()
        return mode == "live" or (mode == "shadow" and self.shadow_apply is not None)

    def _can_send(self) -> bool:
        return self._mode() in ("shadow", "live")

    def _schema_version(self) -> int:
        from sera_sync import capture as sync_capture
        with self._conn("master") as conn:
            value = sync_capture._meta(conn, "schema_version")
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    def own_vectors(self) -> dict:
        """``{stream: max_seq}`` of both DB files.

        Kept in memory per DB file and re-read only when the file changed since the last read
        (sync CPU blueprint A3). ``PRAGMA data_version`` changes whenever any other connection,
        in this process or another, commits to the file, and ``total_changes`` covers this
        connection's own writes, so no writer (sealer, apply, shadow, another process) has to
        remember to update the cache."""
        out = {}
        for which in DBS:
            with self._conn(which) as conn:
                if not self._keeping():
                    out.update({o: int(s) for o, s in conn.execute("SELECT origin, max_seq FROM _sync_vector")})
                    continue
                stamp = (conn.execute("PRAGMA data_version").fetchone()[0], conn.total_changes)
                cache = getattr(self._local, "vectors", None)
                if cache is None:
                    cache = self._local.vectors = {}
                hit = cache.get(which)
                # data_version is per connection: a hit needs the same connection object.
                if hit is not None and hit[0] is conn and hit[1] == stamp:
                    vec = hit[2]
                else:
                    vec = {o: int(s) for o, s in conn.execute("SELECT origin, max_seq FROM _sync_vector")}
                    cache[which] = (conn, stamp, vec)
                out.update(vec)
        return out

    # -- fingerprint (sync CPU blueprint Part B)

    def fingerprint(self) -> Optional[str]:
        """This PC's last computed fingerprint, for the beacon's ``vh`` (no database read; the
        scheduler refreshes it). None while the engine is stopped, so no PC skips this one."""
        return self._fingerprint if self._running else None

    def _compute_fingerprint(self) -> str:
        """A short hash of everything a session would compare: both DBs' vectors (all streams),
        the membership revision, the schema version, the sync mode and whether this PC accepts
        changes. Two PCs with equal fingerprints have nothing to exchange in either direction
        (vectors only advance while contiguous, sync_apply). The membership/schema part is read
        again only when master.db changed (same data_version memo as own_vectors, A3)."""
        vectors = {o: s for o, s in self.own_vectors().items() if int(s) > 0}
        memo = None
        with self._conn("master") as conn:
            if self._keeping():
                stamp = (conn.execute("PRAGMA data_version").fetchone()[0], conn.total_changes)
                memo = self._fp_master
                if memo is not None and (memo[0] is not conn or memo[1] != stamp):
                    memo = None
        if memo is None:
            rev, schema = self.members_rev(self._member_records()), self._schema_version()
            if self._keeping():
                self._fp_master = (conn, stamp, rev, schema)
        else:
            rev, schema = memo[2], memo[3]
        body = {"v": vectors, "m": rev, "s": schema, "mode": self._mode(), "a": self._accepts()}
        return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()[:16]

    def refresh_fingerprint(self) -> Optional[str]:
        """Recomputes the fingerprint (scheduler thread). A change asks for an early beacon so
        the other PCs see it within about a second instead of at the next 10 s beacon (B5)."""
        try:
            fp = self._compute_fingerprint()
        except Exception:
            _log.exception("could not compute the sync fingerprint")
            fp = None                                   # unknown: no PC skips this one
        changed = fp != self._fingerprint
        self._fingerprint = fp
        if changed and fp is not None and self._on_fingerprint_changed is not None:
            try:
                self._on_fingerprint_changed()
            except Exception:
                _log.exception("could not announce the new sync fingerprint")
        return fp

    def _in_sync_skips(self, device_id: str, now: Optional[float] = None) -> bool:
        """True when the timer round may skip ``device_id`` (B2): a session with it completed in
        the last SAFETY_NET_SECONDS (B4) and its latest beacon, under 30 s old, carries this PC's
        own fingerprint. A beacon is unauthenticated (rule 6): the worst a forged one can do is
        delay this timer session until the safety net. Pokes are never skipped."""
        now = time.monotonic() if now is None else now
        mine = self._fingerprint
        if mine is None or self._peer_fingerprint is None:
            return False
        with self._lock:
            last = self._last_full.get(device_id)
        if last is None or now - last >= SAFETY_NET_SECONDS:
            return False
        try:
            theirs = self._peer_fingerprint(device_id, max_age_seconds=FINGERPRINT_BEACON_MAX_AGE_SECONDS)
        except Exception:
            return False
        if theirs != mine:
            return False
        with self._lock:
            self._peer(device_id)["in_sync_at"] = time.time()
        return True

    def _member_records(self) -> list:
        from sera_sync import admin as sync_admin
        with self._conn("master") as conn:
            records = sync_admin.list_members(conn, self.admin_pubkey, include_revoked=True)
            admin = sync_admin.get_office_admin(conn, self.admin_pubkey)
        if admin is not None:
            records.append(admin)
        return sorted(records, key=_canonical)

    @staticmethod
    def members_rev(records) -> str:
        h = hashlib.sha256()
        for rec in sorted(records, key=_canonical):
            h.update(_canonical(rec).encode("utf-8") + b"\n")
        return h.hexdigest()[:16]

    def _is_member(self, device_id: str) -> bool:
        return device_id in self.transport.members.device_ids

    def _member_name(self, device_id: str) -> str:
        from sera_sync import admin as sync_admin
        try:
            with self._conn("master") as conn:
                rec = sync_admin.get_member(conn, device_id, self.admin_pubkey)
            return (rec or {}).get("name") or device_id[:8]
        except Exception:
            return device_id[:8]

    def compaction_floors(self) -> dict:
        """``{stream: floor}``: changes at or below it are no longer kept here (P4-4)."""
        from sera_sync import compaction as sync_compaction
        out = {}
        for which in DBS:
            with self._conn(which) as conn:
                out.update(sync_compaction.read_floors(conn))
        return out

    def compact(self, now=None) -> dict:
        """Compacts both DB files (``sync_compaction.compact``). Only in mode live."""
        from sera_sync import compaction as sync_compaction
        if self._mode() != "live":
            return {"skipped": "mode %s" % self._mode()}
        self._last_compaction = time.monotonic()
        return sync_compaction.compact(self.db.db_path, self.db.raw_db_path, self.db.hex_key,
                                       admin_pubkey=self.admin_pubkey, own_device_id=self.device_id,
                                       now=now)

    def _maybe_compact(self) -> None:
        from sera_sync import compaction as sync_compaction
        last = self._last_compaction
        if last is not None and time.monotonic() - last < sync_compaction.COMPACTION_INTERVAL_SECONDS:
            return
        try:
            self.compact()
        except Exception:
            self._last_compaction = time.monotonic()
            _log.exception("compaction failed")

    # ------------------------------------------------------------ events / status

    def _event(self, kind: str, **info) -> None:
        if self._on_event is None:
            return
        try:
            self._on_event(kind, info)
        except Exception:
            _log.exception("sync engine event handler failed (%s)", kind)

    def _peer(self, device_id: str) -> dict:
        return self._peers.setdefault(device_id, {"last_ok": None, "last_attempt": None,
                                                  "last_error": None, "needs_update": None,
                                                  "clock_ahead": None, "in_sync_at": None})

    def peer_status(self) -> dict:
        """``{device_id: {last_ok, last_attempt, last_error, needs_update, in_sync_at, online}}``
        (``time.time()`` values; ``online`` = a session completed in the last minute, or the
        timer skipped that PC in the last minute because its beacon showed the same data (B2) --
        the timer only skips a PC it had a session with in the last 5 minutes)."""
        now = time.time()
        with self._lock:
            out = {}
            for dev, st in self._peers.items():
                d = dict(st)
                ca = d.get("clock_ahead")
                if ca and now - ca.get("seen_at", 0) > 3600.0:
                    d["clock_ahead"] = None
                    st["clock_ahead"] = None
                seen = max(st["last_ok"] or 0.0, st.get("in_sync_at") or 0.0)
                d["online"] = bool(seen and now - seen <= ONLINE_SECONDS)
                out[dev] = d
            return out

    # ------------------------------------------------------------ locks

    def _peer_lock(self, device_id: str) -> threading.Lock:
        with self._lock:
            return self._peer_locks.setdefault(device_id, threading.Lock())

    # ------------------------------------------------------------ outgoing

    def connect_order(self, device_id: str) -> list:
        from sera_sync import discovery as sync_discovery
        beacon = None
        if self._beacon_sighting is not None:
            try:
                beacon = self._beacon_sighting(device_id)
            except Exception:
                beacon = None
        with self._conn("master") as conn:
            return sync_discovery.get_connect_order(conn, device_id, beacon_addr=beacon)

    def round_targets(self, members: list) -> list:
        """Lean Sync H3: the members a timer round dials and a poke reaches (all of them in
        mesh, or on the hub; the hub (+ old builds, + another hub) on a spoke)."""
        policy = self.hub_policy
        if policy is None:
            return list(members)
        try:
            with self._lock:
                states = {d: dict(self._peer(d)) for d in members}
            return policy.targets(members, lambda d: states.get(d, {}))
        except Exception:
            _log.exception("hub policy failed; syncing with every member")
            return list(members)

    def reachable_members(self) -> list:
        """Active members other than this PC that have at least one address to try."""
        out = []
        for dev in sorted(self.transport.members.device_ids):
            if dev != self.device_id and self.connect_order(dev):
                out.append(dev)
        return out

    def sync_with(self, device_id: str) -> SessionResult:
        """One session with ``device_id``, trying its addresses in connect order (P2-5)."""
        with self._keeping_conns():
            return self._sync_with(device_id)

    def _sync_with(self, device_id: str) -> SessionResult:
        result = SessionResult(device_id, initiator=True)
        if device_id == self.device_id or not self._is_member(device_id):
            result.error = "not_a_member"
            return result
        until = self._backoff.get(device_id)
        if until is not None and time.monotonic() < until:
            result.error = "backoff"
            return result
        lock = self._peer_lock(device_id)
        if not lock.acquire(blocking=False):
            result.error = "busy"
            return result
        try:
            if not self._slots.acquire(blocking=False):
                result.error = "busy"
                return result
            try:
                with self._lock:
                    self._outgoing.add(device_id)
                    self._peer(device_id)["last_attempt"] = time.time()
                try:
                    return self._dial(device_id, result)
                finally:
                    with self._lock:
                        self._outgoing.discard(device_id)
            finally:
                self._slots.release()
        finally:
            lock.release()

    def _dial(self, device_id: str, result: SessionResult) -> SessionResult:
        addresses = self.connect_order(device_id)[:MAX_ADDRESSES_PER_ROUND]
        if not addresses:
            result.error = "no_address"
            return result
        last_error = "unreachable"
        for ip, port in addresses:
            try:
                session = self._connect_fn(ip, port, device_id)
            except TransportError as exc:
                last_error = "unreachable: %s" % type(exc).__name__
                continue
            try:
                self._run(session, result, initiator=True)
            finally:
                session.close()
            if result.ok:
                self._record_address(device_id, ip, port)
            return result
        result.error = last_error
        self._note_unreachable(device_id)
        self._finish(result)
        return result

    # -- back-off for an unreachable PC (sync CPU blueprint A4)

    def _note_unreachable(self, device_id: str) -> None:
        """No address of ``device_id`` answered: the timer waits 2x, 4x, ... the interval
        (capped at UNREACHABLE_BACKOFF_MAX_SECONDS) before dialling it again."""
        now = time.monotonic()
        with self._lock:
            n = self._unreachable.get(device_id, (0, 0.0, 0.0))[0] + 1
            delay = min(UNREACHABLE_BACKOFF_MAX_SECONDS, self.interval * (2 ** min(n, 16)))
            self._unreachable[device_id] = (n, now, now + delay)

    def _clear_unreachable(self, device_id: str) -> None:
        with self._lock:
            self._unreachable.pop(device_id, None)

    def _timer_skips(self, device_id: str, now: Optional[float] = None) -> bool:
        """True while ``device_id`` is backed off after failed dials. A beacon from it seen since
        the last failure ends the back-off (a beacon can only make this PC try sooner, never
        skip data). Pokes and ``sync_with`` itself are never held back."""
        now = time.monotonic() if now is None else now
        with self._lock:
            entry = self._unreachable.get(device_id)
        if entry is None or now >= entry[2]:
            return False
        if self._beacon_sighting is not None:
            try:
                seen = self._beacon_sighting(device_id, max_age_seconds=max(0.0, now - entry[1]))
            except TypeError:
                seen = None    # a sighting callback without max_age_seconds: wait out the back-off
            except Exception:
                seen = None
            if seen:
                self._clear_unreachable(device_id)
                return False
        return True

    def sync_all(self) -> list:
        """One session with each reachable member, one at a time."""
        out = []
        for dev in self.reachable_members():
            if self._stop.is_set():
                break
            out.append(self.sync_with(dev))
        return out

    def _record_address(self, device_id: str, ip: str, port: int) -> None:
        from sera_sync import discovery as sync_discovery
        try:
            with self._conn("master") as conn:
                sync_discovery.record_successful_session(conn, device_id, ip, port)
        except Exception:
            _log.exception("could not record the address of %s", device_id)
        with self._lock:
            self._poke_dests_at = 0.0

    # ------------------------------------------------------------ incoming

    def handle_session(self, session: Session) -> None:
        """Server handler (``transport.serve(engine.handle_session)``)."""
        with self._keeping_conns():
            self._handle_session(session)

    def _handle_session(self, session: Session) -> None:
        dev = session.peer_device_id
        result = SessionResult(dev, initiator=False)
        lock = self._peer_lock(dev)
        # Both PCs dialled each other: the smaller device id keeps its own outgoing session.
        with self._lock:
            dialling = dev in self._outgoing
        wait = RESPONDER_WAIT_SECONDS if (dialling and self.device_id > dev) else 0
        got = lock.acquire(timeout=wait) if wait else lock.acquire(blocking=False)
        if not got:
            self._refuse_busy(session)
            return
        try:
            if not self._slots.acquire(blocking=False):
                self._refuse_busy(session)
                return
            try:
                with self._lock:
                    self._peer(dev)["last_attempt"] = time.time()
                self._run(session, result, initiator=False)
            finally:
                self._slots.release()
        finally:
            lock.release()

    def _refuse_busy(self, session: Session) -> None:
        """``bye busy``, after reading the peer's HELLO: closing with its HELLO still unread
        resets the connection on Windows, and the peer would never see the ``bye``."""
        try:
            session.recv(wait=RESPONDER_WAIT_SECONDS)
        except TransportError:
            return
        self._send_bye(session, "busy")
        try:
            session.recv(wait=RESPONDER_WAIT_SECONDS)   # until the peer hangs up
        except TransportError:
            pass

    # ------------------------------------------------------------ protocol

    def _send_bye(self, session: Session, reason: str, **extra) -> None:
        try:
            session.send(dict({"t": F_BYE, "reason": reason}, **extra))
        except (TransportError, ValueError):
            pass

    def _abort(self, session: Session, reason: str, detail: str = "", **extra):
        self._send_bye(session, reason, **extra)
        return SessionAborted(reason, detail)

    def _recv(self, session: Session, wait: Optional[float] = None, expect=None) -> dict:
        frame = session.recv(wait=wait)
        t = frame.get("t")
        if t == F_BYE:
            reason = frame.get("reason")
            reason = reason if isinstance(reason, str) and len(reason) <= 32 else "unknown"
            if reason == "schema":
                self._needs_update(session.peer_device_id, _small_int(frame.get("yours")),
                                   _small_int(frame.get("mine")))
            raise SessionAborted(reason, by_peer=True)
        if expect is not None and t not in expect:
            raise self._abort(session, "protocol", "expected %s, got %r" % ("/".join(expect), str(t)[:32]))
        return frame

    def _hello(self) -> dict:
        from sera_sync import discovery as sync_discovery
        with self._conn("master") as conn:
            addresses = sync_discovery.export_gossip_addresses(conn)[:MAX_GOSSIP_ENTRIES]
        return {"t": F_HELLO, "proto": PROTO, "schema_version": self._schema_version(),
                "device_id": self.device_id, "office_tag": self.office_tag,
                "vectors": self.own_vectors(), "members_rev": self.members_rev(self._member_records()),
                "addresses": addresses, "mode": self._mode(), "accepts": self._accepts(),
                "digest": True}

    def _needs_update(self, device_id, mine, yours) -> None:
        """Schema versions differ. ``who`` = "peer" (show "PC <name> needs updating") or
        "this_pc" (this PC runs the older version)."""
        who = "this_pc" if (isinstance(mine, int) and isinstance(yours, int) and mine < yours) else "peer"
        with self._lock:
            self._peer(device_id)["needs_update"] = {"mine": mine, "yours": yours, "who": who}
        name = self._member_name(device_id)
        _log.warning("sync schema %s here, %s on PC %s: %s needs updating", mine, yours, name,
                     "this PC" if who == "this_pc" else "PC " + name)
        self._event("needs_update", device_id=device_id, name=name, mine=mine, yours=yours, who=who)

    def _check_hello(self, session: Session, hello: dict, mine: dict) -> dict:
        if hello.get("proto") != PROTO:
            raise self._abort(session, "proto", mine=PROTO, yours=_small_int(hello.get("proto")))
        if hello.get("device_id") != session.peer_device_id:
            raise self._abort(session, "identity")
        if hello.get("office_tag") != self.office_tag:
            raise self._abort(session, "office")
        sv = _small_int(hello.get("schema_version"))
        if sv is None or sv != mine["schema_version"]:
            self._needs_update(session.peer_device_id, mine["schema_version"], sv)
            raise self._abort(session, "schema", mine=mine["schema_version"], yours=sv)
        vectors = _valid_vectors(hello.get("vectors"))
        rev = hello.get("members_rev")
        addresses = hello.get("addresses")
        if vectors is None or not isinstance(rev, str) or len(rev) > 64 or not isinstance(addresses, list):
            raise self._abort(session, "protocol", "malformed hello")
        with self._lock:
            self._peer(session.peer_device_id)["needs_update"] = None
        return {"vectors": vectors, "members_rev": rev, "addresses": addresses[:MAX_GOSSIP_ENTRIES],
                "accepts": hello.get("accepts") is True, "digest": hello.get("digest") is True,
                "mode": hello.get("mode") if isinstance(hello.get("mode"), str) else None}

    def _run(self, session: Session, result: SessionResult, initiator: bool) -> None:
        try:
            try:
                self._exchange(session, result, initiator)
                if result.need_snapshot:
                    self._maybe_catch_up(session.peer_device_id, result.peer_vectors)
            except SessionAborted as exc:
                result.error = exc.reason
                if exc.reason == "bad_batch" and not exc.by_peer:
                    self._backoff[session.peer_device_id] = time.monotonic() + BAD_BATCH_BACKOFF_SECONDS
            except TransportError as exc:
                result.error = "transport: %s" % type(exc).__name__
            except Exception:
                _log.exception("sync session with %s failed", session.peer_device_id)
                self._send_bye(session, "protocol")
                result.error = "internal"
        finally:
            if result.parked_retry_due:
                # After the final bye, so the peer isn't kept waiting for it (C5). Also after an
                # interrupted session: what it applied may be what a parked change waited for.
                self._retry_parked_after_session(result)
            self._finish(result)

    @staticmethod
    def _new_activity() -> dict:
        return {"since": time.monotonic(), "dialled": 0, "answered": 0, "failed": 0, "moved": 0,
                "sent": 0, "received": 0, "applied": 0, "apply_failed": 0, "backed_off": 0, "stall_checks": 0,
                "in_sync": 0, "already_here": 0, "lock_waits": 0}

    def _count(self, key: str, n: int = 1) -> None:
        with self._lock:
            self._activity[key] += n

    def _log_activity(self, now: Optional[float] = None, force: bool = False) -> Optional[str]:
        """Logs (and returns) one summary line of the sessions since the last one, at most every
        ACTIVITY_LOG_SECONDS. Format is parsed by tools/sync_cpu_measure.ps1."""
        now = time.monotonic() if now is None else now
        with self._lock:
            a = self._activity
            secs = now - a["since"]
            if not force and secs < ACTIVITY_LOG_SECONDS:
                return None
            self._activity = self._new_activity()
            self._activity["since"] = now
        line = ("sync activity: %d s, %d sessions (%d dialled, %d answered), %d failed, %d moved data, "
                "%d sent, %d received, %d applied, %d apply failures, %d skipped by back-off, %d stall checks, "
                "%d skipped as in sync, %d received already here, %d lock waits"
                % (int(secs), a["dialled"] + a["answered"], a["dialled"], a["answered"], a["failed"],
                   a["moved"], a["sent"], a["received"], a["applied"], a["apply_failed"], a["backed_off"],
                   a["stall_checks"], a["in_sync"], a["already_here"], a["lock_waits"]))
        _log.info(line)
        return line

    def _finish(self, result: SessionResult) -> None:
        with self._lock:
            a = self._activity
            if result.error not in ("busy", "backoff", "not_a_member", "no_address"):
                a["dialled" if result.initiator else "answered"] += 1
                if not result.ok:
                    a["failed"] += 1
                    if result.error == "apply_failed":
                        a["apply_failed"] += 1
            if result.moved:
                a["moved"] += 1
            a["sent"] += result.sent
            a["received"] += result.received
            a["applied"] += result.applied
            st = self._peer(result.device_id)
            if result.ok:
                st["last_ok"] = time.time()
                st["last_error"] = None
                self._unreachable.pop(result.device_id, None)
                self._last_full[result.device_id] = time.monotonic()    # B4 safety-net clock
            else:
                st["last_error"] = result.error
        if result.ok:
            if result.moved or result.members_changed:
                _log.info("synced with %s: %d sent, %d received", result.device_id, result.sent, result.received)
            self._event("synced", device_id=result.device_id, sent=result.sent, received=result.received,
                        applied=result.applied, tables=sorted(result.tables))
        elif result.error not in ("busy", "backoff", "not_a_member", "no_address"):
            _log.info("sync with %s did not complete: %s", result.device_id, result.error)
            self._event("sync_failed", device_id=result.device_id, reason=result.error)
        if result.ok and (result.received or result.sent or result.applied or result.members_changed):
            self.refresh_fingerprint_soon()          # Lean Sync Q3: this PC's data changed
        if result.received:
            # Checked once per scheduler round, not after every session that received data (A5).
            self._stalls_due = True
        if result.ok and result.received and self.hub_policy is not None:
            try:
                if self.hub_policy.is_hub():
                    self._wake_poke_sender()         # H3: the hub forwards a spoke's changes at once
            except Exception:
                pass
        if result.emitted:
            # A merge decision made while applying a REMOTE batch (natural-key merge, P3-4) needs
            # forwarding, so wake the poke sender -- but this is not this PC's own edit, so it
            # must not stamp _last_local_change_at (review finding #3, P3-7a).
            self._wake_poke_sender()

    def _exchange(self, session: Session, result: SessionResult, initiator: bool) -> None:
        dev = session.peer_device_id
        mine = self._hello()
        if initiator:
            session.send(mine)
            peer = self._check_hello(session, self._recv(session, expect=(F_HELLO,)), mine)
        else:
            peer = self._check_hello(session, self._recv(session, expect=(F_HELLO,)), mine)
            session.send(mine)
        self._merge_gossip(peer["addresses"])

        if peer["members_rev"] != mine["members_rev"]:
            result.members_exchanged = True
            if initiator:
                self._send_members(session)
                result.members_changed = self._receive_members(session)
            else:
                result.members_changed = self._receive_members(session)
                self._send_members(session)
            if not self._is_member(dev):
                raise SessionAborted("revoked")

        if initiator:
            result.sent += self._send_changes(session, peer)
            self._receive_changes(session, result)
        else:
            self._receive_changes(session, result)
            result.sent += self._send_changes(session, peer)

        if initiator:
            self._run_digest_exchange(session, peer, dev)
            session.send({"t": F_BYE, "reason": "done", "vectors": self.own_vectors()})
            final = self._recv_final_bye(session)
        else:
            final = self._recv_final_bye(session)
            session.send({"t": F_BYE, "reason": "done", "vectors": self.own_vectors()})
        result.peer_vectors = final if final is not None else peer["vectors"]
        self._store_peer_vectors(dev, result.peer_vectors)

    def _recv_final_bye(self, session: Session) -> Optional[dict]:
        """Waits for the peer's final ``bye done``, answering any ``digest_request`` (P3-7a) it
        sees along the way -- the initiator may run the digest exchange right before sending its
        own final bye, so the responder must not mistake that frame for a protocol error. At most
        one ``digest_request`` is actually answered (computed, spawning a worker thread) per
        session; a peer sending more than one gets an immediate ``busy`` for each extra one
        (review finding #4, P3-7a: nothing should let one session spawn unbounded workers)."""
        answered_digest = False
        while True:
            frame = session.recv()
            t = frame.get("t")
            if t == F_DIGEST_REQUEST:
                if answered_digest:
                    session.send({"t": F_DIGEST_REPLY, "busy": True})
                else:
                    answered_digest = True
                    self._answer_digest_request(session)
                continue
            if t != F_BYE:
                raise self._abort(session, "protocol", "expected bye")
            if frame.get("reason") != "done":
                raise SessionAborted(str(frame.get("reason"))[:32], by_peer=True)
            return _valid_vectors(frame.get("vectors"))

    def _merge_gossip(self, addresses) -> None:
        from sera_sync import discovery as sync_discovery
        try:
            with self._conn("master") as conn:
                sync_discovery.merge_gossip_addresses(conn, addresses, own_device_id=self.device_id,
                                                      is_member=self._is_member)
        except Exception:
            _log.exception("could not merge gossiped addresses")

    # -- members

    def _send_members(self, session: Session) -> None:
        session.send({"t": F_MEMBERS, "records": self._member_records()})

    def _receive_members(self, session: Session) -> bool:
        from sera_sync import admin as sync_admin
        frame = self._recv(session, expect=(F_MEMBERS,))
        records = frame.get("records")
        if not isinstance(records, list) or len(records) > MAX_MEMBER_RECORDS:
            raise self._abort(session, "protocol", "malformed members")
        changed = False
        with self._conn("master") as conn:
            for rec in records:
                if not isinstance(rec, dict):
                    continue
                try:
                    changed |= bool(sync_admin.store_record(conn, rec, self.admin_pubkey))
                except sync_admin.InvalidRecord:
                    _log.warning("membership record from %s rejected: bad signature or shape",
                                 session.peer_device_id)
        if changed:
            self._members_changed()
        return changed

    def _members_changed(self) -> None:
        from sera_sync import admin as sync_admin
        from sera_sync.transport import MemberSet
        own_pem = self._own_cert_pem()
        with self._conn("master") as conn:
            members = MemberSet.from_db(conn, self.admin_pubkey, own_pem)
            try:
                dropped = sync_admin.reconcile_admin_key(self.app_dir, conn, self.device_id)
            except Exception:
                _log.exception("could not reconcile the admin key")
                dropped = False
            admin = sync_admin.get_office_admin(conn, self.admin_pubkey)
        self.transport.update_members(members)
        with self._lock:
            self._poke_dests_at = 0.0
        self._event("members_changed", members=sorted(members.device_ids), admin_key_dropped=dropped)
        if admin is not None and admin.get("device_id") == self.device_id and not sync_admin.has_admin_key(self.app_dir):
            # "Hand over admin" named this PC (P2-7). Claiming still needs the master password (D3).
            self._event("admin_named_here", device_id=self.device_id)

    def _own_cert_pem(self) -> str:
        if self._own_pem is None:
            from sera_sync import identity as sync_identity
            pem = sync_identity.load_device_identity(self.app_dir).cert_pem
            self._own_pem = pem.decode("ascii") if isinstance(pem, bytes) else pem
        return self._own_pem

    # -- changes

    def _send_changes(self, session: Session, peer: dict) -> int:
        """Our changes the peer lacks (by its HELLO vectors), in batches that each wait for an ACK.
        Each ACK's vectors are merged in before the next batch is read (C1), so what the peer got
        from another PC meanwhile is not sent again. The cursor still only moves forward."""
        sent = 0
        if not peer["accepts"] or not self._can_send():
            session.send({"t": F_DONE})
            return 0
        floors = self.compaction_floors()
        behind = sorted(s for s, floor in floors.items() if peer["vectors"].get(s, 0) < floor)
        if behind:
            session.send({"t": F_NEED_SNAPSHOT, "streams": behind})
            session.send({"t": F_DONE})
            return 0
        theirs = dict(peer["vectors"])
        vec_json = json.dumps(theirs)
        for which in DBS:
            cursor = ("", "", 0)
            while True:
                items, cursor = self._next_batch(which, vec_json, cursor)
                if not items:
                    break
                session.send({"t": F_CHANGES, "stream": which, "items": items})
                sent += len(items)
                ack = self._recv(session, wait=ACK_WAIT_SECONDS, expect=(F_ACK,))
                if self._merge_ack_vectors(theirs, ack.get("vectors")):
                    vec_json = json.dumps(theirs)
        session.send({"t": F_DONE})
        return sent

    @staticmethod
    def _merge_ack_vectors(theirs: dict, acked) -> bool:
        """Raises ``theirs`` to the vectors of an ACK (never lowers it). True if anything moved."""
        acked = _valid_vectors(acked)
        if not acked:
            return False
        moved = False
        for origin, seq in acked.items():
            if seq > theirs.get(origin, 0):
                theirs[origin] = seq
                moved = True
        return moved

    def held_tops(self, which: str) -> dict:
        """``{stream: highest origin_seq held}`` in one DB file's ``_sync_changes`` (D1).

        Unlike ``own_vectors`` this counts changes held past a gap, so comparing it with a peer's
        vectors never hides a change the peer lacks. Read with a skip-scan of the
        ``UNIQUE(origin, origin_seq)`` index (two index seeks per stream, no row data), and
        cached per kept-open connection like ``own_vectors`` (A3)."""
        sql = ("WITH RECURSIVE o(origin) AS ("
               " SELECT (SELECT MIN(origin) FROM _sync_changes)"
               " UNION ALL SELECT (SELECT MIN(origin) FROM _sync_changes WHERE origin > o.origin)"
               " FROM o WHERE o.origin IS NOT NULL) "
               "SELECT origin, (SELECT MAX(origin_seq) FROM _sync_changes c WHERE c.origin = o.origin) "
               "FROM o WHERE origin IS NOT NULL")
        with self._conn(which) as conn:
            if not self._keeping():
                return {o: int(s) for o, s in conn.execute(sql) if s is not None}
            stamp = (conn.execute("PRAGMA data_version").fetchone()[0], conn.total_changes)
            cache = getattr(self._local, "vectors", None)
            if cache is None:
                cache = self._local.vectors = {}
            hit = cache.get(("tops", which))
            if hit is not None and hit[0] is conn and hit[1] == stamp:
                return dict(hit[2])
            tops = {o: int(s) for o, s in conn.execute(sql) if s is not None}
            cache[("tops", which)] = (conn, stamp, tops)
            return dict(tops)

    def _next_batch(self, which: str, vec_json: str, cursor):
        """The next batch of ``which``'s changes the peer lacks, in ``(hlc, origin, origin_seq)``
        order, at most MAX_BATCH_CHANGES / about MAX_BATCH_BYTES. Returns ``(items, cursor)``;
        pass the returned cursor back in (start with any non-``_SendCursor`` value).

        Part D: only streams where this PC holds more than the peer's vector are read at all
        (D1, ``held_tops``), each with a range read on ``(origin, origin_seq)`` (D2), merged
        across streams in HLC order. ``vec_json`` may rise between calls (ACKs, C1); rows the peer
        now has are dropped, and a stream's position only moves forward."""
        try:
            theirs = _valid_vectors(json.loads(vec_json)) or {}
        except (TypeError, ValueError):
            theirs = {}
        if not isinstance(cursor, _SendCursor):
            tops = self.held_tops(which)
            cursor = _SendCursor({o: theirs.get(o, 0) for o, top in tops.items() if top > theirs.get(o, 0)})
        cursor.narrow(theirs)
        if not cursor.streams():
            return [], cursor                       # D1: nothing to send, nothing read
        items, size = [], 0
        with self._conn(which) as conn:
            while len(items) < MAX_BATCH_CHANGES:
                for origin in cursor.to_refill():
                    # Q4: one byte budget shared by all streams, so reading ahead holds about one
                    # frame of rows in memory however many streams there are.
                    share = max(MIN_REFILL_BYTES, MAX_BATCH_BYTES // max(1, len(cursor.streams())))
                    cur = conn.execute(
                        "SELECT origin, origin_seq, hlc, tbl, row_key, op, data, sig FROM _sync_changes "
                        "WHERE origin = ? AND origin_seq > ? ORDER BY origin_seq LIMIT ?",
                        (origin, cursor.read_to[origin], MAX_BATCH_CHANGES))
                    rows, read, complete = [], 0, True
                    for r in cur:
                        rows.append(dict(zip(_CHANGE_COLS, r)))
                        read += len(r[6] or "") + len(r[7] or "") + 120
                        if read >= share:
                            complete = False
                            break
                    cur.close()
                    cursor.fill(origin, rows, MAX_BATCH_CHANGES, complete and len(rows) < MAX_BATCH_CHANGES)
                item = cursor.peek()
                if item is None:
                    break
                n = len(json.dumps(item, ensure_ascii=False)) + 1
                if items and size + n > MAX_BATCH_BYTES:
                    break
                cursor.pop(item)
                items.append(item)
                size += n
        return items, cursor

    def _receive_changes(self, session: Session, result: SessionResult) -> None:
        from sera_sync import apply as sync_apply
        while True:
            frame = self._recv(session, wait=ACK_WAIT_SECONDS, expect=(F_CHANGES, F_DONE, F_NEED_SNAPSHOT))
            t = frame["t"]
            if t == F_DONE:
                return
            if t == F_NEED_SNAPSHOT:
                streams = frame.get("streams")
                streams = [s for s in streams if isinstance(s, str)][:100] if isinstance(streams, list) else []
                result.need_snapshot = streams
                _log.warning("PC %s: this PC is behind its compaction floor; a snapshot is needed (P4-4)",
                             session.peer_device_id)
                self._event("need_snapshot", device_id=session.peer_device_id, streams=streams)
                continue
            which, items = frame.get("stream"), frame.get("items")
            if which not in DBS or not isinstance(items, list) or not items or len(items) > MAX_RECEIVED_BATCH:
                raise self._abort(session, "bad_batch", "malformed changes frame")
            if any(not isinstance(i, dict) or stream_db(i.get("origin")) != which for i in items):
                raise self._abort(session, "bad_batch", "change for the other database")
            if not self._accepts():
                raise self._abort(session, "protocol", "changes sent to a PC that doesn't accept them")
            mine = self.own_vectors()
            todo = [i for i in items if not self._already_here(i, mine)]
            if len(todo) < len(items):
                self._count("already_here", len(items) - len(todo))
            if not todo:
                result.received += len(items)
                session.send({"t": F_ACK, "vectors": mine})
                continue
            live = self._mode() == "live"
            try:
                applied = self._apply_waiting(session, which, todo, retry_parked=not live)
            except sync_apply.ApplyError as exc:
                _log.warning("malformed batch from %s dropped: %s", session.peer_device_id, exc)
                raise self._abort(session, "bad_batch", str(exc))
            except Exception as exc:
                _log.warning("batch from %s not applied (will retry next round): %s",
                             session.peer_device_id, type(exc).__name__)
                raise self._abort(session, "apply_failed", type(exc).__name__)
            if live:
                result.parked_retry_due = True
            result.received += len(items)
            result.applied += len(todo) - applied.skipped
            result.emitted += applied.emitted
            result.tables |= set(applied.tables)
            if applied.clock_ahead:
                result.clock_ahead_seen = True
                dev_ahead = {}
                for origin, ahead in applied.clock_ahead:
                    dev_id = origin.split(":")[0]
                    if dev_id not in dev_ahead or ahead > dev_ahead[dev_id][1]:
                        dev_ahead[dev_id] = (origin, ahead)
                for dev_id, (origin, ahead) in dev_ahead.items():
                    minutes = max(1, round(ahead / 60000))
                    with self._lock:
                        self._peer(dev_id)["clock_ahead"] = {"ahead_ms": ahead, "minutes": minutes, "seen_at": time.time()}
                    self._event("clock_ahead", origin=origin, device_id=dev_id,
                                name=self._member_name(dev_id), ahead_ms=ahead)
            if applied.parked:
                self._event("parked", count=applied.parked)
            session.send({"t": F_ACK, "vectors": self.own_vectors()})

    @staticmethod
    def _already_here(item: dict, mine: dict) -> bool:
        """At or below this PC's vector for its stream: applied in an earlier batch or session,
        so it is dropped without opening a transaction (C2). A vector only counts changes held
        without a gap. Anything malformed goes on to sync_apply, which rejects it."""
        seq = item.get("origin_seq")
        origin = item.get("origin")
        if not isinstance(seq, int) or isinstance(seq, bool) or not isinstance(origin, str):
            return False
        return seq <= mine.get(origin, 0)

    def _apply(self, which: str, items: list, retry_parked: bool = True):
        with self._apply_locks[which]:
            if self._mode() == "live":
                if retry_parked:
                    return self.db.apply_changes(which, items, admin_pubkey=self.admin_pubkey)
                return self.db.apply_changes(which, items, admin_pubkey=self.admin_pubkey, retry_parked=False)
            return self.shadow_apply(which, items)

    def _wait_for_lock(self, attempt: int, what: str, peer: str) -> bool:
        """Logs and sleeps before retry ``attempt`` (1-based) of something that hit a locked
        database (C3). False when there are no tries left or the engine is stopping."""
        if attempt > LOCK_RETRIES or self._stop.is_set():
            return False
        self._count("lock_waits")
        _log.info("%s for %s waited for a locked database (try %d of %d)", what, peer, attempt, LOCK_RETRIES)
        return not self._stop.wait(random.uniform(*LOCK_RETRY_DELAY_SECONDS))

    def _apply_waiting(self, session: Session, which: str, items: list, retry_parked: bool = True):
        """``_apply``, retried in the same session while the database is locked by another
        writer (C3). The batch was rolled back each time, so retrying it is safe."""
        attempt = 0
        while True:
            try:
                return self._apply(which, items, retry_parked=retry_parked)
            except Exception as exc:
                attempt += 1
                if not _is_locked(exc) or not self._wait_for_lock(attempt, "batch", session.peer_device_id):
                    raise

    def _parked_work_waiting(self) -> bool:
        """Anything parked in either DB file, or a rawPayload.db re-pointing job left (C5).
        Read on the kept-open connections, so a session with nothing parked costs three
        one-row reads."""
        from sera_sync import apply as sync_apply
        from sera_sync import capture as sync_capture
        for which in DBS:
            with self._conn(which) as conn:
                if conn.execute("SELECT 1 FROM _sync_parked LIMIT 1").fetchone() is not None:
                    return True
        with self._conn("master") as conn:
            jobs = sync_capture._meta(conn, sync_apply.REPOINT_META_KEY)
        return bool(jobs) and jobs.strip() != "[]"

    def _retry_parked_after_session(self, result: SessionResult) -> None:
        """Retries parked changes once after a session that applied batches with
        ``retry_parked=False`` (C5). A failure leaves them parked for the next session."""
        retry = getattr(self.db, "retry_parked_changes", None)
        if retry is None:
            return
        try:
            if not self._parked_work_waiting():
                return
            attempt = 0
            while True:
                try:
                    with self._apply_locks["master"]:
                        r = retry(admin_pubkey=self.admin_pubkey)
                    break
                except Exception as exc:
                    attempt += 1
                    if not _is_locked(exc) or not self._wait_for_lock(attempt, "parked retry", result.device_id):
                        raise
        except Exception as exc:
            _log.warning("parked changes not retried after the session with %s (the next one will): %s",
                         result.device_id, type(exc).__name__)
            return
        result.tables |= set(r.tables)
        result.emitted += r.emitted
        if r.unparked:
            _log.info("%d parked changes applied after the session with %s", r.unparked, result.device_id)

    def _store_peer_vectors(self, device_id: str, vectors: dict) -> None:
        from sera_sync import compaction as sync_compaction
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            with self._conn("master") as conn:
                sync_compaction.note_peer_seen(conn, device_id, now)
        except Exception:
            _log.exception("could not record the session with %s", device_id)
        for which in DBS:
            rows = [(device_id, s, v, now) for s, v in vectors.items() if stream_db(s) == which]
            if not rows:
                continue
            attempt = 0
            while True:
                try:
                    with self._conn(which) as conn:
                        conn.execute("BEGIN IMMEDIATE")
                        try:
                            conn.executemany(
                                "INSERT INTO _sync_peer_vectors(device_id, origin, max_seq, seen_at) VALUES (?, ?, ?, ?) "
                                "ON CONFLICT(device_id, origin) DO UPDATE SET max_seq = excluded.max_seq, "
                                "seen_at = excluded.seen_at", rows)
                            conn.execute("COMMIT")
                        except BaseException:
                            conn.execute("ROLLBACK")
                            raise
                    break
                except Exception as exc:
                    attempt += 1
                    if _is_locked(exc) and self._wait_for_lock(attempt, "storing the vectors", device_id):
                        continue
                    _log.exception("could not store the vectors of %s", device_id)
                    break

    # ------------------------------------------------------------ peer digest exchange (P3-7a)

    def _should_request_digest(self, dev: str, peer: dict) -> bool:
        if self._mode() != "shadow" or self.shadow_apply is None:
            return False
        if peer.get("mode") != "shadow" or not peer.get("digest"):
            return False
        last = self._digest_last.get(dev)
        if last is not None and time.monotonic() - last < DIGEST_MIN_INTERVAL_SECONDS:
            return False
        return True

    def _replica_snapshot_with_timeout(self):
        """``(vectors, digest)`` of this PC's shadow replica (``sync_shadow.replica_snapshot``),
        computed off this thread with a bounded wait -- "computing a digest must not block the
        session past its timeouts" (P3-7a). Returns None on timeout or any read failure; the
        background thread (if still running) is abandoned, not joined further."""
        from sera_sync import shadow as sync_shadow
        outcome: dict = {}
        done = threading.Event()

        def work():
            try:
                outcome["value"] = sync_shadow.replica_snapshot(self.app_dir, self.db.hex_key)
            except Exception as exc:
                outcome["error"] = exc
            finally:
                done.set()

        threading.Thread(target=work, name="sera-sync-digest", daemon=True).start()
        if not done.wait(DIGEST_COMPUTE_TIMEOUT):
            return None
        if "error" in outcome:
            _log.warning("could not compute the shadow replica digest: %s", outcome["error"])
            return None
        return outcome.get("value")

    def _seconds_since_last_seal(self) -> Optional[int]:
        if self._last_local_change_at is None:
            return None
        return int(time.time() - self._last_local_change_at)

    def _answer_digest_request(self, session: Session) -> None:
        """Replies to a peer's ``digest_request`` with this PC's own replica vectors + digest,
        or ``busy`` if mode/replica aren't ready or the read didn't finish in time."""
        snap = self._replica_snapshot_with_timeout() if self._mode() == "shadow" and self.shadow_apply else None
        if snap is None:
            session.send({"t": F_DIGEST_REPLY, "busy": True})
            return
        vectors, digest = snap
        session.send({"t": F_DIGEST_REPLY, "vectors": vectors, "digest": digest})

    def _run_digest_exchange(self, session: Session, peer: dict, dev: str) -> None:
        """Initiator side: request the peer's replica digest and log the comparison. A no-op
        unless both PCs are in mode shadow and both advertised ``digest: true`` in HELLO, and not
        more than once per peer every ``DIGEST_MIN_INTERVAL_SECONDS``."""
        if not self._should_request_digest(dev, peer):
            return
        self._digest_last[dev] = time.monotonic()
        from sera_sync import shadow as sync_shadow
        name = self._member_name(dev)
        session.send({"t": F_DIGEST_REQUEST})
        frame = self._recv(session, wait=ACK_WAIT_SECONDS, expect=(F_DIGEST_REPLY,))
        if frame.get("busy"):
            sync_shadow.log_peer_digest_check(self.app_dir, name, "skipped", "peer busy")
            self._event("digest_checked", device_id=dev, name=name, ok=None, skipped=True)
            return
        peer_vectors = _valid_vectors(frame.get("vectors"))
        peer_digest = frame.get("digest")
        if peer_vectors is None or not isinstance(peer_digest, str) or len(peer_digest) != 64 or not _is_hex(peer_digest):
            # Malformed reply: best-effort check, never fatal to the session itself, but still
            # worth a line so a buggy/half-built peer build is visible (review finding #2, P3-7a).
            sync_shadow.log_peer_digest_check(self.app_dir, name, "skipped", "malformed reply")
            self._event("digest_checked", device_id=dev, name=name, ok=None, skipped=True)
            return
        snap = self._replica_snapshot_with_timeout()
        if snap is None:
            sync_shadow.log_peer_digest_check(self.app_dir, name, "skipped", "could not read own replica in time")
            self._event("digest_checked", device_id=dev, name=name, ok=None, skipped=True)
            return
        own_vectors, own_digest = snap
        since = self._seconds_since_last_seal()
        since_text = f"{since}s since last local seal" if since is not None else "no local seal yet"
        if own_vectors != peer_vectors:
            # Either a genuine race (a replica moved between the reply and this comparison) or
            # this session simply didn't leave both PCs fully caught up with each other this
            # round (a parked change, a stalled stream, a batch limit) -- "differ" doesn't claim
            # to know which, unlike the earlier wording "vectors moved" (review finding #1, P3-7a).
            sync_shadow.log_peer_digest_check(self.app_dir, name, "skipped", f"vectors differ ({since_text})")
            self._event("digest_checked", device_id=dev, name=name, ok=None, skipped=True)
            return
        convergence = sync_shadow.convergence_check(self.device_id, own_digest, {dev: peer_digest})
        status = "OK" if convergence.ok else "MISMATCH"
        sync_shadow.log_peer_digest_check(self.app_dir, name, status, since_text)
        self._event("digest_checked", device_id=dev, name=name, ok=convergence.ok, skipped=False)

    # ------------------------------------------------------------ catch-up (P4-4)

    def _own_streams(self) -> list:
        return [self.device_id + _STREAM_SUFFIX[w] for w in DBS]

    def _maybe_catch_up(self, device_id: str, peer_vectors: dict) -> bool:
        """``device_id`` said this PC is below its compaction floor. If it has all of this PC's
        own changes (its final vectors), download a snapshot from it on a background thread.
        Returns True if a download was started."""
        from sera_sync import compaction as sync_compaction
        if self._mode() != "live" or sync_compaction.has_pending_catch_up(self.app_dir):
            return False
        own = {s: v for s, v in self.own_vectors().items() if s in self._own_streams()}
        missing = {s: v for s, v in own.items() if peer_vectors.get(s, 0) < v}
        if missing:
            _log.warning("PC %s says this PC needs a snapshot; waiting until it has all of this PC's "
                         "own changes first", self._member_name(device_id))
            return False
        with self._lock:
            if self._catch_up_thread is not None and self._catch_up_thread.is_alive():
                return False
            t = threading.Thread(target=self._catch_up, args=(device_id, own),
                                 name="sera-sync-catchup", daemon=True)
            self._catch_up_thread = t
        t.start()
        return True

    def _open_session_to(self, device_id: str) -> Session:
        last = None
        for ip, port in self.connect_order(device_id)[:MAX_ADDRESSES_PER_ROUND]:
            try:
                return self._connect_fn(ip, port, device_id)
            except TransportError as exc:
                last = exc
        raise TransportError("PC %s is not reachable (%s)" % (device_id[:8], type(last).__name__ if last else "no address"))

    def _catch_up(self, device_id: str, own: dict) -> None:
        from sera_sync import compaction as sync_compaction
        name = self._member_name(device_id)
        try:
            sync_compaction.download_catch_up(self.app_dir, self.db.hex_key,
                                              lambda: self._open_session_to(device_id), device_id, own)
        except Exception as exc:
            _log.warning("catch-up snapshot from PC %s failed: %s", name, exc)
            self._event("catch_up_failed", device_id=device_id, name=name, reason=str(exc))
            return
        self._event("catch_up_staged", device_id=device_id, name=name)

    # ------------------------------------------------------------ stuck streams

    def _check_stalls(self, now: Optional[float] = None) -> list:
        """Streams where this PC holds changes beyond a missing one. Reported after STALL_SECONDS."""
        now = time.monotonic() if now is None else now
        seen = {}
        for which in DBS:
            with self._conn(which) as conn:
                vec = dict(conn.execute("SELECT origin, max_seq FROM _sync_vector").fetchall())
                for origin, top in conn.execute("SELECT origin, MAX(origin_seq) FROM _sync_changes GROUP BY origin"):
                    at = vec.get(origin, 0)
                    if top > at:
                        seen[origin] = (at, top)
        stalled = []
        with self._lock:
            for origin in list(self._gaps):
                if origin not in seen or self._gaps[origin][0] != seen[origin][0]:
                    del self._gaps[origin]
            for origin, (at, top) in seen.items():
                first = self._gaps.get(origin, (at, now, top))[1]
                self._gaps[origin] = (at, first, top)
                if now - first >= STALL_SECONDS:
                    stalled.append({"stream": origin, "device_id": origin.split(":")[0],
                                    "waiting_for": at + 1, "have_up_to": top,
                                    "stuck_seconds": int(now - first)})
        for s in stalled:
            key = (s["stream"], s["waiting_for"])
            with self._lock:
                new = key not in self._stall_reported
                self._stall_reported.add(key)
            if new:
                s["name"] = self._member_name(s["device_id"])
                _log.warning("changes from PC %s are stuck: waiting for #%d, holding up to #%d",
                             s["name"], s["waiting_for"], s["have_up_to"])
                self._event("stalled", **s)
        return stalled

    def stalled_streams(self) -> list:
        """Streams stuck at a gap for at least ``STALL_SECONDS`` (for the panel, P3-8)."""
        return self._check_stalls()

    # ------------------------------------------------------------ pokes

    def handle_poke(self, data, sender_ip: Optional[str] = None) -> bool:
        """A poke datagram arrived. Schedules a session with that member within ``poke_debounce``."""
        poke = parse_poke(data)
        if poke is None or poke["office"] != self.office_tag:
            return False
        dev = poke["dev"]
        if dev == self.device_id or not self._is_member(dev):
            return False
        self._clear_unreachable(dev)    # it just reached us: end its back-off (A4)
        with self._cond:
            if not self._running:
                return False
            if dev not in self._poke_due:
                self._poke_due[dev] = time.monotonic() + self.poke_debounce
                self._cond.notify_all()
        return True

    def notify_local_change(self, *_args) -> None:
        """Call after a local seal produced changes (it runs on the writer's thread, maybe the UI
        thread): wakes the poke sender, which pokes the members. Bursts are coalesced. Also
        records when the last local seal happened, for the P3-7a digest-check log line. Only for
        this PC's own edits -- a merge decision made while applying a remote batch wakes the poke
        sender too (``_finish``), but through ``_wake_poke_sender`` directly, since that isn't
        this PC's own edit (review finding #3, P3-7a)."""
        self._last_local_change_at = time.time()
        self.refresh_fingerprint_soon()
        self._wake_poke_sender()

    def refresh_fingerprint_soon(self) -> None:
        """Lean Sync Q3: the scheduler recomputes the fingerprint at its next wake-up (now)."""
        self._fp_soon = True
        try:
            with self._cond:
                self._cond.notify_all()
        except Exception:
            pass

    @staticmethod
    def _fp_interval() -> float:
        return FINGERPRINT_SAFETY_SECONDS if LEAN_EVENT_FINGERPRINT else FINGERPRINT_REFRESH_SECONDS

    def _wake_poke_sender(self) -> None:
        if self._running:
            self._poke_out.set()

    def _poke_send_loop(self) -> None:
        while not self._stop.is_set():
            if not self._poke_out.wait(0.5):
                continue
            self._poke_out.clear()
            if self._stop.is_set():
                return
            try:
                self._send_pokes()
            except Exception:
                _log.exception("could not send sync pokes")
            self._stop.wait(POKE_MIN_GAP_SECONDS)

    def _poke_destinations(self) -> list:
        with self._lock:
            if self._poke_dests and time.monotonic() - self._poke_dests_at < 30.0:
                return list(self._poke_dests)
        dests = []
        others = [d for d in sorted(self.transport.members.device_ids) if d != self.device_id]
        for dev in self.round_targets(others):
            try:
                order = self.connect_order(dev)
            except Exception:
                continue
            if order:
                ip, port = order[0]
                dests.append((ip, int(self._poke_port_for(dev, port))))
        with self._lock:
            self._poke_dests, self._poke_dests_at = dests, time.monotonic()
        return dests

    def _send_pokes(self) -> None:
        payload = make_poke(self.office_tag, self.device_id)
        sock = self._poke_socket()
        if sock is None:
            return
        for addr in self._poke_destinations():
            try:
                sock.sendto(payload, addr)
            except OSError:
                pass

    def _poke_socket(self) -> Optional[socket.socket]:
        with self._lock:
            if self._poke_sock is None:
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    s.bind(("0.0.0.0", 0))
                    self._poke_sock = s
                except OSError:
                    return None
            return self._poke_sock

    def _poke_listen_loop(self, sock: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(MAX_POKE_BYTES + 1)
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    break
                time.sleep(0.1)
                continue
            self.handle_poke(data, addr[0])

    # ------------------------------------------------------------ scheduler

    def start(self) -> None:
        """Starts the scheduler (and the poke listener if ``poke_listen`` was given). Idempotent."""
        with self._cond:
            if self._running:
                return
            self._stop.clear()
            self._running = True
        if self._poke_listen is not None:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.bind(tuple(self._poke_listen))
                s.settimeout(0.5)
            except OSError:
                s.close()
                with self._cond:
                    self._running = False
                raise
            with self._lock:
                if self._poke_sock is not None:
                    self._poke_sock.close()
                self._poke_sock = s
            self._poke_thread = threading.Thread(target=self._poke_listen_loop, args=(s,),
                                                 name="sera-sync-poke", daemon=True)
            self._poke_thread.start()
        self._poke_sender = threading.Thread(target=self._poke_send_loop, name="sera-sync-poke-out", daemon=True)
        self._poke_sender.start()
        self._thread = threading.Thread(target=self._schedule_loop, name="sera-sync-scheduler", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        with self._cond:
            self._running = False
            self._stop.set()
            self._cond.notify_all()
        self._fingerprint = None
        self._fp_master = None
        self._poke_out.set()
        with self._lock:
            sock, self._poke_sock = self._poke_sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        for t in (self._thread, self._poke_thread, self._poke_sender):
            if t is not None and t is not threading.current_thread():
                t.join(timeout)
        self._thread = self._poke_thread = self._poke_sender = None
        self._poke_out.clear()
        # The scheduler closed its connections on the way out; retire any other thread's (A2).
        self._conn_gen += 1
        if not self._keeping():
            self._close_thread_conns()

    @property
    def running(self) -> bool:
        return self._running

    def _next_round_delay(self) -> float:
        return max(1.0, self.interval + self._rng.uniform(-self.jitter, self.jitter))

    def _schedule_loop(self) -> None:
        # The scheduler keeps its connections for its whole life; they close when it stops (A2).
        with self._keeping_conns():
            self._schedule_rounds()

    def _schedule_rounds(self) -> None:
        next_round = time.monotonic() + self._next_round_delay()
        self.refresh_fingerprint()
        next_fp = time.monotonic() + self._fp_interval()
        while True:
            with self._cond:
                while not self._stop.is_set():
                    now = time.monotonic()
                    if getattr(self, "_fp_soon", False):
                        next_fp = now
                    due = min([next_round, next_fp] + list(self._poke_due.values()))
                    if due <= now:
                        break
                    self._cond.wait(due - now)
                if self._stop.is_set():
                    return
                now = time.monotonic()
                poked = sorted(d for d, t in self._poke_due.items() if t <= now)
                for d in poked:
                    del self._poke_due[d]
            for dev in poked:
                self._safe_sync(dev)
            round_due = time.monotonic() >= next_round
            if poked or round_due or time.monotonic() >= next_fp:
                # Kept-open connections and the A3 memo make this a few PRAGMA reads when
                # nothing changed. Fresh right before the round, so a skip compares today's data.
                self._fp_soon = False
                self.refresh_fingerprint()
                next_fp = time.monotonic() + self._fp_interval()
            if round_due:
                next_round = time.monotonic() + self._next_round_delay()
                try:
                    members = self.round_targets(self.reachable_members())
                except Exception:
                    _log.exception("could not list members to sync with")
                    members = []
                now = time.monotonic()
                for dev in members:
                    if self._stop.is_set():
                        return
                    if self._timer_skips(dev, now):
                        self._count("backed_off")
                        continue
                    if self._in_sync_skips(dev, now):
                        self._count("in_sync")
                        continue
                    self._safe_sync(dev)
                    # Data that session moved changes this PC's fingerprint: compare the next PC
                    # against the new one.
                    self.refresh_fingerprint()
                # The stall check scans the change log: only when changes arrived since the last
                # one, or while a gap is still being timed (A5).
                if self._stalls_due or self._gaps:
                    self._stalls_due = False
                    self._count("stall_checks")
                    try:
                        self._check_stalls()
                    except Exception:
                        self._stalls_due = True
                        _log.exception("stuck-stream check failed")
                try:
                    self._log_activity()
                except Exception:
                    _log.exception("could not log sync activity")
                if not self._stop.is_set() and self._mode() == "live":
                    self._maybe_compact()

    def _safe_sync(self, device_id: str) -> None:
        try:
            self.sync_with(device_id)
        except Exception:
            _log.exception("scheduled sync with %s failed", device_id)
