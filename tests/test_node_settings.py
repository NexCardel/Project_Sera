"""Per-node settings (Sera Sync -> Settings): the admin PC sets settings for one workstation.

Covers: only differences are stored, each PC reads its own overrides on top of the office values,
the sync registry entry, the Settings dialog in node mode (only per-node pages, saves to the node,
touches nothing on this PC), the normal dialog locking keys set for this PC, and the Settings tab.

Fictional devices only; throwaway DB under tmp_path.
"""

import os
import sys

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(__file__))
import ui_lock_support as S  # noqa: E402

from sera_sync import schema as sync_schema  # noqa: E402
from sera_db.node_settings import NODE_KEYS, NodeSettingsView  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")

NODE_A = "a1" * 16
NODE_B = "b2" * 16


@pytest.fixture
def db(tmp_path):
    return S.make_db(tmp_path)


# ---------------------------------------------------------------- database

def test_only_differences_from_the_office_are_stored(db):
    db.set_settings_bulk({"theme": "light", "sca_max_uses": "1"})
    got = db.set_node_overrides(NODE_A, {"theme": "light", "sca_max_uses": "3", "scc_opt1_fixed_str": "x"})
    assert got == {"sca_max_uses": "3"}          # same as office: not kept; not a node key: ignored
    db.set_node_overrides(NODE_A, {"sca_max_uses": "1"})
    assert db.get_node_overrides(NODE_A) == {}   # back to the office value: override removed
    assert db.get_office_settings()["sca_max_uses"] == "1"


def test_each_pc_reads_its_own_overrides_over_the_office(db):
    db.set_settings_bulk({"theme": "light", "window_mode": "fullscreen", "scc_enabled": "1"})
    db.set_node_overrides(NODE_A, {"window_mode": "square"})
    db._device_id = NODE_A
    assert db.get_setting("window_mode") == "square"
    assert db.get_all_settings()["window_mode"] == "square"
    assert db.get_setting("theme") == "light"
    db._device_id = NODE_B
    assert db.get_setting("window_mode") == "fullscreen"
    assert db.get_all_settings()["window_mode"] == "fullscreen"
    db._device_id = None
    assert db.get_setting("window_mode") == "fullscreen"


def test_a_stray_row_for_an_office_only_key_is_ignored(db):
    db.set_setting("scc_opt1_fixed_str", "@")
    with db._connect() as conn:
        conn.execute("INSERT INTO node_settings (device_id, key, value) VALUES (?, 'scc_opt1_fixed_str', '#')",
                     (NODE_A,))
    db._device_id = NODE_A
    assert db.get_setting("scc_opt1_fixed_str") == "@"
    assert db.get_all_settings()["scc_opt1_fixed_str"] == "@"
    assert db.get_node_overrides(NODE_A) == {}


def test_node_follows_a_later_office_change_it_did_not_override(db):
    db.set_settings_bulk({"theme": "light", "sca_enabled": "1"})
    db.set_node_overrides(NODE_A, {"sca_enabled": "0"})
    db.set_setting("theme", "dark")
    db._device_id = NODE_A
    assert db.get_setting("theme") == "dark"
    assert db.get_setting("sca_enabled") == "0"


def test_counts_and_clear(db):
    db.set_node_overrides(NODE_A, {"sca_enabled": "0", "vsdc_enabled": "1"})
    db.set_node_overrides(NODE_B, {"window_mode": "square"})
    assert db.node_override_counts() == {NODE_A: 2, NODE_B: 1}
    assert db.clear_node_overrides(NODE_A) == 2
    assert db.node_override_counts() == {NODE_B: 1}


def test_view_reads_office_plus_node_and_writes_the_node(db):
    db.set_settings_bulk({"theme": "light", "sca_max_uses": "1"})
    view = NodeSettingsView(db, NODE_A)
    view.set_settings_bulk({"sca_max_uses": "5", "theme": "light"})
    assert view.get_all_settings()["sca_max_uses"] == "5"
    assert view.get_setting("theme") == "light"
    assert db.get_office_settings()["sca_max_uses"] == "1"
    with pytest.raises(ValueError):
        NodeSettingsView(db, "")


