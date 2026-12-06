"""
tools/SDISv2/engine/max_page_serial.py - ported from tools/pre_dev/class_diff/max_page_serial.py
=====================================================================================================================
A standalone variant of max_page.py. Not connected to the app (nothing in core/ or the views window uses it)
and it writes its own files (output/maxserial_*), so it never touches max_page.py's output.

The one change against max_page.py: repeats are NOT collapsed to one generalized card. Instead
  1. every copy of a repeat (record set, sibling group, table rows) is kept, and numbered in page order:
     card {"nth": 2, "copies": 5} = "the 2nd of 5";
  2. the BASE of the maxPage is the capture with the MOST cards (captures are folded in that order, so the
     fullest client becomes variant 0's base drawing);
  3. card numbers are written into the paths ('<card path>{#2} / ...'), so card n pairs only with card n
     (--no-ordinal turns this off, to compare);
  4. a pick is one node: the field at that slot of THAT card (1st, 2nd, ...). Reading a page reads that one
     node, never a list over the copies. A client with fewer cards simply lacks the later cards (optional).

Everything else (layers out, serial + guarded rescue pairing, inline / loose extras, variants, the prove
step, the read) is max_page.py's own code, imported.

What it reports per fold, to test the idea: "position shifts" - pairs where a card's number in the capture
differs from its number in the maxPage (card 3 paired with the 2nd card). Zero means the ordinal held.

    python -m tools.SDISv2.engine.max_page_serial build FILE [FILE ...] [--sessions-are-clients] [--no-ordinal] [--open]
    python -m tools.SDISv2.engine.max_page_serial pick LINK|FILE FRONT_ID [--name NAME] [--drop]
    python -m tools.SDISv2.engine.max_page_serial read FILE

build always starts the link again from the files given (the base must be the fullest of ALL captures).
FILE: comp_*.json, capture_*.json or reads_*.jsonl. Structure only is stored (texts as hashes), as in max_page.
"""

import argparse
import json
import sys
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent

from . import max_page as mpg                                  # noqa: E402  (sets up sys.path for core/)
from . import client_diff as cd                                # noqa: E402
from . import compare as C                                     # noqa: E402
from .keys import page_slug, path_of           # noqa: E402
from .labels import element_type               # noqa: E402

OUT = mpg.OUT
KEYED = ("record set", "table rows")                    # repeats whose card number goes into the paths


# ---------------------------------------------------------------- one capture, every card kept and numbered

def main_page(rec: Dict[str, Any]) -> Optional[int]:
    """The page of a comp page that the visit mostly showed: the one with the most snapshots (the lower
    page number on a tie). None when the comp page has one page or none."""
    pages = [p for p in rec.get("pages") or [] if p.get("page") is not None]
    if len(pages) < 2:
        return None
    return min(pages, key=lambda p: (-(p.get("snapshots") or 0), p["page"]))["page"]


def main_page_only(rec: Dict[str, Any]) -> Dict[str, Any]:
    """A comp page cut down to its main page (main_page). snapshot_diff splits a visit into pages when the
    screen changes (a logout screen, another tab read under this link); drawn together they pile several
    screens onto one canvas. Each kept node's parent becomes its nearest ancestor on that page, and present
    means present at that page's last snapshot. A comp page of one page is returned as it is."""
    pg = main_page(rec)
    if pg is None:
        return rec
    nodes = rec.get("nodes") or []
    keep = [k for k, e in enumerate(nodes) if pg in (e.get("pages") or [1])]
    at = {k: n for n, k in enumerate(keep)}
    out_nodes = []
    for k in keep:
        e = dict(nodes[k])
        p, hops = e.get("parent", -1), 0
        while p is not None and p >= 0 and p not in at and hops < 256:
            p, hops = nodes[p].get("parent", -1), hops + 1
        e["id"], e["parent"] = at[k], at.get(p, -1)
        e["present"] = pg in (e.get("present_pages") or [])
        e["pages"], e["present_pages"] = [pg], ([pg] if e["present"] else [])
        out_nodes.append(e)
    out = dict(rec)
    out["nodes"] = out_nodes
    out["pages"] = [p for p in rec.get("pages") or [] if p.get("page") == pg]
    out["dropped_pages"] = [p.get("page") for p in rec.get("pages") or [] if p.get("page") != pg]
    return out


