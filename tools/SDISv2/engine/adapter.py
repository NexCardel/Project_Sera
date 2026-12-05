"""
tools/SDISv2/engine/adapter.py - every read cut to the production read's shape (blueprint fix 2)
================================================================================================
A node's key is built from its type, id and classes (keys.flatten). The read a PC makes in production -
the recorder's raw read, through the capture worker (UCW read_raw, native/capture_worker/Nodes.cs) or its
own UIA call - has a control-type NUMBER and no class names, no type name and no element id. key_probe's
captures (the pre-dev corpus) have all three. Keyed as they are, one node of one page gets two different
paths ("Group.card[2] / Text[1]" against "50026[2] / 50020[1]"), so a maxPage built from one kind never
pairs with a read of the other (measured 2026-12-01: 0 of 484 nodes on itrStatus).

to_production() turns any read into the production shape: the fields the production read never has are
dropped, and a choice's aria state becomes its "selected" flag (what the production read carries). The
catalog runs every source through it (profile "production", the default) and the field reader does the
same to the page it is given, so the maxPage and the page it is read against are always keyed alike.
A production read passes through unchanged.
"""

from typing import Any, Dict, List

PRODUCTION = "production"
RAW = "raw"
PROFILES = (PRODUCTION, RAW)

# Fields a production read never carries and that would change a node's key or text.
_NOT_IN_PRODUCTION = ("cls", "type_name", "id", "aria", "sgt", "desc", "help", "required", "disabled")
_CHOSEN = ("checked=true", "selected=true", "checked=mixed")


def node(n: Dict[str, Any]) -> Dict[str, Any]:
    if not any(k in n for k in _NOT_IN_PRODUCTION):
        return n
    out = {k: v for k, v in n.items() if k not in _NOT_IN_PRODUCTION}
    if "selected" not in out and n.get("aria"):
        if any(p.strip() in _CHOSEN for p in str(n["aria"]).split(";")):
            out["selected"] = True
    return out


def docs(ds: List[List[Dict[str, Any]]]) -> List[List[Dict[str, Any]]]:
    return [[node(n) for n in d] for d in ds or []]


def to_production(rec: Dict[str, Any]) -> Dict[str, Any]:
    """A read ({"docs": [...], ...}) in the production shape; the other fields are kept as they are."""
    if not isinstance(rec, dict) or not isinstance(rec.get("docs"), list):
        return rec
    return dict(rec, docs=docs(rec["docs"]))


def is_production(rec: Dict[str, Any]) -> bool:
    """True when no node of the read carries a field the production read never has."""
    return not any(k in n for d in rec.get("docs") or [] for n in d for k in _NOT_IN_PRODUCTION)


def comp_is_production(comp: Dict[str, Any]) -> bool:
    """The same for a comp page (its nodes keep their raw node under "node")."""
    return not any(k in (e.get("node") or {}) for e in comp.get("nodes") or [] for k in _NOT_IN_PRODUCTION)


def adapt(rec: Dict[str, Any], profile: str) -> Dict[str, Any]:
    if profile not in PROFILES:
        raise ValueError(f"unknown read profile {profile!r}")
    return to_production(rec) if profile == PRODUCTION else rec
