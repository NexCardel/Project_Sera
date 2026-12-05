"""Tests for start-up key resolution in main.py (Sera Sync v3, WP P1-2).

Verifies key resolution behavior:
- Office mode (when keys/office.json exists):
  - Uses load_dek() via DPAPI
  - Exposes self.key_mode == "office"
  - Exposes self.key_id matching office.json
  - Derives hex_key = dek_hex(dek)
  - Passes hex_key and key_id into SyncPeerService
  - Ignores sera.key completely (never reads or writes it)
  - Falls back to recovery prompt (P1-6) on KeyUnavailable
- No office key (when keys/office.json does not exist):
  - No database yet -> FirstRunDialog (office key only since P4-2 removed the legacy
    password+salt start-up path and its "Legacy: new/join" pages)
  - A database exists (pre-office-key install) -> the P2-8 rejoin/salvage wizard is offered
    directly instead

All tests use pytest's tmp_path; never touches real data directories (§0 rule 2).
"""

import os
import sys
from pathlib import Path
import pytest

import security
import sera_keys
from database import SeraDatabase
from main import SeraApp
from sera_sync.peer import SyncPeerService

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")


class StubSeraApp:
    """Lightweight test harness mirroring SeraApp's key resolution wiring."""
    _resolve_encryption_key = SeraApp._resolve_encryption_key
    _recover_office_dek = SeraApp._recover_office_dek

    def __init__(self, folder: Path):
        self.app_dir = folder
        self.db_path = str(folder / "master.db")
        self.salt_path = str(folder / security.SALT_FILE)
        self.identity_path = folder / "device_identity.txt"
        self.actor_alias = "TestAdmin"
        self.prompt_calls = []
        self.alert_calls = []
        self.key_mode = None
        self.key_id = None
        self.sync_service = None


@windows_only
def test_startup_office_mode_ignores_sera_key(tmp_path, monkeypatch):
    """Office mode: keys/office.json exists -> loads DEK, exposes key_mode='office'
    and key_id, passes them to SyncPeerService, and never reads or writes sera.key.
    """
    monkeypatch.setattr("main.APP_DIR", tmp_path)

    # 1. Setup office mode credentials
    office_id = sera_keys.OfficeInfo.new_office_id()
    dek = sera_keys.new_dek()
    expected_key_id = sera_keys.key_id(dek)
    expected_hex_key = sera_keys.dek_hex(dek)

    info = sera_keys.OfficeInfo(
        office_id=office_id,
        office_name="Aman Office Test",
        key_id=expected_key_id,
    )
    sera_keys.save_office(tmp_path, info)
    sera_keys.store_dek(tmp_path, dek, "SecretMaster123!", office_id)

    # Create encrypted master.db using the DEK
    db_path = str(tmp_path / "master.db")
    db = SeraDatabase(db_path, expected_hex_key, defer_startup_maintenance=True)
    del db

    # Place an invalid / bogus legacy password in sera.key
    # And make sure NO sera.salt exists
    bogus_legacy_content = "bogus_invalid_password_that_must_not_be_read"
    key_file = tmp_path / "sera.key"
    key_file.write_text(bogus_legacy_content, encoding="utf-8")
    salt_file = tmp_path / security.SALT_FILE
    assert not salt_file.exists()

    # Intercept file opens to strictly verify sera.key is never opened (read or write)
    accessed_paths = []
    orig_path_open = Path.open
    def tracked_path_open(self, *args, **kwargs):
        try:
            accessed_paths.append(self.resolve())
        except Exception:
            pass
        return orig_path_open(self, *args, **kwargs)
    monkeypatch.setattr(Path, "open", tracked_path_open)

    # 2. Run start-up key resolution
    app = StubSeraApp(tmp_path)
    key_mode, key_id, hex_key = app._resolve_encryption_key()

    # 3. Assertions on key resolution
    assert key_mode == "office"
    assert app.key_mode == "office"
    assert key_id == expected_key_id
    assert app.key_id == expected_key_id
    assert hex_key == expected_hex_key

    # Assert sera.key was NEVER opened, read, modified, or rewritten
    assert key_file.resolve() not in accessed_paths, "sera.key was accessed during office mode key resolution!"
    assert key_file.exists()
    assert key_file.read_text(encoding="utf-8") == bogus_legacy_content

    # Assert no password prompt was displayed
    assert len(app.prompt_calls) == 0

    # Assert database can be unlocked with resolved key
    test_db = SeraDatabase(db_path, hex_key, defer_startup_maintenance=True)
    assert test_db is not None
    del test_db

    # 4. Assert SyncPeerService wiring
    sync_service = SyncPeerService(
        db_path=app.db_path,
        salt_path=app.salt_path,
        username=app.actor_alias,
        hex_key=hex_key,
        key_id=app.key_id,
    )
    assert sync_service.hex_key == expected_hex_key
    assert sync_service.key_id == expected_key_id


