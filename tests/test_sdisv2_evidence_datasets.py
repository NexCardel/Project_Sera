"""SDISv2 catalog: evidence fields (engine/evidence.py) and datasets (groups of fields over one or several links)."""
import sqlite3

import pytest

import tests.sdisv2_fixtures as fx

from tools.SDISv2 import published, publishing
from tools.SDISv2.engine import catalog as cat_mod
from tools.SDISv2.engine import evidence as ev
from tools.SDISv2.engine import fields_live as fl
from tools.SDISv2.reader import DatasetJoin, FieldReader

CLIENT = {"pan": "ABCDE1234F"}
SUBMITTED = {"rules": [{"when": "contains", "text": "original", "set": [{"to": "tracker", "key": "status", "value": "Submitted"}]},
                       {"when": "present", "set": [{"to": "tracker", "key": "status", "value": "Other"}]}]}


# ---------------------------------------------------------------- the rules

def test_check_cleans_and_refuses():
    got = ev.check({"rules": [{"when": "equals", "text": "  File  processed ", "set": [{"to": "tracker", "key": "status", "value": " Submitted "}]}]},
                   ["status"])
    assert got == {"rules": [{"when": "equals", "text": "File  processed", "set": [{"to": "tracker", "key": "status", "value": "Submitted"}]}],
                   "absent": []}
    bad = [
        None, {"rules": []},                                                              # no rule at all
        {"rules": [{"when": "odd", "set": [{"key": "status", "value": "x"}]}]},
        {"rules": [{"when": "equals", "text": "", "set": [{"key": "status", "value": "x"}]}]},
        {"rules": [{"when": "regex", "text": "(", "set": [{"key": "status", "value": "x"}]}]},
        {"rules": [{"when": "present", "set": []}]},
        {"rules": [{"when": "present", "set": [{"key": "nope", "value": "x"}]}]},          # unknown tracker field
        {"rules": [{"when": "present", "set": [{"key": "status", "value": ""}]}]},
    ]
    for raw in bad:
        with pytest.raises(ev.RulesError):
            ev.check(raw, ["status"])
    every = {"rules": [{"when": "present", "set": [{"to": "mcl", "key": "Status", "value": "x"}]}]}
    ev.check(every, ["status"], "this")
    with pytest.raises(ev.RulesError):                                                   # per card: tracker only
        ev.check(every, ["status"], "all")
    with pytest.raises(ev.RulesError):                                                   # per card: no 'absent'
        ev.check({"rules": [], "absent": [{"key": "status", "value": "x"}]}, ["status"], "all")
    assert ev.check({"absent": [{"key": "status", "value": "Not filed"}]}, ["status"])["absent"]


def test_judge_first_match_wins():
    r = ev.check({"rules": [{"when": "contains", "text": "PROCESSED", "set": [{"key": "status", "value": "Submitted"}]},
                            {"when": "regex", "text": r"^pending\b", "set": [{"key": "status", "value": "Pending"}]},
                            {"when": "present", "set": [{"key": "status", "value": "Seen"}]}],
                  "absent": [{"key": "status", "value": "Not filed"}]}, ["status"])
    assert ev.judge(r, True, "Processed  with no demand") == (0, [{"to": "tracker", "key": "status", "value": "Submitted"}])
    assert ev.judge(r, True, "Pending for e-verification")[0] == 1
    assert ev.judge(r, True, "")[0] == 2
    assert ev.judge(r, False) == ("absent", [{"to": "tracker", "key": "status", "value": "Not filed"}])
    assert ev.judge({"rules": r["rules"]}, False) == (None, [])
    assert ev.match({"when": "equals", "text": "file processed"}, " File   Processed ")


def test_would_write_evidence_values_absent_and_datasets():
    doc = {"link": "x", "fields": [
        {"name": "ack", "tracker": "arn_number", "mcl": None, "datasets": ["f"]},
        {"name": "st", "kind": "evidence", "datasets": ["f"],
         "rules": {"rules": [{"when": "present", "set": [{"to": "tracker", "key": "status", "value": "Submitted"},
                                                         {"to": "mcl", "key": "Status", "value": "Filed"}]}]}},
        {"name": "gone", "kind": "evidence", "rules": {"rules": [], "absent": [{"to": "tracker", "key": "dataset.status", "value": "Not filed"}]}},
        {"name": "other", "tracker": "status"},                                          # the evidence wins on status
    ], "datasets": {"f": {"name": "Filing", "consts": {"form": "ITR-1"}}}}
    res = {"variant": 0, "values": {"ack": "123", "st": "File processed", "other": "raw"}, "absent": ["gone"], "notes": {}}
    out = fl.would_write(doc, res, "Income Tax")
    assert out["mcl"] == {"Status": "Filed"}
    assert out["rows"] == [{"arn_number": "123", "status": "Submitted", "dataset.status": "Not filed",
                            "dataset_key": out["rows"][0]["dataset_key"]}]
    assert out["evidence"]["st"] == {"rule": 0, "set": {"status": "Submitted", "Status": "Filed"}}
    assert out["evidence"]["gone"]["rule"] == "absent"
    [d] = out["datasets"]
    assert d["key"] == "f" and d["tracker"] == {"form": "ITR-1", "arn_number": "123", "status": "Submitted"}
    assert set(d["fields"]) == {"ack", "st"}
    # a page that fits no variant: nothing is "absent"
    none = fl.would_write(doc, {"variant": None, "values": {}, "absent": ["gone"], "notes": {}}, "Income Tax")
    assert none["rows"] == [] and none["evidence"] == {} and none["datasets"] == []


