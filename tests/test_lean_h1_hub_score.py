"""Lean Sync H1: the hub score (sync_hub_score) and its beacon fields. Invented data only."""
from datetime import datetime

import pytest

from sera_sync import discovery as sync_discovery
from sera_sync import hub_score as hs
from sera_sync.hub_score import compute_score, expected_hours

NOW = datetime(2026, 12, 4, 15, 0, 0)            # a Friday


def _score(**kw):
    base = dict(tier="high", cores=12, ram_gb=16, avg_hours=8, free_ram_fraction=0.5,
                cpu_load_percent=0, on_mains=True, session_seconds=7200)
    base.update(kw)
    return compute_score(**base)


def test_a_perfect_pc_scores_100():
    assert _score() == 100


def test_weights_are_40_40_20():
    assert hs.HARDWARE_MAX + hs.SCREENTIME_MAX + hs.CONDITION_MAX == 100
    assert hs.hardware_points("high", 12, 16) == 40
    assert hs.screentime_points(8) == 40 and hs.screentime_points(20) == 40
    assert hs.condition_points(0.5, 0, True, 3600) == 20


def test_low_tier_scores_zero_unless_alone():
    assert _score(tier="low") == 0
    assert _score(tier="low", only_pc_online=True) > 0


def test_laptop_on_battery_is_capped_at_10():
    assert _score(on_mains=False) == 10
    assert _score(on_mains=False, avg_hours=0, tier="mid", cores=4, ram_gb=8) <= 10


def test_pressure_halves_the_score():
    assert _score(pressure=True) == 50


def test_busier_or_stronger_pc_wins():
    assert _score(tier="mid") < _score(tier="high")
    assert _score(avg_hours=2) < _score(avg_hours=7)
    assert _score(free_ram_fraction=0.05, cpu_load_percent=90) < _score()


def _day(day, h0, h1):
    return {"started": f"{day} {h0:02d}:00:00", "closed": f"{day} {h1:02d}:00:00"}


def test_expected_hours_averages_the_same_weekday_over_four_weeks():
    # Fridays: Nov 27, Nov 20, Nov 13, Nov 6 (4 weeks back). Not Fridays: ignored.
    rows = [_day("2026-11-27", 9, 17), _day("2026-11-20", 9, 17),     # 8 h, 8 h
            _day("2026-11-13", 9, 13),                                 # 4 h
            _day("2026-11-25", 9, 17),                                 # a Wednesday: ignored
            _day("2026-10-30", 9, 17)]                                 # 5 weeks back: ignored
    assert expected_hours(rows, NOW) == pytest.approx((8 + 8 + 4 + 0) / 4)


def test_expected_hours_open_sessions_and_junk():
    rows = [{"started": "2026-11-27 09:00:00", "closed": ""},                   # never closed: skipped
            {"started": "2026-11-20 09:00:00", "closed": "", "running": True},  # running: to now (a Friday... NOW is Fri 15:00 so only today's overlap)
            {"started": "garbage", "closed": "x"}, {}]
    assert expected_hours(rows, NOW) >= 0


def test_a_session_across_midnight_counts_on_both_days():
    rows = [{"started": "2026-11-27 22:00:00", "closed": "2026-11-28 02:00:00"}]
    assert expected_hours(rows, NOW) == pytest.approx(2 / 4)


def test_scorer_caches_and_recomputes_on_invalidate():
    calls = []
    clock = [0.0]
    sc = hs.HubScorer(sessions_fn=lambda: calls.append(1) or [], now_fn=lambda: NOW, clock=lambda: clock[0])
    first = sc.score()
    sc.score()
    assert len(calls) == 1 and 0 <= first <= 100
    clock[0] += hs.RECOMPUTE_SECONDS + 1
    sc.score()
    assert len(calls) == 2
    sc.invalidate()
    sc.score()
    assert len(calls) == 3


def test_scorer_survives_failing_inputs():
    def boom():
        raise RuntimeError("no screen time")
    sc = hs.HubScorer(sessions_fn=boom, only_pc_online_fn=boom)
    assert 0 <= sc.score() <= 100
    assert sc.tier() in ("low", "mid", "high")


# ---------------------------------------------------------------- beacon fields

DEV = "a" * 32
TAG = "0" * 16


def _roundtrip(**kw):
    payload = sync_discovery.make_beacon_payload(TAG, DEV, "PC", **kw)
    return sync_discovery.parse_beacon(sync_discovery.encode_beacon(payload))


def test_beacon_carries_score_and_tier():
    b = _roundtrip(hub_score=73, tier="high")
    assert b["hs"] == 73 and b["tier"] == "high"


def test_beacon_without_the_fields_still_parses():
    b = _roundtrip()
    assert b is not None and "hs" not in b and "tier" not in b


@pytest.mark.parametrize("bad", [-1, 101, True, "9", 3.5])
def test_bad_scores_are_not_sent_or_accepted(bad):
    assert "hs" not in sync_discovery.make_beacon_payload(TAG, DEV, "PC", hub_score=bad)
    raw = sync_discovery.make_beacon_payload(TAG, DEV, "PC")
    raw["hs"] = bad
    assert "hs" not in sync_discovery.parse_beacon(sync_discovery.encode_beacon(raw))


def test_bad_tier_is_dropped():
    raw = sync_discovery.make_beacon_payload(TAG, DEV, "PC")
    raw["tier"] = "turbo"
    assert "tier" not in sync_discovery.parse_beacon(sync_discovery.encode_beacon(raw))


def test_discovery_service_puts_score_in_beacons_and_sightings():
    svc = sync_discovery.DiscoveryService(office_tag=TAG, device_id=DEV, device_name="PC", listen=False,
                                          hub_score_fn=lambda: 61, tier_fn=lambda: "mid")
    assert svc._own_hub_fields() == (61, "mid")
    other = sync_discovery.make_beacon_payload(TAG, "b" * 32, "Other", hub_score=44, tier="low")
    svc.handle_datagram(sync_discovery.encode_beacon(other), "10.0.0.9")
    seen = svc.get_all_beacon_sightings()
    assert seen and seen[0]["hs"] == 44 and seen[0]["tier"] == "low"


def test_failing_score_function_does_not_stop_beacons():
    def boom():
        raise RuntimeError("x")
    svc = sync_discovery.DiscoveryService(office_tag=TAG, device_id=DEV, device_name="PC", listen=False,
                                          hub_score_fn=boom, tier_fn=boom)
    assert svc._own_hub_fields() == (None, None)
