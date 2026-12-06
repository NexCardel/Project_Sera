"""
tools/SDISv2/engine/catalog.py - ported from tools/pre_dev/class_diff/catalog.py
=========================================================================================================
The picker (picker.py) works on one link from capture files named on the command line, and keeps its picks
in the browser. The catalog holds a whole portal - every link the recorder ever saw - in SQLite, builds each
link's serial maxPage (max_page_serial.py) from all of its captures, and keeps the picks (fields) in the
database, where they survive a rebuild. catalog_server.py serves the catalog UI (catalog_ui.html) over it.

Not connected to the app: nothing in core/ or Sera opens these files, and the app's databases are never
opened. Everything is written under output/catalog/ (git-ignored).

Two database files, split by privacy (rule 6):
  catalog.db        STRUCTURE ONLY - portals, links, the maxPage of each link (texts as hashes, labels only
                    where two identified clients agree), capture metadata (session, browser, masked client
                    id, counts), the fields and their history. Safe to copy to another PC.
  catalog_local.db  CLIENT DATA, this PC only - the last KEEP_FULL comp pages of each link, the texts the
                    picker draws the page with, window titles, and the ledger's example values.
                    `purge-local` deletes it; the catalog then shows labels only. The maxPage and the
                    ledger's counts stay, and later captures still fold into them.

STORAGE (2026-12-05): a link keeps only its last KEEP_FULL (3) full captures. Each capture is first FOLDED
into the link's stored maxPage (it grows with every capture that shows something new; front ids are kept),
then into the link's node LEDGER (ledger.py: per node - seen, clients, distinct texts, shapes, position, up
to 10 example values), and only then may the oldest full capture be EVICTED (its comp page deleted, its
captures row kept with evicted_at). So storage follows the page's size, not how often it is captured.
A capture is folded once, when it is SETTLED: its session has had no new read on any page for SETTLE_S
seconds (the visit is over), however much later sessions still write to the recorder's day file; a
capture with no read times waits for its source file to be still that long (Catalog.settle). A rebuild from scratch is only possible while no capture
of the link was evicted (`build --rebuild`).

The pipeline:
  ingest   capture sources -> one comp page per (session, link). Sources: the recorder's day files
           (<Sera data>/sdis_capture/sdis_*.jsonl), key_probe reads_*.jsonl, comp_*.json and
           capture_*.json, or a folder of them. A file already taken in is skipped unless its size or
           time changed (a recorder day file still being written is read again). The same session at one
           link counts once: the copy with more nodes is kept. Each touched link is marked stale.
  build    a stale link's serial maxPage: the first build (or --rebuild) from all its captures, the
           fullest client as the base; after that each new capture is folded into the stored maxPage,
           then into the ledger, then the oldest full captures past KEEP_FULL are evicted. The display
           texts are merged, then every field of the link is resolved again:
             ok      its frontend node still holds the same path
             moved   the front id changed, but exactly one node holds the field's path: the field follows it
             lost    no node, or several, hold its path: kept, flagged for the owner to pick again
           and its {variant: node} map is proved again (max_page.prove).
  fields   saved and checked on the server: the node must exist, a name is unique within its link, "every
           card" only on a node inside a numbered card. Path, type, card chain and the map are filled in
           from the maxPage, never taken from the browser.
  try      every field read from every capture of the link (fields_live.resolve), offline: what Sera
           WOULD write per capture. Values are returned to the local UI only, never stored.
  export   fields.json per link (fields_live.py's format) next to its serial maxPage, plus a portal
           manifest. `fields_live.py FIELDS --maxpage MAXPAGE --live` tests one on the real browser.

    python -m tools.SDISv2.engine.catalog serve [--port 8765] [--no-open] [--mask]
    python -m tools.SDISv2.engine.catalog ingest [PATH ...] [--recorder] [--force]
    python -m tools.SDISv2.engine.catalog build [--all] [--link LINK] [--rebuild]
    python -m tools.SDISv2.engine.catalog ledger --link LINK [--front F] [--kind variable] [--mask]
    python -m tools.SDISv2.engine.catalog status
    python -m tools.SDISv2.engine.catalog export [--portal NAME] [--out DIR]
    python -m tools.SDISv2.engine.catalog purge-local
    options: --dir FOLDER (default output/catalog)
"""

import argparse
import json
import logging
import os
import re
import sqlite3
import sys
import threading
import time
import zlib
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Tuple

HERE = Path(__file__).resolve().parent

from . import max_page as mpg                                  # noqa: E402  (puts the repo on sys.path)
from . import max_page_serial as mps                           # noqa: E402
from . import client_diff as cd                                # noqa: E402
from . import compare as C                                     # noqa: E402
from . import snapshot_diff as sd                              # noqa: E402
from . import keys                                             # noqa: E402  (core.sdis.keys)
from . import ledger as lg                                     # noqa: E402
from . import evidence as ev                                   # noqa: E402
from . import adapter as ad
from . import picker                                           # noqa: E402
from .keys import page_slug                    # noqa: E402

log = logging.getLogger("sdis.catalog")

SCHEMA_VERSION = 3
LOCAL_SCHEMA_VERSION = 2
KEEP_FULL = 3                                           # full captures (comp pages) kept per link
SETTLE_S = 600                                          # a capture folds once its source file is this still
DEFAULT_DIR = mps.OUT / "catalog"
MAIN_DB = "catalog.db"
LOCAL_DB = "catalog_local.db"
EXPORT_VERSION = 1
NAME_MAX = 120
LOG_KEEP = 2000                                         # field history rows kept per link
FIELD_KINDS = ("value", "evidence")                      # value: the node's text; evidence: values the owner gives
CONST_MAX = 20                                          # constant tracker values per dataset

# Hosts of the two built-in portals, used when core.sdis.portals cannot be asked (no Sera data on this PC).
BUILTIN_HOSTS = (("incometax.gov.in", "Income Tax"), ("gst.gov.in", "GST Portal"))
_BROWSER_SUFFIX = re.compile(r"\s+[-–—]\s+(Google Chrome|Microsoft​? Edge|Mozilla Firefox|Personal - Microsoft.*)$")

Progress = Optional[Callable[[int, int, str], None]]


# ---------------------------------------------------------------- small helpers

def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _epoch(stamp: Optional[str]) -> Optional[float]:
    """A local ISO time (a read's snapshot, now()) as epoch seconds, or None."""
    if not stamp or not re.match(r"\d{4}-\d{2}-\d{2}T", str(stamp)):
        return None
    try:
        return datetime.fromisoformat(str(stamp)).timestamp()
    except ValueError:
        return None


def pack(obj: Any) -> bytes:
    return zlib.compress(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 6)


def unpack(blob: Optional[bytes]) -> Any:
    return json.loads(zlib.decompress(blob).decode("utf-8")) if blob else None


def route_of(page: str) -> str:
    """The part of a link that tells its pages apart, for display: the route after '#', else the path."""
    if "#" in page:
        return "#" + page.split("#", 1)[1]
    rest = page.split("/", 1)
    return "/" + rest[1] if len(rest) > 1 and rest[1] else rest[0]     # a host's root page: the host


def clean_title(t: str) -> str:
    return _BROWSER_SUFFIX.sub("", (t or "").strip())[:200]


@lru_cache(maxsize=1)
def _registered() -> Tuple[Tuple[str, Tuple[str, ...]], ...]:
    """(name, domains) of every registered portal: the two built-in ones and every service portal
    (core.capture.scope, the list v1's portals module also reads). Empty when it cannot be asked."""
    try:
        from core.capture import scope
        out = [("Income Tax", (scope.INCOME_TAX_DOMAIN,) + tuple(scope.extra_domains().get("Income Tax", ()))),
               ("GST Portal", (scope.GST_DOMAIN,) + tuple(scope.extra_domains().get("GST Portal", ())))]
        names = {n for n, _ in out}
        out += [(n, tuple(d)) for n, d in scope.service_domains().items() if n not in names]
        return tuple((n, tuple(d.lower() for d in ds)) for n, ds in out)
    except Exception:                                   # noqa: BLE001 - no Sera data / no Qt on this PC
        return ()


def portal_name(page: str, hint: str = "") -> str:
    """A link's portal: a registered portal whose domain the host is (or ends with), else the recorder's
    own name for it, else a built-in host, else the host itself."""
    host = (page or "").split("/", 1)[0].split(":", 1)[0].lower()

    def under(d: str) -> bool:
        return bool(d) and (host == d or host.endswith("." + d))
    for name, domains in _registered():
        if any(under(d) for d in domains):
            return name
    if hint:
        return hint
    for d, name in BUILTIN_HOSTS:
        if under(d):
            return name
    return host or "(no link)"


# ---------------------------------------------------------------- reading capture sources

def comps_from_reads(path: Path, profile: str = ad.RAW) -> Iterator[Dict[str, Any]]:
    """One comp page per (session, link) of a reads file: the recorder's day file of full reads, a
    changelog day file (replayed to its full reads first: changelog.reads_of_file), or key_probe's
    reads_*.jsonl. Yields {"rec", "portal", "title", "reads"} (snapshot_diff.comps_from_reads)."""
    from .changelog import reads_of_file
    yield from sd.comps_from_reads((ad.adapt(r, profile) for r in reads_of_file(path)), path.stem)


def comps_from_file(path: Path, profile: str = ad.RAW) -> Iterator[Dict[str, Any]]:
    """The comp pages of one source file, keyed under the catalog's read profile (adapter.py)."""
    if path.suffix.lower() == ".jsonl":
        yield from comps_from_reads(path, profile)
        return
    raw = json.loads(path.read_text(encoding="utf-8"))
    if raw.get("capture") or ("snapshots" in raw and not raw.get("comp_page")):
        ap, _ = sd.comp_from_capture(path, profile=profile)
        rec = sd.comp_record(ap)
    else:
        rec = cd.load(path)
        if profile == ad.PRODUCTION and not ad.comp_is_production(rec):
            raise ValueError("a comp page keyed from a read the production reader cannot make (class / type "
                             "names): ingest its capture_ or reads_ file instead")
    if not rec.get("session"):
        rec["session"] = path.stem
    yield {"rec": rec, "portal": "", "title": rec.get("title") or "",
           "reads": rec.get("snapshots") or len(rec.get("log") or []) or 1}


