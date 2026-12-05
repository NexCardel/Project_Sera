"""
tools/SDISv2/publishing.py - from the catalog to every PC (blueprint Part D, admin PC)
=====================================================================================
publish(cat): per link with fields, its serial maxPage and its fields that are not lost become one
published document (published.py). They go into the synced table (when a database is given: Sera's
master.db, whose sync carries the table to every PC) and into this PC's local file, which the reader
loads. A link whose fields are all gone (deleted, or lost) is withdrawn.

Lost fields are listed in the report for the owner; nothing re-picks them.
Only a catalog keyed under the production read profile publishes: the reader keys every page that way.
The text hashes of the nodes the link's ledger calls variable are masked (published.MASKED_H).
"""

import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import published
from .engine import adapter
from .engine.catalog import Catalog, CatalogError


def variable_fronts(cat: Catalog, lid: int) -> set:
    """The fronts of a link's nodes that its ledger calls variable (structure: no value is read)."""
    return {n["front"] for n in cat.ledger(lid, kind="variable", mask=True)["nodes"]}


def collect(cat: Catalog, portal: Optional[str] = None) -> Dict[str, Any]:
    """{docs: {link: document}, withdraw: [link], lost: [{link, name, why}]} from the catalog."""
    if cat.profile != adapter.PRODUCTION:
        raise CatalogError(f"this catalog is keyed under the {cat.profile} read profile: only a production-profile "
                           "catalog publishes (the reader keys every page under the production profile)")
    with cat.lock:
        rows = cat.db.execute("SELECT l.id, l.page, l.name, l.built_at, l.portal_id, p.name portal FROM links l "
                              "JOIN portals p ON p.id=l.portal_id ORDER BY l.page").fetchall()
    docs: Dict[str, Dict[str, Any]] = {}
    withdraw: List[str] = []
    lost: List[Dict[str, str]] = []
    defs: Dict[int, Dict[str, Dict[str, Any]]] = {}
    for r in rows:
        if portal and r["portal"] != portal:
            continue
        fields = cat.fields(r["id"])
        for f in fields:
            if f["status"] == "lost":
                lost.append({"link": r["page"], "name": f["name"], "why": f["why"]})
        live = [f for f in fields if f["status"] != "lost"]
        mp = cat.maxpage(r["id"])
        if not live or not mp:
            withdraw.append(r["page"])
            continue
        if r["portal_id"] not in defs:
            defs[r["portal_id"]] = cat.dataset_defs(r["portal_id"])
        docs[r["page"]] = published.link_doc(r["page"], r["portal"], r["name"], mp, live, r["built_at"] or "",
                                             cat.profile, defs[r["portal_id"]], variable_fronts(cat, r["id"]))
    return {"docs": docs, "withdraw": withdraw, "lost": lost}


def publish(cat: Catalog, db: Optional[Path] = None, conn: Optional[sqlite3.Connection] = None,
            local_file: Optional[Path] = None, portal: Optional[str] = None) -> Dict[str, Any]:
    """Publish the catalog's fields. db / conn: the database holding the synced table (none: only this PC's
    local file is written). Returns counts, the lost fields and where it went."""
    got = collect(cat, portal)
    rep: Dict[str, Any] = {"links": len(got["docs"]), "fields": sum(len(d["fields"]) for d in got["docs"].values()),
                           "lost": got["lost"], "withdrawn": [], "table": None, "local": None}
    own = None
    if conn is None and db is not None:
        own = conn = sqlite3.connect(str(db), timeout=30)
    try:
        if conn is not None:
            live = published.read_rows(conn)
            gone = [l for l in got["withdraw"] if l in live]
            rep["table"] = published.publish_rows(conn, got["docs"].values(), gone)
            rep["withdrawn"] = gone
            res = published.sync_local(conn, local_file)
            rep["local"] = {"path": str(published.local_path() if local_file is None else local_file), **res}
        else:
            have = published.load_local(local_file)
            # a full publish replaces the set; a portal's publish replaces that portal's links only
            keep = {k: v for k, v in have.items() if portal and v.get("portal") != portal}
            merged = dict(keep, **got["docs"])
            p = published.write_local(merged, local_file)
            rep["withdrawn"] = sorted(k for k in have if k not in merged)
            rep["local"] = {"path": str(p), "links": len(merged), "written": True}
    finally:
        if own is not None:
            own.close()
    return rep
