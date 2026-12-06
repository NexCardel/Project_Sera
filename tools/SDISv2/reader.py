"""
tools/SDISv2/reader.py - the field reader on every PC (blueprint Part A)
=======================================================================
Reads the published fields of a page link from the raw read the recorder already made of it (no extra
UIA read): variant -> pairing -> values (engine/fields_live.resolve), then what Sera writes from them
(engine/fields_live.would_write: MCL columns and tracker rows with their dataset keys).

  * The read is cut to the production read's shape first (engine/adapter.py), as the catalog does to
    every capture, so the page and its maxPage are keyed alike.
  * A page that fits no variant reads nothing. It is logged as counts (no closest-variant fallback:
    progress.md 6.11.3, decision 2).
  * The client is the SGT session's PAN / GSTIN, never the page's: on GSTR-1 B2B summary the client's own
    GSTIN is on every read in only 2 of 5 sessions, on ITR itrStatus there is no PAN at all. Every row's
    "identifier" is the session's client id when the fields did not give one.
  * Evidence fields (engine/evidence.py) give the values their matching rule sets, not their node's text:
    result["evidence"]. Datasets (groups of fields over one or several links) are joined per session over
    the pages it reads (DatasetJoin): result["datasets"] holds the joined record of each dataset the read fed.
    A read with no SGT session joins under its client (join_key); with no client either it is not joined.
  * Nothing is written here. The result goes back to SGT (tap.py), which stays the only writer
    (ContainerSession / the tracker rows).

Logs hold counts and times, never a value (RUNS_LOG, one line per read; counts per link in `stats`).
Only the reading half of the engine runs on a staff PC: no fold, no build.
"""

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Union

from . import published
from .engine import adapter
from .engine import fields_live as fl
from .engine import max_page_serial as mps
from .engine import paths
from .engine import snapshot_diff as sd

RUNS_LOG = "reader_runs.jsonl"
LOG_MAX_BYTES = 5 * 1024 * 1024          # past it the log is cut to its newer half

# A session's client ids as SGT holds them: {"pan": "...", "gstin": "..."}; the first present names the rows.
CLIENT_ORDER = ("pan", "gstin", "tan")


def _value(v: Any) -> str:
    return str((v.get("value") if isinstance(v, dict) else v) or "")


def client_identifier(client: Optional[Dict[str, Any]]) -> str:
    """The value that names a session's rows: its PAN, else GSTIN, else TAN; "" when SGT knows none."""
    for k in CLIENT_ORDER:
        v = _value((client or {}).get(k))
        if v:
            return v
    return ""


def client_ids(client: Optional[Dict[str, Any]]) -> set:
    """The session's ids in the engine's form ({"pan:...", "gstin:..."}, as identity.client_ids gives them)."""
    return {f"{k}:{_value((client or {}).get(k))}" for k in CLIENT_ORDER if _value((client or {}).get(k))}


def join_key(session: str, ident: str) -> str:
    """Which DatasetJoin record a read merges into: its SGT session; with no session, its client
    ("client:<id>"); with neither, none ("" - the read is not joined). Reads without a session are never
    pooled together, so one client's page values cannot carry into another client's record."""
    if session:
        return session
    return f"client:{ident}" if ident else ""


def capture_of(reads: List[Dict[str, Any]], link: str, session: str = "", browser: str = "",
               ids: Optional[set] = None) -> mps.SerialCapture:
    """One page from one or more raw reads of it (merged as the recorder's reads of a visit are), keyed
    under the production profile. ids: the client's ids when known (the page is never asked)."""
    ap = sd.AnchorPage(link, session, browser, "settled")
    last, quiet = None, False
    for i, r in enumerate(reads):
        docs = adapter.docs(r.get("docs") or [])
        sig = json.dumps(docs, sort_keys=True, default=list)
        if sig == last:
            quiet = True
            continue
        ap.add({"docs": docs}, f"+{i}.0s", quiet_before=quiet)
        last, quiet = sig, False
    return mps.SerialCapture(sd.comp_record(ap), session or "live", ids=set() if ids is None else ids)


