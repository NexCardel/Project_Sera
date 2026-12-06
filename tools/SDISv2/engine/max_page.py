"""
tools/SDISv2/engine/max_page.py - ported from tools/pre_dev/class_diff/max_page.py
=======================================================================================================
Every capture of a link is FOLDED into that link's maxPage. The maxPage holds structure only: shapes,
paths, boxes, kinds, counts. Texts are kept as hashes for pairing (a client value is never stored in the
clear); a text becomes a plain LABEL only when two different clients show it the same (a template text).

Folding one capture, in this order (6.11.1):
  1. Repeats first. Every repeat of the page (record sets, sibling groups, table rows: client_diff.Side)
     is split into its match groups (card_match.match_set), and each group is kept as ONE card, the one
     with the most leaves. The node records how many copies it stood for. 3 cards or 30: no difference.
  2. Layers out. Menus and popups drawn over the page (comp_map.find_layers) are dropped.
  3. Fixed nodes. The capture is paired with each backend variant: serial (align + pair_moved), then a
     GUARDED rescue - a leftover pairs by geometry only with a leftover of the same shape whose parent is
     already paired with its own parent (the guard of section 6.10). Last, a pair is kept only when the
     two parents are partners too, so no node can sit in two places of the maxPage.
  4. Dynamic nodes. What did not pair (an unpaired BLOCK = the topmost unpaired node and its subtree):
       variant node the capture lacks       stays; its seen count is not raised -> optional (seen < of)
       block with a paired sibling          ANCHORED: inserted at that spot ("inline", some clients only)
       block with no paired sibling, or a   NEW SECTION (the owner's "Refund details" case)
         block that is by itself another
         screen's worth of texts
     "Another screen" is the comp page split rule (snapshot_diff.SPLIT_SHARE and MIN_PAGE_TEXTS): one rule
     for "next page" and "new variant" (decision 3). The capture goes to the variant it fits best (not
     another screen, then fewest new-section texts, then most pairs). When even the best leaves another
     screen's worth of new-section texts, the capture becomes a NEW backend variant. Smaller new sections
     with no paired sibling go in under their paired parent ("loose").
     A capture that holds every node of its variant becomes the variant's BASE drawing: its boxes replace
     the variant's. Nodes inserted from other captures sit at an offset from an anchor node, so they move
     with the base.
  5. Folding back. After the primary variant (0) changes, every other variant is paired with it again;
     one that is no longer another screen of it is folded into the primary and removed. (A capture that
     holds the main page AND a variant's section fits that variant best, so it becomes the VARIANT's base
     drawing: a section leaves its variant only when the main page grows until the section is no longer
     another screen of it.)

Backend and frontend (6.11.2):
  backend   variants[]: each a real node tree of the link, built from real captures.
  frontend  the primary variant's nodes (optional and rare ones flagged) + one NEXT PAGE per other
            variant, holding only the nodes the primary lacks and where they attach.

Picks (6.11.3, decision 1): a pick is stored once against a FRONTEND id, with a map {variant: node id}
that the folding fills in (every node keeps the frontend id of the node it paired with). The prove step
runs on every pick: a variant where the frontend id resolves to zero or several nodes is reported and left
out of the map; a pick no variant resolves is not saved.

Reading a live page (decision 2): read() decides the variant first (the same pairing and the same screen
rule). A page that fits no variant reads nothing and is logged; it never falls back to the closest.

Nothing here knows a portal, a class name or a wording. Deterministic: same captures in the same order
give the same bytes (no clock).

    python -m tools.SDISv2.engine.max_page fold FILE [FILE ...] [--reset] [--open]
    python -m tools.SDISv2.engine.max_page view FILE|LINK [--open]
    python -m tools.SDISv2.engine.max_page pick FILE|LINK FRONT_ID [--name NAME] [--drop]
    python -m tools.SDISv2.engine.max_page read FILE

FILE: a comp_*.json, capture_*.json or reads_*.jsonl (one comp page per link). Writes output/maxpage_<page slug>.json and .html. Neither holds a
client value (labels are template texts). read prints the values it found: those are client data.
"""

import argparse
import hashlib
import json
import logging
import sys
import webbrowser
from collections import defaultdict
from pathlib import Path

from . import paths as _paths
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
from . import client_diff as cd                                # noqa: E402  (sets SDIS_DATA_DIR)
from . import compare as C                                     # noqa: E402
from . import card_match                                       # noqa: E402
from . import comp_map                                         # noqa: E402
from . import render                                           # noqa: E402
from . import snapshot_diff as sd                              # noqa: E402
from .align import align, pair_moved, shape, wrapper_shape    # noqa: E402
from .keys import page_slug, path_of           # noqa: E402
from .labels import element_type               # noqa: E402

log = logging.getLogger("max_page")
OUT = _paths.data_dir()
VERSION = 1
SPLIT_SHARE, MIN_PAGE_TEXTS = sd.SPLIT_SHARE, sd.MIN_PAGE_TEXTS     # one rule with the comp page pages


def _all(e) -> bool:
    return True


def _live(e) -> bool:
    """Takes part in pairing: not from another moment of its capture's visit (away_from_fullest). A visit
    that showed two screens holds two of many things (two menus, two headers); the other screen's copy
    must not take the partner of this screen's. An away node is added, flagged, instead."""
    return not (e.get("node") or {}).get("away")


def text_hash(text: str) -> str:
    """A text as the maxPage keeps it: equal texts give equal hashes, the text itself is not stored."""
    return "h:" + hashlib.blake2b(text.encode("utf-8"), digest_size=6).hexdigest() if text else ""


def new_screen(texts_new: int, texts: int) -> bool:
    """snapshot_diff's page split rule: at least SPLIT_SHARE of the page's texts, and MIN_PAGE_TEXTS, are new."""
    return texts_new >= MIN_PAGE_TEXTS and texts_new >= SPLIT_SHARE * max(1, texts)


# ---------------------------------------------------------------- one capture, reduced

