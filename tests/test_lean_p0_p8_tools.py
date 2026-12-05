"""Lean Sync P0 / P8 tools on invented data (no database)."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from sera_db import payload_codec
from tools import payload_compression_probe as probe
from tools import payload_inspect as insp

PAGE = json.dumps({"rows": [{"a": "ABC Traders", "n": i} for i in range(300)]})


def test_inspect_describes_both_formats_without_page_text():
    plain = insp.describe(PAGE)
    packed = insp.describe(payload_codec.encode(PAGE))
    assert plain["format"] == "plain text" and plain["valid_json"] and plain["ratio"] == 1.0
    assert packed["format"].startswith("SZ1") and packed["valid_json"] and packed["ratio"] < 0.5
    assert packed["text_bytes"] == plain["text_bytes"]
    assert "ABC" not in str(plain) + str(packed)


def test_probe_measures_zlib_and_gives_a_verdict():
    samples = [(PAGE + str(i)).encode() for i in range(200)]
    results = probe.run(samples)
    names = [r["name"] for r in results]
    assert names[:3] == ["zlib level 1", "zlib level 6", "zlib level 9"]
    assert all(0 < r["ratio"] < 1 for r in results[:3])
    assert "zlib" in probe.verdict(results[:3]) or "zstd" in probe.verdict(results)
