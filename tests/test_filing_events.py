"""
Sera Insights Part A (work package 1): the filing timeline, `filing_events`.
Blueprint: docv2/Blueprint/attention-recommender-blueprint.md, Part A.

Events are written only when a dataset's status rank goes up, never for carrier / flagged /
login / shadow rows, never hold a secret, replicate append-only like audit_log, and the past is
backfilled once from what survives. Identifiers are fictional.
"""
import datetime
import json
import os

import pytest

import security
import sync_schema
from database import SeraDatabase
from sera_db import filing_events as fe
from tests.test_sync_apply import Node, pull, _q1, _rows, admin_key, admin_pub, nodes  # noqa: F401
from tests.test_sync_capture import _add_tracker

GSTIN = "19ABCPD1234E1Z5"
PAN = "ABCPD1234E"
GST_KEY = f"GST:{GSTIN}:GSTR3B:OCT_2026"
ITR_KEY = f"ITR:{PAN}:ITR4:AY_2026_27"
ACK = "123456789311026"             # 15 digits, ends 31-10-26
SECRET = "Hunter2!Secret"


@pytest.fixture
def db(tmp_path):
    salt_path = os.path.join(tmp_path, "t.salt")
    security.generate_and_save_salt(salt_path)
    key = security.derive_key_hex("testpass123", security.load_salt(salt_path))
    return SeraDatabase(str(tmp_path / "master.db"), key, raw_db_path=str(tmp_path / "rawPayload.db"))


def capture(db, status, key=GST_KEY, arn="N/A", method="SGT_live", portal="GST Portal (GSTR-3B)",
            period="October (FY 2026-27)", **payload):
    body = {"source": "sgt", "dataset_key": key, "gstin": GSTIN, **payload}
    return db.insert_tracker_dump(portal=portal, period_label=period, arn_number=arn, capture_method=method,
                                  status=status, raw_payload_json=json.dumps(body), dataset_key=key)


def events(db, key=None):
    return [(e["rank"], e["at_source"]) for e in db.get_filing_events(dataset_key=key)]


# ---------------------------------------------------------------- table and sync registration

def test_the_table_exists_with_the_planned_columns(db):
    with db._connect_raw() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(filing_events)")}
    assert set(fe.COLUMNS) | {"id"} == cols


def test_it_is_registered_append_only_in_the_raw_database():
    spec = sync_schema.get("filing_events")
    assert (spec.db, spec.mode, spec.row_key) == (sync_schema.RAW_DB, sync_schema.APPEND, ("gid",))
    assert dict(spec.fk) == {"client_id": "clients"}


def test_capture_triggers_and_gid_are_installed(db):
    with db._connect_raw() as c:
        triggers = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert {"_gid_ai_filing_events", "_sync_ai_filing_events"} <= triggers
    capture(db, "Not Submitted")
    assert all(e["gid"] for e in db.get_filing_events())


# ---------------------------------------------------------------- rank-up only

def test_first_sighting_at_rank_zero_is_work_started(db):
    capture(db, "Not Submitted")
    assert events(db) == [(0, fe.SRC_CAPTURE)]


def test_a_repeat_capture_at_the_same_rank_writes_nothing(db):
    capture(db, "Not Submitted")
    capture(db, "Draft")
    capture(db, "Not Submitted")
    assert events(db) == [(0, fe.SRC_CAPTURE)]


def test_each_rank_up_writes_one_event_and_a_lower_status_none(db):
    capture(db, "Not Submitted")
    capture(db, "Submitted")
    capture(db, "Submitted")
    capture(db, "Submitted & Verified")
    capture(db, "Submitted")                 # an older view: the tracker keeps Verified, no event
    capture(db, "Processed")
    assert [r for r, _ in events(db)] == [0, 2, 4, 5]


def test_a_confirmed_demotion_then_resubmission_is_not_a_new_submission(db):
    capture(db, "Submitted")
    capture(db, "Not Submitted", status_correction=True, status_confirmed=True)
    capture(db, "Submitted")
    assert [r for r, _ in events(db)] == [2]


def test_sgt_portal_date_is_used_for_the_submission(db):
    capture(db, "Submitted", filing_date="2026-11-09 00:00:00")
    ev = db.get_filing_events()
    assert [(e["rank"], e["at"], e["at_source"]) for e in ev] == [(2, "2026-11-09", fe.SRC_PORTAL)]


def test_an_sgt_capture_time_is_not_taken_for_a_portal_date(db):
    capture(db, "Submitted", filing_date="2026-11-09 14:32:10")
    assert events(db) == [(2, fe.SRC_CAPTURE)]


def test_verified_at_first_sight_records_the_submission_date_too(db):
    capture(db, "Submitted & Verified", filing_date="2026-11-09 00:00:00")
    ev = db.get_filing_events()
    assert [(e["rank"], e["at_source"]) for e in ev] == [(2, fe.SRC_PORTAL), (4, fe.SRC_CAPTURE)]
    assert ev[0]["at"] == "2026-11-09"


