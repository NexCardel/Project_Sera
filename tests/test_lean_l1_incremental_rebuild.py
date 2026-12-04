"""
Lean Sync L1 (docv2/Blueprint/sync-lean-blueprint.md, section 2): the incremental container rebuild
gives exactly what the full rebuild gives. Each scenario is played twice on two fresh databases from
the same seed: one finishes with re_resolve_tracker_dumps(), the other with
re_resolve_all_tracker_dumps(), and the containers, light rows, tracker identities and notes must
match. Identifiers are fictional.
"""
import json
import os
import random

import pytest

import security
from database import SeraDatabase
from sera_db import tracker_facts

GST = "GST Portal (GSTR-1)"
ITR = "Income Tax Portal"
PCS = ("FRONT-DESK", "BACK-OFFICE")
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"


def make_db(path):
    os.makedirs(path, exist_ok=True)
    salt_path = os.path.join(path, "t.salt")
    security.generate_and_save_salt(salt_path)
    key = security.derive_key_hex("testpass123", security.load_salt(salt_path))
    return SeraDatabase(os.path.join(path, "master.db"), key, raw_db_path=os.path.join(path, "rawPayload.db"))


def pan(i):
    return f"{LETTERS[i % 24]}{LETTERS[(i // 24) % 24]}CP{LETTERS[i % 7]}{1000 + i:04d}{LETTERS[(i * 5) % 24]}"


def ts(minute):
    return f"2026-11-{1 + minute // 1440:02d}T{(minute // 60) % 24:02d}:{minute % 60:02d}:00"


def payload(rng, device, ident):
    body = {"device_name": device, "raw_payload": {"device_name": device}}
    if ident:
        body["pan" if len(ident) == 10 else "gstin"] = ident
    if rng.random() < 0.3:
        body["legalName"] = f"Firm {rng.randint(1, 99)}"
    return json.dumps(body)


class _Rows(list):
    def fetchall(self):
        return list(self)

    def fetchone(self):
        return self[0] if self else None


class Office:
    """Plays a seeded scenario against one database."""

    def __init__(self, db, seed):
        self.db, self.rng = db, random.Random(seed)
        self.clients = {}       # client id -> pan
        self.minute = 0

    def _col(self, label):
        return next(c for c in self.db.get_mcl_columns() if c["label"].upper() == label.upper())

    def add_client(self, i):
        cols = self.db.get_mcl_columns()
        vals = {c["id"]: f"K{i}" for c in cols if c.get("is_internal_pk")}
        vals[self._col("PAN")["id"]] = pan(i)
        try:
            cid = self.db.add_client(vals, notes="", service_ids=[])
        except ValueError:                 # that PAN is already a client (an internal primary key)
            return None
        self.clients[cid] = pan(i)
        return cid

    def sql(self, q, args=()):
        """Runs one statement in its own connection; returns the fetched rows as a _Rows."""
        with self.db._connect_raw() as c:
            return _Rows(c.execute(q, args).fetchall())

    def insert_row(self, ident=None, device=None, portal=None, minute=None, arn=None, method="VSDC"):
        rng = self.rng
        self.minute = minute if minute is not None else self.minute + rng.choice((1, 3, 7, 20))
        device = device or rng.choice(PCS)
        with self.db._connect_raw() as c:
            cur = c.execute(
                "INSERT INTO tracker_dump (client_id, unassigned_identity, portal, period_label, arn_number, "
                "capture_method, status, raw_payload_json, captured_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (None, None, portal or rng.choice((GST, ITR)), rng.choice(("OCT 2026", "NOV 2026", None)),
                 arn or f"AA{rng.randint(10**9, 10**10)}", method, rng.choice(("Submitted", "Filed")),
                 payload(rng, device, ident), device, ts(self.minute)))
            return cur.lastrowid

    def ids(self):
        return [r[0] for r in self.sql("SELECT id FROM tracker_dump ORDER BY id").fetchall()]

    def random_edit(self, n_clients):
        rng = self.rng
        kind = rng.choice(("insert", "insert_bare", "status", "payload", "delete", "client_id",
                           "add_client", "edit_pan", "archive", "note"))
        ids = self.ids()
        if kind == "insert" or not ids:
            self.insert_row(ident=pan(rng.randint(0, n_clients + 5)))
        elif kind == "insert_bare":        # no identity: borrows from a nearby row of its own PC
            self.insert_row(ident=None)
        elif kind == "status":
            self.sql("UPDATE tracker_dump SET status = ? WHERE id = ?", (rng.choice(("Filed", "Verified")), rng.choice(ids)))
        elif kind == "payload":
            rid = rng.choice(ids)
            dev = rng.choice(PCS)
            self.sql("UPDATE tracker_dump SET raw_payload_json = ? WHERE id = ?",
                     (payload(rng, dev, pan(rng.randint(0, n_clients + 5)) if rng.random() < 0.7 else None), rid))
        elif kind == "delete":
            self.sql("DELETE FROM tracker_dump WHERE id = ?", (rng.choice(ids),))
        elif kind == "client_id":           # another PC's rebuild decided a client (arrives by sync)
            cid = rng.choice(list(self.clients)) if self.clients else None
            self.sql("UPDATE tracker_dump SET client_id = ? WHERE id = ?", (cid, rng.choice(ids)))
        elif kind == "add_client":
            self.add_client(rng.randint(0, n_clients + 5) + 100 * rng.randint(0, 1))
        elif kind == "edit_pan" and self.clients:
            cid = rng.choice(list(self.clients))
            new = pan(rng.randint(0, n_clients + 5))
            self.db.update_client_single_field(cid, self._col("PAN")["id"], new, log_action=False)
            self.clients[cid] = new
        elif kind == "archive" and self.clients:
            cid = rng.choice(list(self.clients))
            if rng.random() < 0.5:
                self.db.archive_client(cid)
            else:
                self.db.unarchive_client(cid)
        elif kind == "note":
            keys = [r[0] for r in self.sql("SELECT identity_key FROM client_raw_containers").fetchall()]
            if keys:
                self.db.save_srpf_container_media(rng.choice(keys), f"note {rng.randint(1, 999)}", "")


