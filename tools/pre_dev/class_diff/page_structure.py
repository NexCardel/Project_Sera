"""
tools/pre_dev/class_diff/page_structure.py - PRE-DEV: a page link's STRUCTURE file, the nodes the picker offers
===============================================================================================================
client_diff.py compares one page link across two clients. A node that changed (vector 1: there on one
client only, a property changed, or it moved) and that no repetition finder explains (record sets, sibling
groups, same-shape siblings, a card that matches the other client's cards) is a piece of the page's own
structure. It is added here, so it can be picked as a datapoint later:

    output/structure_<page slug>.json
    {"page": LINK, "nodes": [{"id", "shape", "block", "type", "value_type", "label", "why",
                              "seen": ["<session A> vs <session B>", ...], "clients": [masked ids of the clients that
                              show it], "picked"}]}

id = the node's shape (its key without counters) + the shape of the block it came in, so the same node seen
in a later comparison is the same entry (seen grows, picked stays). Labels are template texts (the same on
both clients); the file holds NO client values. Same input, same bytes (no clock).

The views window's "Page structure..." button is the picker: tick nodes, Save (save()). The page map
(comp_map.py) marks the nodes of a comp page that are in this file.
"""

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List

HERE = Path(__file__).resolve().parent
OUT = HERE / "output"
if str(HERE.parents[2]) not in sys.path:
    sys.path.insert(0, str(HERE.parents[2]))
os.environ.setdefault("SDIS_DATA_DIR", str(OUT))

FIELDS = ("id", "shape", "block", "type", "value_type", "label", "why", "seen", "clients", "picked")


def path_for(page: str, folder: Path = None) -> Path:
    from core.sdis.keys import page_slug
    return (folder or OUT) / f"structure_{page_slug(page)}.json"


def load(page: str, folder: Path = None) -> Dict[str, Any]:
    p = path_for(page, folder)
    if p.exists():
        rec = json.loads(p.read_text(encoding="utf-8"))
        rec.setdefault("nodes", [])
        return rec
    return {"page": page, "nodes": []}


def save(rec: Dict[str, Any], folder: Path = None) -> Path:
    p = path_for(rec["page"], folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = {"page": rec["page"], "nodes": sorted(rec["nodes"], key=lambda n: n["id"])}
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    return p


def merge(rec: Dict[str, Any], found: List[Dict[str, Any]], seen: str, clients: List[str]) -> Dict[str, int]:
    """Add the nodes client_diff found (each: id, shape, block, type, value_type, label, why) to rec.
    A node already there gets this comparison in seen and these clients; picked is kept. Counts only."""
    by_id = {n["id"]: n for n in rec["nodes"]}
    added = again = 0
    for f in found:
        n = by_id.get(f["id"])
        if n is None:
            n = {k: f.get(k, "") for k in FIELDS if k not in ("seen", "clients", "picked")}
            n.update(seen=[], clients=[], picked=False)
            rec["nodes"].append(n)
            by_id[f["id"]] = n
            added += 1
        else:
            again += seen not in n["seen"]
            if f.get("label") and not n.get("label"):
                n["label"] = f["label"]
        if seen not in n["seen"]:
            n["seen"] = sorted(n["seen"] + [seen])
        n["clients"] = sorted(set(n["clients"]) | ({f["client"]} if f.get("client") else set(clients)))
    return {"added": added, "seen again": again, "total": len(rec["nodes"])}


def set_picked(rec: Dict[str, Any], ids, picked: bool = True) -> None:
    ids = set(ids)
    for n in rec["nodes"]:
        if n["id"] in ids:
            n["picked"] = bool(picked)


def by_shape(rec: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """{node shape: entry} - how the page map finds its own nodes in the file (a shape seen in two blocks
    keeps the picked one)."""
    out: Dict[str, Dict[str, Any]] = {}
    for n in sorted(rec["nodes"], key=lambda n: (not n.get("picked"), n["id"])):
        out.setdefault(n["shape"], n)
    return out
