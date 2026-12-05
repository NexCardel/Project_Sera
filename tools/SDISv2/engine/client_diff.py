"""
tools/SDISv2/engine/client_diff.py - ported from tools/pre_dev/class_diff/client_diff.py
=======================================================================================================
The same page (same link) captured for two different clients (PAN / GSTIN), as two comp pages. Every node
of A is paired with a node of B by alignment (align.py: shape + text anchors in page order, then shape
between anchors, then moved blocks) - ALL nodes, containers included, not only texts. Then:

  VECTOR 1 - does the NODE change?
    only on A / only on B   a node with no partner. Counted as BLOCKS: the topmost unpaired node and
                            everything under it (one more card is one change, not twelve).
    property                a paired node whose role, required, disabled or present differs (its type,
                            id and classes are in its shape, which pairing already holds equal).
    moved                   a paired node whose box moved more than shape_map.TOL pixels against its
                            nearest boxed ancestor (top-level nodes: against the page's first node, so a
                            page scrolled for one client is not a move) - and nothing EXPLAINS it: no
                            node before it in that same box is unpaired, changed size or changed value,
                            and the box itself kept its size. A move a longer name or one more line
                            causes is not a change of the node.

  Every vector-1 change goes through the REPETITION FINDERS, in this order:
    1. record sets / sibling groups / table rows (shape_map.infer, cards.find_groups) on its own client:
       the changed node IS a card (or holds a whole list), the same thing as the other members (a record
       set is by construction; a sibling group or row member needs a fellow of its own shape, or of a
       structure that matches at MATCH_MIN+), and the other client's list holds the partners of all its
       paired members                                   -> "more of the same: A has n, B has m"
       A change INSIDE a card is read at its own level, by 2 and 3.
    2. same-shape siblings: its parent is paired, and the two parents hold the same shape an unequal
       number of times (both at least once)                -> "more of the same"
    3. a block of MIN_TEXTS+ texts whose structure matches a card of a record set on either client
       (card_match.structural_score >= shape_map.MATCH_MIN) -> "more of the same"
    Nothing matched -> "page structure": its text nodes go to the page link's structure file
    (page_structure.py, output/structure_<page>.json), where the picker offers them.

  VECTOR 2 - does the VALUE change?
    A paired text node whose text differs between the clients, plus a paired node whose value-like
    property (value, help, desc, aria) differs while its text is the same. Each row gets its label
    (labels._label: a template text both clients show alike) and says when it sits in a card.

Nothing here knows a portal, a class name or a wording. Deterministic: same inputs, same bytes.

    python -m tools.SDISv2.engine.client_diff FILE [--other FILE] [--no-structure] [--open]

FILE: a comp_*.json (or capture_*.json, its comp page is rebuilt). --other: the other client's page;
default the newest comp page of the same link in output/ from a client with other PAN / GSTIN (a page
that shows none is compared anyway, with a warning). Writes output/diff_<FILE stem>.html: it holds real
page values (client data) and stays on this PC. The console prints counts only.
"""

import argparse
import json
import sys
import webbrowser
from collections import Counter
from pathlib import Path

from . import paths as _paths
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
from . import compare as C                                   # noqa: E402  (sets SDIS_DATA_DIR)
from . import render                                         # noqa: E402  (core/uia_render/render.py)
from . import shape_map as sm                                # noqa: E402
from . import card_match                                     # noqa: E402
from . import cards                                          # noqa: E402
from . import snapshot_diff as sd                            # noqa: E402
from . import page_structure                                 # noqa: E402
from . import keys                           # noqa: E402
from .align import align, pair_moved, shape  # noqa: E402
from .labels import NEVER_LABEL_CTYPES, _label, composites, element_type  # noqa: E402

OUT = _paths.data_dir()
TOL = sm.TOL
STRUCT_PROPS = ("role", "required", "disabled")
VALUE_PROPS = ("value", "help", "desc", "aria")
ONLY, PROPERTY, MOVED = "only on", "property", "moved"
REPEAT, STRUCTURE = "more of the same", "page structure"


def _all(e) -> bool:
    return True


# ---------------------------------------------------------------- loading

def load(path) -> Dict[str, Any]:
    """A comp page record; a capture_ file is merged into one first (snapshot_diff)."""
    path = Path(path)
    rec = json.loads(path.read_text(encoding="utf-8"))
    if rec.get("comp_page"):
        return keys.adopt(rec)
    if rec.get("capture") or "snapshots" in rec:
        ap, _ = sd.comp_from_capture(path)
        return sd.comp_record(ap)
    raise ValueError(f"{path.name} is not a comp page or a capture")


