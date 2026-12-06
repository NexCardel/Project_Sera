"""
tools/SDISv2/published.py - what the admin PC publishes and every PC reads with (blueprint Part D)
==================================================================================================
Per link: its serial maxPage, cut to what the field reader needs (structure only), and its fields. The
admin PC publishes them into the SYNCED table TABLE (one row per link); every PC writes the rows it
receives to a local file (LOCAL_FILE in the SDISv2 data folder) that the reader (reader.py) loads.

A published maxPage keeps, per variant, its id and capture count, and per node only what pairing and the
prove step read: id, front, path, parent, type, ctype, h (the text's 48-bit hash), box / at, seen. Left
out: capture session names, fold reports, picks, each node's clients (masked ids), labels, card chains.

A node the ledger calls VARIABLE (two clients showed different texts there: a PAN, a name, an amount) is
published with h = MASKED_H instead of its hash. Its hash only ever matched the one client it was taken
from, so for pairing it is worth nothing on any other client's page, while a short structured value (a
PAN) could in principle be guessed back from it. MASKED_H keeps "this node has a text" and matches no
real hash, so pairing treats every client's page the way it already treated all but that one.

A lost field (no node holds its path after a rebuild, catalog.resolve_field) is never published: the
publish report lists it for the owner, and nothing re-picks it.

    doc = {"format": FORMAT, "version": VERSION, "link", "portal", "name", "built_at", "published_at",
           "profile": the read profile the maxPage was keyed under (engine/adapter.py),
           "maxpage": slim maxPage, "fields": [{name, label, vt, front, path, type, cards, mcl, tracker,
                                                 kind, rules, datasets}],
           "datasets": {key: {name, consts}} of the datasets its fields belong to}
A field's kind is "value" (its node's text is the value) or "evidence" (rules map the node's presence or text
to values the owner gave: engine/evidence.py). A dataset joins fields of several links into one record on
every PC (reader.DatasetJoin); each link's document carries the definitions of the datasets it feeds.
"""

import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Collection, Dict, Iterable, List, Optional

from .engine import adapter
from .engine import paths

FORMAT = "sdis2-published"
VERSION = 2                     # 2: evidence fields (kind, rules) and datasets
TABLE = "sdis2_published"
LOCAL_FILE = "sdis2_published.json"

