"""
tools/SDISv2/engine/catalog_server.py - ported from tools/pre_dev/class_diff/catalog_server.py
================================================================================================
Serves catalog_ui.html and a small JSON API over catalog.Catalog. Python's standard library only.

Local and private by construction:
  * it listens on 127.0.0.1 only;
  * a request whose Host is not this server's own address is refused (no DNS-rebinding page can reach it);
  * every API call must carry this run's random token (X-Catalog-Token, or ?t= for a download link). The
    token is written into the page this server serves, so only that page can call the API;
  * the API answers with no CORS header: another site's page cannot read it.
The page shows client values (the captures' texts) unless masked: they never leave this PC.

Long work (ingest, build all) runs as ONE background job at a time; the UI polls /api/job.

  GET  /                              the UI
  GET  /api/summary                   portals, links, counts, settings
  GET  /api/link/ID?mask=1            one link: picker page data, captures, fields, history
  POST /api/link/ID/build             rebuild one link (waits for it)
  POST /api/link/ID/field             save a field {front, name, label, vt, cards, mcl, tracker, was?,
                                        kind?: value | evidence, rules? (evidence.py), datasets?: [key]}
  POST /api/link/ID/field/delete      {front}
  POST /api/link/ID/meta              {name?, notes?, hidden?}
  POST /api/link/ID/try               every field read from every capture (offline)
  POST /api/link/ID/import            a fields.json document
  GET  /api/link/ID/export?t=TOKEN    the link's fields.json, as a download
  GET  /api/link/ID/ledger?front=&kind=&mask=1   the link's node ledger (ledger.py)
  GET  /api/fields?portal=ID          every field (of a portal)
  GET  /api/datasets?portal=ID        every dataset (of a portal), with its members
  POST /api/datasets/save             {id?, portal_id, name, consts?, notes?}
  POST /api/datasets/delete           {id}
  POST /api/datasets/members          {id, add?: [field id], remove?: [field id]}
  POST /api/ingest                    {paths: [...], recorder: bool, force: bool}  -> job
  POST /api/build                     {ids?: [...]} (default: every stale link)    -> job
  POST /api/export                    {portal?}                                    -> files written
  POST /api/publish                   {portal?}  -> published to every PC (Part D; the caller's publish step)
  POST /api/settings                  {sessions_are_clients: bool}
  GET  /api/job                       the current (or last) job
  GET  /api/recorder                  the recorder folder's new or grown day files (the Refresh button)
"""

import json
import logging
import re
import secrets
import sys
import threading
import time
import traceback
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent

from . import catalog as cat_mod                               # noqa: E402
from . import picker                                           # noqa: E402

log = logging.getLogger("sdis.catalog.server")
UI_FILE = HERE / "catalog_ui.html"
MAX_BODY = 20 * 1024 * 1024
LINK_POST = r"/api/link/(\d+)/(build|field|field/delete|meta|try|import)"
POST_ROUTE = re.compile(LINK_POST + r"|/api/(datasets/save|datasets/delete|datasets/members|ingest|build|export"
                        r"|publish|settings)")