def ids_of(rec) -> set:
    try:
        return C.client_ids(C._Comp(rec))
    except Exception:              # a link no portal spec knows: no ids, compared anyway
        return set()


def other_for(path: Path, rec: Dict[str, Any], folder: Path = None) -> Tuple[Optional[Path], str]:
    """(the other client's comp page, warning). Newest first: another session of the same link whose
    client ids are disjoint from this one's; when either side shows none, the newest other session."""
    folder = folder or path.parent
    mine, page = ids_of(rec), C.page_key(rec)
    found = []
    for p in sorted(folder.glob("comp_*.json")):
        if p.resolve() == path.resolve():
            continue
        try:
            r = keys.adopt(json.loads(p.read_text(encoding="utf-8")))
        except ValueError:
            continue
        if not r.get("comp_page") or C.page_key(r) != page or r.get("session") == rec.get("session"):
            continue
        found.append((r.get("session") or p.name, p, ids_of(r)))
    found.sort(key=lambda f: (f[0], f[1].name))
    for _, p, ids in reversed(found):
        if mine and ids and not (mine & ids):
            return p, ""
    for _, p, ids in reversed(found):
        if not (mine and ids):
            return p, "no PAN / GSTIN on one side - it may be the same client"
    return None, ""


# ---------------------------------------------------------------- one side

class Side:
    """One client's comp page with what the comparison needs: children, boxes, repetition finders."""

    def __init__(self, rec: Dict[str, Any], name: str, source: str = "", ids: Optional[set] = None):
        """ids: the client's ids when the caller knows them (the reader: from the SGT session); None reads
        them from the page (SGT's specs)."""
        self.rec, self.name, self.source = rec, name, source
        self.fl = rec["nodes"]
        self.ids = ids_of(rec) if ids is None else set(ids)
        self.kids: Dict[int, List[int]] = {}
        for i, e in enumerate(self.fl):
            if e["parent"] >= 0:
                self.kids.setdefault(e["parent"], []).append(i)
        self.raw = render._comp_docs(rec, split=False)[0]     # every node, indexed like rec["nodes"]
        self.pc = sm.page_containers(self.raw, "all")
        self.comp = composites(self.fl)
        roots = [i for i, e in enumerate(self.fl) if e["parent"] < 0 and self.rect(i)]
        self.origin = self.rect(roots[0])[:2] if roots else (0, 0)
        self.repeats = self._repeats()
        self.member_of: Dict[int, Tuple[int, int]] = {}      # node -> (repeat, member root), innermost member
        depth: Dict[int, int] = {}
        for r, rp in enumerate(self.repeats):
            for m in rp["members"]:
                d = self.fl[m]["depth"]
                for n in self.subtree(m):
                    if d > depth.get(n, -1):           # a tie keeps the first: record sets come first
                        depth[n] = d
                        self.member_of[n] = (r, m)
        self.labels: set = set()

    def rect(self, i: int):
        r = (self.fl[i].get("node") or {}).get("rect")
        return r if render._pos(r) else None

    def subtree(self, i: int) -> List[int]:
        out, stack = [], [i]
        while stack:
            j = stack.pop()
            out.append(j)
            stack.extend(reversed(self.kids.get(j, ())))
        return sorted(out)

    def _repeats(self) -> List[Dict[str, Any]]:
        out = []
        for s in sm.infer(self.pc, match=False)["sets"]:
            out.append({"kind": "record set", "members": list(s["members"])})
        seen = {tuple(sorted(r["members"])) for r in out}
        for g in cards.find_groups(self.fl, [self.raw]):
            ms = [m["root"] for m in g["members"] if m["root"] >= 0]
            if len(ms) >= 2 and tuple(sorted(ms)) not in seen:
                seen.add(tuple(sorted(ms)))
                out.append({"kind": "table rows" if g.get("source") == "table" else "sibling group", "members": ms})
        for r in out:
            r["members"].sort()
        return out

    def leaves(self, k: int) -> List[Dict[str, Any]]:
        kids: Dict[int, List[int]] = {}
        for x in self.pc["nodes"]:
            if x["p"] >= 0:
                kids.setdefault(x["p"], []).append(x["i"])
        return card_match.structural(card_match.card_leaves(k, self.pc["nodes"], self.pc["flat"], kids))

    def anchor(self, i: int) -> Optional[int]:
        """The nearest ancestor with a box (None = the page's first node)."""
        p = self.fl[i]["parent"]
        while p >= 0 and not self.rect(p):
            p = self.fl[p]["parent"]
        return p if p >= 0 else None

    def rel(self, i: int):
        r = self.rect(i)
        if not r:
            return None
        a = self.anchor(i)
        ox, oy = (self.rect(a)[:2] if a is not None else self.origin)
        return (r[0] - ox, r[1] - oy, r[2], r[3])

    def texts_in(self, k: int) -> List[int]:
        return [t for t in self.subtree(k) if self.fl[t]["text"]]


