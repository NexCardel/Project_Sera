"""tests/test_insights.py - Sera Insights, the attention recommender
(docs/Blueprint/attention-recommender-blueprint.md, work packages 1-5)."""
import json
import os
import time
from datetime import date, timedelta

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest

import security
from sera_sync import schema as sync_schema
from core.insights import hook, learn, service
from core.insights import periods as P
from core.insights.dataset import (LATE, MISSED, NOT_APPLICABLE, ON_TIME, UNKNOWN, History, Snapshot, build)
from core.insights.models import Model, fit_logistic
from core.insights.rank import rank_portals, score_return
from database import SeraDatabase
from insights_fixtures import GST_SVC, SERVICES, SettingsDB, office

PAN = "ABCDE1234F"
GSTIN = f"27{PAN}1Z5"
SECRET = "Fict-ional#Pass1"


@pytest.fixture
def db(tmp_path):
    salt = tmp_path / "s.salt"
    security.generate_and_save_salt(str(salt))
    key = security.derive_key_hex("pw", security.load_salt(str(salt)))
    return SeraDatabase(str(tmp_path / "m.db"), key, raw_db_path=str(tmp_path / "r.db"))


def _capture(db, status, arn=None, method="SGT_live", period="September (FY 2026-27)", form="GSTR-3B",
             portal="GST (GSTR-3B)", **payload):
    p = {"gstin": GSTIN, "pan": PAN, "filing_type": form, **payload}
    return db.insert_tracker_dump(portal=portal, period_label=period, arn_number=arn, status=status,
                                  capture_method=method, raw_payload_json=json.dumps(p), pan=PAN, filing_type=form)


# ============================================================== WP 1: filing_events (Part A)

def test_events_written_on_rank_ups_only(db):
    _capture(db, "Draft")
    _capture(db, "Draft")                                   # repeat at the same rank: nothing
    _capture(db, "Submitted", "AA2710260000001")
    _capture(db, "Submitted", "AA2710260000001")            # repeat: nothing
    _capture(db, "Submitted & Verified", "AA2710260000001")
    _capture(db, "Draft")                                   # a lower rank later: nothing
    ranks = [e["rank"] for e in db.list_filing_events()]
    assert sorted(ranks) == [0, 2, 4]


def test_first_seen_verified_also_records_the_submission(db):
    _capture(db, "Submitted & Verified", "AA2710260000002")
    assert sorted(e["rank"] for e in db.list_filing_events()) == [2, 4]


def test_rank_zero_only_when_the_return_first_appears(db):
    _capture(db, "Submitted", "AA2710260000003")
    _capture(db, "Draft")
    assert [e["rank"] for e in db.list_filing_events()] == [2]


def test_not_filings_write_no_event(db):
    for method in ("SGT_sdis_info", "VSDC247_verify", "SGT_shadow_x"):
        _capture(db, "Submitted", "AA2710260000004", method=method, period="August (FY 2026-27)")
    assert db.list_filing_events() == []


def test_portal_date_dates_the_submission_and_capture_time_the_rest(db):
    _capture(db, "Submitted", "AA2710260000005", filing_date="2026-10-18 00:00:00")
    _capture(db, "Submitted & Verified", "AA2710260000005", filing_date="2026-10-18 00:00:00")
    ev = {e["rank"]: e for e in db.list_filing_events()}
    assert ev[2]["at_source"] == "portal" and ev[2]["at"].startswith("2026-10-18")
    assert ev[4]["at_source"] == "capture"


def test_itr_ack_number_dates_the_filing(db):
    db.insert_tracker_dump(portal="Income Tax (ITR-4)", period_label="AY 2026-27", arn_number="123456789150726",
                           status="Submitted", capture_method="Extension_Capture",
                           raw_payload_json=json.dumps({"pan": PAN, "filing_type": "ITR-4"}), pan=PAN,
                           filing_type="ITR-4")
    ev = db.list_filing_events()
    assert ev and ev[0]["at_source"] == "ack" and ev[0]["at"].startswith("2026-07-15")


def test_a_failing_event_write_never_stops_the_tracker_row(db):
    with db._connect_raw() as conn:
        conn.execute("ALTER TABLE filing_events RENAME TO filing_events_gone")
    row = _capture(db, "Submitted", "AA2710260000006")
    assert row["id"]
    with db._connect_raw() as conn:
        assert conn.execute("SELECT COUNT(*) FROM tracker_dump").fetchone()[0] == 1


