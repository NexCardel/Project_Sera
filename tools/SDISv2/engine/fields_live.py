"""
tools/SDISv2/engine/fields_live.py - ported from tools/pre_dev/class_diff/fields_live.py
===========================================================================================================
Reads a page, decides its maxPage variant, reads every field of a fields.json (made in picker.py) and
prints what Sera WOULD write: the MCL columns and the tracker_dump rows (with their dataset keys). It
writes nothing to any database and is not connected to the app.

The page comes from files (capture_*.json, comp_*.json, reads_*.jsonl, a changelog): the offline check.
On a PC the reader (tools/SDISv2/reader.py) runs resolve() on the recorder's own raw read instead.

Reading, field by field (the serial maxPage, max_page_serial.py):
  * the page's variant is decided first (max_page.choose); a page that fits none reads nothing;
  * a field is its frontend node; the prove step maps it to the variant's node, and the pairing gives
    the page's node: its text is the value;
  * a field set to "every card" reads the same slot in every numbered card of the page (the card number
    in the path, whatever the page's card count): one value per card, one tracker row per card.

Values are client data: they are printed, never stored. --log appends one line of COUNTS per run to
<data>/fields_runs.jsonl (fields read / absent / per-card rows, the variant, times).

    python -m tools.SDISv2.engine.fields_live FIELDS.json --file FILE [FILE ...] [--json] [--log]
"""

import argparse
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent

from . import max_page as mpg                                  # noqa: E402  (puts the repo on sys.path)
from . import max_page_serial as mps                           # noqa: E402
from . import compare as C                                     # noqa: E402
from . import snapshot_diff as sd                              # noqa: E402
from core.dataset_key import compute_dataset_key        # noqa: E402
from .keys import page_link                    # noqa: E402

TOKEN = re.compile(r"\{#(\d+)\}")
RUNS_LOG = mps.OUT / "fields_runs.jsonl"

# tracker targets that make up the dataset key (picker.TRACKER_COLUMNS, then SGT's own names)
KEY_PARTS = {"identifier": ("identifier", "profile.pan", "profile.gstin", "profile.tan"),
             "form": ("form", "dataset.form"),
             "period": ("period_label", "dataset.period", "dataset.tax_period", "dataset.fy"),
             "preference": ("preference", "dataset.filing_type")}


# ---------------------------------------------------------------- loading

def load_fields(path: Path) -> Dict[str, Any]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(d.get("fields"), list) or not d.get("link"):
        raise ValueError("not a fields.json (needs link and fields)")
    return d


def load_maxpage(doc: Dict[str, Any], path: Optional[Path] = None) -> Dict[str, Any]:
    p = Path(path) if path else mps.json_path(doc["link"])
    return json.loads(p.read_text(encoding="utf-8"))


def capture_from_reads(reads: List[Dict[str, Any]], link: str, session: str, browser: str) -> mps.SerialCapture:
    """One page from one or more raw reads of it, merged the way the recorder's reads are (a comp page)."""
    ap = sd.AnchorPage(link, session, browser, "settled")
    last, quiet = None, False
    for i, r in enumerate(reads):
        sig = json.dumps(r.get("docs") or [], sort_keys=True, default=list)
        if sig == last:
            quiet = True
            continue
        ap.add({"docs": r.get("docs") or []}, f"+{i}.0s", quiet_before=quiet)
        last, quiet = sig, False
    return mps.SerialCapture(sd.comp_record(ap), session)


# ---------------------------------------------------------------- reading the fields

def _every_card(path: str) -> Optional[re.Pattern]:
    """The paths of the same slot in every card: the OUTERMOST card number (and the counter before it) free."""
    m = TOKEN.search(path)
    if not m:
        return None
    head, rest = path[:m.start()], path[m.end():]
    head = re.sub(r"\[\d+\]$", "", head)
    return re.compile(re.escape(head) + r"(?:\[\d+\])?\{#(\d+)\}" + re.escape(rest))