# ---------------------------------------------------------------- the comparison

def _size_changed(a: Side, i: int, b: Side, j: int) -> bool:
    ra, rb = a.rect(i), b.rect(j)
    return bool(ra and rb and max(abs(ra[2] - rb[2]), abs(ra[3] - rb[3])) > TOL)


def _moved(ra, rb) -> bool:
    """Two boxes (x, y, w, h, against their anchors) of one node moved when NO line of theirs stayed:
    sideways the left edge, the right edge and the centre all shifted more than TOL, or the same up and
    down. A box that keeps one of them only resized (a right-aligned menu that grew to the left)."""
    def shifted(a0, aw, b0, bw):
        return min(abs(a0 - b0), abs((a0 + aw) - (b0 + bw)), abs((2 * a0 + aw) - (2 * b0 + bw)) / 2) > TOL
    return shifted(ra[0], ra[2], rb[0], rb[2]) or shifted(ra[1], ra[3], rb[1], rb[3])


def _explained(a: Side, i: int, b: Side, j: int, pair: Dict[int, int], back: Dict[int, int]) -> bool:
    """A move of i (A) / j (B) is explained when something earlier in its box changed: an unpaired node,
    a node that changed size or value - or the box itself changed size."""
    aa, ab = a.anchor(i), b.anchor(j)
    if aa is not None and ab is not None and _size_changed(a, aa, b, ab):
        return True
    up_a = set()
    p = a.fl[i]["parent"]
    while p >= 0:
        up_a.add(p)
        p = a.fl[p]["parent"]
    zone = a.subtree(aa) if aa is not None else range(len(a.fl))
    for k in zone:
        if k >= i:
            break
        if k in up_a or k == aa:
            continue
        if k not in pair:
            return True
        m = pair[k]
        if _size_changed(a, k, b, m) or a.fl[k]["text"] != b.fl[m]["text"]:
            return True
    zone_b = b.subtree(ab) if ab is not None else range(len(b.fl))
    return any(m < j and m not in back and m != ab for m in zone_b)


def _counterpart(s: Side, r: int, o: Side, pair: Dict[int, int]) -> Tuple[Optional[int], bool]:
    """(the other client's repeat that holds the partners of r's nodes - most votes, then the lowest
    index -, whether it CORRESPONDS: every paired member of r has its partner among its members, so the
    two are the same list on both clients and only the count differs)."""
    votes: Counter = Counter()
    for m in s.repeats[r]["members"]:
        for n in s.subtree(m):
            p = pair.get(n)
            if p is not None and p in o.member_of:
                votes[o.member_of[p][0]] += 1
    if not votes:
        return None, False
    c = min(votes, key=lambda x: (-votes[x], x))
    theirs = set(o.repeats[c]["members"])
    paired = [pair[m] for m in s.repeats[r]["members"] if m in pair]
    return c, bool(paired) and all(p in theirs for p in paired)


def _box(s: Side, k: int) -> Optional[Dict[str, int]]:
    """Node k's box against its page's first node, as shape_map._lined_up takes it."""
    r = s.rect(k)
    if not r:
        return None
    return {"x": r[0] - s.origin[0], "y": r[1] - s.origin[1], "w": r[2], "h": r[3]}


def _alike(s: Side, r: int, k: int) -> bool:
    """Member k is the same thing as the rest of repeat r. A record set already holds only lined-up boxes
    that match inside (shape_map); a sibling group or table row needs another member of k's own shape
    (R9), or one whose structure matches k's (structural_score >= MATCH_MIN)."""
    rp = s.repeats[r]
    if rp["kind"] == "record set":
        return True
    others = [m for m in rp["members"] if m != k]
    if any(shape(s.fl[m]) == shape(s.fl[k]) for m in others):
        return True
    lk = s.leaves(k)
    return any(card_match.structural_score(lk, s.leaves(m), floor=sm.MATCH_MIN) >= sm.MATCH_MIN for m in others)


def _matching_card(s: Side, k: int, sides: List[Side]) -> Optional[Tuple[Side, int, float]]:
    """Finder 3: block k is one more card of a record set (on either client) by shape_map's own rule
    for a record: its box lines up with the set's cards (one column or one row) and its structure
    matches theirs (structural_score >= MATCH_MIN)."""
    lk, bk = s.leaves(k), _box(s, k)
    if len(lk) < sm.MIN_TEXTS or bk is None:
        return None
    best = None
    for side in sides:
        for r, rp in enumerate(side.repeats):
            if rp["kind"] != "record set":
                continue
            if side is s and k in rp["members"]:
                continue
            if not any(b and sm._lined_up(bk, b) for b in (_box(side, m) for m in rp["members"])):
                continue
            sc = card_match.structural_score(lk, side.leaves(rp["members"][0]), floor=sm.MATCH_MIN)
            if sc >= sm.MATCH_MIN and (best is None or sc > best[2]):
                best = (side, r, sc)
    return best