class Capture:
    """One client's page, reduced for folding: repeats collapsed to one card per match group, layers out.
    fl: flat entries in page order {key, text (hash), plain (memory only), parent, type, node{rect, ctype},
    vt, card, src}. Boxes are against the page's first node."""

    def __init__(self, rec: Dict[str, Any], label: str = "", sessions_are_clients: bool = False):
        side = cd.Side(rec, "C")
        self.side = side
        self.page = C.page_key(rec)
        self.label = label or str(rec.get("session") or "capture")
        # a page with no PAN / GSTIN is an UNKNOWN client ("?"): it never makes a text a label, since two
        # sessions of one client show the same values (unless the owner says its sessions are clients)
        sid = f"session {rec.get('session') or self.label}"
        self.client = C.masked(side.ids) if side.ids else (sid if sessions_are_clients else "?" + sid)
        self.weight = 1
        drop = set(self._layer_nodes(rec, side))
        self.cards: Dict[int, Dict[str, Any]] = {}       # kept card (original index) -> its repeat facts
        self.copies: Dict[int, List[int]] = {}           # kept card -> the members it stands for
        order = sorted(range(len(side.repeats)),
                       key=lambda r: (min(side.fl[m]["depth"] for m in side.repeats[r]["members"]), r))
        for r in order:
            rp = side.repeats[r]
            alive = [m for m in rp["members"] if m not in drop]
            if len(alive) < 2:
                continue
            ms = card_match.match_set(alive, side.pc["nodes"], side.pc["flat"])
            groups = ms["groups"]
            for gi, g in enumerate(groups):
                cs = g["cards"]
                if len(cs) < 2:          # a group of one card is no repeat: the node stays as it is
                    continue
                keep = max(cs, key=lambda c: (ms["cards"][c]["nodes"], -c))
                k = alive[keep]
                self.cards[k] = {"repeat": rp["kind"], "group": gi, "groups": len(groups), "copies": len(cs)}
                self.copies[k] = [alive[c] for c in cs if c != keep]
                for c in cs:
                    if c != keep:
                        drop.update(side.subtree(alive[c]))
        keep_idx = [i for i in range(len(side.fl)) if i not in drop and not self._under(i, drop)]
        self.new_of = {i: n for n, i in enumerate(keep_idx)}
        self.fl: List[Dict[str, Any]] = []
        ox, oy = side.origin
        away = away_from_fullest(side.fl, keep_idx)
        for i in keep_idx:
            e = side.fl[i]
            r = side.rect(i)
            p = e["parent"]
            self.fl.append({"key": path_of(e["key"]), "text": text_hash(e["text"]), "plain": e["text"],
                            "parent": self.new_of.get(p, -1) if p >= 0 else -1, "type": e["type"],
                            "node": {"rect": [r[0] - ox, r[1] - oy, r[2], r[3]] if r else None,
                                     "ctype": (e.get("node") or {}).get("ctype"),
                                     "away": i in away},
                            "vt": element_type(e) if e["text"] else "", "card": self.cards.get(i), "src": i})
        self.card_of: Dict[int, int] = {}                # new index -> its innermost kept card (original)
        for k in sorted(self.cards, key=lambda k: side.fl[k]["depth"]):
            for n in side.subtree(k):
                if n in self.new_of:
                    self.card_of[self.new_of[n]] = k
        self.texts = sum(1 for e in self.fl if e["text"])

    def _under(self, i: int, drop: set) -> bool:
        p = self.side.fl[i]["parent"]
        while p >= 0:
            if p in drop:
                return True
            p = self.side.fl[p]["parent"]
        return False

    @staticmethod
    def _layer_nodes(rec, side) -> List[int]:
        """Every node of the layers comp_map.find_layers finds (an open menu, a popup)."""
        try:
            nodes = render._norm(side.raw)
            render._decide(nodes, "all")
            view = [n for n in nodes if n["in_view"] and render._pos(n["rect"])]
            ox = min((n["rect"][0] for n in view), default=0)
            oy = min((n["rect"][1] for n in view), default=0)
            lh = render._line_h(nodes)
            els = render._elements(nodes, lh, ox, oy)
            lays = comp_map.find_layers(nodes, els, rec.get("nodes") or [], lh)
        except (KeyError, IndexError, TypeError, ValueError):
            return []
        out: List[int] = []
        for lay in lays:
            out.extend(side.subtree(lay["root"]))
        return out

    def copy_values(self, c: int) -> List[str]:
        """The texts of node c (new index) in every copy of the card it sits in, the kept card first.
        A copy's node is the one at the same path below the card (else the one unique node of that shape)."""
        k = self.card_of.get(c)
        if k is None:
            return [self.fl[c]["plain"]]
        s = self.side
        src = self.fl[c]["src"]
        base = path_of(s.fl[k]["key"])
        rel = path_of(s.fl[src]["key"])[len(base):]
        out = [self.fl[c]["plain"]]
        for m in self.copies.get(k, ()):
            mb = path_of(s.fl[m]["key"])
            sub = s.subtree(m)
            hit = [n for n in sub if path_of(s.fl[n]["key"])[len(mb):] == rel]
            if not hit:
                hit = [n for n in sub if cd.shape({"key": path_of(s.fl[n]["key"])[len(mb):]})
                       == cd.shape({"key": rel})]
            out.append(s.fl[hit[0]]["text"] if len(hit) == 1 else None)
        return out


# ---------------------------------------------------------------- pairing (serial + guarded rescue)

def _rect(e):
    r = (e.get("node") or {}).get("rect")
    return r if r and len(r) >= 4 and r[2] > 0 and r[3] > 0 else None