class DatasetJoin:
    """The datasets of each SGT session, joined over the pages it reads. A dataset (catalog: a group of fields
    of one portal, picked on one page or several) gets ONE record per session: each read merges what its page
    gave into it (fields_live.datasets_of), so a period read on one page and a "File processed" evidence on
    another end up in the same record, under one dataset key.

      * page values (one per page) merge: a later read of a target replaces the earlier value;
      * card rows (one per card) belong to the page they came from: a new read of that page replaces them;
        every card row carries the record's page values under its own;
      * the record's "identifier" is the session's client when no field gave one.

    Kept in memory only (values are client data), for the MAX_SESSIONS sessions read last."""

    MAX_SESSIONS = 64

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._s: Dict[str, Dict[str, Dict[str, Any]]] = {}      # session -> dataset key -> state

    def feed(self, session: str, link: str, portal: str, parts: Iterable[Dict[str, Any]],
             ident: str = "") -> List[Dict[str, Any]]:
        """Merge one read's dataset parts; returns the joined record of every dataset the read touched."""
        out = []
        with self._lock:
            ses = self._s.pop(session, None) or {}
            self._s[session] = ses                              # newest last: the oldest is dropped first
            while len(self._s) > self.MAX_SESSIONS:
                self._s.pop(next(iter(self._s)))
            for p in parts:
                st = ses.setdefault(p["key"], {"name": p["name"], "tracker": {}, "fields": {}, "cards": {},
                                               "links": [], "reads": 0})
                st["name"] = p["name"]
                st["tracker"].update(p.get("tracker") or {})
                st["fields"].update(p.get("fields") or {})
                cards = [{k: v for k, v in r.items() if k != "dataset_key"} for r in p.get("rows") or [] if "card" in r]
                if cards:
                    st["cards"][link] = cards
                if link not in st["links"]:
                    st["links"].append(link)
                st["reads"] += 1
                out.append(self._record(p["key"], st, portal, ident))
        return out

    @staticmethod
    def _record(key: str, st: Dict[str, Any], portal: str, ident: str) -> Dict[str, Any]:
        page = dict(st["tracker"])
        if ident and not page.get("identifier"):
            page["identifier"] = ident
        rows = [dict(page, **r, link=link) for link in st["links"] for r in st["cards"].get(link, [])]
        if not rows:
            rows = [dict(page)]
        for r in rows:
            if ident and not r.get("identifier"):
                r["identifier"] = ident
            r["dataset_key"] = fl.dataset_key_of(r, portal)
        return {"key": key, "name": st["name"], "dataset_key": fl.dataset_key_of(page, portal), "tracker": page,
                "fields": dict(st["fields"]), "rows": rows, "links": list(st["links"]), "reads": st["reads"]}

    def get(self, session: str) -> Dict[str, Dict[str, Any]]:
        """{dataset key: state} of a session (a copy)."""
        with self._lock:
            return json.loads(json.dumps(self._s.get(session) or {}, default=str))

    def drop(self, session: str) -> None:
        with self._lock:
            self._s.pop(session, None)


