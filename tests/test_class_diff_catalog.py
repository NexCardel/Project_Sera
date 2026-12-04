"""
SDIS pre-dev: the catalog (tools/pre_dev/class_diff/catalog.py, catalog_server.py) - every link of every
portal in SQLite, one serial maxPage per link, fields kept through rebuilds. Fictional fixtures only (the
dashboard of test_class_diff_max_page.py), written as recorder day files and comp pages in tmp_path.
"""

import json
import sqlite3
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "tools" / "pre_dev" / "class_diff", ROOT / "tests"):
    sys.path.insert(0, str(p))

import catalog as cat_mod  # noqa: E402
import catalog_server  # noqa: E402
import fields_live as fl  # noqa: E402
from test_class_diff_max_page import PAGE, _read, _rec  # noqa: E402

OTHER = "fictional.example/profile"


def _reads(path: Path, sessions, link=PAGE, portal="Fictional"):
    """A recorder day file: one read per (session, name, cards)."""
    with open(path, "a", encoding="utf-8") as f:
        for k, (session, name, cards) in enumerate(sessions):
            r = _read(name, cards)
            f.write(json.dumps({"v": 1, "ts": f"2026-12-01T10:00:0{k}", "session": session, "portal": portal,
                                "link": link, "url": link, "title": "Dashboard - Google Chrome", "browser": "chrome",
                                "docs": r["docs"]}) + "\n")
    return path


@pytest.fixture
def cat(tmp_path):
    c = cat_mod.Catalog(tmp_path / "cat")
    yield c
    c.close()


def _built(cat, tmp_path, sessions=(("s1", "Asha Traders", 3), ("s2", "Bharat Steel Works", 5))):
    src = _reads(tmp_path / "sdis_2026-12-01.jsonl", sessions)
    cat.ingest([src])
    lid = cat.link_id(PAGE)
    assert cat.build_link(lid)["ok"]
    return lid, src


def _front(cat, lid, test):
    page = cat.link_view(lid)["page"]
    hits = [n for n in page["variants"][0]["nodes"] if test(n)]
    assert len(hits) == 1, len(hits)
    return hits[0]["f"]


def _arn_front(cat, lid, nth=1):
    return _front(cat, lid, lambda n: n["ch"] == [f"record set #{nth} of 5"] and n["path"].endswith("Text.val[2]"))


def _name_front(cat, lid):
    return _front(cat, lid, lambda n: n["path"].endswith("Group.who[1] / Text.val[1]"))


# ---------------------------------------------------------------- ingest

def test_ingest_groups_reads_by_session_and_link(cat, tmp_path):
    src = _reads(tmp_path / "sdis_2026-12-01.jsonl", [("s1", "Asha Traders", 3), ("s2", "Bharat Steel Works", 5)])
    _reads(src, [("s1", "Asha Traders", 1)], link=OTHER)
    r = cat.ingest([tmp_path])
    assert (r["read"], r["captures"], r["links"], r["failed"]) == (1, 3, 2, 0)
    s = cat.summary()
    assert [p["name"] for p in s["portals"]] == ["Fictional"], "the recorder's portal name is used for an unknown host"
    links = {l["page"]: l for l in s["portals"][0]["links"]}
    assert links[PAGE]["n_captures"] == 2 and links[OTHER]["n_captures"] == 1
    assert all(l["status"] == "stale" for l in links.values())
    assert links[PAGE]["title"] == "Dashboard", "the browser's name is cut from the window title"


def test_ingest_skips_unchanged_files_and_rereads_changed_ones(cat, tmp_path):
    src = _reads(tmp_path / "sdis_2026-12-01.jsonl", [("s1", "Asha Traders", 3)])
    assert cat.ingest([src])["captures"] == 1
    assert cat.ingest([src])["skipped"] == 1, "an unchanged file is not read again"
    assert cat.ingest([src], force=True)["captures"] == 1
    _reads(src, [("s2", "Bharat Steel Works", 5)])          # the day file grew
    r = cat.ingest([src])
    assert r["read"] == 1 and r["captures"] == 2, "a changed file is read again whole"
    assert cat.summary()["captures"] == 2


