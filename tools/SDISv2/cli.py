"""
tools/SDISv2/cli.py - the SDISv2 command line
=============================================
    python -m tools.SDISv2 catalog serve [--port 8765] [--no-open] [--mask] [--db MASTER_DB]
    python -m tools.SDISv2 catalog ingest|build|ledger|status|export|purge-local ...   (engine/catalog.py)
    python -m tools.SDISv2 publish [--db MASTER_DB] [--portal NAME] [--dir CATALOG]
    python -m tools.SDISv2 sync-local --db MASTER_DB          (every PC: the synced table -> the local file)
    python -m tools.SDISv2 read FILE [FILE ...] [--pan P | --gstin G] [--published FILE] [--json]
    python -m tools.SDISv2 changelog check|show|build ...      (engine/changelog.py)
    python -m tools.SDISv2 process ...                         (catalog_process.py: ingest + build, JSON lines)

--db: the database holding the synced table (Sera's master.db). Without it, publish writes this PC's local
file only. Values are printed by `read` only (the local console), never written anywhere.
"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import List, Optional


def utf8_console() -> None:
    """Blueprint fix 4: a ledger value with "₹" crashed `catalog ledger` on a console that is not UTF-8. Every
    command prints through a UTF-8 stream that replaces what it cannot encode."""
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _publisher(db: Optional[str]):
    from . import publishing

    def run(cat, portal=None):
        return publishing.publish(cat, Path(db) if db else None, portal=portal)
    return run


def main(argv: Optional[List[str]] = None) -> int:
    utf8_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "catalog":
        if rest and rest[0] == "serve" or (len(rest) > 2 and rest[0] == "--dir" and rest[2] == "serve"):
            ap = argparse.ArgumentParser(prog="tools.SDISv2 catalog serve")
            ap.add_argument("--dir")
            ap.add_argument("serve")
            ap.add_argument("--port", type=int, default=8765)
            ap.add_argument("--no-open", action="store_true")
            ap.add_argument("--mask", action="store_true")
            ap.add_argument("--db", help="the synced table's database (master.db), for the Publish button")
            a = ap.parse_args(rest)
            from .engine import catalog_server
            return catalog_server.serve(Path(a.dir) if a.dir else None, a.port, not a.no_open, a.mask,
                                        publish=_publisher(a.db))
        from .engine import catalog
        return catalog.main(rest)
    if cmd == "publish":
        ap = argparse.ArgumentParser(prog="tools.SDISv2 publish")
        ap.add_argument("--dir", help="the catalog folder")
        ap.add_argument("--db", help="the synced table's database (master.db); none = this PC's local file only")
        ap.add_argument("--portal")
        a = ap.parse_args(rest)
        from .engine.catalog import Catalog, CatalogError
        from . import publishing
        cat = Catalog(Path(a.dir) if a.dir else None)
        try:
            r = publishing.publish(cat, Path(a.db) if a.db else None, portal=a.portal)
        except CatalogError as e:
            print(f"Refused: {e}")
            return 1
        finally:
            cat.close()
        print(f"{r['links']} link(s), {r['fields']} field(s) published"
              + (f"; table {r['table']}" if r["table"] else "; no synced database given: this PC's file only"))
        if r["withdrawn"]:
            print(f"withdrawn: {', '.join(r['withdrawn'])}")
        for f in r["lost"]:
            print(f"  LOST, not published: {f['name']} ({f['link']}): {f['why']}")
        print(f"local file: {r['local']['path']}")
        return 0
    if cmd == "sync-local":
        ap = argparse.ArgumentParser(prog="tools.SDISv2 sync-local")
        ap.add_argument("--db", required=True)
        ap.add_argument("--file", help="the local file (default <SDISv2 data>/sdis2_published.json)")
        a = ap.parse_args(rest)
        from . import published
        conn = sqlite3.connect(f"file:{Path(a.db).as_posix()}?mode=ro", uri=True)
        try:
            r = published.sync_local(conn, Path(a.file) if a.file else None)
        finally:
            conn.close()
        print(f"{r['links']} link(s); local file {'written' if r['written'] else 'already up to date'}")
        return 0
    if cmd == "read":
        ap = argparse.ArgumentParser(prog="tools.SDISv2 read", description="Read the published fields from "
                                     "reads / changelog files, as a PC would (values printed, never stored).")
        ap.add_argument("files", nargs="+")
        ap.add_argument("--published", help="a published file (default: this PC's)")
        ap.add_argument("--pan")
        ap.add_argument("--gstin")
        ap.add_argument("--json", action="store_true")
        a = ap.parse_args(rest)
        from . import published
        from .reader import FieldReader, read_files
        rd = FieldReader(published.load_local(Path(a.published) if a.published else None), log=False)
        if not rd.links:
            print("Nothing published on this PC yet (publish from the catalog, or give --published).")
            return 1
        client = {k: v for k, v in (("pan", a.pan), ("gstin", a.gstin)) if v}
        res = read_files(rd, [Path(f) for f in a.files], client)
        if a.json:
            print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
            return 0
        if not res:
            print("No read of a published link in these files.")
            return 1
        for r in res:
            head = f"[{r['file']}] {r['link']} session {r['session'] or '-'}"
            if r["variant"] is None:
                print(f"{head}\n  nothing read: {r['why']}")
                continue
            print(f"{head}\n  variant {r['variant']}: {len(r['values'])} field(s) read, {len(r['absent'])} absent, "
                  f"{r['ms']} ms")
            for k, v in r["values"].items():
                shown = "; ".join(f"#{c}: {x}" for c, x in v.items()) if isinstance(v, dict) else v
                print(f"    {k} = {shown}")
            for row in r["rows"]:
                print(f"  tracker row: {row['dataset_key']}")
        return 0
    if cmd == "changelog":
        from .engine import changelog
        return changelog.main(rest)
    if cmd == "process":
        from . import catalog_process
        return catalog_process.run(rest)
    print(f"unknown command {cmd!r}\n{__doc__}")
    return 2
