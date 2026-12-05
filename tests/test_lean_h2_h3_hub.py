"""
Lean Sync H2/H3 (docs/Blueprint/sync-lean-blueprint.md, section 5): every PC elects the same hub
from the same beacons, the hub is sticky, spokes dial only the hub (plus old builds and another
hub), and a spoke whose hub fails falls back to mesh.
"""
from sera_sync import discovery as sync_discovery
from sera_sync import hub as sync_hub
class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Air:
    """The beacons every PC hears: {device: {"hs", "hub", "seen_at"}}."""

    def __init__(self, clock):
        self.clock, self.beacons = clock, {}

    def say(self, dev, hs=None, hub=None):
        self.beacons[dev] = {"device_id": dev, "hs": hs, "hub": hub, "seen_at": self.clock()}

    def heard_by(self, me):
        def sightings(max_age):
            return [dict(b) for d, b in self.beacons.items()
                    if d != me and self.clock() - b["seen_at"] <= max_age]
        return sightings


def office(scores, clock):
    air = Air(clock)
    electors = {d: sync_hub.HubElector(d, (lambda d=d: scores[d]), air.heard_by(d), clock) for d in scores}

    def tick():
        for d in scores:
            air.say(d, scores[d], electors[d].hub())
    return air, electors, tick


def test_every_pc_elects_the_same_hub_ties_to_the_lowest_id():
    clock = Clock()
    scores = {"pc-c": 70, "pc-a": 80, "pc-b": 80, "pc-d": 10}
    air, el, tick = office(scores, clock)
    tick()
    tick()
    assert {d: e.hub() for d, e in el.items()} == {d: "pc-a" for d in scores}


def test_the_hub_is_sticky_until_a_much_better_pc_holds_for_ten_minutes():
    clock = Clock()
    scores = {"pc-a": 60, "pc-b": 50}
    air, el, tick = office(scores, clock)
    tick(); tick()
    assert el["pc-b"].hub() == "pc-a"
    scores["pc-b"] = 70                      # better, but under 25% more: no change
    for _ in range(80):
        clock.t += 10; tick()
    assert el["pc-b"].hub() == "pc-a"
    scores["pc-b"] = 80                      # 33% more: wins after 10 minutes, not before
    for _ in range(50):
        clock.t += 10; tick()
    assert el["pc-a"].hub() == "pc-a" and el["pc-b"].hub() == "pc-a"
    for _ in range(15):
        clock.t += 10; tick()
    assert el["pc-a"].hub() == "pc-b" and el["pc-b"].hub() == "pc-b"


def test_a_challenge_that_lapses_starts_over():
    clock = Clock()
    scores = {"pc-a": 60, "pc-b": 50}
    air, el, tick = office(scores, clock)
    tick(); tick()
    scores["pc-b"] = 80
    for _ in range(40):
        clock.t += 10; tick()
    scores["pc-b"] = 55                      # drops back for a moment
    clock.t += 10; tick()
    scores["pc-b"] = 80
    for _ in range(40):
        clock.t += 10; tick()
    assert el["pc-b"].hub() == "pc-a"        # 400 s since the challenge restarted


def test_a_hub_unheard_for_a_minute_is_replaced():
    clock = Clock()
    scores = {"pc-a": 90, "pc-b": 50, "pc-c": 40}
    air, el, tick = office(scores, clock)
    tick(); tick()
    assert el["pc-c"].hub() == "pc-a"
    del scores["pc-a"]                       # pc-a switched off: it stops beaconing
    el.pop("pc-a")
    for _ in range(5):
        clock.t += 10
        for d in scores:
            air.say(d, scores[d], el[d].hub())
    assert el["pc-c"].hub() == "pc-a"        # 50 s: still waiting
    for _ in range(3):
        clock.t += 10
        for d in scores:
            air.say(d, scores[d], el[d].hub())
    assert el["pc-c"].hub() == "pc-b" and el["pc-b"].hub() == "pc-b"


def _policy(me, hub, sightings, topology="hub", clock=None):
    class E:
        def hub(self):
            return hub
    return sync_hub.HubPolicy(me, E(), lambda: topology, lambda age: sightings,
                              now_fn=clock or (lambda: 10_000.0))


def test_mesh_mode_dials_everyone():
    p = _policy("pc-b", "pc-a", [], topology="mesh")
    assert p.targets(["pc-a", "pc-c"], lambda d: {}) == ["pc-a", "pc-c"]
    assert p.hub() is None and not p.is_hub()


