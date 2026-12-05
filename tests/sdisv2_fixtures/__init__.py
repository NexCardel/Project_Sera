"""Shared helpers for the SDISv2 tests (tools/SDISv2).

The engine's modules fix their data folder when they are imported, so SDISV2_DATA_DIR is pointed at a
throw-away folder HERE, before any of them is imported: no test ever writes to the PC's real SDISv2 data.

Real pages: the two ITR itrStatus captures in docs/design/sdis_experiments/captures (tracked in git). Synthetic
pages: page() builds a small list page of cards in the production read's shape (UCW read_raw nodes).
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

DATA = Path(tempfile.mkdtemp(prefix="sdisv2_tests_"))
os.environ["SDISV2_DATA_DIR"] = str(DATA)

REPO = Path(__file__).resolve().parents[2]
CAPS_DIR = REPO / "docs" / "design" / "sdis_experiments" / "captures"
ITR_CAPTURES = sorted(CAPS_DIR.glob("capture_*__eportal.incometax.gov.in_iec_foservices_dashboard_itrStatus.json"))
ITR_COMPS = sorted(CAPS_DIR.glob("comp_*__eportal.incometax.gov.in_iec_foservices_dashboard_itrStatus.json"))
ITR_LINK = "eportal.incometax.gov.in/iec/foservices#/dashboard/itrStatus"
ITR_URL = "https://eportal.incometax.gov.in/iec/foservices/#/dashboard/itrStatus"

# Fields the owner picked on itrStatus in the prototype (tools/pre_dev/class_diff/output/fields_itr_test.json),
# found here by the label the page shows just before the value: (name, label, vt, cards, tracker).
ITR_FIELDS = [
    ("incometax.acknowledgement_no", "Acknowledgement No", "alphanumeric", "all", "arn_number"),
    ("itr.filing_date", "Filing Date", "date", "all", None),
    ("itr.filing_type", "Filing Type", "text", "all", None),
    ("itr.form", "ITR Form", "text", "all", "form"),
]

# UIA control types (the production read keeps numbers only)
CT_DOCUMENT, CT_GROUP, CT_TEXT, CT_LIST, CT_LISTITEM, CT_HYPERLINK = 50030, 50026, 50020, 50008, 50007, 50005


def snapshots(path: Path) -> List[Dict[str, Any]]:
    return json.loads(Path(path).read_text(encoding="utf-8"))["snapshots"]


def page(rows: List[Dict[str, str]], title: str = "Returns filed", extra: Optional[str] = None,
         y0: int = 100) -> Dict[str, Any]:
    """A read of a list page in the production shape: a heading, then one card per row, each card a group of
    label / value text pairs (labels end in ':'). extra: one more text block above the list (a notice)."""
    doc: List[Dict[str, Any]] = []

    def add(parent: int, ctype: int, name: str, rect: List[int]) -> int:
        depth = doc[parent]["depth"] + 1 if parent >= 0 else 0
        doc.append({"parent": parent, "depth": depth, "ctype": ctype, "name": name, "rect": rect})
        return len(doc) - 1

    root = add(-1, CT_DOCUMENT, title, [0, 0, 1000, 2000])
    head = add(root, CT_GROUP, "", [0, 0, 1000, 60])
    add(head, CT_TEXT, title, [10, 10, 400, 30])
    add(head, CT_HYPERLINK, "Home", [900, 10, 60, 20])
    y = y0
    if extra:
        box = add(root, CT_GROUP, "", [0, y, 1000, 40])
        add(box, CT_TEXT, extra, [10, y + 5, 600, 20])
        y += 50
    lst = add(root, CT_LIST, "", [0, y, 1000, 120 * len(rows)])
    for r in rows:
        card = add(lst, CT_LISTITEM, "", [0, y, 1000, 110])
        cy = y + 10
        for label, value in r.items():
            pair = add(card, CT_GROUP, "", [10, cy, 900, 24])
            add(pair, CT_TEXT, label + " :", [10, cy, 200, 20])
            add(pair, CT_TEXT, value, [220, cy, 300, 20])
            cy += 26
        y += 120
    foot = add(root, CT_GROUP, "", [0, y + 20, 1000, 40])
    add(foot, CT_TEXT, "Copyright notice of the portal", [10, y + 25, 500, 20])
    add(foot, CT_HYPERLINK, "Help", [900, y + 25, 60, 20])
    return {"docs": [doc]}


def rows(n: int, seed: int) -> List[Dict[str, str]]:
    """n cards of one client: A.Y., acknowledgement number, status."""
    out = []
    for k in range(n):
        out.append({"Assessment Year": f"20{24 - k}-{25 - k}", "Acknowledgement No": f"{seed}{k:03d}77123{seed}",
                    "Status": ("ITR Processed", "Verified", "Filed")[(seed + k) % 3]})
    return out


def read_rec(rd: Dict[str, Any], session: str, link: str, ts: str = "2026-12-05T10:00:00.000") -> Dict[str, Any]:
    return {"v": 1, "ts": ts, "started": ts, "session": session, "portal": "Income Tax",
            "url": "https://" + link, "link": link, "title": "t", "browser": "chrome", "docs": rd["docs"]}


def pick_by_label(cat, lid: int, label: str, cards: str) -> Optional[str]:
    """The front id of the first text node after the node whose text is `label` (a trailing ':' ignored)
    in the link's first capture; inside a numbered card when cards == "all"."""
    from tools.SDISv2.engine import catalog as cat_mod
    mp = cat.maxpage(lid)
    idx = cat_mod.node_index(mp)
    caps = cat.serial_captures(lid)
    _v, placed = cat_mod.mps.placed(mp, caps[0][1])
    fl = caps[0][1].fl
    seq = [(j, fl[j]["plain"]) for j in sorted(placed)]
    want = label.strip().rstrip(":").strip()
    for t, (_j, txt) in enumerate(seq):
        if txt.strip().rstrip(":").strip() == want:
            for j2, txt2 in seq[t + 1:t + 4]:
                fr = placed[j2]["front"]
                if txt2 and (cards != "all" or idx[fr]["keyed"]):
                    return fr
            return None
    return None


def itr_catalog(folder: Path, profile: str = "production"):
    """A catalog of the two real itrStatus captures, built, with ITR_FIELDS picked on it."""
    from tools.SDISv2.engine import catalog as cat_mod
    cat = cat_mod.Catalog(folder, settle_s=0, profile=profile)
    cat.ingest(ITR_CAPTURES)
    cat.build_all()
    lid = cat.link_id(ITR_LINK)
    for name, label, vt, cards, tracker in ITR_FIELDS:
        front = pick_by_label(cat, lid, label, cards)
        if front:
            cat.save_field(lid, {"name": name, "label": label, "vt": vt, "front": front, "cards": cards,
                                 "tracker": tracker})
    return cat, lid