@windows_only
def test_startup_office_mode_without_sera_key(tmp_path, monkeypatch):
    """Office mode starts cleanly when sera.key does not exist at all."""
    monkeypatch.setattr("main.APP_DIR", tmp_path)

    office_id = sera_keys.OfficeInfo.new_office_id()
    dek = sera_keys.new_dek()
    expected_key_id = sera_keys.key_id(dek)
    expected_hex_key = sera_keys.dek_hex(dek)

    info = sera_keys.OfficeInfo(
        office_id=office_id,
        office_name="Aman Office No Legacy Key",
        key_id=expected_key_id,
    )
    sera_keys.save_office(tmp_path, info)
    sera_keys.store_dek(tmp_path, dek, "SecretMaster123!", office_id)

    db_path = str(tmp_path / "master.db")
    db = SeraDatabase(db_path, expected_hex_key, defer_startup_maintenance=True)
    del db

    # Explicitly verify sera.key and sera.salt do NOT exist
    assert not (tmp_path / "sera.key").exists()
    assert not (tmp_path / security.SALT_FILE).exists()

    app = StubSeraApp(tmp_path)
    key_mode, key_id, hex_key = app._resolve_encryption_key()

    assert key_mode == "office"
    assert key_id == expected_key_id
    assert hex_key == expected_hex_key
    assert not (tmp_path / "sera.key").exists(), "sera.key must not be created in office mode"

    sync_service = SyncPeerService(
        db_path=app.db_path,
        salt_path=app.salt_path,
        username=app.actor_alias,
        hex_key=hex_key,
        key_id=app.key_id,
    )
    assert sync_service.hex_key == expected_hex_key
    assert sync_service.key_id == expected_key_id


def test_startup_no_office_key_with_database_offers_rejoin_and_exits_if_declined(tmp_path, monkeypatch):
    """P4-2: keys/office.json missing but master.db exists (a pre-office-key install) ->
    the P2-8 rejoin/salvage wizard is offered instead of the removed legacy password+salt
    path. Declining it (office.json still absent afterwards) exits rather than looping.
    """
    monkeypatch.setattr("main.APP_DIR", tmp_path)

    legacy_password = "legacy_office_pass_789"
    salt_path = str(tmp_path / security.SALT_FILE)
    security.generate_and_save_salt(salt_path)
    salt = security.load_salt(salt_path)
    hex_key = security.derive_key_hex(legacy_password, salt)

    db_path = str(tmp_path / "master.db")
    db = SeraDatabase(db_path, hex_key, defer_startup_maintenance=True)
    del db
    (tmp_path / "sera.key").write_text(legacy_password, encoding="utf-8")

    office_file = tmp_path / "keys" / "office.json"
    assert not office_file.exists()

    calls = []

    def fake_run_pending_rejoin(app_dir, requested):
        calls.append((Path(app_dir), requested))
        return None  # user declined the wizard; nothing changed

    monkeypatch.setattr("ui.dialogs.rejoin_office_dialog.run_pending_rejoin", fake_run_pending_rejoin)

    app = StubSeraApp(tmp_path)
    with pytest.raises(SystemExit):
        app._resolve_encryption_key()

    assert calls == [(tmp_path, True)]
    # The legacy files were never touched by key resolution itself.
    assert (tmp_path / "sera.key").read_text(encoding="utf-8") == legacy_password


def test_startup_no_office_key_with_database_continues_after_successful_rejoin(tmp_path, monkeypatch):
    """Same starting point, but the rejoin wizard succeeds (writes office.json/DEK):
    key resolution re-runs and takes the office-mode branch."""
    monkeypatch.setattr("main.APP_DIR", tmp_path)

    legacy_password = "legacy_office_pass_789"
    salt_path = str(tmp_path / security.SALT_FILE)
    security.generate_and_save_salt(salt_path)
    salt = security.load_salt(salt_path)
    legacy_hex_key = security.derive_key_hex(legacy_password, salt)

    db_path = str(tmp_path / "master.db")
    db = SeraDatabase(db_path, legacy_hex_key, defer_startup_maintenance=True)
    del db

    office_id = sera_keys.OfficeInfo.new_office_id()
    dek = sera_keys.new_dek()
    expected_key_id = sera_keys.key_id(dek)
    expected_hex_key = sera_keys.dek_hex(dek)

    def fake_run_pending_rejoin(app_dir, requested):
        # Simulate a completed rejoin: the office DB (and key) replace this PC's own files.
        app = Path(app_dir)
        (app / "master.db").unlink()
        raw_db = app / "rawPayload.db"
        if raw_db.exists():
            raw_db.unlink()
        info = sera_keys.OfficeInfo(office_id=office_id, office_name="Aman Office", key_id=expected_key_id)
        sera_keys.save_office(app, info)
        sera_keys.store_dek(app, dek, "SecretMaster123!", office_id)
        new_db = SeraDatabase(str(app / "master.db"), expected_hex_key, defer_startup_maintenance=True)
        del new_db
        return None

    monkeypatch.setattr("ui.dialogs.rejoin_office_dialog.run_pending_rejoin", fake_run_pending_rejoin)

    app = StubSeraApp(tmp_path)
    key_mode, key_id, hex_key = app._resolve_encryption_key()

    assert key_mode == "office"
    assert key_id == expected_key_id
    assert hex_key == expected_hex_key


