"""SDISv2 catalog UI: the evidence value map (column picked once, node text -> value rows) is the same rules evidence.py
stores. Runs the pure <vm-core> block of engine/catalog_ui.html in node: a map saves rules the catalog accepts, and
rules reopen as the same map."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tools.SDISv2.engine import evidence as ev

UI = Path(__file__).resolve().parents[1] / "tools" / "SDISv2" / "engine" / "catalog_ui.html"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def core() -> str:
    m = re.search(r"// <vm-core>.*?\n(.*?)// </vm-core>", UI.read_text(encoding="utf-8"), re.S)
    assert m, "catalog_ui.html lost its <vm-core> block"
    return m.group(1)


def ui_block() -> str:
    """Extract h(), inCard(), opt(), trackerSelect(), <vm-core>, slotTexts(), and valueMapEditor() from catalog_ui.html."""
    text = UI.read_text(encoding="utf-8")
    h_m = re.search(r"function h\(tag,.*?\n\}\n", text, re.S)
    ic_m = re.search(r"const inCard = .*?\n", text)
    opt_m = re.search(r"function opt\(sel,.*?\n", text)
    tr_m = re.search(r"function trackerSelect\(.*?\n\}\n", text, re.S)
    vm_m = re.search(r"(// <vm-core>.*?function valueMapEditor\(.*?\n\})\n// checkbox list", text, re.S)
    assert h_m and ic_m and opt_m and tr_m and vm_m, "catalog_ui.html layout changed"
    return "\n".join([h_m.group(0), ic_m.group(0), opt_m.group(0), tr_m.group(0), vm_m.group(1)])


def run(calls):
    """calls: [[fn, *args]] -> [result] (fn one of vmFrom / vmTo / vmProblem)."""
    js = core() + "\nconst calls = " + json.dumps(calls) + ";\n" \
        "process.stdout.write(JSON.stringify(calls.map(([f, ...a]) => ({vmFrom, vmTo, vmProblem})[f](...a))));\n"
    out = subprocess.run([NODE, "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def canon(rules):
    """Rules with each rule's values in a fixed order (a map orders them by column)."""
    key = lambda s: (s["to"], s["key"])
    return {"rules": [dict(r, set=sorted(r["set"], key=key)) for r in rules["rules"]],
            "absent": sorted(rules["absent"], key=key)}


STATUS = {"cols": [{"to": "tracker", "key": "status"}],
          "rows": [{"when": "equals", "text": "Filed", "vals": ["Submitted and Verified"]},
                   {"when": "contains", "text": "pending", "vals": ["Pending with Dept"]},
                   {"when": "equals", "text": "", "vals": [""]}],            # a blank row is dropped
          "other": ["Submitted"], "absent": ["Not filed"]}

TWO = {"cols": [{"to": "tracker", "key": "status"}, {"to": "mcl", "key": "GST Status"}],
       "rows": [{"when": "equals", "text": "Filed", "vals": ["Submitted", "Active"]},
                {"when": "regex", "text": "^reject", "vals": ["Rejected", ""]}],   # empty: writes nothing there
       "other": ["", ""], "absent": ["Not filed", "Inactive"]}


def test_map_saves_rules_the_catalog_accepts():
    status, two, every = run([["vmTo", STATUS, False], ["vmTo", TWO, False], ["vmTo", STATUS, True]])
    assert status == {"rules": [
        {"when": "equals", "text": "Filed", "set": [{"to": "tracker", "key": "status", "value": "Submitted and Verified"}]},
        {"when": "contains", "text": "pending", "set": [{"to": "tracker", "key": "status", "value": "Pending with Dept"}]},
        {"when": "present", "text": "", "set": [{"to": "tracker", "key": "status", "value": "Submitted"}]}],
        "absent": [{"to": "tracker", "key": "status", "value": "Not filed"}]}
    assert two["rules"][1]["set"] == [{"to": "tracker", "key": "status", "value": "Rejected"}]
    assert len(two["rules"]) == 2 and len(two["absent"]) == 2          # no fallback row: no "present" rule
    assert every["absent"] == []                                       # an evidence read in every card has none
    for r, cards in ((status, "this"), (two, "this"), (every, "all")):
        assert ev.check(r, ["status"], cards) == r


