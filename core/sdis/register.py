"""
core/sdis/register.py - Part Q: the synced sdis_fields table -> SGT's third spec file
=====================================================================================
Fields registered in Sera Distill (SDISv1, retired from the app 2026-12-06) live on in the synced
`sdis_fields` table (sera_db/sdis.py). Every PC writes the active rows with write_fields_file() to
<Sera data>/sdis_fields.json, which core/sgt/specs/specs.SpecStore loads after the built-in file and
the local override, so those fields keep reading until each is re-picked in SDISv2.

A `profile` row latches like SGT's own profile; a `current_dataset` row feeds the containers
(core/sgt/containers.py, by the "sdis." name). The user's label goes into the spec's `note`.
"""

import json
import os
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

PROFILE = "profile"
CURRENT = "current_dataset"                    # the sgt_fields.json section of dataset / Others fields


def fields_document(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """The active rows as an sgt_fields.json document (Profile builder fields under `profile`,
    dataset / Others fields under `current_dataset.fields`), the user's label in `note`."""
    profile: List[Dict[str, Any]] = []
    current: List[Dict[str, Any]] = []
    for r in rows:
        if r.get("status", "active") != "active" or r.get("section") not in (PROFILE, CURRENT):
            continue
        spec = r.get("spec")
        if spec is None:
            try:
                spec = json.loads(r.get("spec_json") or "{}")
            except ValueError:
                continue
        if not isinstance(spec, dict) or not spec:
            continue
        spec = dict(spec, name=r.get("name") or spec.get("name"))
        if r.get("label"):
            spec["note"] = r["label"]
        (profile if r.get("section") == PROFILE else current).append(spec)
    doc: Dict[str, Any] = {}
    if profile:
        doc["profile"] = profile
    if current:
        doc["current_dataset"] = {"fields": current}
    return doc


def fields_path() -> Path:
    from core.sgt.specs.specs import sdis_fields_path
    return sdis_fields_path()


def write_fields_file(rows: Iterable[Dict[str, Any]], path: Optional[Path] = None) -> Optional[Path]:
    """Writes the active rows atomically; with none, removes the file (SGT then loads exactly
    what it loaded before Part Q). Returns the path written, or None."""
    path = Path(path) if path is not None else fields_path()
    doc = fields_document(rows)
    if not doc:
        path.unlink(missing_ok=True)
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


def refresh(db: Any) -> Optional[Path]:
    """Start-up and after sync applied remote rows: the table -> the file."""
    return write_fields_file(db.list_sdis_fields(active_only=True))
