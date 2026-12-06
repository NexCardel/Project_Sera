"""
tools/SDISv2/tap.py - SDISv2 on SGT's page stream (Parts A and B together)
=========================================================================
SGT hands every page it read to its SDIS hook: `sdis.offer(hwnd, session_id, portal, url, title)`
(core/sgt/engine/reading.py), and gives it the capture worker's raw read with `sdis.set_reader(...)`
(core/sgt/router_link.py). SdisV2Tap has that same face, so it takes the v1 recorder's place:

  offer()   puts ONE job in a size-1 slot (a newer page replaces one not taken yet) and returns at once;
            it never blocks and never raises.
  thread    reads the page's raw view ONCE (UCW read_raw, else its own UIA read), drops a read over the
            budget, with no nodes, or whose window caption changed meanwhile (another tab was read), then
              1. records it: a changelog line in today's day file (recording.py, Part B);
              2. reads its fields when the link has published ones (reader.py, Part A), with the client
                 ids of the SGT session (client_of(session)), and hands the result to on_result.
            Each step is guarded: one failing never stops the other or the thread.

SGT stays the only writer: on_result(session, portal, link, result) is where SGT feeds the values to the
session's ContainerSession / tracker rows (reader.values_for_sgt gives them by field name). It is called
on the tap's thread.

Logs and stats hold counts and times only.
"""

import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, Optional, Tuple

from .engine.keys import page_link
from .reader import FieldReader
from .recording import ChangelogDayWriter

RECORD_VERSION = 1
BUDGET_S = 1.5

ClientOf = Callable[[str], Optional[Dict[str, Any]]]
OnResult = Callable[[str, str, str, Dict[str, Any]], None]


def browser_of(hwnd: int) -> str:
    """The window's process exe name without '.exe', lower case ('chrome', 'msedge'); '' when unknown."""
    import ctypes
    from ctypes import wintypes
    try:
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        kernel32 = ctypes.windll.kernel32
        hproc = kernel32.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
        if not hproc:
            return ""
        try:
            buff = ctypes.create_unicode_buffer(512)
            size = wintypes.DWORD(512)
            if not kernel32.QueryFullProcessImageNameW(hproc, 0, buff, ctypes.byref(size)):
                return ""
            name = buff.value.split("\\")[-1].lower()
        finally:
            kernel32.CloseHandle(hproc)
    except Exception:                                           # noqa: BLE001
        return ""
    return name[:-4] if name.endswith(".exe") else name


def window_title(hwnd: int) -> str:
    """The window's cached caption (never waits on a hung window); '' when it cannot be read."""
    import ctypes
    try:
        user32 = ctypes.windll.user32
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        buff = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buff, n + 1)
        return buff.value
    except Exception:                                           # noqa: BLE001
        return ""


