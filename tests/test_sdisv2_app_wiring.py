"""
SDISv2 wired into the app (docs/Blueprint/sdis-v2-production-blueprint.md): the tap's results applied on SGT's
tick as tracker rows, the router's tap, the synced table <-> local file bridge, and the main.py flags.
Every value is fictional.
"""
import contextlib
import json
import sqlite3
from datetime import date

import pytest

from core.sdis import config
from core.sgt.engine import SgtEngine
from core.sgt.engine.session import Session, V2Row, session_from_json, session_to_json
from core.sgt.specs.specs import BUILTIN_FIELDS_PATH, SpecStore

PORTAL = "Fictional Portal"
URL = "https://work.fictional.example/returns/start"
LINK = "work.fictional.example/returns/start"


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv(config.CONFIG_ENV, str(tmp_path / "sdis_containers.json"))
    monkeypatch.setattr(config, "_current", None)
    store = SpecStore([BUILTIN_FIELDS_PATH], log=lambda m: None)
    page = []
    clock = [1_000_000.0]
    sgt = SgtEngine(store=store, read_uia=lambda h: {"lines": list(page)}, log_dir=tmp_path / "log",
                    clock=lambda: clock[0], today=lambda: date(2026, 7, 15), echo=lambda m: None)

    def see(lines=("Menu",)):
        clock[0] += 1
        page[:] = ["Fictional portal", "Returns"] + list(lines)
        sgt.observe(1, PORTAL, URL)
        return sgt.drain()
    see(["Returns list", f"Opened {clock[0]}"])
    return sgt, see


def result(status="Draft", period="PR2026", card=None, key="fictional-return"):
    row = {"form": "FICTRET", "period_label": period, "status": status, "dataset_key": "ignored"}
    if card is not None:
        row.update(card=card, link=LINK)
    return {"link": LINK, "variant": 0, "values": {"ret_period": period}, "mcl": {}, "evidence": {},
            "rows": [], "datasets": [{"key": key, "name": "Fictional return", "tracker": dict(row),
                                      "fields": {"ret_period": period}, "rows": [row], "links": [LINK]}]}


def test_a_result_becomes_a_tracker_row_on_sgts_tick(rig):
    sgt, see = rig
    s = sgt._sessions[1]
    sgt.take_sdis2(s.session_id, PORTAL, LINK, result())
    assert sgt.drain() == []                                    # nothing until SGT's own tick
    rows = see(["Menu", "x"])
    assert len(rows) == 1
    r = rows[0]
    assert r["filing_type"] == "FICTRET" and r["period_label"] == "PR2026" and r["status"] == "Draft"
    # the client is not confirmed: keyed under the session, like every other SGT row
    assert r["dataset_key"] == f"{PORTAL.upper().replace(' ', '')}:SGT{s.session_id}:FICTRET:PR2026" \
        or f"SGT{s.session_id}".upper() in r["dataset_key"].upper()
    assert r["raw_payload"]["sdis2"]["dataset"] == "fictional-return"
    assert r["raw_payload"]["source"]["record"] == "sdis2:Fictional return"
    assert sgt.sdis2_stats["applied"] == 1 and sgt.sdis2_stats["rows"] == 1


def test_a_field_with_no_target_rides_on_the_rows_as_an_others_value(rig):
    sgt, see = rig
    s = sgt._sessions[1]
    res = result()
    res["values"].update({"trade_name": "Fictional Traders", "seat": {"1": "A1", "2": "B2"}})
    res["untargeted"] = ["trade_name", "seat"]
    sgt.take_sdis2(s.session_id, PORTAL, LINK, res)
    rows = see(["Menu", "x"])
    assert len(rows) == 1
    others = rows[0]["raw_payload"]["sdis"]["others"]
    assert others == {"trade_name": "Fictional Traders", "seat#1": "A1", "seat#2": "B2"}
    assert "ret_period" not in others                           # a targeted field is not an Others value