@windows_only
def test_startup_office_mode_with_key_unavailable_recovers_dek(tmp_path, monkeypatch):
    """When DPAPI cannot decrypt (KeyUnavailable), recovery prompt recovers DEK
    from keys/office_key.recovery and re-creates keys/office_key.dpapi.
    """
    monkeypatch.setattr("main.APP_DIR", tmp_path)

    office_id = sera_keys.OfficeInfo.new_office_id()
    dek = sera_keys.new_dek()
    expected_key_id = sera_keys.key_id(dek)
    expected_hex_key = sera_keys.dek_hex(dek)
    recovery_password = "CorrectRecoveryPass1!"

    info = sera_keys.OfficeInfo(
        office_id=office_id,
        office_name="Aman Recovery Test",
        key_id=expected_key_id,
    )
    sera_keys.save_office(tmp_path, info)
    sera_keys.store_dek(tmp_path, dek, recovery_password, office_id)

    # Delete the .dpapi file to simulate KeyUnavailable (e.g. new Windows account)
    dpapi_path = tmp_path / "keys" / "office_key.dpapi"
    dpapi_path.unlink()
    assert not dpapi_path.exists()
    assert (tmp_path / "keys" / "office_key.recovery").exists()

    app = StubSeraApp(tmp_path)
    class MockRecoveryDlg:
        def __init__(self, app_dir, parent=None):
            self.recovered_dek = sera_keys.recover_dek(app_dir, recovery_password)

        def exec(self):
            from PySide6.QtWidgets import QDialog
            return QDialog.Accepted

    monkeypatch.setattr("ui.dialogs.office_recovery_dialog.OfficeRecoveryDialog", MockRecoveryDlg)

    key_mode, key_id, hex_key = app._resolve_encryption_key()

    assert key_mode == "office"
    assert key_id == expected_key_id
    assert hex_key == expected_hex_key
    # The .dpapi file must have been re-created by recover_dek
    assert dpapi_path.exists()
    assert sera_keys.load_dek(tmp_path) == dek


def test_startup_office_mode_key_id_mismatch_aborts(tmp_path, monkeypatch):
    """If loaded DEK key_id does not match office.json, start-up aborts."""
    monkeypatch.setattr("main.APP_DIR", tmp_path)

    office_id = sera_keys.OfficeInfo.new_office_id()
    dek = sera_keys.new_dek()

    # Save office.json with a forged / different key_id
    info = sera_keys.OfficeInfo(
        office_id=office_id,
        office_name="Tampered Office",
        key_id="0123456789abcdef0123456789abcdef",
    )
    sera_keys.save_office(tmp_path, info)

    # Mock load_dek to return the original dek (whose key_id differs)
    monkeypatch.setattr("sera_keys.load_dek", lambda app_dir: dek)

    # Mock QMessageBox.critical so it does not pop up a UI dialog
    monkeypatch.setattr("ui.components.kit.MessageBox.critical", lambda *args: None)

    app = StubSeraApp(tmp_path)
    with pytest.raises(SystemExit):
        app._resolve_encryption_key()


def test_startup_office_mode_corrupt_office_json_aborts(tmp_path, monkeypatch):
    """If keys/office.json exists but is corrupt, start-up aborts and does NOT
    fall back to legacy mode.
    """
    monkeypatch.setattr("main.APP_DIR", tmp_path)

    keys_dir = tmp_path / "keys"
    keys_dir.mkdir(parents=True, exist_ok=True)
    (keys_dir / "office.json").write_text("{this is not valid json", encoding="utf-8")

    monkeypatch.setattr("ui.components.kit.MessageBox.critical", lambda *args: None)

    app = StubSeraApp(tmp_path)
    with pytest.raises(SystemExit):
        app._resolve_encryption_key()
