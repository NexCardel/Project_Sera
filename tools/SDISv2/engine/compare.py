"""
tools/SDISv2/engine/compare.py - ported from tools/pre_dev/class_diff/compare.py
=================================================================================================
For EVERY page link the latest capture visited, takes that session's MAP of the link (link_map.py: every node one capture - or one
single read - saw at that link, form, popup, success message, merged by key) and the map of the
most recent OTHER session of the same link, and sorts every text element into:

    fixed          same key, same text for both clients      -> template (labels, headings, menus)
    variable       same key, different text                  -> data (the values we want)
    only latest    the key is only in the latest client's map -> e.g. one more list row / card
    only previous  the key is only in the other client's map

Portal-neutral: an element is matched by its KEY (keys.py) - its address in the page built from
element types, stable ids and class names, counted per parent (card 1, card 2...), with generated
(digit) and state (ng-valid, focused...) class names left out. Nothing here knows what any class
name means, and nothing is portal-specific.

View: by default the RAW view - every element the probe read, nesting kept (decided 2026-10-03:
production reads the raw view, measured 1.2-1.5x the control view's time); --view sgt for only what
SGT's control view sees today.

Pairing: by default elements are paired by ALIGNMENT (align.py: same shape + same text anchor in
page order, the rest paired by shape between anchors), so one extra notice or list row no longer
shifts every partner after it; --align off pairs by exact key, the old way. key_matched says
"yes" (same key), "aligned" (paired by alignment, keys differ - a shift was absorbed) or "no".

Label: for a variable element, the first fixed text inside the smallest box around it that has
one ("Acknowledgement No :" inside the same .valueBox as the number). In a table (Table -> row ->
cell) it is the row's first cell and the column's header cell instead: "Cash Ledger / IGST" - the
column found by the browser's column number or the screen box, never by counting cells.
A label is a text both clients show alike: a fixed text, or a shared text of words with digits
("9B - Credit / Debit Notes"); never a bare number, date, code or amount. Never a label: a link, a button, an image (its name is the alt text, or the browser's own words
when the page gave none), or a COMPOSITE - an element whose text is just its children's texts
joined ("79,99,235.00 View/Update"). A composite row is kept but flagged in check: its parts are
listed on their own.

    python -m tools.SDISv2.engine.compare                         # every page link's MEMORY (all clients)
    python -m tools.SDISv2.engine.compare --two                   # latest client vs previous client
    python -m tools.SDISv2.engine.compare --comp                  # experiment 1: comp page vs comp page
    python -m tools.SDISv2.engine.compare --latest A.json --previous B.json   # two single reads

The default is a view of core/sdis/memory.py (Part I): one row per node with a text, its status
(memory.status), label (memory.label), type, number of clients, the latest client's value and key,
in output/compare_memory__<page>.csv. Everything below describes the two-client mode (--two).

Writes output/compare_<latest read's timestamp>.csv (opens in Excel). example_value is from the
latest read; an "only previous" row has none there, so it shows the previous read's value. It holds real values from
the page - client data - and stays in the git-ignored output folder on this PC.

page: the page link the row belongs to (a capture can visit several links; each is compared with
the previous session that visited the same link). key_matched: "yes" when the element's key was
found in both sessions (fixed / variable), "no" when only one side has it.

value_type: the generic type of the value (core/sdis/drafting.classify_type) plus "period", "label", "sentence",
"alphanumeric";
previous_type the same for the previous read. check flags a type that contradicts the status:
variable with different types (likely misaligned), fixed but data-shaped (may be a coincidence),
variable but furniture-shaped (wording changed?).

Known limits of this test (on purpose, it is a test): only TWO reads are compared, so a value two
clients happen to share ("Filed By: self") shows as fixed - the real version needs 3+ clients;
lists are matched card n to card n.
"""

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

from . import paths as _paths
from typing import Any, Dict, List, Optional, Set, Tuple

HERE = Path(__file__).resolve().parent
OUT_DIR = _paths.data_dir()
ROOT = HERE.parents[2]


