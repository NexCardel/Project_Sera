"""
sera_sync/hub.py
----------------
Lean Sync H2 / H3 (docs/Blueprint/sync-lean-blueprint.md, section 5): one PC carries the office's
sync traffic; the others sync only with it. Mesh stays the fallback.

H2 - election. Every PC decides from the same beacons (field ``hs``, H1):
  * the candidates are this PC and every PC whose beacon (with ``hs``) is under 30 s old;
  * the highest score wins, ties to the lowest ``device_id``;
  * stickiness: the current hub keeps the role until it is unheard for 60 s, or another PC scores at
    least 25% more for 10 minutes in a row;
  * two hubs heard (some beacon's ``hub`` names another PC that is heard): the lower-scoring one
    steps down at once, so PCs that disagreed (one started before hearing the others, a healed
    split network) converge on one hub within a beacon or two;
  * the Admin and the hub are separate roles (nothing here signs anything).
  The hub this PC follows travels in its beacon as ``hub``.

H3 - behaviour (``HubPolicy``, used by sync_engine for timer rounds and pokes):
  * mesh (office setting ``sync_topology`` = mesh, the default until tested): every member;
  * the hub: every member, and it pokes them all after it received changes (forwarding);
  * a spoke: the hub, plus every PC whose beacon has no ``hs`` (an older build: mesh peer), plus any
    other PC some beacon names as hub (a split network: the halves merge through their hubs);
  * fallback: a spoke whose hub is not a reachable member, or whose last session with it failed
    and none succeeded for 60 s, syncs with every member until the hub works again.
  Nothing is ever lost by a change of hub: every PC keeps its own changes until all members acked
  them (compaction floor), and a handover only changes whom the NEXT round dials.

No PySide6 imports. Time comes in through ``now_fn`` so the rules are testable.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Callable, Iterable, Optional

HEARD_SECONDS = 30.0          # a beacon this fresh counts in the election
UNHEARD_SECONDS = 60.0        # the hub loses the role after this long unheard
CHALLENGE_RATIO = 1.25        # a challenger must score at least this much more ...
CHALLENGE_SECONDS = 600.0     # ... for this long
FALLBACK_SECONDS = 60.0       # a spoke whose hub failed this long syncs with everyone

MESH, HUB = "mesh", "hub"
TOPOLOGY_SETTING = "sync_topology"
DEFAULT_TOPOLOGY = MESH       # blueprint: default "hub" only after harness and office testing

_DEVICE_ID_RE = re.compile(r"^[0-9A-Za-z_.:-]{1,80}$")


def valid_device_id(value) -> bool:
    return isinstance(value, str) and bool(_DEVICE_ID_RE.match(value))


def pick(scores: dict) -> Optional[str]:
    """The highest score, ties to the lowest device_id."""
    if not scores:
        return None
    return min(scores, key=lambda dev: (-scores[dev], dev))


class HubElector:
    """Decides which PC is the hub. ``sightings_fn(max_age)`` -> beacon sightings (dicts with
    device_id, hs, hub, seen_at in ``now_fn`` time); ``own_score_fn()`` -> this PC's score."""

    def __init__(self, own_id: str, own_score_fn: Callable[[], Optional[int]],
                 sightings_fn: Callable[[float], list], now_fn: Callable[[], float] = time.monotonic):
        self.own_id = own_id
        self.own_score_fn = own_score_fn
        self.sightings_fn = sightings_fn
        self.now_fn = now_fn
        self._hub: Optional[str] = None
        self._challenger: Optional[str] = None
        self._challenge_since: Optional[float] = None
        self._lock = threading.Lock()

    def _scores(self) -> tuple:
        """({device: score} heard in the last 30 s incl. this PC, {device} heard in the last 60 s,
        {hubs other PCs announce in those 30 s})."""
        now = self.now_fn()
        heard, recent, announced = {}, set(), set()
        for s in self.sightings_fn(UNHEARD_SECONDS) or ():
            dev = s.get("device_id")
            if not dev or dev == self.own_id:
                continue
            age = now - s.get("seen_at", now)
            if age <= UNHEARD_SECONDS:
                recent.add(dev)
            hs = s.get("hs")
            if age <= HEARD_SECONDS and isinstance(hs, int) and not isinstance(hs, bool):
                heard[dev] = hs
                if valid_device_id(s.get("hub")):
                    announced.add(s["hub"])
        try:
            own = self.own_score_fn()
        except Exception:
            own = None
        heard[self.own_id] = own if isinstance(own, int) and not isinstance(own, bool) else 0
        recent.add(self.own_id)
        return heard, recent, announced

    def hub(self) -> str:
        """The hub this PC follows now (this PC itself when it is the hub)."""
        with self._lock:
            heard, recent, announced = self._scores()
            best = pick(heard)
            now = self.now_fn()
            current = self._hub
            if current is None or current not in recent:
                self._set(best)
                return self._hub
            # Split rule: two hubs heard -> the lower one steps down at once, so every PC ends on
            # the same hub (a PC that started before hearing anyone elected itself, for one).
            rivals = {h: heard[h] for h in announced | {current} if h in heard}
            if current in rivals and pick(rivals) != current:
                self._set(pick(rivals))
                return self._hub
            if best == current or current not in heard:
                # the hub is heard but its last scored beacon is a bit old: keep it, no challenge
                self._challenger = self._challenge_since = None
                return current
            if heard[best] >= heard[current] * CHALLENGE_RATIO and heard[best] > heard[current]:
                if self._challenger != best:
                    self._challenger, self._challenge_since = best, now
                elif now - self._challenge_since >= CHALLENGE_SECONDS:
                    self._set(best)
            else:
                self._challenger = self._challenge_since = None
            return self._hub

    def _set(self, dev: Optional[str]) -> None:
        self._hub = dev
        self._challenger = self._challenge_since = None


