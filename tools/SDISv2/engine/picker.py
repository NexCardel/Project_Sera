"""
tools/SDISv2/engine/picker.py - ported from tools/pre_dev/class_diff/picker.py
====================================================================================================
Builds one standalone picker page per link from real captures. Not connected to the app: it reads
capture files and two read-only spec files, writes only into output/ (git-ignored), and nothing in the
app opens it.

The pieces it connects:
  max_page_serial   the link's serial maxPage (every card kept and numbered, the fullest client as base),
                    rebuilt from the captures given; output/maxserial_<page>.json
  the captures      the page is drawn from the captures' own texts at their own boxes, so the owner sees
                    the page as it was, not hashes. These texts are client data: the picker page stays
                    on this PC (output/ is git-ignored). --mask hides every text that is not a label.
  SGT specs         core/sgt/specs/sgt_fields.json: the tracker targets (current_dataset fields, profile
                    fields), next to the tracker_dump columns the dataset key is built from
  MCL               the Master Column List labels to map to: --mcl FILE (a JSON list of labels, or of
                    {"label": ...}), else MCL_DEFAULT below. The database is not opened.
  SDIS fields       names already registered (<Sera data>/sdis_fields.json, read only, when it exists)

In the page:
  * every UIA node of the maxPage can be picked: click it on the page (Alt+click or the Up button for the
    container under it), or in the node tree (with a search box);
  * the selected node gets a form: the SDIS field (name, label, value type), the MCL column and the
    tracker dump field it feeds, and - for a node inside a numbered card - "this card only" or "every
    card" (one tracker row per card);
  * Picks autosave in the browser (localStorage, per page link) and come back when the page is opened
    again. Download fields.json saves the fields to a file; Load fields.json continues an earlier file. fields_live.py
    tests a fields.json on real pages through the capture worker.

    python -m tools.SDISv2.engine.picker FILE [FILE ...] [--fields F.json] [--mcl M.json] [--mask] [--open]
"""

import argparse
import json
import sys
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent

from . import max_page as mpg                                  # noqa: E402
from . import max_page_serial as mps                           # noqa: E402
from . import render                                           # noqa: E402
from .keys import page_slug                    # noqa: E402

REPO = HERE.parents[2]
SGT_SPECS = REPO / "core" / "sgt" / "specs" / "sgt_fields.json"
FIELDS_VERSION = 1

# The tracker_dump columns a dataset row is keyed and shown by (docs/data-model.md, core/dataset_key).
TRACKER_COLUMNS = [
    ("identifier", "PAN / GSTIN / TAN - the dataset key's IDENTIFIER (client matching)"),
    ("form", "form_type - the dataset key's FORM (ITR4, GSTR1, ...)"),
    ("period_label", "period_label - the dataset key's PERIOD (AY 2026-27, May 2026, ...)"),
    ("preference", "preference - Original / Revised (added to the key unless Original)"),
    ("arn_number", "arn_number - ARN / acknowledgement number"),
    ("status", "status - Not Submitted / Draft / Submitted / Verified ladder"),
]
# Used when no --mcl file is given: the column labels the docs name. The owner's real list is in master.db.
MCL_DEFAULT = ["PAN", "GST ID", "GST Password", "Name", "Company Name", "Proprietor Name", "TAN", "Email",
               "Phone", "Date of Birth", "Address", "Income Tax Password", "User ID"]
VALUE_TYPES = ["text", "number", "amount", "date", "period", "alphanumeric", "id", "code", "status", "name",
               "sentence", "label", "control"]


# ---------------------------------------------------------------- targets

