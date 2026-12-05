"""core/insights/learn.py - Part F: back-test, baseline, monthly retrain with champion / challenger.

Back-test. For every closed period (form x period end) the portal's list is replayed `OFFSETS` days
before that period's deadline, using only what was known that day (dataset.History reads as of the
day). Measured, per form and overall:

  recall@k      of the returns that ended late or missed although the office was on time, the share
                that were in the top k of their portal's list `MAIN_OFFSET` days before the deadline
  precision@k   of the top k, the share that did slip
  lead          how many days before the deadline a return that slipped first entered the list
  too_early     how often a return filed on time was listed more than TOO_EARLY_DAYS before it was filed
  brier / calibration of P(slip): predicted against actual slip rate in bands

Baseline: rank by days to the deadline, then "not captured" first. The card stays off until the
model beats it (Part F step 6; setting insights_enabled 'auto').

Monthly retrain. After a period closes, a challenger is trained on all history before the newest
closed month and scored on that month, which it has not seen; the thresholds and weights are tuned
on the months before it. It replaces the champion only if it is at least as good on recall@k at
MAIN_OFFSET days and not worse on calibration. Every decision and both scores are recorded
(app_settings `insights_model_history`); the champion is app_settings `insights_model` (every PC
scores with it).
"""
from __future__ import annotations

import datetime as _dt
import json
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from . import periods as P
from .dataset import TRAINABLE, History, Ret, build
from .models import DEFAULT_PARAMS, FORGET_LEAD, Forget, Model, Timing, slipped_label
from .rank import deadline_urgency

OFFSETS = (10, 5, 0)
MAIN_OFFSET = 5
RECALL_K = 10
TOO_EARLY_DAYS = 10
BACKTEST_MONTHS = 12
VALIDATION_MONTHS = 3
CALIBRATION_SLACK = 0.01            # a challenger may be this much worse on Brier score and still win
GRID = {"open_threshold": (0.3, 0.5, 0.7), "lead_days": (3, 5, 7, 10), "forget_weight": (0.0, 0.5, 1.0, 2.0)}

MODEL_KEY = "insights_model"
HISTORY_KEY = "insights_model_history"
HISTORY_KEEP = 36