def state(db):
    with db._connect_raw() as c:
        containers = c.execute(
            "SELECT identity_key, client_id, company_name, proprietor_name, pan, gstin, tan, phone, email, dob, "
            "user_id, portal_profiles, filing_history, raw_aggregates, total_captures, last_updated, notes, "
            "screenshot_path FROM client_raw_containers ORDER BY identity_key").fetchall()
        light = c.execute("SELECT identity_key, history_light, payload_status, total_captures, last_updated, notes "
                          "FROM client_raw_container_light ORDER BY identity_key").fetchall()
        rows = c.execute("SELECT id, client_id, unassigned_identity FROM tracker_dump ORDER BY id").fetchall()
        notes = c.execute("SELECT identity_key, client_id, notes, screenshot_path FROM client_container_notes "
                          "ORDER BY identity_key").fetchall()
    # save_srpf_container_media also mirrors a note into the last history entry; the full rebuild
    # drops that mirror (the note itself lives on in client_container_notes) while the incremental
    # one leaves untouched containers as they are. Not part of what must match.
    def strip(c):
        hist = [{k: v for k, v in h.items() if k != "notes"} for h in json.loads(c[12] or "[]")]
        return c[:12] + (hist,) + c[13:]

    return {"containers": [strip(c) for c in containers], "light": light, "rows": rows, "notes": notes}


def play(path, seed, n_initial, n_edits, finish):
    db = make_db(path)
    office = Office(db, seed)
    for i in range(4):
        office.add_client(i)
    for _ in range(n_initial):
        office.insert_row(ident=pan(office.rng.randint(0, 8)) if office.rng.random() < 0.6 else None)
    db.re_resolve_all_tracker_dumps()
    for _ in range(n_edits):
        office.random_edit(8)
    return db, finish(db)


@pytest.mark.parametrize("seed", range(24))
def test_incremental_equals_full_after_random_edits(tmp_path, seed):
    inc_db, result = play(str(tmp_path / "inc"), seed, 40, 8, lambda d: d.re_resolve_tracker_dumps())
    full_db, _ = play(str(tmp_path / "full"), seed, 40, 8, lambda d: d.re_resolve_all_tracker_dumps())
    assert result is not None, "the incremental rebuild handed over to the full one"
    assert state(inc_db) == state(full_db)


def test_repeated_incremental_rounds_stay_equal(tmp_path):
    def rounds(d, incremental):
        office = Office(d, 99)
        for i in range(3):
            office.add_client(i)
        for _ in range(30):
            office.insert_row(ident=pan(office.rng.randint(0, 6)) if office.rng.random() < 0.5 else None)
        d.re_resolve_all_tracker_dumps()
        for _ in range(5):
            for _ in range(3):
                office.random_edit(6)
            if incremental:
                assert d.re_resolve_tracker_dumps() is not None
            else:
                d.re_resolve_all_tracker_dumps()
        return state(d)

    assert rounds(make_db(str(tmp_path / "a")), True) == rounds(make_db(str(tmp_path / "b")), False)