def test_registry_entry_is_admin_signed_and_keyed_by_device_and_key():
    spec = sync_schema.get("node_settings")
    assert spec.mode == sync_schema.ADMIN_LWW
    assert spec.row_key == ("device_id", "key")
    assert spec.db == sync_schema.MASTER_DB


# ---------------------------------------------------------------- Settings dialog

def test_every_node_key_has_a_control_in_the_dialog():
    from ui.dialogs import unified_settings_dialog as usd
    assert set(usd._NODE_KEY_CONTROLS) == set(NODE_KEYS)


@pytest.fixture
def no_outside(monkeypatch):
    """Records anything the dialog would change on this PC itself."""
    outside = []
    from ui.utils import autostart
    monkeypatch.setattr(autostart, "is_autostart_enabled", lambda: False)
    monkeypatch.setattr(autostart, "user_mismatch", lambda: None)
    monkeypatch.setattr(autostart, "apply_autostart",
                        lambda on: (outside.append(("autostart", on)), autostart.AutostartResult(True, "none", ""))[1])
    import automation
    monkeypatch.setattr(automation, "update_extension_settings", lambda **kw: outside.append(("extension", kw)))
    monkeypatch.setattr(automation, "set_assist_engine", lambda v: outside.append(("assist", v)))
    return outside


def test_node_mode_shows_only_per_node_pages_and_saves_to_the_node(db, no_outside):
    from ui.dialogs import unified_settings_dialog as usd
    db.set_settings_bulk({"theme": "light", "window_mode": "fullscreen", "sca_max_uses": "1"})
    dlg = usd.UnifiedSettingsDialog(db, actor="Admin", node={"device_id": NODE_A, "name": "DESK-ASHA"})
    try:
        assert sorted(idx for _it, idx in dlg._nav_items) == sorted(usd._NODE_PAGES)
        assert "DESK-ASHA" in dlg.windowTitle()
        for page in usd._NODE_PAGES:
            dlg._switch_page(page)
        assert not dlg._ancestor(dlg.autostart_check, usd.SettingRow).isVisibleTo(dlg)
        assert not dlg._ancestor(dlg.assist_engine_combo, usd.SettingRow).isVisibleTo(dlg)
        assert not dlg._ancestor(dlg.health_sync_spin, usd.Card).isVisibleTo(dlg)

        dlg.window_mode_combo.setCurrentIndex(dlg.window_mode_combo.findData("square"))
        dlg.sca_max_uses_spin.setValue(4)
        dlg.autostart_check.setChecked(True)
        dlg._on_save_settings()

        assert db.get_node_overrides(NODE_A) == {"window_mode": "square", "sca_max_uses": "4"}
        office = db.get_office_settings()
        assert office["window_mode"] == "fullscreen" and office["sca_max_uses"] == "1"
        assert no_outside == []
    finally:
        S.dispose(dlg)


def test_node_mode_opens_on_the_node_values_and_reset_clears_them(db, no_outside, monkeypatch):
    from ui.dialogs import unified_settings_dialog as usd
    db.set_settings_bulk({"window_mode": "fullscreen"})
    db.set_node_overrides(NODE_A, {"window_mode": "rectangular"})
    dlg = usd.UnifiedSettingsDialog(db, actor="Admin", page="services", node={"device_id": NODE_A, "name": "DESK-A"})
    try:
        assert dlg._stack.currentWidget() is dlg._page_widgets[usd._P_GENERAL]   # services is not a node page
        assert dlg.window_mode_combo.currentData() == "rectangular"
        from PySide6.QtWidgets import QMessageBox
        monkeypatch.setattr(usd.MessageBox, "question", lambda *a, **k: QMessageBox.Yes)
        dlg._on_reset_node()
        assert db.get_node_overrides(NODE_A) == {}
        assert dlg.window_mode_combo.currentData() == "fullscreen"
    finally:
        S.dispose(dlg)


