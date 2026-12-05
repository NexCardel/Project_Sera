"""
sera_sync/status.py
-------------------
Lean Sync Q1 (docs/Blueprint/sync-lean-blueprint.md, section 3): what the legacy ``SyncPeerService``
(sera_sync/peer.py) still did for an office-mode PC, without its five threads.

On an office-mode PC Sera Sync v3 does all the syncing; the legacy service only ran a 5 s v2 beacon
sender, a 10 s manual-peer sender, a 5 s peer reaper, the UDP listener that handed v3 beacons to
``DiscoveryService`` and a TCP server whose one action (``fetch_snapshot``) it always refuses to an
office-mode PC. Its jobs move here:

==============================  ==========================================================
Legacy job                      Now
==============================  ==========================================================
UDP listener (v3 beacons)       ``DiscoveryService(listen=True)``
Manual peer IPs                 ``DiscoveryService.manual_destinations``, loaded by
                                ``SyncStatusHub.reload_manual_peers`` (start-up, the panel,
                                a synced ``app_settings`` change)
Activity log, network warning   ``SyncStatusHub`` (same method names as the old service)
Devices list                    v3 beacon sightings
v2 beacons, reaper, TCP 49157   gone (pairing / "Add workstation" use ports 49158 / 49159)
==============================  ==========================================================

A PC still on a legacy (non-office) key keeps ``SyncPeerService``: it has no v3 at all.

No PySide6 imports.
"""

from __future__ import annotations

import datetime
import json
import threading
from pathlib import Path
from typing import Callable, Optional

MAX_ACTIVITY = 300


def parse_manual_peer(addr: str, default_port: int) -> Optional[tuple]:
    """"ip" or "ip:port" -> (ip, port); None for an empty or malformed entry."""
    s = str(addr or "").strip()
    if not s:
        return None
    if s.count(":") == 1:
        ip, _, port = s.partition(":")
        try:
            return ip.strip(), int(port)
        except ValueError:
            return None
    return s, int(default_port)


class SyncStatusHub:
    """Stands in for ``SyncPeerService`` where the UI and the app still talk to it."""

    def __init__(self, db=None, db_path: str = "", key_id: Optional[str] = None, discovery=None,
                 on_activity: Optional[Callable] = None, network_monitor=None):
        self.db = db
        self.db_path = db_path
        self.app_dir = Path(db_path).parent if db_path else None
        self.key_id = key_id
        self.discovery = discovery
        self.on_activity = on_activity
        self._activity: list = []
        self._lock = threading.Lock()
        self._manual: list = []
        self._network_monitor = network_monitor
        self._last_public: Optional[bool] = None
        if network_monitor is None:
            try:
                from sera_sync.network_probe import NetworkCategoryMonitor
                self._network_monitor = NetworkCategoryMonitor(on_change=self._on_network_category_changed)
            except Exception:
                self._network_monitor = None

    # -- lifecycle (no threads of its own besides the network monitor's 10-minute poll)

    def start(self) -> None:
        self.reload_manual_peers()
        if self._network_monitor is not None:
            try:
                self._network_monitor.start()
            except Exception:
                pass

    def stop(self) -> None:
        if self._network_monitor is not None:
            try:
                self._network_monitor.stop()
            except Exception:
                pass

    # -- activity log

    def log_activity(self, cat: str, title: str, detail: str = "") -> None:
        entry = {"timestamp": datetime.datetime.now().strftime("%H:%M:%S"), "category": cat,
                 "title": title, "detail": detail}
        with self._lock:
            self._activity.append(entry)
            if len(self._activity) > MAX_ACTIVITY:
                self._activity = self._activity[-MAX_ACTIVITY:]
        cb = self.on_activity
        if cb is not None:
            try:
                cb(entry["timestamp"], cat, f"{title} - {detail}" if detail else title)
            except Exception:
                pass

    def get_activity_history(self) -> list:
        with self._lock:
            return list(self._activity)

    # -- network category (P0-9b)

    def get_network_category(self) -> dict:
        if self._network_monitor is not None:
            return self._network_monitor.last_result
        return {"is_public": False, "categories": [], "method": "disabled", "error": None}

    def _on_network_category_changed(self, result: dict) -> None:
        was, now = self._last_public, bool(result.get("is_public"))
        self._last_public = now
        if now and was is not True:
            self.log_activity("GUARD", "Public network detected",
                              "Sera Sync is reachable by other devices on this network. "
                              "For security: Windows Settings > Network > set this network to Private.")

    # -- devices seen (v3 beacons)

    def get_peers(self) -> list:
        if self.discovery is None:
            return []
        out = []
        for s in self.discovery.get_all_beacon_sightings(60.0):
            out.append({"username": s.get("name") or "Unknown", "host": s.get("host") or s.get("name") or "",
                        "ip": s.get("ip") or "", "sync_port": s.get("sync_port"), "app_version": "Sera Sync v3",
                        "db_mtime": "—", "client_count": "—", "tracker_count": "—", "key_id": self.key_id,
                        "device_id": s.get("device_id")})
        out.sort(key=lambda p: (p["username"], p["ip"]))
        return out

    # -- manual peers (P0-10): the office-wide setting plus this session's additions

    def _setting_peers(self) -> list:
        if self.db is None or not hasattr(self.db, "get_setting"):
            return []
        try:
            raw = self.db.get_setting("sync_manual_peers", "[]")
            peers = json.loads(raw) if raw else []
            return [str(p).strip() for p in peers if str(p).strip()] if isinstance(peers, list) else []
        except Exception:
            return []

    def get_manual_peers(self) -> list:
        seen, out = set(), []
        for p in self._setting_peers() + list(self._manual):
            if p not in seen:
                seen.add(p)
                out.append(p)
        return out

    def reload_manual_peers(self) -> list:
        """Puts the manual peers into the discovery service's unicast destinations."""
        d = self.discovery
        if d is None:
            return []
        dests = []
        for p in self.get_manual_peers():
            dest = parse_manual_peer(p, getattr(d, "beacon_port", 49156))
            if dest and dest not in dests:
                dests.append(dest)
        d.manual_destinations = dests
        return dests

    def add_manual_peer(self, peer: str) -> None:
        p = str(peer).strip()
        if p and p not in self._manual:
            self._manual.append(p)
        self.reload_manual_peers()

    def set_manual_peers(self, peers: list) -> None:
        self._manual = [str(p).strip() for p in peers if str(p).strip()]
        self.reload_manual_peers()

    def remove_manual_peer(self, peer: str) -> None:
        p = str(peer).strip()
        if not p:
            return
        self._manual = [x for x in self._manual if x != p]
        if self.db is not None and hasattr(self.db, "set_setting"):
            try:
                kept = [x for x in self._setting_peers() if x != p]
                self.db.set_setting("sync_manual_peers", json.dumps(kept))
            except Exception as e:
                print(f"[SyncStatusHub] Failed to remove manual peer from settings: {e}")
        self.reload_manual_peers()

    def send_immediate_beacon(self) -> None:
        if self.discovery is not None:
            self.discovery.send_beacon_soon()

    def send_manual_beacons(self, *_args) -> None:
        """The panel calls this after adding an address: beacon to it now."""
        self.reload_manual_peers()
        self.send_immediate_beacon()
