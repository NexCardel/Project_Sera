"""
tools/sdis_regress.py - SDIS regression runner: the engine over the real captures, COUNTS ONLY
===============================================================================================
Runs link_map (one map per session and page link) and memory (every client's map of a link, in
both client orders) over a folder of captures and prints numbers: never a text, never a value.

  per map      snapshots merged, text nodes, DOUBLE COUNT (text nodes the merged map holds more
               often than the one snapshot that showed them most), LOST (texts some snapshot
               showed that no entry keeps), MULTI (entries holding more than one value)
  per link     (2+ clients) each client's matched %, the verdict counts, 'orders agree'

    python tools/sdis_regress.py                          # ../APP/tools/pre_dev/class_diff/output
    python tools/sdis_regress.py --captures DIR --save docs/design/sdis/sdis-regress-baseline.txt
    python tools/sdis_regress.py --state                  # also through core.sdis.mine (Part O), must agree

The captures are read in place and never copied. Every WP runs this before and after its change.
"""

import argparse
import os
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CAPTURES = REPO.parent / "APP" / "tools" / "pre_dev" / "class_diff" / "output"


def _map_report(sources: List[Any], lm: Any, flatten: Any, shape: Any) -> Dict[str, int]:
    flat = lm.to_flat()
    merged = Counter((shape(e), e["text"]) for e in flat if e["text"])
    best: Counter = Counter()
    shown: set = set()
    for rec in sources:
        snap = [e for e in flatten(rec) if e["text"]]
        shown.update(e["text"] for e in snap)
        for k, n in Counter((shape(e), e["text"]) for e in snap).items():
            best[k] = max(best[k], n)
    kept = {v for ent in lm.entries.values() for v in ent["values"]}
    return {"snapshots": len(lm.reads), "text nodes": sum(merged.values()),
            "double count": sum(max(0, n - best[k]) for k, n in merged.items()),
            "lost": len(shown - kept),
            "multi": sum(1 for ent in lm.entries.values() if len(ent["values"]) > 1)}