def test_the_itr_ack_date_is_the_submission_date(db):
    capture(db, "Submitted (Not Verified)", key=ITR_KEY, arn=ACK, portal="Income Tax", period="AY 2026-27")
    ev = db.get_filing_events(dataset_key=ITR_KEY)
    assert [(e["rank"], e["at"], e["at_source"]) for e in ev] == [(3, "2026-10-31", fe.SRC_ACK)]


def test_an_ack_with_an_impossible_date_is_ignored():
    assert fe.ack_date(ITR_KEY, "123456789999999") is None
    assert fe.ack_date(GST_KEY, ACK) is None            # GST ARNs carry no DDMMYY tail


@pytest.mark.parametrize("method", ["SGT_sdis_info", "VSDC247_verify", "SCK_Login", "SGT_shadow"])
def test_carrier_flagged_login_and_shadow_rows_write_nothing(db, method):
    capture(db, "Submitted", method=method)
    assert events(db) == []


@pytest.mark.parametrize("key", ["GST:UNKNOWN:GSTR3B:OCT_2026", f"GST:{GSTIN}:GSTR3B:CURRENT", "GST:X"])
def test_keys_with_no_real_identifier_or_period_write_nothing(key):
    assert not fe.is_event_source("SGT_live", key)


def test_a_dataset_that_predates_the_timeline_is_left_to_the_backfill(db):
    _add_tracker(db, dataset_key=GST_KEY, status="Submitted", capture_method="SGT_live",
                 created_at="2026-10-20T08:00:00+00:00")
    capture(db, "Submitted")                 # re-capture of an old filing: not "submitted now"
    assert events(db) == []
    capture(db, "Submitted & Verified")      # a real rank-up still counts
    assert [r for r, _ in events(db)] == [4]


