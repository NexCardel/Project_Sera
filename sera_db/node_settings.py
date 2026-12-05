"""
sera_db/node_settings.py - per-node settings (Sera Sync -> Settings tab).

The admin PC can give one workstation (node) its own value for some settings. Those values live in
`node_settings` (device_id, key, value), replicated admin-signed (sync_schema: admin_lww), so only
the admin PC can change them and every PC receives them. A PC reads only the rows for its own
device_id; any key it has no row for falls back to the office-wide `app_settings` value, which is
what the admin PC's own Settings dialog edits.

Only keys in NODE_KEYS can be set per node. Everything else (Admin PIN, SCC formulas, sync peers,
MCL, services, ...) stays office-wide. Rows are written only where the node's value differs from
the office value, so a node follows a later office change for every setting it does not override.

No Qt here.
"""

from __future__ import annotations

# Settings the admin PC may set per node. Keep in step with the Settings dialog's
# _NODE_KEY_CONTROLS (tests/test_node_settings.py checks it).
NODE_KEYS = frozenset({
    # General
    "theme", "window_mode", "mask_mode", "mask_reveal_count", "clipboard_clear_seconds",
    "quick_copy_enabled", "run_in_background",
    # Action Buttons
    "show_hide_btn_enabled",
    # SCA
    "sca_enabled", "sca_action_mode", "sca_max_uses",
    # Tracker
    "sgt_mode", "sgt_record_pages", "sdis_record", "vsdc_hud_enabled",
    "vsdc_enabled", "vsdc_x_enabled", "vsdc247_enabled", "vsdc247_verify",
})


class NodeSettingsMixin:
    """Mixed into SeraDatabase. Reads/writes the node_settings table."""

    def get_office_settings(self) -> dict:
        """app_settings as stored: the office-wide values, without this PC's own overrides."""
        with self._connect() as conn:
            return {k: v for k, v in conn.execute("SELECT key, value FROM app_settings").fetchall()}

    def get_node_overrides(self, device_id: str) -> dict:
        """{key: value} the admin PC set for one node (only NODE_KEYS)."""
        if not device_id:
            return {}
        with self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM node_settings WHERE device_id = ?",
                                (device_id,)).fetchall()
        return {k: v for k, v in rows if k in NODE_KEYS}

    def own_node_overrides(self) -> dict:
        """This PC's overrides, {} when it has none or no device id yet."""
        return self.get_node_overrides(getattr(self, "_device_id", None))

    def node_override_counts(self) -> dict:
        """{device_id: number of overridden settings} for every node that has any."""
        keys = sorted(NODE_KEYS)
        marks = ",".join("?" * len(keys))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT device_id, COUNT(*) FROM node_settings WHERE key IN ({marks}) GROUP BY device_id",
                keys).fetchall()
        return {d: n for d, n in rows}

    def set_node_overrides(self, device_id: str, values: dict) -> dict:
        """Saves the node's values for the keys given. A value equal to the office value removes
        the override (the node then follows the office); other keys are ignored. Returns the node's
        overrides afterwards. Must run on the admin PC: sync only accepts its signed changes."""
        if not device_id:
            raise ValueError("A node needs a device id.")
        with self._connect() as conn:
            office = {k: v for k, v in conn.execute("SELECT key, value FROM app_settings").fetchall()}
            for key, value in values.items():
                if key not in NODE_KEYS:
                    continue
                value = "" if value is None else str(value)
                if office.get(key) == value:
                    conn.execute("DELETE FROM node_settings WHERE device_id = ? AND key = ?", (device_id, key))
                else:
                    conn.execute(
                        "INSERT INTO node_settings (device_id, key, value) VALUES (?, ?, ?) "
                        "ON CONFLICT(device_id, key) DO UPDATE SET value = excluded.value "
                        "WHERE node_settings.value IS NOT excluded.value",
                        (device_id, key, value))
        return self.get_node_overrides(device_id)

    def clear_node_overrides(self, device_id: str) -> int:
        """Removes every override of one node (it follows the office again). Returns how many."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM node_settings WHERE device_id = ?", (device_id,))
            return cur.rowcount or 0


class NodeSettingsView:
    """The settings of one node, shaped like the database's settings API, for the Settings dialog:
    reads give the office values with the node's overrides on top; writes go to node_settings."""

    def __init__(self, db, device_id: str):
        if not device_id:
            raise ValueError("A node needs a device id.")
        self.db = db
        self.device_id = device_id

    def get_all_settings(self) -> dict:
        merged = self.db.get_office_settings()
        merged.update(self.db.get_node_overrides(self.device_id))
        return merged

    def get_setting(self, key: str, default=None):
        return self.get_all_settings().get(key, default)

    def set_settings_bulk(self, settings: dict) -> dict:
        return self.db.set_node_overrides(self.device_id, settings)

    def set_setting(self, key: str, value) -> dict:
        return self.set_settings_bulk({key: value})

    def overrides(self) -> dict:
        return self.db.get_node_overrides(self.device_id)

    def clear(self) -> int:
        return self.db.clear_node_overrides(self.device_id)
