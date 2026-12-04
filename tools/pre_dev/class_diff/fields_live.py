"""
tools/pre_dev/class_diff/fields_live.py - PRE-DEV PROTOTYPE: test a fields.json on real pages (2026-12-01)
===========================================================================================================
Reads a page, decides its maxPage variant, reads every field of a fields.json (made in picker.py) and
prints what Sera WOULD write: the MCL columns and the tracker_dump rows (with their dataset keys). It
writes nothing to any database and is not connected to the app.

Where the page comes from:
  --live    the real browser window. --reader probe (the default) reads it with the RECORDER's own reader
            (key_probe.read_keys: raw view, class names and type names), in this process - the same read
            the captures (and so the maxPage) were made from. The page link comes from the address bar
            and must be the fields.json's link before anything is read.
            --reader worker reads it through the real capture worker instead. This starts its own worker process the way Sera does
            (core/capture/remote.RemoteReader; the C# SeraCaptureWorker.exe by default, --worker python
            for the Python worker) and asks it for the SDIS raw read (read_raw: the recorder's own read) of
            the browser window. Sera does not need to run. The worker reads only portal Documents
            (the scope gate), strictly passive: nothing is clicked or typed.
  --file    capture_*.json, comp_*.json or reads_*.jsonl already on disk (the same path offline).

Reading, field by field (the serial maxPage, max_page_serial.py):
  * the page's variant is decided first (max_page.choose); a page that fits none reads nothing;
  * a field is its frontend node; the prove step maps it to the variant's node, and the pairing gives
    the page's node: its text is the value;
  * a field set to "every card" reads the same slot in every numbered card of the page (the card number
    in the path, whatever the page's card count): one value per card, one tracker row per card.

Values are client data: they are printed, never stored. --log appends one line of COUNTS per run to
output/fields_runs.jsonl (fields read / absent / per-card rows, the variant, times).

    python tools/pre_dev/class_diff/fields_live.py FIELDS.json --live [--title TEXT | --delay 8] [--reads 3 --every 1]
    python tools/pre_dev/class_diff/fields_live.py FIELDS.json --file FILE [FILE ...]
    options: --reader probe|worker   --worker csharp|python   --link LINK (when the worker sees no page URL)   --json   --log
"""

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import max_page as mpg                                  # noqa: E402  (puts the repo on sys.path)
import max_page_serial as mps                           # noqa: E402
import compare as C                                     # noqa: E402
import snapshot_diff as sd                              # noqa: E402
from core.dataset_key import compute_dataset_key        # noqa: E402
from core.sdis.keys import page_link                    # noqa: E402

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


def would_write(doc: Dict[str, Any], res: Dict[str, Any], portal: str = "") -> Dict[str, Any]:
    """What Sera would write from these values: {mcl: {column: value}, rows: [{target: value, ..., dataset_key}]}.
    A per-card field makes one tracker row per card; a single value goes into every row."""
    portal = portal or doc["link"]
    by = {f["name"]: f for f in doc["fields"]}
    mcl: Dict[str, Any] = {}
    single: Dict[str, Any] = {}
    cards: Dict[int, Dict[str, Any]] = {}
    for name, val in res["values"].items():
        f = by[name]
        if isinstance(val, dict):
            for k, x in val.items():
                if f.get("tracker"):
                    cards.setdefault(int(k), {})[f["tracker"]] = x
            continue
        if f.get("mcl"):
            mcl[f["mcl"]] = val
        if f.get("tracker"):
            single[f["tracker"]] = val
    rows = [dict(single, **cards[k], card=k) for k in sorted(cards)] if cards else ([dict(single)] if single else [])
    for r in rows:
        part = {p: next((r[t] for t in ts if r.get(t)), "") for p, ts in KEY_PARTS.items()}
        r["dataset_key"] = compute_dataset_key(portal, part["identifier"], part["form"], part["period"], part["preference"])
    return {"mcl": mcl, "rows": rows}


# ---------------------------------------------------------------- the live read (the capture worker)

