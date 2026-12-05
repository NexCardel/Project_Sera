"""
sera_db/tracker_facts.py
------------------------
Lean Sync L1 (docv2/Blueprint/sync-lean-blueprint.md, section 2): the small per-row facts the tracker
container rebuild needs, kept beside ``tracker_dump`` in rawPayload.db so an incremental rebuild never
has to parse every portal page.

Tables (LOCAL in sync_schema: derived on each PC, never replicated):

* ``tracker_dump_facts``  one row per tracker_dump row: identity candidates read from the payload,
  the capturing PC, portal, created_at, capture method, and ``container_key`` = the container the
  row was last folded into ON THIS PC. ``stale`` > 0 means the row changed since.
* ``tracker_dump_fact_cands``  (row id, candidate), to find rows by PAN/GSTIN/TAN.
* ``tracker_identity_map``  identity -> client id as last used by a rebuild ('' identity marks an
  unarchived client with no identity; every unarchived client has a row), so a client edit is found
  by comparing maps.

Freshness does not depend on any write path remembering to update facts: triggers on tracker_dump
bump ``stale`` on every insert, update and delete, from any process. A row with no facts row at
all (written before this build, or after a full rebuild wiped stubs) makes the incremental rebuild
hand over to the full one, which refills every fact.

No PySide6 imports. Never logs payload text.
"""

from __future__ import annotations

import json
from datetime import datetime

FACTS_VERSION = 1            # bump when identity matching rules change: old facts force one full rebuild
NEARBY_SECONDS = 900         # the full rebuild's "nearby rows" window
MAX_INCREMENTAL_ROWS = 2000  # above this many affected rows, the full rebuild runs instead

TRIGGERS = ("lean_facts_ai", "lean_facts_au", "lean_facts_ad")


def ensure_tables(conn) -> None:
    """Creates the facts tables and their triggers (idempotent). Call after tracker_dump exists."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tracker_dump_facts (
            id              INTEGER PRIMARY KEY,
            stale           INTEGER NOT NULL DEFAULT 1,
            facts_version   INTEGER,
            container_key   TEXT,
            candidates_json TEXT,
            device_name     TEXT,
            portal          TEXT,
            created_at      TEXT,
            capture_method  TEXT
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tdf_container ON tracker_dump_facts(container_key);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tdf_device_portal ON tracker_dump_facts(device_name, portal);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tdf_stale ON tracker_dump_facts(stale) WHERE stale > 0;")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tracker_dump_fact_cands (
            id   INTEGER NOT NULL,
            cand TEXT NOT NULL,
            PRIMARY KEY (id, cand)
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tdfc_cand ON tracker_dump_fact_cands(cand);")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tracker_identity_map (
            identity  TEXT NOT NULL,
            client_id INTEGER NOT NULL,
            PRIMARY KEY (identity, client_id)
        );
    """)
    # Any change to a tracker_dump row, by any writer in any process, marks its facts stale.
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS lean_facts_ai AFTER INSERT ON tracker_dump BEGIN
            INSERT INTO tracker_dump_facts (id, stale) VALUES (NEW.id, 1)
            ON CONFLICT(id) DO UPDATE SET stale = stale + 1;
        END;
    """)
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS lean_facts_au AFTER UPDATE ON tracker_dump BEGIN
            UPDATE tracker_dump_facts SET stale = stale + 1 WHERE id = OLD.id OR id = NEW.id;
        END;
    """)
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS lean_facts_ad AFTER DELETE ON tracker_dump BEGIN
            UPDATE tracker_dump_facts SET stale = stale + 1 WHERE id = OLD.id;
        END;
    """)


def norm_key(key) -> str:
    """A container key as client_raw_containers stores it."""
    return str(key).strip().upper()


def parse_ts(value):
    """datetime of a created_at, as the full rebuild parses it (raises on a bad value)."""
    return datetime.fromisoformat(value)


def effective_candidates(direct: list, row: dict, earlier_same_pc_portal: list, is_sgt: bool) -> list:
    """The candidates the full rebuild gives ``row``: its own, or (not SGT, has a device and
    created_at) those of the latest EARLIER row of the same portal and PC within 15 minutes that
    has some. ``earlier_same_pc_portal``: those earlier rows in rebuild order, each a dict with
    created_at and cands. Same exception behaviour as the full rebuild (a bad timestamp stops the
    search)."""
    cands = list(direct)
    if cands or not row.get("created_at") or not row.get("device_name") or is_sgt:
        return cands
    try:
        t0 = parse_ts(row["created_at"])
        for nearby in reversed(earlier_same_pc_portal):
            if not nearby.get("created_at"):
                continue
            tn = parse_ts(nearby["created_at"])
            if abs((t0 - tn).total_seconds()) <= NEARBY_SECONDS:
                if nearby["cands"]:
                    return list(nearby["cands"])
    except Exception:
        pass
    return cands


def resolve(row: dict, cands: list, identity_to_cid: dict, all_clients) -> tuple:
    """(new client id, new unassigned identity, container key, key before) exactly as the full
    rebuild decides them for one row."""
    matched_id = None
    for cand in cands:
        if cand in identity_to_cid:
            matched_id = identity_to_cid[cand]
            break
    if not matched_id and row.get("client_id") and row["client_id"] in all_clients:
        matched_id = row["client_id"]
    new_cid = matched_id
    new_unassigned = None if matched_id else (cands[0] if cands else row.get("unassigned_identity"))
    old_key = stored_key(row)
    if new_cid:
        c_key = f"CLI-{new_cid:05d}"
    elif cands:
        c_key = cands[0]
    else:
        c_key = new_unassigned or f"UNASSIGNED_{row['id']}"
    return new_cid, new_unassigned, c_key, old_key


def stored_key(row: dict) -> str:
    """The container key the row's stored client_id / unassigned_identity point at."""
    if row.get("client_id"):
        return f"CLI-{row['client_id']:05d}"
    return row.get("unassigned_identity") or f"UNASSIGNED_{row['id']}"


