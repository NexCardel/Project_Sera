"""Sync CPU blueprint Part B (docs/Blueprint/sync-cpu-blueprint.md): sync only when something
changed. The v3 beacon carries a fingerprint ``vh`` of this PC's sync data (B1); the timer round
skips a PC whose fresh beacon shows the same fingerprint (B2); pokes are unchanged (B3); a full
session still runs with every PC at least every SAFETY_NET_SECONDS (B4); a changed fingerprint
goes out in an early beacon (B5). A PC on an older build sends no ``vh`` and is synced every
round as before.

Engine tests use real harness nodes on 127.0.0.1. tmp_path only; invented data only.
"""

import sys
import threading
import time

import pytest

from sera_sync import discovery as sync_discovery
from sera_sync import engine as sync_engine
from sera_sync.discovery import DiscoveryService, encode_beacon, make_beacon_payload, parse_beacon

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")

TAG = "1234567890abcdef"
DEV_1 = "a" * 32
DEV_2 = "b" * 32
FP = "0123456789abcdef"


@pytest.fixture
def cluster(tmp_path):
    made = []

    def make(n=2):
        from tests.sync_harness import SyncHarness
        h = SyncHarness(num_nodes=n, base_dir=tmp_path / f"h{len(made)}")
        made.append(h)
        return h
    yield make
    for h in made:
        for node in h.nodes:
            if node.engine is not None and node.engine.running:
                node.engine.stop()
        h.close()


def _add_clients(node, n, prefix):
    def fn(conn):
        conn.executemany(
            "INSERT INTO clients (notes, is_archived, created_at, updated_at, client_id_token) "
            "VALUES ('n', 0, '2026-09-25T10:00:00Z', '2026-09-25T10:00:00Z', ?)",
            [(f"{prefix}-{i:05d}",) for i in range(n)])
    node.write(fn)


def _fp(engine):
    """The fingerprint as the scheduler would compute it (outside a running engine)."""
    with engine._keeping_conns():
        return engine._compute_fingerprint()


# ---------------------------------------------------------------- B1 beacon field

def test_beacon_carries_a_valid_fingerprint():
    body = parse_beacon(encode_beacon(make_beacon_payload(TAG, DEV_1, "PC", fingerprint=FP)))
    assert body["vh"] == FP


@pytest.mark.parametrize("bad", ["", "XYZ", "0123", "g" * 16, "a" * 65, 12345])
def test_malformed_fingerprint_is_left_out(bad):
    assert "vh" not in make_beacon_payload(TAG, DEV_1, "PC", fingerprint=bad)
    raw = make_beacon_payload(TAG, DEV_1, "PC")
    raw["vh"] = bad
    body = parse_beacon(encode_beacon(raw))
    assert body is not None and "vh" not in body


def test_old_build_beacon_still_parses_without_fingerprint():
    body = parse_beacon(encode_beacon(make_beacon_payload(TAG, DEV_1, "PC")))
    assert body is not None and "vh" not in body


def test_sighting_keeps_the_fingerprint_only_while_fresh(monkeypatch):
    svc = DiscoveryService(office_tag=TAG, device_id=DEV_2, device_name="B",
                           enable_broadcast=False, listen=False)
    monkeypatch.setattr(svc, "_send_unicast_reply", lambda *a, **k: None)
    svc.handle_datagram(encode_beacon(make_beacon_payload(TAG, DEV_1, "A", fingerprint=FP)), "10.0.0.5")
    assert svc.get_beacon_fingerprint(DEV_1) == FP
    with svc._sightings_lock:
        svc._beacon_sightings[DEV_1]["seen_at"] -= 31.0
    assert svc.get_beacon_fingerprint(DEV_1, max_age_seconds=30.0) is None
    # A newer beacon without vh (PC went back to an old build) clears it.
    svc.handle_datagram(encode_beacon(make_beacon_payload(TAG, DEV_1, "A")), "10.0.0.5")
    assert svc.get_beacon_fingerprint(DEV_1) is None