def source_files(paths: Iterable[Path]) -> List[Path]:
    """The capture files under the paths given: *.jsonl, comp_*.json and capture_*.json (a folder is
    walked). A comp_ and a capture_ file of one session are both taken; the capture table keeps one."""
    out: List[Path] = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            for q in sorted(p.rglob("*")):
                if q.is_file() and (q.suffix.lower() == ".jsonl" and not q.name.startswith(("fields_runs", "reader_runs"))
                                    or re.match(r"(comp|capture)_.*\.json$", q.name)):
                    out.append(q)
        elif p.is_file():
            out.append(p)
    seen, uniq = set(), []
    for q in out:
        r = str(q.resolve())
        if r not in seen:
            seen.add(r)
            uniq.append(q)
    return uniq


def recorder_dir() -> Path:
    """The capture folder the recorder writes its day files to (<Sera data>/sdis_capture)."""
    from .paths import sera_dir
    return sera_dir() / "sdis_capture"


# ---------------------------------------------------------------- the maxPage side

def display_texts(mp: Dict[str, Any], caps: List[mps.SerialCapture]) -> Dict[str, str]:
    """{node id: the text a real capture shows there}, for every variant: its own base capture first, then
    the others until every node with a text has one (an inline extra gets its own capture's text)."""
    out: Dict[str, str] = {}
    for v in mp["variants"]:
        need = {n["id"] for n in v["nodes"] if n["h"]}
        if not need:
            continue
        fv = mpg.flat(v)
        for c in sorted(caps, key=lambda c: (c.label != v["base"], c.label)):
            if not need:
                break
            for i, j in mpg.plan(fv, c.fl)["pair"].items():
                nid = v["nodes"][i]["id"]
                if nid in need and c.fl[j]["plain"]:
                    out[nid] = c.fl[j]["plain"]
                    need.discard(nid)
    return out


def node_index(mp: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """{front: {"path", "type", "card": chain, "keyed"}} over every variant (the first variant holding it)."""
    out: Dict[str, Dict[str, Any]] = {}
    for v in mp.get("variants", []):
        ch = mps.chains(v)
        for n in v["nodes"]:
            if n["front"] in out:
                continue
            c = n.get("card")
            out[n["front"]] = {"path": n["path"], "type": n["type"], "card": ch.get(n["front"], []),
                               "keyed": bool(c and c.get("repeat") in mps.KEYED) or "{#" in n["path"]}
    return out


def resolve_field(mp: Dict[str, Any], idx: Dict[str, Dict[str, Any]], f: Dict[str, Any]) -> Dict[str, Any]:
    """Find a field's node in a (re)built maxPage: by front id when it still holds the field's path, else by
    the path alone when exactly one node holds it. Returns {front, status, variants, report, why}."""
    by_path: Dict[Tuple[str, str], List[str]] = {}
    for fr, info in idx.items():
        by_path.setdefault((info["path"], info["type"]), []).append(fr)
    cur = idx.get(f["front"])
    if cur and cur["path"] == f["path"]:
        front, status, why = f["front"], "ok", ""
    else:
        hits = by_path.get((f["path"], f["type"]), [])
        if len(hits) == 1:
            front, status, why = hits[0], "moved", f"front {f['front']} -> {hits[0]} (same path)"
        else:
            why = "no node holds its path" if not hits else f"{len(hits)} nodes hold its path"
            return {"front": f["front"], "status": "lost", "variants": {}, "report": {}, "why": why}
    got, bad = mpg.prove(mp, front)
    if not got:
        return {"front": front, "status": "lost", "variants": {}, "report": bad, "why": "no variant holds it"}
    return {"front": front, "status": status, "variants": got, "report": bad, "why": why}


# ---------------------------------------------------------------- the database

MAIN_SCHEMA = {
    1: """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE portals (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
    CREATE TABLE links (
        id INTEGER PRIMARY KEY, portal_id INTEGER NOT NULL REFERENCES portals(id) ON DELETE CASCADE,
        page TEXT NOT NULL UNIQUE, slug TEXT NOT NULL, name TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
        hidden INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'new',
        first_seen TEXT NOT NULL DEFAULT '', last_seen TEXT NOT NULL DEFAULT '',
        n_captures INTEGER NOT NULL DEFAULT 0, n_clients INTEGER NOT NULL DEFAULT 0,
        n_variants INTEGER NOT NULL DEFAULT 0, n_nodes INTEGER NOT NULL DEFAULT 0,
        built_at TEXT, build_ms INTEGER, error TEXT, maxpage BLOB, folds TEXT);
    CREATE INDEX links_portal ON links(portal_id);
    CREATE TABLE sources (
        id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, size INTEGER NOT NULL, mtime REAL NOT NULL,
        ingested_at TEXT NOT NULL, n_captures INTEGER NOT NULL DEFAULT 0, error TEXT);
    CREATE TABLE captures (
        id INTEGER PRIMARY KEY, link_id INTEGER NOT NULL REFERENCES links(id) ON DELETE CASCADE,
        source_id INTEGER REFERENCES sources(id) ON DELETE SET NULL,
        session TEXT NOT NULL, browser TEXT NOT NULL DEFAULT '', client TEXT NOT NULL DEFAULT '',
        reads INTEGER NOT NULL DEFAULT 0, snapshots INTEGER NOT NULL DEFAULT 0, n_nodes INTEGER NOT NULL DEFAULT 0,
        n_cards INTEGER, variant INTEGER, base INTEGER NOT NULL DEFAULT 0,
        first_ts TEXT NOT NULL DEFAULT '', last_ts TEXT NOT NULL DEFAULT '', added_at TEXT NOT NULL,
        UNIQUE(link_id, session));
    CREATE INDEX captures_source ON captures(source_id);
    CREATE TABLE fields (
        id INTEGER PRIMARY KEY, link_id INTEGER NOT NULL REFERENCES links(id) ON DELETE CASCADE,
        name TEXT NOT NULL, label TEXT NOT NULL DEFAULT '', vt TEXT NOT NULL DEFAULT 'text',
        front TEXT NOT NULL, path TEXT NOT NULL, type TEXT NOT NULL, card TEXT NOT NULL DEFAULT '[]',
        cards TEXT NOT NULL DEFAULT 'this', mcl TEXT, tracker TEXT,
        variants TEXT NOT NULL DEFAULT '{}', report TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'ok', why TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE(link_id, name), UNIQUE(link_id, front));
    CREATE TABLE field_log (
        id INTEGER PRIMARY KEY, link_id INTEGER NOT NULL REFERENCES links(id) ON DELETE CASCADE,
        at TEXT NOT NULL, action TEXT NOT NULL, name TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '{}');
    CREATE INDEX field_log_link ON field_log(link_id, id);
    """,
    2: """
    ALTER TABLE captures ADD COLUMN evicted_at TEXT;
    ALTER TABLE links ADD COLUMN need_rebuild INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE ledgers (
        link_id INTEGER PRIMARY KEY REFERENCES links(id) ON DELETE CASCADE, doc BLOB NOT NULL,
        updated_at TEXT NOT NULL);
    CREATE TABLE ledger_folds (
        link_id INTEGER NOT NULL REFERENCES links(id) ON DELETE CASCADE, session TEXT NOT NULL,
        client TEXT NOT NULL DEFAULT '', variant INTEGER, nodes INTEGER NOT NULL DEFAULT 0,
        unplaced INTEGER NOT NULL DEFAULT 0, ts TEXT NOT NULL DEFAULT '', folded_at TEXT NOT NULL,
        PRIMARY KEY(link_id, session));
    """,
    3: """
    ALTER TABLE fields ADD COLUMN kind TEXT NOT NULL DEFAULT 'value';
    ALTER TABLE fields ADD COLUMN rules TEXT NOT NULL DEFAULT '{}';
    CREATE TABLE datasets (
        id INTEGER PRIMARY KEY, portal_id INTEGER NOT NULL REFERENCES portals(id) ON DELETE CASCADE,
        key TEXT NOT NULL, name TEXT NOT NULL, consts TEXT NOT NULL DEFAULT '{}', notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        UNIQUE(portal_id, key), UNIQUE(portal_id, name));
    CREATE TABLE dataset_fields (
        dataset_id INTEGER NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
        field_id INTEGER NOT NULL REFERENCES fields(id) ON DELETE CASCADE,
        PRIMARY KEY(dataset_id, field_id));
    CREATE INDEX dataset_fields_field ON dataset_fields(field_id);
    """,
}

LOCAL_SCHEMA = {
    1: """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE comps (capture_id INTEGER PRIMARY KEY, link_page TEXT NOT NULL, rec BLOB NOT NULL);
    CREATE TABLE texts (link_page TEXT PRIMARY KEY, texts BLOB NOT NULL);
    CREATE TABLE titles (link_page TEXT PRIMARY KEY, title TEXT NOT NULL);
    """,
    2: """
    CREATE TABLE ledgers (link_page TEXT PRIMARY KEY, doc BLOB NOT NULL);
    """,
}


def _connect(path: Path, schema: Dict[int, str], version: int) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA synchronous=NORMAL")
    have = 0
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='meta'").fetchone():
        row = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        have = int(row["value"]) if row else 0
    if have > version:
        raise RuntimeError(f"{path.name} is schema {have}, newer than this tool ({version}); update the tool")
    for v in range(have + 1, version + 1):
        with db:
            for stmt in [s.strip() for s in schema[v].split(";") if s.strip()]:
                db.execute(stmt)
            db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)", (str(v),))
    return db


