"""core/insights/periods.py - forms, periods and deadlines for Sera Insights.

A period is identified by its END: the first day of the last month it covers (the strip's and the
LTT sheet's `period_key`). Deadlines always come from the LTT form rules (core/ltt/rules.py), the
one source of due dates; Insights never keeps its own table. A form with no rule falls back to the
rule's own suggested default for that family, so a fresh office still gets sensible dates.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone

from core.ltt.feed import entry_form, parse_period
from core.ltt.monthly import ANNUAL_FORMS, is_gst_form, period_key
from core.ltt.rules import DEFAULT_RULES, FormRule, canon, form_matches

_CANON_FIX = {"GSTRIA": "GSTR1A", "GSTR38": "GSTR3B"}
_NOT_FORMS = {"", "PORTAL", "GSTPORTAL", "INCOMETAXPORTAL", "INCOMETAX", "GST", "GSTRETURN", "GSTRETURNS",
              "GSTRETURNSCALENDAR", "GSTSUBMISSION", "DASHBOARD", "RETURNSDASHBOARD", "TRACKRETURNSTATUS"}

ITR_VERIFY_DAYS = 30          # an ITR must be e-verified within 30 days of submission
DEFAULT_GRACE_DAYS = 30       # a period closes this long after its deadline (late filings still count)


def model_form(portal: str = "", form: str = "") -> str:
    """The form a return is modelled under: 'GSTR3B', 'GSTR1', ...; every ITR-n is one 'ITR'
    (a client moving from ITR-1 to ITR-4 is the same yearly duty). '' when it names no return."""
    key = canon(entry_form({"portal": portal or ""})) if portal and "(" in str(portal) else ""
    if not key or key in _NOT_FORMS:
        key = canon(form or "")
    key = _CANON_FIX.get(key, key)
    if key.startswith("ITR"):
        return "ITR"
    if key in _NOT_FORMS:
        return ""
    return key


def display_form(form: str) -> str:
    """GSTR3B -> GSTR-3B, CMP08 -> CMP-08, ITR -> ITR."""
    if form.startswith("GSTR") and len(form) > 4:
        return f"GSTR-{form[4:]}"
    if form.startswith("CMP") and len(form) > 3:
        return f"CMP-{form[3:]}"
    return form


def is_annual(form: str) -> bool:
    return form.startswith(ANNUAL_FORMS)


def period_end(label: str, form: str) -> date | None:
    return period_key(label or "", form)


def span_of(label: str, form: str) -> int:
    """Months the period covers: 1, 3 or 12."""
    if is_annual(form):
        return 12
    months, _fy = parse_period(label, form.startswith("ITR"))
    return 3 if len(months) == 3 else 1


def shift_month(d: date, months: int) -> date:
    n = d.year * 12 + d.month - 1 + months
    return date(n // 12, n % 12 + 1, 1)


def snap(end: date, span: int) -> date:
    """The last period end of this cadence at or before `end` (quarters end Jun / Sep / Dec / Mar)."""
    if span == 3:
        return shift_month(end, -(end.month % 3))
    if span == 12:
        return date(end.year if end.month >= 3 else end.year - 1, 3, 1)
    return end


def month_last_day(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def period_text(end: date, span: int, form: str) -> str:
    abbr = calendar.month_abbr
    if span == 12:
        if form.startswith("ITR"):
            return f"AY {end.year % 100:02d}-{(end.year + 1) % 100:02d}"
        return f"FY {(end.year - 1) % 100:02d}-{end.year % 100:02d}"
    if span == 3:
        start = shift_month(end, -2)
        return f"{abbr[start.month]}–{abbr[end.month]} {end.year % 100:02d}"
    return f"{abbr[end.month]} {end.year % 100:02d}"


def local_day(iso) -> date | None:
    """A stored instant (UTC ISO) as the office's local date."""
    s = str(iso or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s.replace(" ", "T", 1) if "T" not in s and " " in s else s)
    except ValueError:
        try:
            return date.fromisoformat(s[:10])
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone().date()


class DeadlineBook:
    """Deadlines of every form from the LTT rules, memoised per (form, period end)."""

    def __init__(self, rules: list[FormRule] | None = None, grace_days: int = DEFAULT_GRACE_DAYS):
        self.rules = [r for r in (rules or []) if not r.problem()]
        self.grace_days = max(0, int(grace_days))
        self._memo: dict = {}
        self._rule_memo: dict = {}

    def rule_for(self, form: str) -> FormRule | None:
        if form in self._rule_memo:
            return self._rule_memo[form]
        pick = None
        for pool in (self.rules, DEFAULT_RULES):
            pick = next((r for r in pool if canon(r.form) == form), None) or \
                next((r for r in pool if form_matches(r.form, form)), None)
            if pick is not None:
                break
        if pick is None and is_gst_form(form):
            pick = next((r for r in self.rules + DEFAULT_RULES if canon(r.form) == "GSTR3B"), None)
        self._rule_memo[form] = pick
        return pick

    def deadline(self, form: str, end: date) -> date:
        key = (form, end)
        if key in self._memo:
            return self._memo[key]
        d = self._compute(form, end)
        self._memo[key] = d
        return d

    def _compute(self, form: str, end: date) -> date:
        rule = self.rule_for(form)
        if rule is not None:
            try:
                eng = rule.engine()
                if eng.gap.unit == "m":
                    anchor_month = eng.filing_month(eng.pattern(0))[0]
                    months = (end.year * 12 + end.month) - (anchor_month.year * 12 + anchor_month.month)
                    k0 = round(months / eng.gap.n)
                    for k in (k0, k0 - 1, k0 + 1, k0 - 2, k0 + 2):
                        if eng.filing_month(eng.pattern(k))[0] == end:
                            return eng.deadline(k)
                    # a quarterly filer on a monthly rule lands above; anything else: the first
                    # deadline whose filing month is at or after the period end
                    for k in range(k0 - 2, k0 + 14):
                        if eng.filing_month(eng.pattern(k))[0] >= end:
                            return eng.deadline(k)
            except Exception:
                pass
        if is_annual(form):
            return date(end.year, 7, 31) if form.startswith("ITR") else date(end.year, 12, 31)
        return month_last_day(end) + timedelta(days=20)

    def close(self, deadline: date) -> date:
        return deadline + timedelta(days=self.grace_days)


def periods_between(first: date, last: date, span: int) -> list[date]:
    """Period ends from `first` to `last` inclusive, stepping by the cadence."""
    out, cur = [], snap(first, span)
    while cur <= last:
        out.append(cur)
        cur = shift_month(cur, span)
    return out


def last_complete_end(today: date, span: int) -> date:
    """The newest period of this cadence that has fully ended before today's month."""
    return snap(shift_month(today.replace(day=1), -1), span)