def tracker_targets(specs: Path = SGT_SPECS) -> List[Dict[str, str]]:
    """The tracker dump columns, then SGT's current_dataset and profile fields (sgt_fields.json)."""
    out = [{"key": k, "label": k, "hint": h} for k, h in TRACKER_COLUMNS]
    have = {t["key"] for t in out}
    try:
        d = json.loads(specs.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    for sec, prefix in (("current_dataset", "dataset."), ("profile", "profile.")):
        v = d.get(sec)
        items = v.get("fields", []) if isinstance(v, dict) else (v or [])
        for f in sorted({x.get("field") for x in items if isinstance(x, dict) and x.get("field")}):
            key = prefix + f
            if key not in have:
                have.add(key)
                out.append({"key": key, "label": key, "hint": f"SGT {sec} field '{f}' (raw_payload_json)"})
    return out


def mcl_labels(path: Optional[Path]) -> List[str]:
    if not path:
        return list(MCL_DEFAULT)
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    out = [x.get("label", "") if isinstance(x, dict) else str(x) for x in d]
    return [x for x in out if x]


def sdis_names() -> List[str]:
    """Names of field already in use. SDISv2 reads nothing of v1 (its sdis_fields.json text specs), so none:
    the catalog checks a name's uniqueness within its link itself."""
    return []


# ---------------------------------------------------------------- the page data

def texts_of(mp: Dict[str, Any], caps: List[mps.SerialCapture]) -> Dict[str, str]:
    """{node id: the text a real capture shows there}: the base capture first, then the others (an inline
    extra gets the text of the capture it came from)."""
    out: Dict[str, str] = {}
    order = sorted(caps, key=lambda c: (c.label != mp["variants"][0]["base"] if mp["variants"] else 0, c.label))
    for v in mp["variants"]:
        fv = mpg.flat(v)
        for c in order:
            pr = mpg.plan(fv, c.fl)["pair"]
            for i, j in pr.items():
                nid = v["nodes"][i]["id"]
                if nid not in out and c.fl[j]["plain"]:
                    out[nid] = c.fl[j]["plain"]
    return out


def template_texts(v: Dict[str, Any], ch: Dict[str, List[str]]) -> set:
    """Node ids whose text --mask keeps: a maxPage label (two clients show it the same), a text typed as a
    label or control, or a text that repeats in two or more numbered cards (a value differs per card)."""
    cards_of: Dict[str, set] = {}
    for n in v["nodes"]:
        if n["h"] and ch[n["front"]]:
            cards_of.setdefault(n["h"], set()).add(ch[n["front"]][0])
    return {n["id"] for n in v["nodes"]
            if n.get("label") or n.get("vt") in ("label", "control") or len(cards_of.get(n["h"], ())) >= 2}


def looks(v: Dict[str, Any], bx: Dict[str, Any], txt: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
    """{node id: how render.py would draw it}, so the catalog page looks like the raw view render:
      tx  the node draws its text (the innermost named node wins), fs its font px, ln inside a link,
          ic an icon font glyph shown as its U+ codes
      bx  the node draws a look of its own (button, edit box, table, image...)
      tn  its control type name (the look's CSS class)
      nt  drawn texts at or below it (the outline hides wrappers of fewer than 2)
    Decided twice: once over the nodes on screen at the fullest moment (the page), once over every node,
    which gives the nodes from other moments ("away") the look they had then."""
    order = v["nodes"]
    at = {n["id"]: k for k, n in enumerate(order)}

    def raw(away_out):
        out = []
        for n in order:
            ct = n.get("ctype")
            if ct is None and str(n.get("type", "")).isdigit():
                ct = int(n["type"])
            out.append({"parent": at.get(n["parent"], -1), "ctype": ct, "name": txt.get(n["id"], ""),
                        "rect": bx.get(n["id"]), "present": not (away_out and n.get("away"))})
        return out

    res: Dict[str, Dict[str, Any]] = {}
    lh = None
    for comp_view in ("present", "all"):
        nodes = render._norm(raw(True))
        render._decide(nodes, comp_view)
        if lh is None:
            lh = render._line_h(nodes)
        kids: Dict[int, List[int]] = {}
        for n in nodes:
            if n["p"] >= 0:
                kids.setdefault(n["p"], []).append(n["i"])
        held: Dict[int, int] = {}
        for n in nodes:                           # bottom-up without recursion (any node order)
            if n["text_drawn"]:
                k, hops = n["i"], 0
                while k >= 0 and hops < 512:
                    held[k] = held.get(k, 0) + 1
                    k, hops = nodes[k]["p"], hops + 1
        for n in nodes:
            nid = order[n["i"]]["id"]
            if nid in res or (comp_view == "present" and not n["in_view"]):
                continue
            o: Dict[str, Any] = {"tn": n["type"], "tx": bool(n["text_drawn"]), "bx": bool(n["box_drawn"]),
                                 "nt": held.get(n["i"], 0)}
            if n["text_drawn"]:
                e = render._el(n, "text", lh, 0, 0)
                o["fs"], o["ln"] = e["fs"], bool(e["link"])
                if e["icon"]:
                    o["ic"] = e["txt"]
            res[nid] = o
    return res


def page_data(mp: Dict[str, Any], caps: List[mps.SerialCapture], mask: bool = False,
              mcl: Optional[List[str]] = None, fields: Optional[Dict[str, Any]] = None,
              texts: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """texts: {node id: text} already worked out (the catalog keeps them); else taken from caps."""
    txt = texts if texts is not None else texts_of(mp, caps)
    variants = []
    for v in mp["variants"]:
        bx = mpg.boxes(v)
        ch = mps.chains(v)
        kids = {n["parent"] for n in v["nodes"]}
        keep = template_texts(v, ch) if mask else set()
        lk = looks(v, bx, {n["id"]: txt.get(n["id"], "") for n in v["nodes"]})
        nodes = []
        for n in v["nodes"]:
            t = txt.get(n["id"], "")
            if mask and t and n["id"] not in keep:
                t = f"[{n.get('vt') or 'text'}]"
            c = n.get("card")
            nodes.append({"f": n["front"], "id": n["id"], "p": n["parent"], "t": n["type"], "b": bx.get(n["id"]),
                          "x": t, "vt": n.get("vt", ""), "seen": n["seen"], "how": n["how"], "ch": ch[n["front"]],
                          "keyed": bool(c and c.get("repeat") in mps.KEYED), "path": n["path"],
                          "leaf": n["id"] not in kids, "away": bool(n.get("away")), **lk.get(n["id"], {})})
        variants.append({"id": v["id"], "of": v["of"], "base": v["base"], "nodes": nodes,
                         "attach": v.get("attach", [])})
    return {"page": mp["page"], "slug": page_slug(mp["page"]), "captures": list(mp["captures"]),
            "masked": mask, "variants": variants, "maxpage": mps.json_path(mp["page"]).name,
            "targets": {"tracker": tracker_targets(), "mcl": mcl or list(MCL_DEFAULT), "sdis": sdis_names(),
                        "vts": VALUE_TYPES},
            "fields": (fields or {}).get("fields", []), "version": FIELDS_VERSION}


def build_html(data: Dict[str, Any]) -> str:
    blob = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).replace("</", "<\\/")
    return TEMPLATE.replace("/*DATA*/null", blob)


def html_path(page: str) -> Path:
    return mps.OUT / f"picker_{page_slug(page)}.html"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The HTML picker (prototype, not in the app).")
    ap.add_argument("files", nargs="+", help="comp_*.json, capture_*.json or reads_*.jsonl of the link(s)")
    ap.add_argument("--fields", help="an earlier fields.json to continue")
    ap.add_argument("--mcl", help="a JSON list of the MCL column labels (else a default list)")
    ap.add_argument("--mask", action="store_true", help="hide every text that is not a label")
    ap.add_argument("--sessions-are-clients", action="store_true")
    ap.add_argument("--open", action="store_true")
    a = ap.parse_args(argv)
    by_page: Dict[str, List[mps.SerialCapture]] = {}
    for name in a.files:
        p = Path(name)
        if not p.exists():
            print(f"No such file: {p}")
            return 1
        for rec in mpg._load_files(p):
            c = mps.SerialCapture(rec, f"{rec.get('session') or p.stem}", a.sessions_are_clients)
            by_page.setdefault(c.page, []).append(c)
    fields = json.loads(Path(a.fields).read_text(encoding="utf-8")) if a.fields else None
    mcl = mcl_labels(Path(a.mcl)) if a.mcl else None
    for page, caps in by_page.items():
        mp = mps.build(caps, page)
        mps.save(mp)
        f = fields if fields and fields.get("link") == page else None
        h = html_path(page)
        h.write_text(build_html(page_data(mp, caps, a.mask, mcl, f)), encoding="utf-8", newline="\n")
        print(f"{page}: {len(caps)} capture(s), base {mp['variants'][0]['base']}, "
              f"{sum(len(v['nodes']) for v in mp['variants'])} nodes\n-> {mps.json_path(page)}\n-> {h}")
        if a.open:
            webbrowser.open(h.resolve().as_uri())
    return 0


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SDIS picker</title>
<style>
  :root { --bg:#f3f4f6; --ink:#1f2328; --muted:#656d76; --line:#d0d7de; --panel:#fff; --sel:#f59f00;
          --pick:#2f9e44; --accent:#1971c2; --opt:#868e96; --inl:#e8590c; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font:13px/1.45 system-ui, "Segoe UI", sans-serif;
         height:100vh; display:flex; flex-direction:column; }
  header { padding:8px 14px; border-bottom:1px solid var(--line); background:var(--panel); display:flex; gap:16px; align-items:center; flex-wrap:wrap; }
  header h1 { font-size:15px; margin:0; } .meta { color:var(--muted); font-size:12px; overflow-wrap:anywhere; }
  .tabs button { border:1px solid var(--line); background:var(--bg); padding:3px 10px; border-radius:4px; cursor:pointer; }
  .tabs button.on { background:var(--accent); color:#fff; border-color:var(--accent); }
  #wrap { flex:1; display:flex; min-height:0; }
  #pagebox { flex:1 1 auto; overflow:auto; padding:12px; min-width:0; }
  #canvas { position:relative; background:#fff; box-shadow:0 1px 6px rgba(0,0,0,.18); margin:0 auto; }
  #canvas .n { position:absolute; overflow:hidden; white-space:nowrap; cursor:pointer; line-height:1.15; color:#222; }
  #canvas .c { border:1px solid transparent; }
  #canvas .c:hover { border-color:#adb5bd; background:rgba(25,113,194,.04); }
  #canvas .l:hover { outline:1px solid var(--accent); }
  #canvas .Button, #canvas .MenuItem, #canvas .Tab { background:#e7f1fb; border-radius:3px; color:#0b4f91; }
  #canvas .Hyperlink { color:#1864ab; text-decoration:underline; }
  #canvas .Edit, #canvas .ComboBox { background:#fff; border:1px solid #adb5bd; border-radius:2px; }
  #canvas .Image { background:#f1f3f5; color:#868e96; font-style:italic; }
  #canvas .opt { outline:1px dashed var(--opt); }
  #canvas .inline { background:rgba(232,89,12,.12); }
  #canvas .picked { background:rgba(47,158,68,.22) !important; outline:2px solid var(--pick); }
  #canvas .sel { outline:3px solid var(--sel) !important; z-index:50; background:rgba(245,159,0,.12); }
  #canvas .card-tag { position:absolute; font-size:9px; color:#2b8a3e; background:#ebfbee; border:1px solid #b2f2bb; padding:0 3px; border-radius:3px; pointer-events:none; z-index:40; }
  aside { flex:0 0 420px; border-left:1px solid var(--line); background:var(--panel); display:flex; flex-direction:column; min-height:0; }
  .sec { padding:8px 12px; border-bottom:1px solid var(--line); }
  .sec h2 { font-size:12px; text-transform:uppercase; letter-spacing:.04em; color:var(--muted); margin:0 0 6px; }
  #tree { flex:1 1 40%; overflow:auto; font:12px ui-monospace, Consolas, monospace; padding:4px 0; min-height:120px; }
  #tree div { padding:1px 8px; white-space:nowrap; cursor:pointer; }
  #tree div:hover { background:#f1f3f5; } #tree div.sel { background:#fff3bf; } #tree div.picked { color:var(--pick); font-weight:600; }
  #tree .ty { color:#7048e8; } #tree .tx { color:#1f2328; } #tree .cd { color:#2b8a3e; }
  label.f { display:block; margin:4px 0 2px; color:var(--muted); font-size:12px; }
  input[type=text], select { width:100%; padding:4px 6px; border:1px solid var(--line); border-radius:4px; font:inherit; background:#fff; color:inherit; }
  .row { display:flex; gap:8px; } .row > * { flex:1; }
  button.act { padding:5px 10px; border:1px solid var(--accent); background:var(--accent); color:#fff; border-radius:4px; cursor:pointer; }
  button.ghost { padding:4px 9px; border:1px solid var(--line); background:#fff; border-radius:4px; cursor:pointer; }
  .crumbs span { cursor:pointer; color:var(--accent); } .crumbs span:hover { text-decoration:underline; }
  .warn { color:#c92a2a; font-size:12px; } .hint { color:var(--muted); font-size:11px; }
  table.fl { width:100%; border-collapse:collapse; font-size:12px; } .fl td, .fl th { border-bottom:1px solid var(--line); padding:3px 4px; text-align:left; vertical-align:top; }
  .fl tr:hover td { background:#f8f9fa; cursor:pointer; }
  #fields { max-height:30vh; overflow:auto; }
</style>
</head>
<body>
<header>
  <h1>SDIS picker <span class="meta">(prototype)</span></h1>
  <div class="tabs" id="tabs"></div>
  <div class="meta" id="meta"></div>
  <div style="margin-left:auto; display:flex; gap:6px">
    <span class="meta" id="note"></span>
    <button class="ghost" id="load">Load fields.json</button><input type="file" id="file" accept=".json" hidden>
    <button class="act" id="save">Download fields.json</button>
  </div>
</header>
<div id="wrap">
  <div id="pagebox"><div id="canvas"></div></div>
  <aside>
    <div class="sec" id="nodeinfo"><h2>Node</h2><div class="hint">Click any element on the page, or a line in the tree. Alt+click picks the container under it.</div></div>
    <div class="sec" id="form" hidden></div>
    <div class="sec"><h2>Fields (<span id="nfields">0</span>)</h2><div id="fields"></div></div>
    <div class="sec" style="padding-bottom:4px"><h2>All nodes</h2><input type="text" id="q" placeholder="Search text, type or id..."></div>
    <div id="tree"></div>
  </aside>
</div>
<script>
const D = /*DATA*/null;
const $ = id => document.getElementById(id);
const mk = (t, c, x) => { const e = document.createElement(t); if (c) e.className = c; if (x != null) e.textContent = x; return e; };
let cur = 0, sel = null;
let fields = (D.fields || []).map(f => Object.assign({}, f));
// autosave: the picks live in this browser too, so closing or reloading the tab does not lose them
const KEY = 'sdis-picker:' + D.page;
const note = t => { $('note').textContent = t; };
function store() {
  try { localStorage.setItem(KEY, JSON.stringify({ at: new Date().toISOString(), fields })); note(fields.length ? 'Autosaved ' + fields.length + ' field(s) in this browser' : ''); }
  catch (err) { note('Autosave failed: ' + err.message + ' - use Download fields.json'); }
}
(function restore() {
  let s = null; try { s = JSON.parse(localStorage.getItem(KEY) || 'null'); } catch (err) { s = null; }
  if (!s || !Array.isArray(s.fields) || !s.fields.length) return;
  if (fields.length && JSON.stringify(s.fields) !== JSON.stringify(fields)
      && !confirm('This browser has ' + s.fields.length + ' autosaved field(s) from ' + s.at + '.\nOK: use them.  Cancel: use the ' + fields.length + ' field(s) of --fields.')) return;
  fields = s.fields;
})();
const V = () => D.variants[cur];
const byId = {}; D.variants.forEach(v => { byId[v.id] = {}; v.nodes.forEach(n => byId[v.id][n.id] = n); });
const node = id => byId[V().id][id];
const fieldOf = n => fields.find(f => f.front === n.f);
$('meta').textContent = D.page + '  |  ' + D.captures.length + ' capture(s): ' + D.captures.join(', ') + (D.masked ? '  |  values masked' : '  |  real texts from the captures (client data: this file stays on this PC)');

function tabs() {
  const t = $('tabs'); t.innerHTML = '';
  D.variants.forEach((v, i) => {
    const b = mk('button', i === cur ? 'on' : '', i === 0 ? 'Main page' : 'Page ' + (i + 1) + ' (variant ' + v.id + ')');
    b.title = v.of + ' capture(s), base ' + v.base;
    b.onclick = () => { cur = i; sel = null; render(); };
    t.append(b);
  });
}
function depth(n) { let d = 0, p = n; while (p && p.p && d < 300) { p = node(p.p); d++; } return d; }
function label(n) {
  const tx = n.x ? '"' + (n.x.length > 60 ? n.x.slice(0, 57) + '...' : n.x) + '"' : '';
  return n.t + (tx ? ' ' + tx : '');
}
let els = {};
function draw() {
  const cv = $('canvas'); cv.innerHTML = ''; els = {};
  const ns = V().nodes.filter(n => n.b && n.b[2] > 0 && n.b[3] > 0);
  if (!ns.length) { cv.append(mk('div', 'hint', 'No boxes on this page.')); return; }
  const ox = Math.min(...ns.map(n => n.b[0])), oy = Math.min(...ns.map(n => n.b[1]));
  const W = Math.max(...ns.map(n => n.b[0] + n.b[2])) - ox, H = Math.max(...ns.map(n => n.b[1] + n.b[3])) - oy;
  const avail = Math.max(400, $('pagebox').clientWidth - 30), sc = Math.min(1, avail / W);
  cv.style.width = W * sc + 'px'; cv.style.height = H * sc + 'px';
  const dep = {}; ns.forEach(n => dep[n.id] = depth(n));
  // text is drawn only on a node with no text anywhere below it (not just in its direct children)
  const byId = {}, textBelow = new Set(); V().nodes.forEach(k => { byId[k.id] = k; });
  V().nodes.forEach(k => { if (!k.x) return; for (let p = k.p; p && !textBelow.has(p); p = byId[p] && byId[p].p) textBelow.add(p); });
  const order = ns.slice().sort((a, b) => (a.leaf - b.leaf) || (dep[a.id] - dep[b.id]) || (b.b[2] * b.b[3] - a.b[2] * a.b[3]));
  order.forEach(n => {
    const leaf = n.leaf || (n.x && !textBelow.has(n.id));
    const d = mk('div', 'n ' + (leaf ? 'l ' : 'c ') + n.t);
    if (leaf) d.textContent = n.x || (n.t === 'Image' ? 'image' : '');
    if (n.seen < V().of) d.classList.add('opt');
    if (n.how !== 'base') d.classList.add('inline');
    if (fieldOf(n)) d.classList.add('picked');
    Object.assign(d.style, { left: (n.b[0] - ox) * sc + 'px', top: (n.b[1] - oy) * sc + 'px',
      width: Math.max(2, n.b[2] * sc) + 'px', height: Math.max(2, n.b[3] * sc) + 'px',
      zIndex: 1 + dep[n.id] + (leaf ? 20 : 0), fontSize: Math.max(7, Math.min(14, n.b[3] * sc * 0.72)) + 'px' });
    d.title = label(n) + (n.ch.length ? '\n' + n.ch.join(' > ') : '');
    d.onclick = e => { e.stopPropagation(); select(e.altKey && n.p ? node(n.p) : n); };
    els[n.id] = d; cv.append(d);
    if (n.keyed) {
      const nth = n.ch.length ? n.ch[n.ch.length - 1] : '';
      const tag = mk('div', 'card-tag', nth.replace(/^.* #/, '#'));
      Object.assign(tag.style, { left: (n.b[0] - ox) * sc + 2 + 'px', top: (n.b[1] - oy) * sc + 1 + 'px' });
      cv.append(tag);
    }
  });
}
let treeEls = {};
function tree() {
  const t = $('tree'); t.innerHTML = ''; treeEls = {};
  const q = $('q').value.trim().toLowerCase();
  V().nodes.forEach(n => {
    const hay = (n.t + ' ' + n.x + ' ' + n.f + ' ' + n.path).toLowerCase();
    if (q && !hay.includes(q)) return;
    const d = mk('div', fieldOf(n) ? 'picked' : '');
    d.style.paddingLeft = 8 + (q ? 0 : depth(n) * 10) + 'px';
    d.append(mk('span', 'ty', n.t), document.createTextNode(' '));
    if (n.x) d.append(mk('span', 'tx', '"' + (n.x.length > 50 ? n.x.slice(0, 47) + '...' : n.x) + '"'), document.createTextNode(' '));
    if (n.keyed) d.append(mk('span', 'cd', n.ch[n.ch.length - 1].replace(/^.* #/, '#')));
    d.append(mk('span', 'hint', ' ' + n.f));
    d.onclick = () => select(n, true);
    treeEls[n.id] = d; t.append(d);
  });
}
function prevLabel(n) {
  // the nearest text before n in page order, for the default field label
  const ns = V().nodes; let i = ns.indexOf(n);
  while (--i >= 0) { const k = ns[i]; if (k.x && k.x !== n.x && (k.vt === 'label' || k.vt === 'text')) return k.x; }
  return '';
}
function slug(s) { return (s || '').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '').slice(0, 40); }
function portalOf() { const h = D.page.split('/')[0].split('.'); return h.length > 2 ? h[h.length - 3] : h[0]; }
function mapFor(front) {
  const map = {}, bad = {};
  D.variants.forEach(v => { const hits = v.nodes.filter(n => n.f === front); if (hits.length === 1) map[v.id] = hits[0].id; else bad[v.id] = hits.length ? hits.length + ' nodes' : 'absent'; });
  return { map, bad };
}
function select(n, scroll) {
  sel = n;
  document.querySelectorAll('.sel').forEach(e => e.classList.remove('sel'));
  if (els[n.id]) { els[n.id].classList.add('sel'); if (scroll) els[n.id].scrollIntoView({ block: 'center', inline: 'nearest' }); }
  if (treeEls[n.id]) { treeEls[n.id].classList.add('sel'); if (!scroll) treeEls[n.id].scrollIntoView({ block: 'nearest' }); }
  info(n); form(n);
}
function info(n) {
  const s = $('nodeinfo'); s.innerHTML = ''; s.append(mk('h2', null, 'Node ' + n.f));
  const cr = mk('div', 'crumbs hint'); const chain = []; let p = n;
  while (p && chain.length < 60) { chain.unshift(p); p = p.p ? node(p.p) : null; }
  chain.slice(-5).forEach((k, i, a) => { const sp = mk('span', null, k.t); sp.onclick = () => select(k, true); cr.append(sp); if (i < a.length - 1) cr.append(document.createTextNode(' > ')); });
  s.append(cr);
  s.append(mk('div', null, label(n)));
  const facts = [n.vt ? 'value type: ' + n.vt : '', n.seen + ' of ' + V().of + ' capture(s)' + (n.seen < V().of ? ' (optional)' : ''),
                 n.how !== 'base' ? 'placed: ' + n.how + ' (some clients only)' : '', n.ch.length ? 'card: ' + n.ch.join(' > ') : ''].filter(Boolean);
  s.append(mk('div', 'hint', facts.join('  |  ')));
  const bar = mk('div'); bar.style.marginTop = '4px';
  const up = mk('button', 'ghost', 'Up: select the container'); up.disabled = !n.p; up.onclick = () => select(node(n.p), true);
  bar.append(up); s.append(bar);
}
function opt(sel, value, text, cur) { const o = mk('option', null, text); o.value = value; if (value === cur) o.selected = true; sel.append(o); }
function form(n) {
  const s = $('form'); s.hidden = false; s.innerHTML = '';
  const have = fieldOf(n);
  s.append(mk('h2', null, have ? 'Field (saved)' : 'Make this node a field'));
  const lbl0 = have ? have.label : (n.vt === 'label' ? n.x : prevLabel(n));
  const add = (title, el, hint) => { s.append(mk('label', 'f', title)); s.append(el); if (hint) s.append(mk('div', 'hint', hint)); return el; };
  const name = mk('input'); name.type = 'text'; name.value = have ? have.name : portalOf() + '.' + slug(lbl0 || n.t + '_' + n.f);
  name.setAttribute('list', 'sdisnames');
  const dl = mk('datalist'); dl.id = 'sdisnames'; D.targets.sdis.forEach(x => opt(dl, x, x)); s.append(dl);
  add('SDIS field name', name, D.targets.sdis.length ? D.targets.sdis.length + ' registered names offered' : 'portal.field_name');
  const lab = mk('input'); lab.type = 'text'; lab.value = lbl0 || ''; add('Label', lab);
  const row = mk('div', 'row');
  const vt = mk('select'); D.targets.vts.forEach(x => opt(vt, x, x, have ? have.vt : (n.vt && D.targets.vts.includes(n.vt) ? n.vt : 'text')));
  const w1 = mk('div'); w1.append(mk('label', 'f', 'Value type'), vt); row.append(w1);
  let scope = null;
  if (n.ch.length && V().nodes.some(k => k.keyed)) {
    scope = mk('select');
    opt(scope, 'this', 'This card only (' + n.ch[0].replace(/ of \d+$/, '') + ')', have ? have.cards : 'this');
    opt(scope, 'all', 'Every card (one value per card)', have ? have.cards : 'this');
    const w2 = mk('div'); w2.append(mk('label', 'f', 'Cards'), scope); row.append(w2);
  }
  s.append(row);
  const mcl = mk('input'); mcl.type = 'text'; mcl.value = have ? (have.mcl || '') : ''; mcl.setAttribute('list', 'mcllist'); mcl.placeholder = '(none)';
  const ml = mk('datalist'); ml.id = 'mcllist'; D.targets.mcl.forEach(x => opt(ml, x, x)); s.append(ml);
  add('MCL column', mcl, 'The client column this value fills (a client value, not per filing).');
  const tr = mk('select'); opt(tr, '', '(none)', have ? (have.tracker || '') : '');
  D.targets.tracker.forEach(t => opt(tr, t.key, t.label, have ? have.tracker : ''));
  const trh = mk('div', 'hint');
  const showHint = () => { const t = D.targets.tracker.find(t => t.key === tr.value); trh.textContent = t ? t.hint : 'The tracker dump field this value feeds (per filing / dataset).'; };
  tr.onchange = showHint; s.append(mk('label', 'f', 'Tracker dump field'), tr, trh); showHint();
  const m = mapFor(n.f);
  if (Object.keys(m.bad).length) s.append(mk('div', 'warn', 'Prove: ' + Object.entries(m.bad).map(([v, w]) => 'variant ' + v + ' ' + w).join(', ')));
  const bar = mk('div'); bar.style.marginTop = '8px'; bar.style.display = 'flex'; bar.style.gap = '6px';
  const save = mk('button', 'act', have ? 'Update field' : 'Save field');
  save.onclick = () => {
    if (!name.value.trim()) { alert('Give the field a name.'); return; }
    const dup = fields.find(f => f.name === name.value.trim() && f.front !== n.f);
    const rec = { name: name.value.trim(), label: lab.value.trim(), vt: vt.value, front: n.f, path: n.path, type: n.t,
                  card: n.ch, cards: scope ? scope.value : 'this', mcl: mcl.value.trim() || null, tracker: tr.value || null,
                  variants: m.map };
    if (dup) { alert('Field "' + rec.name + '" is already saved on node ' + dup.front + '.'); return; }
    fields = fields.filter(f => f.front !== n.f); fields.push(rec);
    fields.sort((a, b) => a.name.localeCompare(b.name)); refresh(n);
  };
  bar.append(save);
  if (have) { const rm = mk('button', 'ghost', 'Remove'); rm.onclick = () => { fields = fields.filter(f => f.front !== n.f); refresh(n); }; bar.append(rm); }
  s.append(bar);
}
function list() {
  store();
  const s = $('fields'); s.innerHTML = ''; $('nfields').textContent = fields.length;
  if (!fields.length) { s.append(mk('div', 'hint', 'No fields yet.')); return; }
  const t = mk('table', 'fl'); const h = t.insertRow(); ['SDIS field', 'node', 'card', 'MCL', 'tracker'].forEach(x => h.append(mk('th', null, x)));
  fields.forEach(f => {
    const r = t.insertRow();
    [f.name, f.front, f.card && f.card.length ? (f.cards === 'all' ? 'every card' : f.card[0].replace(/^.* #/, '#')) : '', f.mcl || '', f.tracker || ''].forEach(x => r.append(mk('td', null, x)));
    r.onclick = () => { const i = D.variants.findIndex(v => v.nodes.some(n => n.f === f.front)); if (i < 0) return; if (i !== cur) { cur = i; render(); } select(V().nodes.find(n => n.f === f.front), true); };
  });
  s.append(t);
}
function refresh(n) { draw(); tree(); list(); if (n) select(n); }
function render() { tabs(); draw(); tree(); list(); $('form').hidden = true; }
$('q').oninput = () => tree();
$('save').onclick = () => {
  const out = { version: D.version, kind: 'sdis-fields-prototype', link: D.page, maxpage: D.maxpage,
                fields: fields.map(f => Object.assign({}, f, { variants: mapFor(f.front).map })) };
  const a = mk('a'); a.href = URL.createObjectURL(new Blob([JSON.stringify(out, null, 1)], { type: 'application/json' }));
  a.download = 'fields_' + D.slug + '.json'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  note('Downloaded ' + a.download + ' (' + fields.length + ' field(s)) to your browser\'s download folder');
};
$('load').onclick = () => $('file').click();
$('file').onchange = async e => {
  const f = e.target.files[0]; if (!f) return;
  try { const d = JSON.parse(await f.text()); if (d.link && d.link !== D.page && !confirm('This file is for ' + d.link + '. Load it anyway?')) return; fields = d.fields || []; render(); }
  catch (err) { alert('Not a fields.json: ' + err.message); }
  e.target.value = '';
};
window.addEventListener('resize', () => draw());
render();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    raise SystemExit(main())