def away_from_fullest(fl: List[Dict[str, Any]], idx: List[int]) -> set:
    """The nodes of idx that were NOT on screen at the capture's fullest moment: the snapshot with the
    most of idx on screen (the earliest on a tie), from each comp node's "seen" runs [[first, last], ...]
    (comp_map's time). A visit that changed screen without a new page (a logout, a closed form) keeps both
    screens in one comp page; drawn together they lie on each other. The last snapshot is no answer: a
    visit often ends on a smaller screen. A capture without "seen" (an old comp page) has nothing away."""
    per: Dict[int, int] = defaultdict(int)
    for i in idx:
        for a, b in fl[i].get("seen") or []:
            for s in range(a, b + 1):
                per[s] += 1
    if not per:
        return set()
    best = max(per, key=lambda s: (per[s], -s))
    away = {i for i in idx if fl[i].get("seen") and not any(a <= best <= b for a, b in fl[i]["seen"])}
    # a container whose own run missed that moment while something inside it was on screen (its key
    # changed, say) is on the page: only what is away with everything under it counts as away
    for i in idx:
        if i in away:
            continue
        p, hops = fl[i].get("parent", -1), 0
        while p is not None and p >= 0 and hops < 512:
            away.discard(p)
            p, hops = fl[p].get("parent", -1), hops + 1
    return away


def _seen_as(node, e) -> None:
    """A node takes its box from capture entry e, and with it e's moment: it is "away" (not on screen
    at that capture's fullest moment, away_from_fullest) exactly when it was in that capture."""
    if (e.get("node") or {}).get("away"):
        node["away"] = True
    else:
        node.pop("away", None)


def _centre(r):
    return r[0] + r[2] / 2, r[1] + r[3] / 2


def _depths(fl) -> List[int]:
    d = []
    for e in fl:
        d.append(d[e["parent"]] + 1 if e["parent"] >= 0 else 0)
    return d


WRAP_HOPS = 3     # at most this many unpaired one-child containers are seen through (_wrapper_parent)


def _wrapper_parent(fl, k: int, paired, nkids) -> int:
    """k's parent seen through WRAPPERS: an ancestor that is not paired and holds only one child is skipped
    (at most WRAP_HOPS). One client's page wraps a part in one more container than another's; with it seen
    through, the part's own containers still find their partners. -1 = the page root."""
    p, hops = fl[k]["parent"], 0
    while p >= 0 and p not in paired and nkids.get(p, 0) == 1 and hops < WRAP_HOPS:
        p, hops = fl[p]["parent"], hops + 1
    return p


def _nkids(fl) -> Dict[int, int]:
    n: Dict[int, int] = defaultdict(int)
    for e in fl:
        n[e["parent"]] += 1
    return n


def pair(fl, fp) -> Dict[int, int]:
    """{index in fl: index in fp}. Serial as shipped (align + pair_moved), then the leftovers level by level
    (parents first): a leftover pairs only with a leftover of the SAME shape whose parent is the partner of
    its own parent (both page roots counts), closest offset from the nearest paired node first. The shape is
    align.wrapper_shape and the depth is free, so the part under one extra wrapper still pairs (its parent
    having paired first)."""
    pairs = pair_moved(fl, fp, align(fl, fp, _live), _live)
    anchors = [(_centre(_rect(fl[i])), _centre(_rect(fp[j]))) for i, j in pairs.items() if _rect(fl[i]) and _rect(fp[j])]
    da = _depths(fl)
    rank_a, rank_b = _sibling_rank(fl), _sibling_rank(fp)
    nka, nkb = _nkids(fl), _nkids(fp)
    for depth in range(max(da, default=-1) + 1):
        used = set(pairs.values())
        by_b: Dict[Tuple[str, int], List[int]] = defaultdict(list)
        for j, e in enumerate(fp):
            if j not in used and _live(e):
                by_b[(wrapper_shape(e), _wrapper_parent(fp, j, used, nkb))].append(j)
        cands = []
        for i, e in enumerate(fl):
            if i in pairs or da[i] != depth or not _live(e):
                continue
            wp = _wrapper_parent(fl, i, pairs, nka)
            pp = pairs.get(wp) if wp >= 0 else -1
            if pp is None:
                continue
            js = by_b.get((wrapper_shape(e), pp))
            if not js:
                continue
            ra = _rect(e)
            want = None
            if ra and anchors:
                c = _centre(ra)
                pa, pb = min(anchors, key=lambda ab: (abs(ab[0][0] - c[0]) + abs(ab[0][1] - c[1]), ab))
                want = (pb[0] + c[0] - pa[0], pb[1] + c[1] - pa[1])
            for j in js:
                rb = _rect(fp[j])
                if want and rb:
                    cb = _centre(rb)
                    cost = abs(want[0] - cb[0]) + abs(want[1] - cb[1]) + abs(ra[2] - rb[2]) + abs(ra[3] - rb[3])
                else:
                    cost = 1e6 + abs(rank_a[i] - rank_b[j])
                cands.append((cost, i, j))
        cands.sort()
        taken = set()
        for _, i, j in cands:
            if i not in pairs and j not in taken:
                pairs[i] = j
                taken.add(j)
    return _tree_consistent(fl, fp, pairs, nka, nkb)


def _tree_consistent(fl, fp, pairs: Dict[int, int], nka=None, nkb=None) -> Dict[int, int]:
    """Keep a pair only when the two parents are partners too (page roots with page roots), top down. A
    node serial paired under an unpaired parent would sit in two places of the maxPage. Parents are seen
    through unpaired one-child wrappers (_wrapper_parent)."""
    nka = nka if nka is not None else _nkids(fl)
    nkb = nkb if nkb is not None else _nkids(fp)
    out: Dict[int, int] = {}
    taken: set = set()
    da = _depths(fl)
    for i in sorted(pairs, key=lambda i: (da[i], i)):
        j = pairs[i]
        pi, pj = _wrapper_parent(fl, i, out, nka), _wrapper_parent(fp, j, taken, nkb)
        if (pi < 0 and pj < 0) or (pi >= 0 and out.get(pi) == pj):
            out[i] = j
            taken.add(j)
    return out


def _sibling_rank(fl) -> List[int]:
    seen: Dict[int, int] = defaultdict(int)
    out = []
    for e in fl:
        out.append(seen[e["parent"]])
        seen[e["parent"]] += 1
    return out


