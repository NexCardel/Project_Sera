"""
core/sdis2_bridge.py - SDISv2's published fields and catalog, wired into the app
================================================================================
Blueprint: docs/Blueprint/sdis-v2-production-blueprint.md, Part D. The engine is tools/SDISv2.

  refresh(db)      every PC, at start and after a sync brings sdis2_published: the synced table's live
                   rows -> <SDISv2 data>/sdis2_published.json, which the SGT tap's field reader loads.
                   On the admin PC the local file is the publisher's own (the catalog writes it), so it
                   is first taken into the table (import_local) and only then written back.
  import_local(db) admin PC: the local file -> the synced table (new and changed links written, links no
                   longer in the file withdrawn). master.db / rawPayload.db are encrypted, so the catalog
                   process never opens them: its Publish writes the local file and the app does this.
  CatalogHost      admin PC: the catalog web UI in a child process (python -m tools.SDISv2 catalog serve,
                   or the frozen app's --sdis2-serve), on a free 127.0.0.1 port with a per-run token; while
                   it runs, a change of the local file is taken into the table.

Structure only goes into the table: tools/SDISv2/published.py keeps no client value.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parents[1]
SERVE_FLAG = "--sdis2-serve"            # the frozen app's flag: tools.SDISv2.cli catalog serve
POLL_S = 2.0


def _is_admin(db) -> bool:
    try:
        return bool(db.is_admin_pc())
    except Exception:
        return False


def import_local(db, path: Optional[Path] = None) -> Optional[Dict[str, int]]:
    """Admin PC: the local published file into the synced table. None when there is no file (a fresh or
    restored PC must never withdraw what is published because its file is missing)."""
    from tools.SDISv2 import published
    p = Path(path) if path else published.local_path()
    if not p.exists():
        return None
    docs = published.load_local(p)
    with db._connect_raw() as conn:
        published.ensure_table(conn)
        live = published.read_rows(conn)
        gone = sorted(link for link in live if link not in docs)
        return published.publish_rows(conn, docs.values(), gone)


def refresh(db, path: Optional[Path] = None) -> Dict[str, Any]:
    """Every PC: the synced table -> the local file the reader loads (admin PC: the file -> the table first)."""
    from tools.SDISv2 import published
    out: Dict[str, Any] = {}
    if _is_admin(db):
        out["imported"] = import_local(db, path)
    with db._connect_raw() as conn:
        out.update(published.sync_local(conn, Path(path) if path else None))
    return out


class CatalogHost:
    """The catalog UI's child process on the admin PC (one per app run)."""

    def __init__(self, db, local_file: Optional[Path] = None) -> None:
        self.db = db
        self.local_file = local_file
        self.proc: Optional[subprocess.Popen] = None
        self.url: str = ""
        self._watch: Optional[threading.Thread] = None
        self.imports = 0
        self.last_error = ""

    @staticmethod
    def command(port: int = 0) -> List[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, SERVE_FLAG, "--port", str(port)]
        return [sys.executable, "-m", "tools.SDISv2", "catalog", "serve", "--port", str(port)]

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def open(self) -> None:
        """Start the catalog (it opens the browser itself), or show it again when it already runs."""
        if self.running:
            if self.url:
                webbrowser.open(self.url)
            return
        import os
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        self.url = ""
        self.proc = subprocess.Popen(self.command(), cwd=str(REPO), env=env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=self._read, args=(self.proc,), name="sdis2-catalog-out", daemon=True).start()
        self._watch = threading.Thread(target=self._watch_file, args=(self.proc,), name="sdis2-publish-watch",
                                       daemon=True)
        self._watch.start()

    def _read(self, proc: subprocess.Popen) -> None:
        """The child prints "SDISv2 catalog: <url>" once; kept so the menu can show the page again."""
        try:
            for raw in proc.stdout:
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("SDISv2 catalog:"):
                    self.url = line.split(":", 1)[1].strip()
        except Exception:
            pass

    def _stamp(self):
        from tools.SDISv2 import published
        p = Path(self.local_file) if self.local_file else published.local_path()
        try:
            st = p.stat()
            return (st.st_size, st.st_mtime_ns)
        except OSError:
            return None

    def _watch_file(self, proc: subprocess.Popen) -> None:
        """While the catalog runs (and once after it ends): a Publish there (the local file changed) is taken
        into the synced table."""
        seen = self._stamp()
        while True:
            alive = proc.poll() is None
            now = self._stamp()
            if now is not None and now != seen:
                seen = now
                try:
                    import_local(self.db, self.local_file)
                    self.imports += 1
                except Exception as e:
                    self.last_error = f"{type(e).__name__}: {e}"
                    print(f"[SDISv2] published file not taken into the synced table: {type(e).__name__}")
            if not alive:
                return
            time.sleep(POLL_S)

    def stop(self) -> None:
        if self.running:
            try:
                self.proc.terminate()
            except Exception:
                pass


_HOST: Optional[CatalogHost] = None


def catalog_host(db) -> CatalogHost:
    """The app's one catalog host (stopped at exit)."""
    global _HOST
    if _HOST is None:
        import atexit
        _HOST = CatalogHost(db)
        atexit.register(_HOST.stop)
    return _HOST