class SdisV2Tap:
    def __init__(self, reader: Optional[FieldReader] = None, writer: Optional[ChangelogDayWriter] = None,
                 client_of: Optional[ClientOf] = None, on_result: Optional[OnResult] = None,
                 enabled: bool = True, record: bool = True, read_fields: bool = True,
                 budget_s: float = BUDGET_S, read_nodes: Optional[Callable[[int], Dict[str, Any]]] = None,
                 browser_of: Optional[Callable[[int], str]] = None,
                 window_title: Optional[Callable[[int], str]] = None) -> None:
        self.enabled = bool(enabled)
        self.record = bool(record)
        self.read_fields = bool(read_fields)
        self.budget_s = float(budget_s)
        self.reader = reader
        self.writer = writer if writer is not None else (ChangelogDayWriter() if record else None)
        self.client_of = client_of
        self.on_result = on_result
        self._read_nodes = read_nodes
        self._browser_of = browser_of or globals()["browser_of"]
        self._window_title = window_title or globals()["window_title"]
        self._uia: Optional[Tuple[Any, Any]] = None
        self._slot: Optional[Tuple[Any, ...]] = None
        self._started: Dict[str, str] = {}
        self._cond = threading.Condition()
        self._thread: Optional[threading.Thread] = None
        self.stats = {"offered": 0, "written": 0, "slow": 0, "empty": 0, "moved": 0, "replaced": 0,
                      "failed": 0, "record_failed": 0, "fields_read": 0, "no_variant": 0, "read_failed": 0}

    def set_reader(self, read_nodes: Optional[Callable[[int], Dict[str, Any]]]) -> None:
        """UCW: read pages through the capture worker (RemoteReader.read_raw), or None for this tap's own read."""
        self._read_nodes = read_nodes

    # ── SGT's side: never blocks, never raises ───────────────────────────────────
    def offer(self, hwnd: int, session: str, portal: str, url: str, title: str) -> None:
        try:
            if not self.enabled:
                return
            if not self.record and not self._wanted(url):
                return                                          # nothing to record or read: no UIA read either
            job =(hwnd, session, portal, url, title, self._caption(hwnd))
            with self._cond:
                self.stats["offered"] += 1
                if self._slot is not None:
                    self.stats["replaced"] += 1
                self._slot = job
                if self._thread is None:
                    self._start()
                self._cond.notify()
        except Exception:                                       # noqa: BLE001
            pass

    def _wanted(self, url: str) -> bool:
        """With recording off, a page is only worth a read when its link has published fields."""
        if not (self.read_fields and self.reader is not None and url):
            return False
        self.reader.reload()
        return self.reader.wants(page_link(url))

    def _caption(self, hwnd: int) -> str:
        try:
            return self._window_title(hwnd) or ""
        except Exception:                                       # noqa: BLE001
            return ""

    def _start(self) -> None:
        if self._read_nodes is None:
            import comtypes  # noqa: F401 - its first import CoInitializes the importing thread (see _own_read)
        self._thread = threading.Thread(target=self._run, name="sdis2-tap", daemon=True)
        self._thread.start()

    # ── the tap's thread ─────────────────────────────────────────────────────────
    def _run(self) -> None:
        while True:
            with self._cond:
                while self._slot is None:
                    self._cond.wait()
                job, self._slot = self._slot, None
            try:
                self.take(*job)
            except Exception:                                   # noqa: BLE001
                self.stats["failed"] += 1

    def _own_read(self, hwnd: int) -> Dict[str, Any]:
        if self._uia is None:
            import comtypes
            import comtypes.client
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            client = comtypes.client.GetModule("UIAutomationCore.dll")
            try:
                uia = comtypes.client.CreateObject(client.CUIAutomation8, interface=client.IUIAutomation)
            except Exception:                                   # noqa: BLE001
                uia = comtypes.client.CreateObject(client.CUIAutomation, interface=client.IUIAutomation)
            self._uia = (uia, client)
        from core.capture.uia_nodes import read_page_nodes_here
        return read_page_nodes_here(self._uia[0], self._uia[1], hwnd, raw_view=True)

    def take(self, hwnd: int, session: str, portal: str, url: str, title: str, caption: str = "",
             now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
        """One offered page: read, record, read its fields. Returns the record written (None when the read
        was dropped). Called on the tap's thread; tests call it directly."""
        t0 = time.perf_counter()
        try:
            read = self._read_nodes(hwnd) if self._read_nodes is not None else self._own_read(hwnd)
        except Exception:                                       # noqa: BLE001
            self.stats["failed"] += 1
            return None
        took = time.perf_counter() - t0
        if isinstance(read, dict) and isinstance(read.get("ms"), (int, float)):
            took = read["ms"] / 1000.0                          # UCW: the read's own time, not its wait in the lane
        if took > self.budget_s:
            self.stats["slow"] += 1
            return None
        docs = (read or {}).get("docs") or []
        if not any(docs):
            self.stats["empty"] += 1
            return None
        if caption and self._caption(hwnd) != caption:
            self.stats["moved"] += 1
            return None
        now = now or datetime.now()
        ts = now.isoformat(timespec="milliseconds")
        if session not in self._started:
            if len(self._started) >= 1000:
                self._started.clear()
            self._started[session] = ts
        link = page_link(url) if url else ""
        rec = {"v": RECORD_VERSION, "ts": ts, "started": self._started[session], "session": session or "",
               "portal": portal or "", "url": url or "", "link": link, "title": title or "",
               "browser": self._safe(self._browser_of, hwnd), "docs": docs}
        if self.record and self.writer is not None:
            try:
                self.writer.write(rec, now)
                self.stats["written"] += 1
            except Exception:                                   # noqa: BLE001
                self.stats["record_failed"] += 1
        if self.read_fields and self.reader is not None and link:
            self._read_fields(rec)
        return rec

    @staticmethod
    def _safe(fn: Callable[[int], str], hwnd: int) -> str:
        try:
            return fn(hwnd) or ""
        except Exception:                                       # noqa: BLE001
            return ""

    def _read_fields(self, rec: Dict[str, Any]) -> None:
        try:
            self.reader.reload()
            if not self.reader.wants(rec["link"]):
                return
            client = self.client_of(rec["session"]) if self.client_of else None
            res = self.reader.read(rec, rec["link"], client, rec["portal"], rec["session"], rec["browser"])
        except Exception:                                       # noqa: BLE001
            self.stats["read_failed"] += 1
            return
        if res["variant"] is None:
            self.stats["no_variant"] += 1
            return
        self.stats["fields_read"] += 1
        if self.on_result is not None:
            try:
                self.on_result(rec["session"], rec["portal"], rec["link"], res)
            except Exception:                                   # noqa: BLE001
                self.stats["read_failed"] += 1