class Jobs:
    """One background job at a time, with progress the UI can poll."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.cur: Dict[str, Any] = {"id": 0, "running": False}

    def start(self, kind: str, fn: Callable[[Callable[[int, int, str], None]], Any]) -> Dict[str, Any]:
        with self.lock:
            if self.cur.get("running"):
                raise cat_mod.CatalogError(f"a job is already running ({self.cur['kind']})")
            self.cur = {"id": self.cur["id"] + 1, "kind": kind, "running": True, "done": 0, "total": 0, "msg": "Starting",
                        "started": time.time(), "finished": None, "result": None, "error": None}
            job = self.cur

        def progress(done: int, total: int, msg: str) -> None:
            job.update(done=done, total=total, msg=msg)

        def run() -> None:
            try:
                job["result"] = fn(progress)
            except Exception as e:                       # noqa: BLE001 - reported to the UI
                log.warning("catalog job %s failed: %s", kind, traceback.format_exc())
                job["error"] = f"{type(e).__name__}: {e}"
            finally:
                job["running"] = False
                job["finished"] = time.time()
        threading.Thread(target=run, name=f"catalog-{kind}", daemon=True).start()
        return dict(job)

    def get(self) -> Dict[str, Any]:
        with self.lock:
            return dict(self.cur)


def make_handler(cat: cat_mod.Catalog, token: str, port: int, mask_default: bool,
                 publish: Optional[Callable[..., Dict[str, Any]]] = None):
    jobs = Jobs()
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "SDISCatalog/1"

        def log_message(self, fmt: str, *args: Any) -> None:       # quiet: the console is not a request log
            log.debug("%s %s", self.address_string(), fmt % args)

        # ---------------------------------------------------- plumbing

        def _send(self, code: int, body: bytes, ctype: str, extra: Optional[Dict[str, str]] = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj: Any, code: int = 200, extra: Optional[Dict[str, str]] = None) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"),
                       "application/json; charset=utf-8", extra)

        def _error(self, code: int, msg: str) -> None:
            self._json({"error": msg}, code)

        def _guard(self, api: bool) -> bool:
            if self.headers.get("Host", "") not in hosts:
                self._error(HTTPStatus.FORBIDDEN, "wrong host")
                return False
            if api:
                q = parse_qs(urlparse(self.path).query)
                got = self.headers.get("X-Catalog-Token") or (q.get("t") or [""])[0]
                if not secrets.compare_digest(got, token):
                    self._error(HTTPStatus.FORBIDDEN, "bad token: reload the page")
                    return False
            return True

        def _body(self) -> Dict[str, Any]:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise cat_mod.CatalogError("request too large")
            if not n:
                return {}
            d = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(d, dict):
                raise cat_mod.CatalogError("expected a JSON object")
            return d

        def _run(self, fn: Callable[[], None]) -> None:
            try:
                fn()
            except cat_mod.CatalogError as e:
                self._error(HTTPStatus.BAD_REQUEST, str(e))
            except (ValueError, KeyError) as e:
                self._error(HTTPStatus.BAD_REQUEST, f"{type(e).__name__}: {e}")
            except Exception as e:                       # noqa: BLE001
                log.warning("catalog request failed: %s", traceback.format_exc())
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, f"{type(e).__name__}: {e}")

        # ---------------------------------------------------- GET

        def do_GET(self) -> None:                        # noqa: N802
            u = urlparse(self.path)
            if u.path in ("/", "/index.html"):
                if not self._guard(False):
                    return
                html = UI_FILE.read_text(encoding="utf-8")
                boot = json.dumps({"token": token, "mask": mask_default, "vts": picker.VALUE_TYPES,
                                   "tracker": picker.tracker_targets(), "mcl": picker.MCL_DEFAULT,
                                   "sdis": picker.sdis_names()})
                html = html.replace("/*BOOT*/null", boot.replace("</", "<\\/"))
                self._send(200, html.encode("utf-8"), "text/html; charset=utf-8",
                           {"Content-Security-Policy": "default-src 'self'; script-src 'unsafe-inline'; "
                                                       "style-src 'unsafe-inline'; img-src data:; connect-src 'self'"})
                return
            if not u.path.startswith("/api/"):
                self._error(HTTPStatus.NOT_FOUND, "not found")
                return
            if not self._guard(True):
                return
            q = parse_qs(u.query)
            self._run(lambda: self._get(u.path, q))

        def _get(self, path: str, q: Dict[str, Any]) -> None:
            if path == "/api/summary":
                self._json(cat.summary())
                return
            if path == "/api/job":
                self._json(jobs.get())
                return
            if path == "/api/recorder":
                self._json(cat.recorder_pending())
                return
            if path == "/api/fields":
                pid = (q.get("portal") or [None])[0]
                self._json({"fields": cat.fields(portal_id=int(pid) if pid else None)})
                return
            if path == "/api/datasets":
                pid = (q.get("portal") or [None])[0]
                self._json({"datasets": cat.datasets(int(pid) if pid else None)})
                return
            m = re.fullmatch(r"/api/link/(\d+)", path)
            if m:
                self._json(cat.link_view(int(m.group(1)), (q.get("mask") or ["0"])[0] == "1"))
                return
            m = re.fullmatch(r"/api/link/(\d+)/ledger", path)
            if m:
                self._json(cat.ledger(int(m.group(1)), (q.get("front") or [None])[0], (q.get("kind") or [None])[0],
                                      (q.get("mask") or ["0"])[0] == "1"))
                return
            m = re.fullmatch(r"/api/link/(\d+)/export", path)
            if m:
                doc = cat.export_doc(int(m.group(1)))
                name = f"fields_{cat.link_row(int(m.group(1)))['slug']}.json"
                self._send(200, json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8"),
                           "application/json; charset=utf-8", {"Content-Disposition": f'attachment; filename="{name}"'})
                return
            if POST_ROUTE.fullmatch(path):               # a POST-only route asked by GET: say so, not "not found"
                self._json({"error": "use POST for " + path}, HTTPStatus.METHOD_NOT_ALLOWED, {"Allow": "POST"})
                return
            self._error(HTTPStatus.NOT_FOUND, "not found")

        # ---------------------------------------------------- POST

        def do_POST(self) -> None:                       # noqa: N802
            u = urlparse(self.path)
            if not self._guard(True):
                return
            self._run(lambda: self._post(u.path, self._body()))

        def _post(self, path: str, b: Dict[str, Any]) -> None:
            m = re.fullmatch(LINK_POST, path)
            if m:
                lid, act = int(m.group(1)), m.group(2)
                if act == "build":
                    if jobs.get().get("running"):
                        raise cat_mod.CatalogError("wait for the running job to finish")
                    self._json(cat.build_link(lid))
                elif act == "field":
                    self._json({"field": cat.save_field(lid, b)})
                elif act == "field/delete":
                    self._json({"deleted": cat.delete_field(lid, str(b.get("front") or ""))})
                elif act == "meta":
                    cat.update_link(lid, b.get("name"), b.get("notes"), b.get("hidden"))
                    self._json({"ok": True})
                elif act == "try":
                    self._json(cat.try_fields(lid))
                elif act == "import":
                    self._json(cat.import_fields(lid, b.get("doc") or b))
                return
            if path == "/api/datasets/save":
                self._json({"dataset": cat.save_dataset(b)})
                return
            if path == "/api/datasets/delete":
                self._json({"deleted": cat.delete_dataset(int(b.get("id") or 0))})
                return
            if path == "/api/datasets/members":
                self._json({"dataset": cat.set_dataset_members(int(b.get("id") or 0), b.get("add") or [],
                                                               b.get("remove") or [])})
                return
            if path == "/api/ingest":
                paths = [Path(p.strip().strip('"')) for p in (b.get("paths") or []) if str(p).strip()]
                if b.get("recorder"):
                    paths.append(cat_mod.recorder_dir())
                missing = [str(p) for p in paths if not p.exists()]
                if missing:
                    raise cat_mod.CatalogError("not found: " + "; ".join(missing))
                if not paths:
                    raise cat_mod.CatalogError("nothing to add: give a file or folder, or tick the recorder folder")
                force = bool(b.get("force"))
                self._json(jobs.start("ingest", lambda p: cat.ingest(paths, force, p)))
                return
            if path == "/api/build":
                ids = [int(x) for x in b["ids"]] if b.get("ids") else None
                self._json(jobs.start("build", lambda p: cat.build_all(ids, p)))
                return
            if path == "/api/export":
                self._json(cat.export(None, b.get("portal") or None))
                return
            if path == "/api/publish":
                if publish is None:
                    raise cat_mod.CatalogError("publishing is not set up for this catalog")
                self._json(publish(cat, portal=b.get("portal") or None))
                return
            if path == "/api/settings":
                if "sessions_are_clients" in b:
                    n = cat.set_sessions_are_clients(bool(b["sessions_are_clients"]))
                    self._json({"stale": n})
                    return
                raise cat_mod.CatalogError("unknown setting")
            self._error(HTTPStatus.NOT_FOUND, "not found")

    return Handler


def make_server(folder: Optional[Path], port: int = 8765, mask: bool = False,
                publish: Optional[Callable[..., Dict[str, Any]]] = None):
    """(server, catalog, token, url). port 0 picks a free port. publish(cat, portal=...): the Publish
    button's step (tools/SDISv2/publishing.publish, with its target), or None."""
    cat = cat_mod.Catalog(folder)
    token = secrets.token_urlsafe(24)
    srv = ThreadingHTTPServer(("127.0.0.1", port), None)          # bind first: port 0 -> the real port
    real = srv.server_address[1]
    srv.RequestHandlerClass = make_handler(cat, token, real, mask, publish)
    srv.daemon_threads = True
    return srv, cat, token, f"http://127.0.0.1:{real}/"


def serve(folder: Optional[Path] = None, port: int = 8765, open_browser: bool = True, mask: bool = False,
          publish: Optional[Callable[..., Dict[str, Any]]] = None) -> int:
    try:
        srv, cat, _, url = make_server(folder, port, mask, publish)
    except OSError as e:
        print(f"Cannot listen on 127.0.0.1:{port} ({e}). Is the catalog already open? Try --port {port + 1}.")
        return 1
    print(f"SDISv2 catalog: {url}\n  folder {cat.folder}\n  Ctrl+C to stop.")
    if open_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        srv.server_close()
        cat.close()
    return 0


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="The SDIS catalog UI (pre-dev, not in the app).")
    ap.add_argument("--dir")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--mask", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)
    raise SystemExit(serve(Path(a.dir) if a.dir else None, a.port, not a.no_open, a.mask))
