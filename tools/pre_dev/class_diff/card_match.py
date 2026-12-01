"""
tools/pre_dev/class_diff/card_match.py - PRE-DEV: how alike the cards of one record set are, node by node
========================================================================================================
shape_map.py finds record sets: 2+ containers of one shape (the cards). This module looks inside them.

Each card is cut into its leaves (shape_map's drawn texts, plus drawn boxes that hold no drawn text, such
as an icon button), in page order. Every leaf gets
  kind   what it is: a control (button, link, edit, combo, check, radio, image) or, for plain text, the
         value type from core/sdis/labels.value_type (text, number, date, period, amount, code, ...).
  path   its place inside the card: its key below the card's key, without [n] counters.

Two cards are compared in layers. Each layer gives a percentage:
  1 composition  how many nodes of each kind: sum over kinds of min(count A, count B) / max(nodes A, nodes B).
                 Same number of nodes and the same kinds = 100 %.
  2 adjacency    the leaves are aligned in page order (longest common subsequence, a pair needs the same
                 kind; same kind and same path is preferred). Each aligned pair scores 1/3 each for:
                 the same path, the left neighbours aligned to each other, the right neighbours aligned to
                 each other (no neighbour on both sides counts as aligned). Sum of pair scores /
                 max(nodes A, nodes B). A node without a partner scores 0.
  overall        the mean of the layers (equal weights; PROVISIONAL, not measured). LAYERS lists the layers,
                 so a further one is one more function and one more entry.

match_groups() puts the cards of one set in groups: two cards whose pair is >= GROUP_MIN are linked, and a
group is every card reached over links (0-2 and 2-5 linked: 0, 2 and 5 are one group).

structure() reads the cards of one set together: the card that matches the others best (the medoid) is the
reference; every other card is aligned to it. Each reference leaf becomes a slot with the number of cards
it was found in and whether its text is the same in all of them (template: a label) or differs (data: a
value). A value slot's label is the nearest same-text slot before it in the same block (the card's direct
child it sits in). Leaves no reference leaf took are extra slots, grouped by (kind, path). Every slot and
extra also lists its node indexes (a slot: one per card, None where the card lacks it), so a picker can
light the same slot in every card (render.py --cards).

group_structure() does the same for the cards of one match group and places it: every slot gets a
generalized box (the lower median of x, y, w and h over the group's cards, relative to the card) and a
jitter (how far the cards' copies stray from it). shape_map.py draws it as the group's generalized card.

Texts are compared in memory only. Nothing returned holds a text: kinds, paths, counts, percentages and
node indexes.
Deterministic: the same input gives the same output.
"""

import re
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

_REPO = str(Path(__file__).resolve().parents[3])
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from core.sdis.keys import path_of  # noqa: E402
from core.sdis.labels import value_type  # noqa: E402

CONTROL_KIND = {"Button": "button", "SplitButton": "button", "MenuItem": "button", "Hyperlink": "link",
                "Edit": "edit", "ComboBox": "combo", "CheckBox": "check", "RadioButton": "radio",
                "Image": "image"}


# ── leaves ────────────────────────────────────────────────────────────────────

def _kind(n: Dict[str, Any], nodes: List[Dict[str, Any]]) -> str:
    """A leaf's kind: the control it is or sits in (a text inside a link is a link), else its value type."""
    if n["type"] in CONTROL_KIND:
        return CONTROL_KIND[n["type"]]
    if n.get("link"):
        return "link"
    p, hops = n["p"], 0
    while p >= 0 and hops < 3:                 # text drawn by the label inside a button or a check box
        t = nodes[p]["type"]
        if t in ("Button", "SplitButton", "CheckBox", "RadioButton"):
            return CONTROL_KIND[t]
        p, hops = nodes[p]["p"], hops + 1
    return value_type(n["text"]) if n["text"] else n["type"].lower()


def _strip(key: str) -> str:
    return re.sub(r"\[\d+\]", "", key)


def card_leaves(card: int, nodes: List[Dict[str, Any]], flat: List[Dict[str, Any]],
                kids: Dict[int, List[int]]) -> List[Dict[str, Any]]:
    """The card's leaves in page order: kind, path below the card, block (the card's direct child holding
    the leaf), text (memory only) and node index."""
    base = path_of(flat[card]["key"]) if card < len(flat) else ""
    out: List[Dict[str, Any]] = []

    def drawn_below(i):
        return any(nodes[c]["text_drawn"] or nodes[c]["box_drawn"] or drawn_below(c) for c in kids.get(i, ()))

    def walk(i, block):
        for c in kids.get(i, ()):
            n = nodes[c]
            b = c if block is None else block
            if n["text_drawn"] or (n["box_drawn"] and not drawn_below(c)):
                key = path_of(flat[c]["key"]) if c < len(flat) else ""
                rel = key[len(base):].lstrip(" /") if key.startswith(base) else key
                out.append({"k": c, "kind": _kind(n, nodes), "path": _strip(rel), "block": b,
                            "text": " ".join(n["text"].split())})
            walk(c, b)
    walk(card, None)
    return out


# ── layers ────────────────────────────────────────────────────────────────────

def composition(a: List[Dict[str, Any]], b: List[Dict[str, Any]]) -> float:
    """Layer 1: node counts per kind."""
    if not a and not b:
        return 1.0
    ca: Dict[str, int] = {}
    cb: Dict[str, int] = {}
    for x in a:
        ca[x["kind"]] = ca.get(x["kind"], 0) + 1
    for x in b:
        cb[x["kind"]] = cb.get(x["kind"], 0) + 1
    shared = sum(min(v, cb.get(k, 0)) for k, v in ca.items())
    return shared / max(len(a), len(b))