def test_an_untargeted_field_a_container_holds_is_left_to_the_container(rig):
    sgt, see = rig
    s = sgt._sessions[1]
    doc = {"containers": [{"name": "C", "portal": PORTAL, "fields": ["trade_name"]}]}
    res = {"link": LINK, "variant": 0, "values": {"trade_name": "Fictional Traders"}, "untargeted": ["trade_name"]}
    assert sgt._sdis2_untargeted(s, doc, {"trade_name": "Fictional Traders"}, res, "now") == []
    assert sgt._sdis2_untargeted(s, {}, {"trade_name": "Fictional Traders"}, res, "now") == ["trade_name"]
    assert sgt._sdis2_untargeted(s, {}, {"trade_name": "Fictional Traders"}, res, "now") == []   # unchanged


def test_the_status_only_climbs_and_an_unchanged_read_writes_nothing(rig):
    sgt, see = rig
    sid = sgt._sessions[1].session_id
    sgt.take_sdis2(sid, PORTAL, LINK, result("Submitted & Verified"))
    assert [r["status"] for r in see(["a"])] == ["Submitted & Verified"]
    sgt.take_sdis2(sid, PORTAL, LINK, result("Draft"))
    assert see(["b"]) == []                                     # lower status: kept, nothing changed
    assert sgt._sessions[1].sdis2["fictional-return"].values["status"] == "Submitted & Verified"


def test_card_rows_are_rows_of_their_own(rig):
    sgt, see = rig
    sid = sgt._sessions[1].session_id
    res = result(card=1)
    res["datasets"][0]["rows"].append(dict(res["datasets"][0]["rows"][0], card=2, period_label="PR2025"))
    sgt.take_sdis2(sid, PORTAL, LINK, res)
    rows = see(["c"])
    assert sorted(r["period_label"] for r in rows) == ["PR2025", "PR2026"]
    assert len({r["dataset_key"] for r in rows}) == 2


def test_a_result_for_an_ended_session_is_dropped(rig):
    sgt, see = rig
    sgt.take_sdis2("no-such-session", PORTAL, LINK, result())
    assert see(["d"]) == []
    assert sgt.sdis2_stats["no_session"] == 1


def test_client_of_gives_only_a_confirmed_client(rig):
    sgt, _see = rig
    s = sgt._sessions[1]
    assert sgt.sdis2_client_of(s.session_id) is None
    s.profile["pan"] = {"value": "AAAPZ1234C"}
    s.confirmed = True
    assert sgt.sdis2_client_of(s.session_id) == {"pan": "AAAPZ1234C"}


def test_v2_rows_survive_the_crash_snapshot():
    s = Session(portal=PORTAL)
    s.sdis2["k"] = V2Row(dataset="k", name="K", values={"form": "F"}, links=[LINK], sent_key="X:Y")
    back = session_from_json(json.loads(json.dumps(session_to_json(s))))
    assert back.sdis2["k"].values == {"form": "F"} and back.sdis2["k"].sent_key == "X:Y"
    assert back.has_content


# ── the router's tap ─────────────────────────────────────────────────────────────
def test_the_router_builds_the_v2_tap_and_the_switch_only_stops_recording(tmp_path, monkeypatch):
    monkeypatch.setenv("SDISV2_DATA_DIR", str(tmp_path))
    from core.sgt.router_link import SgtLink
    from tools.SDISv2.tap import SdisV2Tap
    link = SgtLink.__new__(SgtLink)
    link._sdis_record = False
    tap = link._make_sdis_tap()
    assert isinstance(tap, SdisV2Tap)
    assert tap.enabled and not tap.record and tap.writer is not None
    link._sdis_record = True
    link._set_sdis_record(tap)
    assert tap.record


def test_with_recording_off_a_page_without_published_fields_is_not_read(tmp_path):
    from tools.SDISv2.reader import FieldReader
    from tools.SDISv2.tap import SdisV2Tap
    reads = []
    tap = SdisV2Tap(reader=FieldReader({}, log=False), record=False, read_nodes=lambda h: reads.append(h) or {},
                    window_title=lambda h: "")
    tap.offer(1, "s", PORTAL, URL, "t")
    assert tap.stats["offered"] == 0 and tap._thread is None