from . import keys                                       # noqa: E402
from .align import align, shape                         # noqa: E402
from .identity import CLIENT_FIELDS, client_ids, masked   # noqa: E402,F401
from .keys import BUTTON_CTYPES, CHOICE_CTYPES, flatten, page_slug   # noqa: E402
from .labels import (CT_HYPERLINK, CT_IMAGE, CT_TABLE, FIXABLE_TYPES, LABEL_LOOKBACK,   # noqa: E402,F401
                              NEVER_LABEL_CTYPES, SENTENCE_WORDS, _MONTH, _PERIOD_RES, _YEAR_PREFIX,
                              _children, _container, _end, _first_label, _label, _same_column,
                              _table_label, composites, element_type, is_period, value_type)
from .paths import write_csv                            # noqa: E402
from . import cards                                                     # noqa: E402

FIXED, SEMI_VARIABLE, VARIABLE, ONLY_LATEST, ONLY_PREVIOUS, VARIABLE_ALIGNMENT = (
    "fixed", "semi-variable", "variable", "only latest", "only previous", "variable_alignment")
STATUSES = (FIXED, SEMI_VARIABLE, VARIABLE, ONLY_LATEST, ONLY_PREVIOUS, VARIABLE_ALIGNMENT)


def page_key(rec: Dict[str, Any]) -> str:
    return rec.get("page") or ("title: " + (rec.get("title") or ""))


def _compared(e: Dict[str, Any]) -> bool:
    """Elements that take part in the comparison: a text, and not a button."""
    return bool(e["text"]) and e["node"].get("ctype") not in BUTTON_CTYPES


def check(status: str, latest_type: str, previous_type: str, label: str = "") -> str:
    """Where a value's type contradicts its status. A variable long text WITH a label beside it is
    data (an address), not changed wording - only a label-less one is flagged."""
    if status == VARIABLE and latest_type != previous_type:
        return "types differ - likely misaligned (list shifted?)"
    if status == VARIABLE and latest_type in ("label", "sentence") and not label:
        return "furniture-shaped - wording may have changed"
    return "ok"


