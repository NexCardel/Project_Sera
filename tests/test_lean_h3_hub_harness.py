"""
Lean Sync H2/H3 on the multi-PC sync harness (docs/Blueprint/sync-lean-blueprint.md, section 5,
"Harness cases"): real SyncEngines over mutual TLS, each with a HubPolicy, driven round by round
through ``engine.round_targets`` (what the engine's own timer round dials). The beacons are
simulated (an ``Air`` every PC hears), so time can be moved on.

Cases: election agreement, handover, hub killed mid-way, partition and heal, an older build
(no ``hs`` in its beacon), a laptop on battery.

tmp_path only. Invented test data only.
"""
import sys
import time

import pytest

from sera_sync import hub as sync_hub
from sera_sync import hub_score as sync_hub_score
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")


class Clock:
    """The electors' monotonic clock, moved on by the test."""

    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Air:
    """The beacons the PCs hear. ``say`` stamps a beacon with the electors' clock."""

    def __init__(self, clock):
        self.clock, self.beacons = clock, {}

    def say(self, dev, hs, hub):
        self.beacons[dev] = {"device_id": dev, "hs": hs, "hub": hub, "seen_at": self.clock()}

    def silence(self, dev):
        self.beacons.pop(dev, None)

    def heard_by(self, me):
        def sightings(max_age):
            return [dict(b) for d, b in self.beacons.items()
                    if d != me and self.clock() - b["seen_at"] <= max_age]
        return sightings


class Office:
    """A harness plus one elector and policy per PC (an ``old`` PC gets none: mesh, no hs)."""

    def __init__(self, harness, scores, old=()):
        self.h = harness
        self.clock = Clock()
        self.wall_offset = 0.0          # added to time.time() for the policies' fallback rule
        self.nodes = {n.device_id: n for n in harness.nodes}
        self.ids = [n.device_id for n in harness.nodes]
        self.scores = dict(zip(self.ids, scores))
        self.old = {self.ids[i] for i in old}
        shared = Air(self.clock)
        self.air = {d: shared for d in self.ids}      # the network a PC is on (split() changes it)
        self.electors, self.down = {}, set()
        for d in self.ids:
            self._attach(d)
        self.dials = []

    def _attach(self, d):
        if d in self.old:
            self.nodes[d].engine.hub_policy = None
            return
        el = sync_hub.HubElector(d, (lambda d=d: self.scores[d]), self.air[d].heard_by(d), self.clock)
        self.electors[d] = el
        self.nodes[d].engine.hub_policy = sync_hub.HubPolicy(
            d, el, lambda: sync_hub.HUB, self.air[d].heard_by(d), now_fn=lambda: time.time() + self.wall_offset)

    def split(self, left, right):
        """Two networks: each half hears only itself (beacons) and syncs only within itself."""
        a, b = Air(self.clock), Air(self.clock)
        for i in left:
            self.air[self.ids[i]] = a
        for i in right:
            self.air[self.ids[i]] = b
        for i in left:
            for j in right:
                self.h.partition(self.ids[i], self.ids[j])
        for d in self.ids:
            self._rewire(d)

    def join(self):
        shared = Air(self.clock)
        for d in self.ids:
            self.air[d] = shared
            self._rewire(d)
        self.h.heal()
        self._clear_backoff()

    def _rewire(self, d):
        if d in self.electors:
            self.electors[d].sightings_fn = self.air[d].heard_by(d)
            self.nodes[d].engine.hub_policy.sightings_fn = self.air[d].heard_by(d)

    def _clear_backoff(self):
        for n in self.h.nodes:
            n.engine._backoff.clear()

    def kill(self, i):
        """PC i goes dark: no beacon and no sessions with anyone."""
        d = self.ids[i]
        self.down.add(d)
        for other in self.ids:
            if other != d:
                self.h.partition(d, other)

    def revive(self, i):
        d = self.ids[i]
        self.down.discard(d)
        self.h.heal()
        self._clear_backoff()
        self._attach(d)                 # a restarted Sera: a fresh elector

    def beacon(self, seconds=10.0):
        """Every live PC sends one beacon, ``seconds`` after the last ones."""
        self.clock.t += seconds
        for d in self.ids:
            if d in self.down:
                self.air[d].silence(d)
                continue
            if d in self.old:
                self.air[d].say(d, None, None)
            else:
                self.air[d].say(d, self.scores[d], self.electors[d].hub())

    def hubs(self, among=None):
        return {d: self.electors[d].hub() for d in (among or self.ids) if d in self.electors and d not in self.down}

    def round(self):
        """One timer round on every live PC: dial what round_targets says."""
        for d in self.ids:
            if d in self.down:
                continue
            node = self.nodes[d]
            others = [o for o in self.ids if o != d]
            for target in node.engine.round_targets(others):
                self.dials.append((d, target))
                try:
                    node.sync_with(self.nodes[target])
                except Exception:
                    pass

    def settle(self, rounds=6, among=None):
        """Rounds until the live PCs (or ``among``) hold the same data. Returns rounds used."""
        group = [self.nodes[d] for d in (among or self.ids) if d not in self.down]
        for i in range(1, rounds + 1):
            self.round()
            if len({n.digest() for n in group}) == 1:
                return i
        raise AssertionError("the PCs did not converge: " + ", ".join(n.digest()[:8] for n in group))


