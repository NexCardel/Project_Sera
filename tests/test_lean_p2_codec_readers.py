"""
Lean Sync P2/P3 (docv2/Blueprint/sync-lean-blueprint.md, section 6): every SQL read of
tracker_dump.raw_payload_json goes through sera_payload() (sera_db/payload_codec.decode), so a row
packed in the SZ1 format reads exactly like plain text - SELECT lists, LIKE searches and
json_extract alike. Nothing writes the packed form yet (P4); this keeps the readers ready.
"""
import json
import os
import re
from pathlib import Path

import pytest

import security
from database import SeraDatabase
from sera_db import payload_codec

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"tests", "tools", "docs", "docv2", "venv", ".venv", ".restore_points", "build", "dist", ".git"}
# Reads that must see the stored value as it is: (file, the line) -> why.
ALLOWED = {
    ("sera_db/schema.py", "arn_number, capture_method, status, raw_payload_json, captured_by, created_at"):
        "one-time migration of master.db's old tracker_dump (never packed; a master.db connection)",
}
SQL_READ = re.compile(r"\b(SELECT|LIKE|WHERE|json_extract|json_valid|IS NOT NULL)\b", re.I)


def _sources():
    for path in ROOT.rglob("*.py"):
        rel = path.relative_to(ROOT)
        if rel.parts[0] in SKIP_DIRS or any(p.startswith(".") for p in rel.parts[:-1]):
            continue
        yield rel, path.read_text(encoding="utf-8", errors="replace")


def test_no_sql_reads_the_payload_column_without_the_codec():
    """Fails when new code reads raw_payload_json in SQL without sera_payload() (P2 rule)."""
    offenders = []
    for rel, text in _sources():
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if "raw_payload_json" not in line:
                continue
            bare = re.sub(r"sera_payload\(raw_payload_json\)( AS raw_payload_json)?", "", line)
            if not re.search(r"(?<![\w.\"'])raw_payload_json(?![\w\"'])", bare):
                continue
            window = " ".join(lines[max(0, i - 3): i + 1])
            if not SQL_READ.search(window) or re.search(r"\b(INSERT|UPDATE\s+\w+\s+SET|CREATE TABLE)\b", window, re.I):
                continue
            if re.search(r"^\s*(#|def |\"\"\"|''')", line) or "raw_payload_json=" in line or "raw_payload_json:" in line:
                continue
            if (rel.as_posix(), line.strip()) in ALLOWED:
                continue
            offenders.append(f"{rel}:{i + 1}: {line.strip()[:120]}")
    assert offenders == [], "SQL reads raw_payload_json without sera_payload():\n" + "\n".join(offenders)


@pytest.fixture
def db(tmp_path):
    salt_path = os.path.join(tmp_path, "t.salt")
    security.generate_and_save_salt(salt_path)
    key = security.derive_key_hex("testpass123", security.load_salt(salt_path))
    return SeraDatabase(str(tmp_path / "master.db"), key, raw_db_path=str(tmp_path / "rawPayload.db"))


PAN = "ABCPD1234E"


def _seed(db):
    for i, (arn, status) in enumerate((("AA0001", "Filed"), ("AA0002", "Submitted"), ("AA0003", "Draft"))):
        db.insert_tracker_dump(portal="GST Portal (GSTR-1)", arn_number=arn, capture_method="VSDC", status=status,
                               raw_payload_json=json.dumps({"pan": PAN, "device_name": "FRONT-DESK",
                                                            "legalName": f"Firm {i}", "original_author": "PC1"}))


def _pack_all(db):
    with db._connect_raw() as c:
        rows = c.execute("SELECT id, raw_payload_json FROM tracker_dump").fetchall()
        for rid, text in rows:
            c.execute("UPDATE tracker_dump SET raw_payload_json = ? WHERE id = ?", (payload_codec.encode(text), rid))
        assert all(payload_codec.is_packed(r[0]) for r in c.execute("SELECT raw_payload_json FROM tracker_dump"))


def _view(db):
    dumps = sorted(db.get_tracker_dumps(limit=-1), key=lambda d: d["id"])
    slim = sorted(db.get_tracker_dumps(limit=-1, slim=True), key=lambda d: d["id"])
    one = db.get_tracker_dumps(limit=1, dump_id=dumps[0]["id"])
    db.re_resolve_all_tracker_dumps()
    containers = db.get_srpf_containers(limit=-1)
    return dumps, slim, one, containers


def test_packed_rows_read_exactly_like_plain_text(tmp_path):
    plain_db = _make(tmp_path / "plain")
    packed_db = _make(tmp_path / "packed")
    _seed(plain_db)
    _seed(packed_db)
    _pack_all(packed_db)
    a, b = _view(plain_db), _view(packed_db)
    def strip(rows):
        out = []
        for r in rows:
            r = {k: v for k, v in r.items() if k not in ("created_at", "last_updated")}
            if isinstance(r.get("filing_history"), list):
                r["filing_history"] = [{k: v for k, v in h.items() if k != "created_at"} for h in r["filing_history"]]
            out.append(r)
        return out
    for x, y in zip(a, b):
        assert strip(x) == strip(y)
    assert all(isinstance(d["raw_payload_json"], str) for d in b[0])


def test_like_searches_see_inside_packed_rows(db):
    _seed(db)
    _pack_all(db)
    with db._connect_raw() as c:
        n = c.execute("SELECT COUNT(*) FROM tracker_dump WHERE sera_payload(raw_payload_json) LIKE '%original_author%'").fetchone()[0]
        total = c.execute("SELECT COUNT(*) FROM tracker_dump").fetchone()[0]
        bad = c.execute("SELECT sera_payload(x'535A3100')").fetchone()[0]
    assert n == total >= 1 and bad is None           # a damaged packed value reads as no payload


def _make(path):
    os.makedirs(path, exist_ok=True)
    salt_path = os.path.join(path, "t.salt")
    security.generate_and_save_salt(salt_path)
    key = security.derive_key_hex("testpass123", security.load_salt(salt_path))
    return SeraDatabase(os.path.join(path, "master.db"), key, raw_db_path=os.path.join(path, "rawPayload.db"))