def open_reader(worker: str = "csharp", wait: float = 20.0):
    """A RemoteReader with its own capture worker process, ready to read, or an error."""
    from core.capture.remote import RemoteReader
    spawn = None
    if worker == "csharp":
        from core.capture import cs_worker
        if cs_worker.exe_path() is None:
            raise FileNotFoundError(f"{cs_worker.EXE_NAME} not found (build native/capture_worker, or --worker python)")
        spawn = cs_worker.spawn
    reader = RemoteReader(spawn=spawn)
    end = time.monotonic() + wait
    while not getattr(reader, "_ready", False):
        if time.monotonic() > end:
            reader.close()
            raise TimeoutError(f"the {worker} capture worker did not start in {wait:.0f} s")
        time.sleep(0.1)
    return reader


def find_window(title: str, delay: float) -> Tuple[int, str, str]:
    """(hwnd, window title, browser) of the window to read."""
    from tools.vsdc_uia_probe import BROWSER_EXE_NAMES, get_foreground_info
    from key_probe import browser_name_of_hwnd
    if title:
        from tools.vsdc_x_html_sample_test import find_hwnd_by_title_substring
        hwnd, wt = find_hwnd_by_title_substring(title)
        return (hwnd or 0), (wt or ""), browser_name_of_hwnd(hwnd) if hwnd else ""
    print(f"Switch to the portal tab now - reading the foreground window in {delay:.0f} s...", flush=True)
    time.sleep(delay)
    hwnd, wt, process = get_foreground_info()
    if not hwnd or not any(b in (process or "") for b in BROWSER_EXE_NAMES):
        return 0, wt or "", ""
    return hwnd, wt or "", browser_name_of_hwnd(hwnd)


def page_read(reader, hwnd: int, title: str = "", wait: float = 10.0):
    """One normal page read (as SGT asks): it opens the window's lane in the worker (a raw read needs
    one) and gives the worker's own URL of the page (the Document's Value, else the address bar).
    The ReadResult, or None when none came."""
    from core.capture.reader import ReadContext
    seq = int(time.time() * 1000)
    reader.request(ReadContext(seq=seq, hwnd=hwnd, title=title, asked_at=time.monotonic(), reason="frame"))
    end = time.monotonic() + wait
    while time.monotonic() < end:
        for r in reader.results():
            if r.ctx.seq == seq:
                return r
        time.sleep(0.05)
    return None


def probe_reads(hwnd: int, n: int, every: float) -> Tuple[List[Dict[str, Any]], List[float]]:
    """n reads with the recorder's reader (key_probe: raw view, class and type names), as stored in captures.
    The capture worker's read_raw has neither class names nor type names (only the control-type number),
    so its paths never match a capture's (2026-12-01: 0 of 484 on itrStatus)."""
    from key_probe import _typed, read_keys
    reads, ms = [], []
    for i in range(n):
        t0 = time.perf_counter()
        docs = read_keys(hwnd, True)
        ms.append(round((time.perf_counter() - t0) * 1000, 1))
        if docs:
            reads.append({"docs": _typed(docs)})
        else:
            print(f"  read {i + 1}: no Document in the window")
        if i + 1 < n:
            time.sleep(every)
    return reads, ms


def probe_link(hwnd: int) -> str:
    """The page link from the browser's address bar, or ""."""
    from key_probe import read_url
    url = read_url(hwnd)
    return page_link(url) if url else ""


