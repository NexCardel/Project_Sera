"""
tools/pre_dev/class_diff/ledger.py - PRE-DEV: the node ledger, a compact backup of a link's past captures (2026-12-05)
=====================================================================================================================
SDISv1 kept every read in full: 300-400 MB a day. The catalog now keeps only the LAST 3 full captures of a
link (catalog.KEEP_FULL). Every capture is first folded into the link's maxPage (the structure: it grows
with every capture that shows something new), then into the link's LEDGER, and only then may an old full
capture be dropped. The ledger holds, per maxPage node (its front id), what all the captures showed there:

    {front: "f212", path: "D2 / ... / Text.val[2]", type: "Text", vt: "id", card: ["record set #2 of 5"],
     seen: 58,            captures that showed the node
     texts: 56,           of them, with a text (empty = seen - texts)
     clients: 41,         distinct clients (masked ids; unidentified sessions count apart: ided below)
     ided: 39,            of them, identified (PAN / GSTIN) - or every session, when sessions are clients
     distinct: 37,        distinct texts (exact up to DISTINCT_CAP, then "capped")
     kind: "variable" | "constant" | "unknown" | "empty",
     len: [10, 10],       text length, min and max
     shapes: {"AAAAA9999A": 37},     the texts' shapes (letters -> A/a, digits -> 9), the top SHAPE_KEEP
     x: [13, 15], y: [73, 410], box: [13, 410, 138, 54],      position over the captures, the last box
     first_seen, last_seen,
     values: [{"v": "...", "n": 3, "last": "..."}, ... up to VALUE_KEEP]}

Its size depends on the page (nodes x a few counters x VALUE_KEEP), never on how many captures were taken.

Privacy (rule 6), as the rest of the catalog: the counts, shapes and positions are structure (catalog.db);
the example values and the hashes that count distinct texts are client data (catalog_local.db, gone with
purge-local - the counts stay, but a text seen again after a purge counts as new).

kind - judged across CLIENTS, never across reads of one client (one client re-read 50 times is not 50
witnesses):
    empty     no capture showed a text there (structure: a box, a row)
    variable  two different texts were seen
    constant  one text only, shown by at least CONSTANT_CLIENTS identified clients
    unknown   one text, too few identified clients to tell yet

This module is pure: it turns one capture's observations into updates of in-memory rows. catalog.py loads
the rows of a link, applies captures, and writes them back in one transaction.
"""

import hashlib
import re
from typing import Any, Dict, List, Optional

VALUE_KEEP = 10                 # example values kept per node
DISTINCT_CAP = 1000             # distinct texts counted exactly per node; past it "capped"
CLIENT_CAP = 1000               # distinct clients counted exactly per node
SHAPE_KEEP = 5                  # shapes kept per node (the rest counted as "other")
SHAPE_MAX = 24                  # a shape longer than this is run-length collapsed ("A+ 9+")
CONSTANT_CLIENTS = 2            # identified clients that must agree before a text is called constant


def shape(text: str) -> str:
    """The shape of a text: A upper, a lower, 9 digit, other characters as they are. 'ABCDE1234F' ->
    'AAAAA9999A'. A long text is collapsed by runs ('Asha Traders Pvt' -> 'Aa+ Aa+ Aa+')."""
    s = "".join("9" if ch.isdigit() else ("A" if ch.isupper() else ("a" if ch.isalpha() else ch)) for ch in text)
    if len(s) > SHAPE_MAX:
        s = re.sub(r"(.)\1+", r"\1+", s)
        if len(s) > SHAPE_MAX:
            s = s[:SHAPE_MAX] + "~"
    return s


def short_hash(text: str, n: int = 12) -> str:
    return hashlib.blake2b(text.encode("utf-8"), digest_size=8).hexdigest()[:n]


def kind_of(row: Dict[str, Any]) -> str:
    if not row["texts"]:
        return "empty"
    if row["distinct"] >= 2:
        return "variable"
    if row["ided"] >= CONSTANT_CLIENTS:
        return "constant"
    return "unknown"