def test_rules_reopen_as_the_same_map():
    saved = run([["vmTo", STATUS, False], ["vmTo", TWO, False]])
    back = run([["vmFrom", r] for r in saved])
    again = run([["vmTo", m, False] for m in back])
    assert [canon(x) for x in again] == [canon(x) for x in saved]
    assert back[1]["cols"] == TWO["cols"] and back[1]["rows"][1]["vals"] == ["Rejected", ""]
    assert back[0]["other"] == ["Submitted"] and back[0]["absent"] == ["Not filed"]


def test_older_rules_with_columns_per_rule_still_map():
    old = ev.check({"rules": [{"when": "contains", "text": "processed", "set": [{"to": "tracker", "key": "status", "value": "Submitted"}]},
                              {"when": "equals", "text": "Due", "set": [{"to": "tracker", "key": "period", "value": "Open"},
                                                                         {"to": "tracker", "key": "status", "value": "Due"}]}],
                    "absent": [{"to": "tracker", "key": "period", "value": "None"}]}, ["status", "period"])
    m, = run([["vmFrom", old]])
    assert [c["key"] for c in m["cols"]] == ["status", "period"]
    assert m["rows"][0]["vals"] == ["Submitted", ""] and m["absent"] == ["", "None"]
    again, = run([["vmTo", m, False]])
    assert canon(again) == canon(old)


def test_rules_a_map_cannot_show_stay_in_the_rule_editor():
    mid_fallback = {"rules": [{"when": "present", "text": "", "set": [{"to": "tracker", "key": "status", "value": "A"}]},
                              {"when": "equals", "text": "x", "set": [{"to": "tracker", "key": "status", "value": "B"}]}], "absent": []}
    twice = {"rules": [{"when": "equals", "text": "x", "set": [{"to": "tracker", "key": "status", "value": "A"},
                                                               {"to": "tracker", "key": "status", "value": "B"}]}], "absent": []}
    assert run([["vmFrom", mid_fallback], ["vmFrom", twice]]) == [None, None]


def test_problems_are_named_before_saving():
    no_col = dict(STATUS, cols=[{"to": "tracker", "key": ""}])
    dup = dict(TWO, cols=[{"to": "tracker", "key": "status"}, {"to": "tracker", "key": "status"}])
    no_val = dict(STATUS, rows=[{"when": "equals", "text": "Filed", "vals": [""]}])
    no_text = dict(STATUS, rows=[{"when": "equals", "text": " ", "vals": ["Submitted"]}])
    empty = {"cols": [{"to": "tracker", "key": "status"}],
             "rows": [{"when": "equals", "text": "", "vals": [""]}],
             "other": [""], "absent": [""]}
    absent_only = {"cols": [{"to": "tracker", "key": "status"}], "rows": [], "other": [""], "absent": ["Not filed"]}
    got = run([["vmProblem", STATUS], ["vmProblem", no_col], ["vmProblem", dup], ["vmProblem", no_val],
               ["vmProblem", no_text], ["vmProblem", empty], ["vmProblem", absent_only, True]])
    assert got[0] is None
    assert "Pick the column" in got[1] and "twice" in got[2] and "Filed" in got[3] and "text the node shows" in got[4]
    assert "at least one" in got[5] and "at least one" in got[6]


