"""
tools/pre_dev/class_diff/card_tiers.py - PRE-DEV: which cards of a record set are exactly alike, and which differ slightly
========================================================================================================================
It finds no cards. It takes the record sets shape_map.py already chose (shape_map.infer) and looks
inside each card, on the leaves card_match.py cuts it into (card_match.card_leaves, read through
card_match.structural: a control keeps its kind, every plain text is one kind "text", so a date in one
card and a name in another are the same structure).

  1 variants   the cards of one set are sorted into variants. A card joins the first variant whose first
               card it matches exactly: the same leaves in the same order, each with the same kind and path
               below the card, and each leaf's top-left corner within TOL pixels of its partner's (relative
               to the card). Otherwise it starts a new variant.
  2 main       the variant with the most cards (ties: the higher mean score against the other variants'
               cards, then the earlier one). Its cards are `exact`.
  3 diff       every other variant's first card is diffed against the main variant's first card. The
               leaves are aligned in page order (card_match.align). Then:
                 missing  a main leaf with no partner         extra  a leaf the main card does not have
                 kind     a missing and an extra leaf at one path, else under one parent path (a button
                          that became a link): one change
                 path     an aligned pair whose paths differ  moved  an aligned pair, same path, corner > TOL
               score = 100 * (1 - changed leaves / max(leaves of the two)). missing, extra, kind and path
               change a leaf; moved does not lower the score (one missing line shifts everything under it).
  4 tier       exact   no change and nothing moved (the main variant only, by step 1)
               slight  score >= SLIGHT_MIN (a card that only moved is slight at 100 %)
               off     score <  SLIGHT_MIN: filtered out, the card does not belong to the set's template
               `kept` lists the exact and slight cards.

SLIGHT_MIN is PROVISIONAL, not measured. `--histogram FILE...` prints the scores of every non-exact variant
over the given pages (counts only), which is what it is to be read from.

    python tools/pre_dev/class_diff/card_tiers.py FILE [--snapshot N] [--record N] [--doc N] [--slight-min PCT]
    python tools/pre_dev/class_diff/card_tiers.py --histogram FILE...

FILE: what shape_map.py takes. Writes output/card_tiers_<file>.json.
Captures hold client data: nothing printed or written holds a text - kinds, paths, counts, pixels and node
indexes only. Deterministic: the same input gives the same bytes.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import card_match  # noqa: E402
import render  # noqa: E402
import shape_map  # noqa: E402

TOL = 4                 # pixels: shape_map.TOL - corners this close are the same place
SLIGHT_MIN = 75.0       # PROVISIONAL: a variant scoring at least this against the main one is a slight variant
TIERS = ("exact", "slight", "off")


# ── one card ─────────────────────────────────────────────────────────────────

def card_print(card: int, nodes: List[Dict[str, Any]], flat: List[Dict[str, Any]],
               kids: Dict[int, List[int]]) -> List[Dict[str, Any]]:
    """The card's structural leaves in page order: kind, path, node index, box [dx, dy, w, h] and corner
    [dx, dy] relative to the card (None when either has no box). No text."""
    out = []
    for x in card_match.structural(card_match.card_leaves(card, nodes, flat, kids)):
        b = card_match._rel_box(x["k"], card, nodes)
        out.append({"k": x["k"], "kind": x["kind"], "path": x["path"], "box": b, "at": b[:2] if b else None})
    return out


def _moved(a: Optional[List[int]], b: Optional[List[int]], tol: int) -> Optional[List[int]]:
    """[dx, dy] from a to b when either corner is off by more than tol; None when they agree or one is unknown."""
    if a is None or b is None:
        return None
    d = [b[0] - a[0], b[1] - a[1]]
    return d if abs(d[0]) > tol or abs(d[1]) > tol else None


def _parent(path: str) -> str:
    """The path without its last step: where the leaf sits, whatever type it is."""
    return path.rsplit(" / ", 1)[0] if " / " in path else ""


def diff(ref:List[Dict[str, Any]], other: List[Dict[str, Any]], tol: int = TOL) -> Dict[str, Any]:
    """What other changes against ref (module doc, step 3): the lists, the changed-leaf count and the score."""
    pairs = card_match.align(ref, other)
    in_ref = {i for i, _ in pairs}
    in_oth = {j for _, j in pairs}
    missing = [ref[i] for i in range(len(ref)) if i not in in_ref]
    extra = [other[j] for j in range(len(other)) if j not in in_oth]
    marks = ["extra" if j not in in_oth else "same" for j in range(len(other))]   # per leaf of other
    kind = []
    for m in list(missing):                       # one missing + one extra in one place = a kind change
        e = (next((e for e in extra if e["path"] == m["path"]), None)
             or next((e for e in extra if _parent(e["path"]) == _parent(m["path"])), None))
        if e is not None:
            kind.append({"path": m["path"], "to_path": e["path"], "from": m["kind"], "to": e["kind"]})
            marks[other.index(e)] = "kind"
            missing.remove(m)
            extra.remove(e)
    path, moved = [], []
    for i, j in pairs:
        a, b = ref[i], other[j]
        if a["path"] != b["path"]:
            path.append({"kind": a["kind"], "from": a["path"], "to": b["path"]})
            marks[j] = "path"
            continue
        d = _moved(a["at"], b["at"], tol)
        if d:
            moved.append({"kind": a["kind"], "path": a["path"], "by": d})
            marks[j] = "moved"
    changed = len(missing) + len(extra) + len(kind) + len(path)
    n = max(len(ref), len(other))
    score = 100.0 if n == 0 else round(100 * (1 - changed / n), 1)
    return {"marks": marks, "missing_boxes": [m["box"] for m in missing if m["box"]],
            "missing": [{"kind": m["kind"], "path": m["path"]} for m in missing],
            "extra": [{"kind": e["kind"], "path": e["path"]} for e in extra],
            "kind": kind, "path": path, "moved": moved, "changed": changed, "score": score}


def is_exact(d: Dict[str, Any]) -> bool:
    return d["changed"] == 0 and not d["moved"]


def tier_of(d: Dict[str, Any], slight_min: float = SLIGHT_MIN) -> str:
    if is_exact(d):
        return "exact"
    return "slight" if d["score"] >= slight_min else "off"


# ── one record set ───────────────────────────────────────────────────────────

def variants(prints: List[List[Dict[str, Any]]], tol: int = TOL) -> List[List[int]]:
    """Positions of the cards, in variants (module doc, step 1). Variants in order of their first card."""
    out: List[List[int]] = []
    for c, p in enumerate(prints):
        for v in out:
            if is_exact(diff(prints[v[0]], p, tol)):
                v.append(c)
                break
        else:
            out.append([c])
    return out


def tier_set(members: List[int], nodes: List[Dict[str, Any]], flat: List[Dict[str, Any]],
             slight_min: float = SLIGHT_MIN, tol: int = TOL) -> Dict[str, Any]:
    """One record set's cards in variants and tiers. Cards are node indexes (members order)."""
    kids: Dict[int, List[int]] = {}
    for x in nodes:
        if x["p"] >= 0:
            kids.setdefault(x["p"], []).append(x["i"])
    prints = [card_print(m, nodes, flat, kids) for m in members]
    vs = variants(prints, tol)

    def mean_vs_others(v: int) -> float:
        rest = [(len(vs[w]), diff(prints[vs[v][0]], prints[vs[w][0]], tol)["score"])
                for w in range(len(vs)) if w != v]
        total = sum(n for n, _ in rest)
        return sum(n * s for n, s in rest) / total if total else 100.0

    main = min(range(len(vs)), key=lambda v: (-len(vs[v]), -mean_vs_others(v), v)) if vs else 0
    out_vs = []
    for v, cs in enumerate(vs):
        if v == main:
            d = diff(prints[cs[0]], prints[cs[0]], tol)
        else:
            d = diff(prints[vs[main][0]], prints[cs[0]], tol)
        t = "exact" if v == main else tier_of(d, slight_min)
        first = members[cs[0]]
        r = nodes[first].get("rect") or [0, 0, 0, 0]
        draw = {"w": r[2], "h": r[3], "missing": d["missing_boxes"],
                "leaves": [x["box"] + [mk] for x, mk in zip(prints[cs[0]], d["marks"]) if x["box"]]}
        out_vs.append({"cards": [members[c] for c in cs], "leaves": len(prints[cs[0]]), "tier": t,
                       "score": d["score"], "diff": {k: d[k] for k in ("missing", "extra", "kind", "path", "moved")},
                       "draw": draw})
    counts = {t: sum(len(v["cards"]) for v in out_vs if v["tier"] == t) for t in TIERS}
    kept = sorted(c for v in out_vs if v["tier"] != "off" for c in v["cards"])
    return {"cards": list(members), "main": main, "variants": out_vs, "counts": counts, "kept": kept,
            "slight_min": slight_min, "tol": tol}


