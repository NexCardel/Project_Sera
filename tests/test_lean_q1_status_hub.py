"""
Lean Sync Q1 (docs/Blueprint/sync-lean-blueprint.md, section 3): on an office-mode PC the legacy
SyncPeerService is replaced by sync_status.SyncStatusHub; discovery listens on the beacon port
itself and the manual peer IPs become its unicast destinations.
"""
import json
import types

import pytest

from sera_sync import discovery as sync_discovery
from sera_sync import status as sync_status
class _Db:
    def __init__(self, peers):
        self.settings = {"sync_manual_peers": json.dumps(peers)}

    def get_setting(self, key, default=None):
        return self.settings.get(key, default)

    def set_setting(self, key, value):
        self.settings[key] = value


class _Monitor:
    last_result = {"is_public": False, "categories": [], "method": "test", "error": None}

    def start(self):
        pass

    def stop(self):
        pass


def _hub(peers=(), discovery=None):
    return sync_status.SyncStatusHub(db=_Db(list(peers)), db_path="C:/x/master.db", key_id="k1",
                                     discovery=discovery, network_monitor=_Monitor())


def _discovery():
    return sync_discovery.DiscoveryService(office_tag="0" * 16, device_id="dev-a", device_name="A",
                                           listen=False, enable_broadcast=False)


def test_manual_peers_from_the_setting_become_discovery_destinations():
    d = _discovery()
    hub = _hub(["192.168.1.20", "192.168.1.21:50000", "  "], d)
    hub.start()
    assert d.manual_destinations == [("192.168.1.20", d.beacon_port), ("192.168.1.21", 50000)]


def test_adding_and_removing_a_manual_peer_updates_discovery_and_the_setting():
    d = _discovery()
    hub = _hub(["192.168.1.20"], d)
    hub.start()
    hub.add_manual_peer("10.0.0.5")
    assert ("10.0.0.5", d.beacon_port) in d.manual_destinations
    hub.remove_manual_peer("192.168.1.20")
    assert json.loads(hub.db.settings["sync_manual_peers"]) == []
    assert d.manual_destinations == [("10.0.0.5", d.beacon_port)]


def test_a_synced_setting_change_is_picked_up_by_reload():
    d = _discovery()
    hub = _hub([], d)
    hub.start()
    hub.db.settings["sync_manual_peers"] = json.dumps(["172.16.0.9"])
    hub.reload_manual_peers()
    assert d.manual_destinations == [("172.16.0.9", d.beacon_port)]


def test_devices_list_comes_from_v3_beacon_sightings():
    d = types.SimpleNamespace(beacon_port=49156, manual_destinations=[],
                              get_all_beacon_sightings=lambda age: [
                                  {"device_id": "dev-b", "ip": "192.168.1.30", "name": "Reception",
                                   "host": "PC-RECEP", "sync_port": 49159}])
    peers = _hub(discovery=d).get_peers()
    assert peers[0]["username"] == "Reception" and peers[0]["ip"] == "192.168.1.30"
    assert peers[0]["key_id"] == "k1"                 # same office: the panel shows "Normal"


def test_activity_log_keeps_the_old_interface():
    seen = []
    hub = _hub()
    hub.on_activity = lambda ts, cat, msg: seen.append((cat, msg))
    for i in range(sync_status.MAX_ACTIVITY + 5):
        hub.log_activity("SYNC", f"line {i}", "x" if i == 0 else "")
    assert len(hub.get_activity_history()) == sync_status.MAX_ACTIVITY
    assert seen[0] == ("SYNC", "line 0 - x")
    assert hub.get_network_category()["method"] == "test"


@pytest.mark.parametrize("raw, want", [("1.2.3.4", ("1.2.3.4", 49156)), ("1.2.3.4:9", ("1.2.3.4", 9)),
                                       ("1.2.3.4:x", None), ("", None)])
def test_parse_manual_peer(raw, want):
    assert sync_status.parse_manual_peer(raw, 49156) == want
