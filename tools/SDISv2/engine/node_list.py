"""
tools/SDISv2/engine/node_list.py - the nodeList of a page link
=====================================================================================================================
A third view of a link, next to the comp page (one visit, over time) and the maxPage (every capture folded into
one tree). The nodeList is FLAT: every node any capture of the link showed, one per line, in page order (the
depth-first order of the comp page). It knows no tree, no boxes, no variants.

nodeAddress. What makes a node itself here is not its path in the tree but its neighbours in the list:

    nodeAddress(n) = (the node above n, the node under n)

Folding a capture, node by node in page order (a cursor walks down the list behind it):
  1. the capture node's SHAPE (sig: element type + class + automation id; never its text) picks the candidates:
     list entries of the same shape below the cursor;
  2. a candidate is the same node when its address agrees with the capture:
       up    the capture's previous node (already placed) is the entry right above it, or was above it in an
             earlier capture (the entry's recorded addresses);
       down  the capture's next node has the shape of the entry right under it, or of a node that was under it
             in an earlier capture.
     The entry right under the cursor needs one side to agree. An entry further down (the capture skipped list
     nodes: an optional part this client lacks) needs one side too, the next CONFIRM capture nodes must run
     on in the list from there, and the capture must run on there longer than it would from the cursor if this
     node were new (one side: strictly longer) - a look-alike line further down (the 3rd of 5 repeated rows)
     never pulls the cursor away from where the capture is. The nearest entry with both sides wins;
  3. a node no candidate takes is NEW: it is inserted right under the node above it in this capture (the
     cursor), wherever its parent or its place in the tree may be. Its address is its two neighbours there.
  4. every placed node records the address it had in this capture, in list ids (above id, below id): the
     history step 2 reads, and what the page shows per node next to its current address.
  5. a node's LOOK (control type, flags, parent, text hashes) comes from the first capture that showed it.
     Its BOX comes from the first capture that showed it with a box: in the base capture the box itself; in a
     later one an offset from an ANCHOR, the nearest capture node (above first) whose box an earlier capture
     already gave, so an inserted node moves with the base drawing (max_page's "at", the same rule).

The page: to_page() turns the list into one raw doc (parent, depth, rect, name, value, ...) and render.py
draws it like any read. Nodes added after the base capture carry origin "attached" (render's side stripe).

The fullest capture (most nodes) is folded first, as max_page_serial's base; the others follow, fullest first.
Each run builds the list again from the files given (same files, same bytes).

    python -m tools.SDISv2.engine.node_list build FILE [FILE ...] [--in-order] [--comp-view present|all]
                                                     [--outline] [--open]

FILE: comp_*.json, capture_*.json or reads_*.jsonl. Writes <data>/nodelist_<page slug>.json (structure only:
texts as hashes) and .html (the list, with the texts this run's captures showed: client data, kept on this PC
like comp_map's page), and nodelist_page_<page slug>.html: the list drawn as a page by render.py. The console
prints counts only.
"""

import argparse
import json
import sys
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import max_page as mpg                                  # noqa: E402  (sets up sys.path for core/)
from . import compare as C                                     # noqa: E402
from . import render                                           # noqa: E402
from .keys import path_of                                      # noqa: E402
from .keys import page_slug                                    # noqa: E402
from .max_page_serial import main_page_only                    # noqa: E402

OUT = mpg.OUT
VERSION = 2          # 2: look + box per node (the page)
CONFIRM = 3          # capture nodes that must run on in the list after a jump down
RUN = 200            # longest run counted when a jump is weighed against staying
TEXT_LEN = 80        # characters of a text shown on the html page


# ---------------------------------------------------------------- one capture, flattened

def sig_of(n: Dict[str, Any]) -> str:
    """A node's shape: element type, class, automation id. Never its text (a client value)."""
    u = n.get("node") or {}
    t = n.get("type") or u.get("type_name") or str(u.get("ctype") or "?")
    cls = (u.get("cls") if u.get("cls") is not None else n.get("cls")) or ""
    aid = u.get("id") or ""
    return t + (f".{cls}" if cls else "") + (f"#{aid}" if aid else "")


