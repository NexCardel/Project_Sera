"""core/insights/hook.py - where the autofill path meets Sera Insights (Part G step 1).

`notify_autofill(kind, client_id, service_id)` is called where an autofill is already audit-logged
(Client Detail's autofill / autofill_extension / manual_assist / manual_copy, and SCA's fill). It
reads the ready cache and returns at once: never a database read, never a wait (rule 6). The list
it picks - the other clients on the SAME portal that need attention now (rule 1) - is kept for a
moment so the card shown with the autofill card can take it (`take`).

Nothing to show (cache cold or stale, Insights off, model not yet better than the baseline, no
entries) means an empty list and no card.
"""
from __future__ import annotations

import threading
import time
from datetime import date

from . import service

PENDING_S = 120.0
KINDS = ("autofill", "autofill_extension", "manual_assist", "manual_copy", "sca_autofill", "sca_widget")

_lock = threading.Lock()
_pending: dict = {}           # client_id -> (monotonic, service_id, entries, kind)


def allowed(cache: dict) -> bool:
    """insights_enabled: 'auto' (default) shows the card once the model beats the baseline (Part F
    step 6); '1'/'on' always; '0'/'off' never."""
    mode = str(cache.get("enabled") or "auto").lower()
    if mode in ("0", "off", "false", "no"):
        return False
    if mode in ("1", "on", "true", "yes"):
        return True
    return bool(cache.get("beats_baseline"))


def entries_for(service_id, exclude_client=None, cache: dict | None = None) -> list[dict]:
    cache = service.get_cache() if cache is None else cache
    if not cache or service_id is None or cache.get("day") != date.today().isoformat() or not allowed(cache):
        return []
    lst = (cache.get("portals") or {}).get(str(service_id)) or []
    limit = int(cache.get("card_max") or service.CARD_MAX_DEFAULT)
    out = []
    for e in lst:                                  # stops as soon as the card is full
        if e.get("client_id") != exclude_client and e.get("reasons"):
            out.append(dict(e))
            if len(out) >= limit:
                break
    return out


def notify_autofill(kind: str, client_id, service_id) -> list[dict]:
    """Never raises, never waits. Returns the entries for the card (possibly empty)."""
    try:
        entries = entries_for(service_id, client_id)
        with _lock:
            _pending[client_id] = (time.monotonic(), service_id, entries, kind)
            for cid in [c for c, v in _pending.items() if time.monotonic() - v[0] > PENDING_S]:
                _pending.pop(cid, None)
        return entries
    except Exception:
        return []


def take(client_id, service_id) -> list[dict]:
    """The list for the card under this client's autofill card: what notify_autofill picked if it
    is fresh and for this portal, otherwise read from the cache now."""
    with _lock:
        p = _pending.pop(client_id, None)
    if p is not None and time.monotonic() - p[0] <= PENDING_S and (service_id is None or p[1] == service_id):
        return p[2]
    try:
        return entries_for(service_id, client_id)
    except Exception:
        return []