class SerialCapture(mpg.Capture):
    """max_page.Capture without the collapse: every copy of a repeat stays, tagged with its number.
    Only the comp page's main page is used (main_page_only): other screens of the visit are left out."""

    def __init__(self, rec: Dict[str, Any], label: str = "", sessions_are_clients: bool = False,
                 ordinal_keys: bool = True, ids: Optional[set] = None):
        rec = main_page_only(rec)
        side = cd.Side(rec, "C", ids=ids)
        self.side = side
        self.page = C.page_key(rec)
        self.label = label or str(rec.get("session") or "capture")
        sid = f"session {rec.get('session') or self.label}"
        self.client = C.masked(side.ids) if side.ids else (sid if sessions_are_clients else "?" + sid)
        self.weight = 1
        drop = set(self._layer_nodes(rec, side))
        self.cards: Dict[int, Dict[str, Any]] = {}       # member root (original index) -> its number
        for rp in side.repeats:                          # record sets come first: a root in two repeats keeps that one
            alive = [m for m in rp["members"] if m not in drop and not self._under(m, drop)]
            if len(alive) < 2:
                continue
            for nth, m in enumerate(alive, 1):
                if m not in self.cards:
                    self.cards[m] = {"repeat": rp["kind"], "nth": nth, "copies": len(alive), "group": 0, "groups": 1}
        self.copies: Dict[int, List[int]] = {}
        keep_idx = [i for i in range(len(side.fl)) if i not in drop and not self._under(i, drop)]
        self.new_of = {i: n for n, i in enumerate(keep_idx)}
        self.fl: List[Dict[str, Any]] = []
        ox, oy = side.origin
        away = mpg.away_from_fullest(side.fl, keep_idx)
        for i in keep_idx:
            e = side.fl[i]
            r = side.rect(i)
            p = e["parent"]
            self.fl.append({"key": path_of(e["key"]), "text": mpg.text_hash(e["text"]), "plain": e["text"],
                            "parent": self.new_of.get(p, -1) if p >= 0 else -1, "type": e["type"],
                            "node": {"rect": [r[0] - ox, r[1] - oy, r[2], r[3]] if r else None,
                                     "ctype": (e.get("node") or {}).get("ctype"),
                                     "away": i in away},
                            "vt": element_type(e) if e["text"] else "",
                            "card": dict(self.cards[i]) if i in self.cards else None, "src": i})
        self.card_of: Dict[int, int] = {}
        self.texts = sum(1 for e in self.fl if e["text"])
        if ordinal_keys:
            self._number_keys()

    def _number_keys(self) -> None:
        """Write each card's number into the paths at and below it: '<card path>{#2} / ...'. align's shape()
        only drops [n] counters, so card 2 can then pair only with card 2 (the ordinal IS the identity), and
        an extra row in one client's card 2 cannot slide the pairing of its cards 3, 4, 5.
        Only record sets and table rows are numbered in the paths. Small sibling groups (a stepper's 2 steps,
        2 links in a row) are found in one client's page and not in another's; a number there would split
        one node in two (ITR, 1 Dec). Their numbers are shown in the picker but do not steer the pairing."""
        roots = []                                       # (path, nth) of every numbered card root, innermost first
        for e in self.fl:
            if e["card"] and e["card"]["repeat"] in KEYED:
                roots.append((e["key"], e["card"]["nth"]))
        roots.sort(key=lambda r: -len(r[0]))
        for e in self.fl:
            k = e["key"]
            for rp, nth in roots:
                if k == rp or k.startswith(rp + " / "):
                    k = rp + f"{{#{nth}}}" + k[len(rp):]
            e["key"] = k

    def copy_values(self, c: int) -> List[str]:
        """Serial: a pick is one node of one card - its own text only."""
        return [self.fl[c]["plain"]]

    @property
    def n_cards(self) -> int:
        return len(self.cards)


# ---------------------------------------------------------------- building