def test_node_mode_mcl_page_is_offered_and_its_ticks_save_office_wide(db, no_outside):
    from PySide6.QtCore import Qt
    from ui.components.kit import Banner
    from ui.dialogs import unified_settings_dialog as usd
    dlg = usd.UnifiedSettingsDialog(db, actor="Admin", page="mcl", node={"device_id": NODE_A, "name": "DESK-A"})
    try:
        page = dlg._page_widgets[usd._P_MCL]
        assert dlg._stack.currentWidget() is page
        assert any("Office-wide" in lbl.text() for b in page.findChildren(Banner)
                   for lbl in b.findChildren(usd.QLabel))
        t = dlg._mcl_list
        item = t.item(0, 4)                               # Q (quick-copy) of the first column
        cid = t.item(0, 0).data(Qt.UserRole)
        want = item.checkState() != Qt.Checked
        item.setCheckState(Qt.Checked if want else Qt.Unchecked)
        dlg._on_save_settings()
        col = next(c for c in db.get_mcl_columns() if c["id"] == cid)
        assert bool(col.get("allow_quick_copy")) == want
        assert db.get_node_overrides(NODE_A) == {}
        assert dlg._dirty_count() == 0
    finally:
        S.dispose(dlg)


def test_normal_dialog_locks_keys_set_for_this_pc_and_never_saves_them_office_wide(db, no_outside):
    from ui.dialogs import unified_settings_dialog as usd
    db.set_settings_bulk({"window_mode": "fullscreen", "mask_reveal_count": "4"})
    db.set_node_overrides(NODE_A, {"window_mode": "square"})
    db._device_id = NODE_A
    dlg = usd.UnifiedSettingsDialog(db, actor="Admin")
    try:
        assert dlg.window_mode_combo.isEnabled() is False
        assert dlg.window_mode_combo.currentData() == "square"
        assert dlg.mask_mode_combo.isEnabled() is True
        dlg.reveal_count_spin.setValue(6)
        dlg._on_save_settings()
        office = db.get_office_settings()
        assert office["window_mode"] == "fullscreen"
        assert office["mask_reveal_count"] == "6"
    finally:
        S.dispose(dlg)


# ---------------------------------------------------------------- Sera Sync -> Settings tab

def _office_dialog(tmp_path):
    from unittest.mock import MagicMock
    import sera_keys
    from sera_sync import office as sync_office
    from database import SeraDatabase
    from ui.dialogs.sera_sync_dialog import SeraSyncDialog
    office = sync_office.create_new_office(tmp_path, "Fictional Office", "OfficeMaster#2026", "Admin PC")
    hex_key = sera_keys.dek_hex(sera_keys.load_dek(tmp_path))
    odb = SeraDatabase(str(tmp_path / "master.db"), hex_key, defer_startup_maintenance=True)
    svc = MagicMock()
    svc.get_peers.return_value = []
    svc.get_activity_history.return_value = []
    svc.get_network_category.return_value = {"is_public": False}
    svc.key_id = office.key_id
    svc.app_dir = tmp_path
    svc.db_path = str(tmp_path / "master.db")
    dlg = SeraSyncDialog(svc, db=odb, actor="Tester")
    dlg._refresh_timer.stop()
    return dlg


def test_settings_tab_lists_the_admin_pc_as_the_default(tmp_path):
    S.app
    import ui.dialogs.sera_sync_dialog as ssd
    dlg = _office_dialog(tmp_path)
    try:
        dlg.tabs.set_current(ssd._TAB_SETTINGS)
        assert dlg.tab_stack.currentIndex() == ssd._TAB_SETTINGS
        dlg._refresh_node_settings()
        table = dlg.node_settings_table
        assert table.rowCount() == 1
        assert table.item(0, 2).text() == "Default for every workstation"
        assert dlg._node_rows[0]["admin"] is True
        assert dlg.node_settings_note.isVisibleTo(dlg) is False      # this PC is the admin
    finally:
        S.dispose(dlg)