def route(s: Side, k: int, o: Side, pair: Dict[int, int], opair: Dict[int, int]) -> Dict[str, Any]:
    """Which repetition finder explains a change at node k of side s (o = the other side; pair: s -> o)."""
    # 1. k IS a card / member / row of a repeat of its own client (record sets first) - or holds a whole
    #    repeat (a list only one client has). A change INSIDE a card is read at its own level (2, 3).
    sub = set(s.subtree(k))
    cands = [r for r, rp in enumerate(s.repeats) if k in rp["members"] and _alike(s, r, k)]
    cands += [r for r, rp in enumerate(s.repeats) if k not in rp["members"] and all(m in sub for m in rp["members"])]
    for r in cands:
        c, same_list = _counterpart(s, r, o, pair)
        if c is None or same_list:
            ms = s.repeats[r]["members"]
            return {"verdict": REPEAT, "finder": s.repeats[r]["kind"] + ("" if k in ms else " (the whole list)"),
                    "count": {s.name: len(ms), o.name: len(o.repeats[c]["members"]) if c is not None else 0},
                    "member": ms.index(k) + 1 if k in ms else None}
    # 2. same-shape siblings under paired parents
    p = s.fl[k]["parent"]
    q = pair.get(p) if p >= 0 else -1
    if q is not None:
        sh = shape(s.fl[k])
        c_s = sum(1 for x in (s.kids.get(p, ()) if p >= 0 else [i for i, e in enumerate(s.fl) if e["parent"] < 0])
                  if shape(s.fl[x]) == sh)
        c_o = sum(1 for x in (o.kids.get(q, ()) if q >= 0 else [i for i, e in enumerate(o.fl) if e["parent"] < 0])
                  if shape(o.fl[x]) == sh)
        if c_s >= 1 and c_o >= 1 and c_s != c_o:
            return {"verdict": REPEAT, "finder": "same-shape siblings", "count": {s.name: c_s, o.name: c_o}, "member": None}
    # 3. matches a card of a record set
    m = _matching_card(s, k, [s, o])
    if m is not None:
        side, r, sc = m
        cnt = {s.name: len(side.repeats[r]["members"]) + 1 if side is s else 1,
               o.name: len(side.repeats[r]["members"]) if side is o else 0}
        return {"verdict": REPEAT, "finder": f"matches a card ({sc:g}%)", "count": cnt, "member": None}
    return {"verdict": STRUCTURE, "finder": "", "count": {}, "member": None}


def _shared_labels(s: Side, pair: Dict[int, int], o: Side) -> set:
    """The texts that can be labels on side s: paired, the same text on both clients, a real letter,
    not a composite, not a link / button / image."""
    return {i for i, j in pair.items() if s.fl[i]["text"] and s.fl[i]["text"] == o.fl[j]["text"]
            and i not in s.comp and (s.fl[i].get("node") or {}).get("ctype") not in NEVER_LABEL_CTYPES
            and any(ch.isalpha() for ch in s.fl[i]["text"])}


