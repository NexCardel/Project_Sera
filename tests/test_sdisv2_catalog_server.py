"""
SDISv2 catalog server (tools/SDISv2/engine/catalog_server.py): the per-link "Build now" button, and the
Refresh captures button (the recorder's day files that are new or grew since the last ingest).

"Build now" once sent a GET (the page's api() helper only POSTs when given a body), which fell through to
"not found" and never built anything.
"""

import json
import re
import threading
import time
from datetime import datetime
import urllib.error
import urllib.request

import pytest

from tools.SDISv2.engine import catalog as cat_mod
from tools.SDISv2.engine import catalog_server


@pytest.fixture
def call(tmp_path, monkeypatch):
    monkeypatch.setattr(cat_mod, "recorder_dir", lambda: tmp_path / "rec")
    srv, cat, token, url = catalog_server.make_server(tmp_path / "cat", 0)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def _call(path, body=None):
        req = urllib.request.Request(url.rstrip("/") + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Catalog-Token": token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read()), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read()), e.headers
    yield _call
    srv.shutdown()
    srv.server_close()
    cat.close()


def test_ui_posts_every_post_route():
    """Every api() call to a POST-only route passes a body, so it goes out as a POST."""
    html = catalog_server.UI_FILE.read_text(encoding="utf-8")
    calls = re.findall(r"api\(('[^']*'(?: \+ [^,()]+(?:\([^()]*\))?)*(?: \+ '[^']*')*)(\s*,)?", html)
    assert calls
    for expr, has_body in calls:
        tail = re.findall(r"'([^']*)'", expr)[-1].split("?")[0]
        if catalog_server.POST_ROUTE.fullmatch("/api/link/1" + tail) or catalog_server.POST_ROUTE.fullmatch(tail):
            assert has_body, f"api({expr}) has no body: it would be sent as a GET"


def test_get_on_post_route_says_use_post(call):
    st, r, hd = call("/api/link/1/build")
    assert st == 405 and "POST" in r["error"] and hd["Allow"] == "POST"
    assert call("/api/build")[0] == 405
    assert call("/api/nope")[0] == 404


def test_post_build_reaches_the_build(call):
    st, r, _ = call("/api/link/999/build", {})
    assert st != 404 and st != 405, r


# ---------------------------------------------------------------- Refresh captures: the recorder's new data

def test_recorder_pending_counts_new_and_grown_files(tmp_path):
    rec = tmp_path / "rec"
    cat = cat_mod.Catalog(tmp_path / "cat")
    try:
        assert cat.recorder_pending(rec)["exists"] is False
        rec.mkdir()
        assert cat.recorder_pending(rec) == {"folder": str(rec), "exists": True, "files": 0, "bytes": 0}
        day = rec / "sdis_2026-12-06.jsonl"
        day.write_text("not a read\n", encoding="utf-8")
        assert cat.recorder_pending(rec)["files"] == 1
        cat.ingest([rec])                                # unreadable: taken in as failed, at its size
        assert cat.recorder_pending(rec)["files"] == 0   # unchanged since: reading it again would fail again
        with day.open("ab") as f:                        # the recorder writes more into the day file
            f.write(b"x" * 2000 + b"\n")
        p = cat.recorder_pending(rec)
        assert p["files"] == 1 and p["bytes"] == 2001
        (rec / "sdis_2026-12-07.jsonl").write_text("{}\n", encoding="utf-8")
        (rec / "notes.txt").write_text("ignored", encoding="utf-8")
        assert cat.recorder_pending(rec)["files"] == 2
    finally:
        cat.close()


def test_recorder_endpoint_and_refresh_ingest(call, tmp_path):
    assert call("/api/recorder")[1]["exists"] is False
    (tmp_path / "rec").mkdir()
    (tmp_path / "rec" / "sdis_2026-12-06.jsonl").write_text("not a read\n", encoding="utf-8")
    st, r, _ = call("/api/recorder")
    assert st == 200 and r["files"] == 1
    st, j, _ = call("/api/ingest", {"paths": [], "recorder": True})   # what the Refresh button sends
    assert st == 200 and j["kind"] == "ingest"
    for _ in range(200):
        if not call("/api/job")[1]["running"]:
            break
        time.sleep(0.05)
    assert call("/api/recorder")[1]["files"] == 0


# ---------------------------------------------------------------- settling: by the session's last read, not the file

def _iso(ago_s: float) -> str:
    return datetime.fromtimestamp(time.time() - ago_s).isoformat(timespec="milliseconds")


def _src(tmp_path, ingested_ago: float = 0.0, grown: bool = False):
    """A fake captures row for Catalog.settle: its source file, as ingested (or since grown)."""
    f = tmp_path / "day.jsonl"
    f.write_bytes(b"x" * 10)
    st = f.stat()
    if grown:
        f.write_bytes(b"x" * 20)
    return {"src_path": str(f), "src_size": st.st_size, "src_mtime": st.st_mtime, "src_ingested": _iso(ingested_ago)}


def test_settle_follows_the_session_not_the_file(tmp_path):
    cat = cat_mod.Catalog(tmp_path / "cat", settle_s=600)
    try:
        r = _src(tmp_path)                               # the day file was just written (a later session)
        assert cat.settle(r, _iso(900))["ready"]         # but this visit ended 15 min ago: ready
        s = cat.settle(r, _iso(60))                      # this visit's last read 1 min ago: waits ~9 min
        assert not s["ready"] and not s["refresh"] and 500 < s["at"] - time.time() < 560
        # the file grew since the ingest: quiet is only known up to the ingest
        assert cat.settle(_src(tmp_path, ingested_ago=0, grown=True), _iso(900))["ready"]
        s = cat.settle(_src(tmp_path, ingested_ago=800, grown=True), _iso(900))
        assert not s["ready"] and s["refresh"]           # quiet for 100 s at the ingest: Refresh first
        s = cat.settle(_src(tmp_path, ingested_ago=0, grown=True), _iso(60))
        assert not s["ready"] and not s["refresh"]       # still in its 10 minutes
        # no read times (a comp_ / capture_ file): the file rule
        assert not cat.settle(_src(tmp_path), None)["ready"]
        cat.settle_s = 0
        assert cat.settle(_src(tmp_path), _iso(1))["ready"]
    finally:
        cat.close()


def test_waiting_report_says_when(tmp_path):
    cat = cat_mod.Catalog(tmp_path / "cat", settle_s=600)
    try:
        assert cat.waiting_report([])["waiting"] == 0
        w = cat.waiting_report([{"ready": False, "at": time.time() + 200, "refresh": False},
                                {"ready": False, "at": time.time() + 500, "refresh": False}])
        assert w["waiting"] == 2 and 190 <= w["ready_in"] <= 200 and not w["refresh"]
        assert "ready in about 4 min" in w["msg"]
        w = cat.waiting_report([{"ready": False, "at": time.time() - 5, "refresh": True}])
        assert w["refresh"] and w["ready_in"] == 0 and "Refresh captures" in w["msg"]
    finally:
        cat.close()


def test_a_finished_visit_builds_while_a_later_one_waits(tmp_path):
    """Two sessions of one link in one day file still being written: the visit that ended 20 min ago folds,
    the one still going waits - and the build is not a failure."""
    import tests.sdisv2_fixtures as fx
    link = fx.ITR_LINK
    day = tmp_path / "rec" / "sdis_2026-12-06.jsonl"
    day.parent.mkdir()
    lines = [fx.read_rec(fx.page(fx.rows(3, 1)), "sessA", link, _iso(1200)),
             fx.read_rec(fx.page(fx.rows(3, 1)), "sessA", link, _iso(1190)),
             fx.read_rec(fx.page(fx.rows(2, 2)), "sessB", link, _iso(30))]
    day.write_text("".join(json.dumps(x) + "\n" for x in lines), encoding="utf-8")
    cat = cat_mod.Catalog(tmp_path / "cat", settle_s=600, profile="production")
    try:
        cat.ingest([day.parent])
        lid = cat.link_id(link)
        r = cat.build_link(lid)
        assert r["ok"] and r["captures"] == 2 and r["waiting"] == 1, r
        assert 500 < r["ready_in"] <= 570 and "ready in about" in r["wait_msg"]
        assert cat.link_row(lid)["status"] == "stale"            # built, with one capture still to fold
        rep = cat.build_all()
        assert rep["failed"] == 0 and rep["waiting"] == 1 and rep["ready_in"] is not None
    finally:
        cat.close()