def live_reads(reader, hwnd: int, n: int, every: float) -> Tuple[List[Dict[str, Any]], List[float]]:
    reads, ms = [], []
    for i in range(n):
        t0 = time.perf_counter()
        r = reader.read_raw(hwnd)
        ms.append(round((time.perf_counter() - t0) * 1000, 1))
        if r.get("error"):
            print(f"  read {i + 1}: {r['error']}")
        elif r.get("docs"):
            reads.append(r)
        if i + 1 < n:
            time.sleep(every)
    return reads, ms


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
    unused = [n for n in by if not by[n].get("mcl") and not by[n].get("tracker")]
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
    ap = argparse.ArgumentParser(description="Test a fields.json on real pages (prototype, not in the app).")
    ap.add_argument("fields")
    ap.add_argument("--maxpage", help="the serial maxPage json (default: output/maxserial_<link>.json)")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--live", action="store_true", help="read the browser through the capture worker")
    src.add_argument("--file", nargs="+", help="capture / comp / reads files")
    ap.add_argument("--reader", choices=("probe", "worker"), default="probe",
                    help="probe: the recorder's reader (matches the captures); worker: the capture worker")
    ap.add_argument("--worker", choices=("csharp", "python"), default="csharp", help="with --reader worker")
    ap.add_argument("--title", default="", help="the browser window whose title holds this (else the foreground one)")
    ap.add_argument("--delay", type=float, default=8.0)
    ap.add_argument("--reads", type=int, default=3, help="raw reads merged into one page (a loading page settles)")
    ap.add_argument("--every", type=float, default=1.0)
    ap.add_argument("--link", default="", help="the page link, when the worker sees no page URL")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--log", action="store_true", help="append a counts-only line to output/fields_runs.jsonl")
    a = ap.parse_args(argv)

    doc = load_fields(Path(a.fields))
    try:
        mp = load_maxpage(doc, a.maxpage)
    except OSError:
        print(f"No serial maxPage for {doc['link']}: run picker.py (or max_page_serial.py build) on its captures first.")
        return 1
    if a.file:
        rc = 0
        for name in a.file:
            p = Path(name)
            for rec in mpg._load_files(p):
                rc = max(rc, run_one(doc, mp, mps.SerialCapture(rec, str(rec.get("session") or p.stem)), p.name, a))
        return rc

    hwnd, title, browser = find_window(a.title, a.delay)
    if not hwnd:
        print("No browser window to read (focus the portal tab, or give --title).")
        return 1
    if a.reader == "probe":
        link = a.link or probe_link(hwnd)
        if not link:
            print("No page URL in the address bar: give --link.")
            return 1
        if link != doc["link"]:
            # checked BEFORE reading: the recorder's reader has no scope gate of its own
            print(f"The browser shows {link}, not {doc['link']}: nothing is read.")
            return 2
        reads, ms = probe_reads(hwnd, max(1, a.reads), a.every)
        print(f"  {len(reads)} read(s) with nodes, {ms} ms ({browser or 'browser'}, recorder's reader)")
        if not reads:
            return 1
        cap = capture_from_reads(reads, link, datetime.now().strftime("live_%Y%m%d_%H%M%S"), browser)
        return run_one(doc, mp, cap, f"live {browser}", a, ms)
    print(f"Starting the {a.worker} capture worker...", flush=True)
    try:
        reader = open_reader(a.worker)
    except (OSError, TimeoutError) as e:
        print(f"Capture worker: {e}")
        return 1
    try:
        first = page_read(reader, hwnd, title)
        if first is None or first.error or not first.scope_rule:
            why = "no answer" if first is None else (first.error or "no portal Document in scope")
            print(f"The worker's page read: {why}.")
            if first is None or first.error or not a.link:
                # the raw read itself has no scope gate: it would read any window's Documents
                print("Not a registered portal page, so nothing is read (--link reads it anyway).")
                return 1
        url = (first.url_after or first.url_before) if first else ""
        link = a.link or (page_link(url) if url else "")
        if not link:
            print("The worker saw no page URL: give --link.")
            return 1
        reads, ms = live_reads(reader, hwnd, max(1, a.reads), a.every)
    finally:
        reader.close()
    print(f"  {len(reads)} read(s) with nodes, {ms} ms ({browser or 'browser'})")
    if not reads:
        print("The worker read no portal Document in that window (is the tab a registered portal?).")
        return 1
    session = datetime.now().strftime("live_%Y%m%d_%H%M%S")
    cap = capture_from_reads(reads, link, session, browser)
    return run_one(doc, mp, cap, f"live {browser}", a, ms)


if __name__ == "__main__":
    raise SystemExit(main())
