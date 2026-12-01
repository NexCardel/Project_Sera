"""
tools/pre_dev/class_diff/shape_map.py - PRE-DEV: a page's container shapes as a map, and the patterns they imply
==============================================================================================================
Builds on render.py --outline: every container (a node with children and a box in the view) has a
shape (its key without the [n] counters: types, ids, classes) and a loose shape (types only). This tool
groups the containers of one page by shape and reads the groups the way a person reads the outline view:

  record set   found from the boxes, not from types, ids or classes: 2+ containers of 2+ texts that line up
               (one column: same left edge and width; one row: same top and height; a grid links both
               ways; the size along the line is free, so a card with one more line still belongs) and
               whose contents match (card_match.structural_score >= MATCH_MIN). Two page bands of one
               width do not match inside and are no set. A set inside another set's members is a part of
               those records (top level only); a set of cards that leaves one card out loses to the part
               found in every card. The members may be of several strict shapes (a class that differs).
  layout       column (same left edge), row (same top), grid (both repeat), scattered; the gaps between
               neighbours and the spread of the sizes.
  lift         when the instances' ancestors one level or more up are still one per instance, disjoint and
               of one loose shape, the record is probably that ancestor (the tile around the part found).
  parts        repeated shapes inside the members: 1 per member = a part of the record (a block, a
               stepper), k per member = a nested list (3 steps per card), varying = optional or a list.
  loose merge  instances of 2+ strict shapes that share one loose shape, lie disjoint and line up: the
               same record with a class that differs (an active tile, a highlighted row).
  card match   card_match.py compares the members of each record set node by node, in layers (node kinds,
               then nodes against their neighbours), gives each pair and each card a match percentage,
               and reads the structure the cards share (slots, labels, values, extras).
  group        the HTML's "Group structure" tab draws one generalized card per match group
  structure    (card_match.group_structure): each slot at the median box of its copies, coloured by role,
               dashed when not in every card, extras in orange, with each card of the group beside it.
               Hovering a slot lights it in every card. Kinds and boxes only, no page text.
  diff         the HTML's "Diff" tab (card_tiers.py): each set's cards in variants - exact (the main
               variant), slight (score >= card_tiers.SLIGHT_MIN), off (filtered out) - with every change
               against the main card listed and drawn. Kinds, paths and boxes only, no page text.

Nothing here knows a portal, a class name or a wording. Deterministic: the same input gives the same
bytes. The console gets counts, sizes and the last two steps of each shape (template class names) - no
page text. The HTML map draws text boxes as grey bars, never their text.

Usage:
    python tools/pre_dev/class_diff/shape_map.py FILE [--snapshot N] [--doc N] [--no-match]
                                                 [--match-min PCT] [--group-min PCT] [--open]
--match-min: how much two lined-up boxes must match inside to be one record set (default MATCH_MIN).
--group-min: how much two cards of a set must match to be linked into one match group (default
             card_match.GROUP_MIN). Links chain: 0-2 and 2-5 linked puts 0, 2 and 5 in one group.
FILE: a comp page, a key_probe capture or read (.json), or a record file (.jsonl, with --record N).
Writes output/shape_map_<file>.html.
"""

import argparse
import json
import sys
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import card_match  # noqa: E402
import render  # noqa: E402

TOL = 4                 # pixels: two edges this close are the same line (render boxes are whole pixels)
MIN_TEXTS = 2           # a record holds at least this many drawn texts
MATCH_MIN = 50.0        # PROVISIONAL: two lined-up boxes are the same record when their leaves match this much
                        # (card_match.structural_score, percent). Keeps two page bands of one width (a header
                        # strip and a footer strip) from being a record set.


def page_containers(raw: List[Dict[str, Any]], comp_view: str = "present") -> Dict[str, Any]:
    """The outline view's data for one doc: containers (render._outline_els), drawn texts, and for each
    container its nearest container ancestor."""
    nodes = render._norm(raw)
    render._decide(nodes, comp_view)
    view = [n for n in nodes if n["in_view"] and render._pos(n["rect"])]
    ox = min((n["rect"][0] for n in view), default=0)
    oy = min((n["rect"][1] for n in view), default=0)
    W = max((n["rect"][0] + n["rect"][2] for n in view), default=0) - ox
    H = max((n["rect"][1] + n["rect"][3] for n in view), default=0) - oy
    ols, shapes, loose = render._outline_els(raw, nodes, ox, oy)
    by_k = {e["k"]: e for e in ols}
    for e in ols:
        p = nodes[e["k"]]["p"]
        while p >= 0 and p not in by_k:
            p = nodes[p]["p"]
        e["up"] = p                                  # nearest outlined ancestor, -1 = none
    texts = []
    for n in nodes:
        if n["text_drawn"]:
            x, y, w, h = n["rect"]
            p = n["p"]
            while p >= 0 and p not in by_k:
                p = nodes[p]["p"]
            texts.append({"k": n["i"], "x": x - ox, "y": y - oy, "w": w, "h": h, "up": p})
    import cards
    flat, _ = cards.load_flat({"docs": [raw]})
    return {"W": W, "H": H, "ols": ols, "by_k": by_k, "shapes": shapes, "loose": loose, "texts": texts,
            "nodes": nodes, "flat": flat}


def _ancestors(by_k: Dict[int, Dict[str, Any]], k: int) -> List[int]:
    out = []
    p = by_k[k]["up"]
    while p >= 0:
        out.append(p)
        p = by_k[p]["up"]
    return out


def _tail(shape: str, steps: int = 2) -> str:
    return " / ".join(shape.split(" / ")[-steps:])


def _spread(vals: List[int]) -> int:
    return max(vals) - min(vals) if vals else 0