def test_tables_are_registered_with_sera_sync(db):
    assert sync_schema.get("filing_events").mode == sync_schema.APPEND
    assert sync_schema.get("filing_events").db == sync_schema.RAW_DB
    assert sync_schema.get("insights_not_applicable").mode == sync_schema.LWW
    with db._connect_raw() as conn:
        sync_schema.verify_against_live_schema(conn, "raw")
        trig = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    with db._connect() as conn:
        sync_schema.verify_against_live_schema(conn, "master")
    assert "_sync_ai_filing_events" in trig


def test_filing_events_hold_no_secret_columns(db):
    with db._connect_raw() as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(filing_events)")}
    assert not any("pass" in c or "login" in c or "user" in c for c in cols)


def test_backfill_writes_missing_events_once(db):
    _capture(db, "Submitted", "AA2710260000007", filing_date="2026-10-17 00:00:00")
    with db._connect_raw() as conn:
        conn.execute("DELETE FROM filing_events")           # as if captured before filing_events existed
    assert db.backfill_filing_events() >= 1
    ev = db.list_filing_events()
    assert any(e["rank"] == 2 and e["at_source"] == "backfill_portal" for e in ev)
    assert db.backfill_filing_events() == 0                 # once per office
    assert len(db.list_filing_events()) == len(ev)


def test_not_applicable_mark_is_one_row_per_pair(db):
    col = next(c for c in db.get_mcl_columns() if c["label"].upper() == "PAN")
    cid = db.add_client({col["id"]: PAN}, notes="", service_ids=[])
    g1 = db.set_not_applicable(cid, "GSTR-3B", "2026-08", set_by="u")
    g2 = db.set_not_applicable(cid, "gstr 3b", "2026-09", set_by="u")
    assert g1 == g2
    marks = db.list_not_applicable()
    assert len(marks) == 1 and marks[0]["from_period"] == "2026-09"
    db.set_not_applicable(cid, "GSTR3B", active=False)
    assert db.list_not_applicable() == []


def test_client_registry_never_reads_a_password(db):
    cols = {c["label"].upper(): c for c in db.get_mcl_columns()}
    pwd_col = next(c for c in db.get_mcl_columns() if c["field_type"] == "password")
    vals = {cols["PAN"]["id"]: PAN, pwd_col["id"]: SECRET}
    db.add_client(vals, notes="", service_ids=[])
    reg = db.insights_client_registry()
    assert reg and reg[0]["pan"] == PAN
    assert SECRET not in json.dumps(reg)


# ============================================================== WP 2: dataset (Part B)

def _snap(events, today=date(2026, 12, 5), clients=None, na=()):
    clients = clients or [{"id": 1, "name": "A", "pan": PAN, "gstins": [GSTIN], "service_ids": [GST_SVC]},
                          {"id": 2, "name": "B", "pan": "ZZZZZ9999Z", "gstins": [], "service_ids": [GST_SVC]}]
    return Snapshot(today, events, [], clients, SERVICES, [], list(na), P.DeadlineBook([], 30))


def _ev(cid, end_label, rank, day, key_id=GSTIN, form="GSTR-3B"):
    return {"dataset_key": f"GST:{key_id}:{form}:{end_label}", "client_id": cid, "identity": key_id,
            "portal": f"GST ({form})", "form": form, "period_label": end_label, "rank": rank,
            "at": f"{day.isoformat()}T06:00:00+00:00", "at_source": "portal"}


def test_outcomes_on_time_late_missed_unknown():
    jul, aug, sep = "July (FY 2026-27)", "August (FY 2026-27)", "September (FY 2026-27)"
    ev = [_ev(1, jul, 2, date(2026, 8, 18)),                  # due 20 Aug: on time
          _ev(1, aug, 2, date(2026, 9, 25)),                  # due 20 Sep: late
          _ev(1, sep, 0, date(2026, 10, 5)),                  # A seen "Not Submitted", never filed
          _ev(2, sep, 2, date(2026, 10, 10), key_id="ZZZZZ9999Z")]   # someone captured Sep
    rets = {(r.client_id, r.end): r for r in build(_snap(ev))}
    assert rets[(1, date(2026, 7, 1))].outcome == ON_TIME
    assert rets[(1, date(2026, 8, 1))].outcome == LATE
    assert rets[(1, date(2026, 9, 1))].outcome == MISSED      # captured unfiled, and capture worked
    assert rets[(1, date(2026, 10, 1))].outcome == UNKNOWN or rets[(1, date(2026, 10, 1))].outcome is None


