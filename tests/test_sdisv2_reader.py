"""SDISv2 Part A: the field reader on real ITR itrStatus pages, from the published local file."""
import json
import re

import pytest

import tests.sdisv2_fixtures as fx

from tools.SDISv2 import published, publishing
from tools.SDISv2.engine import fields_live as fl
from tools.SDISv2.reader import FieldReader, capture_of, client_ids, join_key, read_files, values_for_sgt

CLIENT = {"pan": "ABCDE1234F"}


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    root = tmp_path_factory.mktemp("reader")
    cat, lid = fx.itr_catalog(root / "catalog")
    picked = [f["name"] for f in cat.fields(lid)]
    mp = cat.maxpage(lid)
    local = root / "pc" / published.LOCAL_FILE
    rep = publishing.publish(cat, local_file=local)
    cat.close()
    return {"root": root, "local": local, "picked": picked, "rep": rep, "mp": mp}


def _last_snapshot(i=1):
    return {"docs": fx.snapshots(fx.ITR_CAPTURES[i])[-1]["docs"]}


def test_fields_were_picked_and_published(setup):
    assert len(setup["picked"]) >= 3, setup["picked"]
    assert setup["rep"]["links"] == 1 and setup["rep"]["fields"] == len(setup["picked"])


def test_reads_a_single_snapshot(setup):
    r = FieldReader(source=setup["local"], log_dir=setup["root"] / "logs")
    assert r.wants(fx.ITR_LINK) and r.links == [fx.ITR_LINK]
    res = r.read(_last_snapshot(), fx.ITR_LINK, CLIENT, "Income Tax", "live1", "chrome")
    assert res["variant"] is not None, res["why"]
    assert set(res["values"]) == set(setup["picked"])
    ack = res["values"].get("incometax.acknowledgement_no")
    if ack is not None:
        vals = list(ack.values()) if isinstance(ack, dict) else [ack]
        assert vals and all(re.fullmatch(r"\d{10,20}", v) for v in vals if v), vals
    # the same as resolving straight on the published maxPage
    doc = published.load_local(setup["local"])[fx.ITR_LINK]
    cap = capture_of([_last_snapshot()], fx.ITR_LINK, "live1", ids=client_ids(CLIENT))
    assert fl.resolve(doc["maxpage"], {"link": fx.ITR_LINK, "fields": doc["fields"]}, cap)["values"] == res["values"]
    sgt = values_for_sgt(res)
    assert sgt and all(isinstance(v, str) and v for v in sgt.values())


def test_rows_carry_the_session_client(setup):
    r = FieldReader(source=setup["local"], log=False)
    res = r.read(_last_snapshot(0), fx.ITR_LINK, CLIENT, "Income Tax", "live2")
    assert res["rows"], res
    for row in res["rows"]:
        assert row["identifier"] == "ABCDE1234F"
        assert "ABCDE1234F" in row["dataset_key"]


def test_reads_nothing_without_fields_or_nodes(setup):
    r = FieldReader(source=setup["local"], log=False)
    res = r.read(_last_snapshot(), "example.com/other", CLIENT)
    assert res["variant"] is None and res["why"] == "no published fields for this link"
    res = r.read({"docs": []}, fx.ITR_LINK, CLIENT)
    assert res["variant"] is None and res["why"] == "the read has no nodes"


def test_other_page_fits_no_variant(setup):
    r = FieldReader(source=setup["local"], log=False)
    res = r.read(fx.page(fx.rows(3, 5), title="Something else"), fx.ITR_LINK, CLIENT)
    assert res["variant"] is None and res["values"] == {}
    assert r.stats[fx.ITR_LINK]["no_variant"] == 1


def test_log_holds_no_values(setup):
    logs = setup["root"] / "logs"
    r = FieldReader(source=setup["local"], log_dir=logs)
    res = r.read(_last_snapshot(), fx.ITR_LINK, CLIENT, "Income Tax")
    body = (logs / "reader_runs.jsonl").read_text(encoding="utf-8")
    for v in values_for_sgt(res).values():
        if len(v) >= 4:
            assert v not in body
    assert "ABCDE1234F" not in body
    assert all(json.loads(line)["link"] == fx.ITR_LINK for line in body.splitlines())


def test_reload_follows_the_file(setup, tmp_path):
    p = tmp_path / published.LOCAL_FILE
    r = FieldReader(source=p, log=False)
    assert r.links == [] and not r.reload()
    published.write_local(published.load_local(setup["local"]), p)
    assert r.reload() and r.links == [fx.ITR_LINK]
    p.write_text("{not json", encoding="utf-8")
    assert r.reload() and r.links == []


def test_read_files_offline(setup, tmp_path):
    f = tmp_path / "reads.jsonl"
    with open(f, "w", encoding="utf-8") as h:
        for i, s in enumerate(fx.snapshots(fx.ITR_CAPTURES[1])[-3:]):
            h.write(json.dumps(fx.read_rec(s, "sX", fx.ITR_LINK, ts=f"2026-12-05T10:00:0{i}.000")) + "\n")
    out = read_files(FieldReader(source=setup["local"], log=False), [f], CLIENT)
    assert len(out) == 1 and out[0]["session"] == "sX" and out[0]["variant"] is not None


def test_join_key_never_pools_sessionless_reads():
    assert join_key("s1", "ABCDE1234F") == "s1"
    assert join_key("", "ABCDE1234F") == "client:ABCDE1234F"
    assert join_key("", "") == ""


def test_sessionless_reads_of_two_clients_stay_apart(setup):
    docs = published.load_local(setup["local"])
    doc = docs[fx.ITR_LINK]
    doc["datasets"] = {"itr": {"name": "ITR", "consts": {"form": "ITR"}}}
    for f in doc["fields"]:
        f["datasets"] = ["itr"]
    r = FieldReader(docs=docs, log=False)
    a = r.read(_last_snapshot(0), fx.ITR_LINK, {"pan": "AAAAA1111A"}, "Income Tax", "")
    b = r.read(_last_snapshot(1), fx.ITR_LINK, {"pan": "BBBBB2222B"}, "Income Tax", "")
    for res, pan in ((a, "AAAAA1111A"), (b, "BBBBB2222B")):
        assert res["datasets"] and res["datasets"][0]["rows"], res["datasets"]
        for d in res["datasets"]:
            assert all(row["identifier"] == pan for row in d["rows"]), d
    assert set(r.join._s) == {"client:AAAAA1111A", "client:BBBBB2222B"}
    none = r.read(_last_snapshot(0), fx.ITR_LINK, None, "Income Tax", "")
    assert none["variant"] is not None and none["datasets"] == []


def test_untargeted_lists_the_fields_that_write_nowhere():
    from tools.SDISv2.reader import untargeted
    fields = [{"name": "a"}, {"name": "b", "tracker": "status"}, {"name": "c", "mcl": "Trade name"},
              {"name": "d", "datasets": ["k"]}, {"name": "e", "kind": "evidence", "rules": {}},
              {"name": "f", "tracker": None, "mcl": None, "datasets": [], "kind": "value"}]
    assert untargeted(fields) == ["a", "f"]