def flatten(rec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A comp page as nodeList lines, in page order (its main page only, max_page_serial.main_page_only)."""
    rec = main_page_only(rec)
    nodes = rec.get("nodes") or []
    out = []
    for k, n in enumerate(nodes):
        u = n.get("node") or {}
        text = n.get("text") or u.get("name") or ""
        name, value = str(u.get("name") or ""), str(u.get("value") or "")
        p = n.get("parent", -1)
        out.append({"sig": sig_of(n), "type": n.get("type") or u.get("type_name") or "",
                    "cls": u.get("cls") or n.get("cls") or "", "aid": u.get("id") or "",
                    "depth": n.get("depth", u.get("depth", 0)), "th": mpg.text_hash(text), "text": text,
                    "parent": p if isinstance(p, int) and not isinstance(p, bool) and 0 <= p < k else -1,
                    "rect": render._rect(u.get("rect")), "ctype": u.get("ctype"),
                    "type_name": str(u.get("type_name") or n.get("type") or ""),
                    "nh": mpg.text_hash(name), "name": name, "vh": mpg.text_hash(value), "value": value,
                    "key": path_of(n.get("key") or ""), "required": bool(u.get("required")),
                    "disabled": bool(u.get("disabled")), "present": n.get("present") is not False,
                    "active": bool(render._active({"cls": str(u.get("cls") or ""), "aria": str(u.get("aria") or "")}))})
    return out


# ---------------------------------------------------------------- the list

def empty(page: str) -> Dict[str, Any]:
    return {"version": VERSION, "page": page, "captures": [], "nodes": [], "next_id": 1}


def _entry(nl: Dict[str, Any], c: Dict[str, Any], cap: int, under: Optional[str]) -> Dict[str, Any]:
    nid = f"n{nl['next_id']}"
    nl["next_id"] += 1
    return {"nid": nid, "sig": c["sig"], "type": c["type"], "cls": c["cls"], "aid": c["aid"], "depth": c["depth"],
            "added_by": cap, "under": under, "seen": [], "texts": [], "addresses": []}


def _sig_at(L: List[Dict[str, Any]], j: int) -> Optional[str]:
    return L[j]["sig"] if 0 <= j < len(L) else None


def _run(L, j: int, S, i: int) -> int:
    """How many capture nodes after S[i] have the shapes of the entries after L[j], in a row (up to RUN,
    and never past the capture's end)."""
    for k in range(1, RUN + 1):
        if i + k >= len(S) or _sig_at(L, j + k) != S[i + k]["sig"]:
            return k - 1
    return RUN


def _place(L, by_nid, S, i: int, prev: Optional[str], cursor: int) -> Tuple[Optional[int], str]:
    """The list index S[i] is, by its address, or None (new). Also how it was found."""
    sig = S[i]["sig"]
    nxt = S[i + 1]["sig"] if i + 1 < len(S) else None
    best_far = None
    stay = _run(L, cursor, S, i)            # how far the capture runs on if S[i] is new (inserted at the cursor)
    for j in range(cursor + 1, len(L)):
        e = L[j]
        if e["sig"] != sig:
            continue
        above = L[j - 1]["nid"] if j > 0 else None
        old_aboves = {a[0] for a in e["addresses"]}
        old_below_sigs = {by_nid[a[1]]["sig"] for a in e["addresses"] if a[1] in by_nid}
        up = prev == above or (prev is not None and prev in old_aboves)
        down = nxt == _sig_at(L, j + 1) or (nxt is not None and nxt in old_below_sigs)
        if j == cursor + 1:
            if up and down:
                return j, "address"
            if up or down:
                return j, "address up" if up else "address down"
            continue
        if not (up or down):
            continue
        r = _run(L, j, S, i)
        if r < min(CONFIRM, len(S) - 1 - i):
            continue
        # the jump places S[i] itself too (r + 1); staying makes S[i] a new line that pairs nothing
        if up and down and r + 1 >= stay:                      # both sides: the nearest such is it
            return j, "address (jump)"
        if r + 1 > stay and best_far is None:
            best_far = j
    if best_far is not None:
        return best_far, "address (jump, one side)"
    return None, "new"


def fold(nl: Dict[str, Any], S: List[Dict[str, Any]], label: str) -> Dict[str, Any]:
    """Fold one flattened capture into the list. Returns counts for the console."""
    cap = len(nl["captures"])
    L = nl["nodes"]
    by_nid = {e["nid"]: e for e in L}
    ids: List[str] = []
    cursor, prev = -1, None
    how: Dict[str, int] = {}
    skipped = 0
    for i in range(len(S)):
        j, why = _place(L, by_nid, S, i, prev, cursor)
        if j is None:
            e = _entry(nl, S[i], cap, prev)
            j = cursor + 1
            L.insert(j, e)
            by_nid[e["nid"]] = e
        else:
            skipped += j - cursor - 1
        how[why] = how.get(why, 0) + 1
        e = L[j]
        e["seen"].append(cap)
        if S[i]["th"] and S[i]["th"] not in e["texts"]:
            e["texts"].append(S[i]["th"])
        ids.append(e["nid"])
        cursor, prev = j, e["nid"]
    for i, nid in enumerate(ids):                                # the address each node had in this capture
        addr = [ids[i - 1] if i > 0 else None, ids[i + 1] if i + 1 < len(ids) else None]
        if addr not in by_nid[nid]["addresses"]:
            by_nid[nid]["addresses"].append(addr)
    _looks(by_nid, S, ids, cap)
    nl["captures"].append({"label": label, "nodes": len(S)})
    return {"capture": label, "nodes": len(S), "matched": len(S) - how.get("new", 0), "new": how.get("new", 0),
            "list skipped": skipped, "list": len(L), "how": how}


def _looks(by_nid: Dict[str, Dict[str, Any]], S: List[Dict[str, Any]], ids: List[str], cap: int) -> None:
    """Step 5: the look of each node this capture shows first, and the box of each node this capture shows
    first with a box (base: the box; later: an offset from the nearest anchor, above first)."""
    boxed = {nid for nid, e in by_nid.items() if e.get("box") or e.get("at")}   # before this capture
    for i, nid in enumerate(ids):
        e, c = by_nid[nid], S[i]
        if "look" not in e:
            p = c.get("parent", -1)
            e["look"] = {"cap": cap, "ctype": c.get("ctype"), "type_name": c.get("type_name") or c["type"],
                         "nh": c.get("nh", ""), "vh": c.get("vh", ""), "key": c.get("key", ""),
                         "required": bool(c.get("required")), "disabled": bool(c.get("disabled")),
                         "present": c.get("present", True), "active": bool(c.get("active")),
                         "parent": ids[p] if isinstance(p, int) and 0 <= p < i else None}
        r = c.get("rect")
        if nid in boxed or e.get("box") or e.get("at") or not r or not render._pos(r):
            continue
        if cap == 0:
            e["box"] = list(r)
            continue
        anchor = None
        for d in range(1, len(ids)):
            for k in (i - d, i + d):
                if 0 <= k < len(ids) and ids[k] in boxed and S[k].get("rect") and render._pos(S[k]["rect"]):
                    anchor = k
                    break
            if anchor is not None:
                break
        if anchor is None:
            e["box"] = list(r)                                   # nothing to hang it on: its own box
        else:
            a = S[anchor]["rect"]
            e["at"] = {"anchor": ids[anchor], "dx": r[0] - a[0], "dy": r[1] - a[1], "w": r[2], "h": r[3]}


def boxes(nl: Dict[str, Any]) -> Dict[str, Optional[List[int]]]:
    """Every list node's box against the base drawing (max_page.boxes on the list)."""
    return mpg.boxes({"nodes": [dict(e, id=e["nid"]) for e in nl["nodes"]]})


def to_page(nl: Dict[str, Any], texts: Dict[str, str]) -> List[Dict[str, Any]]:
    """The list as ONE raw doc render.py draws: the read's own fields, in list order. A node's parent is its
    parent in the capture that first showed it (always above it in the list); a node without one hangs under
    the nearest node above it of a smaller depth. Depth is counted from the parents. Each node carries "seen"
    (k of N captures) and "opt" (not on every capture): render.py dims those. texts: {hash: text}."""
    L = nl["nodes"]
    at = {e["nid"]: j for j, e in enumerate(L)}
    bx = boxes(nl)
    doc: List[Dict[str, Any]] = []
    stack: List[int] = []                                        # list indexes, by depth, for the fallback
    for j, e in enumerate(L):
        lk = e.get("look") or {}
        p = at.get(lk.get("parent"), -1)
        if not 0 <= p < j:
            while stack and (L[stack[-1]]["depth"] or 0) >= (e["depth"] or 0):
                stack.pop()
            p = stack[-1] if stack else -1
        while stack and stack[-1] != p:
            stack.pop()
        stack.append(j)
        depth = doc[p]["depth"] + 1 if p >= 0 else 0
        doc.append({"parent": p, "depth": depth, "ctype": lk.get("ctype"),
                    "type_name": lk.get("type_name") or e["type"],
                    "name": texts.get(lk.get("nh") or "", ""), "value": texts.get(lk.get("vh") or "", ""),
                    "rect": bx.get(e["nid"]), "id": e["aid"], "cls": e["cls"],
                    "aria": "selected=true" if lk.get("active") else "", "required": bool(lk.get("required")),
                    "disabled": bool(lk.get("disabled")), "key": lk.get("key") or f"{e['nid']} {e['sig']}",
                    "origin": "attached" if e["added_by"] > 0 else "anchor",
                    "first": nl["captures"][e["seen"][0]]["label"] if e["seen"] else None,
                    "last": nl["captures"][e["seen"][-1]]["label"] if e["seen"] else None,
                    "values": None, "present": lk.get("present", True),
                    "seen": f"{len(e['seen'])} of {len(nl['captures'])}", "opt": len(e["seen"]) < len(nl["captures"])})
    return doc


def address(nl: Dict[str, Any], j: int) -> List[Optional[str]]:
    """A list node's current nodeAddress: [the node above, the node under]."""
    L = nl["nodes"]
    return [L[j - 1]["nid"] if j > 0 else None, L[j + 1]["nid"] if j + 1 < len(L) else None]


def build(recs: List[Tuple[Dict[str, Any], str]], fullest_first: bool = True) -> Tuple[Dict[str, Any], List[dict], Dict[str, str]]:
    """The nodeList of one link from its comp pages [(rec, label)]. Returns (list, fold reports, {hash: text})."""
    nl, reports = build_from_flats([(flatten(r), lbl) for r, lbl in recs], fullest_first, C.page_key(recs[0][0]))
    texts: Dict[str, str] = {}
    for r, _ in recs:
        for c in flatten(r):
            for h, t in ((c["th"], c["text"]), (c["nh"], c["name"]), (c["vh"], c["value"])):
                if h:
                    texts.setdefault(h, t)
    return nl, reports, texts


def build_from_flats(flats: List[Tuple[List[Dict[str, Any]], str]], fullest_first: bool = True,
                     page: str = "") -> Tuple[Dict[str, Any], List[dict]]:
    """The nodeList from flattened captures [(lines, label)]; each node's current address filled in."""
    flats = list(flats)
    if fullest_first:
        flats.sort(key=lambda x: -len(x[0]))                     # stable: equal sizes keep the given order
    nl = empty(page)
    reports = []
    for S, lbl in flats:
        reports.append(fold(nl, S, lbl))
    for j, e in enumerate(nl["nodes"]):
        e["address"] = address(nl, j)
    return nl, reports


# ---------------------------------------------------------------- files

def json_path(page: str, folder: Path = None) -> Path:
    return (folder or OUT) / f"nodelist_{page_slug(page)}.json"


def html_path(page: str, folder: Path = None) -> Path:
    return (folder or OUT) / f"nodelist_{page_slug(page)}.html"


def page_path(page: str, folder: Path = None, outline: bool = False) -> Path:
    return (folder or OUT) / f"nodelist_page_{page_slug(page)}{'_outline' if outline else ''}.html"


def build_page(nl: Dict[str, Any], texts: Dict[str, str], comp_view: str = "present",
               outline: bool = False) -> Tuple[str, Dict[str, Any]]:
    """(html, summary): the list drawn by render.py, as it draws a read."""
    meta = {"kind": "nodelist", "source": json_path(nl["page"]).name, "index": None,
            "label": f"nodeList: {len(nl['nodes'])} nodes from {len(nl['captures'])} capture(s), base "
                     + (nl["captures"][0]["label"] if nl["captures"] else "-"),
            "page": nl["page"], "title": "", "browser": "", "anchor": ""}
    return render.build([to_page(nl, texts)], meta, doc=0, comp_view=comp_view, outline=outline)


def build_html(nl: Dict[str, Any], texts: Dict[str, str]) -> str:
    shown = {h: (t if len(t) <= TEXT_LEN else t[:TEXT_LEN - 1] + "…") for h, t in texts.items()}
    data = {"page": nl["page"], "captures": nl["captures"], "nodes": nl["nodes"], "texts": shown}
    blob = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).replace("</", "<\\/")
    return TEMPLATE.replace("/*DATA*/null", blob)


def write(nl: Dict[str, Any], texts: Dict[str, str], folder: Path = None) -> Tuple[Path, Path]:
    folder = folder or OUT
    folder.mkdir(parents=True, exist_ok=True)
    jp, hp = json_path(nl["page"], folder), html_path(nl["page"], folder)
    jp.write_text(json.dumps(nl, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8", newline="\n")
    hp.write_text(build_html(nl, texts), encoding="utf-8", newline="\n")
    return jp, hp


def write_page(nl: Dict[str, Any], texts: Dict[str, str], folder: Path = None, comp_view: str = "present",
               outline: bool = False) -> Tuple[Path, Dict[str, Any]]:
    folder = folder or OUT
    folder.mkdir(parents=True, exist_ok=True)
    pp = page_path(nl["page"], folder, outline)
    html, summary = build_page(nl, texts, comp_view, outline)
    pp.write_text(html, encoding="utf-8", newline="\n")
    return pp, summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="nodeList: every node of a link, flat, each placed by its nodeAddress.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build the nodeList of each link from these captures")
    b.add_argument("files", nargs="+")
    b.add_argument("--in-order", action="store_true", help="fold in the order given (default: fullest first)")
    b.add_argument("--comp-view", default="present", choices=["present", "all"],
                   help="page: draw only nodes present in the capture that showed them first (default), or all")
    b.add_argument("--outline", action="store_true", help="page: outline every container (render.py --outline)")
    b.add_argument("--open", action="store_true", help="open the page (and the list)")
    a = ap.parse_args(argv)

    by_page: Dict[str, List[Tuple[Dict[str, Any], str]]] = {}
    for name in a.files:
        p = Path(name)
        if not p.exists():
            print(f"No such file: {p}")
            return 1
        for rec in mpg._load_files(p):
            by_page.setdefault(C.page_key(rec), []).append((rec, str(rec.get("session") or p.stem)))
    for page, recs in by_page.items():
        nl, reports, texts = build(recs, fullest_first=not a.in_order)
        for r in reports:
            how = ", ".join(f"{k} {v}" for k, v in sorted(r["how"].items()))
            print(f"{r['capture']}: {r['nodes']} nodes -> {r['matched']} on the list, {r['new']} new "
                  f"(list skipped {r['list skipped']}); list now {r['list']}  [{how}]")
        jp, hp = write(nl, texts)
        pp, summary = write_page(nl, texts, comp_view=a.comp_view, outline=a.outline)
        s = summary["sections"][0]
        print(f"{page}: {len(nl['nodes'])} node(s) from {len(nl['captures'])} capture(s); page: {s['texts']} texts, "
              f"{s['boxes']} boxes, {s['overlaps']} overlapping texts\n-> {jp}\n-> {hp}\n-> {pp}")
        if a.open:
            webbrowser.open(pp.resolve().as_uri())
            webbrowser.open(hp.resolve().as_uri())
    return 0


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>nodeList</title>
<style>
  :root { --bg:#f4f4f6; --ink:#1d1d1f; --muted:#6e6e73; --line:#d9d9de; --card:#fff; --new:#e8590c; --opt:#868e96; --hi:#fff3bf; }
  @media (prefers-color-scheme: dark) { :root { --bg:#1c1c1e; --ink:#e5e5ea; --muted:#98989d; --line:#3a3a3c; --card:#2c2c2e; --hi:#5c4a00; } }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font:13px/1.45 system-ui, "Segoe UI", sans-serif; }
  header { padding:10px 16px; border-bottom:1px solid var(--line); position:sticky; top:0; background:var(--bg); z-index:2; }
  h1 { font-size:16px; margin:0 0 4px; }
  .meta { color:var(--muted); overflow-wrap:anywhere; }
  .bar { margin-top:6px; display:flex; gap:14px; flex-wrap:wrap; align-items:center; }
  table { border-collapse:collapse; width:100%; background:var(--card); }
  th, td { border-bottom:1px solid var(--line); padding:2px 6px; text-align:left; vertical-align:top; white-space:nowrap; }
  th { position:sticky; top:84px; background:var(--card); font-weight:600; }
  td.t { white-space:normal; overflow-wrap:anywhere; min-width:200px; }
  code { font:11px ui-monospace, Consolas, monospace; }
  tr.new td:first-child { border-left:4px solid var(--new); }
  tr.opt { color:var(--opt); }
  tr.hi { background:var(--hi); }
  a { color:inherit; }
  .tag { font-size:11px; padding:0 4px; border-radius:3px; background:var(--new); color:#fff; }
  main { padding:8px 16px 40px; }
</style>
</head>
<body>
<header>
  <h1>nodeList - every node of one link, flat, placed by its nodeAddress</h1>
  <div class="meta" id="meta"></div>
  <div class="bar">
    <label>Show <select id="flt"><option value="all">all nodes</option><option value="new">nodes added after the base capture</option><option value="opt">nodes not on every capture</option><option value="txt">nodes with text</option></select></label>
    <label>Find <input id="q" placeholder="type, class, id or text"></label>
    <span class="meta" id="count"></span>
  </div>
</header>
<main><table><thead><tr><th>#</th><th>id</th><th>shape</th><th>text</th><th>nodeAddress (above / under)</th><th>seen</th><th>added</th></tr></thead><tbody id="rows"></tbody></table></main>
<script>
const D = /*DATA*/null;
const $ = id => document.getElementById(id);
const mk = (t, c, x) => { const e = document.createElement(t); if (c) e.className = c; if (x != null) e.textContent = x; return e; };
const N = D.captures.length, pos = {};
D.nodes.forEach((n, i) => pos[n.nid] = i);
$('meta').textContent = 'Page: ' + D.page + '  |  ' + D.nodes.length + ' nodes from ' + N + ' capture(s): '
  + D.captures.map((c, i) => (i ? '' : 'base ') + c.label + ' (' + c.nodes + ')').join(', ')
  + '. Texts are what these captures showed (client data, this PC only).';
const link = nid => { if (!nid) return mk('span', 'meta', '(edge)'); const a = mk('a', null, nid); a.href = '#' + nid;
  a.onclick = e => { e.preventDefault(); jump(nid); }; return a; };
const rows = [];
D.nodes.forEach((n, i) => {
  const tr = mk('tr', (n.added_by > 0 ? 'new ' : '') + (n.seen.length < N ? 'opt' : '')); tr.id = n.nid;
  tr.append(mk('td', 'meta', String(i + 1)), mk('td', null, n.nid));
  const sh = mk('td'); const c = mk('code', null, n.sig); c.style.paddingLeft = (n.depth * 8) + 'px'; sh.append(c); tr.append(sh);
  tr.append(mk('td', 't', n.texts.map(h => D.texts[h] || h).join('  |  ')));
  const ad = mk('td'); ad.append(link(n.address[0]), ' / ', link(n.address[1]));
  const old = n.addresses.filter(a => a[0] !== n.address[0] || a[1] !== n.address[1]);
  if (old.length) { ad.append(mk('div', 'meta', 'also seen at: ')); old.forEach(a => { const d = mk('div', 'meta'); d.append(link(a[0]), ' / ', link(a[1])); ad.append(d); }); }
  tr.append(ad);
  tr.append(mk('td', null, n.seen.length + ' of ' + N));
  const ab = mk('td');
  if (n.added_by > 0) { ab.append(mk('span', 'tag', 'new in ' + D.captures[n.added_by].label), ' under '); ab.append(link(n.under)); }
  else ab.append(mk('span', 'meta', 'base'));
  tr.append(ab);
  rows.push([tr, n, (n.sig + ' ' + n.texts.map(h => D.texts[h] || '').join(' ')).toLowerCase()]);
  $('rows').append(tr);
});
function apply() {
  const f = $('flt').value, q = $('q').value.trim().toLowerCase(); let k = 0;
  rows.forEach(([tr, n, s]) => { const ok = (f === 'all' || (f === 'new' && n.added_by > 0) || (f === 'opt' && n.seen.length < N)
      || (f === 'txt' && n.texts.length)) && (!q || s.includes(q)); tr.style.display = ok ? '' : 'none'; k += ok; });
  $('count').textContent = k + ' shown';
}
function jump(nid) { $('flt').value = 'all'; $('q').value = ''; apply(); document.querySelectorAll('.hi').forEach(e => e.classList.remove('hi'));
  const tr = $(nid); if (tr) { tr.classList.add('hi'); tr.scrollIntoView({block: 'center'}); } }
$('flt').onchange = apply; $('q').oninput = apply; apply();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