class HubPolicy:
    """Which members a PC dials in a timer round and pokes after a change (H3)."""

    def __init__(self, own_id: str, elector: HubElector, topology_fn: Callable[[], str],
                 sightings_fn: Callable[[float], list], now_fn: Callable[[], float] = time.time):
        self.own_id = own_id
        self.elector = elector
        self.topology_fn = topology_fn
        self.sightings_fn = sightings_fn
        self.now_fn = now_fn
        self._topology: Optional[str] = None

    def reload(self) -> str:
        """Re-read the topology setting (it is read once and cached: rounds run every 20 s and
        must not open the database for it). Call after the setting changes."""
        try:
            value = self.topology_fn()
        except Exception:
            value = MESH
        self._topology = HUB if value == HUB else MESH
        return self._topology

    def mode(self) -> str:
        return self._topology if self._topology is not None else self.reload()

    def hub(self) -> Optional[str]:
        return self.elector.hub() if self.mode() == HUB else None

    def is_hub(self) -> bool:
        return self.mode() == HUB and self.elector.hub() == self.own_id

    def targets(self, members: Iterable[str], peer_state: Callable[[str], dict]) -> list:
        """The members to dial (and poke). ``peer_state(dev)`` -> {"last_ok": epoch|None,
        "last_error": str|None} from the engine."""
        members = list(members)
        if self.mode() != HUB:
            return members
        hub = self.elector.hub()
        if hub == self.own_id:
            return members
        if hub not in members or self._hub_failing(hub, peer_state):
            return members                          # fallback: mesh until the hub works again
        out = {hub}
        for s in self.sightings_fn(HEARD_SECONDS) or ():
            dev = s.get("device_id")
            if dev in members and s.get("hs") is None:
                out.add(dev)                        # an older build: a mesh peer
            other = s.get("hub")
            if other and other != hub and other in members:
                out.add(other)                      # a split network: merge through the other hub
        return [m for m in members if m in out]

    def _hub_failing(self, hub: str, peer_state) -> bool:
        try:
            st = peer_state(hub) or {}
        except Exception:
            return False
        if not st.get("last_error"):
            return False
        last_ok = st.get("last_ok")
        return last_ok is None or self.now_fn() - last_ok > FALLBACK_SECONDS