def test_same_session_twice_keeps_the_fuller_copy(cat, tmp_path):
    small = tmp_path / "comp_a.json"
    small.write_text(json.dumps(_rec(_read("Asha Traders", 2), "s1")), encoding="utf-8")
    full = tmp_path / "comp_b.json"
    full.write_text(json.dumps(_rec(_read("Asha Traders", 4), "s1")), encoding="utf-8")
    r = cat.ingest([small, full])
    assert (r["captures"], r["replaced"]) == (1, 1)
    r = cat.ingest([small], force=True)
    assert r["kept"] == 1, "the smaller copy does not replace the fuller one"
    lid = cat.link_id(PAGE)
    assert cat.link_view(lid)["captures"][0]["n_nodes"] == len(_rec(_read("Asha Traders", 4), "s1")["nodes"])


def test_a_bad_file_is_reported_and_the_rest_taken(cat, tmp_path):
    bad = tmp_path / "comp_bad.json"
    bad.write_text("{not json", encoding="utf-8")
    good = _reads(tmp_path / "sdis_2026-12-01.jsonl", [("s1", "Asha Traders", 3)])
    r = cat.ingest([bad, good])
    assert r["failed"] == 1 and r["captures"] == 1 and r["errors"]
    assert cat.summary()["bad_sources"] == 1


# ---------------------------------------------------------------- build

def test_build_makes_the_serial_maxpage_with_the_fullest_client_as_base(cat, tmp_path):
    lid, _ = _built(cat, tmp_path)
    v = cat.link_view(lid)
    assert v["link"]["status"] == "built" and v["link"]["n_variants"] == 1
    assert v["link"]["n_clients"] == 0, "sessions that show no PAN / GSTIN are not identified clients"
    cat.set_sessions_are_clients(True)
    cat.build_link(lid)
    assert cat.link_row(lid)["n_clients"] == 2, "unless the owner says each session is a different client"
    v = cat.link_view(lid)
    base = [c for c in v["captures"] if c["base"]]
    other = [c for c in v["captures"] if not c["base"]]
    assert [c["session"] for c in base] == ["s2"] and base[0]["n_cards"] > other[0]["n_cards"]
    nodes = v["page"]["variants"][0]["nodes"]
    assert {n["ch"][0] for n in nodes if n["keyed"]} == {f"record set #{k} of 5" for k in range(1, 6)}
    assert "Bharat Steel Works" in {n["x"] for n in nodes}, "the page is drawn from the captures' own texts"


def test_masked_view_hides_values(cat, tmp_path):
    lid, _ = _built(cat, tmp_path)
    texts = {n["x"] for n in cat.link_view(lid, mask=True)["page"]["variants"][0]["nodes"]}
    assert "Bharat Steel Works" not in texts and not any(t.startswith("AA19") for t in texts)
    assert {"Period", "ARN"} <= texts, "texts repeated in every card stay"


# ---------------------------------------------------------------- fields