def diff(a: Side, b: Side) -> Dict[str, Any]:
    pair = pair_moved(a.fl, b.fl, align(a.fl, b.fl, _all), _all)
    back = {j: i for i, j in pair.items()}
    a.labels, b.labels = _shared_labels(a, pair, b), _shared_labels(b, back, a)

    changes: List[Dict[str, Any]] = []
    for s, o, pr, opr in ((a, b, pair, back), (b, a, back, pair)):
        un = {i for i in range(len(s.fl)) if i not in pr}
        for k in sorted(un):
            if s.fl[k]["parent"] in un:
                continue
            sub = s.subtree(k)
            changes.append({"side": s.name, "k": k, "what": f"{ONLY} {s.name}", "nodes": len(sub),
                            "detail": f"{len(sub)} node{'s' if len(sub) != 1 else ''}, {len(s.texts_in(k))} with text",
                            **route(s, k, o, pr, opr)})
    for i, j in sorted(pair.items()):
        na, nb = a.fl[i].get("node") or {}, b.fl[j].get("node") or {}
        props = [p for p in STRUCT_PROPS if (na.get(p) or "") != (nb.get(p) or "")]
        if a.fl[i].get("present", True) != b.fl[j].get("present", True):
            props.append("present")
        if props:
            changes.append({"side": a.name, "k": i, "j": j, "what": PROPERTY, "nodes": 1,
                            "detail": ", ".join(f"{p}: {na.get(p, a.fl[i].get(p))!s} / {nb.get(p, b.fl[j].get(p))!s}"
                                                for p in props), **route(a, i, b, pair, back)})
        ra, rb = a.rel(i), b.rel(j)
        if ra and rb and _moved(ra, rb) and not _explained(a, i, b, j, pair, back):
            changes.append({"side": a.name, "k": i, "j": j, "what": MOVED, "nodes": len(a.subtree(i)),
                            "detail": f"moved {rb[0] - ra[0]:+d}, {rb[1] - ra[1]:+d} px in its box",
                            **route(a, i, b, pair, back)})

    values: List[Dict[str, Any]] = []
    same = 0
    for i, j in sorted(pair.items()):
        ea, eb = a.fl[i], b.fl[j]
        where = a.member_of.get(i)
        where_s = (f"{a.repeats[where[0]]['kind']} {where[0] + 1}, card "
                   f"{a.repeats[where[0]]['members'].index(where[1]) + 1}") if where else ""
        if C._compared(ea) or C._compared(eb):
            if ea["text"] != eb["text"]:
                values.append({"k": i, "j": j, "prop": "text", "label": _label(a.fl, i, a.labels),
                               "a": ea["text"], "b": eb["text"], "element": ea["type"],
                               "value_type": element_type(ea), "composite": i in a.comp, "where": where_s})
                continue
            same += 1
        na, nb = ea.get("node") or {}, eb.get("node") or {}
        for p in VALUE_PROPS:
            va, vb = str(na.get(p) or ""), str(nb.get(p) or "")
            if va != vb and not (p == "value" and ea["text"] in (va, vb)):
                values.append({"k": i, "j": j, "prop": p, "label": _label(a.fl, i, a.labels) if ea["text"] else "",
                               "a": va, "b": vb, "element": ea["type"], "value_type": element_type({"text": va or vb}),
                               "composite": False, "where": where_s})

    structure = []
    for c in changes:
        if c["verdict"] != STRUCTURE:
            continue
        s = a if c["side"] == a.name else b
        block = shape(s.fl[c["k"]])
        ts = [t for t in s.texts_in(c["k"])] or [c["k"]]
        for t in ts:
            structure.append({"id": f"{shape(s.fl[t])} @ {block}", "shape": shape(s.fl[t]), "block": block,
                              "type": s.fl[t]["type"], "value_type": element_type(s.fl[t]) if s.fl[t]["text"] else "",
                              "label": _label(s.fl, t, s.labels) if s.fl[t]["text"] else "",
                              "why": "only on one client" if c["what"].startswith(ONLY) else c["what"],
                              "client": C.masked(s.ids), "side": s.name, "k": t})
    facts = []
    for name, fa, fb in (("nodes", len(a.fl), len(b.fl)),
                         ("texts", sum(1 for e in a.fl if e["text"]), sum(1 for e in b.fl if e["text"]))):
        facts.append({"fact": name, "a": fa, "b": fb})
    ta, tb = Counter(e["type"] for e in a.fl), Counter(e["type"] for e in b.fl)
    for t in sorted(set(ta) | set(tb)):
        if ta[t] != tb[t]:
            facts.append({"fact": t, "a": ta[t], "b": tb[t]})
    return {"pairs": len(pair), "changes": changes, "values": values, "same_values": same,
            "structure": structure, "facts": facts}


def summary(d: Dict[str, Any]) -> Dict[str, int]:
    ch = d["changes"]
    out = {"paired": d["pairs"], "vector 1 changes": len(ch)}
    for w in sorted({c["what"] for c in ch}):
        out[f"  {w}"] = sum(1 for c in ch if c["what"] == w)
    out["  -> more of the same"] = sum(1 for c in ch if c["verdict"] == REPEAT)
    out["  -> page structure"] = sum(1 for c in ch if c["verdict"] == STRUCTURE)
    out["structure nodes"] = len(d["structure"])
    out["vector 2 values differ"] = len(d["values"])
    out["values the same"] = d["same_values"]
    return out


# ---------------------------------------------------------------- the page

