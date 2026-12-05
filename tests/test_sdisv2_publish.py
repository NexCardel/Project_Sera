"""SDISv2 Part D: the published document, the synced table, the local file."""
import copy
import json
import sqlite3

import pytest

import tests.sdisv2_fixtures as fx

from tools.SDISv2 import published, publishing
from tools.SDISv2.engine.catalog import CatalogError


@pytest.fixture(scope="module")
def cat(tmp_path_factory):
    c, lid = fx.itr_catalog(tmp_path_factory.mktemp("pub") / "catalog")
    yield c, lid
    c.close()


def test_published_doc_is_structure_only(cat, tmp_path):
    c, lid = cat
    got = publishing.collect(c)
    doc = got["docs"][fx.ITR_LINK]
    assert published.check_doc(doc) is doc and doc["profile"] == "production"
    for v in doc["maxpage"]["variants"]:
        for n in v["nodes"]:
            assert set(n) <= set(published.NODE_KEEP)
    texts = {n.get("name") for s in fx.snapshots(fx.ITR_CAPTURES[0]) for d in s["docs"] for n in d if n.get("name")}
    labels = {f["label"] for f in doc["fields"]}
    leaks = published.structure_only(doc, texts - labels)
    assert not [t for t in leaks if any(ch.isdigit() for ch in t)], leaks


def test_table_unchanged_withdraw_and_sync(cat, tmp_path):
    c, _ = cat
    conn = sqlite3.connect(str(tmp_path / "master.db"))
    local = tmp_path / "admin" / published.LOCAL_FILE
    rep = publishing.publish(c, conn=conn, local_file=local)
    assert rep["table"]["published"] == 1 and rep["local"]["written"]
    rep = publishing.publish(c, conn=conn, local_file=local)
    assert rep["table"] == {"published": 0, "unchanged": 1, "withdrawn": 0} and not rep["local"]["written"]
    staff = tmp_path / "staff" / published.LOCAL_FILE
    assert published.sync_local(conn, staff) == {"links": 1, "written": True}
    assert published.load_local(staff).keys() == {fx.ITR_LINK}
    assert published.publish_rows(conn, [], [fx.ITR_LINK])["withdrawn"] == 1
    assert published.read_rows(conn) == {}
    assert published.sync_local(conn, staff) == {"links": 0, "written": True}
    assert published.load_local(staff) == {}
    conn.close()


def test_check_doc_rejects():
    good = {"format": published.FORMAT, "version": 1, "link": "l", "maxpage": {"variants": []}, "fields": []}
    published.check_doc(good)
    for bad in (None, dict(good, format="x"), dict(good, version=published.VERSION + 1),
                dict(good, maxpage=None), dict(good, link=""), dict(good, fields=None), dict(good, profile="odd")):
        with pytest.raises(ValueError):
            published.check_doc(bad)


def test_bad_rows_and_files_are_skipped(tmp_path):
    conn = sqlite3.connect(":memory:")
    assert published.read_rows(conn) == {}
    published.ensure_table(conn)
    conn.execute(f"INSERT INTO {published.TABLE}(link, portal, doc, version, published_at, deleted) "
                 "VALUES('l','p','{\"format\":\"x\"}',1,'',0)")
    assert published.read_rows(conn) == {}
    assert published.load_local(tmp_path / "missing.json") == {}


def test_lost_fields_are_listed_not_published(cat):
    c, lid = cat
    real = c.fields

    def with_lost(link_id):
        fs = copy.deepcopy(real(link_id))
        fs[0]["status"], fs[0]["why"] = "lost", "test"
        return fs
    c.fields = with_lost
    try:
        got = publishing.collect(c)
    finally:
        del c.fields
    names = [f["name"] for f in got["docs"][fx.ITR_LINK]["fields"]]
    assert got["lost"] and got["lost"][0]["name"] not in names


def test_raw_profile_catalog_is_refused(tmp_path):
    c, _ = fx.itr_catalog(tmp_path / "raw", profile="raw")
    try:
        with pytest.raises(CatalogError):
            publishing.publish(c, local_file=tmp_path / "x.json")
    finally:
        c.close()


def test_local_only_portal_publish_keeps_other_portals(cat, tmp_path):
    c, _ = cat
    local = tmp_path / published.LOCAL_FILE
    other = dict(publishing.collect(c)["docs"][fx.ITR_LINK], link="gst.gov.in/x", portal="GST")
    published.write_local({"gst.gov.in/x": other}, local)
    publishing.publish(c, local_file=local, portal="Income Tax")
    assert set(published.load_local(local)) == {"gst.gov.in/x", fx.ITR_LINK}
    rep = publishing.publish(c, local_file=local)
    assert set(published.load_local(local)) == {fx.ITR_LINK} and rep["withdrawn"] == ["gst.gov.in/x"]
    json.loads(local.read_text(encoding="utf-8"))


def test_variable_nodes_publish_no_hash():
    mp = {"page": "x", "variants": [{"id": 0, "of": 2, "nodes": [
        {"id": "n1", "front": "f1", "path": "Text[1]", "parent": "", "type": "Text", "h": "abc123", "seen": 2},
        {"id": "n2", "front": "f2", "path": "Text[2]", "parent": "", "type": "Text", "h": "def456", "seen": 2},
        {"id": "n3", "front": "f3", "path": "Group[1]", "parent": "", "type": "Group", "h": "", "seen": 2}]}]}
    nodes = published.slim_maxpage(mp, {"f2", "f3"})["variants"][0]["nodes"]
    assert [n["h"] for n in nodes] == ["abc123", published.MASKED_H, ""]
    assert published.slim_maxpage(mp)["variants"][0]["nodes"][1]["h"] == "def456"


def test_collect_masks_the_ledgers_variable_nodes(cat):
    c, lid = cat
    var = publishing.variable_fronts(c, lid)
    doc = publishing.collect(c)["docs"][fx.ITR_LINK]
    for v in doc["maxpage"]["variants"]:
        for n in v["nodes"]:
            if n["front"] in var and n.get("h"):
                assert n["h"] == published.MASKED_H