def test_the_hub_dials_everyone_a_spoke_only_the_hub():
    members = ["pc-a", "pc-b", "pc-c", "pc-d"]
    beacons = [{"device_id": d, "hs": 50, "hub": "pc-a"} for d in members]
    assert _policy("pc-a", "pc-a", beacons).targets([m for m in members if m != "pc-a"], lambda d: {}) == \
        ["pc-b", "pc-c", "pc-d"]
    assert _policy("pc-c", "pc-a", beacons).targets(["pc-a", "pc-b", "pc-d"], lambda d: {}) == ["pc-a"]


def test_a_spoke_also_dials_old_builds_and_another_hub():
    beacons = [{"device_id": "pc-a", "hs": 90, "hub": "pc-a"},
               {"device_id": "pc-old", "hs": None, "hub": None},        # no hs: an older build
               {"device_id": "pc-x", "hs": 80, "hub": "pc-x"}]          # the other half of a split
    got = _policy("pc-c", "pc-a", beacons).targets(["pc-a", "pc-b", "pc-old", "pc-x"], lambda d: {})
    assert got == ["pc-a", "pc-old", "pc-x"]


def test_a_spoke_falls_back_to_mesh_when_its_hub_fails():
    members = ["pc-a", "pc-b"]
    beacons = [{"device_id": "pc-a", "hs": 90, "hub": "pc-a"}, {"device_id": "pc-b", "hs": 10, "hub": "pc-a"}]
    p = _policy("pc-c", "pc-a", beacons, clock=lambda: 10_000.0)
    assert p.targets(members, lambda d: {"last_ok": 9_990.0, "last_error": "timeout"}) == ["pc-a"]   # 10 s
    assert p.targets(members, lambda d: {"last_ok": 9_900.0, "last_error": "timeout"}) == members    # 100 s
    assert p.targets(members, lambda d: {"last_ok": None, "last_error": "refused"}) == members
    assert p.targets(["pc-b"], lambda d: {}) == ["pc-b"]          # the hub is not a reachable member


def test_the_beacon_carries_the_hub_and_old_builds_ignore_it():
    a, b = "a" * 32, "b" * 32
    payload = sync_discovery.make_beacon_payload("0" * 16, b, "B", hub_score=40, tier="mid", hub=a)
    assert payload["hub"] == a
    parsed = sync_discovery.parse_beacon(sync_discovery.encode_beacon(payload), "10.0.0.2")
    assert parsed["hub"] == a
    bad = sync_discovery.make_beacon_payload("0" * 16, b, "B", hub="not ok; drop")
    assert "hub" not in bad


def test_a_split_network_heals_onto_one_hub():
    clock = Clock()
    scores = {"pc-a": 60, "pc-b": 30, "pc-x": 70, "pc-y": 20}
    left, right = Air(clock), Air(clock)
    halves = {"pc-a": left, "pc-b": left, "pc-x": right, "pc-y": right}
    el = {d: sync_hub.HubElector(d, (lambda d=d: scores[d]), halves[d].heard_by(d), clock) for d in scores}
    for _ in range(3):
        clock.t += 10
        for d in scores:
            halves[d].say(d, scores[d], el[d].hub())
    assert el["pc-b"].hub() == "pc-a" and el["pc-y"].hub() == "pc-x"      # two hubs while split
    healed = Air(clock)
    for d in el:
        el[d].sightings_fn = healed.heard_by(d)
    for _ in range(3):
        clock.t += 10
        for d in scores:
            healed.say(d, scores[d], el[d].hub())
    assert {e.hub() for e in el.values()} == {"pc-x"}                     # 70 < 1.25 x 60, yet one hub


def test_a_pc_that_started_alone_joins_the_office_hub():
    clock = Clock()
    scores = {"pc-a": 80, "pc-z": 75}
    air = Air(clock)
    el = {d: sync_hub.HubElector(d, (lambda d=d: scores[d]), air.heard_by(d), clock) for d in scores}
    assert el["pc-z"].hub() == "pc-z"                                     # hears nobody yet
    for _ in range(2):
        clock.t += 10
        for d in scores:
            air.say(d, scores[d], el[d].hub())
    assert el["pc-z"].hub() == "pc-a" and el["pc-a"].hub() == "pc-a"