def test_capture_gap_is_unknown_not_missed():
    ev = [_ev(1, "July (FY 2026-27)", 2, date(2026, 8, 18)), _ev(1, "September (FY 2026-27)", 2, date(2026, 10, 18))]
    rets = {(r.client_id, r.end): r for r in build(_snap(ev))}
    assert rets[(1, date(2026, 8, 1))].outcome == UNKNOWN     # nobody captured August at all


def test_uncaptured_period_is_unknown_even_when_others_were_captured():
    aug = "August (FY 2026-27)"
    ev = [_ev(1, "July (FY 2026-27)", 2, date(2026, 8, 18)),
          _ev(1, "September (FY 2026-27)", 2, date(2026, 10, 18)),
          _ev(2, aug, 2, date(2026, 9, 18), key_id="ZZZZZ9999Z")]   # B captured August, A never was
    rets = {(r.client_id, r.end): r for r in build(_snap(ev))}
    assert rets[(1, date(2026, 8, 1))].outcome == UNKNOWN


def test_capture_time_after_deadline_is_unknown_not_late():
    jul, aug = "July (FY 2026-27)", "August (FY 2026-27)"
    late_seen = {**_ev(1, aug, 2, date(2026, 9, 25)), "at_source": "backfill_srpf"}   # due 20 Sep
    early_seen = {**_ev(1, jul, 2, date(2026, 8, 18)), "at_source": "backfill_created"}  # due 20 Aug
    rets = {(r.client_id, r.end): r for r in build(_snap([late_seen, early_seen]))}
    assert rets[(1, date(2026, 8, 1))].outcome == UNKNOWN     # filed by 25 Sep at the latest: can't tell
    assert rets[(1, date(2026, 7, 1))].outcome == ON_TIME     # seen filed before the deadline: on time


def test_not_applicable_from_a_period():
    ev = [_ev(1, "July (FY 2026-27)", 2, date(2026, 8, 18)), _ev(2, "August (FY 2026-27)", 2, date(2026, 9, 18), "ZZZZZ9999Z")]
    na = [{"client_id": 1, "form": "GSTR3B", "from_period": "2026-08", "active": 1}]
    rets = {(r.client_id, r.end): r for r in build(_snap(ev, na=na))}
    assert rets[(1, date(2026, 7, 1))].outcome == ON_TIME
    assert rets[(1, date(2026, 8, 1))].outcome == NOT_APPLICABLE


def test_features_use_no_data_from_after_their_day():
    snap, _ = office(n_clients=20, months=10)
    rets = build(snap)
    hist = History(rets, snap.attention)
    target = next(r for r in rets if r.end == date(2026, 6, 1) and r.client_id == 105)
    day = target.deadline - timedelta(days=5)
    before = hist.features(target, day)
    # everything after `day` is dropped: the features must not change
    cut = [e for e in snap.events if P.local_day(e["at"]) <= day]
    att = [a for a in snap.attention if P.local_day(a[0]) <= day]
    snap2 = Snapshot(snap.today, cut, [], snap.clients, snap.services, att, [], snap.book)
    rets2 = build(snap2)
    hist2 = History(rets2, att)
    target2 = next(r for r in rets2 if r.end == target.end and r.client_id == target.client_id)
    after = hist2.features(target2, day)
    # (outcomes of returns still open at `day` may differ, but nothing those features read)
    for k in ("n_hist", "pace", "spread", "late_share", "attn_period", "attn_prev3", "touch_days",
              "cohort_share", "rank_now", "started", "dtd"):
        assert before[k] == pytest.approx(after[k]), k


def test_deadlines_come_from_the_ltt_rules():
    from core.ltt.rules import FormRule
    book = P.DeadlineBook([FormRule("GSTR-3B", "Monthly", "2026-10-22", "month_before")], 30)
    assert book.deadline("GSTR3B", date(2026, 9, 1)) == date(2026, 10, 22)
    assert book.deadline("GSTR3B", date(2026, 11, 1)) == date(2026, 12, 22)
    assert book.deadline("ITR", date(2026, 3, 1)) == date(2026, 7, 31)     # default ITR rule
    assert book.close(date(2026, 10, 22)) == date(2026, 11, 21)