def test_only_the_touched_container_is_rebuilt(tmp_path):
    db = make_db(str(tmp_path / "d"))
    office = Office(db, 1)
    for i in range(20):
        office.insert_row(ident=pan(i), device="FRONT-DESK", minute=i * 60)
    db.re_resolve_all_tracker_dumps()
    office.sql("UPDATE tracker_dump SET status = 'Verified' WHERE id = ?", (office.ids()[5],))
    res = db.re_resolve_tracker_dumps()
    assert res["rows"] == 1 and res["containers"] == 1
    assert res["keys"] == [pan(5)]


def test_a_bare_row_takes_a_nearby_rows_identity_incrementally(tmp_path):
    db = make_db(str(tmp_path / "d"))
    office = Office(db, 2)
    office.insert_row(ident=pan(1), device="FRONT-DESK", portal=GST, minute=0)
    db.re_resolve_all_tracker_dumps()
    bare = office.insert_row(ident=None, device="FRONT-DESK", portal=GST, minute=5)
    assert db.re_resolve_tracker_dumps() is not None
    assert office.sql("SELECT unassigned_identity FROM tracker_dump WHERE id = ?", (bare,)).fetchone()[0] == pan(1)
    # the nearby row now names another PAN: the bare row follows it
    first = office.ids()[0]
    office.sql("UPDATE tracker_dump SET raw_payload_json = ? WHERE id = ?",
               (json.dumps({"device_name": "FRONT-DESK", "pan": pan(2)}), first))
    assert db.re_resolve_tracker_dumps() is not None
    assert office.sql("SELECT unassigned_identity FROM tracker_dump WHERE id = ?", (bare,)).fetchone()[0] == pan(2)


def test_rows_without_facts_hand_over_to_the_full_rebuild(tmp_path):
    db = make_db(str(tmp_path / "d"))
    office = Office(db, 3)
    office.insert_row(ident=pan(1))
    db.re_resolve_all_tracker_dumps()
    office.sql("DELETE FROM tracker_dump_facts")       # as on a database from before this build
    office.insert_row(ident=pan(2))
    assert db.re_resolve_tracker_dumps() is None


def test_an_old_facts_version_hands_over_to_the_full_rebuild(tmp_path, monkeypatch):
    db = make_db(str(tmp_path / "d"))
    office = Office(db, 4)
    office.insert_row(ident=pan(1))
    db.re_resolve_all_tracker_dumps()
    monkeypatch.setattr(tracker_facts, "FACTS_VERSION", tracker_facts.FACTS_VERSION + 1)
    assert db.re_resolve_tracker_dumps() is None
    db.re_resolve_all_tracker_dumps()
    assert db.re_resolve_tracker_dumps() is not None


def test_too_many_changes_hand_over_to_the_full_rebuild(tmp_path, monkeypatch):
    db = make_db(str(tmp_path / "d"))
    office = Office(db, 5)
    db.re_resolve_all_tracker_dumps()
    monkeypatch.setattr(tracker_facts, "MAX_INCREMENTAL_ROWS", 3)
    for i in range(5):
        office.insert_row(ident=pan(i))
    assert db.re_resolve_tracker_dumps() is None


def test_nothing_changed_writes_nothing_synced(tmp_path):
    """No echo: a quiet rebuild changes no synced table (tracker_dump, client_container_notes)."""
    db = make_db(str(tmp_path / "d"))
    office = Office(db, 6)
    office.add_client(1)
    for _ in range(15):
        office.insert_row(ident=pan(office.rng.randint(0, 3)))
    db.re_resolve_all_tracker_dumps()
    before = state(db)
    res = db.re_resolve_tracker_dumps()
    assert res is not None and res["rows"] == 0 and res["updated"] == 0
    assert state(db) == before


def test_any_writer_marks_facts_stale(tmp_path):
    """The triggers, not the code paths, keep facts honest: a raw UPDATE from any connection counts."""
    db = make_db(str(tmp_path / "d"))
    office = Office(db, 7)
    rid = office.insert_row(ident=pan(1))
    db.re_resolve_all_tracker_dumps()
    assert office.sql("SELECT stale FROM tracker_dump_facts WHERE id = ?", (rid,)).fetchone()[0] == 0
    office.sql("UPDATE tracker_dump SET arn_number = 'X' WHERE id = ?", (rid,))
    assert office.sql("SELECT stale FROM tracker_dump_facts WHERE id = ?", (rid,)).fetchone()[0] > 0
    office.sql("DELETE FROM tracker_dump WHERE id = ?", (rid,))
    db.re_resolve_tracker_dumps()
    assert office.sql("SELECT COUNT(*) FROM tracker_dump_facts").fetchone()[0] == 0