def _map(s: Side) -> Dict[str, Any]:
    nodes = render._norm(s.raw)
    render._decide(nodes, "all")
    view = [n for n in nodes if n["in_view"] and render._pos(n["rect"])]
    ox = min((n["rect"][0] for n in view), default=0)
    oy = min((n["rect"][1] for n in view), default=0)
    W = max((n["rect"][0] + n["rect"][2] for n in view), default=0) - ox
    H = max((n["rect"][1] + n["rect"][3] for n in view), default=0) - oy
    els = [[e["k"], e["kind"][0], e["x"], e["y"], e["w"], e["h"]]
           for e in render._elements(nodes, render._line_h(nodes), ox, oy)]
    boxes = {}
    for i in range(len(s.fl)):
        r = s.rect(i)
        if r:
            boxes[str(i)] = [r[0] - ox, r[1] - oy, r[2], r[3]]
    return {"W": W, "H": H, "els": els, "boxes": boxes,
            "texts": {str(i): e["text"] for i, e in enumerate(s.fl) if e["text"]}}


def build_html(a: Side, b: Side, d: Dict[str, Any], warn: str = "", stored: Optional[Dict[str, int]] = None) -> str:
    def client(s):
        return {"name": s.name, "source": s.source, "ids": C.masked(s.ids), "session": str(s.rec.get("session") or ""),
                "nodes": len(s.fl), "map": _map(s)}
    data = {"page": C.page_key(a.rec), "A": client(a), "B": client(b), "warn": warn,
            "changes": [{k: v for k, v in c.items()} for c in d["changes"]], "values": d["values"],
            "same": d["same_values"], "facts": d["facts"], "summary": list(summary(d).items()), "stored": stored or {},
            "structure": d["structure"]}
    blob = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).replace("</", "<\\/")
    return TEMPLATE.replace("/*DATA*/null", blob)


