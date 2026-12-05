"""Lean Sync Q5: every connection that sets WAL also caps the write log at 8 MB."""
import security
from database import SeraDatabase

LIMIT = 8388608


def _db(tmp_path):
    db_path = str(tmp_path / "test_master.db")
    salt_path = str(tmp_path / "test.salt")
    security.generate_and_save_salt(salt_path)
    hex_key = security.derive_key_hex("testpass123", security.load_salt(salt_path))
    return SeraDatabase(db_path, hex_key, defer_startup_maintenance=True)


def test_master_and_raw_connections_cap_wal(tmp_path):
    db = _db(tmp_path)
    with db._connect() as conn:
        assert conn.execute("PRAGMA journal_size_limit;").fetchone()[0] == LIMIT
    with db._connect_raw() as conn:
        assert conn.execute("PRAGMA journal_size_limit;").fetchone()[0] == LIMIT


def test_sealer_connection_caps_wal(tmp_path):
    from sera_sync import capture as sync_capture
    db = _db(tmp_path)
    conn = sync_capture._open(db.db_path, db.hex_key, 5.0)
    try:
        assert conn.execute("PRAGMA journal_size_limit;").fetchone()[0] == LIMIT
    finally:
        conn.close()