def tier_page(pc: Dict[str, Any], slight_min: float = SLIGHT_MIN, tol: int = TOL) -> List[Dict[str, Any]]:
    """Every record set shape_map.infer chose on the page, tiered. Sets in shape_map's order."""
    inf = shape_map.infer(pc, match=False)
    out = []
    for i, s in enumerate(inf["sets"]):
        t = tier_set(s["members"], pc["nodes"], pc["flat"], slight_min, tol)
        out.append({"set": i, "tail": s["tail"], "layout": s["layout"]["kind"], **t})
    return out


# ── report ───────────────────────────────────────────────────────────────────

def _items(d: Dict[str, Any]) -> List[str]:
    out = [f"missing {m['kind']} @ {m['path'] or '.'}" for m in d["missing"]]
    out += [f"extra {e['kind']} @ {e['path'] or '.'}" for e in d["extra"]]
    out += [f"kind {k['from']}->{k['to']} @ {k['path'] or '.'}" for k in d["kind"]]
    out += [f"path {p['kind']} {p['from'] or '.'} -> {p['to'] or '.'}" for p in d["path"]]
    if d["moved"]:
        out.append(f"moved {len(d['moved'])} leaf(s), up to {max(max(abs(v) for v in m['by']) for m in d['moved'])}px")
    return out