# ============================================================== WP 3: models and ranking (C, D, E)

def test_logistic_regression_recovers_the_signal():
    rng = np.random.default_rng(1)
    x = rng.normal(size=4000)
    y = (rng.random(4000) < 1 / (1 + np.exp(-(0.5 + 2 * x)))).astype(float)
    beta = fit_logistic(np.column_stack([np.ones_like(x), x]), y, l2=0.01)
    assert beta[0] == pytest.approx(0.5, abs=0.15) and beta[1] == pytest.approx(2.0, abs=0.2)


@pytest.fixture(scope="module")
def trained():
    snap, traits = office()
    db = SettingsDB()
    learn.retrain(db, snap)
    model = learn.load_champion(db)
    rets = build(snap)
    return snap, traits, db, model, rets, History(rets, snap.attention)


def test_timing_curve_rises_and_new_clients_follow_the_office(trained):
    snap, _t, _db, model, rets, hist = trained
    r = next(x for x in rets if x.outcome is None and x.client_id == 100)
    pace = model.timing.pace_for(hist, r, snap.today)
    cdfs = [model.timing.cdf(r, pace, r.deadline + timedelta(days=d)) for d in (-15, -5, 0, 10)]
    assert cdfs == sorted(cdfs) and cdfs[-1] > 0.5
    new = type(r)(999, r.form, r.end, r.span, r.deadline, r.close, r.service_id)
    p_new = model.timing.pace_for(hist, new, snap.today)
    assert p_new.n == 0 and p_new.pace == pytest.approx(model.timing.office[r.form][0])


def test_forgetful_clients_get_a_higher_p_slip(trained):
    snap, traits, _db, model, rets, hist = trained
    open_rets = [r for r in rets if r.outcome is None]
    slip = {r.client_id: model.forget.predict(hist, r, snap.today) for r in open_rets}
    f = [p for c, p in slip.items() if traits[c]["forgetful"]]
    nf = [p for c, p in slip.items() if not traits[c]["forgetful"]]
    assert np.mean(f) > np.mean(nf) + 0.2


def test_ranking_same_portal_once_per_client_with_reasons(trained):
    snap, _t, _db, model, rets, hist = trained
    day = date(2026, 12, 18)                                  # two days before November's deadline
    lists = rank_portals(model, hist, rets, snap.clients, day)
    assert set(lists) == {GST_SVC}
    lst = lists[GST_SVC]
    assert lst and len({e.client_id for e in lst}) == len(lst)
    assert all(1 <= len(e.reasons) <= 2 for e in lst)
    assert [e.priority for e in lst] == sorted((e.priority for e in lst), reverse=True)


def test_itr_submitted_not_verified_gets_a_verify_entry():
    model = Model.untrained()
    r = build(_snap([_ev(1, "AY 2026-27", 2, date(2026, 11, 20), form="ITR-4")]))
    ret = next(x for x in r if x.form == "ITR")
    e = score_return(model, History(r, []), ret, date(2026, 12, 12))
    assert e is not None and e.kind == "verify" and "not e-verified" in e.reasons[0] and "8 days left" in e.reasons[0]


# ============================================================== WP 4: learning loop (Part F)

def test_model_beats_the_baseline_on_the_synthetic_office(trained):
    _s, _t, db, model, _r, _h = trained
    bt = model.scores["backtest"]
    assert bt["model"]["recall"] > bt["baseline"]["recall"]
    assert model.beats_baseline
    assert bt["calibration"]["brier"] < 0.1
    assert json.loads(db.get_setting(learn.HISTORY_KEY))[0]["decision"] == "replaced"


def test_retrain_is_monthly_and_keeps_a_better_champion(trained, monkeypatch):
    snap, _t, db, model, _r, _h = trained
    db2 = SettingsDB(**db.s)
    assert learn.retrain(db2, snap)["decision"] == "skipped"          # already trained through the month
    monkeypatch.setattr(learn, "_better", lambda chal, champ: (False, "challenger worse"))
    rec = learn.retrain(db2, snap, force=True)
    assert rec["decision"] == "kept" and learn.load_champion(db2).version == model.version
    assert len(learn.load_history(db2)) == 2


