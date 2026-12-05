"""Synthetic office for the Sera Insights tests: clients with their own pace and habits."""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone

from core.insights import periods as P
from core.insights.dataset import Snapshot

GST_SVC, ITR_SVC = 1, 2
SERVICES = [{"id": GST_SVC, "name": "GST", "login_page_link": "https://services.gst.gov.in/services/login"},
            {"id": ITR_SVC, "name": "Income Tax", "login_page_link": "https://eportal.incometax.gov.in"}]


class SettingsDB:
    """get_setting / set_setting only (what learn.retrain and service.settings_of use)."""

    def __init__(self, **kw):
        self.s = {k: str(v) for k, v in kw.items()}

    def get_setting(self, key, default=None):
        return self.s.get(key, default)

    def set_setting(self, key, value):
        self.s[key] = value


def _iso(d: date, hour=10) -> str:
    return datetime(d.year, d.month, d.day, hour, 0, tzinfo=timezone.utc).isoformat()


def _label(end: date) -> str:
    fy = end.year if end.month >= 4 else end.year - 1
    import calendar
    return f"{calendar.month_name[end.month]} (FY {fy}-{(fy + 1) % 100:02d})"


def office(n_clients=60, months=18, today=date(2026, 12, 5), seed=7, forgetful_share=0.2):
    """A Snapshot of a synthetic office. Each client has a pace (days before the GSTR-3B deadline it
    usually files), a spread, and a 'forgetful' flag: forgetful clients slip often, get little
    attention, and slip mostly when the rest of the office is on time."""
    rnd = random.Random(seed)
    book = P.DeadlineBook([], 30)
    clients, events, attention = [], [], []
    last = P.last_complete_end(today, 1)
    first = P.shift_month(last, -(months - 1))
    traits = {}
    for i in range(n_clients):
        cid = 100 + i
        pan = f"ABCDE{1000 + i:04d}F"
        clients.append({"id": cid, "name": f"Client {i:02d}", "pan": pan, "gstins": [f"27{pan}1Z5"],
                        "service_ids": [GST_SVC]})
        traits[cid] = {"pace": rnd.choice([-12, -8, -5, -3, -1]), "spread": rnd.choice([1, 2, 3]),
                       "forgetful": rnd.random() < forgetful_share}
    for end in P.periods_between(first, last, 1):
        dl = book.deadline("GSTR3B", end)
        for c in clients:
            t = traits[c["id"]]
            key = f"GST:27{c['pan']}1Z5:GSTR3B:{end:%Y_%m}"
            fd = dl + timedelta(days=t["pace"] + rnd.randint(-t["spread"], t["spread"]))
            slip = t["forgetful"] and rnd.random() < 0.6
            if slip:
                fd = dl + timedelta(days=rnd.randint(3, 40))       # late, or past the 30-day close: missed
            start = fd - timedelta(days=rnd.randint(0, 3))
            # attention: autofills a few days before filing; forgetful clients get few
            n_att = 0 if (t["forgetful"] and rnd.random() < 0.7) else rnd.randint(1, 3)
            for _ in range(n_att):
                attention.append((_iso(start - timedelta(days=rnd.randint(0, 2))), "autofill", c["id"], GST_SVC))
            if start <= today:
                events.append({"dataset_key": key, "client_id": c["id"], "identity": f"27{c['pan']}1Z5",
                               "portal": "GST (GSTR-3B)", "form": "GSTR-3B", "period_label": _label(end),
                               "rank": 0, "at": _iso(start, 8), "at_source": "capture"})
            if fd <= today and (fd - dl).days <= 30:
                events.append({"dataset_key": key, "client_id": c["id"], "identity": f"27{c['pan']}1Z5",
                               "portal": "GST (GSTR-3B)", "form": "GSTR-3B", "period_label": _label(end),
                               "rank": 2, "at": _iso(fd), "at_source": "portal"})
    attention.sort()
    return Snapshot(today=today, events=events, tracker=[], clients=clients, services=SERVICES,
                    attention=attention, na=[], book=book), traits
