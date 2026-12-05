"""core/insights/service.py - runs Sera Insights in the background and keeps the cache ready.

  every PC   builds its own dataset from the replicated data and scores today's lists with the
             champion model (app_settings `insights_model`) into an in-memory cache, mirrored to
             <Sera data>/insights_cache.json so a fresh start has a list before the first refresh
  admin PC   additionally runs the one-time backfill of filing_events and the monthly retrain
             (learn.retrain), as Sera Distill's mining does

A low-key daemon thread: a start-up delay, then a refresh every REFRESH_S (sooner after
`refresh_soon()`), with the ARN fixer's Throttle so a pass never takes more than about a quarter of
one core. The autofill path (hook.py) only ever reads the cache: a missing or stale cache means no
card, never a wait (blueprint rule 6). Any failure is logged and the app never notices.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import date
from pathlib import Path
from typing import Callable, Optional

CACHE_FILE = "insights_cache.json"
START_DELAY_S = 120.0
REFRESH_S = 30 * 60.0
CARD_MAX_DEFAULT = 4

_lock = threading.Lock()
_cache: dict = {}
_service: Optional["InsightsService"] = None


def settings_of(db) -> dict:
    def get(key, default):
        try:
            v = db.get_setting(key, None)
            return default if v in (None, "") else v
        except Exception:
            return default
    try:
        card_max = max(1, min(int(get("insights_card_max", CARD_MAX_DEFAULT)), 10))
    except (TypeError, ValueError):
        card_max = CARD_MAX_DEFAULT
    return {"enabled": str(get("insights_enabled", "auto")).lower(), "card_max": card_max}


def set_cache(data: dict) -> None:
    global _cache
    with _lock:
        _cache = data


def get_cache() -> dict:
    with _lock:
        return _cache


def load_cache_file(app_dir) -> None:
    """A fresh start: the last list this PC made, if it is from today."""
    try:
        data = json.loads((Path(app_dir) / CACHE_FILE).read_text(encoding="utf-8"))
        if data.get("day") == date.today().isoformat() and not get_cache():
            set_cache(data)
    except Exception:
        pass


def score_now(db, app_dir=None, today: date | None = None, pause=None, log: Callable = print) -> dict:
    """One scoring pass into the cache; returns the cache dict."""
    from . import learn
    from .dataset import History, build, load_snapshot
    from .models import Model
    from .rank import rank_portals

    snap = load_snapshot(db, today, app_dir)
    rets = build(snap)
    hist = History(rets, snap.attention)
    model = learn.load_champion(db) or Model.untrained()
    lists = rank_portals(model, hist, rets, snap.clients, snap.today, pause=pause)
    cfg = settings_of(db)
    data = {
        "day": snap.today.isoformat(),
        "generated_at": time.time(),
        "model_version": model.version,
        "beats_baseline": bool(model.beats_baseline),
        "enabled": cfg["enabled"],
        "card_max": cfg["card_max"],
        "portals": {str(sid): [e.to_json() for e in lst[:50]] for sid, lst in lists.items()},
    }
    set_cache(data)
    if app_dir:
        try:
            path = Path(app_dir) / CACHE_FILE
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(path)
        except Exception as e:
            log(f"[insights] cache file not written: {type(e).__name__}")
    return data


class InsightsService:
    def __init__(self, db, app_dir, log: Callable = print, is_admin: Optional[Callable[[], bool]] = None,
                 start_delay_s: float = START_DELAY_S, refresh_s: float = REFRESH_S):
        self.db, self.app_dir, self.log = db, Path(app_dir) if app_dir else None, log
        self._is_admin = is_admin
        self.start_delay_s, self.refresh_s = start_delay_s, refresh_s
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._force_retrain = False
        self.last_error = ""
        self.running = False

    def is_admin(self) -> bool:
        if self._is_admin is not None:
            return bool(self._is_admin())
        try:
            from sera_sync import admin as sync_admin
            return bool(sync_admin.is_admin_pc(self.app_dir))
        except Exception:
            return False

    def start(self) -> None:
        if self._thread is not None:
            return
        if self.app_dir:
            load_cache_file(self.app_dir)
        self._thread = threading.Thread(target=self._loop, name="sera-insights", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def refresh_soon(self, retrain: bool = False) -> None:
        self._force_retrain = self._force_retrain or retrain
        self._wake.set()

    def _loop(self) -> None:
        if self._stop.wait(self.start_delay_s):
            return
        while not self._stop.is_set():
            self.run_once()
            self._wake.wait(self.refresh_s)
            self._wake.clear()

    def run_once(self) -> None:
        from core.sdis.arn_autofix import Throttle
        pause = Throttle()
        self.running = True
        try:
            if self.is_admin():
                self._admin_pass(pause)
            score_now(self.db, self.app_dir, pause=pause, log=self.log)
            self.last_error = ""
        except Exception as e:                      # the app must never notice a failure here
            self.last_error = f"{type(e).__name__}: {e}"
            self.log(f"[insights] pass failed: {self.last_error}")
        finally:
            self.running = False

    def _admin_pass(self, pause) -> None:
        from . import learn
        from .dataset import build, load_snapshot
        n = self.db.backfill_filing_events(pause=pause)
        if n:
            self.log(f"[insights] backfill wrote {n} filing event(s)")
        snap = load_snapshot(self.db, app_dir=self.app_dir)
        force, self._force_retrain = self._force_retrain, False
        if force or learn.needs_retrain(self.db, build(snap), snap.today):
            learn.retrain(self.db, snap, pause=pause, force=force, log=self.log)


def start(db, app_dir, log: Callable = print) -> Optional[InsightsService]:
    """main.py: start the background service once."""
    global _service
    if _service is None:
        _service = InsightsService(db, app_dir, log=log)
        _service.start()
    return _service


def get() -> Optional[InsightsService]:
    return _service