def test_a_failed_event_write_never_stops_the_tracker_row(db, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("disk on fire")
    monkeypatch.setattr(fe, "_insert", boom)
    out = capture(db, "Submitted")
    with db._connect_raw() as c:
        assert c.execute("SELECT COUNT(*) FROM tracker_dump WHERE id = ?", (out["id"],)).fetchone()[0] == 1
    assert events(db) == []


# ---------------------------------------------------------------- no secrets

def test_an_event_holds_no_secret_from_the_payload(db):
    capture(db, "Submitted", password=SECRET, sck_login={"user": "LOGIN-ID-77", "password": SECRET},
            filing_date="2026-11-09 00:00:00")
    with db._connect_raw() as c:
        rows = c.execute("SELECT * FROM filing_events").fetchall()
    text = json.dumps(rows)
    assert rows and SECRET not in text and "LOGIN-ID-77" not in text


def test_the_module_never_stores_a_payload_column():
    assert not {"raw_payload_json", "payload", "password", "user_id", "pan", "gstin"} & set(fe.COLUMNS)


# ---------------------------------------------------------------- readers

def test_readers_resolve_the_current_client_through_the_tracker_row(db):
    capture(db, "Submitted")
    assert db.get_filing_events()[0]["client_id"] is None
    with db._connect_raw() as c:
        c.execute("UPDATE tracker_dump SET client_id = 42 WHERE dataset_key = ?", (GST_KEY,))
    ev = db.get_filing_events(client_id=42)
    assert len(ev) == 1 and ev[0]["client_id"] is None and ev[0]["current_client_id"] == 42


def test_first_filing_events_folds_duplicates_into_the_earliest(db):
    with db._connect_raw() as c:
        for at, pc in (("2026-11-10T09:00:00+00:00", "PC-B"), ("2026-11-09T09:00:00+00:00", "PC-A")):
            c.execute("INSERT INTO filing_events (dataset_key, rank, at, at_source, pc, recorded_at) "
                      "VALUES (?, 2, ?, 'capture', ?, ?)", (GST_KEY, at, pc, at))
    first = db.first_filing_events()
    assert list(first) == [(GST_KEY, 2)] and first[(GST_KEY, 2)]["pc"] == "PC-A"


# ---------------------------------------------------------------- plan_events (pure)

def test_plan_events_rules():
    at = "2026-11-12T10:00:00+00:00"
    assert fe.plan_events(0, -1, None, None, at) == [(0, at, "capture")]
    assert fe.plan_events(0, 0, None, None, at) == []
    assert fe.plan_events(2, 4, "2026-11-09", "portal", at) == []
    assert fe.plan_events(2, 0, "2026-11-09", "portal", at) == [(2, "2026-11-09", "portal")]
    assert fe.plan_events(4, 2, "2026-11-09", "portal", at) == [(4, at, "capture")]
    assert fe.plan_events(5, -1, None, None, at) == [(5, at, "capture")]


# ---------------------------------------------------------------- backfill

def _srpf(db, identity_key, client_id, hist):
    now = "2026-11-28T00:00:00+00:00"
    with db._connect_raw() as c:
        c.execute("INSERT INTO client_raw_containers (identity_key, client_id, filing_history, total_captures, "
                  "last_updated) VALUES (?, ?, ?, ?, ?)", (identity_key, client_id, json.dumps(hist), len(hist), now))


def test_backfill_takes_the_best_source_for_each_dataset(db):
    # ITR with an ack: the ack date.
    _add_tracker(db, dataset_key=ITR_KEY, portal="Income Tax", status="Submitted (Not Verified)",
                 arn_number=ACK, capture_method="VSDC", created_at="2026-11-20T08:00:00+00:00")
    # SGT with a portal date.
    k2 = f"GST:{GSTIN}:GSTR1:OCT_2026"
    _add_tracker(db, dataset_key=k2, status="Submitted", arn_number="AA191026000001Z", capture_method="SGT_live",
                 raw_payload_json=json.dumps({"source": "sgt", "filing_date": "2026-11-11 00:00:00"}),
                 created_at="2026-11-25T08:00:00+00:00")
    # An SRPF container saw it earlier than the surviving row (and saw the draft before that).
    k3 = f"GST:{GSTIN}:GSTR3B:SEP_2026"
    _add_tracker(db, dataset_key=k3, client_id=7, portal="GST", period_label="Sep-2026", status="Submitted",
                 arn_number="AA191026000009Z", capture_method="DOM_Tracker", created_at="2026-10-30T08:00:00+00:00")
    _srpf(db, "CLI-00007", 7, [
        {"portal": "GST", "arn": "N/A", "period_label": "Sep-2026", "status": "Not Submitted",
         "created_at": "2026-10-15T08:00:00+00:00"},
        {"portal": "GST", "arn": "AA191026000009Z", "period_label": "Sep-2026", "status": "Submitted",
         "created_at": "2026-10-19T08:00:00+00:00"},
    ])
    # Nothing better than the surviving created_at.
    k4 = f"GST:{GSTIN}:GSTR3B:AUG_2026"
    _add_tracker(db, dataset_key=k4, status="Submitted", arn_number="AA190926000004Z",
                 capture_method="DOM_Tracker", created_at="2026-09-18T08:00:00+00:00")
    # Never backfilled: a carrier row.
    _add_tracker(db, dataset_key=f"GST:{GSTIN}:INFO:OCT_2026", status="Submitted", capture_method="SGT_sdis_info")

    assert db.backfill_filing_events() == 5
    got = {(e["dataset_key"], e["rank"]): (e["at"], e["at_source"]) for e in db.get_filing_events()}
    assert got[(ITR_KEY, 3)] == ("2026-10-31", "backfill_ack")
    assert got[(k2, 2)] == ("2026-11-11", "backfill_portal")
    assert got[(k3, 0)] == ("2026-10-15T08:00:00+00:00", "backfill_srpf")
    assert got[(k3, 2)] == ("2026-10-19T08:00:00+00:00", "backfill_srpf")
    assert got[(k4, 2)] == ("2026-09-18T08:00:00+00:00", "backfill_capture")
    assert len(got) == 5
    assert db.backfill_filing_events() == 0           # idempotent


def test_backfill_skips_datasets_already_at_their_rank(db):
    capture(db, "Submitted")
    assert db.backfill_filing_events() == 0
    assert events(db) == [(2, fe.SRC_CAPTURE)]


def test_backfill_runs_once_per_office_and_only_on_the_admin_pc(db, monkeypatch):
    # A new, empty database already ran it at start-up (nothing to backfill): mark it not run.
    assert json.loads(db.get_setting(fe.BACKFILL_SETTING))["events"] == 0
    with db._connect() as c:
        c.execute("DELETE FROM app_settings WHERE key = ?", (fe.BACKFILL_SETTING,))
    _add_tracker(db, dataset_key=GST_KEY, status="Submitted", capture_method="SGT_live")
    monkeypatch.setattr(type(db), "is_admin_pc", lambda self, conn=None: False)
    assert db.run_filing_events_backfill_once() is None
    assert events(db) == []
    monkeypatch.setattr(type(db), "is_admin_pc", lambda self, conn=None: True)
    assert db.run_filing_events_backfill_once() == 1
    assert json.loads(db.get_setting(fe.BACKFILL_SETTING))["events"] == 1
    assert db.run_filing_events_backfill_once() is None


# ---------------------------------------------------------------- replication

def test_an_event_replicates_to_another_pc_and_never_changes_there(nodes):
    a, b = nodes(2)
    a.db.insert_tracker_dump(portal="GST Portal (GSTR-3B)", period_label="October (FY 2026-27)",
                             arn_number="N/A", capture_method="SGT_live", status="Submitted",
                             raw_payload_json=json.dumps({"source": "sgt", "gstin": GSTIN}), dataset_key=GST_KEY)
    gid = _q1(a, "SELECT gid FROM filing_events", raw=True)
    pull(b, a)
    assert _rows(b, "SELECT gid, dataset_key, rank, at_source FROM filing_events", raw=True) == [
        (gid, GST_KEY, 2, "capture")]
    pull(a, b)
    assert _q1(a, "SELECT COUNT(*) FROM filing_events", raw=True) == 1
