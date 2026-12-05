"""core/insights/dataset.py - Part B: one row per client x form x period, features AS OF a day.

`load_snapshot(db)` reads everything once (filing events, the tracker's current rows without their
payloads, clients without secrets, services, the shared audit log's attention actions, the "not
applicable" marks, the LTT rules). `build(snapshot)` turns it into `Ret` rows: every period of every
form a client files, from its first capture to the newest complete period, with its deadline, close,
when it was first seen, filed and verified, and - for closed periods - its outcome:

    on_time         reached rank 2 (submitted) by the deadline - an exact date, or a capture time that is
                    itself on or before the deadline (filed by then at the latest)
    late            reached rank 2 after the deadline, by an EXACT date (portal filing date, ITR ack,
                    a rank-up seen live). A capture time after the deadline only says "filed by then
                    at the latest", so that return is unknown, not late.
    missed          captured for this client, never reached rank 2 by the close, and capture was
                    working (another client of the same form was captured for that period)
    unknown         never captured for this client (a capture gap, not a filing), or filed with only a
                    capture time after the deadline
    not_applicable  staff marked this client x form not applicable from that period (Part D.3)

`unknown` and `not_applicable` rows never train. `History.features(ret, day)` reads only what was
known on `day` (filing days on or before it, closes before it, audit lines before it), so the same
code serves the back-test, training and today's scoring with no leak from the future.
"""
from __future__ import annotations

import bisect
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta

from core.ltt.monthly import is_gst_form

from . import periods as P

ON_TIME, LATE, MISSED, UNKNOWN, NOT_APPLICABLE = "on_time", "late", "missed", "unknown", "not_applicable"
TRAINABLE = (ON_TIME, LATE, MISSED)
SLIPPED = (LATE, MISSED)


@dataclass
class Snapshot:
    today: date
    events: list           # dicts from list_filing_events()
    tracker: list          # (dataset_key, client_id, identity, portal, period_label, status, arn, method, created_at)
    clients: list          # insights_client_registry()
    services: list         # insights_services()
    attention: list        # (ts, action, client_id, service_id)
    na: list               # list_not_applicable()
    book: P.DeadlineBook


def load_snapshot(db, today: date | None = None, app_dir=None) -> Snapshot:
    from core.ltt.rules import load_rules
    try:
        grace = int(db.get_setting("insights_grace_days", P.DEFAULT_GRACE_DAYS) or P.DEFAULT_GRACE_DAYS)
    except (TypeError, ValueError):
        grace = P.DEFAULT_GRACE_DAYS
    rules = load_rules(app_dir or getattr(db, "app_dir", None) or ".")
    with db._connect_raw() as conn:
        tracker = conn.execute(
            "SELECT dataset_key, client_id, unassigned_identity, portal, period_label, status, arn_number, "
            "capture_method, created_at FROM tracker_dump").fetchall()
    return Snapshot(
        today=today or date.today(),
        events=db.list_filing_events(),
        tracker=tracker,
        clients=db.insights_client_registry(),
        services=db.insights_services(),
        attention=db.list_attention_events(),
        na=db.list_not_applicable(),
        book=P.DeadlineBook(rules, grace),
    )


@dataclass
class Ret:
    client_id: int
    form: str
    end: date
    span: int
    deadline: date
    close: date
    service_id: int | None = None
    keys: list = field(default_factory=list)
    period_label: str = ""
    first_seen: date | None = None      # first capture of any kind (work started)
    filed: date | None = None           # reached rank 2 (every registration, for GST)
    filed_exact: bool = True            # False: only a capture time, the filing may be earlier
    verified: date | None = None        # reached rank 4
    ranks: dict = field(default_factory=dict)   # rank -> first local day
    outcome: str | None = None          # None while the period is open
    captured: bool = False              # at least one capture of this return exists

    @property
    def rel_filed(self) -> int | None:
        return None if self.filed is None else (self.filed - self.deadline).days

    def rank_on(self, day: date) -> int:
        best = -1
        for r, d in self.ranks.items():
            if d <= day and r > best:
                best = r
        return best

    def filed_by(self, day: date) -> bool:
        return self.filed is not None and self.filed <= day

    @property
    def text(self) -> str:
        return f"{P.display_form(self.form)} {P.period_text(self.end, self.span, self.form)}"