def write_facts(conn, row_id: int, cands: list, device: str, portal, created_at, method, container_key) -> None:
    conn.execute(
        """INSERT INTO tracker_dump_facts (id, stale, facts_version, container_key, candidates_json,
               device_name, portal, created_at, capture_method)
           VALUES (?, 0, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET stale = 0, facts_version = excluded.facts_version,
               container_key = excluded.container_key, candidates_json = excluded.candidates_json,
               device_name = excluded.device_name, portal = excluded.portal,
               created_at = excluded.created_at, capture_method = excluded.capture_method""",
        (row_id, FACTS_VERSION, norm_key(container_key), json.dumps(cands), device, portal, created_at, method))
    conn.execute("DELETE FROM tracker_dump_fact_cands WHERE id = ?", (row_id,))
    for c in cands:
        conn.execute("INSERT OR IGNORE INTO tracker_dump_fact_cands (id, cand) VALUES (?, ?)", (row_id, c))


def store_identity_map(conn, identity_to_cid: dict, all_clients) -> None:
    conn.execute("DELETE FROM tracker_identity_map")
    conn.executemany("INSERT OR IGNORE INTO tracker_identity_map (identity, client_id) VALUES (?, ?)",
                     [(k, v) for k, v in identity_to_cid.items()] + [("", c) for c in all_clients])


def load_identity_map(conn) -> tuple:
    """(identity -> client id, set of unarchived client ids) as stored, or (None, None) if empty."""
    rows = conn.execute("SELECT identity, client_id FROM tracker_identity_map").fetchall()
    if not rows:
        return None, None
    ident, clients = {}, set()
    for k, v in rows:
        if k == "":
            clients.add(v)
        else:
            ident[k] = v
    return ident, clients


def needs_full(conn) -> bool:
    """True when some tracker_dump row has no current facts (never filled, or an old version)."""
    row = conn.execute(
        """SELECT 1 FROM tracker_dump t LEFT JOIN tracker_dump_facts f ON f.id = t.id
           WHERE f.id IS NULL OR (f.stale = 0 AND (f.facts_version IS NOT ? OR f.container_key IS NULL))
           LIMIT 1""", (FACTS_VERSION,)).fetchone()
    return row is not None
