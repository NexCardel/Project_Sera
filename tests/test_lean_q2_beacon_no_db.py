"""Lean Sync Q2: beacons never open the database unless the address book changed."""
import sqlite3

from sera_sync import discovery as sync_discovery
from sera_sync.discovery import DiscoveryService, ensure_address_book_table, record_successful_session

DEV_A = "a" * 32
DEV_B = "b" * 32


def _make(tmp_path):
    path = str(tmp_path / "ab.db")
    conn = sqlite3.connect(path)
    ensure_address_book_table(conn)
    opened = []

    def open_db():
        opened.append(1)
        return sqlite3.connect(path)

    svc = DiscoveryService(
        open_db=open_db, office_tag="0" * 16, device_id=DEV_A, device_name="A",
        enable_broadcast=False, listen=False,
    )
    return svc, conn, opened


def test_repeated_beacons_open_database_once(tmp_path):
    svc, conn, opened = _make(tmp_path)
    for _ in range(5):
        svc.send_beacons_now()
    assert len(opened) == 1


def test_address_change_triggers_one_reload(tmp_path):
    svc, conn, opened = _make(tmp_path)
    svc.send_beacons_now()
    assert svc._address_book_ips() == set()
    record_successful_session(conn, DEV_B, "10.9.8.7", 49158)
    assert svc._address_book_ips() == {"10.9.8.7"}
    svc.send_beacons_now()
    svc.send_beacons_now()
    assert len(opened) == 2


def test_failed_reload_keeps_previous_addresses(tmp_path):
    svc, conn, opened = _make(tmp_path)
    record_successful_session(conn, DEV_B, "10.9.8.7", 49158)
    assert svc._address_book_ips() == {"10.9.8.7"}
    svc.open_db = lambda: (_ for _ in ()).throw(sqlite3.OperationalError("locked"))
    sync_discovery._bump_address_book_generation()
    assert svc._address_book_ips() == {"10.9.8.7"}