def new_row(front: str) -> Dict[str, Any]:
    return {"front": front, "path": "", "type": "", "vt": "", "card": None, "seen": 0, "texts": 0, "clients": 0,
            "ided": 0, "distinct": 0, "capped": 0, "kind": "empty", "len_min": None, "len_max": None,
            "shapes": {}, "x_min": None, "x_max": None, "y_min": None, "y_max": None, "box": None,
            "first_seen": "", "last_seen": "", "status": "ok"}


class LinkLedger:
    """The ledger of one link in memory: rows (structure), and per front the example values and the
    hash sets (client data). Stored as two documents, one per database file (catalog.py packs each into
    one compressed blob per link): structure() -> catalog.db, local() -> catalog_local.db."""

    def __init__(self, structure: Optional[Dict[str, Any]] = None, local: Optional[Dict[str, Any]] = None):
        self.rows: Dict[str, Dict[str, Any]] = {f: dict(r, front=f) for f, r in ((structure or {}).get("rows") or {}).items()}
        loc = local or {}
        self.values: Dict[str, Dict[str, Dict[str, Any]]] = {
            f: {v: {"n": d[0], "last": d[1]} for v, d in vals.items()} for f, vals in (loc.get("values") or {}).items()}
        self.vhash: Dict[str, set] = {f: set(h) for f, h in (loc.get("vh") or {}).items()}   # distinct texts
        self.chash: Dict[str, set] = {f: set(h) for f, h in (loc.get("ch") or {}).items()}   # clients ("?": unidentified)
        self.touched: set = set()

    def observe(self, nodes: Dict[int, Dict[str, Any]], fl: List[Dict[str, Any]], client: str, when: str,
                chains: Optional[Dict[str, List[str]]] = None) -> Dict[str, int]:
        """One capture: nodes = {capture index: maxPage node} (max_page_serial.placed), fl = the capture's
        flat list (plain texts, rects), chains = {front: its card chain} (max_page_serial.chains). Each maxPage
        node counts once per capture, even if two capture nodes landed on it. Returns {"nodes": observed,
        "unplaced": capture nodes on no maxPage node}."""
        by_front: Dict[str, int] = {}
        for j, node in nodes.items():
            by_front.setdefault(node["front"], j)
        meta = {nodes[j]["front"]: nodes[j] for j in by_front.values()}
        ided = not client.startswith("?")
        ch = ("" if ided else "?") + short_hash(client)
        for front, j in by_front.items():
            node, e = meta[front], fl[j]
            r = self.rows.get(front)
            if r is None:
                r = self.rows[front] = new_row(front)
                r["first_seen"] = when
            r["path"], r["type"] = node["path"], node["type"]
            r["vt"] = node.get("vt") or r["vt"] or e.get("vt") or ""
            if chains and chains.get(front):
                r["card"] = chains[front]
            r["seen"] += 1
            if when and (not r["last_seen"] or when >= r["last_seen"]):
                r["last_seen"] = when
            if when and (not r["first_seen"] or when < r["first_seen"]):
                r["first_seen"] = when
            cs = self.chash.setdefault(front, set())    # counts are added to, never recounted from the sets:
            if ch not in cs:                             # after purge-local the sets are empty, the counts stay
                if len(cs) < CLIENT_CAP:
                    cs.add(ch)
                r["clients"] += 1
                r["ided"] += int(ided)
            rect = (e.get("node") or {}).get("rect")
            if rect:
                x, y = rect[0], rect[1]
                r["x_min"] = x if r["x_min"] is None else min(r["x_min"], x)
                r["x_max"] = x if r["x_max"] is None else max(r["x_max"], x)
                r["y_min"] = y if r["y_min"] is None else min(r["y_min"], y)
                r["y_max"] = y if r["y_max"] is None else max(r["y_max"], y)
                r["box"] = list(rect)
            text = (e.get("plain") or "").strip()
            if text:
                r["texts"] += 1
                n = len(text)
                r["len_min"] = n if r["len_min"] is None else min(r["len_min"], n)
                r["len_max"] = n if r["len_max"] is None else max(r["len_max"], n)
                sh = shape(text)
                r["shapes"][sh] = r["shapes"].get(sh, 0) + 1
                r["shapes"] = _top_shapes(r["shapes"])
                vs = self.vhash.setdefault(front, set())
                h = short_hash(text)
                if h not in vs:
                    if len(vs) < DISTINCT_CAP:
                        vs.add(h)
                        r["distinct"] += 1
                    else:
                        r["capped"] = 1
                self._value(front, text, when)
            r["kind"] = kind_of(r)
            self.touched.add(front)
        return {"nodes": len(by_front), "unplaced": len(fl) - len(nodes)}

    def _value(self, front: str, text: str, when: str) -> None:
        """Keep the VALUE_KEEP most frequent values, ties to the most recent: a new value pushes out the
        least frequent, oldest one."""
        vals = self.values.setdefault(front, {})
        v = vals.get(text)
        if v:
            v["n"] += 1
            v["last"] = max(v["last"], when)
        else:
            vals[text] = {"n": 1, "last": when}
        if len(vals) > VALUE_KEEP:
            drop = min((k for k in vals if k != text), key=lambda k: (vals[k]["n"], vals[k]["last"]))
            del vals[drop]

    # ------------------------------------------------------------ the two documents

    def structure(self) -> Dict[str, Any]:
        """Counts, shapes, positions: no client value (catalog.db)."""
        return {"version": 1, "rows": {f: {k: v for k, v in r.items() if k != "front"} for f, r in self.rows.items()}}

    def local(self) -> Dict[str, Any]:
        """Example values and the hash sets that count distinct texts and clients (catalog_local.db)."""
        return {"version": 1,
                "values": {f: {v: [d["n"], d["last"]] for v, d in vals.items()} for f, vals in self.values.items() if vals},
                "vh": {f: sorted(h) for f, h in self.vhash.items() if h},
                "ch": {f: sorted(h) for f, h in self.chash.items() if h}}

    def value_list(self, front: str) -> List[Dict[str, Any]]:
        return [{"v": v, "n": d["n"], "last": d["last"]} for v, d in (self.values.get(front) or {}).items()]