def shifts(v: Dict[str, Any], pl: Dict[str, Any], fc: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Pairs where the card number differs: the maxPage's card n paired with the capture's card m != n."""
    out = []
    for i, j in pl["pair"].items():
        a, b = v["nodes"][i].get("card"), fc[j].get("card")
        if a and b and a.get("nth") != b.get("nth"):
            out.append({"front": v["nodes"][i]["front"], "maxpage": a.get("nth"), "capture": b.get("nth")})
    return out


def fold_one(mp: Dict[str, Any], c: SerialCapture) -> Dict[str, Any]:
    """Fold one more capture into a serial maxPage (a fresh build, or an existing maxPage growing by one
    capture). Front ids already in the maxPage are kept. Returns the fold report (also kept in mp["folds"])."""
    mp.setdefault("serial", True)
    mp.setdefault("folds", [])
    v, pl = mpg.choose(mp, c.fl)
    sh = shifts(v, pl, c.fl) if v is not None and not pl["screen"] else []
    r = mpg.fold(mp, c)
    r["cards"] = c.n_cards
    r["position shifts"] = len(sh)
    if sh:
        r["shifted"] = sh[:10]
    if not r.get("skipped"):
        mp["folds"].append(r)
    return r


def build(caps: List[SerialCapture], page: str) -> Dict[str, Any]:
    """A fresh serial maxPage from every capture: the one with the most cards first (it is the base)."""
    mp = mpg.empty(page)
    mp["serial"] = True
    mp["folds"] = []
    for c in sorted(caps, key=lambda c: (-c.n_cards, -len(c.fl), c.label)):
        fold_one(mp, c)
    return mp


def placed(mp: Dict[str, Any], c: SerialCapture) -> Tuple[Optional[Dict[str, Any]], Dict[int, Dict[str, Any]]]:
    """Where a capture's nodes sit in the maxPage, after it was folded: (its variant, {capture index: that
    variant's node}). Empty when the maxPage has no variant."""
    v, pl = mpg.choose(mp, c.fl)
    if v is None:
        return None, {}
    return v, {j: v["nodes"][i] for i, j in pl["pair"].items()}


def chains(v: Dict[str, Any]) -> Dict[str, List[str]]:
    """{front: ["record set #2 of 5", "sibling group #1 of 4"]}: the card numbers from the outermost in."""
    by = {n["id"]: n for n in v["nodes"]}
    out = {}
    for n in v["nodes"]:
        ch, cur, guard = [], n, 0
        while cur is not None and guard < 200:
            c = cur.get("card")
            if c and "nth" in c:
                ch.append(f"{c['repeat']} #{c['nth']} of {c['copies']}")
            cur = by.get(cur["parent"])
            guard += 1
        out[n["front"]] = list(reversed(ch))
    return out


def frontend(mp) -> Dict[str, Any]:
    fr = mpg.frontend(mp)
    ch: Dict[str, List[str]] = {}
    for v in mp["variants"]:
        for k, val in chains(v).items():
            ch.setdefault(k, val)
    for part in ([fr["main"]] if fr["main"] else []) + fr["next"]:
        for key in ("nodes", "all"):
            for n in part.get(key, []):
                n["chain"] = ch.get(n["front"], [])
    return fr


def pick(mp, front: str, name: str = "") -> Dict[str, Any]:
    r = mpg.pick(mp, front, name)
    if r["saved"]:
        where = []
        for v in mp["variants"]:
            where = chains(v).get(front) or where
            if where:
                break
        for p in mp["picks"]:
            if p["front"] == front:
                p["card"] = where
        r["card"] = where
    return r


# ---------------------------------------------------------------- files and the page

def json_path(page: str) -> Path:
    return OUT / f"maxserial_{page_slug(page)}.json"


def html_path(page: str) -> Path:
    return OUT / f"maxserial_{page_slug(page)}.html"


def save(mp) -> Path:
    p = json_path(mp["page"])
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(mp, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    return p


def load(page: str) -> Dict[str, Any]:
    return json.loads(json_path(page).read_text(encoding="utf-8"))


_SWAPS = [
    ("<title>maxPage</title>", "<title>maxPage (serial cards)</title>"),
    ("maxPage - the picker page of one link", "maxPage, serial cards (prototype) - the picker page of one link"),
    ("generalized card (stands for n copies)", "card, kept in order (#n = the n-th copy)"),
    ("n.type)) : '');", "n.type)) : (n.card ? '#' + n.card.nth : ''));"),
    ("if (n.card) row('card', n.card.repeat + ', group ' + (n.card.group + 1) + ' of ' + n.card.groups + ', stands for ' + n.card.copies);",
     "if (n.chain && n.chain.length) row('card', n.chain.join(' > '));"),
    ("'max_page.py pick \"'", "'max_page_serial.py pick \"'"),
]


def template() -> str:
    t = mpg.TEMPLATE
    for a, b in _SWAPS:
        if t.count(a) != 1:
            raise RuntimeError(f"max_page.TEMPLATE changed; cannot swap: {a[:50]}")
        t = t.replace(a, b)
    return t


def build_html(mp) -> str:
    data = {"page": mp["page"], "captures": len(mp["captures"]), "variants": len(mp["variants"]),
            "front": frontend(mp), "picks": mp["picks"]}
    blob = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).replace("</", "<\\/")
    return template().replace("/*DATA*/null", blob)


def write(mp, open_it: bool = False) -> None:
    p = save(mp)
    h = html_path(mp["page"])
    h.write_text(build_html(mp), encoding="utf-8", newline="\n")
    print(f"-> {p}\n-> {h}")
    if open_it:
        webbrowser.open(h.resolve().as_uri())


def _mp_for(arg: str) -> Dict[str, Any]:
    p = Path(arg)
    return load(C.page_key(mpg._load_file(p)) if p.exists() else arg)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="maxPage with serial cards (prototype, not in the app).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build each link's serial maxPage from these captures")
    b.add_argument("files", nargs="+")
    b.add_argument("--sessions-are-clients", action="store_true")
    b.add_argument("--no-ordinal", action="store_true",
                   help="pair cards by page order only (card numbers not in the paths), to compare")
    b.add_argument("--open", action="store_true")
    pk = sub.add_parser("pick", help="pick (or --drop) a frontend node")
    pk.add_argument("target")
    pk.add_argument("front")
    pk.add_argument("--name", default="")
    pk.add_argument("--drop", action="store_true")
    rd = sub.add_parser("read", help="read a page the way the capture worker would")
    rd.add_argument("file")
    a = ap.parse_args(argv)

    if a.cmd == "build":
        by_page: Dict[str, List[SerialCapture]] = {}
        for name in a.files:
            p = Path(name)
            if not p.exists():
                print(f"No such file: {p}")
                return 1
            for rec in mpg._load_files(p):
                c = SerialCapture(rec, f"{rec.get('session') or p.stem}", a.sessions_are_clients,
                                  ordinal_keys=not a.no_ordinal)
                by_page.setdefault(c.page, []).append(c)
        for page, caps in by_page.items():
            mp = build(caps, page)
            print(f"{page}: {len(caps)} capture(s), base {mp['variants'][0]['base']}, "
                  f"{len(mp['variants'])} variant(s), {len(mp['variants'][0]['nodes'])} nodes in the main page")
            for r in mp["folds"]:
                print("  " + ", ".join(f"{k} {v}" for k, v in r.items() if k != "shifted"))
            write(mp, a.open)
        return 0
    if a.cmd == "pick":
        mp = _mp_for(a.target)
        if a.drop:
            mpg.unpick(mp, a.front)
            print(f"dropped {a.front}")
        else:
            r = pick(mp, a.front, a.name)
            print(("saved " if r["saved"] else "NOT saved ") + f"{a.front}: map {r.get('map', {})}"
                  + (f", card {' > '.join(r['card'])}" if r.get("card") else "")
                  + (f", report {r['report']}" if r.get("report") else ""))
        write(mp)
        return 0
    if a.cmd == "read":
        rec = mpg._load_file(Path(a.file))
        mp = load(C.page_key(rec))
        r = mpg.read(mp, SerialCapture(rec))
        if r["variant"] is None:
            print(f"nothing captured: {r['why']}")
            return 2
        print(f"variant {r['variant']}: {len(r['fields'])} field(s) read, absent: {r['absent'] or 'none'}")
        for k, val in r["fields"].items():
            print(f"  {k}: {val}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