def _kids(fl) -> Dict[int, List[int]]:
    k: Dict[int, List[int]] = defaultdict(list)
    for i, e in enumerate(fl):
        k[e["parent"]].append(i)
    return k


def _subtree(fl, i) -> List[int]:
    """i and everything under it: a contiguous run in page order."""
    out = [i]
    inside = {i}
    for j in range(i + 1, len(fl)):
        if fl[j]["parent"] in inside:
            out.append(j)
            inside.add(j)
        else:
            break
    return out


def plan(fv, fc) -> Dict[str, Any]:
    """Pair variant flat fv with capture flat fc and sort what did not pair (6.11.1 step 4)."""
    pr = pair(fv, fc)
    back = {j: i for i, j in pr.items()}
    kids = _kids(fc)
    blocks = []
    for k, e in enumerate(fc):
        if k in back or (e["parent"] >= 0 and e["parent"] not in back):
            continue                                   # paired, or inside an unpaired block
        sibs = kids[e["parent"]]
        prev = next((s for s in reversed(sibs[:sibs.index(k)]) if s in back), None)
        nxt = next((s for s in sibs[sibs.index(k) + 1:] if s in back), None)
        whole = _subtree(fc, k)
        inside, sub = {k}, [k]
        for n in whole[1:]:                            # not what paired under it (seen through a wrapper)
            if n not in back and fc[n]["parent"] in inside:
                inside.add(n)
                sub.append(n)
        if len(sub) < len(whole) and not any(fc[n]["text"] for n in sub):
            continue                                   # a bare wrapper around paired nodes: nothing new
        blocks.append({"k": k, "nodes": sub, "texts": sum(1 for n in sub if fc[n]["text"]),
                       "prev": prev, "next": nxt, "anchored": prev is not None or nxt is not None})
    texts = sum(1 for e in fc if e["text"])
    for b in blocks:     # a NEW SECTION: nothing paired beside it, or by itself another screen's worth
        b["section"] = not b["anchored"] or new_screen(b["texts"], texts)
    new = sum(b["texts"] for b in blocks if b["section"])
    return {"pair": pr, "back": back, "blocks": blocks, "new_texts": new, "texts": texts,
            "missing": [i for i in range(len(fv)) if i not in pr],
            "screen": new_screen(new, texts)}


# ---------------------------------------------------------------- the maxPage record

def empty(page: str) -> Dict[str, Any]:
    return {"version": VERSION, "page": page, "next_node": 0, "next_front": 0, "next_variant": 0,
            "captures": [], "variants": [], "picks": []}


def path_for(page: str, folder: Path = None) -> Path:
    return (folder or OUT) / f"maxpage_{page_slug(page)}.json"


def load(page: str, folder: Path = None) -> Dict[str, Any]:
    p = path_for(page, folder)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return empty(page)


