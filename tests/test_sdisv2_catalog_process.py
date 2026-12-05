"""SDISv2 Part C: the catalog's ingest and build in a child process, reported as JSON lines."""
import json
import sys

import tests.sdisv2_fixtures as fx

from tools.SDISv2 import catalog_process as cp


def test_run_emits_progress_then_result(tmp_path, capsys):
    code = cp.run(["--dir", str(tmp_path / "cat"), "--ingest", *map(str, fx.ITR_CAPTURES), "--build"])
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.strip()]
    assert code == 0, lines[-1]
    assert any("progress" in x for x in lines[:-1])
    last = lines[-1]
    assert last["result"] == "ok" and last["ingest"]["captures"] == len(fx.ITR_CAPTURES)
    assert "build" in last


def test_run_reports_a_bad_folder(tmp_path, capsys):
    f = tmp_path / "file"
    f.write_text("x", encoding="utf-8")
    code = cp.run(["--dir", str(f / "sub")])
    last = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert code == 2 and last["result"] == "failed" and "error" in last


def test_command_form(tmp_path):
    cmd = cp.CatalogClient.command(tmp_path, [tmp_path / "a.jsonl"], recorder=True, build=True)
    assert cmd[:3] == [sys.executable, "-m", "tools.SDISv2.catalog_process"]
    assert cmd[3:] == ["--dir", str(tmp_path), "--ingest", str(tmp_path / "a.jsonl"), "--recorder", "--build"]


def test_frozen_command(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert cp.CatalogClient.command(tmp_path, build=False)[:2] == [sys.executable, cp.FROZEN_FLAG]


def test_client_runs_the_child(tmp_path):
    done, prog = {}, []
    cl = cp.CatalogClient(on_progress=lambda *a: prog.append(a), on_done=done.update)
    cl.start(tmp_path / "cat", ingest=list(fx.ITR_CAPTURES), build=False)
    assert cl.wait(300)
    assert done.get("result") == "ok", done
    assert done["ingest"]["captures"] == len(fx.ITR_CAPTURES) and prog


def test_last_error_line(tmp_path):
    p = tmp_path / "e.log"
    p.write_text("Traceback (most recent call last):\n  File x\nKeyError: 'boom'\n\n", encoding="utf-8")
    assert cp.last_error_line(p) == "KeyError: 'boom'"
    assert cp.last_error_line(tmp_path / "missing.log") == ""


def test_client_reports_the_childs_error(tmp_path, monkeypatch):
    monkeypatch.setattr(cp.CatalogClient, "command", staticmethod(
        lambda *a, **k: [sys.executable, "-c", "raise KeyError('boom')"]))
    done = {}
    cl = cp.CatalogClient(on_done=done.update)
    cl.start(tmp_path)
    assert cl.wait(60)
    assert done["result"] == "failed" and "KeyError: 'boom'" in done["error"], done
    assert cl.err_log is not None and cl.err_log.name == cp.ERR_LOG