def layout(insts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """column / row / grid / scattered, with the gaps between neighbours along the line."""
    xs = sorted({e["x"] for e in insts})
    ys = sorted({e["y"] for e in insts})

    def lines(vals):
        out = []
        for v in vals:
            if not out or v - out[-1] > TOL:
                out.append(v)
        return out
    cols, rows = lines(xs), lines(ys)
    n = len(insts)
    if len(cols) == 1:
        kind, order = "column", sorted(insts, key=lambda e: e["y"])
        gaps = [b["y"] - (a["y"] + a["h"]) for a, b in zip(order, order[1:])]
    elif len(rows) == 1:
        kind, order = "row", sorted(insts, key=lambda e: e["x"])
        gaps = [b["x"] - (a["x"] + a["w"]) for a, b in zip(order, order[1:])]
    elif len(cols) * len(rows) >= n and len(cols) * len(rows) <= 2 * n and len(cols) > 1 and len(rows) > 1:
        kind, gaps = f"grid {len(rows)}x{len(cols)}", []
    else:
        kind, gaps = "scattered", []
    return {"kind": kind, "gap_min": min(gaps) if gaps else None, "gap_max": max(gaps) if gaps else None,
            "w_spread": _spread([e["w"] for e in insts]), "h_spread": _spread([e["h"] for e in insts])}


def infer(pc: Dict[str, Any], match: bool = True, match_min: Optional[float] = None,
          group_min: Optional[float] = None) -> Dict[str, Any]:
    """Record sets, their parts and nested lists, lifts and loose merges (module doc). match_min: the
    percentage two lined-up boxes must match inside (None = MATCH_MIN). group_min: the pair percentage
    that links two cards of a set into one match group (None = card_match.GROUP_MIN)."""
    match_min = MATCH_MIN if match_min is None else float(match_min)
    ols, by_k = pc["ols"], pc["by_k"]
    anc = {e["k"]: set(_ancestors(by_k, e["k"])) for e in ols}
    groups: Dict[int, List[Dict[str, Any]]] = {}
    for e in ols:
        groups.setdefault(e["sh"], []).append(e)

    def disjoint(insts):
        ks = {e["k"] for e in insts}
        return all(not (anc[e["k"]] & ks) for e in insts)

    repeated = {sh: sorted(v, key=lambda e: (e["y"], e["x"], e["k"])) for sh, v in groups.items()
                if len(v) >= 2 and disjoint(v) and min(e["nt"] for e in v) >= MIN_TEXTS}

    sets = []
    found, weakest, boxes = _box_sets(pc, anc, match_min)
    for insts in _top_sets(found, anc):
        n_sh: Dict[int, int] = {}
        for e in insts:
            n_sh[e["sh"]] = n_sh.get(e["sh"], 0) + 1
        sh = min(n_sh, key=lambda s: (-n_sh[s], s))          # the members' most common strict shape
        members = {e["k"] for e in insts}
        # parts and nested lists: repeated shapes inside the members, counted per member
        inner = []
        for sh2, v2 in sorted(repeated.items()):
            if sh2 in n_sh:
                continue
            per = {m: 0 for m in members}
            outside = 0
            for e in v2:
                hit = members & anc[e["k"]]
                if hit:
                    per[next(iter(hit))] += 1
                else:
                    outside += 1
            if outside or not any(per.values()):
                continue
            counts = sorted(per.values())
            role = ("part" if counts[0] == counts[-1] == 1 else
                    f"list of {counts[0]}" if counts[0] == counts[-1] else "varies")
            inner.append({"shape": sh2, "tail": _tail(pc["shapes"][sh2]), "role": role,
                          "per_member": [per[e["k"]] for e in insts], "texts": v2[0]["nt"],
                          "members": [e["k"] for e in v2]})
        # nest the inner shapes: each under the inner shape whose instances hold it (the nearest one)
        inner_ks = {i["shape"]: {e["k"] for e in repeated[i["shape"]]} for i in inner}
        depth_of = {i["shape"]: repeated[i["shape"]][0]["dep"] for i in inner}
        for i in inner:
            holders = [o["shape"] for o in inner if o["shape"] != i["shape"]
                       and inner_ks[o["shape"]] & anc[repeated[i["shape"]][0]["k"]]]
            i["level"] = len(holders)
        inner.sort(key=lambda i: (min(e["y"] for e in repeated[i["shape"]]), depth_of[i["shape"]], i["shape"]))
        inner = _tree_order(inner, inner_ks, repeated, anc)
        lift = _lift(pc, insts, anc)
        sets.append({"shape": sh, "tail": _tail(pc["shapes"][sh]), "type": insts[0]["t"], "count": len(insts),
                     "strict_shapes": len(n_sh), "link_min": weakest[min(e["k"] for e in insts)],
                     "texts": [e["nt"] for e in insts], "members": [e["k"] for e in insts],
                     "layout": layout(insts), "lift": lift, "inner": inner,
                     "match": card_match.match_set([e["k"] for e in insts], pc["nodes"], pc["flat"], group_min)
                     if match and "nodes" in pc else None,
                     "tiers": _tiers([e["k"] for e in insts], pc) if match and "nodes" in pc else None})
    return {"sets": sets, "merges": _loose_merges(pc, groups, anc), "repeated": len(repeated), "boxes": boxes}


def _tiers(members: List[int], pc: Dict[str, Any]) -> Dict[str, Any]:
    """card_tiers.tier_set for one record set (the Diff tab). Imported here: card_tiers imports this module."""
    import card_tiers
    return card_tiers.tier_set(members, pc["nodes"], pc["flat"])


def _lined_up(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """Two boxes of one column (same left edge and width, one below the other) or of one row (same top
    and height, side by side). The size along the line is free: a card with one more line is taller."""
    col = (abs(a["x"] - b["x"]) <= TOL and abs(a["w"] - b["w"]) <= TOL
           and (a["y"] + a["h"] <= b["y"] + TOL or b["y"] + b["h"] <= a["y"] + TOL))
    row = (abs(a["y"] - b["y"]) <= TOL and abs(a["h"] - b["h"]) <= TOL
           and (a["x"] + a["w"] <= b["x"] + TOL or b["x"] + b["w"] <= a["x"] + TOL))
    return col or row


def _box_sets(pc: Dict[str, Any], anc: Dict[int, set], match_min: float = MATCH_MIN):
    """Candidate record sets from the boxes alone, confirmed by what is inside them. Two containers of 2+
    texts are linked when they line up (_lined_up), neither holds the other, and their leaves match
    (card_match.structural_score >= match_min). A set is a group of linked containers, so a grid is one
    set: its rows link across, its columns link down. No type, id or class is read here.

    Returns (sets, weakest, boxes): weakest maps a set's lowest member index to the lowest score among the
    links that joined it; boxes counts the pairs (lined up, scored, linked) and holds the highest score
    that was turned down, which shows how near match_min is to a wrong call."""
    cand = sorted((e for e in pc["ols"] if e["nt"] >= MIN_TEXTS), key=lambda e: (e["y"], e["x"], e["k"]))
    kids: Dict[int, List[int]] = {}
    for x in pc["nodes"]:
        if x["p"] >= 0:
            kids.setdefault(x["p"], []).append(x["i"])
    leaves: Dict[int, List[Dict[str, Any]]] = {}

    def lv(k):
        if k not in leaves:
            leaves[k] = card_match.structural(card_match.card_leaves(k, pc["nodes"], pc["flat"], kids))
        return leaves[k]

    root = {e["k"]: e["k"] for e in cand}

    def find(k):
        while root[k] != k:
            root[k] = root[root[k]]
            k = root[k]
        return k

    low: Dict[int, float] = {}                                   # set root -> weakest link that joined it
    boxes = {"candidates": len(cand), "lined_up": 0, "scored": 0, "linked": 0, "best_rejected": None,
             "match_min": match_min}
    for i, a in enumerate(cand):
        for b in cand[i + 1:]:
            if not _lined_up(a, b) or a["k"] in anc[b["k"]] or b["k"] in anc[a["k"]]:
                continue
            boxes["lined_up"] += 1
            ra, rb = find(a["k"]), find(b["k"])
            if ra == rb:                                         # already one set through other boxes
                continue
            boxes["scored"] += 1
            score = card_match.structural_score(lv(a["k"]), lv(b["k"]), match_min)
            if score >= match_min:
                boxes["linked"] += 1
                root[max(ra, rb)] = min(ra, rb)
                low[min(ra, rb)] = min(score, low.get(ra, 100.0), low.get(rb, 100.0))
            elif boxes["best_rejected"] is None or score > boxes["best_rejected"]:
                boxes["best_rejected"] = score
    comps: Dict[int, List[Dict[str, Any]]] = {}
    for e in cand:
        comps.setdefault(find(e["k"]), []).append(e)
    out = []
    weakest: Dict[int, float] = {}
    for r, v in comps.items():
        ks = {e["k"] for e in v}
        v = [e for e in v if not (anc[e["k"]] & ks)]             # a wrapper and the box in it: the outer one
        if len(v) >= 2:
            out.append(v)
            weakest[min(e["k"] for e in v)] = low[r]
    return out, weakest, boxes


def _top_sets(found: List[List[Dict[str, Any]]], anc: Dict[int, set]) -> List[List[Dict[str, Any]]]:
    """The sets that are not ruled out by another one. A set wholly inside another set's members is a part
    of those records. Two sets that overlap otherwise (some members of one inside members of the other):
    the one with more members stays, the outer one on a tie (cards of which one is unlike the rest lose
    to the part that is alike in all of them; the lift then walks back up to the cards)."""
    keys = [{e["k"] for e in v} for v in found]
    out = []
    for i, v in enumerate(found):
        ruled_out = False
        for j, w in enumerate(found):
            if i == j:
                continue
            inside = sum(1 for e in v if anc[e["k"]] & keys[j])          # members of v inside members of w
            holds = sum(1 for e in w if anc[e["k"]] & keys[i])           # members of w inside members of v
            if inside == len(v) or (inside and len(w) >= len(v)) or (holds and holds < len(w) and len(w) > len(v)):
                ruled_out = True
                break
        if not ruled_out:
            out.append(v)
    return sorted(out, key=lambda v: (-sum(e["nt"] for e in v), min(e["k"] for e in v)))


def _tree_order(inner, inner_ks, repeated, anc):
    """Depth-first: each inner shape right after the inner shape that holds it."""
    def holder(i):
        cands = [o for o in inner if o["shape"] != i["shape"]
                 and inner_ks[o["shape"]] & anc[repeated[i["shape"]][0]["k"]]]
        return max(cands, key=lambda o: o["level"])["shape"] if cands else None
    kids: Dict[Optional[int], List[Dict[str, Any]]] = {}
    for i in inner:
        kids.setdefault(holder(i), []).append(i)
    out: List[Dict[str, Any]] = []

    def walk(sh):
        for i in kids.get(sh, []):
            out.append(i)
            walk(i["shape"])
    walk(None)
    return out


def _lift(pc, insts, anc) -> Optional[Dict[str, Any]]:
    """Walk the instances' ancestors up together while they stay one per instance, disjoint, of one loose
    shape and hold no other instance's subtree. The last such level is the probable record."""
    by_k = pc["by_k"]
    cur = [e["k"] for e in insts]
    levels = 0
    best = None
    while True:
        up = [by_k[k]["up"] for k in cur]
        if any(u < 0 for u in up) or len(set(up)) != len(up):
            break
        if len({by_k[u]["lo"] for u in up}) != 1:
            break
        if any(set(up) & anc[u] for u in up):
            break
        cur, levels = up, levels + 1
        best = cur
    if not best:
        return None
    strict = len({by_k[k]["sh"] for k in best})
    e0 = by_k[best[0]]
    return {"levels": levels, "type": e0["t"], "members": best, "strict_shapes": strict,
            "loose_tail": _tail(pc["loose"][e0["lo"]]), "texts": [by_k[k]["nt"] for k in best]}


def _loose_merges(pc, groups, anc) -> List[Dict[str, Any]]:
    """One loose shape over 2+ strict shapes whose instances are disjoint, hold 2+ texts and line up."""
    by_lo: Dict[int, List[Dict[str, Any]]] = {}
    for e in pc["ols"]:
        if e["nt"] >= MIN_TEXTS:
            by_lo.setdefault(e["lo"], []).append(e)
    out = []
    for lo, v in sorted(by_lo.items()):
        strict = sorted({e["sh"] for e in v})
        if len(strict) < 2 or len(v) < 2:
            continue
        ks = {e["k"] for e in v}
        if any(anc[e["k"]] & ks for e in v):
            continue
        lay = layout(v)
        if lay["kind"] == "scattered":
            continue
        out.append({"loose": lo, "tail": _tail(pc["loose"][lo]), "count": len(v), "strict_shapes": len(strict),
                    "members": sorted(e["k"] for e in v), "layout": lay})
    return out


# ── output ────────────────────────────────────────────────────────────────────

def report(inf: Dict[str, Any]) -> List[str]:
    """Counts, sizes and shape tails only."""
    lines = [f"repeated shapes {inf['repeated']}, top-level record sets {len(inf['sets'])}, loose merges {len(inf['merges'])}"]
    bx = inf.get("boxes")
    if bx:
        rej = "none" if bx["best_rejected"] is None else f"{bx['best_rejected']}%"
        lines.append(f"boxes: {bx['candidates']} containers of {MIN_TEXTS}+ texts, {bx['lined_up']} pairs line up, "
                     f"{bx['linked']} of {bx['scored']} scored pairs match inside (>= {bx['match_min']:g}%), "
                     f"highest turned down {rej}")
    for i, s in enumerate(inf["sets"]):
        lay = s["layout"]
        gaps = "" if lay["gap_min"] is None else f", gaps {lay['gap_min']}..{lay['gap_max']} px"
        mixed = f" ({s['strict_shapes']} strict shapes)" if s.get("strict_shapes", 1) > 1 else ""
        lines.append(f"set {i}: {s['count']} x {s['type']}{mixed}  texts {sorted(set(s['texts']))}  {lay['kind']}{gaps}, "
                     f"size spread {lay['w_spread']}x{lay['h_spread']} px   ...{s['tail'][-70:]}")
        if s.get("link_min") is not None:
            lines.append(f"    found by boxes: {lay['kind']}, weakest link {s['link_min']}%")
        if s["lift"]:
            L = s["lift"]
            lines.append(f"    lift: {L['levels']} level(s) up to {L['type']} (texts {sorted(set(L['texts']))}, "
                         f"{L['strict_shapes']} strict shape(s))  ...{L['loose_tail'][-60:]}")
        for p in s["inner"]:
            pad = "  " * p["level"]
            lines.append(f"    {pad}{p['role']:12s} {p['texts']:3d} texts  per member {p['per_member']}  ...{p['tail'][-60:]}")
        lines.extend(match_report(s.get("match")))
    for m in inf["merges"]:
        lines.append(f"loose merge: {m['count']} containers of {m['strict_shapes']} strict shapes, {m['layout']['kind']}  ...{m['tail'][-60:]}")
    return lines


def match_report(m: Optional[Dict[str, Any]]) -> List[str]:
    """The card match of one set: percentages, per card, and the shared structure (kinds and counts only)."""
    if not m:
        return []
    lay = "  ".join(f"{k} {v}%" for k, v in m["layers"].items())
    out = [f"    card match: overall {m['overall']}%  ({lay})"]
    for i, c in enumerate(m["cards"]):
        cl = "  ".join(f"{k} {v}%" for k, v in c["layers"].items())
        out.append(f"      card {i}: {c['nodes']:3d} nodes  overall {c['overall']:5.1f}%  ({cl})  group {c['group'] + 1}")
    out.append(f"    match groups (pairs >= {m['group_min']:g}% linked, links chain): {len(m['groups'])}")
    for g, grp in enumerate(m["groups"]):
        if grp["link_min"] is None:
            how = "alone"
        else:
            how = f"weakest link {grp['link_min']}%, lowest pair inside {grp['pair_min']}%"
            if grp["pair_min"] < m["group_min"]:
                how += " (a chain: not every pair matches directly)"
        out.append(f"      group {g + 1}: cards {', '.join(map(str, grp['cards']))}  ({how})")
    st = m["structure"]
    if st:
        out.append(f"    structure (reference card {st['ref']}): {len(st['slots'])} slots, in every card {st['always']}, "
                   f"labels {st['labels']}, values {st['values']}, blocks {len(st['blocks'])}, extra kinds {len(st['extras'])}")
        for b, ss in enumerate(st["blocks"]):
            parts = []
            for s in ss:
                sl = st["slots"][s]
                lab = f"<-{sl['label']}" if sl["label"] is not None else ""
                parts.append(f"{s}:{sl['kind']}/{sl['role']}{lab}({sl['found']}/{sl['of']})")
            out.append(f"      block {b}: " + " ".join(parts))
        for e in st["extras"]:
            out.append(f"      extra: {e['kind']} x{e['count']} in cards {e['cards']}  ...{e['path'][-50:]}")
    for dg in m.get("decoded_groups") or []:
        core = sum(1 for sl in dg["slots"] if sl["stability"] == "core")
        gen = sum(1 for sl in dg["slots"] if sl["stability"] == "generalized")
        opt = sum(1 for sl in dg["slots"] if sl["stability"] in ("common", "rare"))
        out.append(f"      group {dg['group'] + 1} decode (ref {dg['ref']}, {len(dg['cards'])} card(s), "
                   f"within {dg['overall']}%): {core} core, {gen} generalized, {opt} optional, "
                   f"{len(dg['anomalies'])} anomalies")
    return out


def card_sets(inf: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The record sets as render.py --cards draws them: each set's cards (member node indexes), its slots
    (kind, role, path, label slot, found in, one node per card or None) and its extras (kind, path, nodes).
    Sets without a card match are left out. Node indexes and paths only, no text."""
    out = []
    for i, s in enumerate(inf["sets"]):
        st = (s.get("match") or {}).get("structure")
        if not st:
            continue
        out.append({"set": i, "tail": s["tail"], "layout": s["layout"]["kind"], "cards": s["members"],
                    "ref": st["ref"],
                    "slots": [{"slot": sl["slot"], "kind": sl["kind"], "role": sl["role"], "path": sl["path"],
                               "label": sl["label"], "found": sl["found"], "nodes": sl["nodes"]}
                              for sl in st["slots"]],
                    "extras": [{"kind": e["kind"], "path": e["path"], "nodes": e["nodes"], "node_cards": e["node_cards"]}
                               for e in st["extras"]]})
    return out


def _node_example(n: Dict[str, Any]) -> str:
    """Latest displayable text of node n for the Group decode Example column."""
    raw = str(n.get("text") or "").strip()
    if not raw and n.get("values"):
        raw = str(n["values"][-1] or "").strip()
    val = " ".join(raw.split())
    if not val:
        return ""
    if render._is_icon(val):
        return "icon (" + " ".join(f"U+{ord(c):04X}" for c in val) + ")"
    return val


def build_html(pc: Dict[str, Any], inf: Dict[str, Any], meta: Dict[str, Any]) -> str:
    nodes = pc.get("nodes") or []
    examples: Dict[str, str] = {}
    for s in inf["sets"]:
        for dg in (s.get("match") or {}).get("decoded_groups") or []:
            for sl in dg["slots"]:
                for k in sl["nodes"]:
                    if k is not None and 0 <= k < len(nodes) and str(k) not in examples:
                        ex = _node_example(nodes[k])
                        if ex:
                            examples[str(k)] = ex
            for ex_item in dg["extras"]:
                for k in ex_item["nodes"]:
                    if k is not None and 0 <= k < len(nodes) and str(k) not in examples:
                        ex = _node_example(nodes[k])
                        if ex:
                            examples[str(k)] = ex
    data = {"W": pc["W"], "H": pc["H"], "page": meta.get("page", ""), "source": meta.get("source", ""),
            "texts": [[t["x"], t["y"], t["w"], t["h"]] for t in pc["texts"]],
            "boxes": {str(e["k"]): [e["x"], e["y"], e["w"], e["h"]] for e in pc["ols"]},
            "sets": inf["sets"], "merges": inf["merges"], "how": inf.get("boxes"), "report": report(inf),
            "examples": examples}
    blob = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).replace("</", "<\\/")
    return TEMPLATE.replace("/*DATA*/null", blob)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A page's container shapes as a map, and the record sets they imply.")
    ap.add_argument("src")
    ap.add_argument("--snapshot", type=int)
    ap.add_argument("--record", type=int)
    ap.add_argument("--doc", default="auto")
    ap.add_argument("--comp-view", default="present", choices=["present", "all"])
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--no-match", action="store_true", help="leave out the card match (card_match.py)")
    ap.add_argument("--match-min", type=float, default=None, metavar="PCT",
                    help=f"lined-up boxes are one record set when they match inside this much (default {MATCH_MIN:g})")
    ap.add_argument("--group-min", type=float, default=None, metavar="PCT",
                    help=f"two cards of a set are in one match group when their pair matches this much "
                         f"(default {card_match.GROUP_MIN:g})")
    a = ap.parse_args(argv)
    src = Path(a.src)
    # A comp page with pages (snapshot_diff.py, PAGES) stays one doc here: the map draws one doc, and every node
    # of every page must be in it.
    docs, meta = render.load(src, snapshot=a.snapshot, record=a.record, split=False)
    k = render._pick_docs(docs, a.doc if a.doc in ("auto", "all") else int(a.doc))[0]
    pc = page_containers(docs[k], a.comp_view)
    inf = infer(pc, match=not a.no_match, match_min=a.match_min, group_min=a.group_min)
    for line in report(inf):
        print(line)
    out = render.PRE_DEV_OUT / f"shape_map_{src.stem}.html"
    render.check_out(out)
    render.write_html(out, build_html(pc, inf, meta))
    print(f"-> {out.relative_to(render.REPO)}")
    if a.open:
        webbrowser.open(out.resolve().as_uri())
    return 0


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shape map</title>
<style>
  :root { --bg:#f4f4f6; --ink:#1d1d1f; --muted:#6e6e73; --line:#c9c9ce; --card:#fff; }
  @media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --bg:#1c1c1e; --ink:#e5e5ea; --muted:#98989d; --line:#48484a; --card:#2c2c2e; } }
  :root[data-theme="dark"] { --bg:#1c1c1e; --ink:#e5e5ea; --muted:#98989d; --line:#48484a; --card:#2c2c2e; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font:13px/1.45 system-ui, "Segoe UI", sans-serif; }
  header { padding:10px 16px; border-bottom:1px solid var(--line); }
  header .meta { color:var(--muted); overflow-wrap:anywhere; }
  .wrap { display:flex; gap:16px; padding:12px 16px; align-items:flex-start; flex-wrap:wrap; }
  .map { flex:0 0 auto; background:#fff; box-shadow:0 1px 4px rgba(0,0,0,.15); }
  .side { flex:1 1 360px; min-width:280px; }
  .set { background:var(--card); border:1px solid var(--line); border-left:6px solid; border-radius:6px; padding:8px 10px; margin-bottom:8px; cursor:pointer; }
  .set.on { box-shadow:0 0 0 2px #e8590c; }
  .set .h { font-weight:600; }
  .set .s, .how .s { color:var(--muted); font:12px/1.4 ui-monospace, Consolas, monospace; overflow-wrap:anywhere; }
  .part { margin:4px 0 0 10px; font:12px/1.4 ui-monospace, Consolas, monospace; }
  pre { background:var(--card); border:1px solid var(--line); padding:8px; overflow:auto; font-size:12px; }
  label { display:inline-flex; gap:6px; align-items:center; margin-right:12px; cursor:pointer; }
  .cm { margin-top:8px; border-top:1px dashed var(--line); padding-top:6px; cursor:default; }
  .cm .big { font-weight:600; margin-top:4px; }
  .cm table { border-collapse:collapse; margin:6px 0; font:11px/1.3 ui-monospace, Consolas, monospace; }
  .cm td, .cm th { border:1px solid var(--line); padding:2px 5px; text-align:right; }
  .cm th { color:var(--muted); font-weight:500; }
  .cm td.self { color:var(--muted); text-align:center; }
  .cm td.link { font-weight:700; }
  .cm .grp { cursor:default; }
  .cm .slots { font:11px/1.5 ui-monospace, Consolas, monospace; }
  .cm .blk { margin:3px 0; }
  .chip { display:inline-block; border:1px solid var(--line); border-radius:4px; padding:0 4px; margin:1px 2px 1px 0; }
  .chip.label { color:var(--muted); }
  .chip.value { border-color:#2f9e44; color:#2f9e44; font-weight:600; }
  .chip.part { border-style:dashed; }
  .how { background:var(--card); border:1px solid var(--line); border-radius:6px; padding:8px 10px; margin-bottom:8px; }
  .how b { font-weight:600; }
  .found { color:var(--muted); font:12px/1.4 ui-monospace, Consolas, monospace; margin-top:2px; }
  .bar { display:inline-block; height:8px; background:#2f9e44; vertical-align:middle; border-radius:2px; margin-left:4px; }
  .tabs { display:inline-flex; gap:4px; margin:6px 14px 4px 0; vertical-align:middle; }
  .tabbtn { background:var(--card); color:var(--ink); border:1px solid var(--line); border-radius:5px; padding:4px 10px; font:inherit; font-weight:600; cursor:pointer; }
  .tabbtn.on { background:#1971c2; color:#fff; border-color:#1971c2; }
  .tabbtn .cnt { font-weight:400; opacity:.85; margin-left:4px; font-size:12px; }
  .gwrap { padding:12px 16px 28px; display:none; }
  .gwrap.on { display:block; }
  .wrap.off { display:none; }
  .gsum { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-bottom:12px; }
  .gpill { background:var(--card); border:1px solid var(--line); border-radius:999px; padding:3px 10px; font-size:12px; }
  .gpill.btn { cursor:pointer; }
  .gpill.btn.on { background:#1971c2; color:#fff; border-color:#1971c2; }
  .gcard { background:var(--card); border:1px solid var(--line); border-left:6px solid; border-radius:6px; padding:12px 14px; margin-bottom:14px; }
  .ghead { display:flex; flex-wrap:wrap; gap:10px; align-items:baseline; justify-content:space-between; border-bottom:1px solid var(--line); padding-bottom:8px; margin-bottom:10px; }
  .ghead .title { font-weight:700; font-size:14px; }
  .ghead .sub { color:var(--muted); font:12px/1.4 ui-monospace, Consolas, monospace; }
  .gvs { background:rgba(174,62,201,.08); border:1px solid rgba(174,62,201,.35); border-radius:5px; padding:6px 10px; margin-bottom:10px; font-size:12px; }
  .gbody { display:flex; gap:16px; align-items:flex-start; flex-wrap:wrap; }
  .gsvg-box { flex:0 0 auto; background:var(--bg); border:1px solid var(--line); border-radius:6px; padding:8px; }
  .gsvg-box.off { display:none; }
  .gsvg-box svg { display:block; background:#fff; border:1px solid var(--line); }
  .gsvg-leg { display:flex; gap:8px; flex-wrap:wrap; margin-top:6px; font-size:11px; color:var(--muted); }
  .gsvg-leg span i { display:inline-block; width:10px; height:8px; margin-right:3px; vertical-align:middle; border:1px solid; }
  .gmain { flex:1 1 520px; min-width:300px; }
  .gsec { margin-bottom:12px; }
  .gsec h4 { margin:0 0 6px; font-size:12px; text-transform:uppercase; letter-spacing:.03em; color:var(--muted); }
  table.gtable { width:100%; border-collapse:collapse; font:12px/1.35 ui-monospace, Consolas, monospace; }
  table.gtable th, table.gtable td { border:1px solid var(--line); padding:4px 6px; text-align:left; vertical-align:top; }
  table.gtable th { color:var(--muted); font-weight:600; background:var(--bg); }
  table.gtable tr.blkrow td { background:var(--bg); font-weight:600; color:var(--muted); font-size:11px; }
  table.gtable tr.hl { background:rgba(255,176,0,.18); }
  table.gtable tr.hide { display:none; }
  .badge { display:inline-block; border-radius:4px; padding:1px 5px; font:11px/1.3 ui-monospace, Consolas, monospace; font-weight:600; border:1px solid; }
  .b-core { border-color:#2f9e44; color:#2f9e44; }
  .b-gen { border-color:#1971c2; color:#1971c2; }
  .b-opt { border-color:#f08c00; color:#f08c00; }
  .b-rare { border-color:#ae3ec9; color:#ae3ec9; }
  .b-ext { border-color:#e8590c; color:#e8590c; }
  .b-ok { border-color:#2f9e44; color:#2f9e44; background:rgba(47,158,68,.08); }
  .b-lbl { border-color:var(--line); color:var(--muted); }
  .anom-list { display:flex; flex-direction:column; gap:5px; }
  .anom-item { border:1px solid var(--line); border-left:4px solid #e8590c; border-radius:4px; padding:5px 8px; font:12px/1.4 ui-monospace, Consolas, monospace; }
  .anom-item.missing_slot { border-left-color:#f08c00; }
  .anom-item.kind_shift { border-left-color:#ae3ec9; }
  .anom-item.path_variant { border-left-color:#1971c2; }
  .anom-item.card_shape { border-left-color:#0c8599; }
  .anom-item.hl { background:rgba(255,176,0,.15); }
  .varline { color:var(--muted); font-size:11px; margin-top:2px; overflow-wrap:anywhere; }
  .ex-cell { max-width:220px; overflow-wrap:anywhere; }
  .ex-val { color:var(--ink); font-weight:500; }
  .cstrip { display:flex; flex-wrap:wrap; gap:6px; }
  .cnote { border:1px solid var(--line); border-radius:4px; padding:3px 7px; font:11px/1.4 ui-monospace, Consolas, monospace; }
  .cnote.clean { border-color:#2f9e44; color:#2f9e44; }
  .cnote.anom { border-color:#e8590c; }
  .hint-list { margin:0; padding-left:18px; font:12px/1.5 ui-monospace, Consolas, monospace; }
  .jumpbtn { margin-top:6px; background:transparent; color:#1971c2; border:1px solid #1971c2; border-radius:4px; padding:2px 8px; font:12px system-ui,sans-serif; cursor:pointer; }
  .jumpbtn:hover { background:rgba(25,113,198,.10); }
  .gs { padding:12px 16px; }
  .gs .gset { background:var(--card); border:1px solid var(--line); border-left:6px solid; border-radius:6px; padding:10px 12px; margin-bottom:12px; }
  .gs .ggrp { border-top:1px dashed var(--line); margin-top:10px; padding-top:8px; }
  .gs .row { display:flex; gap:16px; flex-wrap:wrap; align-items:flex-start; margin-top:6px; }
  .gs .gen { background:#fff; box-shadow:0 1px 4px rgba(0,0,0,.15); max-width:100%; height:auto; }
  .gs .thumbs { display:flex; gap:8px; flex-wrap:wrap; align-items:flex-start; flex:1 1 240px; }
  .gs .thumb { text-align:center; font:11px/1.3 ui-monospace, Consolas, monospace; color:var(--muted); }
  .gs .thumb svg { background:#fff; box-shadow:0 1px 3px rgba(0,0,0,.15); display:block; }
  .gs .info { font:12px/1.4 ui-monospace, Consolas, monospace; color:var(--muted); min-height:1.4em; margin-top:4px; overflow-wrap:anywhere; }
  .gs .legend { font-size:12px; color:var(--muted); margin-bottom:10px; }
  .sw { display:inline-block; width:12px; height:10px; border:1.5px solid; vertical-align:middle; margin:0 3px 0 8px; }
</style>
</head>
<body>
<header><b>Shape map</b> <span class="meta" id="meta"></span><br>
  <span class="tabs" role="tablist">
    <button class="tabbtn on" id="tab-map" data-tab="map">Shape map</button>
    <button class="tabbtn" id="tab-gstruct" data-tab="gstruct">Group structure</button>
    <button class="tabbtn" id="tab-groups" data-tab="groups">Group decode &amp; anomalies <span class="cnt" id="tab-groups-cnt"></span></button>
    <button class="tabbtn" id="tab-diff" data-tab="diff">Diff <span class="cnt" id="tab-diff-cnt"></span></button>
  </span>
  <span id="map-ctrls">
    <label><input type="checkbox" id="showparts" checked> parts and nested lists</label>
    <label><input type="checkbox" id="showlift" checked> lifted records</label>
    <label><input type="checkbox" id="showpct" checked> card match %</label>
    <span class="meta">click a set to show only it · click again to show all</span>
  </span>
  <span id="grp-ctrls" style="display:none">
    <label><input type="checkbox" id="showbp" checked> card blueprint</label>
    <label><input type="checkbox" id="onlyanom"> only generalized / anomalous slots</label>
    <span class="meta">hover a slot or anomaly to highlight it in the blueprint</span>
  </span>
</header>
<div class="wrap" id="view-map">
  <svg class="map" id="map"></svg>
  <div class="side"><div class="how" id="how"></div><div id="sets"></div><pre id="rep"></pre></div>
</div>
<div class="gwrap gs" id="view-gstruct">
  <div class="legend">One generalized card per match group: each slot sits at the median box of its copies in the group's cards.
    <span class="sw" style="border-color:#2f9e44;background:rgba(47,158,68,.25)"></span>value (text differs)
    <span class="sw" style="border-color:#868e96;background:rgba(134,142,150,.25)"></span>label (same text)
    <span class="sw" style="border-color:#1971c2;background:rgba(25,113,194,.15)"></span>one card only
    <span class="sw" style="border-color:#868e96;border-style:dashed"></span>not in every card
    <span class="sw" style="border-color:#e8590c;border-style:dashed"></span>extra (no slot)
    · hover a slot to light it in every card</div>
  <div id="groups"></div>
</div>
<div class="gwrap" id="view-groups"></div>
<div class="gwrap gs" id="view-diff">
  <div class="legend">Each set's cards in variants: cards in one variant are exactly alike inside (same leaves, kinds, paths, corners within the tolerance).
    The biggest variant is the main one; every other variant is diffed against it and scored.
    <span class="sw" style="border-color:#2f9e44;background:rgba(47,158,68,.25)"></span>exact
    <span class="sw" style="border-color:#f08c00;background:rgba(240,140,0,.25)"></span>slight
    <span class="sw" style="border-color:#e03131;background:rgba(224,49,49,.25)"></span>off (filtered out)
    · drawing: <span class="sw" style="border-color:#868e96;background:rgba(134,142,150,.25)"></span>same
    <span class="sw" style="border-color:#f08c00;background:rgba(240,140,0,.3)"></span>moved
    <span class="sw" style="border-color:#1971c2;background:rgba(25,113,194,.3)"></span>extra
    <span class="sw" style="border-color:#ae3ec9;background:rgba(174,62,201,.3)"></span>kind / path changed
    <span class="sw" style="border-color:#e03131;border-style:dashed"></span>missing (main card's box)</div>
  <div id="diffs"></div>
</div>
<script>
const D = /*DATA*/null;
const NS = 'http://www.w3.org/2000/svg';
const PAL = ['#1971c2','#e8590c','#2f9e44','#ae3ec9','#f08c00','#0c8599','#c2255c','#5c940d','#6741d9','#d9480f'];
const scale = Math.min(1, 640 / Math.max(1, D.W));
const svg = document.getElementById('map');
svg.setAttribute('width', Math.round(D.W * scale)); svg.setAttribute('height', Math.round(D.H * scale));
svg.setAttribute('viewBox', '0 0 ' + D.W + ' ' + D.H);
function rect(b, attrs) {
  const r = document.createElementNS(NS, 'rect');
  r.setAttribute('x', b[0]); r.setAttribute('y', b[1]); r.setAttribute('width', Math.max(1, b[2])); r.setAttribute('height', Math.max(1, b[3]));
  for (const [k, v] of Object.entries(attrs)) r.setAttribute(k, v);
  svg.appendChild(r); return r;
}
for (const t of D.texts) rect(t, {fill:'#c9c9ce'});
let sel = null;
const layers = [];
D.sets.forEach((s, i) => {
  const col = PAL[i % PAL.length], g = [];
  for (const k of s.members) g.push({r: rect(D.boxes[k], {fill:col, 'fill-opacity':.10, stroke:col, 'stroke-width':4 / scale}), kind:'set'});
  if (s.lift) for (const k of s.lift.members) g.push({r: rect(D.boxes[k], {fill:'none', stroke:col, 'stroke-width':2 / scale, 'stroke-dasharray':(10 / scale) + ' ' + (6 / scale)}), kind:'lift'});
  for (const q of s.inner) for (const k of q.members)
    g.push({r: rect(D.boxes[k], {fill:'none', stroke:col, 'stroke-opacity':.7, 'stroke-width':1 / scale}), kind:'part'});
  if (s.match) s.members.forEach((k, ci) => {
    const b = D.boxes[k], c = s.match.cards[ci];
    const many = s.match.groups.length > 1;
    const tip = document.createElementNS(NS, 'title');           // the full label: hover the card
    tip.textContent = 'card ' + ci + (many ? ' · group ' + (c.group + 1) : '') + ' · ' + c.overall + '%';
    g[ci].r.appendChild(tip);
    // the label is fitted to the card (screen px: 18 down to 8), cut to "c0" when it does not fit, left
    // out when that does not fit either, and clipped to the card's box so it never runs over a neighbour
    const bw = b[2] * scale, bh = b[3] * scale;
    const fit = s_ => Math.min(18, (bw - 6) / (s_.length * 0.62), bh - 2);
    let txt = 'c' + ci + (many ? ' · g' + (c.group + 1) : '') + ' · ' + Math.round(c.overall) + '%', f = fit(txt);
    if (f < 8) { txt = 'c' + ci; f = fit(txt); }
    if (f < 8) return;
    const v = document.createElementNS(NS, 'svg');               // a nested svg clips its content to its box
    v.setAttribute('x', b[0]); v.setAttribute('y', b[1]); v.setAttribute('width', Math.max(1, b[2])); v.setAttribute('height', Math.max(1, b[3]));
    v.style.pointerEvents = 'none';
    const t = document.createElementNS(NS, 'text');
    t.setAttribute('x', 3 / scale); t.setAttribute('y', (f * 0.85 + 1) / scale);
    t.setAttribute('font-size', f / scale); t.setAttribute('font-weight', 700); t.setAttribute('fill', col);
    t.textContent = txt;
    v.appendChild(t); svg.appendChild(v); g.push({r: v, kind: 'pct'});
  });
  layers.push({i, g, col});
});
const hi = [];
function highlight(ks, col) {
  for (const r of hi) r.remove();
  hi.length = 0;
  for (const k of ks) hi.push(rect(D.boxes[k], {fill:col, 'fill-opacity':.25, stroke:col, 'stroke-width':6 / scale}));
}
function apply() {
  const showLift = document.getElementById('showlift').checked;
  const showParts = document.getElementById('showparts').checked;
  for (const L of layers) for (const x of L.g) {
    const showPct = document.getElementById('showpct').checked;
    const vis = (sel === null || sel === L.i) && (x.kind !== 'lift' || showLift) && (x.kind !== 'part' || showParts)
      && (x.kind !== 'pct' || showPct);
    x.r.style.display = vis ? '' : 'none';
  }
  document.querySelectorAll('.set').forEach((el, i) => el.classList.toggle('on', sel === i));
  document.querySelectorAll('.part').forEach(el => el.style.display = document.getElementById('showparts').checked ? '' : 'none');
}
function el_(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function pctCell(td, v) {
  td.textContent = v.toFixed(1) + '%';
  td.style.background = 'rgba(47,158,68,' + (Math.max(0, v - 50) / 50 * .45).toFixed(2) + ')';
}
function matchPanel(s, col, setIdx) {
  // the card match of one set: layers, a card x card matrix (hover = highlight on the map), the structure
  const m = s.match, n = m.cards.length;
  const el = el_('div', 'cm');
  el.appendChild(el_('div', 'big', 'Card match · overall ' + m.overall + '%'));
  m.layer_names.forEach((nm, li) => {
    const d = el_('div', 's', 'layer ' + (li + 1) + ' · ' + nm + ': ' + m.layers[nm] + '%');
    const b = el_('span', 'bar'); b.style.width = Math.round(m.layers[nm]) + 'px';
    d.appendChild(b); el.appendChild(d);
  });
  const tb = el_('table');
  let tr = el_('tr'); tr.appendChild(el_('th'));
  for (let j = 0; j < n; j++) tr.appendChild(el_('th', '', 'c' + j));
  tr.appendChild(el_('th', '', 'mean')); tr.appendChild(el_('th', '', 'nodes')); tr.appendChild(el_('th', '', 'group'));
  tb.appendChild(tr);
  for (let i = 0; i < n; i++) {
    tr = el_('tr');
    const h = el_('th', '', 'c' + i);
    h.addEventListener('mouseenter', () => highlight([s.members[i]], col));
    tr.appendChild(h);
    for (let j = 0; j < n; j++) {
      const td = el_('td');
      if (i === j) { td.className = 'self'; td.textContent = '·'; }
      else {
        const p = m.pairs[Math.min(i, j) + '-' + Math.max(i, j)];
        pctCell(td, p.overall);
        if (p.overall >= m.group_min) td.className = 'link';
        td.title = 'card ' + i + ' vs card ' + j + '\n' + m.layer_names.map(nm => nm + ' ' + p.layers[nm] + '%').join('\n');
        td.addEventListener('mouseenter', () => highlight([s.members[i], s.members[j]], col));
      }
      tr.appendChild(td);
    }
    const c = m.cards[i];
    const mt = el_('td'); pctCell(mt, c.overall);
    mt.title = m.layer_names.map(nm => nm + ' ' + c.layers[nm] + '%').join('\n');
    tr.appendChild(mt);
    const nt = el_('td', '', String(c.nodes));
    nt.title = Object.entries(c.kinds).map(([k, v]) => k + ' ' + v).join('\n');
    tr.appendChild(nt);
    const gt = el_('td', '', 'g' + (c.group + 1));
    gt.addEventListener('mouseenter', () => highlight(m.groups[c.group].cards.map(x => s.members[x]), col));
    tr.appendChild(gt);
    tb.appendChild(tr);
  }
  tb.addEventListener('mouseleave', () => highlight([], col));
  el.appendChild(tb);
  // match groups: cards linked by a pair >= group_min, links chain (hover = highlight the group on the map)
  el.appendChild(el_('div', 'big', 'Match groups (pairs ≥ ' + m.group_min + '% linked): ' + m.groups.length));
  const gl = el_('div', 'slots');
  m.groups.forEach((g, gi) => {
    const how = g.link_min === null ? 'alone'
      : 'weakest link ' + g.link_min + '% · lowest pair inside ' + g.pair_min + '%' + (g.pair_min < m.group_min ? ' (a chain)' : '');
    const d = el_('div', 'blk grp', 'g' + (gi + 1) + ': cards ' + g.cards.join(', ') + ' · ' + how);
    d.addEventListener('mouseenter', () => highlight(g.cards.map(x => s.members[x]), col));
    d.addEventListener('mouseleave', () => highlight([], col));
    gl.appendChild(d);
  });
  el.appendChild(gl);
  el.appendChild(el_('div', 's', 'bold cell = a link · a chain = cards joined through another card, not every pair matches directly'));
  const st = m.structure;
  if (st) {
    el.appendChild(el_('div', 'big', 'Structure (reference card ' + st.ref + '): ' + st.slots.length + ' slots · in every card '
      + st.always + ' · labels ' + st.labels + ' · values ' + st.values));
    const sl = el_('div', 'slots');
    st.blocks.forEach((ss, b) => {
      const d = el_('div', 'blk', 'block ' + b + ' ');
      for (const k of ss) {
        const x = st.slots[k];
        const c = el_('span', 'chip ' + x.role + (x.found < x.of ? ' part' : ''),
          k + ' ' + x.kind + (x.label !== null ? ' ←' + x.label : '') + (x.found < x.of ? ' ' + x.found + '/' + x.of : ''));
        c.title = 'slot ' + k + ': ' + x.kind + ', ' + x.role + ' (text ' + x.text + '), in ' + x.found + ' of ' + x.of
          + ' cards' + (x.label !== null ? ', label = slot ' + x.label : '') + '\n…' + x.path;
        d.appendChild(c);
      }
      sl.appendChild(d);
    });
    for (const e of st.extras)
      sl.appendChild(el_('div', 'blk', 'extra: ' + e.kind + ' ×' + e.count + ' in cards ' + e.cards.join(', ') + ' · …' + e.path.slice(-60)));
    el.appendChild(sl);
    el.appendChild(el_('div', 's', 'label = same text in every card it is in · value = text differs · ←n = its label slot · dashed = not in every card'));
  }
  if (m.decoded_groups && m.decoded_groups.length) {
    const jb = el_('button', 'jumpbtn', 'Decode ' + m.decoded_groups.length + ' group' + (m.decoded_groups.length > 1 ? 's' : '') + ' & anomalies →');
    jb.addEventListener('click', ev => { ev.stopPropagation(); switchTab('groups', setIdx); });
    el.appendChild(jb);
  }
  return el;
}
const box = document.getElementById('sets');
D.sets.forEach((s, i) => {
  const el = document.createElement('div');
  el.className = 'set'; el.style.borderLeftColor = PAL[i % PAL.length];
  const lay = s.layout;
  const gaps = lay.gap_min === null ? '' : ', gaps ' + lay.gap_min + '..' + lay.gap_max + ' px';
  el.innerHTML = '<div class="h"></div><div class="s"></div>';
  el.querySelector('.h').textContent = 'set ' + i + ': ' + s.count + ' × ' + s.type + (s.strict_shapes > 1 ? ' (' + s.strict_shapes + ' strict shapes)' : '') + ' · ' + lay.kind + gaps;
  el.querySelector('.s').textContent = 'texts ' + [...new Set(s.texts)].sort((a, b) => a - b).join(', ') + ' · size spread ' + lay.w_spread + '×' + lay.h_spread + ' px\n…' + s.tail;
  if (s.link_min !== null && s.link_min !== undefined)
    el.appendChild(el_('div', 'found', 'found by boxes: ' + lay.kind + ' · weakest link ' + s.link_min + '%'));
  if (s.lift) {
    const p = document.createElement('div'); p.className = 'part';
    p.textContent = 'lift ' + s.lift.levels + ' up → ' + s.lift.type + ' (texts ' + [...new Set(s.lift.texts)].join(', ') + ', ' + s.lift.strict_shapes + ' strict shape(s))';
    el.appendChild(p);
  }
  for (const q of s.inner) {
    const p = document.createElement('div'); p.className = 'part';
    p.style.marginLeft = (10 + 14 * q.level) + 'px';
    p.textContent = q.role + ' · ' + q.texts + ' texts · per member [' + q.per_member.join(', ') + '] · …' + q.tail;
    el.appendChild(p);
  }
  if (s.match) el.appendChild(matchPanel(s, PAL[i % PAL.length], i));
  el.addEventListener('click', ev => { if (ev.target.closest('.cm')) return; sel = sel === i ? null : i; apply(); });
  box.appendChild(el);
});
const how = document.getElementById('how');
if (D.how) {
  const b = D.how;
  how.appendChild(el_('b', '', 'Record sets from boxes'));
  how.appendChild(el_('div', 's', 'A set = boxes that line up (a column: same left edge and width; a row: same top and height; a grid: both) and match inside at least ' + b.match_min + '%. Types, ids and classes are not read.'));
  how.appendChild(el_('div', 'found', b.candidates + ' containers of 2+ texts · ' + b.lined_up + ' pairs line up · ' + b.linked + ' of ' + b.scored
    + ' scored pairs match inside · highest turned down ' + (b.best_rejected === null ? 'none' : b.best_rejected + '%')));
} else how.style.display = 'none';
document.getElementById('showparts').addEventListener('change', apply);
document.getElementById('showlift').addEventListener('change', apply);
document.getElementById('showpct').addEventListener('change', apply);
document.getElementById('rep').textContent = D.report.join('\n');
document.getElementById('meta').textContent = [D.page, D.source].filter(Boolean).join(' · ');
apply();

// ── Group structure tab: one generalized card per match group ──
const ROLE = {value: ['#2f9e44', .25], label: ['#868e96', .25], '?': ['#1971c2', .15]};
function sv(tag, attrs, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}
function canvas(w, h, maxW) {
  // an svg in card pixels, shown at most maxW screen px wide; returns [svg, px per card px]
  const sc = Math.min(1, maxW / Math.max(1, w));
  const s = sv('svg', {viewBox: '0 0 ' + Math.max(1, w) + ' ' + Math.max(1, h),
    width: Math.round(Math.max(1, w) * sc), height: Math.round(Math.max(1, h) * sc)});
  return [s, sc];
}
function bounds(gs) {
  // the card's size, grown to hold any slot that sits outside it
  let w = gs.W, h = gs.H;
  for (const x of gs.slots.concat(gs.extras)) if (x.box) { w = Math.max(w, x.box[0] + x.box[2]); h = Math.max(h, x.box[1] + x.box[3]); }
  return [w, h];
}
function groupPanel(s, si, gs, gi, col) {
  const el = el_('div', 'ggrp');
  const n = gs.cards.length;
  el.appendChild(el_('div', 'big', 'group ' + (gi + 1) + ' · ' + n + ' card' + (n > 1 ? 's' : '') + ' (' + gs.cards.map(c => 'c' + c).join(', ') + ')'
    + ' · reference c' + gs.ref + ' · ' + gs.slots.length + ' slots, in every card ' + gs.always + ' · labels ' + gs.labels
    + ' · values ' + gs.values + ' · extras ' + gs.extras.reduce((a, e) => a + e.count, 0)));
  const row = el_('div', 'row');
  const [bw, bh] = bounds(gs);
  const [gen, sc] = canvas(bw, bh, 460);
  gen.classList.add('gen');
  sv('rect', {x: 0, y: 0, width: gs.W, height: gs.H, fill: 'none', stroke: col, 'stroke-width': 3 / sc}, gen);
  const info = el_('div', 'info', n > 1 ? 'hover a slot' : 'one card: nothing to generalize, its own layout is shown');
  const thumbs = el_('div', 'thumbs');
  const lit = [];                                   // per card: slot -> its rects
  const general = {};                               // slot -> generalized rect
  function light(slot) {
    for (const m of lit) for (const [k, rs] of Object.entries(m)) for (const r of rs) {
      r.setAttribute('stroke-width', (+k === slot ? 4 : 1.5) / r._sc);
      r.setAttribute('stroke', +k === slot ? '#e8590c' : r._col);
    }
    for (const [k, r] of Object.entries(general)) r.setAttribute('stroke', +k === slot ? '#e8590c' : r._col);
  }
  function draw(svg, b, colr, op, dashed, scl, label) {
    const r = sv('rect', {x: b[0], y: b[1], width: Math.max(1, b[2]), height: Math.max(1, b[3]), fill: colr, 'fill-opacity': op,
      stroke: colr, 'stroke-width': 1.5 / scl}, svg);
    if (dashed) r.setAttribute('stroke-dasharray', (5 / scl) + ' ' + (3 / scl));
    r._col = colr; r._sc = scl;
    if (label) {
      const f = Math.min(12, (b[2] * scl - 4) / (label.length * 0.62), b[3] * scl - 2);
      if (f >= 7) {
        const t = sv('text', {x: b[0] + 2 / scl, y: b[1] + (f * 0.85 + 1) / scl, 'font-size': f / scl, fill: colr, 'pointer-events': 'none',
          'font-family': 'ui-monospace, Consolas, monospace'}, svg);
        t.textContent = label;
      }
    }
    return r;
  }
  for (const x of gs.slots) {
    if (!x.box) continue;
    const [c, op] = ROLE[x.role] || ROLE['?'];
    const part = x.found < x.of;
    const r = draw(gen, x.box, c, part ? op * .5 : op, part, sc, x.slot + ' ' + x.kind);
    general[x.slot] = r;
    const tip = 'slot ' + x.slot + ': ' + x.kind + ', ' + x.role + ', in ' + x.found + ' of ' + x.of + ' cards'
      + (x.label !== null ? ', label = slot ' + x.label : '') + ' · box ' + x.box.join(',') + ' · jitter ' + x.jitter + ' px';
    sv('title', {}, r).textContent = tip + '\n…' + x.path;
    r.addEventListener('mouseenter', () => { light(x.slot); info.textContent = tip; });
    r.addEventListener('mouseleave', () => { light(null); });
  }
  for (const e of gs.extras) {
    if (!e.box) continue;
    const r = draw(gen, e.box, '#e8590c', .12, true, sc, '+' + e.kind);
    const tip = 'extra: ' + e.kind + ' ×' + e.count + ' in cards ' + e.cards.map(c => 'c' + c).join(', ') + ' · jitter ' + e.jitter + ' px';
    sv('title', {}, r).textContent = tip + '\n…' + e.path;
    r.addEventListener('mouseenter', () => { info.textContent = tip; });
  }
  row.appendChild(gen);
  if (n > 1) for (const o of gs.own) {
    const t = el_('div', 'thumb');
    let w = o.w, h = o.h;
    for (const b of o.leaves) { w = Math.max(w, b[0] + b[2]); h = Math.max(h, b[1] + b[3]); }
    const [ts, tsc] = canvas(w, h, 150);
    sv('rect', {x: 0, y: 0, width: o.w, height: o.h, fill: 'none', stroke: col, 'stroke-width': 2 / tsc}, ts);
    const m = {};
    for (const b of o.leaves) {
      const slot = b[4], x = slot >= 0 ? gs.slots[slot] : null;
      const [c, op] = x ? (ROLE[x.role] || ROLE['?']) : ['#e8590c', .12];
      const r = draw(ts, b, c, op, !x, tsc, '');
      if (x) (m[slot] = m[slot] || []).push(r);
    }
    lit.push(m);
    t.appendChild(ts);
    t.appendChild(el_('div', '', 'c' + o.card + (o.card === gs.ref ? ' (ref)' : '')));
    thumbs.appendChild(t);
  }
  row.appendChild(thumbs);
  el.appendChild(row);
  el.appendChild(info);
  return el;
}
const gbox = document.getElementById('groups');
let anyGroup = false;
D.sets.forEach((s, i) => {
  const m = s.match;
  if (!m || !m.group_structures) return;
  anyGroup = true;
  const col = PAL[i % PAL.length];
  const el = el_('div', 'gset');
  el.style.borderLeftColor = col;
  el.appendChild(el_('div', 'h', 'set ' + i + ': ' + s.count + ' × ' + s.type + ' · ' + s.layout.kind + ' · '
    + m.groups.length + ' match group' + (m.groups.length > 1 ? 's' : '') + ' (pairs ≥ ' + m.group_min + '% linked)'));
  m.group_structures.forEach((gs, gi) => el.appendChild(groupPanel(s, i, gs, gi, col)));
  gbox.appendChild(el);
});
if (!anyGroup) gbox.appendChild(el_('div', 'info', 'No record set with a card match on this page.'));

// ── Group decode & anomalies tab ────────────────────────────────────────────
let curTab = 'map', grpSetFilter = null;
function switchTab(tab, setIdx) {
  curTab = tab;
  if (setIdx !== undefined) grpSetFilter = setIdx;
  for (const t of ['map', 'gstruct', 'groups', 'diff']) {
    document.getElementById('tab-' + t).classList.toggle('on', t === tab);
    if (t !== 'map') document.getElementById('view-' + t).classList.toggle('on', t === tab);
  }
  document.getElementById('view-map').classList.toggle('off', tab !== 'map');
  document.getElementById('map-ctrls').style.display = tab === 'map' ? '' : 'none';
  document.getElementById('grp-ctrls').style.display = tab === 'groups' ? '' : 'none';
  if (tab === 'groups') renderGroupTab();
  if (tab === 'diff') renderDiffTab();
  try { localStorage.setItem('shape_map_tab', tab); } catch (e) {}
}
document.getElementById('tab-map').addEventListener('click', () => switchTab('map'));
document.getElementById('tab-gstruct').addEventListener('click', () => switchTab('gstruct'));
document.getElementById('tab-groups').addEventListener('click', () => switchTab('groups'));
document.getElementById('tab-diff').addEventListener('click', () => switchTab('diff'));

function svgEl(tag, attrs) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
  return e;
}

function slotColor(sl) {
  if (sl.stability === 'generalized') return '#1971c2';
  if (sl.stability === 'common') return '#f08c00';
  if (sl.stability === 'rare') return '#ae3ec9';
  return sl.role === 'label' ? '#8a8a8e' : '#2f9e44';
}

function stabilityBadge(sl) {
  if (sl.stability === 'core') return el_('span', 'badge b-core', 'core ' + sl.found + '/' + sl.of);
  if (sl.stability === 'generalized') return el_('span', 'badge b-gen', 'generalized ' + sl.found + '/' + sl.of);
  if (sl.stability === 'common') return el_('span', 'badge b-opt', 'optional ' + sl.found + '/' + sl.of);
  return el_('span', 'badge b-rare', 'rare ' + sl.found + '/' + sl.of);
}

function cardListStr(cs) { return cs.map(c => 'c' + c).join(', '); }
function clipText(s, max) { return s.length > max ? s.slice(0, max - 1) + '…' : s; }

function slotExamples(dg, sl) {
  const exMap = D.examples || {};
  const perCard = [];
  sl.nodes.forEach((k, ci) => {
    if (k === null || k === undefined) return;
    const v = exMap[String(k)];
    if (v) perCard.push({card: dg.cards[ci], val: v});
  });
  if (!perCard.length) return {primary: '', others: [], all: []};
  const refEntry = perCard.find(x => x.card === dg.ref) || perCard[0];
  const seen = new Set([refEntry.val]);
  const others = [];
  for (const x of perCard) {
    if (!seen.has(x.val)) {
      seen.add(x.val);
      others.push(x);
    }
  }
  return {primary: refEntry.val, others, all: perCard};
}

function buildBlueprint(setIdx, dg) {
  const wrap = el_('div', 'gsvg-box');
  if (!document.getElementById('showbp').checked) wrap.classList.add('off');
  const cw = Math.max(40, dg.card_size[0] || 240), ch = Math.max(40, dg.card_size[1] || 160);
  const sc = Math.min(1, 270 / cw, 340 / ch);
  const pad = 6;
  const sw = Math.round(cw * sc) + pad * 2, sh = Math.round(ch * sc) + pad * 2;
  const gsvg = svgEl('svg', {width: sw, height: sh, viewBox: (-pad / sc) + ' ' + (-pad / sc) + ' ' + (cw + 2 * pad / sc) + ' ' + (ch + 2 * pad / sc)});
  gsvg.appendChild(svgEl('rect', {
    x: 0, y: 0, width: cw, height: ch, fill: 'none', stroke: '#8a8a8e',
    'stroke-width': 1.5 / sc, 'stroke-dasharray': dg.card_shape.exact ? 'none' : (5 / sc) + ' ' + (3 / sc)
  }));
  const slotRects = new Map();
  const extraRects = new Map();
  const setHi = (kind, key, on) => {
    const target = (kind === 'slot' ? slotRects : extraRects).get(key);
    if (target) target.setAttribute('fill-opacity', on ? '.38' : '.14');
    document.querySelectorAll('[data-bp-key="' + kind + ':' + setIdx + ':' + dg.group + ':' + key + '"]').forEach(el => el.classList.toggle('hl', on));
  };
  dg.slots.forEach(sl => {
    const b = sl.box;
    if (!b || (b[2] <= 0 && b[3] <= 0)) return;
    const col = slotColor(sl);
    const dash = (sl.stability === 'common' || sl.role === 'label') ? (4 / sc) + ' ' + (2 / sc) : sl.stability === 'rare' ? (2 / sc) + ' ' + (2 / sc) : 'none';
    const r = svgEl('rect', {
      x: b[0], y: b[1], width: Math.max(2, b[2]), height: Math.max(2, b[3]),
      fill: col, 'fill-opacity': .14, stroke: col, 'stroke-width': 1.5 / sc, 'stroke-dasharray': dash,
      style: 'cursor:pointer'
    });
    const tip = svgEl('title');
    const bpEx = slotExamples(dg, sl);
    tip.textContent = 's' + sl.slot + ' · ' + sl.kind + ' (' + sl.role + ') · ' + sl.found + '/' + sl.of + ' cards'
      + (bpEx.primary ? '\nexample: ' + bpEx.primary : '') + '\n' + sl.pattern;
    r.appendChild(tip);
    r.addEventListener('mouseenter', () => setHi('slot', String(sl.slot), true));
    r.addEventListener('mouseleave', () => setHi('slot', String(sl.slot), false));
    gsvg.appendChild(r);
    slotRects.set(String(sl.slot), r);
    const fs = Math.min(11, Math.max(7, (b[3] * sc) * 0.72)) / sc;
    if (b[2] * sc >= 14 && b[3] * sc >= 9) {
      const t = svgEl('text', {x: b[0] + 2 / sc, y: b[1] + fs * 0.9, 'font-size': fs, 'font-weight': 700, fill: col, 'pointer-events': 'none'});
      t.textContent = 's' + sl.slot;
      gsvg.appendChild(t);
    }
  });
  dg.extras.forEach((ex, xi) => {
    const b = ex.box;
    if (!b || (b[2] <= 0 && b[3] <= 0)) return;
    const r = svgEl('rect', {
      x: b[0], y: b[1], width: Math.max(2, b[2]), height: Math.max(2, b[3]),
      fill: '#e8590c', 'fill-opacity': .14, stroke: '#e8590c', 'stroke-width': 1.5 / sc,
      'stroke-dasharray': (4 / sc) + ' ' + (2 / sc), style: 'cursor:pointer'
    });
    const tip = svgEl('title');
    const exTxt = (ex.nodes || []).map(k => (D.examples || {})[String(k)]).find(Boolean);
    tip.textContent = 'extra ' + ex.kind + ' in ' + cardListStr(ex.cards) + (exTxt ? '\nexample: ' + exTxt : '') + '\n' + ex.path;
    r.appendChild(tip);
    r.addEventListener('mouseenter', () => setHi('extra', String(xi), true));
    r.addEventListener('mouseleave', () => setHi('extra', String(xi), false));
    gsvg.appendChild(r);
    extraRects.set(String(xi), r);
  });
  wrap.appendChild(gsvg);
  const leg = el_('div', 'gsvg-leg');
  [['#2f9e44', 'solid', 'core value'], ['#8a8a8e', 'dashed', 'label'], ['#1971c2', 'solid', 'generalized'],
   ['#f08c00', 'dashed', 'optional'], ['#e8590c', 'dashed', 'extra']].forEach(([c, st, nm]) => {
    const sp = el_('span');
    const ic = el_('i'); ic.style.borderColor = c; ic.style.borderStyle = st; ic.style.background = c + '22';
    sp.appendChild(ic); sp.appendChild(document.createTextNode(nm));
    leg.appendChild(sp);
  });
  wrap.appendChild(leg);
  return {wrap, setHi};
}

function renderGroupTab() {
  const root = document.getElementById('view-groups');
  root.textContent = '';
  const setsWithGroups = D.sets.map((s, i) => ({s, i})).filter(x => x.s.match && x.s.match.decoded_groups && x.s.match.decoded_groups.length);
  if (!setsWithGroups.length) {
    root.appendChild(el_('div', 'how', D.sets.length
      ? 'No card match data available (run shape_map.py without --no-match to decode match groups and anomalies).'
      : 'No record sets detected on this page.'));
    return;
  }
  let totalGroups = 0, totalCore = 0, totalGen = 0, totalOpt = 0, totalAnom = 0;
  setsWithGroups.forEach(({s}) => s.match.decoded_groups.forEach(dg => {
    totalGroups++;
    totalAnom += dg.anomalies.length;
    dg.slots.forEach(sl => {
      if (sl.stability === 'core') totalCore++;
      else if (sl.stability === 'generalized') totalGen++;
      else totalOpt++;
    });
  }));
  const sumBar = el_('div', 'gsum');
  [setsWithGroups.length + ' set(s)', totalGroups + ' match group(s)', totalCore + ' core slot(s)',
   totalGen + ' generalized', totalOpt + ' optional/rare', totalAnom + ' anomaly item(s)'].forEach(t => sumBar.appendChild(el_('span', 'gpill', t)));
  if (setsWithGroups.length > 1) {
    const allBtn = el_('button', 'gpill btn' + (grpSetFilter === null ? ' on' : ''), 'All sets');
    allBtn.addEventListener('click', () => { grpSetFilter = null; renderGroupTab(); });
    sumBar.appendChild(allBtn);
    setsWithGroups.forEach(({s, i}) => {
      const b = el_('button', 'gpill btn' + (grpSetFilter === i ? ' on' : ''),
        'Set ' + i + ' (' + s.match.decoded_groups.length + ' grp' + (s.match.decoded_groups.length > 1 ? 's' : '') + ')');
      b.addEventListener('click', () => { grpSetFilter = i; renderGroupTab(); });
      sumBar.appendChild(b);
    });
  }
  root.appendChild(sumBar);

  const onlyAnom = document.getElementById('onlyanom').checked;
  setsWithGroups.forEach(({s, i: setIdx}) => {
    if (grpSetFilter !== null && grpSetFilter !== setIdx) return;
    const col = PAL[setIdx % PAL.length];
    s.match.decoded_groups.forEach(dg => {
      const card = el_('div', 'gcard');
      card.style.borderLeftColor = col;

      const gh = el_('div', 'ghead');
      gh.appendChild(el_('div', 'title', 'Set ' + setIdx + ' · Group ' + (dg.group + 1) + ' (' + dg.cards.length + ' of ' + s.count + ' cards: ' + cardListStr(dg.cards) + ')'));
      const shapeTxt = dg.card_shape.exact
        ? 'container: ' + dg.card_shape.pattern
        : 'container: ' + dg.card_shape.pattern + ' (dropped ' + dg.card_shape.dropped.join(', ') + ')';
      gh.appendChild(el_('div', 'sub', 'within-group match ' + dg.overall + '% · ref c' + dg.ref + ' · ' + shapeTxt));
      card.appendChild(gh);

      if (dg.vs_primary) {
        const vp = dg.vs_primary;
        const bits = ['ref pair c' + dg.ref + ' vs Group ' + (vp.primary_group + 1) + ' = ' + vp.ref_pair_overall + '%',
          vp.matched_count + '/' + vp.primary_slot_count + ' slots aligned'];
        if (vp.missing_slots.length) bits.push('missing slots: ' + vp.missing_slots.map(x => 's' + x).join(', '));
        if (vp.kind_shifts.length) bits.push(vp.kind_shifts.length + ' kind shift(s)');
        if (vp.path_diffs.length) bits.push(vp.path_diffs.length + ' path diff(s)');
        if (vp.extras.length) bits.push('+' + vp.extras.length + ' extra element(s)');
        card.appendChild(el_('div', 'gvs', 'Diff vs Group ' + (vp.primary_group + 1) + ': ' + bits.join(' · ')));
      }

      const body = el_('div', 'gbody');
      const {wrap: bpWrap, setHi} = buildBlueprint(setIdx, dg);
      body.appendChild(bpWrap);

      const main = el_('div', 'gmain');

      // 1. Common structure & generalized elements table
      const stSec = el_('div', 'gsec');
      stSec.appendChild(el_('h4', '', 'Common structure & generalized elements (' + dg.slots.length + ' slots)'));
      const tb = el_('table', 'gtable');
      const hdr = el_('tr');
      ['Slot', 'Role', 'Kind(s)', 'Cards', 'Example', 'Generalized path / selector', 'Label'].forEach(h => hdr.appendChild(el_('th', '', h)));
      tb.appendChild(hdr);
      let shownRows = 0;
      dg.blocks.forEach(blk => {
        const visibleSlots = blk.slots.filter(si => !onlyAnom || dg.slots[si].stability !== 'core');
        if (!visibleSlots.length) return;
        const br = el_('tr', 'blkrow');
        const btd = el_('td'); btd.colSpan = 7;
        btd.textContent = 'Block ' + blk.index + ': ' + (blk.pattern || '(card root)') + (blk.exact ? '' : '  [generalized; dropped ' + blk.dropped.join(' ') + ']');
        br.appendChild(btd); tb.appendChild(br);

        blk.slots.forEach(si => {
          const sl = dg.slots[si];
          const tr = el_('tr');
          if (onlyAnom && sl.stability === 'core') tr.classList.add('hide');
          else shownRows++;
          tr.dataset.bpKey = 'slot:' + setIdx + ':' + dg.group + ':' + sl.slot;
          tr.addEventListener('mouseenter', () => setHi('slot', String(sl.slot), true));
          tr.addEventListener('mouseleave', () => setHi('slot', String(sl.slot), false));

          tr.appendChild(el_('td', '', 's' + sl.slot));
          const rtd = el_('td'); rtd.appendChild(el_('span', 'badge b-lbl', sl.role)); tr.appendChild(rtd);

          const kEntries = Object.entries(sl.kinds);
          const ktd = el_('td', '', kEntries.length === 1 ? sl.kind : kEntries.map(([k, v]) => k + '(' + v + ')').join(' | '));
          tr.appendChild(ktd);

          const ftd = el_('td');
          ftd.appendChild(stabilityBadge(sl));
          if (sl.missing_cards.length) {
            ftd.appendChild(el_('div', 'varline', 'missing: ' + cardListStr(sl.missing_cards)));
          }
          tr.appendChild(ftd);

          const etd = el_('td', 'ex-cell');
          const ex = slotExamples(dg, sl);
          if (!ex.primary) {
            etd.appendChild(el_('span', 'varline', '—'));
          } else {
            etd.appendChild(el_('div', 'ex-val', clipText(ex.primary, 48)));
            if (ex.others.length) {
              const more = ex.others.slice(0, 2).map(o => 'c' + o.card + ': ' + clipText(o.val, 24)).join(' · ')
                + (ex.others.length > 2 ? ' (+' + (ex.others.length - 2) + ' more)' : '');
              etd.appendChild(el_('div', 'varline', more));
            }
            etd.title = ex.all.map(x => 'c' + x.card + ': ' + x.val).join('\n');
          }
          tr.appendChild(etd);

          const ptd = el_('td');
          ptd.appendChild(el_('code', '', sl.pattern || '(card)'));
          if (!sl.exact) {
            if (sl.dropped.length) ptd.appendChild(el_('div', 'varline', 'dropped: ' + sl.dropped.join(' ')));
            sl.variants.forEach(v => ptd.appendChild(el_('div', 'varline', cardListStr(v.cards) + ': ' + v.path)));
          }
          tr.appendChild(ptd);

          tr.appendChild(el_('td', '', sl.label !== null ? '← s' + sl.label : '—'));
          tb.appendChild(tr);
        });
      });
      if (onlyAnom && !shownRows) {
        const er = el_('tr');
        const etd = el_('td', 'varline', 'All slots in this group are core invariant (uncheck "only generalized / anomalous slots" to view).');
        etd.colSpan = 7; er.appendChild(etd); tb.appendChild(er);
      }
      stSec.appendChild(tb);
      main.appendChild(stSec);

      // 2. Anomalies section
      const anSec = el_('div', 'gsec');
      anSec.appendChild(el_('h4', '', 'Anomalies (' + dg.anomalies.length + ')'));
      if (!dg.anomalies.length) {
        anSec.appendChild(el_('span', 'badge b-ok', 'No internal anomalies — all ' + dg.cards.length + ' card(s) share the exact same structure and paths.'));
      } else {
        const al = el_('div', 'anom-list');
        const LABELS = {missing_slot: 'MISSING', extra_element: 'EXTRA', kind_shift: 'KIND SHIFT', path_variant: 'PATH DRIFT', card_shape: 'CARD SHAPE'};
        dg.anomalies.forEach(an => {
          const item = el_('div', 'anom-item ' + an.type);
          if (an.slot !== null) {
            item.dataset.bpKey = 'slot:' + setIdx + ':' + dg.group + ':' + an.slot;
            item.addEventListener('mouseenter', () => setHi('slot', String(an.slot), true));
            item.addEventListener('mouseleave', () => setHi('slot', String(an.slot), false));
          } else if (an.type === 'extra_element') {
            const xi = dg.extras.findIndex(e => e.kind === an.kind && e.path === an.path);
            if (xi >= 0) {
              item.dataset.bpKey = 'extra:' + setIdx + ':' + dg.group + ':' + xi;
              item.addEventListener('mouseenter', () => setHi('extra', String(xi), true));
              item.addEventListener('mouseleave', () => setHi('extra', String(xi), false));
            }
          }
          const bClass = an.type === 'missing_slot' ? 'b-opt' : an.type === 'kind_shift' ? 'b-rare' : an.type === 'path_variant' ? 'b-gen' : 'b-ext';
          item.appendChild(el_('span', 'badge ' + bClass, LABELS[an.type] || an.type));
          item.appendChild(document.createTextNode(' ' + an.detail));
          if (an.type === 'extra_element') {
            const exObj = dg.extras.find(e => e.kind === an.kind && e.path === an.path);
            const exTxt = exObj ? (exObj.nodes || []).map(k => (D.examples || {})[String(k)]).find(Boolean) : '';
            if (exTxt) item.appendChild(el_('span', 'varline', ' · example: ' + JSON.stringify(clipText(exTxt, 48))));
          }
          al.appendChild(item);
        });
        anSec.appendChild(al);
      }
      main.appendChild(anSec);

      // 3. Picker generalization hints & per-card notes
      const htSec = el_('div', 'gsec');
      htSec.appendChild(el_('h4', '', 'Target HTML picker generalization'));
      const ul = el_('ul', 'hint-list');
      dg.hints.forEach(h => ul.appendChild(el_('li', '', h.detail)));
      htSec.appendChild(ul);
      main.appendChild(htSec);

      const csSec = el_('div', 'gsec');
      csSec.appendChild(el_('h4', '', 'Per-card status'));
      const strip = el_('div', 'cstrip');
      dg.card_notes.forEach(cn => {
        const sp = el_('span', 'cnote ' + (cn.clean ? 'clean' : 'anom'),
          'c' + cn.card + (cn.card === dg.ref ? ' (ref)' : '') + ': ' + (cn.clean ? 'clean (' + cn.nodes + ' nodes)' : cn.notes.join('; ')));
        strip.appendChild(sp);
      });
      csSec.appendChild(strip);
      main.appendChild(csSec);

      body.appendChild(main);
      card.appendChild(body);
      root.appendChild(card);
    });
  });
}

(function initGroupTabBadge() {
  let g = 0, a = 0;
  D.sets.forEach(s => {
    if (s.match && s.match.decoded_groups) {
      g += s.match.decoded_groups.length;
      s.match.decoded_groups.forEach(dg => { a += dg.anomalies.length; });
    }
  });
  const cnt = document.getElementById('tab-groups-cnt');
  if (g) cnt.textContent = '(' + g + ' grp' + (g > 1 ? 's' : '') + (a ? ' · ' + a + ' anom' : '') + ')';
})();
document.getElementById('showbp').addEventListener('change', e => {
  document.querySelectorAll('.gsvg-box').forEach(el => el.classList.toggle('off', !e.target.checked));
});
document.getElementById('onlyanom').addEventListener('change', () => { if (curTab === 'groups') renderGroupTab(); });
// ── Diff tab (card_tiers.py) ────────────────────────────────────────────────
const TIER_COL = {exact: '#2f9e44', slight: '#f08c00', off: '#e03131'};
const MARK_COL = {same: '#868e96', moved: '#f08c00', extra: '#1971c2', kind: '#ae3ec9', path: '#ae3ec9'};
function diffItems(d) {
  const out = [];
  d.missing.forEach(m => out.push(['missing', m.kind + ' @ ' + (m.path || '.')]));
  d.extra.forEach(e => out.push(['extra', e.kind + ' @ ' + (e.path || '.')]));
  d.kind.forEach(k => out.push(['kind', k.from + ' → ' + k.to + ' @ ' + (k.path || '.') + (k.to_path !== k.path ? ' → ' + (k.to_path || '.') : '')]));
  d.path.forEach(p => out.push(['path', p.kind + ': ' + (p.from || '.') + ' → ' + (p.to || '.')]));
  d.moved.forEach(m => out.push(['moved', m.kind + ' @ ' + (m.path || '.') + ' by ' + m.by[0] + ', ' + m.by[1] + ' px']));
  return out;
}
function diffDrawing(dr) {
  const maxW = 260, sc = Math.min(1, maxW / Math.max(1, dr.w), 200 / Math.max(1, dr.h));
  const s = svgEl('svg', {width: Math.max(20, Math.round(dr.w * sc)), height: Math.max(20, Math.round(dr.h * sc)),
                          viewBox: '0 0 ' + Math.max(1, dr.w) + ' ' + Math.max(1, dr.h)});
  s.appendChild(svgEl('rect', {x: 0, y: 0, width: Math.max(1, dr.w), height: Math.max(1, dr.h), fill: '#fff', stroke: '#868e96', 'stroke-width': 1 / sc}));
  dr.missing.forEach(b => s.appendChild(svgEl('rect', {x: b[0], y: b[1], width: Math.max(1, b[2]), height: Math.max(1, b[3]),
    fill: 'none', stroke: '#e03131', 'stroke-width': 2 / sc, 'stroke-dasharray': (5 / sc) + ' ' + (3 / sc)})));
  dr.leaves.forEach(b => { const c = MARK_COL[b[4]] || '#868e96';
    const r = svgEl('rect', {x: b[0], y: b[1], width: Math.max(1, b[2]), height: Math.max(1, b[3]), fill: c,
      'fill-opacity': b[4] === 'same' ? .25 : .35, stroke: c, 'stroke-width': 1.5 / sc});
    const t = svgEl('title', {}); t.textContent = b[4]; r.appendChild(t); s.appendChild(r); });
  return s;
}
function renderDiffTab() {
  const root = document.getElementById('diffs');
  if (root.dataset.done) return;
  root.dataset.done = '1';
  const sets = D.sets.map((s, i) => ({s, i})).filter(x => x.s.tiers);
  if (!sets.length) {
    root.appendChild(el_('div', 'how', D.sets.length ? 'No diff data (run shape_map.py without --no-match).' : 'No record sets detected on this page.'));
    return;
  }
  const tot = {exact: 0, slight: 0, off: 0};
  sets.forEach(({s}) => { for (const k in tot) tot[k] += s.tiers.counts[k]; });
  const sum = el_('div', 'gsum');
  [sets.length + ' set(s)', tot.exact + ' exact', tot.slight + ' slight', tot.off + ' off'].forEach(t => sum.appendChild(el_('span', 'gpill', t)));
  sum.appendChild(el_('span', 'meta', 'slight when score ≥ ' + sets[0].s.tiers.slight_min + ' % · corner tolerance ' + sets[0].s.tiers.tol + ' px'));
  root.appendChild(sum);
  sets.forEach(({s, i}) => {
    const T = s.tiers, col = PAL[i % PAL.length];
    const card = el_('div', 'gcard'); card.style.borderLeftColor = col;
    const head = el_('div', 'ghead');
    const ht = el_('div');
    ht.appendChild(el_('span', 'title', 'Set ' + i + ' · ' + s.tail));
    ht.appendChild(el_('div', 'sub', s.layout.kind + ' · ' + T.cards.length + ' cards · ' + T.variants.length + ' variant(s) · kept ' + T.kept.length));
    head.appendChild(ht);
    const pills = el_('div');
    ['exact', 'slight', 'off'].forEach(k => { const p = el_('span', 'gpill', T.counts[k] + ' ' + k);
      p.style.borderColor = TIER_COL[k]; p.style.color = TIER_COL[k]; pills.appendChild(p); });
    const onMap = el_('button', 'gpill btn', 'show on map');
    onMap.addEventListener('click', () => { switchTab('map'); sel = i; apply(); highlight([], col); });
    pills.appendChild(onMap);
    head.appendChild(pills);
    card.appendChild(head);
    T.variants.forEach((v, vi) => {
      const isMain = vi === T.main, tc = TIER_COL[v.tier];
      const row = el_('div', 'gbody'); row.style.borderTop = '1px dashed var(--line)'; row.style.padding = '8px 0';
      const box = el_('div', 'gsvg-box'); box.appendChild(diffDrawing(v.draw)); row.appendChild(box);
      const main = el_('div', 'gmain');
      const h = el_('div'); h.style.fontWeight = 600;
      const tag = el_('span', 'chip', isMain ? 'main · exact' : v.tier); tag.style.borderColor = tc; tag.style.color = tc;
      h.appendChild(tag);
      h.appendChild(document.createTextNode(' v' + vi + ' · ' + v.cards.length + ' card(s) · ' + v.leaves + ' leaves · ' + v.score.toFixed(1) + ' %'));
      main.appendChild(h);
      const cs = el_('div', 'found', 'cards: ' + v.cards.map(k => 'c' + s.members.indexOf(k)).join(', '));
      cs.style.cursor = 'pointer'; cs.title = 'light these cards on the map';
      cs.addEventListener('click', () => { switchTab('map'); sel = i; apply(); highlight(v.cards, tc); });
      main.appendChild(cs);
      const items = diffItems(v.diff);
      if (isMain) main.appendChild(el_('div', 'found', 'the reference every other variant is diffed against'));
      else if (!items.length) main.appendChild(el_('div', 'found', 'no change'));
      else {
        const tb = el_('table', 'gtable');
        const hr = el_('tr'); ['change', 'what'].forEach(t => hr.appendChild(el_('th', '', t))); tb.appendChild(hr);
        items.forEach(([k, txt]) => { const tr = el_('tr'); const td = el_('td', '', k);
          td.style.color = k === 'missing' ? '#e03131' : (MARK_COL[k] || ''); td.style.fontWeight = 600;
          tr.appendChild(td); tr.appendChild(el_('td', '', txt)); tb.appendChild(tr); });
        main.appendChild(tb);
      }
      row.appendChild(main);
      card.appendChild(row);
    });
    root.appendChild(card);
  });
}
(function initDiffTabBadge() {
  let sl = 0, off = 0;
  D.sets.forEach(s => { if (s.tiers) { sl += s.tiers.counts.slight; off += s.tiers.counts.off; } });
  if (sl || off) document.getElementById('tab-diff-cnt').textContent = '(' + sl + ' slight · ' + off + ' off)';
})();
try { const t = localStorage.getItem('shape_map_tab'); if (t === 'gstruct' || t === 'groups' || t === 'diff') switchTab(t); } catch (e) {}
</script>
</body>
</html>
"""

if __name__ == "__main__":
    raise SystemExit(main())