def resolve(mp: Dict[str, Any], doc: Dict[str, Any], cap: mps.SerialCapture) -> Dict[str, Any]:
    """{variant, why, values: {field: value | {card: value}}, absent: [...], notes: {field: why}}."""
    v, pl = mpg.choose(mp, cap.fl)
    if v is None or pl["screen"]:
        why = "no maxPage" if v is None else (f"fits no variant: {pl['new_texts']} new-section texts of "
                                             f"{pl['texts']} (best: variant {v['id']})")
        return {"variant": None, "why": why, "values": {}, "absent": [f["name"] for f in doc["fields"]], "notes": {}}
    idx = {n["id"]: i for i, n in enumerate(v["nodes"])}
    values: Dict[str, Any] = {}
    absent: List[str] = []
    notes: Dict[str, str] = {}
    for f in doc["fields"]:
        got, bad = mpg.prove(mp, f["front"])
        nid = got.get(str(v["id"]))
        if nid is None:
            absent.append(f["name"])
            notes[f["name"]] = f"variant {v['id']}: {bad.get(str(v['id']), 'absent')}"
            continue
        node = v["nodes"][idx[nid]]
        pat = _every_card(node["path"]) if f.get("cards") == "all" else None
        if pat is not None:
            per: Dict[int, List[int]] = {}
            for j, e in enumerate(cap.fl):
                m = pat.fullmatch(e["key"])
                if m:
                    per.setdefault(int(m.group(1)), []).append(j)
            got_cards = {k: cap.fl[js[0]]["plain"] for k, js in sorted(per.items()) if len(js) == 1}
            if not got_cards:
                absent.append(f["name"])
                notes[f["name"]] = "no card of the page has this slot"
            else:
                values[f["name"]] = got_cards
                if any(len(js) > 1 for js in per.values()):
                    notes[f["name"]] = "a card with several nodes at this slot was skipped"
            continue
        j = pl["pair"].get(idx[nid])
        if j is None:
            absent.append(f["name"])
            notes[f["name"]] = "not on this page" + (" (optional node)" if node["seen"] < v["of"] else "")
        else:
            values[f["name"]] = cap.fl[j]["plain"]
    return {"variant": v["id"], "why": "", "values": values, "absent": absent, "notes": notes}


def is_evidence(f: Dict[str, Any]) -> bool:
    return (f.get("kind") or "value") == "evidence"


