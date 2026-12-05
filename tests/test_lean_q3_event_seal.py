"""
Lean Sync Q3 (docs/Blueprint/sync-lean-blueprint.md, section 3): writes by other processes are
sealed by a data_version watcher on kept-open connections instead of opening both databases every
5 s, and the engine refreshes its fingerprint on events (60 s safety check) instead of every 5 s.
"""
import os

import pytest

import security
from sera_sync import capture as sync_capture
from sera_sync import engine as sync_engine
from database import SeraDatabase


@pytest.fixture
def db(tmp_path):
    salt_path = os.path.join(tmp_path, "t.salt")
    security.generate_and_save_salt(salt_path)
    key = security.derive_key_hex("testpass123", security.load_salt(salt_path))
    return SeraDatabase(str(tmp_path / "master.db"), key, raw_db_path=str(tmp_path / "rawPayload.db"))


def _watcher(db, calls):
    return sync_capture.DataVersionWatcher({"master": db.db_path, "raw": db.raw_db_path}, db.hex_key,
                                           lambda which: calls.append(list(which)), interval=999)


def _write_from_another_connection(db, which="raw", pending=True):
    path = db.raw_db_path if which == "raw" else db.db_path
    conn = sync_capture._open(path, db.hex_key, 5.0)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS q3_probe (x)")
        conn.execute("INSERT INTO q3_probe VALUES (1)")
        if pending:
            conn.execute("INSERT INTO _sync_pending (tbl, rid, op, key_json) VALUES ('tracker_dump', 1, 'upsert', '[\"g\"]')")
    finally:
        conn.close()


def test_quiet_databases_are_never_sealed(db):
    calls = []
    w = _watcher(db, calls)
    w.check_once()                    # first look: nothing pending
    for _ in range(5):
        w.check_once()
    assert calls == [] and w.checks == 6


def test_another_processes_pending_write_is_sealed_once(db):
    calls = []
    w = _watcher(db, calls)
    w.check_once()
    _write_from_another_connection(db, "raw")
    assert w.check_once() == ["raw"]
    assert calls == [["raw"]]
    assert w.check_once() == []       # data_version unchanged: no page read, no seal


def test_a_write_with_nothing_pending_does_not_seal(db):
    calls = []
    w = _watcher(db, calls)
    w.check_once()
    _write_from_another_connection(db, "master", pending=False)
    assert w.check_once() == [] and calls == []


def test_a_failed_seal_is_tried_again(db):
    tries = []

    def flaky(which):
        tries.append(which)
        if len(tries) == 1:
            raise RuntimeError("locked")

    w = sync_capture.DataVersionWatcher({"raw": db.raw_db_path}, db.hex_key, flaky, interval=999)
    w.check_once()
    _write_from_another_connection(db, "raw")
    w.check_once()
    w.check_once()                    # version unchanged, but the failed seal is retried
    assert len(tries) == 2


def test_the_app_uses_the_watcher_and_the_off_switch_restores_the_timer(db, monkeypatch):
    db.start_seal_timer()
    try:
        assert isinstance(db._seal_timer, sync_capture.DataVersionWatcher)
    finally:
        db.stop_seal_timer()
    monkeypatch.setattr(sync_capture, "LEAN_EVENT_SEAL", False)
    db.start_seal_timer()
    try:
        assert isinstance(db._seal_timer, sync_capture.SealTimer)
    finally:
        db.stop_seal_timer()


def test_fingerprint_safety_interval_and_off_switch(monkeypatch):
    assert sync_engine.SyncEngine._fp_interval() == sync_engine.FINGERPRINT_SAFETY_SECONDS == 60.0
    monkeypatch.setattr(sync_engine, "LEAN_EVENT_FINGERPRINT", False)
    assert sync_engine.SyncEngine._fp_interval() == sync_engine.FINGERPRINT_REFRESH_SECONDS