def align(a: List[Dict[str, Any]], b: List[Dict[str, Any]]) -> List[Tuple[int, int]]:
    """Longest common subsequence of the two leaf lists: a pair needs the same kind (1 point), the same
    kind and path scores 2. Ties go to the earlier pair in a (fixed back-track order)."""
    na, nb = len(a), len(b)
    S = [[0] * (nb + 1) for _ in range(na + 1)]
    for i in range(na - 1, -1, -1):
        for j in range(nb - 1, -1, -1):
            best = max(S[i + 1][j], S[i][j + 1])
            if a[i]["kind"] == b[j]["kind"]:
                best = max(best, S[i + 1][j + 1] + (2 if a[i]["path"] == b[j]["path"] else 1))
            S[i][j] = best
    pairs, i, j = [], 0, 0
    while i < na and j < nb:
        if a[i]["kind"] == b[j]["kind"] and S[i][j] == S[i + 1][j + 1] + (2 if a[i]["path"] == b[j]["path"] else 1):
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif S[i][j] == S[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs


def adjacency(a: List[Dict[str, Any]], b: List[Dict[str, Any]],
              pairs: Optional[List[Tuple[int, int]]] = None) -> float:
    """Layer 2: aligned nodes whose path and both neighbours agree."""
    if not a and not b:
        return 1.0
    if pairs is None:
        pairs = align(a, b)
    to_b = dict(pairs)

    def side(i, j, d):
        ni, nj = i + d, j + d
        a_out, b_out = not (0 <= ni < len(a)), not (0 <= nj < len(b))
        if a_out or b_out:
            return 1.0 if a_out and b_out else 0.0
        return 1.0 if to_b.get(ni) == nj else 0.0

    total = sum((float(a[i]["path"] == b[j]["path"]) + side(i, j, -1) + side(i, j, 1)) / 3 for i, j in pairs)
    return total / max(len(a), len(b))


LAYERS: List[Tuple[str, Callable[[List[Dict[str, Any]], List[Dict[str, Any]]], float]]] = [
    ("composition", composition),
    ("adjacency", adjacency),
]


def compare(a: List[Dict[str, Any]], b: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Every layer's percentage and the overall one (whole percents, one decimal)."""
    layers = {name: round(100 * fn(a, b), 1) for name, fn in LAYERS}
    return {"layers": layers, "overall": round(sum(layers.values()) / len(layers), 1)}


CONTROLS = frozenset(CONTROL_KIND.values())


def structural(leaves: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The leaves with every plain text read as one kind ("text"): a field whose value is a date and one
    whose value is a name are the same structure. Controls keep their kind."""
    return [x if x["kind"] in CONTROLS or not x["text"] else {**x, "kind": "text"} for x in leaves]


def structural_score(a: List[Dict[str, Any]], b: List[Dict[str, Any]], floor: float = 0.0) -> float:
    """compare()'s overall percentage on structural leaves (pass structural() lists). Adjacency never
    exceeds composition, so a pair whose composition alone is under floor is returned without aligning."""
    comp = 100 * composition(a, b)
    if comp < floor:
        return round(comp / len(LAYERS), 1)
    return compare(a, b)["overall"]


# ── a record set ──────────────────────────────────────────────────────────────

def structure(leaves: List[List[Dict[str, Any]]], ref: int) -> Dict[str, Any]:
    """The shared structure: reference card's leaves as slots, found-in counts, same/differs, labels, extras."""
    R = leaves[ref]
    n = len(leaves)
    found: List[List[Optional[int]]] = [[None] * n for _ in R]     # slot -> card -> leaf index
    for s in range(len(R)):
        found[s][ref] = s
    extras: Dict[Tuple[str, str], List[Tuple[int, int]]] = {}      # (kind, path) -> [(card, node)]
    for c, L in enumerate(leaves):
        if c == ref:
            continue
        pairs = align(R, L)
        for s, j in pairs:
            found[s][c] = j
        taken = {j for _, j in pairs}
        for j, x in enumerate(L):
            if j not in taken:
                extras.setdefault((x["kind"], x["path"]), []).append((c, x["k"]))
    slots = []
    for s, x in enumerate(R):
        texts = [leaves[c][j]["text"] for c, j in enumerate(found[s]) if j is not None]
        k = len(texts)
        text = "same" if k >= 2 and len(set(texts)) == 1 else ("differs" if k >= 2 else "one card")
        slots.append({"slot": s, "kind": x["kind"], "path": x["path"], "found": k, "of": n, "text": text,
                      "block": x["block"], "role": "label" if text == "same" else ("value" if text == "differs" else "?"),
                      "label": None,
                      "nodes": [leaves[c][j]["k"] if j is not None else None for c, j in enumerate(found[s])]})
    for s, sl in enumerate(slots):                  # a value's label: nearest same-text slot before it, same block
        if sl["role"] != "value":
            continue
        for t in range(s - 1, -1, -1):
            if slots[t]["block"] != sl["block"]:
                break
            if slots[t]["role"] == "label":
                sl["label"] = t
                break
    blocks = []
    for sl in slots:
        if not blocks or blocks[-1]["block"] != sl["block"]:
            blocks.append({"block": sl["block"], "slots": []})
        blocks[-1]["slots"].append(sl["slot"])
    ext = [{"kind": k, "path": p, "cards": sorted({c for c, _ in cs}), "count": len(cs),
            "nodes": [nk for _, nk in cs], "node_cards": [c for c, _ in cs]}
           for (k, p), cs in sorted(extras.items())]
    return {"ref": ref, "slots": slots, "blocks": [b["slots"] for b in blocks], "extras": ext,
            "labels": sum(sl["role"] == "label" for sl in slots), "values": sum(sl["role"] == "value" for sl in slots),
            "always": sum(sl["found"] == n for sl in slots)}


GROUP_MIN = 50.0       # PROVISIONAL: two cards of one set are in one match group when their pair matches
                        # this much (compare()'s overall, percent)

_DATA_TEXT_KINDS = frozenset({
    "text", "number", "amount", "date", "period", "code", "alphanumeric",
    "email", "phone", "percentage", "yes/no", "sentence",
})


def _rel_path(node_idx: int, card_idx: int, flat: List[Dict[str, Any]]) -> str:
    """Stripped key of node_idx relative to card_idx."""
    base = path_of(flat[card_idx]["key"]) if card_idx < len(flat) else ""
    key = path_of(flat[node_idx]["key"]) if node_idx < len(flat) else ""
    rel = key[len(base):].lstrip(" /") if base and key.startswith(base) else key
    return _strip(rel)


def _card_shape_step(card_idx: int, flat: List[Dict[str, Any]]) -> str:
    """The card container's own key step (type, id, classes), stripped of [n] counters."""
    key = path_of(flat[card_idx]["key"]) if card_idx < len(flat) else ""
    return _strip(key.rsplit(" / ", 1)[-1]) if key else ""


def _parse_step(step: str) -> Tuple[str, str, Tuple[str, ...]]:
    """Parse 'Group#id.cls1 cls2' (keys.py format) or 'Group#id.cls1.cls2' into (type, id, classes)."""
    if not step:
        return ("", "", ())
    first_dot = step.find(".")
    first_hash = step.find("#")
    cuts = [i for i in (first_dot, first_hash) if i >= 0]
    typ = step[:min(cuts)] if cuts else step
    rest = step[len(typ):]
    aid = ""
    classes: List[str] = []
    if rest:
        for tok in re.findall(r"[#.][^#.]+", rest):
            if tok.startswith("#") and not aid:
                aid = tok[1:].strip()
            elif tok.startswith("."):
                classes.extend(tok[1:].split())
    return (typ, aid, tuple(classes))


def _format_step(typ: str, aid: str, classes: Tuple[str, ...]) -> str:
    out = typ
    if aid:
        out += "#" + aid
    if classes:
        out += "." + " ".join(classes)
    return out


def _loose_path(path: str) -> str:
    """Strip #id and .classes from every step in a path, keeping element types only."""
    if not path:
        return ""
    return " / ".join(_parse_step(s)[0] for s in path.split(" / "))


def _generalize_steps(step_lists: List[List[str]]) -> Tuple[str, List[str], str]:
    """Generalize equal-length step lists into (pattern, dropped_tokens, mode)."""
    out_steps: List[str] = []
    dropped: List[str] = []
    changed = False
    for pos in range(len(step_lists[0])):
        parsed = [_parse_step(steps[pos]) for steps in step_lists]
        typ = parsed[0][0]
        ids = [p[1] for p in parsed]
        aid = ids[0] if len(set(ids)) == 1 else ""
        if len(set(ids)) > 1:
            changed = True
            for x in sorted(set(ids)):
                if x:
                    dropped.append("#" + x)
        cls_sets = [set(p[2]) for p in parsed]
        common = set.intersection(*cls_sets)
        ordered_common = tuple(c for c in parsed[0][2] if c in common)
        all_cls = set.union(*cls_sets)
        if all_cls != common:
            changed = True
            for c in sorted(all_cls - common):
                dropped.append("." + c)
        out_steps.append(_format_step(typ, aid, ordered_common))
    return (" / ".join(out_steps), sorted(set(dropped)), "class_generalized" if changed else "exact")


def _generalize_paths(paths: List[str]) -> Dict[str, Any]:
    """Generalize a list of element paths into a canonical pattern, dropped tokens, and loose path."""
    if not paths:
        return {"pattern": "", "exact": True, "loose": "", "dropped": [], "mode": "exact"}
    uniq = list(dict.fromkeys(paths))
    loose = _loose_path(uniq[0])
    if len(uniq) == 1:
        return {"pattern": uniq[0], "exact": True, "loose": loose, "dropped": [], "mode": "exact"}
    step_lists = [p.split(" / ") if p else [] for p in uniq]
    if len({len(s) for s in step_lists}) == 1 and step_lists[0]:
        types_per_pos = [{_parse_step(s[pos])[0] for s in step_lists} for pos in range(len(step_lists[0]))]
        if all(len(t) == 1 for t in types_per_pos):
            pattern, dropped, mode = _generalize_steps(step_lists)
            return {"pattern": pattern, "exact": False, "loose": loose, "dropped": dropped, "mode": mode}

    # Wrapper or structural length difference: align step types by LCS from the first variant.
    base = step_lists[0]
    base_types = [_parse_step(s)[0] for s in base]
    kept = list(range(len(base)))
    # Track gaps before first kept index (pos 0), between kept[k] and kept[k+1] (pos k+1), and after last.
    gap_slots: set = set()
    for other in step_lists[1:]:
        o_types = [_parse_step(s)[0] for s in other]
        na, nb = len(kept), len(o_types)
        dp = [[0] * (nb + 1) for _ in range(na + 1)]
        for i in range(na - 1, -1, -1):
            for j in range(nb - 1, -1, -1):
                dp[i][j] = max(dp[i + 1][j], dp[i][j + 1])
                if base_types[kept[i]] == o_types[j]:
                    dp[i][j] = max(dp[i][j], dp[i + 1][j + 1] + 1)
        new_kept = []
        matched_o = []
        i, j = 0, 0
        while i < na and j < nb:
            if base_types[kept[i]] == o_types[j] and dp[i][j] == dp[i + 1][j + 1] + 1:
                new_kept.append(kept[i])
                matched_o.append(j)
                i, j = i + 1, j + 1
            elif dp[i][j] == dp[i + 1][j]:
                i += 1
            else:
                j += 1
        kept = new_kept
        if matched_o:
            if matched_o[0] > 0:
                gap_slots.add(("before", kept[0]))
            for idx in range(len(matched_o) - 1):
                if matched_o[idx + 1] > matched_o[idx] + 1:
                    gap_slots.add(("between", kept[idx], kept[idx + 1]))
            if matched_o[-1] < nb - 1:
                gap_slots.add(("after", kept[-1]))

    dropped_tokens: List[str] = []
    if kept and all(len(s) > 0 for s in step_lists):
        per_variant_tokens = []
        for steps in step_lists:
            toks = set()
            for st in steps:
                _, aid, clss = _parse_step(st)
                if aid:
                    toks.add("#" + aid)
                for c in clss:
                    toks.add("." + c)
            per_variant_tokens.append(toks)
        shared_toks = set.intersection(*per_variant_tokens)
        all_toks = set.union(*per_variant_tokens)
        dropped_tokens = sorted(all_toks - shared_toks)
        refined = []
        prev = -1
        for ki in kept:
            if prev == -1 and (ki > 0 or ("before", ki) in gap_slots):
                refined.append("...")
            elif prev >= 0 and (ki > prev + 1 or ("between", prev, ki) in gap_slots):
                refined.append("...")
            typ, aid, clss = _parse_step(base[ki])
            kept_aid = aid if aid and ("#" + aid) in shared_toks else ""
            kept_cls = tuple(c for c in clss if ("." + c) in shared_toks)
            refined.append(_format_step(typ, kept_aid, kept_cls))
            prev = ki
        if kept[-1] < len(base) - 1 or ("after", kept[-1]) in gap_slots:
            refined.append("...")
        aligned_steps = refined
    else:
        aligned_steps = []
    pattern = " / ".join(aligned_steps) if aligned_steps else loose
    return {"pattern": pattern, "exact": False, "loose": loose, "dropped": dropped_tokens,
            "mode": "wrapper_generalized"}


def _compatible_kind_shift(k1: str, k2: str) -> bool:
    """True when two different leaf kinds represent the same kind of element shifted in value shape
    (e.g. 'date' in most cards vs 'text' like 'Pending' in one card)."""
    return k1 != k2 and k1 in _DATA_TEXT_KINDS and k2 in _DATA_TEXT_KINDS


def _pass2_kind_shifts(R: List[Dict[str, Any]], L: List[Dict[str, Any]],
                       pairs: List[Tuple[int, int]],
                       bpath_r: List[str], bpath_l: List[str]) -> List[Tuple[int, int, str]]:
    """Between consecutive Pass-1 aligned anchors, pair remaining unmatched leaves that sit at the
    same element path (or same loose path in the same block) with a compatible value-kind shift."""
    anchors = [(-1, -1)] + pairs + [(len(R), len(L))]
    extra_pairs: List[Tuple[int, int, str]] = []
    for (s0, j0), (s1, j1) in zip(anchors, anchors[1:]):
        rs = list(range(s0 + 1, s1))
        js = list(range(j0 + 1, j1))
        if not rs or not js:
            continue
        used_j = set()
        used_s = set()
        # First pass inside the gap: exact path match.
        last_j = -1
        for s in rs:
            for j in js:
                if j <= last_j or j in used_j:
                    continue
                if R[s]["path"] == L[j]["path"] and _compatible_kind_shift(R[s]["kind"], L[j]["kind"]):
                    extra_pairs.append((s, j, "kind_shift"))
                    used_s.add(s)
                    used_j.add(j)
                    last_j = j
                    break
        # Second pass inside the gap: same loose path and same relative block path.
        last_j = -1
        for s in rs:
            if s in used_s:
                continue
            ls = _loose_path(R[s]["path"])
            for j in js:
                if j <= last_j or j in used_j:
                    continue
                if (_loose_path(L[j]["path"]) == ls and bpath_r[s] == bpath_l[j]
                        and _compatible_kind_shift(R[s]["kind"], L[j]["kind"])):
                    extra_pairs.append((s, j, "path_kind_shift"))
                    used_s.add(s)
                    used_j.add(j)
                    last_j = j
                    break
    return extra_pairs


def _rel_box(node_idx: int, card_idx: int, nodes: List[Dict[str, Any]]) -> List[int]:
    """[dx, dy, w, h] of node_idx relative to card_idx's top-left corner."""
    cr = nodes[card_idx].get("rect") or [0, 0, 0, 0]
    nr = nodes[node_idx].get("rect") or [0, 0, 0, 0]
    return [nr[0] - cr[0], nr[1] - cr[1], nr[2], nr[3]]


def _within_group_overall(g_cards: List[int], pairs: Dict[str, Dict[str, Any]]) -> float:
    if len(g_cards) < 2:
        return 100.0
    vals = [pairs[f"{min(a, b)}-{max(a, b)}"]["overall"]
            for idx, a in enumerate(g_cards) for b in g_cards[idx + 1:]]
    return round(sum(vals) / len(vals), 1) if vals else 100.0


def decode_group(g_idx: int, g_cards: List[int], leaves: List[List[Dict[str, Any]]],
                 members: List[int], nodes: List[Dict[str, Any]], flat: List[Dict[str, Any]],
                 pairs: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Decode one match group: common skeleton (blocks, generalized slots), 1-2 card anomalies
    (missing slots, extra elements, kind shifts, path drifts, card shape diffs), per-card notes,
    and generalization hints for the HTML picker. Returns kinds, paths, boxes, and indices only."""
    m = len(g_cards)
    if m > 1:
        def mean_in_grp(c: int) -> float:
            vals = [pairs[f"{min(c, o)}-{max(c, o)}"]["overall"] for o in g_cards if o != c]
            return sum(vals) / len(vals) if vals else 100.0
        g_ref = max(g_cards, key=lambda c: (round(mean_in_grp(c), 4), -c))
    else:
        g_ref = g_cards[0]

    R = leaves[g_ref]
    bpaths = [[_rel_path(x["block"], members[c], flat) for x in leaves[c]] for c in range(len(members))]
    slot_leaf: List[List[Optional[int]]] = [[None] * m for _ in R]
    slot_match: List[List[Optional[str]]] = [[None] * m for _ in R]
    ref_pos = g_cards.index(g_ref)
    for s in range(len(R)):
        slot_leaf[s][ref_pos] = s
        slot_match[s][ref_pos] = "exact"

    extras_raw: Dict[Tuple[str, str], List[Tuple[int, int]]] = {}
    for ci, c in enumerate(g_cards):
        if c == g_ref:
            continue
        L = leaves[c]
        p1 = align(R, L)
        taken_s = set()
        taken_j = set()
        for s, j in p1:
            slot_leaf[s][ci] = j
            slot_match[s][ci] = "exact" if R[s]["path"] == L[j]["path"] else "path_diff"
            taken_s.add(s)
            taken_j.add(j)
        p2 = _pass2_kind_shifts(R, L, p1, bpaths[g_ref], bpaths[c])
        for s, j, kind_flag in p2:
            slot_leaf[s][ci] = j
            slot_match[s][ci] = kind_flag
            taken_s.add(s)
            taken_j.add(j)
        for j, x in enumerate(L):
            if j not in taken_j:
                extras_raw.setdefault((x["kind"], x["path"]), []).append((c, x["k"]))

    # Card container shapes within the group
    card_shapes = [_card_shape_step(members[c], flat) for c in g_cards]
    shape_counts: Dict[str, List[int]] = {}
    for ci, sh in enumerate(card_shapes):
        shape_counts.setdefault(sh, []).append(g_cards[ci])
    dom_card_shape = max(shape_counts, key=lambda sh: (len(shape_counts[sh]), -shape_counts[sh][0])) if shape_counts else ""
    card_shape_gen = _generalize_paths(card_shapes)

    slots: List[Dict[str, Any]] = []
    block_order: List[int] = []
    block_slots: Dict[int, List[int]] = {}
    block_paths_seen: Dict[int, List[str]] = {}
    for s, x in enumerate(R):
        matched_entries = [(g_cards[ci], leaves[g_cards[ci]][j], slot_match[s][ci])
                           for ci, j in enumerate(slot_leaf[s]) if j is not None]
        found = len(matched_entries)
        texts = [lf["text"] for _, lf, _ in matched_entries]
        text_stat = "same" if found >= 2 and len(set(texts)) == 1 else ("differs" if found >= 2 else "one card")
        role = "label" if text_stat == "same" else ("value" if text_stat == "differs" else "?")

        kind_counts: Dict[str, int] = {}
        kind_cards: Dict[str, List[int]] = {}
        for c, lf, _ in matched_entries:
            kind_counts[lf["kind"]] = kind_counts.get(lf["kind"], 0) + 1
            kind_cards.setdefault(lf["kind"], []).append(c)
        primary_kind = max(kind_counts, key=lambda kd: (kind_counts[kd], kd == x["kind"], kd))
        kind_anoms = [{"kind": kd, "cards": cds} for kd, cds in sorted(kind_cards.items()) if kd != primary_kind]

        paths_seen = [lf["path"] for _, lf, _ in matched_entries]
        path_gen = _generalize_paths(paths_seen)
        path_cards: Dict[str, List[int]] = {}
        for c, lf, _ in matched_entries:
            path_cards.setdefault(lf["path"], []).append(c)
        dom_path = max(path_cards, key=lambda p: (len(path_cards[p]), p == x["path"], -path_cards[p][0]))
        path_variants = [{"path": p, "cards": cds} for p, cds in sorted(path_cards.items())]
        path_anoms = [{"path": p, "cards": cds} for p, cds in sorted(path_cards.items()) if p != dom_path]

        missing_cards = [g_cards[ci] for ci, j in enumerate(slot_leaf[s]) if j is None]
        if found == m:
            stability = "core" if path_gen["exact"] and len(kind_counts) == 1 else "generalized"
        elif m == 2 or found > m / 2:
            stability = "common"
        else:
            stability = "rare"

        b_id = x["block"]
        if b_id not in block_slots:
            block_order.append(b_id)
            block_slots[b_id] = []
            block_paths_seen[b_id] = []
        block_slots[b_id].append(s)
        for c, lf, _ in matched_entries:
            block_paths_seen[b_id].append(_rel_path(lf["block"], members[c], flat))

        slots.append({
            "slot": s,
            "kind": primary_kind,
            "kinds": dict(sorted(kind_counts.items())),
            "role": role,
            "found": found,
            "of": m,
            "stability": stability,
            "label": None,
            "block": b_id,
            "path": dom_path,
            "pattern": path_gen["pattern"],
            "exact": path_gen["exact"],
            "loose": path_gen["loose"],
            "dropped": path_gen["dropped"],
            "mode": path_gen["mode"],
            "variants": path_variants,
            "missing_cards": missing_cards,
            "kind_anomalies": kind_anoms,
            "path_anomalies": path_anoms,
            "box": _rel_box(x["k"], members[g_ref], nodes),
            "nodes": [leaves[g_cards[ci]][j]["k"] if j is not None else None for ci, j in enumerate(slot_leaf[s])],
        })

    for s, sl in enumerate(slots):
        if sl["role"] != "value":
            continue
        for t in range(s - 1, -1, -1):
            if slots[t]["block"] != sl["block"]:
                break
            if slots[t]["role"] == "label":
                sl["label"] = t
                break

    blocks = []
    for bi, b_id in enumerate(block_order):
        bgen = _generalize_paths(block_paths_seen[b_id] or [_rel_path(b_id, members[g_ref], flat)])
        blocks.append({
            "index": bi,
            "block": b_id,
            "path": block_paths_seen[b_id][0] if block_paths_seen[b_id] else "",
            "pattern": bgen["pattern"],
            "exact": bgen["exact"],
            "dropped": bgen["dropped"],
            "slots": block_slots[b_id],
        })

    extras = []
    for (kd, p), cs in sorted(extras_raw.items()):
        first_c, first_k = cs[0]
        extras.append({
            "kind": kd,
            "path": p,
            "loose": _loose_path(p),
            "cards": sorted({c for c, _ in cs}),
            "count": len(cs),
            "nodes": [nk for _, nk in cs],
            "node_cards": [c for c, _ in cs],
            "box": _rel_box(first_k, members[first_c], nodes),
        })

    # Anomalies list & per-card diagnostics
    anomalies: List[Dict[str, Any]] = []
    per_card: Dict[int, List[str]] = {c: [] for c in g_cards}

    for sh, cds in sorted(shape_counts.items()):
        if sh != dom_card_shape:
            anomalies.append({
                "type": "card_shape",
                "cards": cds,
                "slot": None,
                "kind": None,
                "path": sh,
                "pattern": card_shape_gen["pattern"],
                "detail": f"card container differs from {dom_card_shape} (cards {', '.join('c' + str(c) for c in cds)})",
            })
            for c in cds:
                per_card[c].append(f"card shape {sh}")

    for sl in slots:
        if sl["missing_cards"]:
            anomalies.append({
                "type": "missing_slot",
                "cards": sl["missing_cards"],
                "slot": sl["slot"],
                "kind": sl["kind"],
                "path": sl["path"],
                "pattern": sl["pattern"],
                "detail": f"slot {sl['slot']} ({sl['kind']}) present in {sl['found']}/{sl['of']} cards; missing in {', '.join('c' + str(c) for c in sl['missing_cards'])}",
            })
            for c in sl["missing_cards"]:
                per_card[c].append(f"missing s{sl['slot']} ({sl['kind']})")
        for ka in sl["kind_anomalies"]:
            anomalies.append({
                "type": "kind_shift",
                "cards": ka["cards"],
                "slot": sl["slot"],
                "kind": ka["kind"],
                "path": sl["path"],
                "pattern": sl["pattern"],
                "detail": f"slot {sl['slot']} is {sl['kind']} normally, but {ka['kind']} in {', '.join('c' + str(c) for c in ka['cards'])}",
            })
            for c in ka["cards"]:
                per_card[c].append(f"s{sl['slot']} kind {ka['kind']} vs {sl['kind']}")
        for pa in sl["path_anomalies"]:
            anomalies.append({
                "type": "path_variant",
                "cards": pa["cards"],
                "slot": sl["slot"],
                "kind": sl["kind"],
                "path": pa["path"],
                "pattern": sl["pattern"],
                "detail": f"slot {sl['slot']} path differs in {', '.join('c' + str(c) for c in pa['cards'])} -> generalize to {sl['pattern']}",
            })
            for c in pa["cards"]:
                per_card[c].append(f"s{sl['slot']} path diff")

    for ex in extras:
        anomalies.append({
            "type": "extra_element",
            "cards": ex["cards"],
            "slot": None,
            "kind": ex["kind"],
            "path": ex["path"],
            "pattern": ex["path"],
            "detail": f"extra {ex['kind']} x{ex['count']} only in {', '.join('c' + str(c) for c in ex['cards'])}",
        })
        for c in ex["cards"]:
            per_card[c].append(f"+extra {ex['kind']}")

    card_notes = [
        {
            "card": c,
            "k": members[c],
            "nodes": len(leaves[c]),
            "clean": len(per_card[c]) == 0,
            "notes": per_card[c],
        }
        for c in g_cards
    ]

    # Generalization hints for the target HTML picker
    hints: List[Dict[str, Any]] = []
    core_n = sum(1 for sl in slots if sl["stability"] == "core")
    if slots and core_n == len(slots) and not extras and card_shape_gen["exact"]:
        hints.append({
            "category": "invariant",
            "slot": None,
            "target": card_shape_gen["pattern"],
            "detail": f"All {len(slots)} slots are 100% invariant across all {m} cards (exact paths and kinds).",
        })
    else:
        if core_n:
            hints.append({
                "category": "invariant",
                "slot": None,
                "target": "",
                "detail": f"{core_n} of {len(slots)} slots are 100% invariant (exact path, kind, and presence).",
            })
        if not card_shape_gen["exact"]:
            hints.append({
                "category": "card_shape",
                "slot": None,
                "target": card_shape_gen["pattern"],
                "detail": f"Generalize card container to {card_shape_gen['pattern']} (drop {', '.join(card_shape_gen['dropped'])})",
            })
        for sl in slots:
            if not sl["exact"]:
                why = f"drop {', '.join(sl['dropped'])}" if sl["dropped"] else f"mode {sl['mode']}"
                hints.append({
                    "category": "generalize_path",
                    "slot": sl["slot"],
                    "target": sl["pattern"],
                    "detail": f"s{sl['slot']} ({sl['kind']}): generalize path to {sl['pattern']} ({why})",
                })
            if len(sl["kinds"]) > 1:
                all_k = " | ".join(sorted(sl["kinds"]))
                hints.append({
                    "category": "generalize_kind",
                    "slot": sl["slot"],
                    "target": sl["pattern"],
                    "detail": f"s{sl['slot']}: allow kinds [{all_k}] at {sl['pattern']}",
                })
            if sl["missing_cards"]:
                hints.append({
                    "category": "optional_slot",
                    "slot": sl["slot"],
                    "target": sl["pattern"],
                    "detail": f"s{sl['slot']} ({sl['kind']}): mark optional ({sl['found']}/{sl['of']} cards)",
                })
        for ex in extras:
            hints.append({
                "category": "ignore_extra",
                "slot": None,
                "target": ex["path"],
                "detail": f"Rare extra {ex['kind']} in {', '.join('c' + str(c) for c in ex['cards'])} at {ex['path']}",
            })

    cr = nodes[members[g_ref]].get("rect") or [0, 0, 0, 0]
    return {
        "group": g_idx,
        "cards": g_cards,
        "ref": g_ref,
        "overall": _within_group_overall(g_cards, pairs),
        "card_size": [cr[2], cr[3]],
        "card_shape": {
            "dominant": dom_card_shape,
            "pattern": card_shape_gen["pattern"],
            "exact": card_shape_gen["exact"],
            "dropped": card_shape_gen["dropped"],
            "variants": [{"shape": sh, "cards": cds} for sh, cds in sorted(shape_counts.items())],
        },
        "blocks": blocks,
        "slots": slots,
        "extras": extras,
        "anomalies": anomalies,
        "card_notes": card_notes,
        "hints": hints,
        "vs_primary": None,
    }


def _diff_groups(primary: Dict[str, Any], other: Dict[str, Any],
                 leaves: List[List[Dict[str, Any]]], members: List[int],
                 flat: List[Dict[str, Any]], pairs: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Compare a secondary group's medoid against the primary group's medoid."""
    r_ref, o_ref = primary["ref"], other["ref"]
    R, L = leaves[r_ref], leaves[o_ref]
    bp_r = [_rel_path(x["block"], members[r_ref], flat) for x in R]
    bp_l = [_rel_path(x["block"], members[o_ref], flat) for x in L]
    p1 = align(R, L)
    p2 = _pass2_kind_shifts(R, L, p1, bp_r, bp_l)
    matched_r: Dict[int, Tuple[int, str]] = {}
    taken_l = set()
    for s, j in p1:
        matched_r[s] = (j, "exact" if R[s]["path"] == L[j]["path"] else "path_diff")
        taken_l.add(j)
    for s, j, flag in p2:
        matched_r[s] = (j, flag)
        taken_l.add(j)

    missing_slots = [s for s in range(len(R)) if s not in matched_r]
    kind_shifts = [{"slot": s, "primary_kind": R[s]["kind"], "other_kind": L[j]["kind"], "path": L[j]["path"]}
                   for s, (j, fl) in sorted(matched_r.items()) if fl in ("kind_shift", "path_kind_shift")]
    path_diffs = [{"slot": s, "primary_path": R[s]["path"], "other_path": L[j]["path"],
                   "pattern": _generalize_paths([R[s]["path"], L[j]["path"]])["pattern"]}
                  for s, (j, fl) in sorted(matched_r.items()) if fl in ("path_diff", "path_kind_shift")]
    extra_leaves = [{"kind": L[j]["kind"], "path": L[j]["path"]} for j in range(len(L)) if j not in taken_l]
    pk = f"{min(r_ref, o_ref)}-{max(r_ref, o_ref)}"
    return {
        "primary_group": primary["group"],
        "ref_pair_overall": pairs[pk]["overall"] if pk in pairs else 100.0,
        "matched_count": len(matched_r),
        "primary_slot_count": len(R),
        "missing_slots": missing_slots,
        "kind_shifts": kind_shifts,
        "path_diffs": path_diffs,
        "extras": extra_leaves,
    }


def decode_groups(groups: List[Dict[str, Any]], leaves: List[List[Dict[str, Any]]],
                  members: List[int], nodes: List[Dict[str, Any]], flat: List[Dict[str, Any]],
                  pairs: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Decode every match group of one set and diff smaller groups against the largest group."""
    decoded = [decode_group(gi, grp["cards"], leaves, members, nodes, flat, pairs)
               for gi, grp in enumerate(groups)]
    if len(decoded) > 1:
        primary_gi = max(range(len(decoded)), key=lambda gi: (len(decoded[gi]["cards"]), -gi))
        primary = decoded[primary_gi]
        for gi, dg in enumerate(decoded):
            if gi != primary_gi:
                dg["vs_primary"] = _diff_groups(primary, dg, leaves, members, flat, pairs)
    return decoded


def match_groups(n: int, pairs: Dict[str, Dict[str, Any]], group_min: float = GROUP_MIN) -> List[Dict[str, Any]]:
    """The cards of one set in match groups. Two cards whose pair is >= group_min are linked, and a group is
    every card reached over links: 0-2 and 2-5 linked puts 0, 2 and 5 in one group, whatever 0-5 scores.
    Each group: its cards (ascending), link_min (the weakest link that joined it, None for a card alone)
    and pair_min (the lowest pair inside it, linked or not: under group_min means the group is a chain).
    Groups are in order of their first card."""
    root = list(range(n))

    def find(i):
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            if pairs[f"{i}-{j}"]["overall"] >= group_min:
                a, b = find(i), find(j)
                root[max(a, b)] = min(a, b)
    by: Dict[int, List[int]] = {}
    for i in range(n):
        by.setdefault(find(i), []).append(i)
    out = []
    for cards in sorted(by.values()):
        inside = [pairs[f"{i}-{j}"]["overall"] for x, i in enumerate(cards) for j in cards[x + 1:]]
        links = [v for v in inside if v >= group_min]
        out.append({"cards": cards, "link_min": min(links) if links else None,
                    "pair_min": min(inside) if inside else None})
    return out


def _rel_box(k: Optional[int], card: int, nodes: List[Dict[str, Any]]) -> Optional[List[int]]:
    """Node k's box relative to the card's top-left corner, or None (no node, no box)."""
    if k is None:
        return None
    r, c = nodes[k].get("rect"), nodes[card].get("rect")
    if not r or not c or r[2] <= 0 or r[3] <= 0:
        return None
    return [r[0] - c[0], r[1] - c[1], r[2], r[3]]


def _general_box(boxes: List[Optional[List[int]]]) -> Tuple[Optional[List[int]], Optional[int]]:
    """The generalized box of one slot: the lower median of each of x, y, w, h over the cards that have it,
    and its jitter (the farthest any card's top-left corner sits from that box, px)."""
    from statistics import median_low
    bs = [b for b in boxes if b]
    if not bs:
        return None, None
    med = [median_low([b[i] for b in bs]) for i in range(4)]
    return med, max(max(abs(b[0] - med[0]), abs(b[1] - med[1])) for b in bs)


def group_structure(leaves: List[List[Dict[str, Any]]], members: List[int], cards: List[int],
                    pairs: Dict[str, Dict[str, Any]], nodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The generalized card of one match group: structure() over the group's cards only (the reference is
    the group's medoid), with every slot placed at its generalized box (_general_box, relative to the card),
    the card's median size, and each card's own leaves (box + slot, -1 = an extra) to draw beside it.
    cards: set card indexes of the group. Boxes, kinds, counts and node indexes only, no text."""
    from statistics import median_low
    n = len(cards)

    def score(a, b):
        return pairs[f"{min(a, b)}-{max(a, b)}"]["overall"]
    ref = max(range(n), key=lambda x: (sum(score(cards[x], cards[y]) for y in range(n) if y != x), -x))
    st = structure([leaves[c] for c in cards], ref)
    rects = [nodes[members[c]].get("rect") or [0, 0, 0, 0] for c in cards]
    W, H = median_low([r[2] for r in rects]), median_low([r[3] for r in rects])
    slot_of: Dict[int, int] = {}
    slots = []
    for sl in st["slots"]:
        box, jit = _general_box([_rel_box(k, members[cards[li]], nodes) for li, k in enumerate(sl["nodes"])])
        for k in sl["nodes"]:
            if k is not None:
                slot_of[k] = sl["slot"]
        slots.append({"slot": sl["slot"], "kind": sl["kind"], "role": sl["role"], "path": sl["path"],
                      "found": sl["found"], "of": sl["of"], "label": sl["label"], "block": sl["block"],
                      "box": box, "jitter": jit, "nodes": sl["nodes"]})
    extras = []
    for e in st["extras"]:
        box, jit = _general_box([_rel_box(k, members[cards[li]], nodes) for k, li in zip(e["nodes"], e["node_cards"])])
        extras.append({"kind": e["kind"], "path": e["path"], "count": e["count"],
                       "cards": [cards[li] for li in e["cards"]], "box": box, "jitter": jit, "nodes": e["nodes"]})
    own = []
    for li, c in enumerate(cards):
        r = rects[li]
        ls = []
        for x in leaves[c]:
            b = _rel_box(x["k"], members[c], nodes)
            if b:
                ls.append(b + [slot_of.get(x["k"], -1)])
        own.append({"card": c, "w": r[2], "h": r[3], "leaves": ls})
    return {"cards": list(cards), "ref": cards[ref], "W": W, "H": H, "slots": slots, "extras": extras,
            "own": own, "always": st["always"], "labels": st["labels"], "values": st["values"]}


def match_set(members: List[int], nodes: List[Dict[str, Any]], flat: List[Dict[str, Any]],
              group_min: Optional[float] = None) -> Dict[str, Any]:
    """Pairwise card percentages, each card's mean against the others, the set's mean, its match groups
    (match_groups; group_min None = GROUP_MIN; each card carries its group's index) and its structure."""
    group_min = GROUP_MIN if group_min is None else float(group_min)
    kids: Dict[int, List[int]] = {}
    for x in nodes:
        if x["p"] >= 0:
            kids.setdefault(x["p"], []).append(x["i"])
    leaves = [card_leaves(m, nodes, flat, kids) for m in members]
    n = len(members)
    pairs: Dict[str, Dict[str, Any]] = {}
    for i in range(n):
        for j in range(i + 1, n):
            pairs[f"{i}-{j}"] = compare(leaves[i], leaves[j])

    def get(i, j):
        return pairs[f"{min(i, j)}-{max(i, j)}"]

    names = [name for name, _ in LAYERS]
    cards = []
    for i in range(n):
        others = [get(i, j) for j in range(n) if j != i]
        mean = {nm: round(sum(o["layers"][nm] for o in others) / len(others), 1) for nm in names} if others else {}
        cards.append({"k": members[i], "nodes": len(leaves[i]),
                      "kinds": _counts(leaves[i]), "layers": mean,
                      "overall": round(sum(o["overall"] for o in others) / len(others), 1) if others else 100.0})
    allp = list(pairs.values())
    set_layers = {nm: round(sum(p["layers"][nm] for p in allp) / len(allp), 1) for nm in names} if allp else {}
    set_overall = round(sum(p["overall"] for p in allp) / len(allp), 1) if allp else 100.0
    ref = max(range(n), key=lambda i: (cards[i]["overall"], -i)) if n else 0
    groups = match_groups(n, pairs, group_min)
    for g, grp in enumerate(groups):
        for i in grp["cards"]:
            cards[i]["group"] = g
    return {"layer_names": names, "pairs": pairs, "cards": cards, "layers": set_layers, "overall": set_overall,
            "groups": groups, "group_min": group_min,
            "structure": structure(leaves, ref) if n else None,
            "group_structures": [group_structure(leaves, members, grp["cards"], pairs, nodes) for grp in groups],
            "decoded_groups": decode_groups(groups, leaves, members, nodes, flat, pairs) if n else []}


def _counts(leaves: List[Dict[str, Any]]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for x in leaves:
        out[x["kind"]] = out.get(x["kind"], 0) + 1
    return dict(sorted(out.items()))