def save(mp: Dict[str, Any], folder: Path = None) -> Path:
    p = path_for(mp["page"], folder)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(mp, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    return p


def _nid(mp) -> str:
    mp["next_node"] += 1
    return f"n{mp['next_node']}"


def _fid(mp) -> str:
    mp["next_front"] += 1
    return f"f{mp['next_front']}"


def boxes(v: Dict[str, Any]) -> Dict[str, Optional[List[float]]]:
    """Every node's box against the page: a base node's own box, an inserted node's anchor box + offset."""
    by = {n["id"]: n for n in v["nodes"]}
    out: Dict[str, Optional[List[float]]] = {}

    def get(nid, guard=0):
        if nid in out:
            return out[nid]
        n = by.get(nid)
        if n is None or guard > 64:
            return None
        if n.get("box"):
            out[nid] = list(n["box"])
        elif n.get("at"):
            a = n["at"]
            ab = get(a["anchor"], guard + 1)
            out[nid] = [ab[0] + a["dx"], ab[1] + a["dy"], a["w"], a["h"]] if ab else None
        else:
            out[nid] = None
        return out[nid]
    for n in v["nodes"]:
        get(n["id"])
    return out


def flat(v: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A variant as align wants it (texts are hashes on both sides)."""
    idx = {n["id"]: k for k, n in enumerate(v["nodes"])}
    bx = boxes(v)
    return [{"key": n["path"], "text": n["h"], "parent": idx.get(n["parent"], -1), "type": n["type"],
             "node": {"rect": bx.get(n["id"]), "ctype": n.get("ctype"), "away": bool(n.get("away"))}, "meta": n}
            for n in v["nodes"]]


def _node(mp, e, client: str, front: str, how: str) -> Dict[str, Any]:
    """A stored node from a capture entry (or a variant node being folded back: e["meta"])."""
    m = e.get("meta")
    if m:
        n = {k: (list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v)) for k, v in m.items()}
        n.update(id=_nid(mp), front=m["front"] or front)
        n.pop("box", None)
        n.pop("at", None)
        n["how"] = how if m.get("how") == "base" else m["how"]      # a variant's own node folded back is an extra
        return n
    return {"id": _nid(mp), "front": front, "path": e["key"], "parent": "", "type": e["type"],
            "ctype": e["node"].get("ctype"), "h": e["text"], "vt": e.get("vt", ""), "label": "",
            "seen": 1, "clients": [client], "how": how, "card": e.get("card")}


def _promote(n, e, client: str) -> None:
    """A paired node: seen once more; a text that another client shows the same is a template label."""
    m = e.get("meta")
    n["seen"] += m["seen"] if m else 1
    others = set(m["clients"]) if m else {client}
    if n["h"] and n["h"] == e["text"] and not n["label"]:
        plain = m["label"] if m else e.get("plain", "")
        known = {c for c in n["clients"] if not c.startswith("?")}
        new = {c for c in others if not c.startswith("?")} - known
        if plain and known and new and any(ch.isalpha() for ch in plain):
            n["label"] = plain
    if m and m.get("label") and not n["label"]:
        n["label"] = m["label"]
    n["clients"] = sorted(set(n["clients"]) | others)
    if not n.get("vt") and e.get("vt"):
        n["vt"] = e["vt"]
    if e.get("card") and not n.get("card"):
        n["card"] = e["card"]
    elif e.get("card") and n.get("card"):
        n["card"]["copies"] = max(n["card"]["copies"], e["card"]["copies"])
        n["card"]["groups"] = max(n["card"]["groups"], e["card"]["groups"])


def apply(mp, v: Dict[str, Any], cap: Dict[str, Any], pl: Dict[str, Any]) -> Dict[str, int]:
    """Fold capture cap (fl, client, label, weight) into variant v by plan pl. Counts only."""
    fv, fc = flat(v), cap["fl"]
    nodes = v["nodes"]
    base = not pl["missing"]
    for i, j in pl["pair"].items():
        _promote(nodes[i], fc[j], cap["client"])
        if base and _rect(fc[j]):
            nodes[i]["box"] = list(_rect(fc[j]))
            nodes[i].pop("at", None)
            _seen_as(nodes[i], fc[j])
    v["of"] += cap["weight"]
    v["captures"] = sorted(set(v["captures"]) | set(cap["labels"]))
    if base:
        v["base"] = cap["labels"][0]
    vid = {i: nodes[i]["id"] for i in range(len(fv))}
    added = {"inline": 0, "loose": 0}
    new_id: Dict[int, str] = {}
    for b in pl["blocks"]:
        k = b["k"]
        how = "inline" if b["anchored"] else "loose"
        root_p = fc[k]["parent"]
        parent_id = vid[pl["back"][root_p]] if root_p >= 0 else ""
        if b["prev"] is not None:
            anchor_c, anchor_v = b["prev"], vid[pl["back"][b["prev"]]]
        elif b["next"] is not None:
            anchor_c, anchor_v = b["next"], vid[pl["back"][b["next"]]]
        else:
            anchor_c, anchor_v = root_p, parent_id
        made = []
        for n in b["nodes"]:
            e = fc[n]
            node = _node(mp, e, cap["client"], "" if e.get("meta") else _fid(mp), how)
            if not node["front"]:
                node["front"] = _fid(mp)
            node["parent"] = parent_id if n == k else new_id[e["parent"]]
            new_id[n] = node["id"]
            r = _rect(e)
            ar = _rect(fc[anchor_c]) if anchor_c is not None and anchor_c >= 0 else None
            if base and r:
                node["box"] = list(r)
            elif r and ar and anchor_v:
                node["at"] = {"anchor": anchor_v, "dx": r[0] - ar[0], "dy": r[1] - ar[1], "w": r[2], "h": r[3]}
            elif r:                                    # nothing to hang it on: the capture's own box
                node["box"] = list(r)
            if r:
                _seen_as(node, e)
            made.append(node)
        added[how] += len(made)
        # where the block goes: after the previous paired sibling's subtree, else before the next one,
        # else at the end of its parent's subtree (or the page)
        ids = [n["id"] for n in nodes]
        if b["prev"] is not None:
            at = ids.index(anchor_v)
            at = at + len(_subtree(flat(v), at))
        elif b["next"] is not None:
            at = ids.index(anchor_v)
        elif parent_id:
            at = ids.index(parent_id)
            at = at + len(_subtree(flat(v), at))
        else:
            at = len(nodes)
        nodes[at:at] = made
    return {"paired": len(pl["pair"]), "optional now": sum(1 for n in nodes if n["seen"] < v["of"]),
            "inline": added["inline"], "loose": added["loose"], "base": int(base)}


def _new_variant(mp, cap: Dict[str, Any], pl: Optional[Dict[str, Any]], frm: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """A backend variant built from one capture whole. Nodes paired with frm keep frm's frontend ids."""
    mp["next_variant"] += 1
    fc = cap["fl"]
    fr_of: Dict[int, str] = {}
    if pl and frm:
        for i, j in pl["pair"].items():
            fr_of[j] = frm["nodes"][i]["front"]
    made, new_id = [], {}
    for n, e in enumerate(fc):
        node = _node(mp, e, cap["client"], fr_of.get(n) or (e["meta"]["front"] if e.get("meta") else _fid(mp)), "base")
        node["how"] = "base"
        node["parent"] = new_id[e["parent"]] if e["parent"] >= 0 else ""
        if _rect(e):
            node["box"] = list(_rect(e))
            _seen_as(node, e)
        new_id[n] = node["id"]
        made.append(node)
    attach = []
    if pl and frm:
        for b in pl["blocks"]:
            if not b["section"]:
                continue
            p = fc[b["k"]]["parent"]
            attach.append({"root": new_id[b["k"]], "texts": b["texts"],
                           "under": frm["nodes"][pl["back"][p]]["front"] if p >= 0 else ""})
    v = {"id": mp["next_variant"] - 1, "of": cap["weight"], "base": cap["labels"][0], "captures": sorted(cap["labels"]),
         "from": frm["id"] if frm else None, "nodes": made, "attach": attach}
    mp["variants"].append(v)
    return v


def _as_cap(c: Capture) -> Dict[str, Any]:
    return {"fl": c.fl, "client": c.client, "labels": [c.label], "weight": 1, "texts": c.texts}


def _variant_as_cap(v: Dict[str, Any]) -> Dict[str, Any]:
    fl = flat(v)
    return {"fl": fl, "client": "", "labels": list(v["captures"]), "weight": v["of"],
            "texts": sum(1 for e in fl if e["text"])}


def choose(mp, fl) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """(the variant fl fits best, its plan): not another screen, fewest new-section texts, most pairs, lowest id."""
    best = None
    for v in mp["variants"]:
        pl = plan(flat(v), fl)
        key = (pl["screen"], pl["new_texts"], -len(pl["pair"]), v["id"])
        if best is None or key < best[0]:
            best = (key, v, pl)
    return (best[1], best[2]) if best else (None, None)


def fold(mp, c: Capture) -> Dict[str, Any]:
    """Fold one capture into the maxPage. Returns what happened (counts and ids only)."""
    if c.label in mp["captures"]:
        return {"capture": c.label, "skipped": "already folded"}
    mp["captures"].append(c.label)
    cap = _as_cap(c)
    v, pl = choose(mp, c.fl)
    if v is None:
        nv = _new_variant(mp, cap, None, None)
        out = {"capture": c.label, "variant": nv["id"], "new variant": True, "nodes": len(nv["nodes"])}
    elif pl["screen"]:
        nv = _new_variant(mp, cap, pl, v)
        out = {"capture": c.label, "variant": nv["id"], "new variant": True, "from": v["id"],
               "new-section texts": pl["new_texts"], "nodes": len(nv["nodes"])}
    else:
        out = {"capture": c.label, "variant": v["id"], "new variant": False, **apply(mp, v, cap, pl)}
        if v["id"] == 0:
            out["folded back"] = fold_back(mp)
    remap(mp)
    return out


def fold_back(mp) -> List[int]:
    """Every variant other than the primary that is no longer another screen of it is folded into it."""
    gone = []
    changed = True
    while changed and len(mp["variants"]) > 1:
        changed = False
        prim = mp["variants"][0]
        for v in mp["variants"][1:]:
            cap = _variant_as_cap(v)
            pl = plan(flat(prim), cap["fl"])
            if not pl["screen"]:
                apply(mp, prim, cap, pl)
                mp["variants"].remove(v)
                gone.append(v["id"])
                changed = True
                break
    return gone


# ---------------------------------------------------------------- frontend, picks, reading

def frontend(mp) -> Dict[str, Any]:
    """The page the user picks from: the primary variant + one next page per other variant."""
    if not mp["variants"]:
        return {"main": None, "next": []}
    prim = mp["variants"][0]

    def view(v, only=None):
        bx = boxes(v)
        kids = defaultdict(int)
        for n in v["nodes"]:
            kids[n["parent"]] += 1
        out = []
        for n in v["nodes"]:
            if only is not None and n["front"] not in only:
                continue
            out.append({"front": n["front"], "id": n["id"], "path": n["path"], "type": n["type"], "vt": n.get("vt", ""),
                        "label": n.get("label", ""), "text": bool(n["h"]), "leaf": not kids[n["id"]],
                        "box": bx.get(n["id"]), "seen": n["seen"], "of": v["of"], "optional": n["seen"] < v["of"],
                        "how": n["how"], "card": n.get("card"), "clients": len(n["clients"])})
        return out
    have = {n["front"] for n in prim["nodes"]}
    nxt = []
    for v in mp["variants"][1:]:
        only = {n["front"] for n in v["nodes"] if n["front"] not in have}
        nxt.append({"variant": v["id"], "of": v["of"], "attach": v.get("attach", []), "nodes": view(v, only),
                    "all": view(v)})
    return {"main": {"variant": 0, "of": prim["of"], "base": prim["base"], "nodes": view(prim)}, "next": nxt}


def prove(mp, front: str) -> Tuple[Dict[str, str], Dict[str, str]]:
    """({variant: node id} where front resolves to exactly one node, {variant: why not} elsewhere)."""
    got, bad = {}, {}
    for v in mp["variants"]:
        hits = [n["id"] for n in v["nodes"] if n["front"] == front]
        if len(hits) == 1:
            got[str(v["id"])] = hits[0]
        else:
            bad[str(v["id"])] = "absent" if not hits else f"{len(hits)} nodes"
    return got, bad


def pick(mp, front: str, name: str = "") -> Dict[str, Any]:
    """Store a pick against a frontend id, its map proved over every variant. Not saved when no variant
    resolves it."""
    got, bad = prove(mp, front)
    if not got:
        return {"saved": False, "front": front, "why": "no variant holds it", "report": bad}
    mp["picks"] = [p for p in mp["picks"] if p["front"] != front]
    mp["picks"].append({"front": front, "name": name or front, "map": got, "report": bad})
    mp["picks"].sort(key=lambda p: p["front"])
    return {"saved": True, "front": front, "map": got, "report": bad}


def unpick(mp, front: str) -> None:
    mp["picks"] = [p for p in mp["picks"] if p["front"] != front]


def remap(mp) -> None:
    """Re-prove every pick after the variants changed (a fold, a fold back)."""
    for p in mp["picks"]:
        p["map"], p["report"] = prove(mp, p["front"])


def read(mp, c: Capture) -> Dict[str, Any]:
    """The capture worker's read of a live page: decide the variant first; a page that fits none reads
    nothing (logged). Values are client data: returned, never stored here."""
    v, pl = choose(mp, c.fl)
    if v is None or pl["screen"]:
        why = "no maxPage yet" if v is None else (f"fits no variant: {pl['new_texts']} new-section texts "
                                                  f"of {pl['texts']} (best: variant {v['id']})")
        log.warning("max_page read %s: %s - nothing captured", mp["page"], why)
        return {"variant": None, "why": why, "fields": {}}
    idx = {n["id"]: i for i, n in enumerate(v["nodes"])}
    fields, absent = {}, []
    for p in mp["picks"]:
        nid = p["map"].get(str(v["id"]))
        j = pl["pair"].get(idx[nid]) if nid in idx else None
        if j is None:
            absent.append(p["name"])
            continue
        vals = c.copy_values(j)
        fields[p["name"]] = vals[0] if len(vals) == 1 else vals
    return {"variant": v["id"], "why": "", "fields": fields, "absent": absent}


# ---------------------------------------------------------------- the page

def build_html(mp) -> str:
    data = {"page": mp["page"], "captures": len(mp["captures"]), "variants": len(mp["variants"]),
            "front": frontend(mp), "picks": mp["picks"]}
    blob = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).replace("</", "<\\/")
    return TEMPLATE.replace("/*DATA*/null", blob)


def html_path(page: str, folder: Path = None) -> Path:
    return (folder or OUT) / f"maxpage_{page_slug(page)}.html"


def _load_files(p: Path) -> List[Dict[str, Any]]:
    """The comp pages of a file: a comp_ / capture_ json is one; a reads_*.jsonl gives one per link."""
    if p.suffix == ".jsonl":
        from .changelog import reads_of_file
        return [c["rec"] for c in sd.comps_from_reads(reads_of_file(p), p.stem)]
    return [cd.load(p)]


def _load_file(p: Path) -> Dict[str, Any]:
    return _load_files(p)[0]


def _mp_for(arg: str) -> Dict[str, Any]:
    p = Path(arg)
    page = C.page_key(_load_file(p)) if p.exists() else arg
    return load(page)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="maxPage: one picker page per page link (progress.md 6.11).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fold", help="fold captures into their link's maxPage")
    f.add_argument("files", nargs="+")
    f.add_argument("--reset", action="store_true", help="start the link's maxPage again")
    f.add_argument("--sessions-are-clients", action="store_true",
                   help="pages with no PAN / GSTIN: count each session as its own client (texts two sessions "
                        "share become labels - only when you know the sessions are different clients)")
    f.add_argument("--open", action="store_true")
    v = sub.add_parser("view", help="write the maxPage page")
    v.add_argument("target", help="a capture / comp file of the link, or the link")
    v.add_argument("--open", action="store_true")
    pk = sub.add_parser("pick", help="pick (or --drop) a frontend node")
    pk.add_argument("target")
    pk.add_argument("front")
    pk.add_argument("--name", default="")
    pk.add_argument("--drop", action="store_true")
    rd = sub.add_parser("read", help="read a page the way the capture worker would")
    rd.add_argument("file")
    a = ap.parse_args(argv)

    if a.cmd == "fold":
        mps: Dict[str, Dict[str, Any]] = {}
        for name in a.files:
            p = Path(name)
            if not p.exists():
                print(f"No such file: {p}")
                return 1
            for rec in _load_files(p):
                page = C.page_key(rec)
                if page not in mps:
                    mps[page] = empty(page) if a.reset else load(page)
                c = Capture(rec, f"{rec.get('session') or p.stem}", a.sessions_are_clients)
                r = fold(mps[page], c)
                print(f"{p.name} [{page}]: " + ", ".join(f"{k} {v}" for k, v in r.items() if k != "capture"))
        for page, mp in mps.items():
            _write(mp, a.open)
        return 0
    if a.cmd == "view":
        mp = _mp_for(a.target)
        _write(mp, a.open)
        return 0
    if a.cmd == "pick":
        mp = _mp_for(a.target)
        if a.drop:
            unpick(mp, a.front)
            print(f"dropped {a.front}")
        else:
            r = pick(mp, a.front, a.name)
            print(("saved " if r["saved"] else "NOT saved ") + f"{a.front}: map {r.get('map', {})}"
                  + (f", report {r['report']}" if r["report"] else ""))
        _write(mp, False)
        return 0
    if a.cmd == "read":
        rec = _load_file(Path(a.file))
        mp = load(C.page_key(rec))
        r = read(mp, Capture(rec))
        if r["variant"] is None:
            print(f"nothing captured: {r['why']}")
            return 2
        print(f"variant {r['variant']}: {len(r['fields'])} field(s) read, absent: {r['absent'] or 'none'}")
        for k, val in r["fields"].items():
            print(f"  {k}: {val}")
        return 0
    return 1