def test_value_map_editor_relabels_inputs_offers_slot_texts_and_preserves_mcl():
    js = r"""
class Node { constructor(t) { this.nodeType = 3; this.textContent = t || ''; } }
class El extends Node {
  constructor(tag) {
    super('');
    this.tagName = tag.toUpperCase();
    this.nodeType = 1;
    this.children = [];
    this.attrs = {};
    this.dataset = {};
    this.style = {};
    this._listeners = {};
    this.value = '';
    this.selected = false;
    this.disabled = false;
    this.classList = { add: c => { this.className = ((this.className || '') + ' ' + c).trim(); } };
  }
  get className() { return this.attrs.class || ''; }
  set className(v) { this.attrs.class = v; }
  setAttribute(k, v) {
    this.attrs[k] = String(v);
    if (k.startsWith('data-')) this.dataset[k.slice(5)] = String(v);
  }
  append(...kids) {
    for (const k of kids) {
      if (k instanceof Node) this.children.push(k);
    }
  }
  addEventListener(ev, fn) { (this._listeners[ev] = this._listeners[ev] || []).push(fn); }
  set onclick(fn) { this._listeners.click = [fn]; }
  set onchange(fn) { this._listeners.change = [fn]; }
  set oninput(fn) { this._listeners.input = [fn]; }
  fire(ev) { for (const fn of (this._listeners[ev] || [])) fn({ target: this }); }
  set innerHTML(v) { if (v === '') this.children = []; }
  querySelectorAll(sel) {
    const out = [];
    const match = el => {
      if (sel === '.l2 input') return el.tagName === 'INPUT' && el._parentHasClass('l2');
      if (sel === '.sugg button') return el.tagName === 'BUTTON' && el._parentHasClass('sugg');
      if (sel === '.vmrow.fx') return (el.className || '').split(/\s+/).includes('vmrow') && (el.className || '').split(/\s+/).includes('fx');
      if (sel === '.vmcols .out .k') return el._parentHasClass('out') && (el.className || '').split(/\s+/).includes('k');
      return false;
    };
    const walk = (el, ancestors) => {
      el._parentHasClass = cls => ancestors.some(a => (a.className || '').split(/\s+/).includes(cls));
      if (el !== this && match(el)) out.push(el);
      for (const c of el.children) if (c.nodeType === 1) walk(c, ancestors.concat([el]));
    };
    walk(this, []);
    return out;
  }
}
const document = { createElement: t => new El(t), createTextNode: t => new Node(t) };
const B = { tracker: [{ key: 'status', label: 'Filing Status' }, { key: 'period', label: 'Return Period' }] };
const S = { data: { page: { variants: [
  { nodes: [{ f: 'f1', path: 'Card{#1}/Status', x: 'Filed' }, { f: 'f2', path: 'Card{#2}/Status', x: 'Pending' }] },
  { nodes: [{ f: 'f1', path: 'Card{#1}/Status', x: '[status]' }, { f: 'f3', path: 'Card{#3}/Status', x: 'Due' }] }
] } } };
""" + ui_block() + r"""
const node = { f: 'f1', path: 'Card{#1}/Status' };
const M = { cols: [{ to: 'tracker', key: 'status' }], rows: [{ when: 'equals', text: 'Filed', vals: [''] }], other: [''], absent: [''] };
const ed = valueMapEditor(M, node, false);
const inputs1 = ed.querySelectorAll('.l2 input');
const suggBtns = ed.querySelectorAll('.sugg button').map(b => b.textContent);
suggBtns.length && ed.querySelectorAll('.sugg button').find(b => b.textContent === 'Pending').fire('click');
const M2 = { cols: [{ to: 'mcl', key: 'PAN' }], rows: [{ when: 'equals', text: 'A', vals: ['x'] }], other: [''], absent: ['y'] };
const edEvery = valueMapEditor(M2, node, true);
const fxEvery = edEvery.querySelectorAll('.vmrow.fx').length;
const edBack = valueMapEditor(M2, node, false);
const fxBack = edBack.querySelectorAll('.vmrow.fx').length;
const mclBox = edBack.querySelectorAll('.vmcols .out .k')[0];
mclBox.value = 'GST ID';
mclBox.fire('input');
const livePlaceholders = edBack.querySelectorAll('.l2 input').map(i => [i.placeholder, i.title]);
process.stdout.write(JSON.stringify({
  placeholders1: inputs1.map(i => [i.placeholder, i.title]),
  suggBtns,
  rowTextsAfterClick: M.rows.map(r => r.text),
  fxEvery, fxBack,
  restoredCol: { to: M2.cols[0].to, key: M2.cols[0].key },
  livePlaceholders,
}));
"""
    out = subprocess.run([NODE, "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert out.returncode == 0, out.stderr
    res = json.loads(out.stdout)
    assert res["placeholders1"] == [["Filing Status, e.g. Submitted", "Filing Status"]] * 3
    assert res["suggBtns"] == ["+ row", "Pending", "Due"]
    assert res["rowTextsAfterClick"] == ["Filed", "Pending"]
    assert res["fxEvery"] == 1 and res["fxBack"] == 2
    assert res["restoredCol"] == {"to": "mcl", "key": "GST ID"}
    assert res["livePlaceholders"] == [["GST ID, e.g. Submitted", "GST ID"]] * 3