@pytest.fixture
def office(tmp_path):
    made = []

    def make(scores, old=()):
        from tests.sync_harness import SyncHarness
        h = SyncHarness(num_nodes=len(scores), base_dir=tmp_path / f"h{len(made)}")
        made.append(h)
        o = Office(h, scores, old=old)
        o.beacon()
        o.beacon()
        return o
    yield make
    for h in made:
        for node in h.nodes:
            if node.engine is not None and node.engine.running:
                node.engine.stop()
        h.close()


def _add(o, i, prefix, n=3):
    def fn(conn):
        conn.executemany(
            "INSERT INTO clients (notes, is_archived, created_at, updated_at, client_id_token) "
            "VALUES ('n', 0, '2026-12-04T10:00:00Z', '2026-12-04T10:00:00Z', ?)",
            [(f"{prefix}-{k:03d}",) for k in range(n)])
    o.nodes[o.ids[i]].write(fn)


def _tokens(o, i):
    node = o.nodes[o.ids[i]]
    with node.db._connect() as conn:
        return {r[0] for r in conn.execute("SELECT client_id_token FROM clients")}


def test_election_agreement_and_spokes_sync_only_through_the_hub(office):
    o = office([40, 90, 60, 20])
    hub = o.ids[1]
    assert set(o.hubs().values()) == {hub}
    for i in (0, 2, 3):
        _add(o, i, f"pc{i}")
    o.settle()
    spokes = set(o.ids) - {hub}
    assert all(hub in pair for pair in o.dials), "a spoke dialled another spoke"
    assert {d for d, _ in o.dials if d in spokes} == spokes          # every spoke dialled the hub
    assert {"pc0-000", "pc2-000", "pc3-000"} <= _tokens(o, 3)


def test_handover_moves_the_traffic_and_loses_nothing(office):
    o = office([60, 50, 30])
    old_hub, new_hub = o.ids[0], o.ids[1]
    assert set(o.hubs().values()) == {old_hub}
    _add(o, 2, "before")
    o.round()                                       # pc2 -> hub only, so far
    o.scores[new_hub] = 90                          # 50% more: wins after 10 minutes
    for _ in range(61):
        o.beacon()
    o.beacon()                                      # every beacon now names the new hub
    assert set(o.hubs().values()) == {new_hub}
    _add(o, 0, "after")
    o.dials.clear()
    o.settle()
    assert all(new_hub in pair for pair in o.dials)
    assert {"before-000", "after-000"} <= _tokens(o, 2)