def restamp_away(mp: Dict[str, Any], caps: List[mps.SerialCapture]) -> int:
    """A maxPage built before the "away" flag (max_page.away_from_fullest) gets it from the base capture of
    each variant that is still on this PC: the base gave those nodes their boxes, so it gives their moment
    too. A variant whose base capture was evicted keeps what it has. Returns the nodes now away."""
    bases = {v["base"]: v for v in mp.get("variants") or []}
    n = 0
    for c in caps:
        if c.label not in bases:
            continue
        v, nodes = mps.placed(mp, c)
        if v is not bases[c.label]:
            continue
        for j, node in nodes.items():
            mpg._seen_as(node, c.fl[j])
            n += bool(node.get("away"))
    return n


class CatalogError(ValueError):
    """A request the catalog refuses (shown to the user as is)."""


class Catalog:
    """The catalog of one folder. Thread safe: every database step holds one lock; a build's heavy part
    (pairing) runs outside it, so the UI keeps answering while a link builds."""

    def __init__(self, folder: Optional[Path] = None, settle_s: Optional[float] = None,
                 keep_full: Optional[int] = None, profile: Optional[str] = None):
        self.folder = Path(folder or DEFAULT_DIR)
        self.settle_s = SETTLE_S if settle_s is None else settle_s
        self.keep_full = max(1, int(KEEP_FULL if keep_full is None else keep_full))
        self.lock = threading.RLock()
        self.db = _connect(self.folder / MAIN_DB, MAIN_SCHEMA, SCHEMA_VERSION)
        self.local = _connect(self.folder / LOCAL_DB, LOCAL_SCHEMA, LOCAL_SCHEMA_VERSION)
        self.profile = self._read_profile(profile)

    def _read_profile(self, want: Optional[str]) -> str:
        """The read profile every source of this catalog is keyed under (adapter.py), fixed when the catalog
        is made: keys of two profiles never pair, so one catalog never mixes them."""
        if want is not None and want not in ad.PROFILES:
            raise CatalogError(f"unknown read profile {want}")
        have = self.setting("profile", "")
        if have:
            if want is not None and want != have:
                raise CatalogError(f"this catalog is keyed under the {have} read profile, not {want}")
            return have
        prof = want or ad.PRODUCTION
        with self.tx():
            self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('set.profile', ?)", (prof,))
        return prof

    def close(self) -> None:
        with self.lock:
            self.db.close()
            self.local.close()

    @contextmanager
    def tx(self) -> Iterator[None]:
        """One transaction over both files (the local one commits second)."""
        with self.lock:
            try:
                yield
                self.db.commit()
                self.local.commit()
            except BaseException:
                self.db.rollback()
                self.local.rollback()
                raise

    # ------------------------------------------------------------ settings

    def setting(self, key: str, default: str = "") -> str:
        with self.lock:
            r = self.db.execute("SELECT value FROM meta WHERE key=?", ("set." + key,)).fetchone()
        return r["value"] if r else default

    @property
    def sessions_are_clients(self) -> bool:
        return self.setting("sessions_are_clients", "0") == "1"

    def set_sessions_are_clients(self, on: bool) -> int:
        """Change who counts as a client (labels depend on it): every built link becomes stale and asks for a
        rebuild from scratch (done only while none of its captures was evicted)."""
        with self.tx():
            if self.sessions_are_clients == bool(on):
                return 0
            self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('set.sessions_are_clients', ?)",
                            ("1" if on else "0",))
            n = self.db.execute("UPDATE links SET status='stale', need_rebuild=1 "
                                "WHERE status IN ('built','error')").rowcount
        return n

    # ------------------------------------------------------------ ingest

    def _portal_id(self, name: str) -> int:
        r = self.db.execute("SELECT id FROM portals WHERE name=?", (name,)).fetchone()
        if r:
            return r["id"]
        return self.db.execute("INSERT INTO portals(name, created_at) VALUES(?, ?)", (name, now())).lastrowid

    def _link_id(self, page: str, portal: str) -> int:
        r = self.db.execute("SELECT id FROM links WHERE page=?", (page,)).fetchone()
        if r:
            return r["id"]
        return self.db.execute("INSERT INTO links(portal_id, page, slug) VALUES(?, ?, ?)",
                               (self._portal_id(portal), page, page_slug(page))).lastrowid

    def ingest(self, paths: Iterable[Path], force: bool = False, progress: Progress = None) -> Dict[str, Any]:
        """Take capture files in. Returns counts: files read / skipped / failed, captures added / replaced /
        kept (a copy of the same session with more nodes was already there), links touched."""
        files = source_files(paths)
        rep = {"files": len(files), "read": 0, "skipped": 0, "failed": 0, "captures": 0, "replaced": 0,
               "kept": 0, "links": 0, "errors": []}
        touched = set()
        for k, p in enumerate(files):
            if progress:
                progress(k, len(files), f"Reading {p.name}")
            st = p.stat()
            src = str(p.resolve())
            with self.lock:
                row = self.db.execute("SELECT id, size, mtime, error FROM sources WHERE path=?", (src,)).fetchone()
            if row and not force and self._same_file(row, st) and not row["error"]:
                rep["skipped"] += 1
                continue
            try:
                comps = list(comps_from_file(p, self.profile))
            except Exception as e:                       # noqa: BLE001 - one bad file never stops the rest
                log.warning("catalog ingest %s: %s", p.name, type(e).__name__)
                rep["failed"] += 1
                rep["errors"].append(f"{p.name}: {type(e).__name__}: {e}")
                with self.tx():
                    self._upsert_source(src, st, 0, f"{type(e).__name__}: {e}")
                continue
            with self.tx():
                sid = self._upsert_source(src, st, len(comps), None)
                for lid in self._drop_source_captures(sid):
                    touched.add(lid)
                for c in comps:
                    res, lid = self._add_capture(sid, c)
                    rep[res] += 1
                    touched.add(lid)
            rep["read"] += 1
        with self.tx():
            for lid in touched:
                self._recount(lid)
                self.db.execute("UPDATE links SET status='stale' WHERE id=? AND n_captures>0", (lid,))
                self.db.execute("UPDATE links SET status='new', maxpage=NULL, n_variants=0, n_nodes=0 "     # never a
                                "WHERE id=? AND n_captures=0 AND NOT EXISTS "                             # maxPage that
                                "(SELECT 1 FROM ledger_folds WHERE link_id=?)", (lid, lid))              # holds history
        rep["links"] = len(touched)
        if progress:
            progress(len(files), len(files), "Done")
        return rep

    @staticmethod
    def _same_file(row: sqlite3.Row, st: os.stat_result) -> bool:
        """The file is as it was when it was taken in (same size and time)."""
        return row["size"] == st.st_size and abs(row["mtime"] - st.st_mtime) < 1e-3

    def recorder_pending(self, folder: Optional[Path] = None) -> Dict[str, Any]:
        """What the Refresh button would take in from the recorder's folder: its day files that are new or
        have changed (grown) since they were ingested. A file that failed and has not changed since is not
        counted: reading it again would only fail again."""
        folder = Path(folder or recorder_dir())
        if not folder.is_dir():
            return {"folder": str(folder), "exists": False, "files": 0, "bytes": 0}
        files, size = 0, 0
        for p in source_files([folder]):
            try:
                st = p.stat()
            except OSError:
                continue
            with self.lock:
                row = self.db.execute("SELECT size, mtime FROM sources WHERE path=?", (str(p.resolve()),)).fetchone()
            if row is None or not self._same_file(row, st):
                files += 1
                size += max(0, st.st_size - (row["size"] if row else 0))
        return {"folder": str(folder), "exists": True, "files": files, "bytes": size}

    def _upsert_source(self, path: str, st: os.stat_result, n: int, error: Optional[str]) -> int:
        r = self.db.execute("SELECT id FROM sources WHERE path=?", (path,)).fetchone()
        if r:
            self.db.execute("UPDATE sources SET size=?, mtime=?, ingested_at=?, n_captures=?, error=? WHERE id=?",
                            (st.st_size, st.st_mtime, now(), n, error, r["id"]))
            return r["id"]
        return self.db.execute("INSERT INTO sources(path, size, mtime, ingested_at, n_captures, error) "
                               "VALUES(?,?,?,?,?,?)", (path, st.st_size, st.st_mtime, now(), n, error)).lastrowid

    def _drop_source_captures(self, sid: int) -> List[int]:
        rows = self.db.execute("SELECT id, link_id FROM captures WHERE source_id=?", (sid,)).fetchall()
        for r in rows:
            self.local.execute("DELETE FROM comps WHERE capture_id=?", (r["id"],))
        self.db.execute("DELETE FROM captures WHERE source_id=?", (sid,))
        return sorted({r["link_id"] for r in rows})

    def _add_capture(self, sid: int, c: Dict[str, Any]) -> Tuple[str, int]:
        rec = c["rec"]
        page = C.page_key(rec)
        lid = self._link_id(page, portal_name(page, c.get("portal", "")))
        session = str(rec.get("session") or "")
        n = len(rec["nodes"])
        stamps = [str(r.get("snapshot") or "") for r in (rec.get("log") or []) if isinstance(r, dict)]
        stamps = [s for s in stamps if re.match(r"\d{4}-\d{2}-\d{2}T", s)]      # a read's own time, not "+1.0s"
        when = session if re.match(r"\d{8}_\d{6}", session) else ""
        first, last = (stamps[0], stamps[-1]) if stamps else (when, when)
        old = self.db.execute("SELECT id, n_nodes FROM captures WHERE link_id=? AND session=?", (lid, session)).fetchone()
        res = "captures"
        if old:
            if old["n_nodes"] >= n:
                return "kept", lid
            self.local.execute("DELETE FROM comps WHERE capture_id=?", (old["id"],))
            self.db.execute("DELETE FROM captures WHERE id=?", (old["id"],))
            res = "replaced"
        cid = self.db.execute(
            "INSERT INTO captures(link_id, source_id, session, browser, reads, snapshots, n_nodes, first_ts, last_ts, "
            "added_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (lid, sid, session, rec.get("browser") or "", int(c.get("reads") or 0), int(rec.get("snapshots") or 0),
             n, str(first), str(last), now())).lastrowid
        self.local.execute("INSERT OR REPLACE INTO comps(capture_id, link_page, rec) VALUES(?,?,?)", (cid, page, pack(rec)))
        if c.get("title"):
            self.local.execute("INSERT OR REPLACE INTO titles(link_page, title) VALUES(?,?)", (page, clean_title(c["title"])))
        return res, lid

    def _recount(self, lid: int) -> None:
        r = self.db.execute("SELECT COUNT(*) n, MIN(NULLIF(first_ts,'')) a, MAX(NULLIF(last_ts,'')) b, "
                            "MAX(session) s FROM captures WHERE link_id=?", (lid,)).fetchone()
        self.db.execute("UPDATE links SET n_captures=?, first_seen=?, last_seen=? WHERE id=?",
                        (r["n"], r["a"] or "", r["b"] or r["s"] or "", lid))

    # ------------------------------------------------------------ build

    def link_row(self, lid: int) -> sqlite3.Row:
        with self.lock:
            r = self.db.execute("SELECT l.*, p.name portal FROM links l JOIN portals p ON p.id=l.portal_id "
                                "WHERE l.id=?", (lid,)).fetchone()
        if not r:
            raise CatalogError(f"no link {lid}")
        return r

    def link_id(self, page: str) -> int:
        with self.lock:
            r = self.db.execute("SELECT id FROM links WHERE page=?", (page,)).fetchone()
        if not r:
            raise CatalogError(f"no link {page}")
        return r["id"]

    def maxpage(self, lid: int) -> Optional[Dict[str, Any]]:
        with self.lock:
            r = self.db.execute("SELECT maxpage FROM links WHERE id=?", (lid,)).fetchone()
        return unpack(r["maxpage"]) if r and r["maxpage"] else None

    def serial_captures(self, lid: int) -> List[Tuple[sqlite3.Row, mps.SerialCapture]]:
        """Every capture of a link that still has its comp page here, as max_page_serial wants it."""
        sac = self.sessions_are_clients
        with self.lock:
            rows = self.db.execute("SELECT c.*, s.path src_path, s.size src_size, s.mtime src_mtime, "
                                   "s.ingested_at src_ingested FROM captures c "
                                   "LEFT JOIN sources s ON s.id=c.source_id WHERE c.link_id=? "
                                   "ORDER BY c.session", (lid,)).fetchall()
            recs = {r["capture_id"]: r["rec"] for r in self.local.execute(
                "SELECT capture_id, rec FROM comps WHERE capture_id IN (%s)" % ",".join("?" * len(rows)),
                [r["id"] for r in rows]).fetchall()} if rows else {}
        out = []
        for r in rows:
            blob = recs.get(r["id"])
            if blob is None:
                continue
            rec = keys.adopt(unpack(blob))
            out.append((r, mps.SerialCapture(rec, r["session"], sac)))
        return out

    def settle(self, r: sqlite3.Row, session_last: Optional[str] = None) -> Dict[str, Any]:
        """May this capture fold yet? {"ready": bool, "at": epoch it may (or None), "refresh": the file grew
        since it was ingested, so a Refresh comes first}.

        By its SESSION (2026-12-06): once the session's last read on any page (session_last) is settle_s old,
        the visit is over and its capture folds - however much the recorder's day file is still being written
        by later sessions. That last read is only known up to the ingest: when the file grew since, quiet is
        counted up to the ingest only (reads after it may be this session's), and past that the capture waits
        for a Refresh. A capture with no read times (a comp_ / capture_ file) keeps the file rule: its source
        file still for settle_s seconds and as it was ingested."""
        if self.settle_s <= 0 or r["src_path"] is None:
            return {"ready": True, "at": None, "refresh": False}
        try:
            st = os.stat(r["src_path"])
            same = st.st_size == r["src_size"] and abs(st.st_mtime - r["src_mtime"]) < 1e-3
        except OSError:
            return {"ready": True, "at": None, "refresh": False}  # the file is gone: what was ingested is all there is
        last = _epoch(session_last)
        if last is None:                                 # no read times: the file must be still
            at = (r["src_mtime"] or 0) + self.settle_s
            return {"ready": same and time.time() >= at, "at": at, "refresh": not same}
        at = last + self.settle_s
        if same:
            return {"ready": time.time() >= at, "at": at, "refresh": False}
        ingested = _epoch(r["src_ingested"])
        ready = ingested is not None and ingested >= at
        return {"ready": ready, "at": at, "refresh": not ready and time.time() >= at}

    def session_last(self, sessions: Iterable[str]) -> Dict[str, str]:
        """{session: its latest read time on any link} (the captures' last_ts)."""
        ss = sorted({s for s in sessions if s})
        if not ss:
            return {}
        with self.lock:
            return {r["session"]: r["t"] for r in self.db.execute(
                "SELECT session, MAX(NULLIF(last_ts,'')) t FROM captures WHERE session IN (%s) GROUP BY session"
                % ",".join("?" * len(ss)), ss) if r["t"]}

    def waiting_report(self, sts: List[Dict[str, Any]]) -> Dict[str, Any]:
        """What the captures that may not fold yet wait for: {"waiting", "ready_in" (s, the soonest; 0 = a
        Refresh is all they need), "refresh", "msg"}."""
        n = len(sts)
        if not n:
            return {"waiting": 0, "ready_in": None, "refresh": False, "msg": ""}
        refresh = any(s["refresh"] for s in sts)
        ats = [s["at"] for s in sts if s["at"] is not None and not s["refresh"]]
        ready_in = max(0, int(min(ats) - time.time())) if ats else 0
        what = f"{n} capture(s) wait for their visit to finish ({int(self.settle_s // 60)} min with no new reads)"
        if ats:
            msg = what + f": the first is ready in about {max(1, -(-ready_in // 60))} min"
            if refresh:
                msg += "; others need Refresh captures first"
        else:
            msg = f"{n} capture(s) are ready once you Refresh captures (the recorder wrote more since)"
        return {"waiting": n, "ready_in": ready_in, "refresh": refresh, "msg": msg}

    @staticmethod
    def _when(r: sqlite3.Row) -> str:
        return r["last_ts"] or r["first_ts"] or r["session"]

    def _load_ledger(self, lid: int, page: str) -> lg.LinkLedger:
        with self.lock:
            r = self.db.execute("SELECT doc FROM ledgers WHERE link_id=?", (lid,)).fetchone()
            loc = self.local.execute("SELECT doc FROM ledgers WHERE link_page=?", (page,)).fetchone()
        return lg.LinkLedger(unpack(r["doc"]) if r else None, unpack(loc["doc"]) if loc else None)

    def _write_ledger(self, lid: int, page: str, led: lg.LinkLedger) -> None:
        """Inside tx(): the link's ledger replaced by led - one compressed document per database file."""
        self.db.execute("INSERT OR REPLACE INTO ledgers(link_id, doc, updated_at) VALUES(?,?,?)",
                        (lid, pack(led.structure()), now()))
        self.local.execute("INSERT OR REPLACE INTO ledgers(link_page, doc) VALUES(?,?)", (page, pack(led.local())))

    def build_link(self, lid: int, rebuild: bool = False, force: bool = False) -> Dict[str, Any]:
        """Bring one link's maxPage and ledger up to date, evict full captures past keep_full, then resolve
        its fields again. The first build (or a rebuild, allowed only while nothing was evicted) starts the
        maxPage from all the captures here, the fullest as the base; after that each new settled capture is
        folded into the stored maxPage, then into the ledger. force (with rebuild): rebuild even when captures
        were evicted - their structure, kept only in the old maxPage, is dropped."""
        row = self.link_row(lid)
        t0 = time.perf_counter()
        notes: List[str] = []
        try:
            with self.lock:
                evicted = self.db.execute("SELECT COUNT(*) n FROM captures WHERE link_id=? AND evicted_at IS NOT NULL",
                                          (lid,)).fetchone()["n"]
                ledgered = {r["session"] for r in self.db.execute(
                    "SELECT session FROM ledger_folds WHERE link_id=?", (lid,))}
            mp = self.maxpage(lid)
            fresh = mp is None or rebuild or bool(row["need_rebuild"])
            if fresh and mp is not None and evicted:
                if rebuild and force:
                    notes.append(f"forced rebuild: the structure of {evicted} evicted capture(s) was dropped")
                elif rebuild:
                    raise CatalogError(f"{evicted} full capture(s) of this link were evicted: their structure lives "
                                       f"only in the maxPage now, a rebuild from scratch would lose it")
                else:
                    fresh = False
                    notes.append(f"rebuild asked, not done: {evicted} capture(s) evicted; new captures fold in")
            caps = self.serial_captures(lid)
            last = self.session_last(r["session"] for r, _ in caps)
            ready, held = [], []
            for r, c in caps:
                s = self.settle(r, last.get(r["session"]))
                (ready.append((r, c)) if s["ready"] else held.append(s))
            wait = self.waiting_report(held)
            waiting = wait["waiting"]
            if waiting:
                notes.append(wait["msg"])
            if fresh:
                if not ready:
                    if waiting:
                        return {"link": row["page"], "ok": False, "waiting": waiting, "settling": True,
                                "ready_in": wait["ready_in"], "refresh": wait["refresh"], "error": wait["msg"]}
                    raise CatalogError("no capture data on this PC (purged, or never ingested here)")
                mp = mps.build([c for _, c in ready], row["page"])
                led, ledgered = lg.LinkLedger(), set()
            else:
                for r, c in sorted(ready, key=lambda rc: (self._when(rc[0]), rc[0]["id"])):
                    if c.label not in mp["captures"]:
                        mps.fold_one(mp, c)
                led = self._load_ledger(lid, row["page"])
                restamp_away(mp, [c for _, c in ready])
            folds, chains = [], {}
            for r, c in sorted(ready, key=lambda rc: (self._when(rc[0]), rc[0]["id"])):
                if r["session"] in ledgered:
                    continue
                v, nodes = mps.placed(mp, c)
                if v is not None and v["id"] not in chains:
                    chains[v["id"]] = mps.chains(v)
                got = led.observe(nodes, c.fl, c.client, self._when(r), chains.get(v["id"]) if v else None)
                folds.append((lid, r["session"], c.client, v["id"] if v else None, got["nodes"], got["unplaced"],
                              self._when(r), now()))
            texts = display_texts(mp, [c for _, c in caps])
        except Exception as e:                           # noqa: BLE001 - recorded on the link, shown in the UI
            log.warning("catalog build %s: %s", row["page"], type(e).__name__)
            with self.tx():
                self.db.execute("UPDATE links SET status='error', error=? WHERE id=?", (f"{type(e).__name__}: {e}", lid))
            return {"link": row["page"], "ok": False, "error": f"{type(e).__name__}: {e}"}
        ms = int((time.perf_counter() - t0) * 1000)
        variant_of = {r.get("capture"): r.get("variant") for r in mp.get("folds", [])}
        bases = {v["base"] for v in mp["variants"]}
        ids = {n["id"] for v in mp["variants"] for n in v["nodes"]}
        idx = node_index(mp)
        changes = []
        with self.tx():
            if not fresh:                                # keep the texts of nodes whose captures were evicted
                t = self.local.execute("SELECT texts FROM texts WHERE link_page=?", (row["page"],)).fetchone()
                old = unpack(t["texts"]) if t else {}
                texts = {**{k: x for k, x in (old or {}).items() if k in ids}, **texts}
            for r, c in caps:
                self.db.execute("UPDATE captures SET client=?, n_cards=?, variant=?, base=? WHERE id=?",
                                (c.client, c.n_cards, variant_of.get(c.label), int(c.label in bases), r["id"]))
            if fresh:
                self.db.execute("DELETE FROM ledger_folds WHERE link_id=?", (lid,))
            if fresh or folds:
                self._write_ledger(lid, row["page"], led)
            self.db.executemany("INSERT OR REPLACE INTO ledger_folds(link_id, session, client, variant, nodes, unplaced, "
                                "ts, folded_at) VALUES(?,?,?,?,?,?,?,?)", folds)
            n_evicted = self._evict(lid, row["page"], mp)
            clients = self.db.execute("SELECT COUNT(DISTINCT client) n FROM captures WHERE link_id=? AND client!='' "
                                      "AND client NOT LIKE '?%'", (lid,)).fetchone()["n"]
            self.db.execute(
                "UPDATE links SET status=?, error=NULL, built_at=?, build_ms=?, maxpage=?, folds=?, "
                "n_variants=?, n_nodes=?, n_clients=?, need_rebuild=0 WHERE id=?",
                ("stale" if waiting else "built", now(), ms, pack(mp), json.dumps(mp.get("folds", []), ensure_ascii=False),
                 len(mp["variants"]), sum(len(v["nodes"]) for v in mp["variants"]), clients, lid))
            self.local.execute("INSERT OR REPLACE INTO texts(link_page, texts) VALUES(?,?)", (row["page"], pack(texts)))
            for f in self.db.execute("SELECT * FROM fields WHERE link_id=?", (lid,)).fetchall():
                fd = dict(f)
                res = resolve_field(mp, idx, fd)
                card = idx[res["front"]]["card"] if res["front"] in idx else json.loads(fd["card"])
                self.db.execute("UPDATE fields SET front=?, status=?, why=?, variants=?, report=?, card=? WHERE id=?",
                                (res["front"], res["status"], res["why"], json.dumps(res["variants"]),
                                 json.dumps(res["report"]), json.dumps(card), fd["id"]))
                if res["status"] != fd["status"] or res["front"] != fd["front"]:
                    changes.append({"name": fd["name"], "status": res["status"], "why": res["why"]})
                    self._log(lid, res["status"] if res["status"] != "ok" else "found", fd["name"],
                              {"front": res["front"], "was": fd["front"], "why": res["why"]})
        return {"link": row["page"], "ok": True, "ms": ms, "captures": len(caps), "variants": len(mp["variants"]),
                "nodes": sum(len(v["nodes"]) for v in mp["variants"]), "fields changed": changes,
                "fresh": fresh, "ledgered": len(folds), "evicted": n_evicted, "waiting": waiting,
                "ready_in": wait["ready_in"], "refresh": wait["refresh"], "wait_msg": wait["msg"], "notes": notes}

    def _evict(self, lid: int, page: str, mp: Dict[str, Any]) -> int:
        """Inside tx(): drop the comp pages of this link's folded captures past the keep_full newest. Only a
        capture already in the maxPage AND the ledger is ever dropped; its captures row stays (evicted_at)."""
        done = {r["session"] for r in self.db.execute("SELECT session FROM ledger_folds WHERE link_id=?", (lid,))}
        rows = self.db.execute("SELECT id, session, first_ts, last_ts FROM captures WHERE link_id=? AND "
                               "evicted_at IS NULL", (lid,)).fetchall()
        have = {r["capture_id"] for r in self.local.execute("SELECT capture_id FROM comps WHERE link_page=?", (page,))}
        folded = [r for r in rows if r["id"] in have and r["session"] in done and r["session"] in mp["captures"]]
        folded.sort(key=lambda r: (self._when(r), r["id"]), reverse=True)
        out = folded[self.keep_full:]
        stamp = now()
        for r in out:
            self.local.execute("DELETE FROM comps WHERE capture_id=?", (r["id"],))
            self.db.execute("UPDATE captures SET evicted_at=? WHERE id=?", (stamp, r["id"]))
        return len(out)

    def ledger(self, lid: int, front: Optional[str] = None, kind: Optional[str] = None,
               mask: bool = False) -> Dict[str, Any]:
        """A link's ledger: one entry per node (or one front), with up to VALUE_KEEP example values each
        unless masked (or purged). kind filters: variable / constant / unknown / empty."""
        row = self.link_row(lid)
        led = self._load_ledger(lid, row["page"])
        with self.lock:
            folds = self.db.execute("SELECT COUNT(*) n FROM ledger_folds WHERE link_id=?", (lid,)).fetchone()["n"]
            cnt = self.db.execute("SELECT SUM(evicted_at IS NOT NULL) ev, SUM(evicted_at IS NULL) kept FROM captures "
                                  "WHERE link_id=?", (lid,)).fetchone()
        rows = [r for r in led.rows.values() if (not front or r["front"] == front) and (not kind or r["kind"] == kind)]
        rows.sort(key=lambda r: (r["y_min"] is None, r["y_min"] or 0, r["x_min"] or 0, r["front"]))
        kinds: Dict[str, int] = {}
        for r in rows:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        return {"link": row["page"], "folds": folds, "evicted": cnt["ev"] or 0, "kept": cnt["kept"] or 0,
                "keep_full": self.keep_full, "kinds": kinds,
                "nodes": [lg.entry(r, None if mask else led.value_list(r["front"]), folds) for r in rows]}

    def stale_links(self) -> List[int]:
        with self.lock:
            return [r["id"] for r in self.db.execute(
                "SELECT id FROM links WHERE status IN ('stale','new') AND n_captures>0 AND hidden=0 "
                "ORDER BY n_captures").fetchall()]

    def build_all(self, ids: Optional[List[int]] = None, progress: Progress = None,
                  rebuild: bool = False) -> Dict[str, Any]:
        ids = self.stale_links() if ids is None else ids
        rep = {"built": 0, "failed": 0, "errors": [], "fields changed": 0, "ledgered": 0, "evicted": 0, "waiting": 0,
               "settling": 0, "ready_in": None, "refresh": False}
        for k, lid in enumerate(ids):
            if progress:
                progress(k, len(ids), "Building " + self.link_row(lid)["page"])
            r = self.build_link(lid, rebuild=rebuild)
            rep["waiting"] += r.get("waiting", 0)
            rep["refresh"] = rep["refresh"] or bool(r.get("refresh"))
            if r.get("waiting") and r.get("ready_in") is not None:      # the soonest any waiting capture is ready
                rep["ready_in"] = r["ready_in"] if rep["ready_in"] is None else min(rep["ready_in"], r["ready_in"])
            if r.get("settling"):
                rep["settling"] += 1                     # nothing to fold yet: not a failure (SDISv2)
            elif r["ok"]:
                rep["built"] += 1
                rep["fields changed"] += len(r["fields changed"])
                rep["ledgered"] += r["ledgered"]
                rep["evicted"] += r["evicted"]
            else:
                rep["failed"] += 1
                rep["errors"].append(f"{r['link']}: {r['error']}")
        if progress:
            progress(len(ids), len(ids), "Done")
        return rep

    # ------------------------------------------------------------ fields

    def _log(self, lid: int, action: str, name: str, detail: Dict[str, Any]) -> None:
        self.db.execute("INSERT INTO field_log(link_id, at, action, name, detail) VALUES(?,?,?,?,?)",
                        (lid, now(), action, name, json.dumps(detail, ensure_ascii=False)))
        self.db.execute("DELETE FROM field_log WHERE link_id=? AND id NOT IN (SELECT id FROM field_log WHERE link_id=? "
                        "ORDER BY id DESC LIMIT ?)", (lid, lid, LOG_KEEP))

    def _field_out(self, r: sqlite3.Row) -> Dict[str, Any]:
        d = dict(r)
        for k in ("card", "variants", "report", "rules"):
            d[k] = json.loads(d.get(k) or ("[]" if k == "card" else "{}"))
        d["kind"] = d.get("kind") or "value"
        d["datasets"] = [x["key"] for x in self.db.execute(
            "SELECT d.key FROM dataset_fields m JOIN datasets d ON d.id=m.dataset_id WHERE m.field_id=? ORDER BY d.key",
            (d["id"],))]
        return d

    def fields(self, lid: Optional[int] = None, portal_id: Optional[int] = None) -> List[Dict[str, Any]]:
        q = ("SELECT f.*, l.page, l.portal_id, p.name portal FROM fields f JOIN links l ON l.id=f.link_id "
             "JOIN portals p ON p.id=l.portal_id")
        args: List[Any] = []
        if lid is not None:
            q += " WHERE f.link_id=?"
            args.append(lid)
        elif portal_id is not None:
            q += " WHERE l.portal_id=?"
            args.append(portal_id)
        with self.lock:
            return [self._field_out(r) for r in self.db.execute(q + " ORDER BY p.name, l.page, f.name", args).fetchall()]

    def save_field(self, lid: int, rec: Dict[str, Any]) -> Dict[str, Any]:
        """Save (or update, by front) one field. The node must exist in the link's maxPage."""
        mp = self.maxpage(lid)
        if not mp:
            raise CatalogError("build this link before picking fields")
        idx = node_index(mp)
        front = str(rec.get("front") or "")
        if front not in idx:
            raise CatalogError(f"node {front} is not in this link's maxPage")
        name = " ".join(str(rec.get("name") or "").split())
        if not name:
            raise CatalogError("give the field a name")
        if len(name) > NAME_MAX:
            raise CatalogError(f"a field name is at most {NAME_MAX} characters")
        vt = str(rec.get("vt") or "text")
        if vt not in picker.VALUE_TYPES:
            raise CatalogError(f"unknown value type {vt}")
        info = idx[front]
        cards = "all" if rec.get("cards") == "all" else "this"
        if cards == "all" and not info["keyed"]:
            raise CatalogError("'every card' needs a node inside a numbered card")
        tracker_keys = [t["key"] for t in picker.tracker_targets()]
        kind = str(rec.get("kind") or "value")
        if kind not in FIELD_KINDS:
            raise CatalogError(f"unknown field kind {kind}")
        if kind == "evidence":
            try:
                rules = ev.check(rec.get("rules"), tracker_keys, cards)
            except ev.RulesError as e:
                raise CatalogError(str(e)) from None
            tracker, mcl = None, None                  # an evidence writes what its rules say, not its text
        else:
            rules = {}
            tracker = rec.get("tracker") or None
            if tracker and tracker not in tracker_keys:
                raise CatalogError(f"unknown tracker field {tracker}")
            mcl = (str(rec.get("mcl") or "").strip() or None)
        label = str(rec.get("label") or "").strip()[:200]
        got, bad = mpg.prove(mp, front)
        if not got:
            raise CatalogError("no variant holds this node (prove step)")
        old_front = str(rec.get("was") or front)       # the node the field sat on, when it is moved to another
        ds_ids = self._dataset_ids(lid, rec["datasets"]) if rec.get("datasets") is not None else None
        with self.tx():
            dup = self.db.execute("SELECT front FROM fields WHERE link_id=? AND name=? AND front NOT IN (?, ?)",
                                  (lid, name, front, old_front)).fetchone()
            if dup:
                raise CatalogError(f'field "{name}" is already saved on node {dup["front"]}')
            taken = self.db.execute("SELECT name FROM fields WHERE link_id=? AND front=? AND front<>?",
                                    (lid, front, old_front)).fetchone()
            if taken:
                raise CatalogError(f'node {front} already holds field "{taken["name"]}"')
            old = self.db.execute("SELECT * FROM fields WHERE link_id=? AND front=?", (lid, old_front)).fetchone()
            vals = (name, label, vt, front, info["path"], info["type"], json.dumps(info["card"]), cards, mcl, tracker,
                    json.dumps(got), json.dumps(bad), kind, json.dumps(rules, ensure_ascii=False), now())
            if old:
                self.db.execute("UPDATE fields SET name=?, label=?, vt=?, front=?, path=?, type=?, card=?, cards=?, mcl=?, "
                                "tracker=?, variants=?, report=?, kind=?, rules=?, status='ok', why='', updated_at=? WHERE id=?",
                                vals + (old["id"],))
                self._log(lid, "update", name, {"front": front, "was": dict(old)["name"] if old["name"] != name else "",
                                                "kind": kind if kind != (old["kind"] or "value") else ""})
                fid = old["id"]
            else:
                fid = self.db.execute(
                    "INSERT INTO fields(name, label, vt, front, path, type, card, cards, mcl, tracker, variants, report, "
                    "kind, rules, status, why, updated_at, created_at, link_id) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'ok','',?,?,?)", vals + (now(), lid)).lastrowid
                self._log(lid, "add", name, {"front": front, "kind": kind if kind != "value" else ""})
            if ds_ids is not None:
                self.db.execute("DELETE FROM dataset_fields WHERE field_id=?", (fid,))
                self.db.executemany("INSERT INTO dataset_fields(dataset_id, field_id) VALUES(?,?)",
                                    [(d, fid) for d in ds_ids])
            r = self.db.execute("SELECT * FROM fields WHERE id=?", (fid,)).fetchone()
            return self._field_out(r)

    def delete_field(self, lid: int, front: str) -> bool:
        with self.tx():
            r = self.db.execute("SELECT name FROM fields WHERE link_id=? AND front=?", (lid, front)).fetchone()
            if not r:
                return False
            self.db.execute("DELETE FROM fields WHERE link_id=? AND front=?", (lid, front))
            self._log(lid, "remove", r["name"], {"front": front})
        return True

    def import_fields(self, lid: int, doc: Dict[str, Any]) -> Dict[str, Any]:
        """Take the fields of a picker fields.json (or an export) into a link. A field whose front id no longer
        holds its path is matched by path, as in a rebuild; one that matches nothing is skipped and reported."""
        if not isinstance(doc, dict) or not isinstance(doc.get("fields"), list):
            raise CatalogError("not a fields.json (it needs a fields list)")
        mp = self.maxpage(lid)
        if not mp:
            raise CatalogError("build this link before importing fields")
        idx = node_index(mp)
        rep = {"saved": 0, "skipped": []}
        known = {d["key"] for d in self.datasets(self.link_row(lid)["portal_id"], members=False)}
        for f in doc["fields"]:
            f = dict(f)
            if f.get("datasets") is not None:           # keys of another catalog: keep the ones this portal has
                f["datasets"] = [k for k in f["datasets"] if isinstance(k, str) and k in known]
            if f.get("path") and f.get("type"):
                res = resolve_field(mp, idx, {"front": f.get("front", ""), "path": f["path"], "type": f["type"]})
                if res["status"] == "lost":
                    rep["skipped"].append(f"{f.get('name')}: {res['why']}")
                    continue
                f["front"] = res["front"]
            try:
                self.save_field(lid, f)
                rep["saved"] += 1
            except CatalogError as e:
                rep["skipped"].append(f"{f.get('name')}: {e}")
        return rep

    def history(self, lid: int, limit: int = 200) -> List[Dict[str, Any]]:
        with self.lock:
            return [dict(r, detail=json.loads(r["detail"])) for r in self.db.execute(
                "SELECT at, action, name, detail FROM field_log WHERE link_id=? ORDER BY id DESC LIMIT ?", (lid, limit))]

    # ------------------------------------------------------------ datasets
    # A dataset groups fields (and evidence) of one portal, picked on one page or on several, into one record:
    # the reader joins what each page gives into it (reader.DatasetJoin). Its key (a slug of its first name)
    # never changes, so a rename does not break what the reader holds; its constants are tracker values every
    # record of it carries (e.g. form = GSTR1, where no page shows the form).

    def _dataset_out(self, r: sqlite3.Row, members: bool = True) -> Dict[str, Any]:
        d = dict(r)
        d["consts"] = json.loads(d.get("consts") or "{}")
        if members:
            d["members"] = [dict(m) for m in self.db.execute(
                "SELECT f.id field_id, f.name, f.label, f.kind, f.status, f.tracker, f.mcl, f.cards, f.front, f.rules, "
                "l.id link_id, l.page, l.name link_name FROM dataset_fields m JOIN fields f ON f.id=m.field_id "
                "JOIN links l ON l.id=f.link_id WHERE m.dataset_id=? ORDER BY l.page, f.name", (d["id"],))]
            for m in d["members"]:
                m["rules"] = json.loads(m["rules"] or "{}")
                m["route"] = route_of(m["page"])
        return d

    def datasets(self, portal_id: Optional[int] = None, members: bool = True) -> List[Dict[str, Any]]:
        q = ("SELECT d.*, p.name portal, (SELECT COUNT(*) FROM dataset_fields m WHERE m.dataset_id=d.id) n_members "
             "FROM datasets d JOIN portals p ON p.id=d.portal_id")
        args: List[Any] = []
        if portal_id is not None:
            q += " WHERE d.portal_id=?"
            args.append(portal_id)
        with self.lock:
            return [self._dataset_out(r, members) for r in self.db.execute(q + " ORDER BY p.name, d.name", args).fetchall()]

    def dataset(self, did: int) -> Dict[str, Any]:
        with self.lock:
            r = self.db.execute("SELECT d.*, p.name portal, (SELECT COUNT(*) FROM dataset_fields m WHERE "
                                "m.dataset_id=d.id) n_members FROM datasets d JOIN portals p ON p.id=d.portal_id "
                                "WHERE d.id=?", (did,)).fetchone()
            if not r:
                raise CatalogError(f"no dataset {did}")
            return self._dataset_out(r)

    def dataset_defs(self, portal_id: int, keys: Optional[Iterable[str]] = None) -> Dict[str, Dict[str, Any]]:
        """{key: {name, consts}} of a portal's datasets (only `keys` when given): what a published document
        and the reader carry."""
        want = set(keys) if keys is not None else None
        return {d["key"]: {"name": d["name"], "consts": d["consts"]} for d in self.datasets(portal_id, members=False)
                if want is None or d["key"] in want}

    def _check_consts(self, raw: Any) -> Dict[str, str]:
        if raw in (None, ""):
            return {}
        if not isinstance(raw, dict):
            raise CatalogError("a dataset's constant values are {tracker field: value}")
        if len(raw) > CONST_MAX:
            raise CatalogError(f"at most {CONST_MAX} constant values")
        keys = {t["key"] for t in picker.tracker_targets()}
        out = {}
        for k, v in raw.items():
            k = " ".join(str(k or "").split())
            v = " ".join(str(v if v is not None else "").split())
            if not k and not v:
                continue
            if k not in keys:
                raise CatalogError(f"unknown tracker field {k or '(none)'}")
            if not v:
                raise CatalogError(f"give a value for {k}")
            if len(v) > 200:
                raise CatalogError("a constant value is at most 200 characters")
            out[k] = v
        return out

    def save_dataset(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        """Make (no id) or change a dataset: {id?, portal_id (to make one), name, consts?, notes?}."""
        name = " ".join(str(rec.get("name") or "").split())
        if not name:
            raise CatalogError("give the dataset a name")
        if len(name) > NAME_MAX:
            raise CatalogError(f"a dataset name is at most {NAME_MAX} characters")
        consts = self._check_consts(rec.get("consts")) if "consts" in rec else None
        notes = str(rec.get("notes"))[:4000] if rec.get("notes") is not None else None
        with self.tx():
            if rec.get("id"):
                did = int(rec["id"])
                old = self.db.execute("SELECT * FROM datasets WHERE id=?", (did,)).fetchone()
                if not old:
                    raise CatalogError(f"no dataset {did}")
                if self.db.execute("SELECT 1 FROM datasets WHERE portal_id=? AND name=? AND id<>?",
                                   (old["portal_id"], name, did)).fetchone():
                    raise CatalogError(f'this portal already has a dataset "{name}"')
                self.db.execute("UPDATE datasets SET name=?, consts=COALESCE(?, consts), notes=COALESCE(?, notes), "
                                "updated_at=? WHERE id=?",
                                (name, json.dumps(consts, ensure_ascii=False) if consts is not None else None, notes,
                                 now(), did))
            else:
                pid = int(rec.get("portal_id") or 0)
                if not self.db.execute("SELECT 1 FROM portals WHERE id=?", (pid,)).fetchone():
                    raise CatalogError("pick the portal the dataset belongs to")
                if self.db.execute("SELECT 1 FROM datasets WHERE portal_id=? AND name=?", (pid, name)).fetchone():
                    raise CatalogError(f'this portal already has a dataset "{name}"')
                base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:60] or "dataset"
                key, n = base, 1
                while self.db.execute("SELECT 1 FROM datasets WHERE portal_id=? AND key=?", (pid, key)).fetchone():
                    n += 1
                    key = f"{base}_{n}"
                did = self.db.execute("INSERT INTO datasets(portal_id, key, name, consts, notes, created_at, updated_at) "
                                      "VALUES(?,?,?,?,?,?,?)", (pid, key, name, json.dumps(consts or {}, ensure_ascii=False),
                                                               notes or "", now(), now())).lastrowid
        return self.dataset(did)

    def delete_dataset(self, did: int) -> bool:
        """The dataset and its memberships; its fields stay."""
        with self.tx():
            return self.db.execute("DELETE FROM datasets WHERE id=?", (int(did),)).rowcount > 0

    def set_dataset_members(self, did: int, add: Iterable[Any] = (), remove: Iterable[Any] = ()) -> Dict[str, Any]:
        """Add / remove fields (by field id) of the dataset's portal, picked on any of its links."""
        d = self.dataset(did)
        add = [int(x) for x in add or []]
        remove = [int(x) for x in remove or []]
        with self.tx():
            for fid in add:
                r = self.db.execute("SELECT l.portal_id FROM fields f JOIN links l ON l.id=f.link_id WHERE f.id=?",
                                    (fid,)).fetchone()
                if not r:
                    raise CatalogError(f"no field {fid}")
                if r["portal_id"] != d["portal_id"]:
                    raise CatalogError("a dataset holds fields of its own portal only")
                self.db.execute("INSERT OR IGNORE INTO dataset_fields(dataset_id, field_id) VALUES(?,?)", (did, fid))
            for fid in remove:
                self.db.execute("DELETE FROM dataset_fields WHERE dataset_id=? AND field_id=?", (did, fid))
            self.db.execute("UPDATE datasets SET updated_at=? WHERE id=?", (now(), did))
        return self.dataset(did)

    def _dataset_ids(self, lid: int, items: Iterable[Any]) -> List[int]:
        """Dataset ids (or keys) of the link's portal, checked."""
        if not isinstance(items, (list, tuple)):
            raise CatalogError("datasets must be a list")
        pid = self.link_row(lid)["portal_id"]
        out = []
        with self.lock:
            for x in items:
                col = "id" if isinstance(x, int) else "key"
                r = self.db.execute(f"SELECT id FROM datasets WHERE portal_id=? AND {col}=?", (pid, x)).fetchone()
                if not r:
                    raise CatalogError(f"no dataset {x} in this portal")
                if r["id"] not in out:
                    out.append(r["id"])
        return out

    # ------------------------------------------------------------ link metadata

    def update_link(self, lid: int, name: Optional[str] = None, notes: Optional[str] = None,
                    hidden: Optional[bool] = None) -> None:
        self.link_row(lid)
        with self.tx():
            if name is not None:
                self.db.execute("UPDATE links SET name=? WHERE id=?", (" ".join(str(name).split())[:120], lid))
            if notes is not None:
                self.db.execute("UPDATE links SET notes=? WHERE id=?", (str(notes)[:4000], lid))
            if hidden is not None:
                self.db.execute("UPDATE links SET hidden=? WHERE id=?", (1 if hidden else 0, lid))

    def titles(self) -> Dict[str, str]:
        with self.lock:
            return {r["link_page"]: r["title"] for r in self.local.execute("SELECT link_page, title FROM titles")}

    # ------------------------------------------------------------ views for the UI

    def summary(self) -> Dict[str, Any]:
        titles = self.titles()
        with self.lock:
            links = self.db.execute(
                "SELECT l.id, l.portal_id, l.page, l.name, l.hidden, l.status, l.error, l.first_seen, l.last_seen, "
                "l.n_captures, l.n_clients, l.n_variants, l.n_nodes, l.built_at, "
                "(SELECT COUNT(*) FROM fields f WHERE f.link_id=l.id) n_fields, "
                "(SELECT COUNT(*) FROM fields f WHERE f.link_id=l.id AND f.status='lost') n_lost, "
                "(SELECT COUNT(*) FROM fields f WHERE f.link_id=l.id AND f.status='moved') n_moved "
                "FROM links l ORDER BY l.page").fetchall()
            portals = self.db.execute("SELECT p.id, p.name, (SELECT COUNT(*) FROM datasets d WHERE d.portal_id=p.id) "
                                      "n_datasets FROM portals p ORDER BY p.name").fetchall()
            sources = self.db.execute("SELECT COUNT(*) n, SUM(error IS NOT NULL) bad FROM sources").fetchone()
            caps = self.db.execute("SELECT COUNT(*) n FROM captures").fetchone()["n"]
            local = self.local.execute("SELECT COUNT(*) n FROM comps").fetchone()["n"]
        out_p = []
        for p in portals:
            ls = []
            for l in links:
                if l["portal_id"] != p["id"]:
                    continue
                d = dict(l)
                d["route"] = route_of(l["page"])
                d["title"] = titles.get(l["page"], "")
                ls.append(d)
            out_p.append({"id": p["id"], "name": p["name"], "n_datasets": p["n_datasets"], "links": ls})
        return {"portals": out_p, "sources": sources["n"] or 0, "bad_sources": sources["bad"] or 0,
                "captures": caps, "local_captures": local, "folder": str(self.folder),
                "settings": {"sessions_are_clients": self.sessions_are_clients, "profile": self.profile},
                "stale": len(self.stale_links())}

    def link_view(self, lid: int, mask: bool = False) -> Dict[str, Any]:
        """Everything the link page of the UI needs: the picker's page data (the real texts unless masked or
        purged), the link, its captures, fields and history."""
        row = self.link_row(lid)
        out: Dict[str, Any] = {"link": {k: row[k] for k in row.keys() if k not in ("maxpage", "folds")}}
        out["link"]["route"] = route_of(row["page"])
        out["link"]["title"] = self.titles().get(row["page"], "")
        out["link"]["folds"] = json.loads(row["folds"] or "[]")
        with self.lock:
            out["captures"] = [dict(r) for r in self.db.execute(
                "SELECT c.*, s.path source FROM captures c LEFT JOIN sources s ON s.id=c.source_id "
                "WHERE c.link_id=? ORDER BY c.base DESC, c.n_cards DESC, c.session", (lid,))]
            have_local = {r["capture_id"] for r in self.local.execute(
                "SELECT capture_id FROM comps WHERE link_page=?", (row["page"],))}
            t = self.local.execute("SELECT texts FROM texts WHERE link_page=?", (row["page"],)).fetchone()
        for c in out["captures"]:
            c["local"] = c["id"] in have_local
            c["source"] = Path(c["source"]).name if c.get("source") else ""
        fields = self.fields(lid)
        out["fields"] = fields
        out["datasets"] = self.datasets(row["portal_id"], members=False)
        out["history"] = self.history(lid)
        mp = self.maxpage(lid)
        if not mp:
            out["page"] = None
            return out
        texts = unpack(t["texts"]) if t else None
        purged = texts is None
        if purged:
            texts = {n["id"]: n["label"] for v in mp["variants"] for n in v["nodes"] if n.get("label")}
        data = picker.page_data(mp, [], mask or purged, None, {"fields": fields}, texts=texts)
        data["purged"] = purged
        out["page"] = data
        return out

    def try_fields(self, lid: int) -> Dict[str, Any]:
        """Read every field from every capture of the link, offline (fields_live.resolve): what Sera WOULD
        write for each. Client values: returned to the local UI, never stored."""
        from . import fields_live as fl
        row = self.link_row(lid)
        mp = self.maxpage(lid)
        if not mp:
            raise CatalogError("build this link first")
        fields = [f for f in self.fields(lid) if f["status"] != "lost"]
        if not fields:
            raise CatalogError("no fields to try (lost fields are left out)")
        doc = {"link": row["page"], "fields": fields, "datasets": self.dataset_defs(row["portal_id"])}
        out = []
        for r, cap in self.serial_captures(lid):
            try:
                res = fl.resolve(mp, doc, cap)
                ww = fl.would_write(doc, res, row["portal"])
            except Exception as e:                       # noqa: BLE001
                out.append({"session": r["session"], "client": cap.client, "error": f"{type(e).__name__}: {e}"})
                continue
            out.append({"session": r["session"], "client": cap.client, "browser": r["browser"],
                        "variant": res["variant"], "why": res.get("why", ""), "values": res["values"],
                        "absent": res["absent"], "notes": res.get("notes", {}), "mcl": ww.get("mcl", {}),
                        "rows": ww.get("rows", []), "evidence": ww.get("evidence", {}),
                        "datasets": ww.get("datasets", [])})
        n_ok = sum(1 for x in out if x.get("variant") is not None)
        per_field = {f["name"]: sum(1 for x in out if f["name"] in (x.get("values") or {})) for f in fields}
        return {"captures": out, "read": n_ok, "of": len(out), "per_field": per_field}

    # ------------------------------------------------------------ export

    def export_doc(self, lid: int) -> Dict[str, Any]:
        """A link's fields.json, in fields_live.py's format, with each map proved on the current maxPage."""
        row = self.link_row(lid)
        mp = self.maxpage(lid)
        keep = ("name", "label", "vt", "front", "path", "type", "card", "cards", "mcl", "tracker", "variants", "status",
                "kind", "rules", "datasets")
        fields = [{k: f[k] for k in keep} for f in self.fields(lid)]
        if mp:
            for f in fields:
                if f["status"] != "lost":
                    f["variants"] = mpg.prove(mp, f["front"])[0]
        return {"version": picker.FIELDS_VERSION, "kind": "sdis-fields-catalog", "export": EXPORT_VERSION,
                "portal": row["portal"], "link": row["page"], "name": row["name"],
                "maxpage": f"maxserial_{row['slug']}.json", "built_at": row["built_at"], "fields": fields,
                "datasets": self.dataset_defs(row["portal_id"], {k for f in fields for k in f["datasets"]})}

    def export(self, out_dir: Optional[Path] = None, portal: Optional[str] = None) -> Dict[str, Any]:
        """Per portal: maxserial_<link>.json + fields_<link>.json for every link with fields, and
        catalog_<portal>.json listing them. Structure only: no client value is written."""
        out_dir = Path(out_dir or (self.folder / "export"))
        written: List[str] = []
        with self.lock:
            rows = self.db.execute(
                "SELECT l.id, l.slug, p.name portal FROM links l JOIN portals p ON p.id=l.portal_id WHERE "
                "EXISTS (SELECT 1 FROM fields f WHERE f.link_id=l.id) ORDER BY p.name, l.page").fetchall()
        manifests: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            if portal and r["portal"] != portal:
                continue
            d = out_dir / page_slug(r["portal"])
            d.mkdir(parents=True, exist_ok=True)
            doc = self.export_doc(r["id"])
            mp = self.maxpage(r["id"])
            if mp:
                _write_json(d / doc["maxpage"], mp)
            fp = d / f"fields_{r['slug']}.json"
            _write_json(fp, doc)
            written.append(str(fp))
            m = manifests.setdefault(r["portal"], {"version": EXPORT_VERSION, "kind": "sdis-catalog-portal",
                                                   "portal": r["portal"], "links": []})
            m["links"].append({"link": doc["link"], "name": doc["name"], "fields": fp.name, "maxpage": doc["maxpage"],
                               "n_fields": len(doc["fields"]),
                               "lost": sum(1 for f in doc["fields"] if f["status"] == "lost")})
        for name, m in manifests.items():
            p = out_dir / page_slug(name) / f"catalog_{page_slug(name)}.json"
            _write_json(p, m)
            written.append(str(p))
        return {"folder": str(out_dir), "files": written, "portals": sorted(manifests)}

    # ------------------------------------------------------------ privacy

    def purge_local(self) -> int:
        """Delete every client value this catalog holds (comp pages, texts, titles, the ledger's example values
        and hashes). The structure stays: the maxPages and the ledger's counts."""
        with self.tx():
            n = self.local.execute("SELECT COUNT(*) n FROM comps").fetchone()["n"]
            for t in ("comps", "texts", "titles", "ledgers"):
                self.local.execute(f"DELETE FROM {t}")
        with self.lock:
            self.local.execute("VACUUM")
        return n


