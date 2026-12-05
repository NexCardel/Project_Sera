"""
tools/SDISv2/engine/keys.py - ported from core/sdis/keys.py (a copy: SDISv2 imports nothing of v1)
================================================================
SDISv2's own copy: its PATHS registry is not v1's, so every SDISv2 module imports keys from here.
Shared by compare.py (client vs client) and snapshot_diff.py (one client, before vs after).

A node's KEY is its address inside the page, built from structure only - never its text (the text
is what gets compared; the key says where it sits):

    D2 / Group.container[1] / Group.card[2] / Group.valueBox[1] / Text[2]

Each step is: element type, + "#id" when the element has a stable id, + ".classes", + [n] = the
n-th child OF THE SAME PARENT with that same step. Counting per parent (not across the page)
means a new element only renumbers its own siblings, never the rest of the page.

The "key" a node carries is the SHORT ID of that path (8 characters, see short_key); the path itself
is kept aside in PATHS and read with path_of(key).

Class names that go into a key:
* tokens holding a digit are dropped (often generated: "c-3", "mat-input-7");
* STATE tokens are dropped - classes a page flips while you use it (ng-valid -> ng-invalid,
  mat-focused, active, expanded...). A token is state when it, or its last part after "-"/"_",
  is a STATE_WORDS word (so "ng-dirty", "cdk-keyboard-focused", "mdc-text-field--invalid" all go).
  The list is generic web vocabulary, not portal wording.
* LEARNED state tokens are dropped too: any other token snapshot_diff.py has SEEN flip on one
  element between two reads is saved to output/learned_state.json and left out of keys from then
  on (evidence, not a guess - "mdc-text-field--filled" is static on one portal, a state on another).

Ids: an id with no digit ("pan") is added to its step. It does NOT replace the path: portals reuse
ids (the ITR page used #itrVerticalStepper six times), so an id alone is not a safe key.

LOOSE key: the same address with element types and positions only (no ids, no classes). Two
reads whose strict keys differ but whose loose keys match are the same element whose classes
flipped - snapshot_diff.py uses it to tell "class flip" from "removed + added".

VIEW: key_probe reads UIA's RAW view (every element Chromium exposes); SGT reads the CONTROL view,
which leaves out some elements (an empty table corner cell, the text inside a cell or link - the
cell / link carries it as its name). VIEW = "sgt" keeps only the elements SGT's view has (key_probe
marks them "sgt"), re-parented to their nearest kept ancestor, so keys, labels and statistics
describe what production can actually see. VIEW = "raw" keeps everything (for studying how a
joined text splits). Reads from before the "sgt" mark existed are always raw.
"""

import json
import re
from collections import Counter
from typing import Any, Dict, Iterable, List

LEARNED_FILE = None        # SDISv2: no learned tokens (see _load_learned)

STATE_WORDS = frozenset({
    "active", "inactive", "selected", "unselected", "current",
    "disabled", "enabled", "readonly",
    "focus", "focused", "hover", "hovered", "pressed",
    "dirty", "pristine", "touched", "untouched", "valid", "invalid", "pending", "submitted",
    "open", "opened", "closed", "shown", "showing", "hidden", "visible", "invisible",
    "expanded", "collapsed", "collapsing",
    "checked", "unchecked", "indeterminate",
    "loading", "loaded", "animating",
})
# Short words that are state only as a WHOLE token (Bootstrap "collapse in", "fade show") - as a
# last part they are ordinary words ("btn-sign-in", "slide-show", "btn-hide").
STATE_WHOLE_ONLY = frozenset({"in", "fade", "collapse", "show", "hide"})
# Two-part state endings ("mdc-floating-label--float-above": the label floats once a value is in).
STATE_ENDINGS = ("float-above", "should-float", "label-floating", "has-value")

_INPUTS = frozenset({50003, 50004, 50016})      # combo box, edit, spinner: the value is the data


def _load_learned() -> set:
    """SDISv2 learns no state tokens: a key is built from the page and the fixed lists above only, so a
    staff PC and the admin PC give one node the same key. (v1 saved tokens it saw flip to a file on the
    PC that saw them; a path built there could not be rebuilt anywhere else.)"""
    return set()


LEARNED = _load_learned()


def learn(tokens: Iterable[str]) -> List[str]:
    """Remember tokens seen flipping; returns the ones that were new."""
    return sorted(set(tokens) - LEARNED)           # SDISv2: reported, never kept (see _load_learned)


def is_state_token(token: str) -> bool:
    if token in LEARNED:
        return True
    t = token.lower()
    parts = [p for p in re.split(r"[-_]+", t) if p]
    return t in STATE_WORDS or t in STATE_WHOLE_ONLY or (bool(parts) and parts[-1] in STATE_WORDS) \
        or any(t.endswith(e) for e in STATE_ENDINGS)


def clean_classes(cls: str) -> str:
    """The class tokens that can key a node: sorted; digit-holding and state tokens dropped."""
    return " ".join(sorted(t for t in (cls or "").split()
                           if not any(c.isdigit() for c in t) and not is_state_token(t)))


