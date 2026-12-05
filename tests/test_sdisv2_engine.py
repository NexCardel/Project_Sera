"""SDISv2 engine: stands apart from SDISv1, keeps no learned state, cuts reads to the production shape."""
import json
import re
import subprocess
import sys
from pathlib import Path

import tests.sdisv2_fixtures as fx  # noqa: F401 - sets SDISV2_DATA_DIR first

from tools.SDISv2.engine import adapter, keys, labels, paths
from tools.SDISv2.engine import changelog as cl

ENGINE = fx.REPO / "tools" / "SDISv2" / "engine"


def test_no_sdis_v1_import():
    mods = sorted(p.stem for p in ENGINE.glob("*.py") if p.stem != "__init__")
    code = ("import sys, importlib\n"
            f"for m in {mods!r}: importlib.import_module('tools.SDISv2.engine.' + m)\n"
            "for m in ('reader', 'recording', 'tap', 'published', 'publishing', 'catalog_process', 'cli'):\n"
            "    importlib.import_module('tools.SDISv2.' + m)\n"
            f"flat = set({mods!r})\n"
            "bad = sorted(n for n in sys.modules if n == 'core.sdis' or n.startswith('core.sdis.') or n in flat)\n"
            "print(','.join(bad))\n"
            "print('QT' if any(n.startswith('PySide6') or n.startswith('PyQt') for n in sys.modules) else '')\n")
    out = subprocess.run([sys.executable, "-c", code], cwd=str(fx.REPO), capture_output=True, text=True,
                         env=dict(__import__("os").environ, SDISV2_DATA_DIR=str(fx.DATA)), timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    bad, qt = (out.stdout.splitlines() + ["", ""])[:2]
    assert bad == "", f"SDISv2 pulled in {bad}"
    assert qt == "", "importing SDISv2 loads Qt"


def test_source_has_no_v1_reference():
    for p in (fx.REPO / "tools" / "SDISv2").rglob("*.py"):
        src = p.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(from|import)\s+core\.sdis\b", src, re.M), p
        assert "sys.path.insert" not in src, p


def test_sera_dir_name_matches_app():
    src = (fx.REPO / "core" / "vsdc" / "vsdc_alerts.py").read_text(encoding="utf-8")
    assert f'"{paths.SERA_DATA_DIR_NAME}"' in src


def test_data_dir_follows_env():
    assert Path(paths.data_dir()) == fx.DATA


def test_learn_does_not_persist():
    assert keys.LEARNED == set() or not keys.LEARNED
    before = sorted(p.name for p in fx.DATA.rglob("*"))
    keys.learn(["zzqx-token-1", "zzqx-token-1", "zzqx-token-1"])
    assert sorted(p.name for p in fx.DATA.rglob("*")) == before


def test_classify_type_matches_v1():
    """The vendored copy types values as v1 does (the maxPage keys depend on it). Only this test loads v1."""
    import core.sdis.labels as v1
    for s in ("2024-25", "ABCDE1234F", "12,345.00", "05/12/2026", "Filed", "", "A.Y. 2024-25",
              "27AAAPL1234C1ZV", "Rs. 1,200", "ITR-4", "Click here to view", "1,00,000", "31-Mar-2025"):
        assert labels.classify_type(s) == v1.classify_type(s), s


def test_adapter_cuts_to_production():
    n = {"parent": -1, "depth": 0, "ctype": 50002, "name": "Agree", "rect": [0, 0, 1, 1], "cls": "x",
         "type_name": "CheckBox", "id": "a1", "aria": "checked=true;required"}
    out = adapter.node(n)
    assert not any(k in out for k in ("cls", "type_name", "id", "aria"))
    assert out["selected"] is True and out["name"] == "Agree"
    plain = {"parent": -1, "depth": 0, "ctype": 50020, "name": "x"}
    assert adapter.node(plain) is plain
    rec = {"docs": [[n]], "link": "l"}
    assert not adapter.is_production(rec)
    assert adapter.is_production(adapter.to_production(rec))
    assert adapter.adapt(rec, adapter.RAW) is rec
    try:
        adapter.adapt(rec, "other")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown profile accepted")


def test_changelog_replays_both_forms_and_cut_line():
    w = cl.ChangelogWriter()
    reads = [fx.read_rec(fx.page(fx.rows(n, 3)), "s1", fx.ITR_LINK, ts=f"2026-12-05T10:00:0{n}.000")
             for n in (1, 2, 2, 3)]
    reads.append(fx.read_rec(fx.page(fx.rows(2, 4)), "s2", fx.ITR_LINK))
    lines = [w.line(r) for r in reads]
    assert sum(len(x) for x in lines[1:4]) < sum(len(json.dumps(r)) for r in reads[1:4])
    back = list(cl.reads_of_lines(lines + ['{"cut": tru']))
    assert [r["docs"] for r in back] == [r["docs"] for r in reads]
    full = [json.dumps(r) + "\n" for r in reads]
    assert [r["docs"] for r in cl.reads_of_lines(full)] == [r["docs"] for r in reads]
