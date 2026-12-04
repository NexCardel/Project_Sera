"""Lean Sync P1: the payload codec. Invented data only."""
import json

import pytest

from sera_db import payload_codec as pc

PAGE = json.dumps({"rows": [{"name": "ABC Traders", "gstin": "00AAAAA0000A1Z5", "n": i} for i in range(200)],
                   "note": "ünïcode ₹ ✓"}, ensure_ascii=False)


def test_round_trip_and_marker():
    packed = pc.encode(PAGE)
    assert isinstance(packed, bytes) and packed.startswith(b"SZ1") and pc.is_packed(packed)
    assert pc.decode(packed) == PAGE
    assert len(packed) < len(PAGE.encode()) / 3


def test_plain_text_passes_through():
    assert pc.decode(PAGE) == PAGE
    assert pc.decode("") == ""
    assert not pc.is_packed(PAGE)


def test_none_stays_none():
    assert pc.decode(None) is None
    assert pc.packed_size(None) == 0


def test_empty_text_round_trips():
    assert pc.decode(pc.encode("")) == ""


def test_bytes_variants():
    packed = pc.encode(PAGE)
    assert pc.decode(bytearray(packed)) == PAGE
    assert pc.decode(memoryview(packed)) == PAGE
    assert pc.decode(PAGE.encode("utf-8")) == PAGE          # plain text returned as bytes by a driver


def test_damaged_value_raises_not_half_a_page():
    packed = pc.encode(PAGE)
    with pytest.raises(ValueError):
        pc.decode(packed[:-10])
    with pytest.raises(ValueError):
        pc.decode(b"SZ1not zlib")
    with pytest.raises(ValueError):
        pc.decode(b"\xff\xfe\xfa")


def test_wrong_types():
    with pytest.raises(TypeError):
        pc.encode(b"bytes")
    with pytest.raises(TypeError):
        pc.decode(123)


def test_survives_the_database_as_a_blob(tmp_path):
    import sqlite3
    conn = sqlite3.connect(str(tmp_path / "t.db"))
    conn.execute("CREATE TABLE t (id INTEGER, raw_payload_json TEXT)")
    conn.execute("INSERT INTO t VALUES (1, ?)", (pc.encode(PAGE),))
    conn.execute("INSERT INTO t VALUES (2, ?)", (PAGE,))
    got = [pc.decode(r[0]) for r in conn.execute("SELECT raw_payload_json FROM t ORDER BY id")]
    assert got == [PAGE, PAGE]