def _top_shapes(shapes: Dict[str, int]) -> Dict[str, int]:
    if len(shapes) <= SHAPE_KEEP + 1:
        return shapes
    other = shapes.get("other", 0)
    named = sorted(((k, n) for k, n in shapes.items() if k != "other"), key=lambda kv: (-kv[1], kv[0]))
    keep = dict(named[:SHAPE_KEEP])
    keep["other"] = other + sum(n for _, n in named[SHAPE_KEEP:])
    return keep


def entry(row: Dict[str, Any], values: Optional[List[Dict[str, Any]]], folds: int) -> Dict[str, Any]:
    """One node's ledger entry, as shown to the owner (values None: masked or purged)."""
    out = {"front": row["front"], "path": row["path"], "type": row["type"], "vt": row["vt"], "card": row["card"],
           "position": {"x": [row["x_min"], row["x_max"]], "y": [row["y_min"], row["y_max"]], "box": row["box"]},
           "seen": row["seen"], "of": folds, "present": round(row["seen"] / folds, 3) if folds else None,
           "texts": row["texts"], "empty": row["seen"] - row["texts"], "clients": row["clients"], "ided": row["ided"],
           "kind": row["kind"], "is_variable": row["kind"] == "variable",
           "variable_count": f"{row['distinct']}+" if row["capped"] else row["distinct"],
           "len": [row["len_min"], row["len_max"]], "shapes": row["shapes"],
           "first_seen": row["first_seen"], "last_seen": row["last_seen"], "status": row["status"]}
    if values is not None:
        out["values"] = sorted(sorted(values, key=lambda v: v["last"], reverse=True), key=lambda v: -v["n"])
    return out