def report(sets: List[Dict[str, Any]]) -> List[str]:
    """Console lines: per set its tier counts, per variant its cards, score and changes. No text."""
    lines = [f"{len(sets)} record set(s)"]
    for s in sets:
        c = s["counts"]
        lines.append(f"set {s['set']} [{s['tail']}] {s['layout']}: {len(s['cards'])} cards - "
                     f"exact {c['exact']}, slight {c['slight']}, off {c['off']} - {len(s['variants'])} variant(s)")
        for v, var in enumerate(s["variants"]):
            tag = "main" if v == s["main"] else var["tier"]
            lines.append(f"  v{v} {tag:<6} {len(var['cards'])} card(s) {var['cards']}  {var['leaves']} leaves  "
                         f"{var['score']:.1f}%")
            for it in _items(var["diff"]):
                lines.append(f"      {it}")
    return lines


def _page_of(path: Path, snapshot=None, record=None, doc="auto") -> Dict[str, Any]:
    docs, _ = render.load(path, snapshot=snapshot, record=record, split=False)
    k = render._pick_docs(docs, doc if doc in ("auto", "all") else int(doc))[0]
    return shape_map.page_containers(docs[k])


def histogram(paths: List[Path], tol: int = TOL) -> List[str]:
    """Scores of every non-exact variant over the pages, in 5 % buckets (counts only)."""
    scores: List[float] = []
    for p in paths:
        for s in tier_page(_page_of(p), slight_min=0.0, tol=tol):
            scores += [v["score"] for i, v in enumerate(s["variants"]) if i != s["main"]]
    buckets: Dict[int, int] = {}
    for sc in scores:
        b = min(int(sc // 5) * 5, 95)
        buckets[b] = buckets.get(b, 0) + 1
    lines = [f"{len(scores)} non-exact variant(s) over {len(paths)} file(s)"]
    for b in range(95, -5, -5):
        n = buckets.get(b, 0)
        lines.append(f"  {b:>3}-{b + 5:<3}% {n:>4} {'#' * n}")
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Exact and slight variants among the cards of each record set.")
    ap.add_argument("src", nargs="+")
    ap.add_argument("--snapshot", type=int)
    ap.add_argument("--record", type=int)
    ap.add_argument("--doc", default="auto")
    ap.add_argument("--slight-min", type=float, default=SLIGHT_MIN, metavar="PCT",
                    help=f"a variant scoring at least this against the main one is slight, else off (default {SLIGHT_MIN:g})")
    ap.add_argument("--tol", type=int, default=TOL, metavar="PX", help=f"corner tolerance (default {TOL})")
    ap.add_argument("--histogram", action="store_true", help="scores of the non-exact variants over all FILEs")
    a = ap.parse_args(argv)
    if a.histogram:
        for line in histogram([Path(p) for p in a.src], a.tol):
            print(line)
        return 0
    if len(a.src) != 1:
        ap.error("one FILE (several only with --histogram)")
    src = Path(a.src[0])
    sets = tier_page(_page_of(src, a.snapshot, a.record, a.doc), a.slight_min, a.tol)
    for line in report(sets):
        print(line)
    out = render.PRE_DEV_OUT / f"card_tiers_{src.stem}.json"
    render.check_out(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"sets": sets}, indent=1, sort_keys=True), encoding="utf-8")
    print(f"-> {out.relative_to(render.REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