# The synced table: structure only, no client value. One row per link; a link taken back is a row with
# deleted = 1 (a tombstone, so the removal reaches every PC).
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    link TEXT PRIMARY KEY,
    portal TEXT NOT NULL DEFAULT '',
    doc TEXT NOT NULL,
    version INTEGER NOT NULL,
    published_at TEXT NOT NULL,
    deleted INTEGER NOT NULL DEFAULT 0
)
"""

NODE_KEEP = ("id", "front", "path", "parent", "type", "ctype", "h", "box", "at", "seen")
MASKED_H = "~"                  # a variable node's text, published: "has a text", equal to no real hash
FIELD_KEEP = ("name", "label", "vt", "front", "path", "type", "cards", "mcl", "tracker", "kind", "rules", "datasets")


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _slim_node(n: Dict[str, Any], mask: Collection[str]) -> Dict[str, Any]:
    out = {k: n[k] for k in NODE_KEEP if k in n}
    if out.get("h") and n.get("front") in mask:
        out["h"] = MASKED_H
    return out


def slim_maxpage(mp: Dict[str, Any], mask: Collection[str] = ()) -> Dict[str, Any]:
    """The maxPage as the reader needs it (see the module doc). mask: the fronts of the variable nodes,
    whose text hash is replaced by MASKED_H."""
    mask = set(mask or ())
    return {"page": mp["page"], "version": mp.get("version", 1), "serial": bool(mp.get("serial", True)),
            "variants": [{"id": v["id"], "of": v["of"], "nodes": [_slim_node(n, mask) for n in v["nodes"]]}
                         for v in mp.get("variants") or []]}


def link_doc(link: str, portal: str, name: str, maxpage: Dict[str, Any], fields: Iterable[Dict[str, Any]],
             built_at: str = "", profile: str = adapter.PRODUCTION,
             datasets: Optional[Dict[str, Dict[str, Any]]] = None,
             variable: Collection[str] = ()) -> Dict[str, Any]:
    """One link's published document. Lost fields are left out (the caller reports them). datasets: {key:
    {name, consts}}; only those the kept fields belong to are carried. variable: the fronts the ledger
    calls variable (their hashes are masked)."""
    keep = []
    for f in fields:
        if f.get("status", "ok") == "lost":
            continue
        d = {k: f.get(k) for k in FIELD_KEEP}
        d["kind"] = d["kind"] or "value"
        d["rules"] = d["rules"] or {}
        d["datasets"] = sorted(k for k in (d["datasets"] or []) if k in (datasets or {}))
        keep.append(d)
    used = {k for f in keep for k in f["datasets"]}
    defs = {k: {"name": v.get("name") or k, "consts": dict(v.get("consts") or {})}
            for k, v in sorted((datasets or {}).items()) if k in used}
    return {"format": FORMAT, "version": VERSION, "link": link, "portal": portal, "name": name or "",
            "built_at": built_at or "", "published_at": now(), "profile": profile,
            "maxpage": slim_maxpage(maxpage, variable), "fields": sorted(keep, key=lambda f: f["name"]), "datasets": defs}


def check_doc(doc: Any) -> Dict[str, Any]:
    """A published document as read from the table or the file, checked; ValueError when it is not one
    this reader can use (another format, a newer version, no maxPage)."""
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise ValueError("not an SDISv2 published document")
    if int(doc.get("version") or 0) > VERSION:
        raise ValueError(f"published document version {doc.get('version')} is newer than this reader ({VERSION})")
    if doc.get("profile", adapter.PRODUCTION) not in adapter.PROFILES:
        raise ValueError(f"unknown read profile {doc.get('profile')}")
    mp = doc.get("maxpage")
    if not isinstance(mp, dict) or not isinstance(mp.get("variants"), list) or not doc.get("link"):
        raise ValueError("a published document needs a link and a maxPage")
    if not isinstance(doc.get("fields"), list):
        raise ValueError("a published document needs a fields list")
    if not isinstance(doc.get("datasets", {}), dict):
        raise ValueError("a published document's datasets are {key: {name, consts}}")
    return doc


# ---------------------------------------------------------------- the synced table

def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(SCHEMA)


def publish_rows(conn: sqlite3.Connection, docs: Iterable[Dict[str, Any]],
                 withdraw: Iterable[str] = ()) -> Dict[str, int]:
    """Write documents into the synced table (insert or replace by link) and mark withdrawn links
    deleted. One transaction. Returns counts. A row whose document did not change is left alone (no sync
    traffic for an unchanged link)."""
    ensure_table(conn)
    rep = {"published": 0, "unchanged": 0, "withdrawn": 0}
    with conn:
        for d in docs:
            check_doc(d)
            body = json.dumps({k: v for k, v in d.items() if k != "published_at"}, ensure_ascii=False,
                              sort_keys=True, separators=(",", ":"))
            old = conn.execute(f"SELECT doc, deleted FROM {TABLE} WHERE link=?", (d["link"],)).fetchone()
            if old and not old[1]:
                prev = json.loads(old[0])
                prev.pop("published_at", None)
                if json.dumps(prev, ensure_ascii=False, sort_keys=True, separators=(",", ":")) == body:
                    rep["unchanged"] += 1
                    continue
            # an upsert, not INSERT OR REPLACE: the row keeps its rowid, so Sera Sync's capture triggers see
            # an update (REPLACE deletes the old row without firing its delete trigger)
            conn.execute(f"INSERT INTO {TABLE}(link, portal, doc, version, published_at, deleted) "
                         f"VALUES(?,?,?,?,?,0) ON CONFLICT(link) DO UPDATE SET portal=excluded.portal, "
                         f"doc=excluded.doc, version=excluded.version, published_at=excluded.published_at, "
                         f"deleted=0", (d["link"], d.get("portal") or "",
                                                  json.dumps(d, ensure_ascii=False, sort_keys=True), VERSION,
                                                  d.get("published_at") or now()))
            rep["published"] += 1
        for link in withdraw:
            n = conn.execute(f"UPDATE {TABLE} SET deleted=1, published_at=? WHERE link=? AND deleted=0",
                             (now(), link)).rowcount
            rep["withdrawn"] += n
    return rep


def read_rows(conn: sqlite3.Connection) -> Dict[str, Dict[str, Any]]:
    """{link: document} of every live row. A row that is not a usable document is skipped."""
    try:
        rows = conn.execute(f"SELECT link, doc FROM {TABLE} WHERE deleted=0").fetchall()
    except sqlite3.OperationalError:            # the table is not there yet
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for link, body in rows:
        try:
            out[link] = check_doc(json.loads(body))
        except ValueError:
            continue
    return out


# ---------------------------------------------------------------- the local file every PC reads

def local_path(folder: Optional[Path] = None) -> Path:
    return Path(folder or paths.data_dir()) / LOCAL_FILE


def write_local(docs: Dict[str, Dict[str, Any]], path: Optional[Path] = None) -> Path:
    """The documents a PC reads with, written whole (a temp file, then replaced: a reader never sees half)."""
    p = Path(path or local_path())
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"format": FORMAT + "-set", "version": VERSION, "written_at": now(),
                   "links": {k: docs[k] for k in sorted(docs)}}, f, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, p)
    return p


def load_local(path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """{link: document} from the local file; {} when there is none. A bad document is skipped."""
    p = Path(path or local_path())
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for link, d in ((raw or {}).get("links") or {}).items():
        try:
            out[link] = check_doc(d)
        except ValueError:
            continue
    return out


def sync_local(conn: sqlite3.Connection, path: Optional[Path] = None) -> Dict[str, Any]:
    """Every PC, after a sync: the table's live rows written to the local file when they differ from it.
    Returns {"links": n, "written": bool}."""
    docs = read_rows(conn)
    have = load_local(path)
    if json.dumps(have, sort_keys=True) == json.dumps(docs, sort_keys=True):
        return {"links": len(docs), "written": False}
    write_local(docs, path)
    return {"links": len(docs), "written": True}


def structure_only(doc: Dict[str, Any], texts: Iterable[str]) -> List[str]:
    """The texts of `texts` that appear anywhere in a published document (a privacy check: a value shown on
    a client's page must never be published). Short texts (under 4 characters) are not looked for."""
    body = json.dumps(doc, ensure_ascii=False)
    return sorted({t for t in texts if t and len(t) >= 4 and t in body})