def run(captures: Path, out: List[str], state: Optional[Path] = None) -> bool:
    os.environ["SDIS_DATA_DIR"] = str(captures)
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from core.sdis import classes, identity, link_map, memory, relevance
    from core.sdis.align import shape
    from core.sdis.keys import flatten
    link_map.OUT_DIR = captures

    def say(line: str = "") -> None:
        out.append(line)
        print(line)

    by_map: Dict[Any, List[Any]] = {}
    for _stamp, session, page, rec in link_map.all_sources():
        by_map.setdefault((session, page), []).append(rec)
    maps = link_map.build_maps()
    say(f"== maps: {len(maps)} (session, page link) ==")
    totals: Counter = Counter()
    for (session, page), lm in sorted(maps.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        sources = by_map.get((session, page)) or by_map.get((session, getattr(lm, "link", page)), [])
        r = _map_report(sources, lm, flatten, shape)
        totals.update(r)
        say(f"Page: {page} | {session}")
        say("  " + "  ".join(f"{k} {v}" for k, v in r.items()))
    say(f"TOTAL  {'  '.join(f'{k} {v}' for k, v in totals.items())}")

    ids: Dict[str, set] = {}
    for (session, _page), lm in maps.items():
        ids.setdefault(session, set()).update(identity.client_ids(lm))
    owners = identity.resolve_owners(maps, ids)
    say()
    say(f"== owners per session: {len(owners)} ==")
    for session in sorted(owners, key=identity._by_time):
        say(f"  {session}: {owners[session]}")

    pages = {p: cm for p, cm in memory.client_maps().items() if len(cm) >= 2}
    say()
    say(f"== memory: {len(pages)} page links with 2+ clients (N = 2) ==")
    agree_all = True
    forward_mems = []
    for page in sorted(pages):
        cm = pages[page]
        order = sorted(cm, key=lambda c: cm[c].reads[0])
        first_lm = next(iter(cm.values())) if cm else None
        b = getattr(first_lm, "browser", "")
        b_str = f" [{b}]" if (b and f"[{b}]" not in page) else ""
        say(f"Page: {page}{b_str} | clients {len(cm)}")
        sums = []
        for label, o in (("forward", order), ("reversed", order[::-1])):
            m = memory.build(page, cm, o, 2, retire=False)      # retirement follows time, not compared
            sums.append(m.summary())
            if label == "forward":
                forward_mems.append(m)
            say(f"  {label}: memory {len(m.order)} nodes, pending {len(m.pending)}")
            for r in m.log:
                say(f"    {r['client']:22s} nodes {r['nodes']:4d}  matched {r['matched']:4d}"
                    f" ({100 * r['matched'] / max(1, r['nodes']):5.1f}%)  {r['kind']}")
            for (st, v), k in sorted(sums[-1].items()):
                say(f"      {st:9s} {v:26s} {k:5d}")
            stat = Counter(m.status(i) for i, nd in enumerate(m.nodes) if nd["text"])
            data = [i for i, nd in enumerate(m.nodes) if nd["text"]
                    and m.status(i) in ("semi-variable", "variable", "variable_alignment")]
            say(f"    statuses: " + "  ".join(f"{s} {k}" for s, k in sorted(stat.items())))
            say(f"    data nodes {len(data)}, labelled {sum(1 for i in data if m.label(i))}")
        retired = sum(k for (st, _v), k in memory.build(page, cm, order, 2).summary().items() if st == "retired")
        say(f"  retired (time order): {retired}")
        agree = sums[0] == sums[1]
        agree_all = agree_all and agree
        say(f"  orders agree: {'yes' if agree else 'no'}")
    dps = relevance.datapoints(forward_mems)
    say()
    say(f"datapoints {len(dps)}, top 10 relevance %: {[dp.relevance_pct for dp in dps[:10]]}")
    classes.annotate(dps, forward_mems)
    counts = Counter(dp.suggested_class or "none" for dp in dps)
    say("suggested class: " + ", ".join(f"{c} {counts[c]}" for c in ("profile", "dataset", "info", "none")))
    say(f"orders agree: {'yes' if agree_all else 'no'}")
    if state is not None:
        agree_all = _mine_report(captures, state, forward_mems, dps, say) and agree_all
    return agree_all


def _mine_report(captures: Path, state: Path, forward_mems: List[Any], dps: List[Any], say: Any) -> bool:
    """The same captures through mine() (rebuild), compared with the printout above: counts only."""
    from core.sdis import mine, store
    r = mine.mine(captures, state, rebuild=True)
    st = store.load(state)
    said = sorted(tuple(sorted(m.summary().items())) for m in forward_mems)
    got = sorted(tuple(sorted(pm.summary().items())) for pm in st["memories"] if len(pm.clients) >= 2)
    stat_said = sorted(tuple(sorted(Counter(m.status(i) for i, nd in enumerate(m.nodes) if nd["text"]).items()))
                       for m in forward_mems)
    stat_got = sorted(tuple(sorted(Counter(pm.status(i) for i, nd in enumerate(pm.nodes) if nd["text"]).items()))
                      for pm in st["memories"] if len(pm.clients) >= 2)
    top = [d["relevance_pct"] for d in st["datapoints"][:10]]
    classes_said = Counter(dp.suggested_class or "none" for dp in dps)
    classes_got = Counter(d["suggested_class"] or "none" for d in st["datapoints"])
    same = (said == got and stat_said == stat_got and len(st["datapoints"]) == len(dps)
            and top == [dp.relevance_pct for dp in dps[:10]] and classes_said == classes_got)
    say()
    say(f"== through mine(): {r['processed']} snapshots, {r['clients']} client maps, {r['pages']} memories, "
        f"{len(got)} with 2+ clients, datapoints {len(st['datapoints'])} ==")
    say("  suggested class: " + ", ".join(f"{c} {classes_got[c]}" for c in ("profile", "dataset", "info", "none")))
    say(f"mine agrees: {'yes' if same else 'no'}")
    return same


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="SDIS regression runner: counts only.")
    ap.add_argument("--captures", type=Path, default=DEFAULT_CAPTURES, help="folder with the captures")
    ap.add_argument("--save", type=Path, help="also write the printout to this file")
    ap.add_argument("--state", nargs="?", const="", default=None, metavar="PATH",
                    help="also mine the captures with mine() and compare (the state goes to PATH, default a temp"
                         " folder - never into the captures folder)")
    args = ap.parse_args(argv)
    if not args.captures.is_dir():
        print("no captures")
        return 0
    t0 = time.time()
    out: List[str] = []
    if args.state is None:
        run(args.captures, out)
    elif args.state:
        run(args.captures, out, Path(args.state))
    else:
        import tempfile
        with tempfile.TemporaryDirectory(prefix="sdis_regress_") as tmp:
            run(args.captures, out, Path(tmp) / "memory.json.gz")
    out.append(f"total seconds: {time.time() - t0:.1f}")
    print(out[-1])
    if args.save:
        args.save.write_text("\n".join(out) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