def default_out(src: Path) -> Path:
    return OUT / f"diff_{src.stem}.html"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="One page link, two clients: node changes (vector 1) and value changes (vector 2).")
    ap.add_argument("src", help="a comp_*.json or capture_*.json")
    ap.add_argument("--other", help="the other client's comp page (default: the newest of the same link from another client)")
    ap.add_argument("--out", help="output path (default output/diff_<src stem>.html)")
    ap.add_argument("--no-structure", action="store_true", help="do not add the page-structure nodes to the structure file")
    ap.add_argument("--open", action="store_true")
    a = ap.parse_args(argv)
    src = Path(a.src)
    if not src.exists():
        print(f"No such file: {src}")
        return 1
    try:
        ra = load(src)
        warn = ""
        if a.other:
            op = Path(a.other)
        else:
            op, warn = other_for(src, ra)
            if op is None:
                print(f"only one client has a comp page of {C.page_key(ra)} in {src.parent.name}/ - capture it for another client")
                return 1
        rb = load(op)
        if C.page_key(rb) != C.page_key(ra):
            warn = (warn + "; " if warn else "") + "the two files are of different page links"
        A, B = Side(ra, "A", src.name), Side(rb, "B", op.name)
        if A.ids and B.ids and A.ids & B.ids:
            warn = (warn + "; " if warn else "") + "both files show the same PAN / GSTIN - it is the same client"
        d = diff(A, B)
        stored = None
        if not a.no_structure and d["structure"]:
            st = page_structure.load(C.page_key(ra))
            stored = page_structure.merge(st, d["structure"], f"{ra.get('session', src.stem)} vs {rb.get('session', op.stem)}",
                                          [C.masked(A.ids), C.masked(B.ids)])
            page_structure.save(st)
        out = Path(a.out) if a.out else default_out(src)
        render.check_out(out)
        render.write_html(out, build_html(A, B, d, warn, stored))
    except ValueError as e:
        raise SystemExit(str(e))
    print(f"Page    : {C.page_key(ra)}")
    print(f"A       : {src.name}  [{C.masked(A.ids)}]  {len(A.fl)} nodes, {len(A.repeats)} repeats")
    print(f"B       : {op.name}  [{C.masked(B.ids)}]  {len(B.fl)} nodes, {len(B.repeats)} repeats")
    if warn:
        print(f"WARNING : {warn}")
    for k, v in summary(d).items():
        print(f"  {k:24s} {v:5d}")
    if stored:
        print(f"  structure file: {stored['added']} added, {stored['seen again']} seen again, {stored['total']} in all"
              f"  ({page_structure.path_for(C.page_key(ra)).name})")
    print(f"-> {out}")
    if a.open:
        webbrowser.open(out.resolve().as_uri())
    return 0


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Client diff</title>
<style>
  :root { --bg:#f4f4f6; --ink:#1d1d1f; --muted:#6e6e73; --line:#c9c9ce; --card:#fff;
          --rep:#2b8a3e; --str:#c2255c; --val:#1971c2; --hl:#e8590c; }
  @media (prefers-color-scheme: dark) { :root { --bg:#1c1c1e; --ink:#e5e5ea; --muted:#98989d; --line:#48484a; --card:#2c2c2e; } }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font:13px/1.45 system-ui, "Segoe UI", sans-serif; }
  header { padding:10px 16px; border-bottom:1px solid var(--line); }
  h1 { font-size:16px; margin:0 0 4px; } h2 { font-size:14px; margin:16px 0 6px; }
  .meta { color:var(--muted); overflow-wrap:anywhere; }
  .warn { color:#c92a2a; font-weight:600; }
  main { padding:8px 16px 40px; }
  .maps { display:flex; gap:12px; flex-wrap:wrap; }
  .mapbox { flex:1 1 420px; min-width:300px; }
  .mapbox .t { font-weight:600; margin-bottom:4px; }
  .map { position:relative; background:#fff; box-shadow:0 1px 4px rgba(0,0,0,.15); overflow:hidden; }
  .map div { position:absolute; }
  .map .tx { background:#d7d7dc; border-radius:1px; }
  .map .bx { border:1px solid #c9c9ce; }
  .map .ch { border:2px solid; border-radius:2px; cursor:pointer; }
  .map .ch.rep { border-color:var(--rep); background:rgba(43,138,62,.12); }
  .map .ch.str { border-color:var(--str); background:rgba(194,37,92,.14); }
  .map .ch.val { border-color:var(--val); background:rgba(25,113,194,.12); }
  .map .ch.on { box-shadow:0 0 0 3px var(--hl); z-index:5; }
  .facts td, .facts th, table.v td, table.v th { border:1px solid var(--line); padding:3px 6px; text-align:left; vertical-align:top; }
  table { border-collapse:collapse; background:var(--card); }
  table.v td.val { max-width:340px; overflow-wrap:anywhere; }
  table.v tr { cursor:pointer; } table.v tr.on { outline:2px solid var(--hl); }
  .chg { background:var(--card); border:1px solid var(--line); border-left:6px solid; border-radius:6px; padding:6px 10px; margin:0 0 6px; cursor:pointer; }
  .chg.rep { border-left-color:var(--rep); } .chg.str { border-left-color:var(--str); }
  .chg.on { box-shadow:0 0 0 2px var(--hl); }
  .chg .h { font-weight:600; } .chg .s { color:var(--muted); }
  .badge { display:inline-block; padding:0 6px; border-radius:8px; color:#fff; font-size:11px; margin-left:6px; }
  .badge.rep { background:var(--rep); } .badge.str { background:var(--str); }
  .sum { font:12px/1.5 ui-monospace, Consolas, monospace; white-space:pre; background:var(--card); border:1px solid var(--line); padding:6px 10px; display:inline-block; }
  .legend span { margin-right:14px; } .legend i { display:inline-block; width:12px; height:12px; border:2px solid; vertical-align:-2px; margin-right:4px; }
</style>
</head>
<body>
<header>
  <h1>Client diff - one page, two clients</h1>
  <div class="meta" id="meta"></div>
</header>
<main>
  <div class="sum" id="sum"></div>
  <div class="legend" style="margin:8px 0">
    <span><i style="border-color:var(--rep)"></i>more of the same (a repetition finder explains it)</span>
    <span><i style="border-color:var(--str)"></i>page structure (added to the picker)</span>
    <span><i style="border-color:var(--val)"></i>value differs</span>
  </div>
  <div class="maps"><div class="mapbox" id="mapA"></div><div class="mapbox" id="mapB"></div></div>
  <h2>Page facts that differ</h2><div id="facts"></div>
  <h2>Vector 1 - the node changes</h2><div id="changes"></div>
  <h2>Vector 2 - the values that differ</h2><div id="values"></div>
</main>
<script>
const D = /*DATA*/null;
const mk = (t, c, x) => { const e = document.createElement(t); if (c) e.className = c; if (x != null) e.textContent = x; return e; };
const $ = id => document.getElementById(id);
$('meta').innerHTML = '';
$('meta').append(mk('div', null, 'Page: ' + D.page),
  mk('div', null, 'A: ' + D.A.source + '  [' + D.A.ids + ']  ' + D.A.nodes + ' nodes'),
  mk('div', null, 'B: ' + D.B.source + '  [' + D.B.ids + ']  ' + D.B.nodes + ' nodes'),
  mk('div', null, 'Holds client values: keep this page on this PC.'));
if (D.warn) $('meta').append(mk('div', 'warn', 'Warning: ' + D.warn));
let s = D.summary.map(([k, v]) => k.padEnd(26) + v).join('\n');
if (D.stored && D.stored.total != null) s += '\nstructure file'.padEnd(27) + D.stored.added + ' added, ' + D.stored['seen again'] + ' seen again, ' + D.stored.total + ' in all';
$('sum').textContent = s;

const marks = { A: {}, B: {} };   // node -> [divs]
function drawMap(side, host) {
  const C = D[side], M = C.map, sc = Math.min(1, (host.clientWidth || 520) / Math.max(1, M.W));
  host.append(mk('div', 't', 'Client ' + side + ' [' + C.ids + ']'));
  const map = mk('div', 'map'); map.style.width = (M.W * sc) + 'px'; map.style.height = (M.H * sc) + 'px';
  for (const [k, kind, x, y, w, h] of M.els) {
    const d = mk('div', kind === 't' ? 'tx' : 'bx');
    Object.assign(d.style, { left: x * sc + 'px', top: y * sc + 'px', width: Math.max(1, w * sc) + 'px', height: Math.max(1, (kind === 't' ? h * .6 : h) * sc) + 'px' });
    if (kind === 't') d.style.marginTop = (h * .2 * sc) + 'px';
    d.title = M.texts[k] || '';
    map.append(d);
  }
  host.append(map);
  return { map, sc };
}
const MA = drawMap('A', $('mapA')), MB = drawMap('B', $('mapB'));
function mark(side, k, cls, id) {
  const M = side === 'A' ? MA : MB, b = D[side].map.boxes[String(k)];
  if (!b) return null;
  const d = mk('div', 'ch ' + cls);
  Object.assign(d.style, { left: b[0] * M.sc - 2 + 'px', top: b[1] * M.sc - 2 + 'px', width: b[2] * M.sc + 4 + 'px', height: b[3] * M.sc + 4 + 'px' });
  d.title = (D[side].map.texts[String(k)] || '') ;
  d.dataset.id = id;
  d.onclick = () => pick(id);
  M.map.append(d);
  (marks[side][id] = marks[side][id] || []).push(d);
  return d;
}
const rows = {};
function pick(id) {
  document.querySelectorAll('.on').forEach(e => e.classList.remove('on'));
  for (const side of ['A', 'B']) for (const d of marks[side][id] || []) d.classList.add('on');
  if (rows[id]) { rows[id].classList.add('on'); rows[id].scrollIntoView({ block: 'nearest' }); }
}

const ft = mk('table', 'facts'), fh = ft.insertRow();
for (const h of ['fact', 'client A', 'client B']) fh.append(mk('th', null, h));
for (const f of D.facts) { const r = ft.insertRow(); r.append(mk('td', null, f.fact), mk('td', null, f.a), mk('td', null, f.b)); }
$('facts').append(ft);

if (!D.changes.length) $('changes').append(mk('div', 's', 'No node changes: both clients have the same nodes, in the same places, with the same properties.'));
D.changes.forEach((c, n) => {
  const id = 'c' + n, cls = c.verdict === 'page structure' ? 'str' : 'rep';
  const box = mk('div', 'chg ' + cls);
  const head = mk('div', 'h', c.what + ' - a ' + (D[c.side].map.texts[String(c.k)] ? 'node "' + D[c.side].map.texts[String(c.k)].slice(0, 60) + '"' : 'container'));
  head.append(mk('span', 'badge ' + cls, c.verdict));
  box.append(head, mk('div', 's', c.detail));
  if (c.verdict !== 'page structure') {
    const cnt = Object.entries(c.count).map(([k, v]) => 'client ' + k + ' has ' + v).join(', ');
    box.append(mk('div', 's', c.finder + (cnt ? ': ' + cnt : '') + (c.member ? ' (this is card ' + c.member + ')' : '')));
  } else {
    box.append(mk('div', 's', 'no repetition finder explains it: its text nodes were added to the page structure for the picker'));
  }
  box.onclick = () => pick(id);
  rows[id] = box;
  $('changes').append(box);
  mark(c.side, c.k, cls, id);
  if (c.j != null) mark('B', c.j, cls, id);
});

const vt = mk('table', 'v'), vh = vt.insertRow();
for (const h of ['#', 'label', 'client A', 'client B', 'what', 'element', 'type', 'where', 'check']) vh.append(mk('th', null, h));
D.values.forEach((v, n) => {
  const id = 'v' + n, r = vt.insertRow();
  r.append(mk('td', null, n + 1), mk('td', null, v.label), mk('td', 'val', v.a), mk('td', 'val', v.b), mk('td', null, v.prop),
           mk('td', null, v.element), mk('td', null, v.value_type), mk('td', null, v.where),
           mk('td', null, v.composite ? 'composite - its parts are listed on their own' : ''));
  r.onclick = () => pick(id);
  rows[id] = r;
  mark('A', v.k, 'val', id); mark('B', v.j, 'val', id);
});
$('values').append(mk('div', 's', D.values.length + ' differ, ' + D.same + ' text nodes the same on both clients.'), vt);
</script>
</body>
</html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