def test_field_rules(cat, tmp_path):
    lid, _ = _built(cat, tmp_path)
    arn, name = _arn_front(cat, lid), _name_front(cat, lid)
    f = cat.save_field(lid, {"front": arn, "name": " t.arn ", "cards": "all", "tracker": "arn_number", "vt": "id"})
    assert f["name"] == "t.arn" and f["card"] == ["record set #1 of 5"] and f["variants"] == {"0": f["variants"]["0"]}
    assert f["path"].endswith("Text.val[2]") and f["type"] == "Text"
    with pytest.raises(cat_mod.CatalogError, match="already saved"):
        cat.save_field(lid, {"front": name, "name": "t.arn"})
    with pytest.raises(cat_mod.CatalogError, match="every card"):
        cat.save_field(lid, {"front": name, "name": "t.name", "cards": "all"})
    with pytest.raises(cat_mod.CatalogError, match="not in this link"):
        cat.save_field(lid, {"front": "f99999", "name": "x"})
    with pytest.raises(cat_mod.CatalogError, match="tracker"):
        cat.save_field(lid, {"front": name, "name": "t.name", "tracker": "no_such"})
    with pytest.raises(cat_mod.CatalogError, match="name"):
        cat.save_field(lid, {"front": name, "name": "  "})
    cat.save_field(lid, {"front": name, "name": "t.name", "mcl": "Name"})
    cat.save_field(lid, {"front": name, "name": "t.legal_name", "mcl": "Name"})     # rename = update by front
    assert sorted(f["name"] for f in cat.fields(lid)) == ["t.arn", "t.legal_name"]
    assert cat.delete_field(lid, name) and not cat.delete_field(lid, name)
    acts = [h["action"] for h in cat.history(lid)]
    assert acts == ["remove", "update", "add", "add"], acts


def test_fields_need_a_built_link(cat, tmp_path):
    cat.ingest([_reads(tmp_path / "sdis_2026-12-01.jsonl", [("s1", "Asha Traders", 3)])])
    with pytest.raises(cat_mod.CatalogError, match="build"):
        cat.save_field(cat.link_id(PAGE), {"front": "f1", "name": "x"})


def test_fields_survive_a_rebuild_with_a_new_base(cat, tmp_path):
    lid, src = _built(cat, tmp_path, (("s1", "Asha Traders", 3), ("s2", "Bharat Steel Works", 4)))
    name = _front(cat, lid, lambda n: n["path"].endswith("Group.who[1] / Text.val[1]"))
    cat.save_field(lid, {"front": name, "name": "t.name"})
    _reads(src, [("s3", "Chetan & Co", 5)])                   # a fuller client: the base drawing changes
    cat.ingest([src])
    assert cat.link_row(lid)["status"] == "stale"
    r = cat.build_link(lid)
    assert r["ok"]
    (f,) = cat.fields(lid)
    assert f["status"] in ("ok", "moved") and f["variants"], f
    assert cat.link_view(lid)["page"]["variants"][0]["base"] == "s3"
    res = cat.try_fields(lid)
    assert res["per_field"]["t.name"] == 3


def test_resolve_moves_or_loses_a_field():
    mp = {"variants": [{"id": 0, "of": 1, "nodes": [
        {"id": "n1", "front": "f1", "path": "a", "type": "Text", "parent": "", "h": "x", "card": None},
        {"id": "n2", "front": "f2", "path": "b", "type": "Text", "parent": "", "h": "y", "card": None},
        {"id": "n3", "front": "f3", "path": "c", "type": "Text", "parent": "", "h": "z", "card": None},
        {"id": "n4", "front": "f4", "path": "c", "type": "Text", "parent": "", "h": "w", "card": None}]}]}
    idx = cat_mod.node_index(mp)
    assert cat_mod.resolve_field(mp, idx, {"front": "f1", "path": "a", "type": "Text"})["status"] == "ok"
    r = cat_mod.resolve_field(mp, idx, {"front": "f1", "path": "b", "type": "Text"})
    assert (r["status"], r["front"]) == ("moved", "f2"), "a front id that now holds another path follows its path"
    assert cat_mod.resolve_field(mp, idx, {"front": "f9", "path": "gone", "type": "Text"})["status"] == "lost"
    r = cat_mod.resolve_field(mp, idx, {"front": "f9", "path": "c", "type": "Text"})
    assert r["status"] == "lost" and "2 nodes" in r["why"], "two nodes on one path: never a guess"


