"""SDIS Part Q: the synced sdis_fields table -> sdis_fields.json, SGT's third spec file.

Hand-made, fictional values only; every file under tmp_path (SDIS_FIELDS_PATH points there).
"""

import json

import pytest

from core.sdis import register
from core.sgt.specs import specs

BASE = [specs.BUILTIN_FIELDS_PATH]


def _row(section="profile"):
    """A registered spec as Sera Distill drafted it (SDISv1's drafting retired 2026-12-06; the rows live on)."""
    spec = {"field": "registration_number", "labels": ["Registration Number"], "within": 2,
            "pattern": r"(?<![A-Za-z0-9])([A-Za-z]{2}\d{5})(?![A-Za-z0-9])", "confidence": 70,
            "portals": ["Fictional Portal"],
            "examples": ["AB23456", "FG56789", {"lines": ["Registration Number", "AB23456"], "expect": "AB23456"}],
            "counter_examples": ["AB23456AB23456"], "note": "Registration Number", "name": "sdis.registration_number"}
    return {"name": spec["name"], "field": "registration_number", "portal": "Fictional Portal", "section": section,
            "spec": spec, "label": "Registration Number"}


@pytest.fixture
def fields_path(tmp_path, monkeypatch):
    p = tmp_path / "sdis_fields.json"
    monkeypatch.setenv(specs.SDIS_FIELDS_PATH_ENV, str(p))
    return p


def _db(tmp_path):
    import security
    from database import SeraDatabase

    salt_path = str(tmp_path / "test.salt")
    security.generate_and_save_salt(salt_path)
    hex_key = security.derive_key_hex("testpass123", security.load_salt(salt_path))
    return SeraDatabase(str(tmp_path / "test_master.db"), hex_key, defer_startup_maintenance=True)


def test_fields_file_loads_through_load_registry(tmp_path):
    row = _row()
    out = register.write_fields_file([dict(row, status="active")], tmp_path / "sdis_fields.json")
    reg = specs.load_registry(BASE + [out])
    spec = reg.by_name()["sdis.registration_number"]
    assert spec.field == "registration_number" and spec.slot == "profile"
    assert not [e for e in reg.errors if "sdis." in e]


def test_current_dataset_rows_are_current_specs_and_other_sections_are_skipped(tmp_path):
    # W4-7: dataset / Others fields never latch as profile; SGT hands them to the containers
    out = register.write_fields_file([dict(_row("current_dataset"), status="active")], tmp_path / "cur.json")
    assert specs.load_registry(BASE + [out]).by_name()["sdis.registration_number"].slot == "current"
    assert register.write_fields_file([dict(_row("elsewhere"), status="active")], tmp_path / "x.json") is None
    assert register.write_fields_file([dict(_row(), status="retired")], tmp_path / "y.json") is None


def test_rename_keeps_the_field_and_retire_removes_it(tmp_path, fields_path):
    db = _db(tmp_path)
    row = _row()
    gid = db.add_sdis_field(row["name"], row["portal"], row["section"], row["spec"], row["label"], "tester")
    before = json.loads(fields_path.read_text(encoding="utf-8"))["profile"][0]
    assert db.rename_sdis_field(gid, "Reg. no. (my name)")
    after = json.loads(fields_path.read_text(encoding="utf-8"))["profile"][0]
    assert after["note"] == "Reg. no. (my name)"
    assert {k: v for k, v in after.items() if k != "note"} == {k: v for k, v in before.items() if k != "note"}
    # a later registration of the same spec never overwrites the user's label
    db.add_sdis_field(row["name"], row["portal"], row["section"], row["spec"], row["label"])
    assert db.list_sdis_fields()[0]["label"] == "Reg. no. (my name)"
    reg = specs.load_registry(BASE + [fields_path])
    assert reg.by_name()["sdis.registration_number"].field == "registration_number"
    assert db.retire_sdis_field(gid)
    assert not fields_path.exists()
    assert db.list_sdis_fields()[0]["status"] == "retired" and db.list_sdis_fields(active_only=True) == []


def test_empty_table_writes_no_file(tmp_path, fields_path):
    db = _db(tmp_path)
    assert register.refresh(db) is None
    assert not fields_path.exists()


def test_decisions_one_row_per_signature(tmp_path):
    db = _db(tmp_path)
    g1 = db.set_sdis_decision("sig-1", "rejected", "")
    g2 = db.set_sdis_decision("sig-1", "moved:dataset", "")
    assert g1 == g2
    assert [(d["signature"], d["decision"]) for d in db.list_sdis_decisions()] == [("sig-1", "moved:dataset")]


def test_spec_store_loads_the_third_file_and_a_missing_one_is_fine(fields_path):
    assert specs.default_paths()[-1] == fields_path
    assert not fields_path.exists()
    plain = specs.load_registry(specs.default_paths()[:2])
    with_missing = specs.SpecStore(log=lambda *_: None).get()
    assert set(with_missing.by_name()) == set(plain.by_name())