def writes(doc: Dict[str, Any], res: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Every value the read would write, as (writes, evidence):
      writes    [{field, card (None = the page), to: "mcl" | "tracker", key, value}], value fields first, then
                evidence (so an evidence's value wins over a field's text on the same target);
      evidence  {field: {"rule": index | "absent", "set": {key: value}}} for a page-level evidence, or
                {field: {card: {...}}} for one read in every card (evidence.py)."""
    from . import evidence as ev
    by = {f["name"]: f for f in doc["fields"]}
    out: List[Dict[str, Any]] = []
    late: List[Dict[str, Any]] = []
    judged: Dict[str, Any] = {}
    for name, val in res["values"].items():
        f = by.get(name)
        if f is None:
            continue
        if is_evidence(f):
            rules = f.get("rules") or {}
            if isinstance(val, dict):
                per = {}
                for k, x in val.items():
                    which, sets = ev.judge(rules, True, x)
                    if which is None:
                        continue
                    per[int(k)] = {"rule": which, "set": {s["key"]: s["value"] for s in sets}}
                    late += [{"field": name, "card": int(k), "to": s["to"], "key": s["key"], "value": s["value"]}
                             for s in sets if s["to"] == "tracker"]
                if per:
                    judged[name] = per
                continue
            which, sets = ev.judge(rules, True, val)
            if which is not None:
                judged[name] = {"rule": which, "set": {s["key"]: s["value"] for s in sets}}
                late += [{"field": name, "card": None, "to": s["to"], "key": s["key"], "value": s["value"]} for s in sets]
            continue
        if isinstance(val, dict):
            if f.get("tracker"):
                out += [{"field": name, "card": int(k), "to": "tracker", "key": f["tracker"], "value": x}
                        for k, x in val.items()]
            continue
        if f.get("mcl"):
            out.append({"field": name, "card": None, "to": "mcl", "key": f["mcl"], "value": val})
        if f.get("tracker"):
            out.append({"field": name, "card": None, "to": "tracker", "key": f["tracker"], "value": val})
    if res.get("variant") is not None:                  # a page that fits no variant says nothing is absent
        for name in res.get("absent") or []:
            f = by.get(name)
            if f is None or not is_evidence(f) or f.get("cards") == "all":
                continue
            which, sets = ev.judge(f.get("rules") or {}, False)
            if which is not None:
                judged[name] = {"rule": which, "set": {s["key"]: s["value"] for s in sets}}
                late += [{"field": name, "card": None, "to": s["to"], "key": s["key"], "value": s["value"]} for s in sets]
    return out + late, judged


def dataset_key_of(row: Dict[str, Any], portal: str) -> str:
    part = {p: next((row[t] for t in ts if row.get(t)), "") for p, ts in KEY_PARTS.items()}
    return compute_dataset_key(portal, part["identifier"], part["form"], part["period"], part["preference"])


def _rows(ws: List[Dict[str, Any]], portal: str, base: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Tracker rows from writes: one per card when any write is per card (the page's values in each), else one."""
    single: Dict[str, Any] = dict(base or {})
    cards: Dict[int, Dict[str, Any]] = {}
    for w in ws:
        if w["to"] != "tracker":
            continue
        if w["card"] is None:
            single[w["key"]] = w["value"]
        else:
            cards.setdefault(w["card"], {})[w["key"]] = w["value"]
    rows = [dict(single, **cards[k], card=k) for k in sorted(cards)] if cards else ([dict(single)] if single else [])
    for r in rows:
        r["dataset_key"] = dataset_key_of(r, portal)
    return rows


def datasets_of(doc: Dict[str, Any], res: Dict[str, Any], ws: List[Dict[str, Any]], portal: str) -> List[Dict[str, Any]]:
    """The datasets this read feeds (doc["datasets"]: {key: {name, consts}}; a field's "datasets": [key]):
    per dataset its member fields' values, the tracker values its members write (over the dataset's constant
    values), and its rows. Only a dataset at least one member was read for (or judged absent) is given."""
    defs = doc.get("datasets") or {}
    if not defs:
        return []
    members: Dict[str, List[str]] = {}
    for f in doc["fields"]:
        for k in f.get("datasets") or []:
            if k in defs:
                members.setdefault(k, []).append(f["name"])
    out = []
    for key in sorted(members):
        names = set(members[key])
        mine = [w for w in ws if w["field"] in names]
        vals = {n: res["values"][n] for n in members[key] if n in res["values"]}
        if not vals and not mine:
            continue
        consts = dict(defs[key].get("consts") or {})
        tracker = dict(consts, **{w["key"]: w["value"] for w in mine if w["to"] == "tracker" and w["card"] is None})
        out.append({"key": key, "name": defs[key].get("name") or key, "fields": vals, "tracker": tracker,
                    "rows": _rows(mine, portal, consts)})
    return out


def would_write(doc: Dict[str, Any], res: Dict[str, Any], portal: str = "") -> Dict[str, Any]:
    """What Sera would write from these values: {mcl: {column: value}, rows: [{target: value, ..., dataset_key}],
    evidence: {field: judged}, datasets: [...]}. A per-card field makes one tracker row per card; a single value
    goes into every row. An evidence field writes the values of its rule that matched (evidence.py)."""
    portal = portal or doc["link"]
    ws, judged = writes(doc, res)
    mcl = {w["key"]: w["value"] for w in ws if w["to"] == "mcl" and w["card"] is None}
    return {"mcl": mcl, "rows": _rows(ws, portal), "evidence": judged, "datasets": datasets_of(doc, res, ws, portal)}


# ---------------------------------------------------------------- report

def report(doc: Dict[str, Any], res: Dict[str, Any], out: Dict[str, Any], source: str) -> str:
    lines = [f"[{source}] {doc['link']}"]
    if res["variant"] is None:
        lines.append(f"  nothing read: {res['why']}")
        return "\n".join(lines)
    by = {f["name"]: f for f in doc["fields"]}
    lines.append(f"  variant {res['variant']}: {len(res['values'])} of {len(doc['fields'])} field(s) read")
    for f in doc["fields"]:
        name = f["name"]
        tgt = ", ".join(x for x in (f"MCL '{f['mcl']}'" if f.get("mcl") else "",
                                    f"tracker {f['tracker']}" if f.get("tracker") else "") if x)
        if name in res["values"]:
            val = res["values"][name]
            shown = ("; ".join(f"#{k}: {x}" for k, x in val.items()) if isinstance(val, dict) else val)
            lines.append(f"    {name} = {shown}" + (f"   -> {tgt}" if tgt else ""))
        else:
            lines.append(f"    {name}: ABSENT ({res['notes'].get(name, 'not found')})")
        if name in res["notes"] and name in res["values"]:
            lines.append(f"      note: {res['notes'][name]}")
    if out["mcl"]:
        lines.append("  would set MCL: " + ", ".join(f"{k} = {v}" for k, v in out["mcl"].items()))
    for r in out["rows"]:
        cols = ", ".join(f"{k} = {v}" for k, v in r.items() if k not in ("dataset_key", "card"))
        lines.append(f"  would write tracker row{' (card #%d)' % r['card'] if 'card' in r else ''}: "
                     f"{r['dataset_key']}  [{cols}]")
    for name, j in (out.get("evidence") or {}).items():
        lines.append(f"  evidence {name}: " + json.dumps(j, ensure_ascii=False, default=str))
    for d in out.get("datasets") or []:
        lines.append(f"  dataset {d['name']}: " + ", ".join(f"{k} = {v}" for k, v in d["tracker"].items()))
    unused = [n for n in by if not is_evidence(by[n]) and not by[n].get("mcl") and not by[n].get("tracker")]
    if unused:
        lines.append(f"  ({len(unused)} field(s) map to no MCL column or tracker field)")
    return "\n".join(lines)


def log_run(doc, res, out, source: str, ms: List[float]) -> None:
    """COUNTS only: never a value."""
    RUNS_LOG.parent.mkdir(parents=True, exist_ok=True)
    rec = {"at": datetime.now().isoformat(timespec="seconds"), "source": source, "link": doc["link"],
           "variant": res["variant"], "fields": len(doc["fields"]), "read": len(res["values"]),
           "absent": len(res["absent"]), "per_card": {k: len(v) for k, v in res["values"].items() if isinstance(v, dict)},
           "mcl": len(out["mcl"]), "rows": len(out["rows"]), "read_ms": ms}
    with open(RUNS_LOG, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(rec, sort_keys=True) + "\n")


def run_one(doc, mp, cap: mps.SerialCapture, source: str, a, ms=None) -> int:
    if cap.page != doc["link"]:
        print(f"[{source}] this page is {cap.page}, the fields are for {doc['link']}: skipped")
        return 2
    res = resolve(mp, doc, cap)
    out = would_write(doc, res)
    if a.json:
        print(json.dumps({"source": source, **res, **out}, ensure_ascii=False, indent=1, default=str))
    else:
        print(report(doc, res, out, source))
    if a.log:
        log_run(doc, res, out, source, ms or [])
    return 0 if res["variant"] is not None else 3


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read a fields.json from capture files, offline (what Sera would write).")
    ap.add_argument("fields")
    ap.add_argument("--maxpage", help="the serial maxPage json (default: <data>/maxserial_<link>.json)")
    ap.add_argument("--file", nargs="+", required=True, help="capture / comp / reads / changelog files")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--log", action="store_true", help="append a counts-only line to <data>/fields_runs.jsonl")
    a = ap.parse_args(argv)

    doc = load_fields(Path(a.fields))
    try:
        mp = load_maxpage(doc, a.maxpage)
    except OSError:
        print(f"No serial maxPage for {doc['link']}: build it in the catalog first.")
        return 1
    rc = 0
    for name in a.file:
        p = Path(name)
        for rec in mpg._load_files(p):
            rc = max(rc, run_one(doc, mp, mps.SerialCapture(rec, str(rec.get("session") or p.stem)), p.name, a))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