def stable_id(aid: str) -> str:
    return aid if aid and not any(c.isdigit() for c in aid) else ""


def page_link(url: str) -> str:
    """A page's identity from its address: host + path + the single-page-app route after '#/'
    (or '#!/'), UNMASKED - "gstr1" and "gstr2b" stay apart (a URL hint that masks
    every segment holding a digit, which turns both into "AAAA9"). The query ("?id=42") is left
    out: it usually carries per-client or per-visit values, which would make the same page a
    different link for every client. A fragment that is not a route ("#top") is left out too."""
    from urllib.parse import urlparse
    try:
        u = urlparse(url or "")
    except ValueError:
        return ""
    if not u.scheme and not u.netloc and "/" in (url or "") and not (url or "").startswith(("/", "file:")):
        u = urlparse("https://" + url)          # the address bar often shows "host/path" without a scheme
    out = (u.netloc + u.path).rstrip("/") or u.path
    frag = (u.fragment or "").split("?")[0]
    if frag.startswith("!"):
        frag = frag[1:]
    if frag.startswith("/") and frag.strip("/"):
        out += "#" + frag.rstrip("/")
    return out


SLUG_MAX = 90


def page_slug(page: str) -> str:
    """A page link as a file-name part: "return.gst.gov.in/returns/auth#/gstr1/file" ->
    "return.gst.gov.in_returns_auth_gstr1_file". Same link, same name - in every session. A link
    too long for a file name keeps its END (the route, which tells pages apart)."""
    s = re.sub(r"[^A-Za-z0-9.-]+", "_", page or "").strip("_.") or "page"
    return s if len(s) <= SLUG_MAX else s[-SLUG_MAX:].lstrip("_.")


def breadcrumb(flat: List[Dict[str, Any]]) -> str:
    """The page's breadcrumb trail ("Home > Returns > View Filed Returns"), when it shows one: the
    texts under the first element whose class, id or name says "breadcrumb" (standard web wording,
    not portal wording), in page order. "" when there is none."""
    for i, e in enumerate(flat):
        n = e["node"]
        if not any("breadcrumb" in (n.get(f) or "").lower() for f in ("cls", "id", "name")):
            continue
        trail: List[str] = []
        for d in flat[i + 1:]:
            if d["depth"] <= e["depth"]:
                break
            t = d["text"]
            if t and t not in trail and t.lower() != "breadcrumb":
                trail.append(t)
        if trail:
            return " > ".join(trail)
    return ""


# Elements where the user makes a CHOICE - their value is data (compare.py types it "control").
CT_COMBOBOX, CT_RADIO, CT_CHECKBOX = 50003, 50013, 50002
CHOICE_CTYPES = frozenset({CT_COMBOBOX, CT_RADIO, CT_CHECKBOX})
# Buttons: actions, not data and not labels - compare.py leaves them out.
BUTTON_CTYPES = frozenset({50000, 50031})                    # Button, SplitButton


def is_chosen(n: Dict[str, Any]) -> bool:
    """A radio / checkbox is selected: uia_nodes' "selected", or the browser's aria state
    (key_probe keeps aria properties; "checked=true" / "selected=true")."""
    if n.get("selected") is True:
        return True
    return any(p.strip() in ("checked=true", "selected=true", "checked=mixed") for p in (n.get("aria") or "").split(";"))


def text_of(n: Dict[str, Any]) -> str:
    """What an element SAYS - the thing compared between sessions:
    * an input box / dropdown: its value only (an empty box has no text - its name is just its
      label, which the page shows as its own text anyway); a dropdown's value is the chosen option;
    * a radio / checkbox: its caption and whether it is chosen ("Individual = selected"), so a
      different choice is a different value;
    * anything else: its name (a link's name, not its address)."""
    ct = n.get("ctype")
    if ct in _INPUTS:
        return (n.get("value") or "").strip()
    name = (n.get("name") or "").strip()
    if ct in (CT_RADIO, CT_CHECKBOX) and name:
        return f"{name} = {'selected' if is_chosen(n) else 'not selected'}"
    return name


VIEW = "raw"


# ---- Short keys (2026-11-28) --------------------------------------------------------------------
# A node's "key" is a SHORT ID of its address (the path above): 8 characters, the same for the same
# path in every read, session and process (a hash, not a counter). The full path is kept aside in
# PATHS (ID -> path); path_of() looks it up. Code that only compares keys uses the ID as it is; code
# that reads the address (shape, prefixes, steps) goes through path_of(). Files store the paths once,
# as a tree (path_table: each ID -> its parent's ID + its own last step); adopt() reads them back.
# A string that is not a known ID is taken as a path itself: old files and hand-built test nodes keep
# full paths in "key", and adopt() turns those into IDs.
PATHS: Dict[str, str] = {}
_ID_LEN, _ID_LONG = 8, 13            # base32 characters: 40 bits; 65 bits on the rare clash


