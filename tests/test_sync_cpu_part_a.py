"""Sync CPU blueprint Part A (docs/Blueprint/sync-cpu-blueprint.md): cheap beacon counts (A1),
one kept-open connection per thread (A2), own vectors kept in memory (A3), back-off for an
unreachable PC (A4) and the stall check once per round (A5).

Engine tests use real harness nodes on 127.0.0.1. tmp_path only; invented data only.
"""

import json
import sys
import threading
import time

import pytest

from sera_sync import engine as sync_engine

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")


# ---------------------------------------------------------------- helpers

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
        h.close()


def _add_clients(node, n, prefix):
    def fn(conn):
        conn.executemany(
            "INSERT INTO clients (notes, is_archived, created_at, updated_at, client_id_token) "
            "VALUES ('n', 0, '2026-09-25T10:00:00Z', '2026-09-25T10:00:00Z', ?)",
            [(f"{prefix}-{i:05d}",) for i in range(n)])
    node.write(fn)


def _db(tmp_path):
    import security
    from database import SeraDatabase
    salt_path = str(tmp_path / "test.salt")
    security.generate_and_save_salt(salt_path)
    hex_key = security.derive_key_hex("testpass123", security.load_salt(salt_path))
    return SeraDatabase(str(tmp_path / "master.db"), hex_key,
                        raw_db_path=str(tmp_path / "rawPayload.db"), defer_startup_maintenance=True)


# ---------------------------------------------------------------- A1 beacon counts

def test_tracker_dump_count_index_exists(tmp_path):
    db = _db(tmp_path)
    with db._connect_raw() as conn:
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert "idx_tracker_dump_method_created" in names


def test_sync_metrics_never_count_on_the_callers_thread(tmp_path, monkeypatch):
    db = _db(tmp_path)
    counted_on = []
    real = db._count_sync_metrics

    def spy():
        counted_on.append(threading.current_thread().name)
        return real()
    monkeypatch.setattr(db, "_count_sync_metrics", spy)

    first = db.get_sync_metrics()
    assert first["counted_at"] == 0.0                       # nothing counted yet: zeros at once
    deadline = time.monotonic() + 5.0
    while getattr(db, "_sync_metrics_cache", None) is None and time.monotonic() < deadline:
        time.sleep(0.02)
    assert counted_on == ["sera-sync-metrics"]
    assert db.get_sync_metrics()["counted_at"] > 0


def test_writes_no_longer_clear_the_metrics_cache(tmp_path, monkeypatch):
    db = _db(tmp_path)
    cached = db.get_sync_metrics(wait=True)
    db._bump_sync_revision_if_configured()
    started = []
    monkeypatch.setattr(threading, "Thread", lambda *a, **k: started.append(k) or pytest.fail("recount started"))
    assert db.get_sync_metrics() is cached
    assert started == []


def test_stale_metrics_returned_while_recounting(tmp_path):
    import database
    db = _db(tmp_path)
    cached = db.get_sync_metrics(wait=True)
    db._sync_metrics_cache_ts = time.time() - database.SYNC_METRICS_MAX_AGE_SEC - 1
    assert db.get_sync_metrics() is cached                  # old counts now, new ones later
    deadline = time.monotonic() + 5.0
    while db._sync_metrics_cache is cached and time.monotonic() < deadline:
        time.sleep(0.02)
    assert db._sync_metrics_cache is not cached


def test_beacon_carries_the_age_of_its_counts(tmp_path):
    from sera_sync.peer import SyncPeerService, SERA_SYNC_MAGIC

    class FakeDB:
        def get_sync_metrics(self):
            return {"client_count": 3, "tracker_count": 7, "timeline_count": 0,
                    "latest_timestamp": "", "counted_at": time.time() - 120}

        def get_setting(self, key, default=None):
            return default

    svc = SyncPeerService(db_path=str(tmp_path / "master.db"), salt_path=str(tmp_path / "s.salt"),
                          username="U", host_name="HOST-A", db=FakeDB(), enable_broadcast=False)
    body = json.loads(svc._beacon_payload())
    assert 119 <= body["counts_age"] <= 121

    listener = SyncPeerService(db_path=str(tmp_path / "m2.db"), salt_path=str(tmp_path / "s2.salt"),
                               username="L", host_name="HOST-L", enable_broadcast=False)
    listener._handle_beacon(json.dumps(body).encode("utf-8"), "192.168.1.9")
    peer = listener.get_peers()[0]
    assert peer["tracker_count"] == 7
    assert abs(peer["counted_at"] - (time.time() - 120)) < 5

    # An older build sends no counts_age: the time is unknown, not made up.
    del body["counts_age"]
    listener._handle_beacon(json.dumps(body).encode("utf-8"), "192.168.1.9")
    assert listener.get_peers()[0]["counted_at"] is None


# ---------------------------------------------------------------- A2 connections

@windows_only
def test_one_kept_open_connection_per_thread_during_a_session(cluster):
    h = cluster(1)
    eng = h.nodes[0].engine
    with eng._keeping_conns():
        with eng._conn("master") as a:
            pass
        with eng._conn("master") as b:
            pass
        assert a is b

        other = {}

        def run():
            with eng._keeping_conns():
                with eng._conn("master") as c:
                    other["conn"] = c
        t = threading.Thread(target=run)
        t.start()
        t.join()
        assert other["conn"] is not a
    with pytest.raises(Exception):
        a.execute("SELECT 1")                               # closed when the session ended