# ------------------------------------------------------------------------------------------ build

def service_for_form(form: str, services: list) -> int | None:
    """The portal (service) a form is filed on: the GST service for GST forms, the Income Tax one for ITR."""
    def score(s):
        n = (s.get("name") or "").lower() + " " + (s.get("login_page_link") or "").lower()
        if is_gst_form(form) or form.startswith("CMP"):
            return 2 if "gst" in n else 0
        if form.startswith("ITR"):
            return 2 if ("income" in n or "itr" in n or "incometax" in n) else (1 if "tax" in n and "gst" not in n else 0)
        return 0
    best = max(services, key=score, default=None)
    return best["id"] if best is not None and score(best) > 0 else None


def _ident_pan(ident: str) -> str:
    u = str(ident or "").strip().upper()
    if len(u) == 15:
        return u[2:12]
    return u if len(u) == 10 else ""


def _key_parts(key: str) -> tuple[str, str, str]:
    parts = str(key or "").split(":")
    return (parts[1] if len(parts) > 1 else ""), (parts[2] if len(parts) > 2 else ""), (parts[3] if len(parts) > 3 else "")


def build(snap: Snapshot) -> list[Ret]:
    from sera_db.insights import event_rank, is_filing_capture

    today = snap.today
    book = snap.book
    pan_map: dict[str, int] = {}
    for c in snap.clients:
        if c.get("pan"):
            pan_map.setdefault(c["pan"], c["id"])
        for g in c.get("gstins") or []:
            pan_map.setdefault(g[2:12], c["id"])
    active = {c["id"] for c in snap.clients}

    # ---- one record per dataset key: who, which form and period, rank days
    keys: dict[str, dict] = {}

    def info_for(key, client_id, ident, portal, label, form_hint):
        k = keys.get(key)
        if k is None:
            k = keys[key] = {"client_id": None, "ident": "", "portal": "", "label": "", "form": "",
                             "ranks": {}, "exact": True, "tracker": False}
        if client_id and not k["client_id"]:
            k["client_id"] = client_id
        k["ident"] = k["ident"] or str(ident or "")
        k["portal"] = k["portal"] or str(portal or "")
        k["label"] = k["label"] or str(label or "")
        k["form"] = k["form"] or str(form_hint or "")
        return k

    for key, cid, ident, portal, label, status, arn, method, created in snap.tracker:
        if not key or not label or not is_filing_capture(method) or str(key).endswith(":UNKNOWN:FORM:CURRENT"):
            continue
        k = info_for(key, None, ident, portal, label, _key_parts(key)[1])
        k["client_id"] = cid or k["client_id"]          # the tracker's (re-linked) client wins
        k["tracker"] = True
        k["t_rank"] = event_rank(status, arn)
        k["t_day"] = P.local_day(created)

    from sera_db.insights import EXACT_SOURCES
    for e in snap.events:
        k = info_for(e["dataset_key"], e.get("client_id"), e.get("identity"), e.get("portal"),
                     e.get("period_label"), e.get("form") or _key_parts(e["dataset_key"])[1])
        d = P.local_day(e.get("at"))
        if d is None:
            continue
        r = int(e.get("rank") or 0)
        if r not in k["ranks"] or d < k["ranks"][r][0]:
            k["ranks"][r] = (d, e.get("at_source") in EXACT_SOURCES)

    for k in keys.values():
        if not k["ranks"] and k.get("t_day") is not None:      # a row from before filing_events existed
            k["ranks"][k["t_rank"]] = (k["t_day"], False)
            if k["t_rank"] >= 3:
                k["ranks"].setdefault(2, (k["t_day"], False))

    # ---- group keys into returns (client, form, period)
    rets: dict[tuple, Ret] = {}
    cohort: dict[tuple, set] = {}
    svc_memo: dict[str, int | None] = {}
    for key, k in keys.items():
        form = P.model_form(k["portal"], k["form"])
        if not form:
            continue
        end = P.period_end(k["label"], form)
        if end is None:
            continue
        cid = k["client_id"] if k["client_id"] in active else None
        if cid is None:
            cid = pan_map.get(_ident_pan(k["ident"]) or _ident_pan(_key_parts(key)[0]))
        cohort.setdefault((form, end), set()).add(cid if cid is not None else f"?{key}")
        if cid is None:
            continue
        span = P.span_of(k["label"], form)
        rk = (cid, form, end)
        ret = rets.get(rk)
        if ret is None:
            dl = book.deadline(form, end)
            if form not in svc_memo:
                svc_memo[form] = service_for_form(form, snap.services)
            ret = rets[rk] = Ret(cid, form, end, span, dl, book.close(dl), svc_memo[form], period_label=k["label"])
            ret.filed_exact = True
            ret._filed_parts = []
            ret._verified_parts = []
        ret.keys.append(key)
        ret.captured = True
        days = {r: d for r, (d, _x) in k["ranks"].items()}
        for r, d in days.items():
            if r not in ret.ranks or d < ret.ranks[r]:
                ret.ranks[r] = d
        first = min(days.values()) if days else None
        if first and (ret.first_seen is None or first < ret.first_seen):
            ret.first_seen = first
        sub = [(d, x) for r, (d, x) in k["ranks"].items() if r >= 2]
        ret._filed_parts.append(min(sub) if sub else None)
        ver = [d for r, (d, _x) in k["ranks"].items() if r >= 4]
        ret._verified_parts.append(min(ver) if ver else None)

    for ret in rets.values():
        parts = ret._filed_parts
        if parts and all(p is not None for p in parts):
            day, exact = max(parts)                       # every registration filed: the last one
            ret.filed, ret.filed_exact = day, exact
        vparts = ret._verified_parts
        if vparts and all(v is not None for v in vparts):
            ret.verified = max(vparts)
        del ret._filed_parts, ret._verified_parts

    # ---- expected periods: every period of a pair, captured or not
    pairs: dict[tuple, list] = {}
    for ret in rets.values():
        pairs.setdefault((ret.client_id, ret.form), []).append(ret)
    for (cid, form), lst in list(pairs.items()):
        lst.sort(key=lambda r: r.end)
        span = lst[-1].span
        last = P.last_complete_end(today, span)
        have = {r.end for r in lst}
        for end in P.periods_between(lst[0].end, last, span):
            if end in have:
                continue
            dl = book.deadline(form, end)
            r = Ret(cid, form, end, span, dl, book.close(dl), lst[-1].service_id)
            rets[(cid, form, end)] = r
            lst.append(r)

    # ---- implied: a client registered on a portal with no capture of its usual forms yet gets
    # that form's open periods (nothing to learn from, but the deadline still applies)
    family_forms: dict[int, set] = {}
    for (cid, form), lst in pairs.items():
        sid = lst[0].service_id
        if sid is not None:
            family_forms.setdefault(sid, {}).setdefault(form, set()).add(cid)
    for c in snap.clients:
        for sid in c.get("service_ids") or []:
            forms = family_forms.get(sid) or {}
            if not forms:
                continue
            top = max(len(v) for v in forms.values())
            for form, users in forms.items():
                if len(users) < max(2, 0.3 * top) or (c["id"], form) in pairs:
                    continue
                span = 12 if P.is_annual(form) else 1
                end = P.last_complete_end(today, span)
                dl = book.deadline(form, end)
                if book.close(dl) >= today and (c["id"], form, end) not in rets:
                    rets[(c["id"], form, end)] = Ret(c["id"], form, end, span, dl, book.close(dl), sid)

    # ---- outcomes
    na = {}
    for m in snap.na:
        frm = str(m.get("from_period") or "")
        try:
            start = date(int(frm[:4]), int(frm[5:7]), 1) if frm else date.min
        except ValueError:
            start = date.min
        na[(m["client_id"], P.model_form("", m["form"]) or m["form"])] = start
    for ret in rets.values():
        start = na.get((ret.client_id, ret.form))
        if start is not None and ret.end >= start:
            ret.outcome = NOT_APPLICABLE
            continue
        if ret.close >= today:
            ret.outcome = None
            continue
        if ret.filed is not None:
            if ret.filed <= ret.deadline:
                ret.outcome = ON_TIME                 # exact, or seen filed by the deadline at the latest
            elif ret.filed_exact:
                ret.outcome = LATE
            else:
                # Only a capture time after the deadline: the return was filed by then at the
                # latest, but it may well have been filed on time and seen later.
                ret.outcome = UNKNOWN
        elif not ret.captured:
            ret.outcome = UNKNOWN                     # never captured for this client: a capture gap
        else:
            others = cohort.get((ret.form, ret.end), set()) - {ret.client_id}
            ret.outcome = MISSED if others else UNKNOWN
    return sorted(rets.values(), key=lambda r: (r.end, r.form, r.client_id))