def test_join_merges_pages_of_a_session():
    j = DatasetJoin()
    a = j.feed("s1", "l/period", "GST Portal", [{"key": "g1", "name": "GSTR-1", "fields": {"p": "Mar"},
                                                  "tracker": {"form": "GSTR1", "period_label": "March 2026"}, "rows": []}],
               ident="27ABCDE1234F1Z5")
    assert a[0]["tracker"]["identifier"] == "27ABCDE1234F1Z5"
    b = j.feed("s1", "l/status", "GST Portal", [{"key": "g1", "name": "GSTR-1", "fields": {"st": "Filed"},
                                                  "tracker": {"status": "Submitted"}, "rows": []}], ident="27ABCDE1234F1Z5")
    rec = b[0]
    assert rec["tracker"] == {"form": "GSTR1", "period_label": "March 2026", "status": "Submitted", "identifier": "27ABCDE1234F1Z5"}
    assert rec["links"] == ["l/period", "l/status"] and rec["reads"] == 2 and set(rec["fields"]) == {"p", "st"}
    assert rec["dataset_key"] == a[0]["dataset_key"] == fl.dataset_key_of(rec["tracker"], "GST Portal")
    assert j.feed("s2", "l/status", "GST Portal", [{"key": "g1", "name": "GSTR-1", "fields": {}, "tracker": {"status": "x"},
                                                     "rows": []}])[0]["tracker"] == {"status": "x"}     # sessions apart
    # card rows belong to their page: a new read of it replaces them, and they carry the page values
    rows = [{"arn_number": "1", "card": 1}, {"arn_number": "2", "card": 2}]
    c = j.feed("s1", "l/list", "GST Portal", [{"key": "g1", "name": "GSTR-1", "fields": {}, "tracker": {}, "rows": rows}])[0]
    assert [r["arn_number"] for r in c["rows"]] == ["1", "2"] and all(r["status"] == "Submitted" for r in c["rows"])
    c = j.feed("s1", "l/list", "GST Portal", [{"key": "g1", "name": "GSTR-1", "fields": {}, "tracker": {}, "rows": rows[:1]}])[0]
    assert len(c["rows"]) == 1
    for i in range(DatasetJoin.MAX_SESSIONS + 5):
        j.feed(f"x{i}", "l", "p", [])
    assert j.get("s1") == {}                                                          # the oldest sessions go


# ---------------------------------------------------------------- the catalog

@pytest.fixture(scope="module")
def built(tmp_path_factory):
    c, lid = fx.itr_catalog(tmp_path_factory.mktemp("evds") / "catalog")
    yield c, lid
    c.close()


def test_evidence_field_saved_and_read(built):
    c, lid = built
    f = next(x for x in c.fields(lid) if x["name"] == "itr.filing_type")
    with pytest.raises(cat_mod.CatalogError):
        c.save_field(lid, {"name": f["name"], "front": f["front"], "cards": "all", "kind": "evidence", "rules": {"rules": []}})
    with pytest.raises(cat_mod.CatalogError):
        c.save_field(lid, {"name": f["name"], "front": f["front"], "cards": "all", "kind": "nope"})
    got = c.save_field(lid, {"name": f["name"], "front": f["front"], "cards": "all", "kind": "evidence", "rules": SUBMITTED,
                             "tracker": "status", "mcl": "PAN"})
    assert got["kind"] == "evidence" and got["tracker"] is None and got["mcl"] is None
    assert got["rules"]["rules"][0]["text"] == "original"
    t = c.try_fields(lid)
    for cap in t["captures"]:
        per = cap["evidence"]["itr.filing_type"]
        assert per and all(j == {"rule": 0, "set": {"status": "Submitted"}} for j in per.values())
        assert all(r.get("status") == "Submitted" for r in cap["rows"])
    hist = c.history(lid)
    assert hist[0]["action"] == "update" and hist[0]["detail"]["kind"] == "evidence"


