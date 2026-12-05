"""
Lean Sync H3 (docs/Blueprint/sync-lean-blueprint.md, section 5): the Sera Sync panel's
"Route sync through one hub PC" switch stores the office setting sync_topology and applies it
on this PC at once (HubPolicy.reload), without a restart.
"""
import sys
import types

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")

from tests.test_sync_status_panel_ui import _app, _office_db, _office_sync_service  # noqa: E402


class _Elector:
    def __init__(self, hub):
        self._hub = hub

    def hub(self):
        return self._hub


def _dialog(tmp_path, monkeypatch, answer, hub="f" * 32):
    _app()
    from sera_sync import hub as sync_hub
    from PySide6.QtWidgets import QMessageBox
    from ui.dialogs import sera_sync_dialog
    db = _office_db(tmp_path)
    policy = sync_hub.HubPolicy("e" * 32, _Elector(hub),
                                lambda: db.get_setting(sync_hub.TOPOLOGY_SETTING, sync_hub.DEFAULT_TOPOLOGY),
                                lambda age: [])
    engine = types.SimpleNamespace(hub_policy=policy)
    monkeypatch.setattr(sera_sync_dialog.MessageBox, "question",
                        staticmethod(lambda *a, **k: QMessageBox.Yes if answer else QMessageBox.No))
    dlg = sera_sync_dialog.SeraSyncDialog(_office_sync_service(tmp_path), db=db, actor="Tester",
                                          sync_engine=engine)
    return dlg, db, policy


def test_the_switch_starts_off_and_turning_it_on_applies_at_once(tmp_path, monkeypatch):
    from sera_sync import hub as sync_hub
    dlg, db, policy = _dialog(tmp_path, monkeypatch, answer=True)
    assert not dlg.hub_switch.isChecked() and policy.mode() == sync_hub.MESH
    assert "mesh" in dlg.hub_label.text()
    dlg.hub_switch.setChecked(True)
    assert db.get_setting(sync_hub.TOPOLOGY_SETTING) == sync_hub.HUB
    assert policy.mode() == sync_hub.HUB                      # no restart needed
    assert dlg.hub_label.text().startswith("Hub now:")
    dlg.hub_switch.setChecked(False)
    assert db.get_setting(sync_hub.TOPOLOGY_SETTING) == sync_hub.MESH and policy.mode() == sync_hub.MESH


def test_answering_no_leaves_the_setting_and_the_switch_alone(tmp_path, monkeypatch):
    from sera_sync import hub as sync_hub
    dlg, db, policy = _dialog(tmp_path, monkeypatch, answer=False)
    dlg.hub_switch.setChecked(True)
    assert not dlg.hub_switch.isChecked()
    assert (db.get_setting(sync_hub.TOPOLOGY_SETTING, sync_hub.DEFAULT_TOPOLOGY)) == sync_hub.MESH
    assert policy.mode() == sync_hub.MESH


def test_a_setting_synced_in_from_another_pc_shows_after_reload(tmp_path, monkeypatch):
    from sera_sync import hub as sync_hub
    dlg, db, policy = _dialog(tmp_path, monkeypatch, answer=True, hub="e" * 32)
    db.set_setting(sync_hub.TOPOLOGY_SETTING, sync_hub.HUB)   # as if it arrived by sync
    assert policy.mode() == sync_hub.MESH                     # cached until the app reloads it
    policy.reload()
    dlg._refresh_hub_switch()
    assert dlg.hub_switch.isChecked()
    assert dlg.hub_label.text() in ("This PC is the hub now.", "Hub now: eeeeeeee.")