def test_own_beacon_uses_fingerprint_fn():
    svc = DiscoveryService(office_tag=TAG, device_id=DEV_1, device_name="A",
                           enable_broadcast=False, listen=False, fingerprint_fn=lambda: FP)
    sent = []

    class Sock:
        def sendto(self, packet, addr):
            sent.append(parse_beacon(packet))
    svc._send_unicast_reply(Sock(), "10.0.0.6", sync_discovery.BEACON_PORT)
    assert sent and sent[0]["vh"] == FP
    svc.fingerprint_fn = lambda: (_ for _ in ()).throw(RuntimeError("engine gone"))
    sent.clear()
    svc._send_unicast_reply(Sock(), "10.0.0.6", sync_discovery.BEACON_PORT)
    assert sent and "vh" not in sent[0]


def test_send_beacon_soon_sends_early_but_rate_limited(monkeypatch):
    svc = DiscoveryService(office_tag=TAG, device_id=DEV_1, device_name="A",
                           enable_broadcast=False, listen=False)
    sends = []
    monkeypatch.setattr(svc, "send_beacons_now", lambda: sends.append(time.monotonic()))
    svc.start()
    try:
        deadline = time.monotonic() + 2.0
        while not sends and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(sends) == 1                              # the start-up beacon
        for _ in range(5):
            svc.send_beacon_soon()                          # a burst of changes: one early beacon
        deadline = time.monotonic() + 3.0
        while len(sends) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.3)
        assert len(sends) == 2                              # early, well before the 10 s interval
        assert sends[1] - sends[0] >= sync_discovery.BEACON_SOON_MIN_GAP_SECONDS - 0.05
    finally:
        svc.stop()


# ---------------------------------------------------------------- engine fingerprint

