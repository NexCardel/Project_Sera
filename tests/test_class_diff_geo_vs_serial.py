"""
SDIS pre-dev: the geometry-vs-serial pairing experiment (tools/pre_dev/class_diff/exp_geo_vs_serial.py).

Runs on the FICTIONAL two-client fixtures of tests/class_diff_align (client B has an extra notice line and
5 list rows against A's 3). Checks the harness, not the verdict: the verdict comes from real captures only.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIX = Path(__file__).resolve().parent / "class_diff_align"
sys.path.insert(0, str(ROOT / "tools" / "pre_dev" / "class_diff"))

import keys  # noqa: E402
import exp_geo_vs_serial as X  # noqa: E402
import core.sdis.align as A  # noqa: E402


def _pages():
    fl = keys.flatten(json.loads((FIX / "client_A.json").read_text(encoding="utf-8")))
    fp = keys.flatten(json.loads((FIX / "client_B.json").read_text(encoding="utf-8")))
    return fl, fp


def test_truth_is_unique_twins():
    fl, fp = _pages()
    tp = X.truth(fl, fp)
    assert tp, "the fixtures share labels, so there must be sure pairs"
    for i, j in tp:
        assert fl[i]["text"] == fp[j]["text"] and A.shape(fl[i]) == A.shape(fp[j])
    assert len({j for _, j in tp}) == len(tp)


def test_blind_keeps_pattern_breaks_text():
    fl, fp = _pages()
    i, j = X.truth(fl, fp)[0]
    bl, bp = X.blind(fl, [i], "x"), X.blind(fp, [j], "y")
    assert bl[i]["text"] != bp[j]["text"]
    assert A._pattern(bl[i]["text"]) == A._pattern(bp[j]["text"])
    assert fl[i]["text"] != bl[i]["text"]          # the input list is not changed in place


def test_identical_pages_score_full_for_every_method():
    fl, _ = _pages()
    r = X.evaluate(fl, fl, 3, {})
    for m in X.METHODS:
        c = r["score"][m]
        assert c["correct"] == r["truth"], m


def test_deterministic():
    fl, fp = _pages()
    a = X.evaluate(fl, fp, 3, {})["score"]
    b = X.evaluate(fl, fp, 3, {})["score"]
    assert a == b


def test_serial_column_switch_is_restored():
    fl, fp = _pages()
    base = A._column
    X.m_serial(fl, fp)
    assert A._column is base