def _hash_id(path: str, n: int) -> str:
    import base64
    import hashlib
    raw = hashlib.blake2b(path.encode("utf-8"), digest_size=(n * 5 + 7) // 8).digest()
    return base64.b32encode(raw).decode("ascii").lower()[:n]


def short_key(path: str) -> str:
    """The short ID of a path, registered in PATHS. Two different paths never share an ID: on a clash
    (about once in 10^12 pairs) the later path gets a longer one."""
    for n in (_ID_LEN, _ID_LONG):
        k = _hash_id(path, n)
        have = PATHS.get(k)
        if have is None:
            PATHS[k] = path
            return k
        if have == path:
            return k
    raise ValueError(f"key clash for {path!r}")


def as_key(key_or_path: str) -> str:
    """A key as it is compared: a full path (it holds " / ", which no short ID does) becomes its short
    ID; a short ID stays. For keys saved before short keys (an SCA fingerprint, an old comp file)."""
    return short_key(key_or_path) if key_or_path and " / " in key_or_path else key_or_path


def path_of(key: str) -> str:
    """The full path of a key: looked up when it is a short ID, else the string itself (already a path)."""
    return PATHS.get(key, key) if key else ""


def path_table(ids: Iterable[str]) -> Dict[str, List[str]]:
    """The paths of these IDs for a file: {ID: [parent ID, last step]}; a root (or a key whose parent is
    not a node) is [\"\", whole path]. The parents are in the table too, so every path rebuilds."""
    table: Dict[str, List[str]] = {}
    todo = [k for k in ids if k]
    while todo:
        k = todo.pop()
        if k in table:
            continue
        p = path_of(k)
        head, sep, step = p.rpartition(" / ")
        if sep and " / " in head:
            pid = short_key(head)
            table[k] = [pid, step]
            todo.append(pid)
        else:
            table[k] = ["", p]
    return table


def adopt(rec: Any, nodes_field: str = "nodes") -> Any:
    """Read a record's path table back into PATHS, and give nodes that still hold a full path in "key"
    (a file from before short keys) their short ID. Returns rec. Only a comp page or a record with a
    path table is touched; anything else (a read, a capture) is returned as it is."""
    if not isinstance(rec, dict) or not (rec.get("comp_page") or isinstance(rec.get("paths"), dict)):
        return rec
    table = rec.get("paths")
    if isinstance(table, dict):
        def full(k: str, guard: int = 0) -> str:
            if k in PATHS:
                return PATHS[k]
            pid, step = table[k]
            p = step if not pid or guard > 500 else f"{full(pid, guard + 1)} / {step}"
            PATHS[k] = p
            return p
        for k in table:
            full(k)
    for n in rec.get(nodes_field) or []:
        if isinstance(n, dict) and isinstance(n.get("key"), str):
            n["key"] = as_key(n["key"])
    return rec


def sgt_view(doc: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Only the nodes SGT's control view has, each re-parented to its nearest kept ancestor.
    A doc without any "sgt" mark (an old read) is returned unchanged."""
    if not any("sgt" in n for n in doc):
        return doc
    new_index: Dict[int, int] = {}
    out: List[Dict[str, Any]] = []
    for i, n in enumerate(doc):
        if not n.get("sgt"):
            continue
        p = n.get("parent", -1)
        while p >= 0 and p not in new_index:
            p = doc[p].get("parent", -1)
        new_index[i] = len(out)
        out.append(dict(n, parent=new_index[p] if p >= 0 else -1))
    return out


def flatten(rec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every raw-view node of a key_probe read, in page order, each with:
    key (the short ID of the path - path_of(key) gives the path), loose (see module doc), parent (index into this list, -1 = none), depth, cls (the
    cleaned classes), type, text (a text that only repeats its parent's is blanked: Chromium lists
    a heading's text twice), node (the raw node)."""
    out: List[Dict[str, Any]] = []
    heads: List[str] = []                       # each node's full path (its key is the short ID of it)
    for d, doc in enumerate(rec.get("docs") or []):
        if VIEW == "sgt":
            doc = sgt_view(doc)
        base = len(out)
        strict_seen: Dict[int, Counter] = {}
        loose_seen: Dict[int, Counter] = {}
        for n in doc:
            p = n.get("parent", -1)
            parent = base + p if p >= 0 else -1
            typ = str(n.get("type_name") or n.get("ctype"))
            cls = clean_classes(n.get("cls", ""))
            aid = stable_id(n.get("id", ""))
            step = typ + (f"#{aid}" if aid else "") + (f".{cls}" if cls else "")
            sc = strict_seen.setdefault(parent, Counter())
            lc = loose_seen.setdefault(parent, Counter())
            sc[step] += 1
            lc[typ] += 1
            head, lhead = (heads[parent], out[parent]["loose"]) if parent >= 0 else (f"D{d + 1}", f"D{d + 1}")
            text = text_of(n)
            if parent >= 0 and text == out[parent]["text"]:
                text = ""
            heads.append(f"{head} / {step}[{sc[step]}]")
            out.append({"node": n, "key": short_key(heads[-1]), "loose": f"{lhead} / {typ}[{lc[typ]}]",
                        "parent": parent, "depth": out[parent]["depth"] + 1 if parent >= 0 else 0,
                        "cls": cls, "type": typ, "text": text})
    return out