def _write_json(p: Path, obj: Any) -> None:
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, p)


# ---------------------------------------------------------------- command line

def _print_progress(done: int, total: int, msg: str) -> None:
    print(f"  [{done}/{total}] {msg}", flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="The SDIS catalog: every link of every portal (pre-dev, not in the app).")
    ap.add_argument("--dir", help="the catalog folder (default output/catalog)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="open the catalog UI in the browser")
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--no-open", action="store_true")
    s.add_argument("--mask", action="store_true", help="start with values masked")
    i = sub.add_parser("ingest", help="take capture files in")
    i.add_argument("paths", nargs="*")
    i.add_argument("--recorder", action="store_true", help="the recorder's capture folder on this PC")
    i.add_argument("--force", action="store_true", help="read files again even when unchanged")
    b = sub.add_parser("build", help="build stale links (or --all, or one --link)")
    b.add_argument("--all", action="store_true")
    b.add_argument("--link")
    b.add_argument("--rebuild", action="store_true",
                   help="start the maxPage again from the captures here (refused once a capture was evicted)")
    lgp = sub.add_parser("ledger", help="a link's node ledger (what its past captures showed, per node)")
    lgp.add_argument("--link", required=True)
    lgp.add_argument("--front")
    lgp.add_argument("--kind", choices=("variable", "constant", "unknown", "empty"))
    lgp.add_argument("--mask", action="store_true", help="leave the example values out")
    lgp.add_argument("--json", action="store_true")
    sub.add_parser("status", help="portals, links and fields")
    e = sub.add_parser("export", help="write fields.json + maxPage per link, and a manifest per portal")
    e.add_argument("--portal")
    e.add_argument("--out")
    sub.add_parser("purge-local", help="delete the client data (comp pages, texts) this catalog keeps")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    for s in (sys.stdout, sys.stderr):              # fix 4: "₹" in a ledger value on a non-UTF-8 console
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    if a.cmd == "serve":
        from . import catalog_server
        return catalog_server.serve(Path(a.dir) if a.dir else None, a.port, not a.no_open, a.mask)
    cat = Catalog(Path(a.dir) if a.dir else None)
    try:
        if a.cmd == "ingest":
            paths = [Path(p) for p in a.paths] + ([recorder_dir()] if a.recorder else [])
            if not paths:
                print("Nothing to ingest: give PATHs or --recorder")
                return 1
            r = cat.ingest(paths, a.force, _print_progress)
            print(json.dumps(r, indent=1))
            return 0 if not r["failed"] else 2
        if a.cmd == "build":
            ids = None
            if a.link:
                ids = [cat.link_id(a.link)]
            elif a.all:
                with cat.lock:
                    ids = [r["id"] for r in cat.db.execute("SELECT id FROM links WHERE n_captures>0 ORDER BY n_captures")]
            r = cat.build_all(ids, _print_progress, rebuild=a.rebuild)
            print(json.dumps(r, indent=1))
            return 0 if not r["failed"] else 2
        if a.cmd == "ledger":
            r = cat.ledger(cat.link_id(a.link), a.front, a.kind, a.mask)
            if a.json:
                print(json.dumps(r, indent=1, ensure_ascii=False))
                return 0
            print(f"{r['link']}: {r['folds']} capture(s) in the ledger, {r['kept']} full kept, {r['evicted']} evicted; "
                  + ", ".join(f"{k} {n}" for k, n in sorted(r["kinds"].items())))
            for n in r["nodes"]:
                if n["kind"] == "empty" and not a.front:
                    continue
                vals = ", ".join(f"{v['v']!r}x{v['n']}" for v in n.get("values", []))
                card = f" [{' > '.join(n['card'])}]" if n["card"] else ""
                print(f"  {n['front']:>7} {n['kind']:8} seen {n['seen']}/{n['of']} clients {n['clients']} "
                      f"distinct {n['variable_count']} shapes {list(n['shapes'])[:2]}{card}  {n['path']}"
                      + (f"\n          values: {vals}" if vals else ""))
            return 0
        if a.cmd == "status":
            s = cat.summary()
            print(f"{s['folder']}: {s['sources']} source file(s), {s['captures']} capture(s), {s['stale']} link(s) to build")
            for p in s["portals"]:
                print(f"\n{p['name']}: {len(p['links'])} link(s)")
                for l in p["links"]:
                    print(f"  {l['status']:6} {l['n_captures']:3} cap {l['n_clients']:3} cl {l['n_variants']:2} var "
                          f"{l['n_nodes']:6} nodes {l['n_fields']:3} fields{' (' + str(l['n_lost']) + ' lost)' if l['n_lost'] else ''}"
                          f"{' hidden' if l['hidden'] else ''}  {l['page']}")
            return 0
        if a.cmd == "export":
            r = cat.export(Path(a.out) if a.out else None, a.portal)
            print(f"{len(r['files'])} file(s) -> {r['folder']}")
            return 0
        if a.cmd == "purge-local":
            print(f"purged {cat.purge_local()} comp page(s)")
            return 0
    except CatalogError as e:
        print(f"Refused: {e}")
        return 1
    finally:
        cat.close()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