@windows_only
def test_fingerprints_match_after_a_session_and_differ_after_a_write(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    _add_clients(n0, 3, "FP")
    assert _fp(n0.engine) != _fp(n1.engine)
    assert n0.sync_with(n1).ok
    assert _fp(n0.engine) == _fp(n1.engine)
    _add_clients(n1, 1, "FP2")
    assert _fp(n0.engine) != _fp(n1.engine)


@windows_only
def test_fingerprint_change_asks_for_an_early_beacon(cluster):
    h = cluster(2)
    n0 = h.nodes[0]
    eng = n0.engine
    calls = []
    eng._on_fingerprint_changed = lambda: calls.append(1)
    with eng._keeping_conns():
        eng.refresh_fingerprint()
        assert calls == [1]
        eng.refresh_fingerprint()
        assert calls == [1]                                 # unchanged: no extra beacon
        _add_clients(n0, 1, "SOON")
        eng.refresh_fingerprint()
        assert calls == [1, 1]


@windows_only
def test_stopped_engine_advertises_no_fingerprint(cluster):
    h = cluster(2)
    eng = h.nodes[0].engine
    eng._fingerprint = FP
    assert not eng.running and eng.fingerprint() is None


# ---------------------------------------------------------------- B2 / B4 skip rules

@windows_only
def test_timer_skips_only_a_matching_recently_synced_pc(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    eng, dev = n0.engine, n1.device_id
    theirs = {"vh": None}
    eng._peer_fingerprint = lambda d, max_age_seconds=30.0: theirs["vh"]
    with eng._keeping_conns():
        eng.refresh_fingerprint()
    mine = eng._fingerprint

    theirs["vh"] = mine
    assert not eng._in_sync_skips(dev)                      # never had a session: no skip
    assert n0.sync_with(n1).ok
    with eng._keeping_conns():
        eng.refresh_fingerprint()
    theirs["vh"] = eng._fingerprint
    assert eng._in_sync_skips(dev)
    assert eng.peer_status()[dev]["in_sync_at"] is not None

    theirs["vh"] = None                                     # older build, or no fresh beacon
    assert not eng._in_sync_skips(dev)
    theirs["vh"] = "f" * 16                                 # different data
    assert not eng._in_sync_skips(dev)

    theirs["vh"] = eng._fingerprint
    later = time.monotonic() + sync_engine.SAFETY_NET_SECONDS
    assert not eng._in_sync_skips(dev, now=later)           # B4: the safety-net session is due

    eng._fingerprint = None                                 # own fingerprint unknown
    assert not eng._in_sync_skips(dev)


@windows_only
def test_skipped_pc_still_shows_online(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    eng, dev = n0.engine, n1.device_id
    assert n0.sync_with(n1).ok
    with eng._lock:
        eng._peers[dev]["last_ok"] = time.time() - 200      # last session 200 s ago
    assert not eng.peer_status()[dev]["online"]
    with eng._keeping_conns():
        eng.refresh_fingerprint()
    eng._peer_fingerprint = lambda d, max_age_seconds=30.0: eng._fingerprint
    assert eng._in_sync_skips(dev)
    assert eng.peer_status()[dev]["online"]


@windows_only
def test_scheduler_round_skips_in_sync_pc_and_syncs_a_changed_one(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    assert n0.sync_with(n1).ok
    eng = n0.engine
    eng.interval, eng.jitter = 0.2, 0.0
    peer_eng = n1.engine
    # n1's beacon, as n0's discovery would see it: n1's fingerprint now.
    eng._peer_fingerprint = lambda d, max_age_seconds=30.0: _fp(peer_eng)
    dialled, results = [], []
    real = eng.sync_with

    def spy(d):
        dialled.append(d)
        results.append(real(d))
        return results[-1]
    eng.sync_with = spy
    eng.start()
    try:
        deadline = time.monotonic() + 5.0
        while eng._activity["in_sync"] < 3 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert eng._activity["in_sync"] >= 3
        assert dialled == []                                # quiet: no session at all

        _add_clients(n1, 2, "BUSY")                         # n1 changed; its poke is not wired here
        deadline = time.monotonic() + 10.0
        while not results and time.monotonic() < deadline:
            time.sleep(0.05)
        assert dialled[0] == n1.device_id and results[0].ok, results[0].error
        assert results[0].received == 2
        # Applying can leave n0 with changes of its own to send back (also before Part B): the
        # fingerprints still differ, so the timer keeps dialling until both hold the same data,
        # then goes back to skipping.
        deadline = time.monotonic() + 10.0
        while _fp(eng) != _fp(peer_eng) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert _fp(eng) == _fp(peer_eng)
        skips, n_dialled = eng._activity["in_sync"], len(dialled)
        deadline = time.monotonic() + 5.0
        while eng._activity["in_sync"] < skips + 3 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert eng._activity["in_sync"] >= skips + 3
        assert len(dialled) <= n_dialled + 1                # at most the session already running
    finally:
        eng.stop()
    assert all(r.ok for r in results)
    assert n0.digest() == n1.digest()


@windows_only
def test_pc_without_fingerprint_is_synced_every_round(cluster):
    """Mixed builds: a PC on an old build sends no vh and is dialled every timer round."""
    h = cluster(2)
    n0, n1 = h.nodes
    assert n0.sync_with(n1).ok
    eng = n0.engine
    eng.interval, eng.jitter = 0.2, 0.0
    eng._peer_fingerprint = lambda d, max_age_seconds=30.0: None
    dialled = []
    real = eng.sync_with
    eng.sync_with = lambda d: dialled.append(d) or real(d)
    eng.start()
    try:
        deadline = time.monotonic() + 5.0
        while len(dialled) < 3 and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        eng.stop()
    assert len(dialled) >= 3 and eng._activity["in_sync"] == 0


@windows_only
def test_poke_is_never_skipped(cluster):
    h = cluster(2)
    n0, n1 = h.nodes
    assert n0.sync_with(n1).ok
    eng = n0.engine
    with eng._keeping_conns():
        eng.refresh_fingerprint()
    eng._peer_fingerprint = lambda d, max_age_seconds=30.0: eng._fingerprint   # "in sync"
    dialled = threading.Event()
    real = eng.sync_with
    eng.sync_with = lambda d: (dialled.set(), real(d))[1]
    eng.poke_debounce = 0.05
    eng.start()
    try:
        assert eng.handle_poke(sync_engine.make_poke(eng.office_tag, n1.device_id))
        assert dialled.wait(3.0)
    finally:
        eng.stop()


@windows_only
def test_activity_line_counts_in_sync_skips(cluster):
    h = cluster(2)
    eng = h.nodes[0].engine
    eng._count("in_sync", 7)
    line = eng._log_activity(force=True)
    assert "7 skipped as in sync" in line          # Part C appends its counters after it