def test_no_card_until_the_model_beats_the_baseline():
    cache = {"day": date.today().isoformat(), "enabled": "auto", "beats_baseline": False, "card_max": 4,
             "portals": {"1": [{"client_id": 5, "reasons": ["x"], "name": "n"}]}}
    assert hook.entries_for(1, cache=cache) == []
    assert hook.entries_for(1, cache={**cache, "beats_baseline": True})
    assert hook.entries_for(1, cache={**cache, "beats_baseline": True, "enabled": "0"}) == []
    assert hook.entries_for(1, cache={**cache, "enabled": "1"})


# ============================================================== WP 5: hook and card (Part G)

def _cache(n=200, sid=GST_SVC):
    return {"day": date.today().isoformat(), "enabled": "1", "beats_baseline": True, "card_max": 4,
            "portals": {str(sid): [{"client_id": i, "name": f"C{i}", "form": "GSTR3B", "period": "p",
                                    "reasons": ["GSTR-3B Nov 26 not captured · due in 3 days"]} for i in range(n)]}}


def test_hook_same_portal_excludes_the_autofilled_client_and_caps_the_card(monkeypatch):
    service.set_cache(_cache())
    got = hook.notify_autofill("autofill", 0, GST_SVC)
    assert [e["client_id"] for e in got] == [1, 2, 3, 4]
    assert hook.notify_autofill("autofill", 0, 99) == []                  # another portal: nothing
    assert hook.take(0, 99) == []


def test_hook_never_slows_an_autofill():
    service.set_cache(_cache(5000))
    t0 = time.perf_counter()
    for i in range(200):
        hook.notify_autofill("autofill", i, GST_SVC)
    assert (time.perf_counter() - t0) / 200 < 0.005                       # well under 5 ms each


def test_stale_or_cold_cache_means_no_card():
    service.set_cache({})
    assert hook.notify_autofill("autofill", 1, GST_SVC) == []
    service.set_cache({**_cache(), "day": "2000-01-01"})
    assert hook.notify_autofill("autofill", 1, GST_SVC) == []


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_card_is_informational_holds_no_secret_and_follows_its_anchor(app, monkeypatch):
    from test_os_assist_dock_card import BROWSER, SERVICE, Card, Clock, FakeLocator, FakeWin
    from ui.os_assist import dock_card as dc
    from ui.os_assist import insights_card as ic
    monkeypatch.setattr(dc, "running_scale", lambda: 1.0)
    monkeypatch.setattr(dc, "to_logical", lambda x, y: dc.QPoint(x, y))
    win = FakeWin()
    anchor = Card(timeout_ms=5000, locator=FakeLocator(), win=win, clock=Clock())
    anchor.attach(BROWSER, SERVICE)
    anchor.hold_secret("password", SECRET)
    anchor.present()
    entries = [{"client_id": 7, "name": "Shree Traders", "form": "GSTR3B", "period": "Nov 26",
                "reasons": ["GSTR-3B Nov 26 not captured · due in 3 days", "often missed"]}]
    card = ic.show_under(anchor, 1, GST_SVC, entries=entries)
    card._win = win
    card._follow()
    assert card.isVisible()
    assert card.y() >= anchor.y() + anchor.height()
    assert card.x() + card.width() == anchor.x() + anchor.width()
    assert not card.has_secrets() and not card.edit_btn.isVisibleTo(card)
    from PySide6.QtWidgets import QPushButton
    assert [b for b in card.findChildren(QPushButton) if b.isVisibleTo(card)] == [card.close_btn]
    anchor.dismiss()
    assert card.is_dismissed


def test_card_shown_under_the_launchers_card(app, monkeypatch):
    from core.os_assist import launcher as L
    from ui.os_assist import insights_card as ic
    seen = []
    monkeypatch.setattr(ic, "show_under", lambda card, cid, sid, entries=None: seen.append((cid, sid)))

    class FakeCard:
        is_dismissed = False

        class _Sig:
            def connect(self, fn):
                pass
        dismissed = _Sig()

        def attach(self, hwnd, service):
            pass

        def present(self):
            pass

    lch = L.Launcher(finder=lambda url: 1, card_factory=lambda *a: FakeCard(), sleep=lambda s: None,
                     spawn=lambda fn: fn())
    lch.launch("smti", {"id": GST_SVC, "login_page_link": "https://x.test"}, "u", "p", client_id=3)
    assert seen == [(3, GST_SVC)]