def test_a_lost_field_is_kept_and_can_be_moved(cat, tmp_path):
    lid, _ = _built(cat, tmp_path)
    arn = _arn_front(cat, lid)
    cat.save_field(lid, {"front": arn, "name": "t.arn"})
    with cat.tx():
        cat.db.execute("UPDATE fields SET path='gone / Text[1]' WHERE link_id=?", (lid,))
    cat.build_link(lid)
    (f,) = cat.fields(lid)
    assert f["status"] == "lost" and f["variants"] == {}
    assert cat.summary()["portals"][0]["links"][0]["n_lost"] == 1
    new = _arn_front(cat, lid, 2)
    g = cat.save_field(lid, {"front": new, "name": "t.arn", "was": f["front"]})
    assert g["status"] == "ok" and [x["front"] for x in cat.fields(lid)] == [new]


def test_try_reads_every_card(cat, tmp_path):
    lid, _ = _built(cat, tmp_path)
    cat.save_field(lid, {"front": _arn_front(cat, lid), "name": "t.arn", "cards": "all", "tracker": "arn_number"})
    cat.save_field(lid, {"front": _name_front(cat, lid), "name": "t.name", "mcl": "Name"})
    res = cat.try_fields(lid)
    assert (res["read"], res["of"]) == (2, 2)
    by = {c["session"]: c for c in res["captures"]}
    assert len(by["s1"]["values"]["t.arn"]) == 3 and len(by["s2"]["values"]["t.arn"]) == 5
    assert by["s2"]["mcl"] == {"Name": "Bharat Steel Works"}
    assert len(by["s2"]["rows"]) == 5, "one tracker row per card"


# ---------------------------------------------------------------- privacy, export, import

def _structure_text(folder: Path) -> str:
    db = sqlite3.connect(str(folder / cat_mod.MAIN_DB))
    out = []
    for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        for row in db.execute(f"SELECT * FROM {t}"):
            for x in row:
                out.append(json.dumps(cat_mod.unpack(x)) if isinstance(x, bytes) else str(x))
    db.close()
    return "\n".join(out)


def test_structure_db_holds_no_client_value(cat, tmp_path):
    lid, _ = _built(cat, tmp_path)
    cat.save_field(lid, {"front": _name_front(cat, lid), "name": "t.name"})
    cat.db.commit()
    s = _structure_text(cat.folder)
    for value in ("Asha Traders", "Bharat Steel Works", "AA19", "Apr 2026"):
        assert value not in s, value
    assert "Bharat Steel Works" in json.dumps(cat.link_view(lid)["page"]), "the local file has them, for the picker"


def test_purge_local_leaves_structure_and_labels_only(cat, tmp_path):
    lid, _ = _built(cat, tmp_path)
    cat.save_field(lid, {"front": _name_front(cat, lid), "name": "t.name"})
    assert cat.purge_local() == 2
    v = cat.link_view(lid)
    assert v["page"]["purged"] and v["page"]["masked"]
    assert "Bharat Steel Works" not in json.dumps(v["page"])
    assert len(cat.fields(lid)) == 1
    r = cat.build_link(lid)
    assert not r["ok"] and "no capture data" in r["error"]
    assert cat.link_row(lid)["status"] == "error"


def test_export_is_fields_live_format_and_imports_back(cat, tmp_path):
    lid, src = _built(cat, tmp_path)
    cat.save_field(lid, {"front": _arn_front(cat, lid), "name": "t.arn", "cards": "all"})
    r = cat.export(tmp_path / "out")
    folder = tmp_path / "out" / "Fictional"
    fields = folder / f"fields_{cat.link_row(lid)['slug']}.json"
    assert str(fields) in r["files"] and (folder / "catalog_Fictional.json").exists()
    doc = fl.load_fields(fields)
    mp = fl.load_maxpage(doc, folder / doc["maxpage"])
    for path in (fields, folder / doc["maxpage"]):
        assert "Bharat" not in path.read_text(encoding="utf-8")
    other = cat_mod.Catalog(tmp_path / "cat2")
    try:
        other.ingest([src])
        lid2 = other.link_id(PAGE)
        other.build_link(lid2)
        rep = other.import_fields(lid2, doc)
        assert rep == {"saved": 1, "skipped": []}
        assert other.fields(lid2)[0]["cards"] == "all"
    finally:
        other.close()
    assert mp["page"] == PAGE


