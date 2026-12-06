"""
tools/SDISv2/catalog_process.py - the catalog's heavy work in a child process (blueprint Part C, admin PC)
==========================================================================================================
Ingest (the pushed day files: changelogs replayed, full reads, capture files) and build (maxPage fold,
ledger, eviction past KEEP_FULL, fields resolved again) run here, never in the app's process: the way v1's
miner ran (the retired core/sdis/miner_client.py + mine_process.py), with no window.

The child writes one JSON line per step to stdout:
    {"progress": [done, total, "message"]}            while it works
    {"result": "ok" | "failed", "ingest": {...}, "build": {...}, "error": "..."}    once, at the end
Counts and link names only: never a page value.

    python -m tools.SDISv2.catalog_process [--dir FOLDER] [--ingest PATH ...] [--recorder] [--build] [--rebuild]

CatalogClient (the app's side) starts it and turns its lines into on_progress / on_done, ON ITS READER
THREAD (a Qt caller passes them on through a signal). cancel() ends the child: the catalog commits each
file and each link in its own transaction, so a cancelled run loses nothing already done and the next run
carries on (a file already taken in is skipped, a built link is not stale).

The child's stderr (a traceback, when it crashes) goes to ERR_LOG in the SDISv2 data folder, one run per
file (each run starts it again). The admin PC only: the catalog already holds client data there. When the
child ends with no result, on_done's error carries the log's last line and where the log is.
"""

import argparse
import json
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
FROZEN_FLAG = "--sdis2-catalog"       # the frozen app's flag that runs run() (main.py hands argv over)
ERR_LOG = "catalog_process.log"       # the last run's stderr


def err_log_path() -> Path:
    from .engine import paths
    return paths.data_dir() / ERR_LOG


def last_error_line(p: Path, limit: int = 65536) -> str:
    """The last non-empty line of the log (a traceback's last line names the error); "" when none."""
    try:
        with open(p, "rb") as f:
            size = f.seek(0, 2)
            f.seek(max(0, size - limit))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return ""
    lines = [x.strip() for x in tail.splitlines() if x.strip()]
    return lines[-1] if lines else ""


def _emit(obj: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")
    sys.stdout.flush()


def run(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="SDISv2 catalog: ingest and build in a child process.")
    ap.add_argument("--dir", help="the catalog folder (default <SDISv2 data>/catalog)")
    ap.add_argument("--ingest", nargs="*", default=[], help="capture sources: day files, folders")
    ap.add_argument("--recorder", action="store_true", help="also the recorder's capture folder on this PC")
    ap.add_argument("--build", action="store_true", help="build every stale link after the ingest")
    ap.add_argument("--rebuild", action="store_true", help="with --build: start each maxPage again (refused "
                                                           "for a link whose captures were evicted)")
    a = ap.parse_args(argv)
    from .engine import catalog as cat_mod
    out: Dict[str, Any] = {"result": "ok"}
    try:
        cat = cat_mod.Catalog(Path(a.dir) if a.dir else None)
    except Exception as e:                      # noqa: BLE001 - reported, never a traceback with paths in it
        _emit({"result": "failed", "error": f"{type(e).__name__}: {e}"})
        return 2

    def progress(done: int, total: int, msg: str) -> None:
        _emit({"progress": [done, total, msg]})
    try:
        paths = [Path(p) for p in a.ingest] + ([cat_mod.recorder_dir()] if a.recorder else [])
        if paths:
            out["ingest"] = cat.ingest([p for p in paths if p.exists()], progress=progress)
        if a.build:
            out["build"] = cat.build_all(progress=progress, rebuild=a.rebuild)
        if (out.get("ingest") or {}).get("failed") or (out.get("build") or {}).get("failed"):
            out["result"] = "failed"
    except Exception as e:                      # noqa: BLE001
        out = {"result": "failed", "error": f"{type(e).__name__}: {e}", **{k: v for k, v in out.items() if k != "result"}}
    finally:
        cat.close()
    _emit(out)
    return 0 if out["result"] == "ok" else 2


class CatalogClient:
    """Starts the catalog child and reads its lines. One run at a time."""

    def __init__(self, on_progress: Optional[Callable[[int, int, str], None]] = None,
                 on_done: Optional[Callable[[Dict[str, Any]], None]] = None) -> None:
        self.on_progress = on_progress
        self.on_done = on_done
        self.proc: Optional[subprocess.Popen] = None
        self._reader: Optional[threading.Thread] = None
        self._cancelled = False
        self.err_log: Optional[Path] = None

    @staticmethod
    def command(folder: Optional[Path] = None, ingest: Optional[List[Path]] = None, recorder: bool = False,
                build: bool = True, rebuild: bool = False) -> List[str]:
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, FROZEN_FLAG]
        else:
            cmd = [sys.executable, "-m", "tools.SDISv2.catalog_process"]
        if folder:
            cmd += ["--dir", str(folder)]
        if ingest:
            cmd += ["--ingest"] + [str(p) for p in ingest]
        if recorder:
            cmd.append("--recorder")
        if build:
            cmd.append("--build")
        if rebuild:
            cmd.append("--rebuild")
        return cmd

    @property
    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, folder: Optional[Path] = None, ingest: Optional[List[Path]] = None, recorder: bool = False,
              build: bool = True, rebuild: bool = False) -> None:
        if self.running:
            raise RuntimeError("the catalog is already running")
        self._cancelled = False
        err = subprocess.DEVNULL
        self.err_log = None
        try:
            lp = err_log_path()
            lp.parent.mkdir(parents=True, exist_ok=True)
            err = open(lp, "wb")
            self.err_log = lp
        except OSError:
            pass
        try:
            self.proc = subprocess.Popen(
                self.command(folder, ingest, recorder, build, rebuild), cwd=str(REPO),
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        finally:
            if err is not subprocess.DEVNULL:
                err.close()                       # the child holds its own handle
        self._reader = threading.Thread(target=self._read, args=(self.proc,), name="sdis2-catalog", daemon=True)
        self._reader.start()

    def cancel(self) -> None:
        self._cancelled = True
        if self.running:
            self.proc.kill()

    def wait(self, timeout: Optional[float] = None) -> bool:
        """True when the child ended and its last line was handled."""
        if self._reader is None:
            return True
        self._reader.join(timeout)
        return not self._reader.is_alive()

    def _read(self, proc: subprocess.Popen) -> None:
        done: Optional[Dict[str, Any]] = None
        for raw in proc.stdout:
            try:
                msg = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if "progress" in msg and self.on_progress:
                try:
                    self.on_progress(*msg["progress"])
                except Exception:                   # noqa: BLE001
                    pass
            elif "result" in msg:
                done = msg
        proc.wait()
        if done is None:
            err = ""
            if not self._cancelled:
                err = f"the catalog process ended ({proc.returncode})"
                if self.err_log is not None:
                    last = last_error_line(self.err_log)
                    err += (f": {last}" if last else "") + f" (log: {self.err_log})"
            done = {"result": "cancelled" if self._cancelled else "failed", "error": err}
        if self.on_done:
            try:
                self.on_done(done)
            except Exception:                       # noqa: BLE001
                pass


if __name__ == "__main__":
    raise SystemExit(run())
