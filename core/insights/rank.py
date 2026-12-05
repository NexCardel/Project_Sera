"""core/insights/rank.py - Part E: one ordered list per portal, each entry with its reasons.

For every open client x form x period on a portal:

    window   opens when the client's own P(filed by today) - what should have happened by now at
             their normal pace - reaches `open_threshold`, or the deadline is `lead_days` away,
             whichever is first; closes when the return is submitted (an ITR then gets a "verify"
             entry while its 30-day e-verification window runs) or the period closes
    urgency  the larger of that P and how close the deadline is; past the deadline it keeps rising
    priority = urgency x (1 + forget_weight x P(slip))

A client appears once per portal (their most urgent form). Every entry carries at most two reasons
in plain words (blueprint rule 9: a score with no reason is a bug).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from . import periods as P
from .dataset import History, Ret
from .models import Model

VERIFY_SOON_DAYS = 10            # an unverified ITR is listed once this few days are left


@dataclass
class Entry:
    client_id: int
    service_id: int | None
    form: str
    period: str
    priority: float
    urgency: float
    p_should: float
    p_slip: float
    days_to_deadline: int
    reasons: list = field(default_factory=list)
    kind: str = "file"            # "file" | "verify"
    name: str = ""

    def to_json(self) -> dict:
        return {"client_id": self.client_id, "service_id": self.service_id, "form": self.form,
                "period": self.period, "priority": round(self.priority, 4), "urgency": round(self.urgency, 4),
                "p_should": round(self.p_should, 4), "p_slip": round(self.p_slip, 4),
                "days_to_deadline": self.days_to_deadline, "reasons": list(self.reasons), "kind": self.kind,
                "name": self.name}


def _days(n: int) -> str:
    return f"{n} day{'' if n == 1 else 's'}"


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def deadline_urgency(dtd: int, lead_days: int) -> float:
    if dtd < 0:
        return 1.0 + min(-dtd, 30) / 30.0
    if dtd >= lead_days:
        return 0.0
    return 1.0 - dtd / max(lead_days, 1)


def score_return(model: Model, hist: History, ret: Ret, day: date, with_reasons: bool = True) -> Entry | None:
    """The entry for one return as of `day`, or None when it is not in its window."""
    prm = model.params
    lead = int(prm.get("lead_days", 7))
    dtd = (ret.deadline - day).days
    label = f"{P.display_form(ret.form)} {P.period_text(ret.end, ret.span, ret.form)}"

    # an ITR submitted but not e-verified: its own entry while the 30-day window runs
    if ret.filed is not None and ret.filed <= day:
        if ret.form != "ITR" or (ret.verified is not None and ret.verified <= day):
            return None
        left = P.ITR_VERIFY_DAYS - (day - ret.filed).days
        if left > VERIFY_SOON_DAYS or left < -30:
            return None
        urg = 1.0 + max(0, VERIFY_SOON_DAYS - left) / VERIFY_SOON_DAYS * 0.5
        reasons = [f"ITR submitted, not e-verified · {_days(left)} left" if left >= 0
                   else f"ITR submitted, not e-verified · window closed {_days(-left)} ago"]
        return Entry(ret.client_id, ret.service_id, ret.form, label, urg, urg, 1.0, 0.0, dtd, reasons, "verify")

    if day > ret.close:
        return None
    pace = model.timing.pace_for(hist, ret, day)
    p_should = model.timing.cdf(ret, pace, day)
    du = deadline_urgency(dtd, lead)
    if p_should < float(prm.get("open_threshold", 0.5)) and du <= 0.0:
        return None
    p_slip = model.forget.predict(hist, ret, day)
    urgency = max(p_should, du)
    priority = urgency * (1.0 + float(prm.get("forget_weight", 1.0)) * p_slip)
    e = Entry(ret.client_id, ret.service_id, ret.form, label, priority, urgency, p_should, p_slip, dtd, kind="file")
    if with_reasons:
        e.reasons = reasons_for(model, hist, ret, day, pace, p_should, p_slip, dtd, label)
    return e


def reasons_for(model, hist, ret, day, pace, p_should, p_slip, dtd, label) -> list:
    cands = []                                   # (weight, text)
    rank_now = ret.rank_on(day)
    when = (f"due in {_days(dtd)}" if dtd > 0 else "due today" if dtd == 0 else f"overdue by {_days(-dtd)}")
    state = "not captured" if rank_now < 0 else "started, not submitted"
    cands.append((deadline_urgency(dtd, int(model.params.get("lead_days", 7))) + 0.01, f"{label} {state} · {when}"))
    if pace.n >= 2:
        usual = model.timing.expected_day(ret, pace)
        if usual is not None and usual < day:
            behind = (day - usual).days
            cands.append((p_should + 0.05, f"usually filed by the {_ordinal(usual.day)} · now {_days(behind)} behind"))
    if p_slip >= 0.35:
        f = hist.features(ret, day)
        quiet = f["attn_period"] == 0
        if f["missed_share"] >= f["late_share"] and f["missed_share"] > 0:
            what = "often missed"
        elif f["late_share"] > 0:
            what = "often filed late"
        else:
            what = "tends to slip"
        cands.append((p_slip, f"{what} · no activity this month" if quiet else what))
    cands.sort(key=lambda c: -c[0])
    return [t for _w, t in cands[:2]]


def rank_portals(model: Model, hist: History, rets: list[Ret], clients: list, day: date,
                 pause=None) -> dict:
    """service_id -> [Entry] ordered most urgent first, one entry per client. Only clients registered
    on that portal, only open (or verify-window) returns."""
    registered = {c["id"]: set(c.get("service_ids") or []) for c in clients}
    names = {c["id"]: c.get("name") or "" for c in clients}
    best: dict = {}
    for r in rets:
        if r.service_id is None or r.service_id not in registered.get(r.client_id, ()):
            continue
        if r.outcome not in (None,) and not (r.form == "ITR" and r.filed is not None and r.verified is None):
            continue
        if pause:
            pause()
        e = score_return(model, hist, r, day)
        if e is None:
            continue
        e.name = names.get(r.client_id, "")
        k = (r.service_id, r.client_id)
        if k not in best or e.priority > best[k].priority:
            best[k] = e
    out: dict = {}
    for (sid, _cid), e in best.items():
        out.setdefault(sid, []).append(e)
    for lst in out.values():
        lst.sort(key=lambda e: (-e.priority, e.days_to_deadline, e.client_id))
    return out