def test_datasets_crud_and_members(built, tmp_path):
    c, lid = built
    pid = c.link_row(lid)["portal_id"]
    with pytest.raises(cat_mod.CatalogError):
        c.save_dataset({"portal_id": pid, "name": ""})
    with pytest.raises(cat_mod.CatalogError):
        c.save_dataset({"portal_id": pid, "name": "X", "consts": {"nope": "1"}})
    d = c.save_dataset({"portal_id": pid, "name": "ITR filing", "consts": {"form": "ITR-1"}})
    assert d["key"] == "itr_filing" and d["consts"] == {"form": "ITR-1"} and d["members"] == []
    with pytest.raises(cat_mod.CatalogError):
        c.save_dataset({"portal_id": pid, "name": "ITR filing"})
    d2 = c.save_dataset({"portal_id": pid, "name": "Refunds"})
    renamed = c.save_dataset({"id": d2["id"], "name": "Refund status"})
    assert renamed["key"] == "refunds" and renamed["name"] == "Refund status"            # the key stays

    by = {f["name"]: f for f in c.fields(lid)}
    c.set_dataset_members(d["id"], add=[by["incometax.acknowledgement_no"]["id"]])
    got = c.save_field(lid, dict(by["itr.filing_type"], datasets=["itr_filing", d2["id"]]))
    assert got["datasets"] == ["itr_filing", "refunds"]                               # by key or id
    assert c.save_field(lid, {k: v for k, v in got.items() if k != "datasets"})["datasets"] == got["datasets"]
    with pytest.raises(cat_mod.CatalogError):
        c.save_field(lid, dict(got, datasets=["no_such"]))
    members = {m["name"] for m in c.dataset(d["id"])["members"]}
    assert members == {"incometax.acknowledgement_no", "itr.filing_type"}

    # another portal's dataset cannot take this portal's fields
    with c.tx():
        other = c.db.execute("INSERT INTO portals(name, created_at) VALUES('GST Portal', 'now')").lastrowid
    od = c.save_dataset({"portal_id": other, "name": "GSTR-1"})
    with pytest.raises(cat_mod.CatalogError):
        c.set_dataset_members(od["id"], add=[by["itr.filing_date"]["id"]])

    # publish: the link's document carries its fields' datasets and their definitions
    doc = publishing.collect(c)["docs"][fx.ITR_LINK]
    assert doc["version"] == 2 and set(doc["datasets"]) == {"itr_filing", "refunds"}
    assert doc["datasets"]["itr_filing"] == {"name": "ITR filing", "consts": {"form": "ITR-1"}}
    ft = next(f for f in doc["fields"] if f["name"] == "itr.filing_type")
    assert ft["kind"] == "evidence" and ft["rules"]["rules"] and ft["datasets"] == ["itr_filing", "refunds"]
    assert next(f for f in doc["fields"] if f["name"] == "itr.filing_date")["datasets"] == []
    with pytest.raises(ValueError):
        published.check_doc(dict(doc, datasets=[]))

    # every PC: the reader gives the joined record, with the session's client and the dataset's constants
    local = tmp_path / published.LOCAL_FILE
    publishing.publish(c, local_file=local)
    r = FieldReader(source=local, log=False)
    res = r.read({"docs": fx.snapshots(fx.ITR_CAPTURES[1])[-1]["docs"]}, fx.ITR_LINK, CLIENT, "Income Tax", "s1")
    rec = next(x for x in res["datasets"] if x["key"] == "itr_filing")
    assert rec["tracker"]["form"] == "ITR-1" and rec["tracker"]["identifier"] == "ABCDE1234F"
    assert rec["rows"] and all(x["status"] == "Submitted" and x.get("arn_number") for x in rec["rows"])
    assert all("ABCDE1234F" in x["dataset_key"] for x in rec["rows"])
    assert res["evidence"]["itr.filing_type"]

    # deleting a dataset keeps its fields
    n = len(c.fields(lid))
    assert c.delete_dataset(d2["id"]) and len(c.fields(lid)) == n
    assert next(f for f in c.fields(lid) if f["name"] == "itr.filing_type")["datasets"] == ["itr_filing"]


def test_v2_catalog_upgrades(tmp_path):
    """A catalog made before evidence and datasets (schema 2) opens with every field a value field."""
    folder = tmp_path / "old"
    c = cat_mod.Catalog(folder, settle_s=0)
    c.close()
    db = sqlite3.connect(str(folder / cat_mod.MAIN_DB))
    for stmt in ("DROP TABLE dataset_fields", "DROP TABLE datasets", "ALTER TABLE fields DROP COLUMN rules",
                 "ALTER TABLE fields DROP COLUMN kind", "UPDATE meta SET value='2' WHERE key='schema_version'"):
        db.execute(stmt)
    db.commit()
    db.close()
    c = cat_mod.Catalog(folder, settle_s=0)
    try:
        assert c.datasets() == [] and c.fields() == []
        assert {r[1] for r in c.db.execute("PRAGMA table_info(fields)")} >= {"kind", "rules"}
    finally:
        c.close()
