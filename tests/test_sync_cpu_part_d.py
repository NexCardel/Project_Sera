"""Sync CPU blueprint Part D (docs/Blueprint/sync-cpu-blueprint.md): know what a PC lacks
without scanning the change log. Only streams where this PC holds more than the peer's vector
are read at all (D1, ``held_tops``); those are read with range reads on ``(origin, origin_seq)``
and merged across streams in HLC order (D2). Changes held past a gap are still sent.

Engine tests use real harness nodes on 127.0.0.1. tmp_path only; invented data only.
"""

import json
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


def _add_clients(node, n, prefix):
    node.write(lambda conn: conn.executemany(
        "INSERT INTO clients (notes, is_archived, created_at, updated_at, client_id_token) "
        "VALUES ('n', 0, '2026-09-25T10:00:00Z', '2026-09-25T10:00:00Z', ?)",
        [(f"{prefix}-{i:05d}",) for i in range(n)]))


def _changes(node, where="1=1", args=()):
    with node.open_db() as c:
        rows = c.execute(f"SELECT {_COLS} FROM _sync_changes WHERE {where} "
                         "ORDER BY hlc, origin, origin_seq", args).fetchall()
    return [dict(zip(_COLS.split(", "), r)) for r in rows]


def _all_batches(engine, vec="{}"):
    cursor, batches = None, []
    while True:
        items, cursor = engine._next_batch("master", vec, cursor)
        if not items:
            return batches, cursor
        batches.append(items)


def _mstream(node):
    return node.device_id + ":m"


# ---------------------------------------------------------------- D1

@windows_only
def test_held_tops_count_changes_past_a_gap(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    _add_clients(n0, 3, "G")
    s = _mstream(n0)
    mine = _changes(n0, "origin = ?", (s,))
    assert [c["origin_seq"] for c in mine] == [1, 2, 3]
    n1.db.apply_changes("master", [mine[0], mine[2]])           # #2 missing
    assert n1.engine.own_vectors()[s] == 1
    assert n1.engine.held_tops("master")[s] == 3
    with n1.engine._keeping_conns():
        assert n1.engine.held_tops("master")[s] == 3            # cached path
        assert n1.engine.held_tops("master")[s] == 3


@windows_only
def test_a_change_held_past_a_gap_is_still_forwarded(cluster):
    """The peer's vector equals ours, but we hold a later change it lacks: it must be sent."""
    h = cluster(3)
    n0, n1, n2 = h.nodes
    _add_clients(n0, 3, "F")
    s = _mstream(n0)
    mine = _changes(n0, "origin = ?", (s,))
    n1.db.apply_changes("master", [mine[0], mine[2]])
    n2.db.apply_changes("master", [mine[0]])
    assert n1.engine.own_vectors()[s] == n2.engine.own_vectors()[s] == 1
    r = n1.sync_with(n2)
    assert r.ok
    with n2.open_db() as c:
        assert c.execute("SELECT 1 FROM _sync_changes WHERE origin = ? AND origin_seq = 3", (s,)).fetchone()


@windows_only
def test_a_peer_that_is_up_to_date_costs_no_change_log_read(cluster, monkeypatch):
    h = cluster(2)
    n0, n1 = h.nodes
    _add_clients(n0, 4, "U")
    assert n0.sync_with(n1).ok
    fills = []
    real = sync_engine._SendCursor.fill
    monkeypatch.setattr(sync_engine._SendCursor, "fill", lambda self, *a: fills.append(a[0]) or real(self, *a))
    r = n0.sync_with(n1)
    assert r.ok and r.sent == 0
    assert fills == []
    # And a peer that lacks something reads only that stream.
    _add_clients(n0, 2, "U2")
    r = n0.sync_with(n1)
    assert r.ok and r.sent == 2
    assert set(fills) == {_mstream(n0)}


# ---------------------------------------------------------------- D2

@windows_only
def test_batches_merge_streams_in_hlc_order(cluster, monkeypatch):
    h = cluster(2)
    n0, n1 = h.nodes
    for i in range(3):                                          # interleave two streams on n0
        _add_clients(n0, 3, f"A{i}")
        _add_clients(n1, 2, f"B{i}")
        assert n1.sync_with(n0).ok
    monkeypatch.setattr(sync_engine, "MAX_BATCH_CHANGES", 4)   # many refills, several per stream
    batches, _ = _all_batches(n0.engine)
    got = [(i["hlc"], i["origin"], i["origin_seq"]) for b in batches for i in b]
    assert all(len(b) <= 4 for b in batches)
    assert got == sorted(got)
    expected = [(c["hlc"], c["origin"], c["origin_seq"]) for c in _changes(n0)]
    assert got == expected
    assert {o for _, o, _ in got} == {_mstream(n0), _mstream(n1)}


@windows_only
def test_only_what_is_above_the_peer_vector_is_read(cluster):
    h = cluster(2)
    n0, _ = h.nodes
    _add_clients(n0, 6, "V")
    s = _mstream(n0)
    batches, _ = _all_batches(n0.engine, json.dumps({s: 4}))
    assert [i["origin_seq"] for b in batches for i in b] == [5, 6]


@windows_only
def test_an_ack_narrows_what_is_still_sent(cluster, monkeypatch):
    h = cluster(2)
    n0, _ = h.nodes
    _add_clients(n0, 10, "N")
    s = _mstream(n0)
    monkeypatch.setattr(sync_engine, "MAX_BATCH_CHANGES", 3)
    items, cursor = n0.engine._next_batch("master", "{}", None)
    assert [i["origin_seq"] for i in items] == [1, 2, 3]
    # The peer reports it already has up to #7 (got it from another PC meanwhile).
    items, cursor = n0.engine._next_batch("master", json.dumps({s: 7}), cursor)
    assert [i["origin_seq"] for i in items] == [8, 9, 10]
    items, cursor = n0.engine._next_batch("master", json.dumps({s: 7}), cursor)
    assert items == []


@windows_only
def test_change_log_reads_use_the_origin_index(cluster):
    """Neither the stream list nor the range read scans the change log table."""
    h = cluster(1)
    n0 = h.nodes[0]
    _add_clients(n0, 3, "Q")
    tops_sql = ("WITH RECURSIVE o(origin) AS ("
                " SELECT (SELECT MIN(origin) FROM _sync_changes)"
                " UNION ALL SELECT (SELECT MIN(origin) FROM _sync_changes WHERE origin > o.origin)"
                " FROM o WHERE o.origin IS NOT NULL) "
                "SELECT origin, (SELECT MAX(origin_seq) FROM _sync_changes c WHERE c.origin = o.origin) "
                "FROM o WHERE origin IS NOT NULL")
    range_sql = ("SELECT origin, origin_seq, hlc, tbl, row_key, op, data, sig FROM _sync_changes "
                 "WHERE origin = ? AND origin_seq > ? ORDER BY origin_seq LIMIT ?")
    with n0.open_db() as c:
        for sql, args in ((tops_sql, ()), (range_sql, ("x:m", 0, 10))):
            plan = [r[-1] for r in c.execute("EXPLAIN QUERY PLAN " + sql, args)]
            assert not any(p.startswith(("SCAN _sync_changes", "SCAN c")) for p in plan), plan
            assert any(p.startswith(("SEARCH _sync_changes", "SEARCH c")) and "sqlite_autoindex__sync_changes" in p
                       for p in plan), plan
