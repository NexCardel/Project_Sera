"""
tools/pre_dev/class_diff/exp_geo_vs_serial.py - experiment: pair two clients' nodes by POSITION or by SERIAL order?
===================================================================================================================
The question (SDIS v2, concept 3): can two clients' pages be paired by their nodes' screen boxes, and is that
better or worse than the serial pairing core/sdis/align.py does (shape + text, in page order)?

THE TRUTH, with no hand labelling ("leave anchors out"). A text leaf whose (shape, text) occurs exactly ONCE
on each page, present on both, with a box on both, is paired with its twin: the same text in the same kind of
place - as sure a pair as the pages allow. Those pairs are the truth. They are split into K folds by page order.
For each fold the texts of its truth nodes are BLINDED: on A "x" + the text's pattern, on B "y" + the pattern
(align._pattern: digits -> 9, letters -> A), so the two never match as text but keep their value type - what a
client value that differs between the two pages looks like. Every method then pairs the WHOLE page, and only
the blinded nodes are scored: correct (its truth twin), wrong (another node), unpaired.

THE METHODS (same element type is required by every geometric one; boxes are screen pixels):
  serial        core align + pair_moved, as client_diff.py runs it, with align._column switched OFF (order only)
  serial+col    core align + pair_moved as shipped (look-alike ties broken by sideways box overlap)
  serial+y      exp_anchor_y's copy of align with the anchor-relative Y term (W = 1) in the look-alike score
  geo-abs       boxes only: positions against the page's first node, closest pairs first (greedy, global)
  geo-shape     geo-abs, but a pair must also share its shape (the key without [n]: the tree, without order)
  geo-anchor    geometry against the NEAREST ANCHOR: un-blinded nodes with a (shape, text) unique on both pages
                are paired as they are; every other node is placed by its offset from its nearest anchor on A,
                carried over to that anchor's twin on B, and paired with the closest node there (greedy)

Each truth pair is also tagged:
  shifted   its box moved more than TOL px against the page's first node (an extra line above, a longer list)
  in-repeat it sits inside a record set / sibling group / table row (client_diff.Side.member_of) on side A
so the score can be read for the fixed and the dynamic part of a page separately (concept 2).

Inputs: every comp page in output/ and docs/design/sdis_experiments/captures/, plus a comp page rebuilt from each
reads_*.jsonl whose session has none. Every two pages of one link from different sessions, both directions.
Prints counts and milliseconds only (no page text). Deterministic: same files, same numbers.

    python tools/pre_dev/class_diff/exp_geo_vs_serial.py [--folds 5] [--out output/exp_geo_vs_serial.txt]
"""