def flat_of(rec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A read's flat list, or a comp page's nodes (snapshot_diff.py) as they are."""
    return keys.adopt(rec)["nodes"] if rec.get("comp_page") else flatten(rec)


def compare(latest: Dict[str, Any], previous: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Two single reads (or two comp pages)."""
    return compare_flat(flat_of(latest), flat_of(previous))


ALIGN = True      # pair elements by align.py (content + shape); False = by exact key, the old way


def _partners(fl: List[Dict[str, Any]], fp: List[Dict[str, Any]],
              ambiguous: Optional[set] = None) -> Dict[int, int]:
    """{index in fl: index in fp} - by alignment, or by exact key when ALIGN is off."""
    if ALIGN:
        return align(fl, fp, _compared, ambiguous=ambiguous)
    by_key = {e["key"]: j for j, e in enumerate(fp) if _compared(e)}
    return {i: by_key[e["key"]] for i, e in enumerate(fl) if _compared(e) and e["key"] in by_key}


def compare_flat(fl: List[Dict[str, Any]], fp: List[Dict[str, Any]],
                 rejected: Optional[set] = None) -> List[Dict[str, Any]]:
    """One row per text element of either side (a read's or a map's flat list), latest first."""
    ambiguous: set = set()
    partner = _partners(fl, fp, ambiguous=ambiguous)
    paired_prev = set(partner.values())
    status: Dict[int, str] = {}
    for i, e in enumerate(fl):
        if not _compared(e):
            continue
        other = fp[partner[i]] if i in partner else None
        if other is None:
            status[i] = ONLY_LATEST
        elif other["text"] != e["text"]:
            status[i] = VARIABLE
        else:
            status[i] = FIXED if element_type(e) in FIXABLE_TYPES else SEMI_VARIABLE
    comp = {id(fl): composites(fl), id(fp): composites(fp)}
    var_shapes = {shape(fl[j]) for j, s in status.items() if s == VARIABLE}
    for i, s in list(status.items()):
        if s == FIXED:
            e = fl[i]
            txt = e["text"]
            node = e.get("node") or {}
            ctype = node.get("ctype")
            if (value_type(txt) != "label"
                    and not txt.rstrip().endswith(":")
                    and i not in comp[id(fl)]
                    and ctype not in CHOICE_CTYPES
                    and shape(e) in var_shapes):
                if rejected and any((link, shape(e), txt) in rejected for link in ("", fl[i].get("page", ""))):
                    continue
                status[i] = VARIABLE_ALIGNMENT
    fixed = {i for i, s in status.items() if s == FIXED}
    # A label is a text both clients show alike: the fixed texts, plus words-with-digits both share
    # ("9B - Credit / Debit Notes") - never a bare number, date, code or amount.
    shared = fixed | {i for i, s in status.items() if s == VARIABLE_ALIGNMENT} | {
        i for i, s in status.items() if s == SEMI_VARIABLE and element_type(fl[i]) == "alphanumeric"}
    # An unpaired text (one more list row, card) that repeats a template text of the same shape is
    # template too: a repeated card repeats its labels ("Period", "ARN" in rows 4 and 5).
    template = {(shape(fl[i]), fl[i]["text"]) for i in shared}
    shared |= {i for i, s in status.items() if s == ONLY_LATEST and (shape(fl[i]), fl[i]["text"]) in template}
    # ...and holding a real letter: an icon-font glyph beside a count ("<bell> 0") is no label.
    labels = {i for i in shared if i not in comp[id(fl)] and fl[i]["node"].get("ctype") not in NEVER_LABEL_CTYPES
              and any(c.isalpha() for c in fl[i]["text"])}

    def row(flat, i, st, example):
        e, n = flat[i], flat[i]["node"]
        other = fp[partner[i]] if flat is fl and i in partner else None
        vt = element_type(e)
        pt = element_type(other) if other else ""
        label = _label(flat, i, labels) if st != FIXED and flat is fl else ""
        if flat is fl and i in ambiguous:
            flag = "ambiguous pairing - look-alikes, one side has fewer"
        elif i in comp[id(flat)]:
            flag = "composite - its parts are listed on their own"
        else:
            flag = check(st, vt, pt, label)
        matched = "no" if other is None else ("yes" if other["key"] == e["key"] else "aligned")
        return {"status": st, "key_matched": matched,
                "value_type": vt, "previous_type": pt, "check": flag,
                "label": label,
                "element": n.get("type_name") or n.get("ctype"), "classes": e["cls"],
                "container": _container(flat, i), "id": n.get("id", ""),
                "sgt_sees": "yes" if n.get("sgt") else "no", "example_value": example,
                "previous_example": other["text"] if other else (example if flat is fp else ""),
                "values_seen": " || ".join(e.get("values") or []),
                "origin": e.get("origin", ""), "present": {True: "yes", False: "no"}.get(e.get("present"), ""),
                "key": e["key"]}

    rows = [row(fl, i, st, fl[i]["text"]) for i, st in status.items()]
    rows += [row(fp, j, ONLY_PREVIOUS, e["text"]) for j, e in enumerate(fp)
             if _compared(e) and j not in paired_prev]
    return rows


FIELDS = ["page", "status", "key_matched", "check", "label", "example_value", "previous_example", "values_seen", "value_type", "previous_type", "element", "classes",
          "container", "id", "sgt_sees", "origin", "present", "key"]


# --comp --cards (plan 7): the card columns come after the ordinary ones.
CARD_FIELDS = ["group", "group_kind", "member", "card_name", "slot", "slot_role", "pairing"]
CARDS_CSV_FIELDS = FIELDS + CARD_FIELDS


def _texts_of(member: Dict[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for it in member["items"]:
        out.setdefault(it["slot"], it["text"])
    return out


def _group_rows(gi: int, g: Dict[str, Any], h: Dict[str, Any], out: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Plan 6.2-6.3: the rows of one paired group. Cards: one row per slot of each pair (fixed / variable /
    only latest / only previous). list, table or unknown: the template, one row per slot with its values
    from both pages (first few and the count) and a row-count row."""
    rows: List[Dict[str, Any]] = []
    roles_l, roles_p = cards.roles(g), cards.roles(h)
    base = {"group": gi, "group_kind": g["kind"]}
    if out["mode"] == "cards":
        name = g.get("name_slot")
        for pr in out["pairs"]:
            ma = g["members"][pr["a"]] if pr["a"] is not None else None
            mb = h["members"][pr["b"]] if pr["b"] is not None else None
            ta, tb = (_texts_of(ma) if ma else {}), (_texts_of(mb) if mb else {})
            card = (ta.get(name) if ma else None) or (tb.get(h.get("name_slot")) if mb else None) or ""
            for slot in out["slots"]:
                if slot not in ta and slot not in tb:
                    continue
                if slot not in tb:
                    st = ONLY_LATEST
                elif slot not in ta:
                    st = ONLY_PREVIOUS
                else:
                    st = FIXED if ta[slot] == tb[slot] else VARIABLE
                role = (roles_l.get(slot) or roles_p.get(slot) or {}).get("role", "")
                rows.append(dict(base, member=(pr["a"] if pr["a"] is not None else f"p{pr['b']}"), card_name=card,
                                 slot=slot, slot_role=role, pairing=pr["pairing"], status=st,
                                 example_value=ta.get(slot, ""), previous_example=tb.get(slot, "")))
        return rows
    na, nb = out["rows"]
    for slot in out["slots"]:
        ta = [it["text"] for m in g["members"] for it in m["items"] if it["slot"] == slot]
        tb = [it["text"] for m in h["members"] for it in m["items"] if it["slot"] == slot]
        rows.append(dict(base, member="", card_name="", slot=slot,
                         slot_role=(roles_l.get(slot) or roles_p.get(slot) or {}).get("role", ""),
                         pairing="template", status="template",
                         example_value=" | ".join(ta[:3]) + (f" (+{len(ta) - 3})" if len(ta) > 3 else ""),
                         previous_example=" | ".join(tb[:3]) + (f" (+{len(tb) - 3})" if len(tb) > 3 else "")))
    rows.append(dict(base, member="", card_name="", slot="", slot_role="", pairing="rows",
                     status="row counts", example_value=f"latest {na} rows", previous_example=f"previous {nb} rows"))
    return rows


def cards_rows(lrec: Dict[str, Any], prec: Dict[str, Any], page: str, lclient: Any = "latest",
               pclient: Any = "previous") -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """--comp --cards for one page link: the groups of both comp pages (classified across the two clients),
    paired by identity, then the rest of each page compared with the group members taken out (plan 6.4).
    Returns (rows, counts). Counts only, for the console."""
    lfl, pfl = flat_of(lrec), flat_of(prec)
    lg = cards.find_groups(lfl, cards.docs_for(lrec, lfl))
    pg = cards.find_groups(pfl, cards.docs_for(prec, pfl))
    counts: Counter = Counter()
    if cards.RHO is None:
        # plan 8: until RHO is measured no group is a card; every group is compared as its template
        counts["rho not measured: templates"] = 1
    else:
        cards.classify([(page, lfl, lg, lclient), (page, pfl, pg, pclient)])
    rows: List[Dict[str, Any]] = []
    used: Set[int] = set()
    for gi, g in enumerate(lg):
        j = cards.match_group(g, lfl, pg, pfl, used)
        if j is None:
            counts["group only latest"] += 1
            rows.append(dict(group=gi, group_kind=g["kind"], pairing="page", status=ONLY_LATEST,
                             example_value=f"{len(g['members'])} members", slot="", member="", card_name=""))
            continue
        used.add(j)
        h = pg[j]
        counts["group paired"] += 1
        rows += _group_rows(gi, g, h, cards.compare_groups(g, h))
    for j, h in enumerate(pg):
        if j not in used:
            counts["group only previous"] += 1
            rows.append(dict(group=j, group_kind=h["kind"], pairing="page", status=ONLY_PREVIOUS,
                             example_value="", previous_example=f"{len(h['members'])} members", slot="", member="", card_name=""))
    outside = compare_flat(cards.outside_flat(lfl, lg), cards.outside_flat(pfl, pg))
    counts["rows outside groups"] = len(outside)
    rows += outside
    for r in rows:
        r.setdefault("page", page)
        for f in CARD_FIELDS:
            r.setdefault(f, "")
        for f in FIELDS:
            r.setdefault(f, "")
    return rows, dict(counts)



class _Comp:
    """A comp page as client_ids() wants it: .link and .to_flat()."""

    def __init__(self, rec: Dict[str, Any]) -> None:
        self.link, self.rec = rec.get("page") or "", rec

    def to_flat(self) -> List[Dict[str, Any]]:
        return self.rec["nodes"]