def _write(mp, open_it: bool) -> None:
    p = save(mp)
    h = html_path(mp["page"])
    h.write_text(build_html(mp), encoding="utf-8", newline="\n")
    fr = frontend(mp)
    main_n = len(fr["main"]["nodes"]) if fr["main"] else 0
    print(f"{mp['page']}: {len(mp['captures'])} capture(s), {len(mp['variants'])} variant(s), "
          f"{main_n} frontend nodes, {sum(len(x['nodes']) for x in fr['next'])} on next pages, {len(mp['picks'])} pick(s)")
    print(f"-> {p}\n-> {h}")
    if open_it:
        webbrowser.open(h.resolve().as_uri())


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>maxPage</title>
<style>
  :root { --bg:#f4f4f6; --ink:#1d1d1f; --muted:#6e6e73; --line:#c9c9ce; --card:#fff;
          --opt:#868e96; --inl:#e8590c; --loose:#7048e8; --rep:#2b8a3e; --pick:#1971c2; }
  @media (prefers-color-scheme: dark) { :root { --bg:#1c1c1e; --ink:#e5e5ea; --muted:#98989d; --line:#48484a; --card:#2c2c2e; } }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font:13px/1.45 system-ui, "Segoe UI", sans-serif; }
  header { padding:10px 16px; border-bottom:1px solid var(--line); }
  h1 { font-size:16px; margin:0 0 4px; } h2 { font-size:14px; margin:18px 0 6px; }
  .meta { color:var(--muted); overflow-wrap:anywhere; }
  main { padding:8px 16px 40px; display:flex; gap:16px; align-items:flex-start; }
  #pages { flex:1 1 auto; min-width:0; }
  aside { flex:0 0 300px; position:sticky; top:8px; background:var(--card); border:1px solid var(--line); border-radius:6px; padding:8px 10px; }
  .map { position:relative; background:#fff; box-shadow:0 1px 4px rgba(0,0,0,.15); overflow:hidden; margin-bottom:6px; }
  .map div { position:absolute; cursor:pointer; overflow:hidden; white-space:nowrap; font-size:10px; color:#333; }
  .map .leaf { background:#e3e3e8; border-radius:1px; padding:0 2px; }
  .map .leaf.lbl { background:#d0ebff; }
  .map .box { border:1px solid #dee2e6; background:transparent; }
  .map .opt { outline:1px dashed var(--opt); }
  .map .inline { background:rgba(232,89,12,.25); outline:1px solid var(--inl); }
  .map .loose { background:rgba(112,72,232,.25); outline:1px solid var(--loose); }
  .map .rep { border:2px solid var(--rep); }
  .map .picked { outline:2px solid var(--pick); z-index:3; }
  .map .on { box-shadow:0 0 0 3px #f59f00; z-index:4; }
  .map .faded { opacity:.25; }
  .legend span { margin-right:14px; } .legend i { display:inline-block; width:12px; height:12px; vertical-align:-2px; margin-right:4px; }
  table { border-collapse:collapse; } td { border:1px solid var(--line); padding:2px 5px; vertical-align:top; }
  code { font:11px ui-monospace, Consolas, monospace; overflow-wrap:anywhere; }
</style>
</head>
<body>
<header>
  <h1>maxPage - the picker page of one link</h1>
  <div class="meta" id="meta"></div>
  <div class="legend" style="margin-top:6px">
    <span><i style="outline:1px dashed var(--opt)"></i>optional (not on every capture)</span>
    <span><i style="background:rgba(232,89,12,.4)"></i>inline extra (some clients only)</span>
    <span><i style="background:rgba(112,72,232,.4)"></i>loose extra (placed by its parent only)</span>
    <span><i style="border:2px solid var(--rep)"></i>generalized card (stands for n copies)</span>
    <span><i style="outline:2px solid var(--pick)"></i>picked</span>
  </div>
</header>
<main><div id="pages"></div><aside id="info">Click a node.</aside></main>
<script>
const D = /*DATA*/null;
const mk = (t, c, x) => { const e = document.createElement(t); if (c) e.className = c; if (x != null) e.textContent = x; return e; };
const $ = id => document.getElementById(id);
$('meta').textContent = 'Page: ' + D.page + '  |  ' + D.captures + ' capture(s) folded, ' + D.variants + ' backend variant(s), ' + D.picks.length + ' pick(s). Structure only: labels are texts two clients show the same; no client values.';
const picked = new Set(D.picks.map(p => p.front));
const els = {};
function draw(title, nodes, ghost) {
  const host = $('pages');
  host.append(mk('h2', null, title));
  const all = (ghost || []).concat(nodes).filter(n => n.box);
  if (!all.length) { host.append(mk('div', 'meta', 'no boxes')); return; }
  const ox = Math.min(...all.map(n => n.box[0])), oy = Math.min(...all.map(n => n.box[1]));
  const W = Math.max(...all.map(n => n.box[0] + n.box[2])) - ox, H = Math.max(...all.map(n => n.box[1] + n.box[3])) - oy;
  const sc = Math.min(1, (host.clientWidth || 900) / Math.max(1, W));
  const map = mk('div', 'map'); map.style.width = W * sc + 'px'; map.style.height = H * sc + 'px';
  const put = (n, faded) => {
    if (!n.box || (!n.leaf && !n.card)) return;
    let cls = n.leaf ? 'leaf' + (n.label ? ' lbl' : '') : 'box';
    if (n.card) cls += ' rep';
    if (!faded) { if (n.optional) cls += ' opt'; if (n.how === 'inline') cls += ' inline'; if (n.how === 'loose') cls += ' loose'; if (picked.has(n.front)) cls += ' picked'; }
    else cls += ' faded';
    const d = mk('div', cls, n.leaf ? (n.label || (n.text ? '[' + (n.vt || 'text') + ']' : n.type)) : '');
    Object.assign(d.style, { left: (n.box[0] - ox) * sc + 'px', top: (n.box[1] - oy) * sc + 'px',
      width: Math.max(2, n.box[2] * sc) + 'px', height: Math.max(2, n.box[3] * sc) + 'px' });
    if (!faded) { d.onclick = e => { e.stopPropagation(); show(n); }; (els[n.front] = els[n.front] || []).push(d); }
    map.append(d);
  };
  (ghost || []).forEach(n => put(n, true));
  nodes.filter(n => !n.leaf).forEach(n => put(n, false));
  nodes.filter(n => n.leaf).forEach(n => put(n, false));
  host.append(map);
}
function show(n) {
  document.querySelectorAll('.on').forEach(e => e.classList.remove('on'));
  (els[n.front] || []).forEach(e => e.classList.add('on'));
  const box = $('info'); box.innerHTML = '';
  box.append(mk('div', null, (n.label ? '"' + n.label + '"' : n.type + (n.text ? ' (' + (n.vt || 'text') + ' value)' : ''))));
  const t = mk('table');
  const row = (k, v) => { const r = t.insertRow(); r.append(mk('td', null, k), mk('td', null, v)); };
  row('frontend id', n.front); row('node', n.id); row('element', n.type);
  row('seen', n.seen + ' of ' + n.of + ' capture(s)' + (n.optional ? ' - optional' : ''));
  row('clients', n.clients); row('placed', n.how);
  if (n.card) row('card', n.card.repeat + ', group ' + (n.card.group + 1) + ' of ' + n.card.groups + ', stands for ' + n.card.copies);
  box.append(t);
  const p = D.picks.find(p => p.front === n.front);
  box.append(mk('div', 'meta', p ? 'Picked as "' + p.name + '": ' + Object.entries(p.map).map(([v, id]) => 'variant ' + v + ' -> ' + id).join(', ') : 'Not picked.'));
  const c = mk('code'); c.textContent = 'max_page.py pick "' + D.page + '" ' + n.front + ' --name NAME'; box.append(mk('div', 'meta', 'Pick it:'), c);
  const pth = mk('code'); pth.textContent = n.path; box.append(mk('div', 'meta', 'Path:'), pth);
}
if (D.front.main) {
  draw('Main page (variant 0, ' + D.front.main.of + ' capture(s), base: ' + D.front.main.base + ')', D.front.main.nodes);
  D.front.next.forEach((x, i) => draw('Next page ' + (i + 2) + ' (variant ' + x.variant + ', ' + x.of + ' capture(s)): ' + x.nodes.length + ' node(s) the main page lacks', x.nodes, x.all));
} else $('pages').append(mk('div', 'meta', 'Nothing folded yet.'));
</script>
</body>
</html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
