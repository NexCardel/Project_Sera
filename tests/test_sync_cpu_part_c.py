"""Sync CPU blueprint Part C (docs/Blueprint/sync-cpu-blueprint.md): send and apply each change
once. The sender narrows what it still sends by every ACK's vectors (C1); the receiver drops
changes at or below its own vector without opening a transaction (C2); a batch or the vector
store that hits a locked database waits and retries in the same session (C3); parked changes
are retried once per session instead of after every batch (C5).

Engine tests use real harness nodes on 127.0.0.1. tmp_path only; invented data only.
"""

import sys

import pytest

from sera_sync import engine as sync_engine

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")

_COLS = "origin, origin_seq, hlc, tbl, row_key, op, data, sig"


@pytest.fixture
def cluster(tmp_path):
    made = []

    def make(n=2):
        from tests.sync_harness import SyncHarness
        h = SyncHarness(num_nodes=n, base_dir=tmp_path / f"h{len(made)}")
        made.append(h)
        return h
    yield make
    for h in made:
        for node in h.nodes:
            if node.engine is not None and node.engine.running:
                node.engine.stop()
        h.close()


@pytest.fixture
def no_lock_delay(monkeypatch):
    monkeypatch.setattr(sync_engine, "LOCK_RETRY_DELAY_SECONDS", (0.0, 0.0))


def _add_clients(node, n, prefix, with_value=False):
    def fn(conn):
        for i in range(n):
            cur = conn.execute(
                "INSERT INTO clients (notes, is_archived, created_at, updated_at, client_id_token) "
                "VALUES ('n', 0, '2026-09-25T10:00:00Z', '2026-09-25T10:00:00Z', ?)", (f"{prefix}-{i:05d}",))
            if with_value:
                conn.execute("INSERT OR IGNORE INTO client_values (client_id, column_id, value) VALUES (?, 1, ?)",
                             (cur.lastrowid, f"V{prefix}{i}"))
    node.write(fn)


def _count(node, prefix):
    with node.open_db() as c:
        return c.execute("SELECT count(*) FROM clients WHERE client_id_token LIKE ?", (prefix + "-%",)).fetchone()[0]


def _changes(node, where="1=1"):
    with node.open_db() as c:
        rows = c.execute(f"SELECT {_COLS} FROM _sync_changes WHERE {where} "
                         "ORDER BY hlc, origin, origin_seq").fetchall()
    return [dict(zip(_COLS.split(", "), r)) for r in rows]


def _locked_error():
    import sqlcipher3.dbapi2 as sqlite3
    return sqlite3.OperationalError("database is locked")


# ---------------------------------------------------------------- helpers (unit)

def test_merge_ack_vectors_only_raises():
    theirs = {"a" * 32 + ":m": 5, "b" * 32 + ":m": 9}
    moved = sync_engine.SyncEngine._merge_ack_vectors(
        theirs, {"a" * 32 + ":m": 7, "b" * 32 + ":m": 3, "c" * 32 + ":r": 2})
    assert moved
    assert theirs == {"a" * 32 + ":m": 7, "b" * 32 + ":m": 9, "c" * 32 + ":r": 2}
    assert not sync_engine.SyncEngine._merge_ack_vectors(theirs, {"a" * 32 + ":m": 1})
    assert not sync_engine.SyncEngine._merge_ack_vectors(theirs, None)
    assert not sync_engine.SyncEngine._merge_ack_vectors(theirs, "junk")


def test_already_here_uses_the_vector_and_leaves_malformed_items_to_apply():
    here = sync_engine.SyncEngine._already_here
    mine = {"s:m": 10}
    assert here({"origin": "s:m", "origin_seq": 10}, mine)
    assert not here({"origin": "s:m", "origin_seq": 11}, mine)
    assert not here({"origin": "t:m", "origin_seq": 1}, mine)
    assert not here({"origin": "s:m", "origin_seq": "3"}, mine)
    assert not here({"origin": "s:m", "origin_seq": True}, mine)
    assert not here({"origin_seq": 1}, mine)


def test_is_locked_only_for_operational_lock_errors():
    import sqlcipher3.dbapi2 as sqlite3
    assert sync_engine._is_locked(sqlite3.OperationalError("database is locked"))
    assert sync_engine._is_locked(sqlite3.OperationalError("database table is locked"))
    assert not sync_engine._is_locked(sqlite3.OperationalError("disk I/O error"))
    assert not sync_engine._is_locked(RuntimeError("database is locked"))


# ---------------------------------------------------------------- C1