class FieldReader:
    """The published fields of every link, and the reading of one page. Thread safe: reload() swaps the
    whole set at once; read() works on the set it started with."""

    def __init__(self, docs: Optional[Dict[str, Dict[str, Any]]] = None, source: Optional[Path] = None,
                 log_dir: Optional[Path] = None, log: bool = True):
        self._lock = threading.Lock()
        self._docs: Dict[str, Dict[str, Any]] = {}
        self._source = Path(source) if source else None
        self._stamp = None
        self.log_dir = Path(log_dir) if log_dir else None
        self.log = bool(log)
        self.stats: Dict[str, Dict[str, int]] = {}      # link -> counts (reads, read, no_variant, values, failed)
        self.join = DatasetJoin()                       # every session's datasets, joined over its pages
        if docs is not None:
            self.set_docs(docs)
        elif self._source is not None:
            self.reload()

    @classmethod
    def from_local(cls, folder: Optional[Path] = None, **kw) -> "FieldReader":
        """The reader of this PC: the published file in the SDISv2 data folder."""
        return cls(source=published.local_path(folder), log_dir=folder, **kw)

    # ------------------------------------------------------------ the published set

    def set_docs(self, docs: Dict[str, Dict[str, Any]]) -> None:
        good = {}
        for link, d in (docs or {}).items():
            try:
                good[link] = published.check_doc(d)
            except ValueError:
                continue
        with self._lock:
            self._docs = good

    def reload(self, force: bool = False) -> bool:
        """Read the published file again when it changed (size or time). True when the set was replaced."""
        if self._source is None:
            return False
        try:
            st = self._source.stat()
            stamp = (st.st_size, st.st_mtime_ns)
        except OSError:
            stamp = None
        if stamp == self._stamp and not force:
            return False
        self._stamp = stamp
        self.set_docs(published.load_local(self._source) if stamp else {})
        return True

    @property
    def links(self) -> List[str]:
        with self._lock:
            return sorted(self._docs)

    def wants(self, link: str) -> bool:
        """Whether this link has published fields (SGT asks before handing a page over)."""
        with self._lock:
            d = self._docs.get(link)
        return bool(d and d.get("fields"))

    # ------------------------------------------------------------ reading

    def read(self, reads: Union[Dict[str, Any], List[Dict[str, Any]]], link: str,
             client: Optional[Dict[str, Any]] = None, portal: str = "", session: str = "",
             browser: str = "") -> Dict[str, Any]:
        """Read the fields of `link` from one raw read (or several of one visit). Returns
        {link, variant, why, values, absent, notes, mcl, rows, ms, untargeted}; variant None = nothing was
        read (no published fields for the link, or the page fits no variant). untargeted: the names of the
        fields that feed no tracker field, MCL column or dataset (SGT keeps their values as the session's
        Others, core/sgt/engine/sdis2_rows.py)."""
        t0 = time.perf_counter()
        with self._lock:
            doc = self._docs.get(link)
        st = self.stats.setdefault(link, {"reads": 0, "read": 0, "no_variant": 0, "values": 0, "failed": 0})
        st["reads"] += 1
        empty = {"link": link, "variant": None, "values": {}, "absent": [], "notes": {}, "mcl": {}, "rows": [],
                 "evidence": {}, "datasets": [], "untargeted": []}
        if not doc or not doc.get("fields"):
            return dict(empty, why="no published fields for this link", ms=0.0)
        reads = [reads] if isinstance(reads, dict) else list(reads or [])
        if not any(r.get("docs") for r in reads):
            return dict(empty, why="the read has no nodes", ms=0.0)
        ident = client_identifier(client)
        try:
            cap = capture_of(reads, link, session, browser, ids=client_ids(client))
            fdoc = {"link": link, "fields": doc["fields"], "datasets": doc.get("datasets") or {}}
            res = fl.resolve(doc["maxpage"], fdoc, cap)
            out = fl.would_write(fdoc, res, portal or doc.get("portal") or link)
            jkey = join_key(session, ident)
            joined = (self.join.feed(jkey, link, portal or doc.get("portal") or link,
                                     out.get("datasets") or [], ident)
                      if res["variant"] is not None and jkey else [])
        except Exception as e:                      # noqa: BLE001 - a page never breaks the caller
            st["failed"] += 1
            ms = round((time.perf_counter() - t0) * 1000, 1)
            self._log(link, None, 0, len(doc["fields"]), 0, ms, f"failed: {type(e).__name__}")
            return dict(empty, why=f"failed: {type(e).__name__}", ms=ms)
        if ident:
            for r in out["rows"]:
                if not r.get("identifier"):
                    r["identifier"] = ident
                    r["dataset_key"] = self._rekey(r, portal or doc.get("portal") or link)
        ms = round((time.perf_counter() - t0) * 1000, 1)
        if res["variant"] is None:
            st["no_variant"] += 1
        else:
            st["read"] += 1
            st["values"] += len(res["values"])
        self._log(link, res["variant"], len(res["values"]), len(doc["fields"]), len(out["rows"]), ms,
                  "" if res["variant"] is not None else "fits no variant")
        return {"link": link, "variant": res["variant"], "why": res.get("why", ""), "values": res["values"],
                "absent": res["absent"], "notes": res.get("notes", {}), "mcl": out["mcl"], "rows": out["rows"],
                "evidence": out.get("evidence", {}), "datasets": joined, "ms": ms,
                "untargeted": untargeted(doc["fields"])}

    @staticmethod
    def _rekey(row: Dict[str, Any], portal: str) -> str:
        return fl.dataset_key_of(row, portal)

    # ------------------------------------------------------------ counts only

    def _log(self, link: str, variant: Optional[int], read: int, fields: int, rows: int, ms: float,
             why: str) -> None:
        if not self.log:
            return
        rec = {"at": datetime.now().isoformat(timespec="seconds"), "link": link, "variant": variant,
               "fields": fields, "read": read, "rows": rows, "ms": ms}
        if why:
            rec["why"] = why
        try:
            p = Path(self.log_dir or paths.data_dir()) / RUNS_LOG
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists() and p.stat().st_size > LOG_MAX_BYTES:
                lines = p.read_text(encoding="utf-8").splitlines()
                p.write_text("\n".join(lines[len(lines) // 2:]) + "\n", encoding="utf-8")
            with open(p, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(rec, sort_keys=True) + "\n")
        except OSError:
            pass


def untargeted(fields: Iterable[Dict[str, Any]]) -> List[str]:
    """The fields that write nowhere: no tracker field, no MCL column, no dataset, and not evidence (an evidence
    field's rules write tracker values)."""
    return sorted(f["name"] for f in fields if f.get("name") and not (
        f.get("tracker") or f.get("mcl") or f.get("datasets") or f.get("kind") == "evidence"))


def values_for_sgt(result: Dict[str, Any]) -> Dict[str, str]:
    """The result's single values by field name, as SGT's ContainerSession.feed takes them ({field: value});
    a per-card field gives its value of every card under "<field>#<card>"."""
    out: Dict[str, str] = {}
    for name, val in (result.get("values") or {}).items():
        if isinstance(val, dict):
            for k, x in val.items():
                if x:
                    out[f"{name}#{k}"] = str(x)
        elif val:
            out[name] = str(val)
    return out


def read_files(reader: FieldReader, files: Iterable[Path], client: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The offline check: every (session, link) of these reads / changelog files read as SGT would hand them
    over (one comp page per visit). Results carry values: for the local console only."""
    from .engine.changelog import reads_of_file
    out = []
    for p in files:
        by: Dict[tuple, List[Dict[str, Any]]] = {}
        for r in reads_of_file(Path(p)):
            if r.get("link") and reader.wants(r["link"]):
                by.setdefault((str(r.get("session") or ""), r["link"]), []).append(r)
        for (session, link), rs in by.items():
            res = reader.read(rs, link, client, rs[0].get("portal") or "", session, rs[0].get("browser") or "")
            out.append(dict(res, session=session, file=Path(p).name))
    return out