import argparse
import itertools
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
for _p in (str(REPO), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import compare as C                                   # noqa: E402  (sets SDIS_DATA_DIR)
import keys                                           # noqa: E402
import snapshot_diff as sd                            # noqa: E402
import core.sdis.align as A                           # noqa: E402
import exp_anchor_y                                   # noqa: E402

OUT = HERE / "output"
CAPS = REPO / "docs" / "design" / "sdis_experiments" / "captures"
TOL = 4                                               # shape_map.TOL, kept here so a missing shape_map never stops the run
METHODS = ("serial", "serial+col", "serial+y", "geo-abs", "geo-shape", "geo-anchor", "serial+rescue")


def _all(e) -> bool:
    return True


# ---------------------------------------------------------------- loading

def _rebuild_from_reads(path: Path) -> List[Dict[str, Any]]:
    """One comp page per link of a reads_*.jsonl, built the way key_probe builds it live: a read whose
    (key, text) signature did not change is a quiet poll, a changed one is a snapshot."""
    by_link: Dict[str, Dict[str, Any]] = {}
    t0 = None
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        link, docs = r.get("link") or "", r.get("docs") or []
        st = by_link.setdefault(link, {"ap": sd.AnchorPage(link, r.get("session") or "", r.get("browser") or "",
                                                           "settled"), "last": None, "quiet": False})
        sig = tuple((e["key"], e["text"]) for e in keys.flatten({"docs": docs}))
        if t0 is None:
            t0 = r.get("ts") or ""
        if sig == st["last"]:
            st["quiet"] = True
            continue
        st["ap"].add({"docs": docs}, r.get("ts") or "", quiet_before=st["quiet"])
        st["last"], st["quiet"] = sig, False
    return [sd.comp_record(st["ap"]) for st in by_link.values()]


def load_pages() -> List[Dict[str, Any]]:
    pages, have = [], set()
    for folder in (OUT, CAPS):
        for p in sorted(folder.glob("comp_*.json")):
            rec = keys.adopt(json.loads(p.read_text(encoding="utf-8")))
            if rec.get("comp_page") and (rec.get("session"), C.page_key(rec)) not in have:
                have.add((rec.get("session"), C.page_key(rec)))
                pages.append(rec)
    for p in sorted(OUT.glob("reads_*.jsonl")):
        for rec in _rebuild_from_reads(p):
            if (rec.get("session"), C.page_key(rec)) not in have and rec["nodes"]:
                have.add((rec.get("session"), C.page_key(rec)))
                pages.append(rec)
    return pages


def ids_of(rec) -> frozenset:
    try:
        return frozenset(C.client_ids(C._Comp(rec)))
    except Exception:                                 # noqa: BLE001 - a link no portal spec knows
        return frozenset()


# ---------------------------------------------------------------- geometry helpers

def rect(e) -> Optional[List[float]]:
    r = (e.get("node") or {}).get("rect")
    return r if r and len(r) >= 4 and r[2] > 0 and r[3] > 0 else None


def origin(fl) -> Tuple[float, float]:
    for e in fl:
        if e["parent"] < 0 and rect(e):
            return rect(e)[0], rect(e)[1]
    return 0.0, 0.0


def centre(r, o=(0.0, 0.0)) -> Tuple[float, float]:
    return r[0] + r[2] / 2 - o[0], r[1] + r[3] / 2 - o[1]


def ctype(e):
    return (e.get("node") or {}).get("ctype")


def _greedy(cands: List[Tuple[float, int, int]]) -> Dict[int, int]:
    """Closest pairs first, each node once. Ties by index, so the result is deterministic."""
    cands.sort()
    pairs, used = {}, set()
    for _, i, j in cands:
        if i not in pairs and j not in used:
            pairs[i] = j
            used.add(j)
    return pairs


def _boxed(fl, present_only: bool = True) -> List[int]:
    return [i for i, e in enumerate(fl) if rect(e) and (e.get("present", True) or not present_only)]


def geo_pairs(fl, fp, same: Callable[[Dict, Dict], bool]) -> Dict[int, int]:
    oa, ob = origin(fl), origin(fp)
    by_b: Dict[Any, List[int]] = defaultdict(list)
    for j in _boxed(fp):
        by_b[ctype(fp[j])].append(j)
    cands = []
    for i in _boxed(fl):
        ra = rect(fl[i])
        ca = centre(ra, oa)
        for j in by_b.get(ctype(fl[i]), ()):
            if not same(fl[i], fp[j]):
                continue
            rb = rect(fp[j])
            cb = centre(rb, ob)
            cands.append((abs(ca[0] - cb[0]) + abs(ca[1] - cb[1]) + abs(ra[2] - rb[2]) + abs(ra[3] - rb[3]), i, j))
    return _greedy(cands)


def geo_anchor_pairs(fl, fp) -> Dict[int, int]:
    """Unique (shape, text) twins are anchors; the rest is placed by its offset from the nearest anchor."""
    face_a = Counter((A.shape(e), e["text"]) for e in fl if e["text"])
    face_b = Counter((A.shape(e), e["text"]) for e in fp if e["text"])
    where_b = {(A.shape(e), e["text"]): j for j, e in enumerate(fp) if e["text"]}
    pairs: Dict[int, int] = {}
    for i, e in enumerate(fl):
        f = (A.shape(e), e["text"])
        if e["text"] and face_a[f] == 1 and face_b.get(f) == 1:
            pairs[i] = where_b[f]
    anchors = [(i, j) for i, j in pairs.items() if rect(fl[i]) and rect(fp[j])]
    if not anchors:
        return dict(pairs, **geo_pairs(fl, fp, lambda a, b: True))
    used = set(pairs.values())
    acen = [(centre(rect(fl[i])), centre(rect(fp[j]))) for i, j in anchors]
    by_b: Dict[Any, List[int]] = defaultdict(list)
    for j in _boxed(fp):
        if j not in used:
            by_b[ctype(fp[j])].append(j)
    cands = []
    for i in _boxed(fl):
        if i in pairs:
            continue
        ra = rect(fl[i])
        c = centre(ra)
        (pa, pb) = min(acen, key=lambda ab: (abs(ab[0][0] - c[0]) + abs(ab[0][1] - c[1]), ab))
        want = (pb[0] + c[0] - pa[0], pb[1] + c[1] - pa[1])
        for j in by_b.get(ctype(fl[i]), ()):
            rb = rect(fp[j])
            cb = centre(rb)
            cands.append((abs(want[0] - cb[0]) + abs(want[1] - cb[1]) + abs(ra[2] - rb[2]) + abs(ra[3] - rb[3]), i, j))
    pairs.update(_greedy(cands))
    return pairs


# ---------------------------------------------------------------- the methods

def m_serial(fl, fp):
    base = A._column
    A._column = lambda a, b: 0.0
    try:
        return A.pair_moved(fl, fp, A.align(fl, fp, _all), _all)
    finally:
        A._column = base


def m_serial_col(fl, fp):
    return A.pair_moved(fl, fp, A.align(fl, fp, _all), _all)


def m_serial_y(fl, fp):
    return A.pair_moved(fl, fp, exp_anchor_y.make_align(1.0, [])(fl, fp, _all), _all)


def m_serial_rescue(fl, fp):
    """Serial as shipped; then ONLY its leftovers are paired by geometry: same shape, placed by the offset
    from the nearest serially paired node on A, carried to that node's partner on B (greedy)."""
    pairs = m_serial_col(fl, fp)
    anchors = [(centre(rect(fl[i])), centre(rect(fp[j]))) for i, j in pairs.items() if rect(fl[i]) and rect(fp[j])]
    if not anchors:
        return pairs
    used = set(pairs.values())
    by_b: Dict[Any, List[int]] = defaultdict(list)
    for j in _boxed(fp):
        if j not in used:
            by_b[A.shape(fp[j])].append(j)
    cands = []
    for i in _boxed(fl):
        if i in pairs or not by_b.get(A.shape(fl[i])):
            continue
        ra = rect(fl[i])
        c = centre(ra)
        pa, pb = min(anchors, key=lambda ab: (abs(ab[0][0] - c[0]) + abs(ab[0][1] - c[1]), ab))
        want = (pb[0] + c[0] - pa[0], pb[1] + c[1] - pa[1])
        for j in by_b[A.shape(fl[i])]:
            rb = rect(fp[j])
            cb = centre(rb)
            cands.append((abs(want[0] - cb[0]) + abs(want[1] - cb[1]) + abs(ra[2] - rb[2]) + abs(ra[3] - rb[3]), i, j))
    pairs.update(_greedy(cands))
    return pairs


RUN = {
    "serial": m_serial,
    "serial+col": m_serial_col,
    "serial+y": m_serial_y,
    "geo-abs": lambda fl, fp: geo_pairs(fl, fp, lambda a, b: True),
    "geo-shape": lambda fl, fp: geo_pairs(fl, fp, lambda a, b: A.shape(a) == A.shape(b)),
    "geo-anchor": geo_anchor_pairs,
    "serial+rescue": m_serial_rescue,
}
TEXT_BLIND = {"geo-abs", "geo-shape"}               # (their "pairs made" is counted on the first fold only)               # never read a text: one run covers every fold


# ---------------------------------------------------------------- truth and blinding

def truth(fl, fp) -> List[Tuple[int, int]]:
    """Text leaves whose (shape, text) is unique on both pages, present and boxed on both: the sure pairs."""
    has_kid_a = {e["parent"] for e in fl}
    has_kid_b = {e["parent"] for e in fp}
    fa = Counter((A.shape(e), e["text"]) for e in fl if e["text"])
    fb = Counter((A.shape(e), e["text"]) for e in fp if e["text"])
    where_b = {(A.shape(e), e["text"]): j for j, e in enumerate(fp) if e["text"]}
    out = []
    for i, e in enumerate(fl):
        f = (A.shape(e), e["text"])
        if not e["text"] or fa[f] != 1 or fb.get(f) != 1 or i in has_kid_a:
            continue
        j = where_b[f]
        if j in has_kid_b or not (rect(e) and rect(fp[j])) or not (e.get("present", True) and fp[j].get("present", True)):
            continue
        out.append((i, j))
    return out


def truth_cards(fl, fp, mo_a, mo_b) -> List[Tuple[int, int]]:
    """The look-alike case the page-unique truth cannot hold: texts that repeat across the cards of a
    record set (a label in every card). A card on A and a card on B are TWINS when every page-unique
    text leaf of the A card (the card key: a period, a form name) has its twin inside that one B card.
    Inside twin cards, a text leaf whose (shape, text) is unique WITHIN each card, but NOT on the page,
    is paired with its twin."""
    def cards(fl_, mo):
        out: Dict[int, List[int]] = defaultdict(list)
        for i, (_, m) in mo.items():
            if fl_[i]["text"]:
                out[m].append(i)
        return out

    ca, cb = cards(fl, mo_a), cards(fp, mo_b)
    fa = Counter((A.shape(e), e["text"]) for e in fl if e["text"])
    fb = Counter((A.shape(e), e["text"]) for e in fp if e["text"])
    where_b = {(A.shape(e), e["text"]): j for j, e in enumerate(fp) if e["text"]}
    has_kid_a = {e["parent"] for e in fl}
    has_kid_b = {e["parent"] for e in fp}
    out = []
    for m, idx in sorted(ca.items()):
        keys_ = [(A.shape(fl[i]), fl[i]["text"]) for i in idx]
        twins = {mo_b.get(where_b[k], (None, None))[1] for k in keys_ if fa[k] == 1 and fb.get(k) == 1}
        if len(twins) != 1 or None in twins:
            continue
        mb = twins.pop()
        in_a = Counter((A.shape(fl[i]), fl[i]["text"]) for i in idx)
        in_b: Dict[Tuple[str, str], List[int]] = defaultdict(list)
        for j in cb.get(mb, ()):
            in_b[(A.shape(fp[j]), fp[j]["text"])].append(j)
        for i in idx:
            k = (A.shape(fl[i]), fl[i]["text"])
            if in_a[k] != 1 or len(in_b.get(k, ())) != 1 or fa[k] == 1 or i in has_kid_a:
                continue
            j = in_b[k][0]
            if j in has_kid_b or not (rect(fl[i]) and rect(fp[j])) or not (
                    fl[i].get("present", True) and fp[j].get("present", True)):
                continue
            out.append((i, j))
    return sorted(out)


def blind(fl, idx, tag: str):
    out = list(fl)
    for i in idx:
        out[i] = dict(fl[i], text=tag + A._pattern(fl[i]["text"]))
    return out


def tags(fl, fp, tp, member_of) -> Dict[int, Dict[str, bool]]:
    oa, ob = origin(fl), origin(fp)
    out = {}
    for i, j in tp:
        ra, rb = rect(fl[i]), rect(fp[j])
        shifted = abs((ra[0] - oa[0]) - (rb[0] - ob[0])) > TOL or abs((ra[1] - oa[1]) - (rb[1] - ob[1])) > TOL
        out[i] = {"shifted": shifted, "repeat": i in member_of}
    return out


_MO: Dict[Any, Dict[int, Any]] = {}


def _member_of(rec) -> Dict[int, Any]:
    key = (rec.get("session"), C.page_key(rec))
    if key not in _MO:
        try:
            import client_diff
            _MO[key] = client_diff.Side(rec, "A").member_of
        except Exception as ex:                         # noqa: BLE001 - the tag is a nicety, the score is not
            print(f"    (repeat tag unavailable: {type(ex).__name__})")
            _MO[key] = {}
    return _MO[key]


MISSES: List[str] = []


def _why(fl, fp, i, j, got) -> str:
    """A miss in shapes and counts only: where the truth twin and the wrong partner sit."""
    sa = A.shape(fl[i])
    same_b = sum(1 for e in fp if A.shape(e) == sa)
    same_a = sum(1 for e in fl if A.shape(e) == sa)
    s = f"{(fl[i].get('type') or '?')} shape x{same_a} on A, x{same_b} on B"
    if got is not None:
        ra, rb, rg = rect(fl[i]), rect(fp[j]), rect(fp[got])
        s += (f"; got {'same' if A.shape(fp[got]) == sa else 'other'} shape, "
              f"{abs(rg[1] - rb[1]):.0f}px from the twin" if rg and rb else "")
    return s


def evaluate(fl, fp, folds: int, member_of, tp=None) -> Dict[str, Any]:
    tp = truth(fl, fp) if tp is None else tp
    tg = tags(fl, fp, tp, member_of)
    score = {m: Counter() for m in METHODS}
    ms = {m: [] for m in METHODS}
    made = {m: [] for m in METHODS}
    once: Dict[str, Dict[int, int]] = {}
    for f in range(folds):
        fold = [(i, j) for k, (i, j) in enumerate(tp) if k % folds == f]
        if not fold:
            continue
        bl = blind(fl, [i for i, _ in fold], "x")
        bp = blind(fp, [j for _, j in fold], "y")
        for m in METHODS:
            if m in TEXT_BLIND and m in once:
                pairs = once[m]
            else:
                t = time.perf_counter()
                pairs = RUN[m](bl, bp)
                ms[m].append((time.perf_counter() - t) * 1000)
                made[m].append(len(pairs))
                if m in TEXT_BLIND:
                    once[m] = pairs
            for i, j in fold:
                got = pairs.get(i)
                res = "correct" if got == j else ("unpaired" if got is None else "wrong")
                score[m][res] += 1
                if res != "correct":
                    MISSES.append(f"{m:13s} {res:8s} {_why(fl, fp, i, j, got)}")
                for name, on in tg[i].items():
                    score[m][(name, on, res)] += 1
    return {"truth": len(tp), "tags": tg, "score": score,
            "ms": {m: (sum(v) / len(v) if v else 0.0) for m, v in ms.items()},
            "made": {m: (sum(v) / len(v) if v else 0.0) for m, v in made.items()}}


# ---------------------------------------------------------------- report

def _pct(c: Counter, key=lambda r: r) -> str:
    n = sum(c[key(r)] for r in ("correct", "wrong", "unpaired"))
    return f"{100 * c[key('correct')] / n:5.1f}% ({c[key('correct')]}/{n})" if n else "    -"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--out", default=str(OUT / "exp_geo_vs_serial.txt"))
    args = ap.parse_args(argv)

    pages = load_pages()
    clients: Dict[frozenset, str] = {}
    lines: List[str] = []

    def say(s=""):
        print(s)
        lines.append(s)

    HEAD = (f"   {'method':13s} {'all':>18s} {'not shifted':>18s} {'shifted':>18s} {'fixed':>18s} "
            f"{'in repeat':>18s} {'wrong':>6s} {'unpaired':>8s}")

    def row(m, c, ms=None, made=None):
        say(f"   {m:13s} {_pct(c):>18s} {_pct(c, lambda x: ('shifted', False, x)):>18s} "
            f"{_pct(c, lambda x: ('shifted', True, x)):>18s} {_pct(c, lambda x: ('repeat', False, x)):>18s} "
            f"{_pct(c, lambda x: ('repeat', True, x)):>18s} {c['wrong']:6d} {c['unpaired']:8d}"
            + (f" {ms:7.1f}" if ms is not None else "") + (f" {made:10.0f}" if made else ""))

    SETS = ("page-unique texts", "in-card look-alikes")
    total = {t: {m: Counter() for m in METHODS} for t in SETS}
    misses = {t: Counter() for t in SETS}
    by_link: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for rec in pages:
        by_link[C.page_key(rec)].append(rec)
    for link, recs in sorted(by_link.items()):
        recs.sort(key=lambda r: r.get("session") or "")
        for a, b in itertools.permutations(recs, 2):
            if a.get("session") == b.get("session"):
                continue
            ia, ib = ids_of(a), ids_of(b)
            ca = clients.setdefault(ia, chr(ord("A") + len(clients))) if ia else "?"
            cb = clients.setdefault(ib, chr(ord("A") + len(clients))) if ib else "?"
            same = "SAME client" if ia and ia == ib else ("clients differ" if ia and ib else "client unknown")
            say(f"== {link[-48:]}   {a.get('session')} ({a.get('browser') or '?'}, client {ca}, {len(a['nodes'])} nodes)"
                f"  vs  {b.get('session')} ({b.get('browser') or '?'}, client {cb}, {len(b['nodes'])} nodes)   [{same}]")
            mo_a, mo_b = _member_of(a), _member_of(b)
            for tname, tp in ((SETS[0], truth(a["nodes"], b["nodes"])),
                              (SETS[1], truth_cards(a["nodes"], b["nodes"], mo_a, mo_b))):
                MISSES.clear()
                r = evaluate(a["nodes"], b["nodes"], args.folds, mo_a, tp)
                misses[tname].update(MISSES)
                n_shift = sum(t["shifted"] for t in r["tags"].values())
                n_rep = sum(t["repeat"] for t in r["tags"].values())
                say(f"   [{tname}] truth pairs {r['truth']}   shifted > {TOL}px: {n_shift}   inside a repeat: {n_rep}")
                if not r["truth"]:
                    continue
                say(HEAD + f" {'ms/run':>7s} {'pairs made':>10s}")
                for m in METHODS:
                    total[tname][m].update(r["score"][m])
                    row(m, r["score"][m], r["ms"][m], r["made"][m])
            say()
    for tname in SETS:
        say(f"== ALL PAIRS - {tname}")
        say(HEAD)
        for m in METHODS:
            row(m, total[tname][m])
        say("   misses (method, result, element type, how often its shape occurs, where the wrong partner sits):")
        for k, v in sorted(misses[tname].items(), key=lambda kv: (-kv[1], kv[0])):
            say(f"     {v:3d} x {k}")
        say()
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nwritten: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