def month_of(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


# --------------------------------------------------------------------------------------- replay

@dataclass
class Cand:
    ret: Ret
    p_should: float
    p_slip: float
    dtd: int
    captured: bool
    target: int            # 1 = this return is in the replayed period and slipped


class Replay:
    """Scores computed once for a set of evaluation periods; params are applied afterwards, so a
    grid search costs no extra model calls."""

    def __init__(self, model: Model, hist: History, rets: list[Ret], clients: list, groups: set,
                 offsets=OFFSETS, pause=None):
        self.model, self.hist = model, hist
        registered = {c["id"]: set(c.get("service_ids") or []) for c in clients}
        by_service: dict = {}
        for r in rets:
            if r.service_id is not None and r.service_id in registered.get(r.client_id, ()) \
                    and r.outcome != "not_applicable":
                by_service.setdefault(r.service_id, []).append(r)
        self.lists = []                       # (group, offset, service_id, [Cand])
        self.pace_cache: dict = {}
        group_deadline = {}
        for r in rets:
            if (r.form, r.end) in groups:
                group_deadline[(r.form, r.end)] = r.deadline
        for g, dl in sorted(group_deadline.items(), key=lambda kv: kv[1]):
            sid = next((r.service_id for r in rets if (r.form, r.end) == g and r.service_id is not None), None)
            if sid is None:
                continue
            for n in offsets:
                day = dl - timedelta(days=n)
                cands = []
                for r in by_service.get(sid, []):
                    if pause:
                        pause()
                    if P.month_last_day(r.end) >= day or r.close < day or r.filed_by(day):
                        continue
                    pace = model.timing.pace_for(hist, r, day)
                    cands.append(Cand(r, model.timing.cdf(r, pace, day), model.forget.predict(hist, r, day),
                                      (r.deadline - day).days, r.rank_on(day) >= 0,
                                      1 if (r.form, r.end) == g and slipped_label(hist, r) else 0))
                self.lists.append((g, n, sid, cands))

    @staticmethod
    def _model_order(cands, prm):
        lead = int(prm["lead_days"])
        thr = float(prm["open_threshold"])
        fw = float(prm["forget_weight"])
        scored = []
        for c in cands:
            du = deadline_urgency(c.dtd, lead)
            if c.p_should < thr and du <= 0.0:
                continue
            scored.append((-(max(c.p_should, du) * (1.0 + fw * c.p_slip)), c.dtd, c.ret.client_id, c))
        scored.sort(key=lambda t: t[:3])
        seen, out = set(), []
        for *_x, c in scored:                     # once per client, as the card shows it
            if c.ret.client_id not in seen:
                seen.add(c.ret.client_id)
                out.append(c)
        return out

    @staticmethod
    def _baseline_order(cands, _prm=None):
        scored = sorted(cands, key=lambda c: (c.dtd, c.captured, c.ret.client_id))
        seen, out = set(), []
        for c in scored:
            if c.ret.client_id not in seen:
                seen.add(c.ret.client_id)
                out.append(c)
        return out

    def recall(self, prm=None, baseline=False, offset=MAIN_OFFSET, k=RECALL_K, by=None) -> dict:
        """{'recall', 'precision', 'hits', 'targets'} overall, or per key of `by(group)`."""
        prm = {**DEFAULT_PARAMS, **(prm or self.model.params)}
        acc: dict = {}
        for g, n, _sid, cands in self.lists:
            if n != offset:
                continue
            order = (self._baseline_order if baseline else self._model_order)(cands, prm)
            top = order[:k]
            key = by(g) if by else "all"
            a = acc.setdefault(key, [0, 0, 0, 0])      # hits, targets, top slipped, top size
            a[0] += sum(c.target for c in top)
            a[1] += sum(c.target for c in cands)
            a[2] += sum(1 for c in top if slipped_label(self.hist, c.ret))
            a[3] += len(top)
        out = {}
        for key, (hits, targets, tops, size) in acc.items():
            out[key] = {"recall": (hits / targets) if targets else None,
                        "precision": (tops / size) if size else None, "hits": hits, "targets": targets}
        return out if by else out.get("all", {"recall": None, "precision": None, "hits": 0, "targets": 0})


def timing_quality(model: Model, hist: History, rets: list[Ret], groups: set, prm=None, pause=None) -> dict:
    """lead (median days before the deadline a slipped return was first listed) and too-early rate."""
    prm = {**DEFAULT_PARAMS, **(prm or model.params)}
    thr, lead = float(prm["open_threshold"]), int(prm["lead_days"])
    leads, early, on_time = [], 0, 0
    from .models import start_rel
    for r in rets:
        if (r.form, r.end) not in groups or r.outcome not in TRAINABLE:
            continue
        if pause:
            pause()
        s = start_rel(r)
        last = min(r.rel_filed, 0) if r.filed is not None else 0    # scan to the filing or the deadline
        if last < s:
            continue                              # filed before the period's first modelled day
        pstart = r.deadline + timedelta(days=s)
        pace = model.timing.pace_for(hist, r, pstart)
        h = model.timing.hazards(r, pace, last)
        cdf = 1.0 - np.cumprod(1.0 - h) if h.size else np.zeros(0)
        first = None
        for i, d in enumerate(range(s, last + 1)):
            if (cdf.size > i and cdf[i] >= thr) or (-d) < lead:
                first = d
                break
        if slipped_label(hist, r):
            if first is not None:
                leads.append(-first)
        elif r.outcome == "on_time" and r.filed is not None:
            on_time += 1
            if first is not None and (r.rel_filed - first) > TOO_EARLY_DAYS:
                early += 1
    return {"lead_days_median": float(np.median(leads)) if leads else None,
            "too_early_rate": (early / on_time) if on_time else None}


def calibration(model: Model, hist: History, rets: list[Ret], groups: set, pause=None) -> dict:
    ps, ys = [], []
    for r in rets:
        if (r.form, r.end) not in groups or r.outcome not in TRAINABLE:
            continue
        if pause:
            pause()
        ps.append(model.forget.predict(hist, r, r.deadline - timedelta(days=FORGET_LEAD)))
        ys.append(slipped_label(hist, r))
    if not ps:
        return {"brier": None, "bands": []}
    p, y = np.array(ps), np.array(ys, dtype=float)
    bands = []
    for lo in (0.0, 0.2, 0.4, 0.6, 0.8):
        m = (p >= lo) & (p < lo + 0.2 if lo < 0.8 else p <= 1.0)
        if m.any():
            bands.append({"band": f"{lo:.1f}-{lo + 0.2:.1f}", "n": int(m.sum()),
                          "predicted": round(float(p[m].mean()), 4), "actual": round(float(y[m].mean()), 4)})
    return {"brier": round(float(np.mean((p - y) ** 2)), 5), "bands": bands}


# ---------------------------------------------------------------------------------------- train

def closed_groups(rets: list[Ret], today: date) -> dict:
    """(form, end) -> close, for periods that closed before today with something to learn from."""
    out = {}
    for r in rets:
        if r.close < today and r.outcome in TRAINABLE:
            out[(r.form, r.end)] = r.close
    return out


def fit_model(hist: History, rets: list[Ret], cutoff: date, params=None, pause=None) -> Model:
    """Timing + forgetting fitted on returns that closed before `cutoff`."""
    train = [r for r in rets if r.close < cutoff and r.outcome in TRAINABLE]
    prm = {**DEFAULT_PARAMS, **(params or {})}
    timing = Timing(k_shrink=prm["k_shrink"]).fit(hist, train, cutoff, pause=pause)
    forget = Forget(k_shrink=prm["k_shrink"]).fit(hist, train, cutoff, pause=pause)
    return Model(timing, forget, prm)


def tune(model: Model, hist: History, rets: list[Ret], clients: list, groups: set, pause=None) -> dict:
    """The grid point with the best recall@k on `groups` (ties: lower too-early rate, then defaults)."""
    if not groups:
        return dict(model.params)
    rp = Replay(model, hist, rets, clients, groups, offsets=(MAIN_OFFSET,), pause=pause)
    best, best_key = dict(model.params), None
    for thr in GRID["open_threshold"]:
        for lead in GRID["lead_days"]:
            for fw in GRID["forget_weight"]:
                prm = {**model.params, "open_threshold": thr, "lead_days": lead, "forget_weight": fw}
                rec = rp.recall(prm)["recall"]
                if rec is None:
                    continue
                default_dist = abs(thr - 0.5) + abs(lead - 7) / 10 + abs(fw - 1.0) / 2
                key = (rec, -default_dist)
                if best_key is None or key > best_key:
                    best, best_key = prm, key
    return best


def evaluate(model: Model, hist: History, rets: list[Ret], clients: list, groups: set, pause=None) -> dict:
    """Model and baseline on the same periods: overall, per form, per month."""
    if not groups:
        return {}
    rp = Replay(model, hist, rets, clients, groups, pause=pause)
    close_of = {}
    for r in rets:
        close_of.setdefault((r.form, r.end), r.close)
    per_month = lambda g: month_of(close_of.get(g, g[1]))
    out = {
        "model": rp.recall(), "baseline": rp.recall(baseline=True),
        "by_form": {"model": rp.recall(by=lambda g: g[0]), "baseline": rp.recall(baseline=True, by=lambda g: g[0])},
        "by_month": {"model": rp.recall(by=per_month), "baseline": rp.recall(baseline=True, by=per_month)},
        "by_offset": {str(n): {"model": rp.recall(offset=n)["recall"], "baseline": rp.recall(baseline=True, offset=n)["recall"]}
                      for n in OFFSETS},
        "periods": len(groups),
    }
    out.update(timing_quality(model, hist, rets, groups, pause=pause))
    out["calibration"] = calibration(model, hist, rets, groups, pause=pause)
    return out


def _better(chal: dict, champ: dict) -> tuple[bool, str]:
    cr, kr = (chal.get("model") or {}).get("recall"), (champ.get("model") or {}).get("recall")
    cb = (chal.get("calibration") or {}).get("brier")
    kb = (champ.get("calibration") or {}).get("brier")
    if cr is not None and kr is not None and cr < kr:
        return False, f"recall@{RECALL_K} {cr:.2f} below the champion's {kr:.2f}"
    if cb is not None and kb is not None and cb > kb + CALIBRATION_SLACK:
        return False, f"calibration worse (Brier {cb:.3f} vs {kb:.3f})"
    return True, "at least as good on recall and calibration"


def beats_baseline(scores: dict, min_gain: float = 0.0) -> bool:
    m, b = (scores.get("model") or {}).get("recall"), (scores.get("baseline") or {}).get("recall")
    if m is None or b is None:
        return False
    return m > b + min_gain


def load_champion(db) -> Model | None:
    raw = db.get_setting(MODEL_KEY, "")
    if not raw:
        return None
    try:
        return Model.from_json(json.loads(raw))
    except Exception:
        return None


def load_history(db) -> list:
    try:
        return list(json.loads(db.get_setting(HISTORY_KEY, "") or "[]"))
    except Exception:
        return []


def needs_retrain(db, rets: list[Ret], today: date) -> bool:
    groups = closed_groups(rets, today)
    if not groups:
        return False
    newest = month_of(max(groups.values()))
    champ = load_champion(db)
    return champ is None or champ.trained_through < newest


def retrain(db, snap, pause=None, force: bool = False, log=print) -> dict:
    """The monthly step (admin PC). Returns the decision record (also appended to the history)."""
    today = snap.today
    rets = build(snap)
    hist = History(rets, snap.attention)
    groups = closed_groups(rets, today)
    champ = load_champion(db)
    if not groups:
        return {"decision": "skipped", "why": "no closed period with captures yet"}
    newest_close = max(groups.values())
    holdout_start = newest_close.replace(day=1)
    newest = month_of(newest_close)
    if not force and champ is not None and champ.trained_through >= newest:
        return {"decision": "skipped", "why": f"already trained through {newest}"}
    holdout = {g for g, c in groups.items() if c >= holdout_start}
    train_groups = {g: c for g, c in groups.items() if c < holdout_start}
    try:
        min_gain = float(db.get_setting("insights_min_gain", "0") or 0)
    except (TypeError, ValueError):
        min_gain = 0.0

    if not train_groups:
        record = {"month": newest, "decision": "waiting",
                  "why": "only one closed month: a challenger needs history before the month it is scored on"}
    else:
        chal = fit_model(hist, rets, holdout_start, champ.params if champ else None, pause=pause)
        val_start = min(sorted(set(c.replace(day=1) for c in train_groups.values()))[-VALIDATION_MONTHS:])
        val = {g for g, c in train_groups.items() if c >= val_start}
        chal.params = tune(chal, hist, rets, snap.clients, val, pause=pause)
        chal_scores = evaluate(chal, hist, rets, snap.clients, holdout, pause=pause)
        champ_scores = evaluate(champ, hist, rets, snap.clients, holdout, pause=pause) if champ else {}
        keep, why = (True, "first model") if champ is None else _better(chal_scores, champ_scores)
        record = {"month": newest, "decision": "replaced" if keep else "kept", "why": why,
                  "challenger": _brief(chal_scores), "champion": _brief(champ_scores) if champ else None,
                  "baseline": (chal_scores.get("baseline") or {}).get("recall")}
        winner = chal if keep else champ
        if keep:
            winner.version = (champ.version if champ else 0) + 1
        # The accuracy trend: the winner over the last BACKTEST_MONTHS of closed periods
        bt_start = P.shift_month(holdout_start, -(BACKTEST_MONTHS - 1))
        bt = {g for g, c in groups.items() if c >= bt_start}
        winner.scores = {"holdout": chal_scores if keep else champ_scores,
                         "backtest": evaluate(winner, hist, rets, snap.clients, bt, pause=pause)}
        winner.beats_baseline = beats_baseline(winner.scores["holdout"], min_gain) and \
            beats_baseline(winner.scores["backtest"], -1.0)
        winner.trained_at = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        winner.trained_through = newest
        db.set_setting(MODEL_KEY, json.dumps(winner.to_json()))
        record["version"] = winner.version
        record["beats_baseline"] = winner.beats_baseline
    record["at"] = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    hist_list = (load_history(db) + [record])[-HISTORY_KEEP:]
    db.set_setting(HISTORY_KEY, json.dumps(hist_list))
    log(f"[insights] retrain {newest}: {record['decision']} ({record.get('why')})")
    return record


def _brief(scores: dict) -> dict:
    if not scores:
        return {}
    return {"recall": (scores.get("model") or {}).get("recall"),
            "precision": (scores.get("model") or {}).get("precision"),
            "brier": (scores.get("calibration") or {}).get("brier"),
            "lead_days_median": scores.get("lead_days_median"), "too_early_rate": scores.get("too_early_rate")}
