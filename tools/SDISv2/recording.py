"""
tools/SDISv2/recording.py - every read kept, as a changelog (blueprint Part B)
==============================================================================
The recorder's day file keeps its name and place (<Sera data>/sdis_capture/sdis_YYYY-MM-DD.jsonl, pushed
to the admin PC as before), but each line is a CHANGELOG line (engine/changelog.py) instead of the full
read: the first read of a thread (one session on one page link) in full, every later one as what changed.
Replaying the file gives back every read exactly. Measured on the Oct staff-PC days: 314.7 MB -> 30.4 MB.

  * one line per read: a cut-off last line (a crash) is cut off when the file is opened again, so the
    next line never lands glued to it; the replay skips such a line and never breaks the reads before it;
  * a restart carries on: the day's file is counted (ChangelogWriter.load, no replay, so it is quick),
    and each thread's next read is written in full as a new "base";
  * the folder's size cap is checked when a day file opens and every CAP_EVERY writes, not every read;
  * a day file that already holds FULL reads (written before this change) is never mixed: the changelog
    goes to sdis_YYYY-MM-DD.v2.jsonl beside it for the rest of that day;
  * past the size cap the oldest files are deleted, never the one being written (as the recorder does).

The catalog reads both kinds (engine/changelog.reads_of_file tells them apart by their first line).
"""

import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from .engine import paths
from .engine.changelog import ChangelogWriter, is_changelog_line

FILE_PREFIX = "sdis_"
FILE_SUFFIX = ".jsonl"
V2_SUFFIX = ".v2.jsonl"
CAP_BYTES = 500 * 1024 * 1024
CAP_EVERY = 500                 # the folder's size is checked when a day file opens and every CAP_EVERY writes


def cut_partial_tail(p: Path) -> int:
    """A file that does not end in a newline lost its last line mid-write (a crash): cut that partial line
    off, so the next line starts clean. Returns the bytes cut (0 when the file ended cleanly)."""
    try:
        with open(p, "r+b") as f:
            size = f.seek(0, 2)
            if size == 0:
                return 0
            f.seek(size - 1)
            if f.read(1) == b"\n":
                return 0
            pos, keep = size, 0
            while pos > 0:                        # find the last newline, reading back in blocks
                step = min(65536, pos)
                pos -= step
                f.seek(pos)
                k = f.read(step).rfind(b"\n")
                if k >= 0:
                    keep = pos + k + 1
                    break
            f.truncate(keep)
            return size - keep
    except OSError:
        return 0


def default_dir() -> Path:
    """The recorder's capture folder (<Sera data>/sdis_capture): the folder the push (Part P) ships."""
    return paths.sera_dir() / "sdis_capture"


def _first_line_kind(p: Path) -> Optional[str]:
    """"log" / "reads" by the file's first whole line; None when the file is empty or missing."""
    import json
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                try:
                    o = json.loads(line)
                except ValueError:
                    continue
                return "log" if is_changelog_line(o) else "reads"
    except OSError:
        return None
    return None


class ChangelogDayWriter:
    """Appends reads to today's day file as changelog lines. Thread safe (one lock); write() never raises
    to its caller's caller: the recorder counts a failed write."""

    def __init__(self, directory: Optional[Path] = None, cap_bytes: int = CAP_BYTES):
        self._directory = Path(directory) if directory is not None else None
        self.cap_bytes = int(cap_bytes)
        self._lock = threading.Lock()
        self._day: Optional[str] = None
        self._path: Optional[Path] = None
        self._writer: Optional[ChangelogWriter] = None
        self.stats = {"written": 0, "bytes": 0, "failed": 0}

    @property
    def directory(self) -> Path:
        if self._directory is None:
            self._directory = default_dir()
        return self._directory

    def path_for(self, day: str) -> Path:
        """The changelog file of a day: sdis_<day>.jsonl, or .v2.jsonl when that file already holds full reads."""
        base = self.directory / f"{FILE_PREFIX}{day}{FILE_SUFFIX}"
        return base.with_name(f"{FILE_PREFIX}{day}{V2_SUFFIX}") if _first_line_kind(base) == "reads" else base

    def _open_day(self, day: str) -> None:
        self._day = day
        self._path = self.path_for(day)
        self._writer = ChangelogWriter()
        if self._path.exists():
            cut_partial_tail(self._path)          # a crash mid-line: never glue the next line onto it
            with open(self._path, encoding="utf-8") as f:
                self._writer.load(f)              # a restart: carry on the numbering (counts only, quick)

    def write(self, rec: Dict[str, Any], when: Optional[datetime] = None) -> Path:
        """Append one full read ({..., "docs": [...]}) as its changelog line. Returns the file written."""
        day = (when or datetime.now()).strftime("%Y-%m-%d")
        with self._lock:
            opened = day != self._day or self._writer is None
            if opened:
                self.directory.mkdir(parents=True, exist_ok=True)
                self._open_day(day)
            line = self._writer.line(rec)
            with open(self._path, "a", encoding="utf-8", newline="\n") as f:
                f.write(line)
            self.stats["written"] += 1
            self.stats["bytes"] += len(line.encode("utf-8"))
            path = self._path
            check_cap = opened or self.stats["written"] % CAP_EVERY == 0
        if check_cap:
            self._cap(path)
        return path

    def _cap(self, keep: Path) -> None:
        """Deletes the oldest day files while the folder is over cap_bytes (never `keep`)."""
        files = []
        for p in self.directory.glob(f"{FILE_PREFIX}*{FILE_SUFFIX}"):
            try:
                files.append((p.name, p, p.stat().st_size))
            except OSError:
                pass
        total = sum(size for _n, _p, size in files)
        for _name, p, size in sorted(files):        # file names sort by day
            if total <= self.cap_bytes:
                break
            if p == keep:
                continue
            try:
                p.unlink()
                total -= size
            except OSError:
                pass