def test_who_counts_as_a_client_marks_links_stale(cat, tmp_path):
    lid, _ = _built(cat, tmp_path)
    assert cat.set_sessions_are_clients(True) == 1
    assert cat.link_row(lid)["status"] == "stale" and cat.sessions_are_clients
    assert cat.set_sessions_are_clients(True) == 0


def test_a_newer_schema_is_refused(tmp_path):
    c = cat_mod.Catalog(tmp_path / "c")
    with c.tx():
        c.db.execute("UPDATE meta SET value='99' WHERE key='schema_version'")
    c.close()
    with pytest.raises(RuntimeError, match="newer"):
        cat_mod.Catalog(tmp_path / "c")


# ---------------------------------------------------------------- the server

@pytest.fixture
def server(tmp_path):
    (tmp_path / "src").mkdir()
    _reads(tmp_path / "src" / "sdis_2026-12-01.jsonl", [("s1", "Asha Traders", 3), ("s2", "Bharat Steel Works", 5)])
    srv, cat, token, url = catalog_server.make_server(tmp_path / "cat", 0)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()

    def call(path, body=None, tok=token, host=None):
        req = urllib.request.Request(url.rstrip("/") + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Catalog-Token": tok, "Content-Type": "application/json"})
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if "json" in r.headers.get("Content-Type", "") else raw), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read()), e.headers
    yield call, cat, tmp_path, token
    srv.shutdown()
    srv.server_close()
    cat.close()


def _wait_job(call):
    import time
    for _ in range(600):
        j = call("/api/job")[1]
        if not j["running"]:
            return j
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_server_refuses_without_token_or_from_another_host(server):
    call, *_ = server
    assert call("/api/summary", tok="nope")[0] == 403
    assert call("/api/summary", host="attacker.example")[0] == 403
    st, html, hd = call("/")
    assert st == 200 and b"SDIS Catalog" in html and b"/*BOOT*/null" not in html
    assert "Content-Security-Policy" in hd and "Access-Control-Allow-Origin" not in hd


def test_server_ingest_build_pick_export(server):
    call, cat, tmp_path, token = server
    st, j, _ = call("/api/ingest", {"paths": [str(tmp_path / "src")]})
    assert st == 200 and j["kind"] == "ingest"
    assert _wait_job(call)["result"]["captures"] == 2
    assert call("/api/summary")[1]["stale"] == 1
    call("/api/build", {})
    assert _wait_job(call)["result"]["built"] == 1
    lid = cat.link_id(PAGE)
    view = call(f"/api/link/{lid}")[1]
    name = [n for n in view["page"]["variants"][0]["nodes"] if n["path"].endswith("Group.who[1] / Text.val[1]")][0]
    st, r, _ = call(f"/api/link/{lid}/field", {"front": name["f"], "name": "t.name", "mcl": "Name"})
    assert st == 200 and r["field"]["status"] == "ok"
    st, r, _ = call(f"/api/link/{lid}/field", {"front": name["f"], "name": "", "mcl": "Name"})
    assert st == 400 and "name" in r["error"]
    st, body, hd = call(f"/api/link/{lid}/export?t={token}")
    assert st == 200 and "attachment" in hd["Content-Disposition"]
    assert body["fields"][0]["name"] == "t.name"
    assert call(f"/api/link/{lid}/try", {})[1]["per_field"] == {"t.name": 2}
    assert call(f"/api/link/{lid}/meta", {"name": "Returns  dashboard", "hidden": True})[0] == 200
    l = call("/api/summary")[1]["portals"][0]["links"][0]
    assert (l["name"], l["hidden"]) == ("Returns dashboard", 1)
    assert call("/api/ingest", {"paths": [str(tmp_path / "missing")]})[0] == 400