# ── the synced table <-> the local file ──────────────────────────────────────────
class FakeDb:
    def __init__(self, path, admin):
        self.path, self.admin = path, admin

    def is_admin_pc(self):
        return self.admin

    @contextlib.contextmanager
    def _connect_raw(self):
        conn = sqlite3.connect(self.path)
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def _doc(link, name="F"):
    from tools.SDISv2 import published
    mp = {"page": link, "variants": [{"id": 0, "of": 1, "nodes": [{"id": 1, "path": "a[1]"}]}]}
    return published.link_doc(link, PORTAL, link, mp, [{"name": name, "path": "a[1]"}])


def test_admin_file_goes_into_the_table_and_reaches_another_pc(tmp_path):
    from core import sdis2_bridge
    from tools.SDISv2 import published
    admin_file, staff_file = tmp_path / "admin.json", tmp_path / "staff.json"
    published.write_local({"l1": _doc("l1"), "l2": _doc("l2")}, admin_file)
    db = FakeDb(tmp_path / "raw.db", admin=True)
    rep = sdis2_bridge.refresh(db, admin_file)
    assert rep["imported"]["published"] == 2
    staff = FakeDb(tmp_path / "raw.db", admin=False)          # the same table, as sync would carry it
    assert sdis2_bridge.refresh(staff, staff_file)["written"]
    assert sorted(published.load_local(staff_file)) == ["l1", "l2"]
    # the admin withdraws l2: a tombstone, never a DELETE; the row keeps its rowid (an update for sync)
    with db._connect_raw() as c:
        rowid = c.execute("SELECT rowid FROM sdis2_published WHERE link='l1'").fetchone()[0]
    published.write_local({"l1": _doc("l1", "G")}, admin_file)
    rep = sdis2_bridge.import_local(db, admin_file)
    assert rep == {"published": 1, "unchanged": 0, "withdrawn": 1}
    with db._connect_raw() as c:
        assert c.execute("SELECT rowid FROM sdis2_published WHERE link='l1'").fetchone()[0] == rowid
        assert c.execute("SELECT deleted FROM sdis2_published WHERE link='l2'").fetchone()[0] == 1
    sdis2_bridge.refresh(staff, staff_file)
    assert sorted(published.load_local(staff_file)) == ["l1"]


def test_an_admin_pc_without_its_file_withdraws_nothing(tmp_path):
    from core import sdis2_bridge
    from tools.SDISv2 import published
    db = FakeDb(tmp_path / "raw.db", admin=True)
    published.write_local({"l1": _doc("l1")}, tmp_path / "a.json")
    sdis2_bridge.import_local(db, tmp_path / "a.json")
    assert sdis2_bridge.import_local(db, tmp_path / "missing.json") is None
    with db._connect_raw() as c:
        assert published.read_rows(c).keys() == {"l1"}


def test_the_raw_schema_matches_the_published_table():
    from tools.SDISv2 import published
    conn = sqlite3.connect(":memory:")
    published.ensure_table(conn)
    want = [r[1:3] for r in conn.execute("PRAGMA table_info(sdis2_published)")]
    import re
    src = open("sera_db/schema.py", encoding="utf-8").read()
    body = re.search(r"CREATE TABLE IF NOT EXISTS sdis2_published \((.*?)\);", src, re.S).group(1)
    conn2 = sqlite3.connect(":memory:")
    conn2.execute(f"CREATE TABLE sdis2_published ({body})")
    assert [r[1:3] for r in conn2.execute("PRAGMA table_info(sdis2_published)")] == want


def test_main_hands_the_frozen_flags_to_sdisv2():
    src = open("main.py", encoding="utf-8").read()
    head = src[:src.index("import os")]
    from tools.SDISv2 import catalog_process
    from core import sdis2_bridge
    assert f"'{catalog_process.FROZEN_FLAG}'" in head and f"'{sdis2_bridge.SERVE_FLAG}'" in head
    assert sdis2_bridge.CatalogHost.command(0)[1:] == ["-m", "tools.SDISv2", "catalog", "serve", "--port", "0"]