@windows_only
def test_sender_stops_sending_what_the_peer_got_elsewhere(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    _add_clients(n0, 1200, "C1")                  # several batches of <= 500
    everything = _changes(n0)
    real = n1.db.apply_changes
    calls = []

    def first_batch_then_the_rest_from_elsewhere(which, changes, **kw):
        r = real(which, changes, **kw)
        calls.append(len(changes))
        if len(calls) == 1:
            # As if another PC delivered the rest while this session was running.
            real("master", [c for c in everything if c not in changes])
        return r

    n1.db.apply_changes = first_batch_then_the_rest_from_elsewhere
    r = n0.sync_with(n1)
    n1.db.apply_changes = real
    assert r.ok
    assert len(calls) == 1
    assert r.sent == calls[0] < 1200               # the rest was never sent
    assert _count(n1, "C1") == 1200


# ---------------------------------------------------------------- C2

@windows_only
def test_changes_already_here_are_dropped_without_applying(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    _add_clients(n0, 3, "C2")
    assert n1.sync_with(n0).ok
    assert _count(n1, "C2") == 3

    # n0 believes n1 has nothing (e.g. a stale view), so it sends everything again.
    check = n0.engine._check_hello

    def forget_their_vectors(session, hello, mine):
        peer = check(session, hello, mine)
        peer["vectors"] = {}
        return peer
    n0.engine._check_hello = forget_their_vectors
    real = n1.db.apply_changes
    calls = []
    n1.db.apply_changes = lambda *a, **kw: calls.append(a) or real(*a, **kw)
    before = n1.engine._activity["already_here"]

    r = n1.sync_with(n0)
    n1.db.apply_changes = real
    assert r.ok and r.received >= 3 and r.applied == 0
    assert calls == []                             # no transaction opened
    assert n1.engine._activity["already_here"] - before == r.received
    assert _count(n1, "C2") == 3


# ---------------------------------------------------------------- C3

@windows_only
def test_locked_database_is_waited_for_in_the_same_session(cluster, no_lock_delay):
    h = cluster(2)
    n0, n1 = h.nodes
    _add_clients(n0, 3, "C3")
    real = n1.db.apply_changes
    fails = {"n": 2}

    def locked_twice(*a, **kw):
        if fails["n"]:
            fails["n"] -= 1
            raise _locked_error()
        return real(*a, **kw)

    n1.db.apply_changes = locked_twice
    before = n1.engine._activity["lock_waits"]
    r = n1.sync_with(n0)
    n1.db.apply_changes = real
    assert r.ok, r.error
    assert n1.engine._activity["lock_waits"] - before == 2
    assert _count(n1, "C3") == 3


@windows_only
def test_locked_database_gives_up_after_the_retries(cluster, no_lock_delay):
    h = cluster(2)
    n0, n1 = h.nodes
    _add_clients(n0, 3, "C3X")
    real = n1.db.apply_changes
    tries = []

    def always_locked(*a, **kw):
        tries.append(1)
        raise _locked_error()

    n1.db.apply_changes = always_locked
    r = n1.sync_with(n0)
    n1.db.apply_changes = real
    assert r.error == "apply_failed"
    assert len(tries) == 1 + sync_engine.LOCK_RETRIES
    assert _count(n1, "C3X") == 0
    assert n1.sync_with(n0).ok                     # next round takes it
    assert _count(n1, "C3X") == 3


@windows_only
def test_storing_peer_vectors_waits_for_a_locked_database(cluster, no_lock_delay):
    h = cluster(2)
    n0, n1 = h.nodes
    eng = n1.engine
    real_conn = eng._conn
    fails = {"n": 1}

    class LockedOnce:
        def __init__(self, conn):
            self._c = conn

        def execute(self, sql, *a):
            if sql == "BEGIN IMMEDIATE" and fails["n"]:
                fails["n"] -= 1
                raise _locked_error()
            return self._c.execute(sql, *a)

        def __getattr__(self, name):
            return getattr(self._c, name)

    from contextlib import contextmanager

    @contextmanager
    def conn(which):
        with real_conn(which) as c:
            yield LockedOnce(c)

    eng._conn = conn
    try:
        eng._store_peer_vectors(n0.device_id, {n0.device_id + ":m": 4})
    finally:
        eng._conn = real_conn
    assert fails["n"] == 0
    with n1.open_db() as c:
        row = c.execute("SELECT max_seq FROM _sync_peer_vectors WHERE device_id = ? AND origin = ?",
                        (n0.device_id, n0.device_id + ":m")).fetchone()
    assert row == (4,)


# ---------------------------------------------------------------- C5

@windows_only
def test_parked_changes_are_retried_once_per_session(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    _add_clients(n0, 2, "C5", with_value=True)
    children = _changes(n0, "tbl != 'clients'")
    assert children
    r = n1.db.apply_changes("master", children)
    assert r.parked == len(children)               # their clients haven't arrived yet

    real_apply, real_retry = n1.db.apply_changes, n1.db.retry_parked_changes
    apply_kw, retries = [], []
    n1.db.apply_changes = lambda *a, **kw: apply_kw.append(kw) or real_apply(*a, **kw)
    n1.db.retry_parked_changes = lambda **kw: retries.append(kw) or real_retry(**kw)
    r = n1.sync_with(n0)
    n1.db.apply_changes, n1.db.retry_parked_changes = real_apply, real_retry
    assert r.ok, r.error
    assert apply_kw and all(kw.get("retry_parked") is False for kw in apply_kw)
    assert len(retries) == 1
    with n1.open_db() as c:
        assert c.execute("SELECT count(*) FROM _sync_parked").fetchone()[0] == 0
        got = {v for (v,) in c.execute("SELECT value FROM client_values WHERE value LIKE 'VC5%'")}
    assert got == {"VC50", "VC51"}


@windows_only
def test_no_parked_retry_when_nothing_is_parked(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    _add_clients(n0, 3, "C5N")
    real_retry = n1.db.retry_parked_changes
    retries = []
    n1.db.retry_parked_changes = lambda **kw: retries.append(kw) or real_retry(**kw)
    r = n1.sync_with(n0)
    n1.db.retry_parked_changes = real_retry
    assert r.ok and r.applied == 3
    assert retries == []
    assert _count(n1, "C5N") == 3


def test_apply_changes_default_still_retries_parked(tmp_path):
    """Direct callers of apply_changes (not the engine) keep today's behaviour."""
    import inspect
    import database
    sig = inspect.signature(database.SeraDatabase.apply_changes)
    assert sig.parameters["retry_parked"].default is True


def test_activity_line_reports_already_here_and_lock_waits(cluster):
    h = cluster(1)
    eng = h.nodes[0].engine
    eng._count("already_here", 7)
    eng._count("lock_waits", 2)
    line = eng._log_activity(force=True)
    assert line.endswith("skipped as in sync, 7 received already here, 2 lock waits")