def test_hub_killed_mid_way_the_spokes_fall_back_then_elect_a_new_hub(office):
    o = office([90, 50, 40])
    hub, a, b = o.ids
    _add(o, 1, "spoke1")
    o.nodes[a].sync_with(o.nodes[hub])              # the hub has it, has not forwarded it yet
    o.kill(0)
    # The hub's beacons are still in the air for up to a minute: the spokes keep it, their
    # sessions with it fail, and before 60 s they wait.
    o.round()
    assert set(o.nodes[a].engine.round_targets([hub, b])) == {hub}
    assert "spoke1-000" not in _tokens(o, 2)
    o.wall_offset = sync_hub.FALLBACK_SECONDS + 5   # a minute of failures: mesh
    assert set(o.nodes[a].engine.round_targets([hub, b])) == {hub, b}
    o.settle(among=[a, b])
    assert "spoke1-000" in _tokens(o, 2)
    # Unheard for a minute: a new hub among the survivors, and they keep syncing through it.
    for _ in range(7):
        o.beacon()
    assert set(o.hubs([a, b]).values()) == {a}
    _add(o, 2, "later")
    o.settle(among=[a, b])
    # The old hub comes back: one hub again, everybody converges.
    o.revive(0)
    o.wall_offset = 0.0
    for _ in range(3):
        o.beacon()
    assert len(set(o.hubs().values())) == 1
    o.settle()
    assert {"spoke1-000", "later-000"} <= _tokens(o, 0)


def test_partition_two_hubs_then_heal_onto_one(office):
    o = office([60, 30, 70, 20])
    o.split(left=[0, 1], right=[2, 3])
    for _ in range(3):
        o.beacon()
    assert set(o.hubs([o.ids[0], o.ids[1]]).values()) == {o.ids[0]}
    _add(o, 1, "left")
    _add(o, 3, "right")
    o.settle(among=o.ids[:2])
    o.settle(among=o.ids[2:])
    assert "right-000" not in _tokens(o, 1)
    o.join()
    for _ in range(3):
        o.beacon()
    assert set(o.hubs().values()) == {o.ids[2]}
    o.settle()
    assert {"left-000", "right-000"} <= _tokens(o, 1) & _tokens(o, 3)


def test_an_older_build_is_a_mesh_peer_of_every_spoke(office):
    o = office([40, 90, 60], old=[0])               # pc0: no hs in its beacon, no hub rules
    oldpc, hub, spoke = o.ids
    assert set(o.hubs().values()) == {hub}
    assert set(o.nodes[spoke].engine.round_targets([oldpc, hub])) == {oldpc, hub}
    _add(o, 0, "old")
    _add(o, 2, "new")
    o.settle()
    assert {"old-000", "new-000"} <= _tokens(o, 0)


def _score(on_mains):
    return sync_hub_score.compute_score(tier="high", cores=8, ram_gb=16, avg_hours=8,
                                        free_ram_fraction=0.5, cpu_load_percent=10,
                                        on_mains=on_mains, session_seconds=7200)


def test_a_laptop_on_battery_is_not_the_hub_and_hands_over_when_unplugged(office):
    desktop = int(_score(True) / 1.15)              # a desktop on mains, under 25% weaker
    assert _score(False) <= sync_hub_score.BATTERY_CAP < desktop < _score(True)
    o = office([_score(False), desktop, 30])        # the laptop starts on battery
    laptop, desk, _ = o.ids
    assert set(o.hubs().values()) == {desk}
    # On mains the laptop is better, but not 25% better: the desktop stays (sticky).
    o.scores[laptop] = _score(True)
    for _ in range(70):
        o.beacon()
    assert set(o.hubs().values()) == {desk}
    # A laptop that is the hub and gets unplugged hands over within ten minutes.
    o2 = office([_score(True), 30, 20])
    hub = o2.ids[0]
    assert set(o2.hubs().values()) == {hub}
    o2.scores[hub] = _score(False)
    for _ in range(61):
        o2.beacon()
    assert set(o2.hubs().values()) == {o2.ids[1]}
    _add(o2, 2, "spoke")
    o2.settle()
    assert "spoke-000" in _tokens(o2, 0)
