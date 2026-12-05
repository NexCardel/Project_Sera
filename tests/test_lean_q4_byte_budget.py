"""Lean Sync Q4: one byte budget across all streams when reading changes to send.

Real harness nodes on 127.0.0.1. tmp_path only; invented data only.
"""

import sys

import pytest

from sera_sync import engine as sync_engine
from tests.test_sync_cpu_part_d import _add_clients, _all_batches, _changes, cluster  # noqa: F401

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")


def _add_fat_clients(node, n, prefix, note_bytes):
    node.write(lambda conn: conn.executemany(
        "INSERT INTO clients (notes, is_archived, created_at, updated_at, client_id_token) "
        "VALUES (?, 0, '2026-09-25T10:00:00Z', '2026-09-25T10:00:00Z', ?)",
        [("x" * note_bytes, f"{prefix}-{i:05d}") for i in range(n)]))


@windows_only
def test_read_ahead_stays_inside_one_budget_across_streams(cluster, monkeypatch):  # noqa: F811
    h = cluster(3)
    n0, n1, n2 = h.nodes
    _add_fat_clients(n1, 40, "B", 20_000)
    _add_fat_clients(n2, 40, "C", 20_000)
    assert n0.sync_with(n1).ok and n0.sync_with(n2).ok      # n0 now holds three streams

    peak = []
    real = sync_engine._SendCursor.fill

    def watch(self, *a, **kw):
        real(self, *a, **kw)
        peak.append(sum(len(r["data"] or "") for b in self.buf.values() for r in b))

    monkeypatch.setattr(sync_engine._SendCursor, "fill", watch)
    batches, _ = _all_batches(n0.engine)
    got = [(i["hlc"], i["origin"], i["origin_seq"]) for b in batches for i in b]
    assert got == [(c["hlc"], c["origin"], c["origin_seq"]) for c in _changes(n0)]   # nothing lost, HLC order
    assert max(peak) <= sync_engine.MAX_BATCH_BYTES + 3 * 21_000    # ~one frame, not 500 rows x streams
    for b in batches:
        assert sum(len(i["data"] or "") for i in b) <= sync_engine.MAX_BATCH_BYTES + 21_000


def test_a_row_bigger_than_the_budget_still_goes():
    cur = sync_engine._SendCursor({"o": 0})
    cur.fill("o", [{"origin": "o", "origin_seq": 1, "hlc": "h", "data": "x" * 10}], 500, complete=False)
    assert "o" not in cur.ended and cur.read_to["o"] == 1
    cur.fill("o", [], 500, complete=None)
    assert "o" in cur.ended