# ------------------------------------------------------------------------------------- features

FEATURES = (
    "n_hist", "pace", "spread", "trend", "late_share", "missed_share", "ontime_run", "since_late",
    "attn_period", "attn_prev3", "touch_days", "cohort_share", "cohort_pos", "rank_now", "started",
    "started_days", "dtd", "gap_share", "cadence_changes", "n_forms", "itr_left",
)


def _median(xs):
    return statistics.median(xs) if xs else 0.0


def _spread(xs):
    if len(xs) < 2:
        return 0.0
    m = _median(xs)
    return float(_median([abs(x - m) for x in xs])) * 1.4826


class History:
    """Indexes over the returns for fast as-of features."""

    def __init__(self, rets: list[Ret], attention: list):
        self.rets = rets
        self.by_pair: dict[tuple, list] = {}
        self.cohort: dict[tuple, list] = {}
        self.forms_of: dict[int, set] = {}
        for r in rets:
            self.by_pair.setdefault((r.client_id, r.form), []).append(r)
            self.forms_of.setdefault(r.client_id, set()).add(r.form)
            if r.outcome != NOT_APPLICABLE:
                self.cohort.setdefault((r.form, r.end), []).append(r)
        for lst in self.by_pair.values():
            lst.sort(key=lambda r: r.end)
        self._cohort_days = {k: sorted(r.filed for r in v if r.filed) for k, v in self.cohort.items()}
        self.attn: dict[int, list] = {}
        for ts, _action, cid, _sid in attention:
            d = P.local_day(ts)
            if d is not None and cid is not None:
                self.attn.setdefault(cid, []).append(d)
        for v in self.attn.values():
            v.sort()

    def prior(self, ret: Ret, day: date) -> list[Ret]:
        """Earlier periods of the same client and form whose result was known on `day`."""
        out = []
        for r in self.by_pair.get((ret.client_id, ret.form), []):
            if r.end >= ret.end:
                break
            if r.outcome in (NOT_APPLICABLE,):
                continue
            if r.filed is not None and r.filed <= day:
                out.append(r)
            elif r.filed is None and r.close < day and r.outcome != UNKNOWN:
                out.append(r)
        return out

    def attention_between(self, cid: int, start: date, end: date) -> int:
        lst = self.attn.get(cid)
        if not lst:
            return 0
        return bisect.bisect_left(lst, end) - bisect.bisect_left(lst, start)

    def last_touch(self, cid: int, day: date) -> date | None:
        lst = self.attn.get(cid)
        if not lst:
            return None
        i = bisect.bisect_left(lst, day)
        return lst[i - 1] if i else None

    def cohort_share(self, ret: Ret, day: date) -> float:
        members = self.cohort.get((ret.form, ret.end), [])
        if not members:
            return 0.0
        filed = bisect.bisect_right(self._cohort_days.get((ret.form, ret.end), []), day)
        return filed / len(members)

    def features(self, ret: Ret, day: date) -> dict:
        prior = self.prior(ret, day)
        rels = [r.rel_filed for r in prior if r.filed is not None]
        n = len(prior)
        f = dict.fromkeys(FEATURES, 0.0)
        f["n_hist"] = float(n)
        f["pace"] = float(_median(rels)) if rels else 0.0
        f["spread"] = _spread(rels)
        recent = rels[-6:]
        if len(recent) >= 4:
            h = len(recent) // 2
            f["trend"] = float(statistics.mean(recent[h:]) - statistics.mean(recent[:h]))
        if n:
            late = [r for r in prior if r.filed is not None and r.filed > r.deadline]
            missed = [r for r in prior if r.filed is None]
            f["late_share"] = len(late) / n
            f["missed_share"] = len(missed) / n
            run, best = 0, 0
            since = n
            for i, r in enumerate(prior):
                ok = r.filed is not None and r.filed <= r.deadline
                run = run + 1 if ok else 0
                best = max(best, run)
                if not ok:
                    since = n - 1 - i
            f["ontime_run"] = float(best)
            f["since_late"] = float(min(since, 24))
        pstart = P.shift_month(ret.end, 1)                  # work on a period starts after it ends
        f["attn_period"] = float(self.attention_between(ret.client_id, pstart, day + timedelta(days=1)))
        f["attn_prev3"] = float(self.attention_between(ret.client_id, P.shift_month(pstart, -3 * ret.span), pstart))
        lt = self.last_touch(ret.client_id, day + timedelta(days=1))
        f["touch_days"] = float(min((day - lt).days, 180) if lt else 180)
        f["cohort_share"] = self.cohort_share(ret, day)
        pos = []
        for r in prior[-6:]:
            if r.filed is None:
                pos.append(1.0)
                continue
            days = self._cohort_days.get((r.form, r.end), [])
            if days:
                pos.append(bisect.bisect_left(days, r.filed) / len(days))
        f["cohort_pos"] = float(statistics.mean(pos)) if pos else 0.5
        rk = ret.rank_on(day)
        f["rank_now"] = float(max(rk, 0))
        started = ret.first_seen is not None and ret.first_seen <= day
        f["started"] = 1.0 if started else 0.0
        f["started_days"] = float((day - ret.first_seen).days) if started else 0.0
        f["dtd"] = float((ret.deadline - day).days)
        everything = [r for r in self.by_pair.get((ret.client_id, ret.form), []) if r.end < ret.end and r.close < day]
        if everything:
            f["gap_share"] = sum(1 for r in everything if r.outcome == UNKNOWN) / len(everything)
            spans = [r.span for r in everything if r.captured]
            f["cadence_changes"] = float(sum(1 for a, b in zip(spans, spans[1:]) if a != b))
        f["n_forms"] = float(len(self.forms_of.get(ret.client_id, ())))
        if ret.form == "ITR" and ret.filed is not None and ret.filed <= day and \
                not (ret.verified is not None and ret.verified <= day):
            f["itr_left"] = float(P.ITR_VERIFY_DAYS - (day - ret.filed).days)
        return f

    def office_pace(self, form: str, day: date) -> tuple[float, float]:
        """Median and spread of filing day vs deadline over every client of the form, known on `day`.
        Memoised per form and month (it only feeds the shrinkage prior)."""
        memo = self.__dict__.setdefault("_office_memo", {})
        mk = (form, day.year, day.month)
        if mk in memo:
            return memo[mk]
        day = day.replace(day=1)            # the month's start: never a day past the asked one
        rels = [r.rel_filed for (f, _e), lst in self.cohort.items() if f == form
                for r in lst if r.filed is not None and r.filed <= day and r.close < day]
        out = (-2.0, 5.0) if not rels else (float(_median(rels)), max(_spread(rels), 1.0))
        memo[mk] = out
        return out