@windows_only
def test_nothing_holds_the_db_files_between_sessions(cluster):
    """Start-up swaps, go-live and restore move the DB files while the engine object exists."""
    import os
    h = cluster(2)
    n0, n1 = h.nodes
    assert n0.sync_with(n1).ok
    n0.engine.own_vectors()
    with n0.engine._conn("master"):
        pass
    n0.db.set_seal_listener(None)
    n0._db = None
    path = n0.engine.db.db_path
    os.replace(path, path + ".moved")                       # PermissionError if anything held it
    os.replace(path + ".moved", path)


@windows_only
def test_open_transaction_is_rolled_back_and_nested_use_gets_its_own_connection(cluster):
    h = cluster(1)
    eng = h.nodes[0].engine
    with eng._keeping_conns():
        with eng._conn("master") as outer:
            outer.execute("BEGIN IMMEDIATE")
            with eng._conn("master") as inner:
                assert inner is not outer
            assert outer.in_transaction                     # the nested block didn't end it
        assert not outer.in_transaction
        with eng._conn("master") as again:
            assert again is outer


@windows_only
def test_connection_that_raised_is_replaced(cluster):
    h = cluster(1)
    eng = h.nodes[0].engine
    with eng._keeping_conns():
        with eng._conn("master") as first:
            pass
        with pytest.raises(RuntimeError):
            with eng._conn("master"):
                raise RuntimeError("boom")
        with eng._conn("master") as second:
            assert second is not first


# ---------------------------------------------------------------- A3 own vectors

@windows_only
def test_own_vectors_follow_writes_by_other_connections(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    eng = n0.engine
    stream = n0.device_id + ":m"
    with eng._keeping_conns():
        before = eng.own_vectors()
        cached = eng._local.vectors["master"]
        assert eng.own_vectors() == before
        assert eng._local.vectors["master"] is cached       # unchanged file: no re-read

        _add_clients(n0, 3, "VEC")                          # sealed by SeraDatabase's own connection
        after = eng.own_vectors()
        assert after[stream] > before.get(stream, 0)
    assert eng.own_vectors() == after                       # outside a session: read directly

    assert n1.sync_with(n0).ok                              # applied on n1 by sync_apply's connection
    assert n1.engine.own_vectors()[stream] == after[stream]


# ---------------------------------------------------------------- A4 back-off

@windows_only
def test_unreachable_pc_is_backed_off_and_released(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    eng = n0.engine
    dev = n1.device_id
    h.partition(n0, n1)
    assert not n0.sync_with(n1).ok
    n_fail, failed_at, retry_at = eng._unreachable[dev]
    assert n_fail == 1 and retry_at - failed_at == pytest.approx(eng.interval * 2)
    assert eng._timer_skips(dev)
    assert not eng._timer_skips(dev, now=retry_at)          # due again after the wait

    for _ in range(10):
        n0.sync_with(n1)
    n_fail, failed_at, retry_at = eng._unreachable[dev]
    assert retry_at - failed_at == pytest.approx(sync_engine.UNREACHABLE_BACKOFF_MAX_SECONDS)

    # A beacon seen since the last failure ends the back-off.
    seen_ages = []
    eng._beacon_sighting = lambda d, max_age_seconds=60.0: seen_ages.append(max_age_seconds) or ("127.0.0.1", 1)
    assert not eng._timer_skips(dev)
    assert dev not in eng._unreachable
    assert seen_ages and seen_ages[0] < 60.0

    # ... and so does a successful session.
    eng._beacon_sighting = None
    n0.sync_with(n1)
    assert eng._timer_skips(dev)
    h.heal()
    assert n0.sync_with(n1).ok
    assert dev not in eng._unreachable


@windows_only
def test_poke_ends_the_back_off(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    eng = n0.engine
    eng._note_unreachable(n1.device_id)
    eng._running = True                                     # handle_poke only schedules while running
    try:
        assert eng.handle_poke(sync_engine.make_poke(eng.office_tag, n1.device_id))
    finally:
        eng._running = False
    assert n1.device_id not in eng._unreachable


# ---------------------------------------------------------------- Part E activity line

@windows_only
def test_activity_line_counts_sessions_that_moved_nothing(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    _add_clients(n0, 4, "ACT")
    assert n0.sync_with(n1).ok                              # moves 4 changes
    assert n0.sync_with(n1).ok                              # moves nothing: still counted
    eng = n0.engine
    assert eng._log_activity(now=eng._activity["since"] + 1) is None    # not due yet
    line = eng._log_activity(force=True)
    assert "2 sessions (2 dialled, 0 answered), 0 failed, 1 moved data, 4 sent" in line
    assert "2 sessions" not in eng._log_activity(force=True)            # counters start again


# ---------------------------------------------------------------- A5 stall checks

@windows_only
def test_stall_check_runs_once_per_round_not_per_session(cluster, monkeypatch):
    h = cluster(2)
    n0, n1 = h.nodes
    calls = []
    monkeypatch.setattr(n1.engine, "_check_stalls", lambda now=None: calls.append(1) or [])
    n1.engine._stalls_due = False
    _add_clients(n0, 2, "STALL")
    assert n0.sync_with(n1).ok
    assert n1.engine._stalls_due and calls == []            # flagged for the next round only
