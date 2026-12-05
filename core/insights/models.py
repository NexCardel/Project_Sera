"""core/insights/models.py - Parts C and D: the timing and forgetting models. numpy only.

Timing (Part C) - a discrete-time hazard model. For each day d of a period (counted from its
deadline: d = -10 is ten days before it) it estimates h(d), the chance the return is filed on day d
given it was not filed before, as a logistic regression on client-period-day rows. The features
are where d sits around the deadline and where it sits against the client's OWN pace: the median
and spread of their past filing days, pulled towards the office's for that form, the more strongly
the less history the client has (empirical-Bayes shrinkage, `k_shrink` periods of prior weight).
A new client behaves like the office; two years of monthly history is judged on its own pattern.
    P(filed by day D) = 1 - prod_{d <= D} (1 - h(d))

Forgetting (Part D) - P(slip): the chance this client x form ends late or missed ALTHOUGH the office
as a whole was on time for that period. A logistic regression on closed periods, features read
as of `FORGET_LEAD` days before the deadline: recency-weighted past slips (shrunk to the office
rate), attention compared with similar clients, going quiet while the cohort files, irregular
history, little history.

Both fit with recency weights (half weight per `half_life_months`), so the models follow changes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from . import periods as P
from .dataset import LATE, MISSED, ON_TIME, SLIPPED, TRAINABLE, History, Ret

REL_EDGES = (-15, -8, -4, -1, 0, 1, 4, 11)          # bin starts after the first (open) bin
Z_EDGES = (-2.0, -1.0, -0.25, 0.25, 1.0, 2.0)
LOOKBACK = {1: 30, 3: 45, 12: 150}                  # earliest day modelled, before the deadline
FORGET_LEAD = 5                                     # P(slip) features are read this long before the deadline
FORGET_FEATURES = ("slip_rate", "late_share", "missed_share", "attn_now", "attn_ratio", "quiet",
                   "gap_share", "cadence", "newcomer", "cohort_pos", "started")


def sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def fit_logistic(X: np.ndarray, y: np.ndarray, w: np.ndarray | None = None, l2: float = 1.0,
                 iters: int = 30) -> np.ndarray:
    """Weighted, L2-regularised logistic regression by Newton's method (IRLS). Column 0 is the
    intercept and is not penalised."""
    n, p = X.shape
    w = np.ones(n) if w is None else np.asarray(w, dtype=float)
    beta = np.zeros(p)
    reg = np.full(p, float(l2))
    reg[0] = 0.0
    for _ in range(iters):
        mu = sigmoid(X @ beta)
        grad = X.T @ (w * (y - mu)) - reg * beta
        W = w * mu * (1 - mu) + 1e-9
        H = (X * W[:, None]).T @ X + np.diag(reg + 1e-9)
        try:
            step = np.linalg.solve(H, grad)
        except np.linalg.LinAlgError:
            step = np.linalg.lstsq(H, grad, rcond=None)[0]
        beta += step
        if np.max(np.abs(step)) < 1e-6:
            break
    return beta


def recency_weight(end: date, ref: date, half_life_months: float) -> float:
    months = (ref.year - end.year) * 12 + (ref.month - end.month)
    return 0.5 ** (max(months, 0) / max(half_life_months, 1.0))


# -------------------------------------------------------------------------------------- timing

def _onehot(value: float, edges) -> list:
    """One indicator per edge: value >= edge, last true wins (the first bin is the base)."""
    idx = 0
    for i, e in enumerate(edges):
        if value >= e:
            idx = i + 1
    return [1.0 if idx == i + 1 else 0.0 for i in range(len(edges))]


def start_rel(ret: Ret) -> int:
    first_day = P.month_last_day(ret.end) + timedelta(days=1)
    return max((first_day - ret.deadline).days, -LOOKBACK.get(ret.span, 30))


def end_rel(ret: Ret) -> int:
    return (ret.close - ret.deadline).days


@dataclass
class Pace:
    pace: float
    spread: float
    n: int


class Timing:
    """Hazard model. `beta` over [1, rel bins, z bins, newcomer]."""
    N_FEATURES = 1 + len(REL_EDGES) + len(Z_EDGES) + 1

    def __init__(self, beta=None, k_shrink: float = 3.0, office: dict | None = None):
        self.beta = np.asarray(beta, dtype=float) if beta is not None else None
        self.k_shrink = float(k_shrink)
        self.office = dict(office or {})          # form -> (median rel, spread), as trained

    def pace_for(self, hist: History, ret: Ret, day: date, office: tuple | None = None) -> Pace:
        prior = hist.prior(ret, day)
        rels = [r.rel_filed for r in prior if r.filed is not None]
        om, osd = office or self.office.get(ret.form) or hist.office_pace(ret.form, day)
        n = len(rels)
        if n:
            import statistics
            m = statistics.median(rels)
            sd = statistics.median([abs(x - m) for x in rels]) * 1.4826 if n > 1 else osd
        else:
            m, sd = om, osd
        k = self.k_shrink
        return Pace((n * m + k * om) / (n + k), max((n * sd + k * osd) / (n + k), 1.5), n)

    @staticmethod
    def row(d: int, pace: Pace) -> list:
        z = (d - pace.pace) / pace.spread
        return [1.0] + _onehot(d, REL_EDGES) + _onehot(z, Z_EDGES) + [1.0 if pace.n < 3 else 0.0]

    def hazards(self, ret: Ret, pace: Pace, upto: int) -> np.ndarray:
        s = start_rel(ret)
        if upto < s or self.beta is None:
            return np.zeros(0)
        X = np.array([self.row(d, pace) for d in range(s, upto + 1)])
        return sigmoid(X @ self.beta)

    def cdf(self, ret: Ret, pace: Pace, day: date) -> float:
        """P(filed by `day`) at this client's normal pace."""
        h = self.hazards(ret, pace, (day - ret.deadline).days)
        return float(1.0 - np.prod(1.0 - h)) if h.size else 0.0

    def expected_day(self, ret: Ret, pace: Pace, q: float = 0.5) -> date | None:
        """The day by which P(filed) first reaches q (the client's usual day)."""
        h = self.hazards(ret, pace, end_rel(ret))
        if not h.size:
            return None
        cdf = 1.0 - np.cumprod(1.0 - h)
        idx = int(np.argmax(cdf >= q)) if np.any(cdf >= q) else None
        return None if idx is None else ret.deadline + timedelta(days=start_rel(ret) + idx)

    def fit(self, hist: History, rets: list[Ret], ref: date, half_life: float = 12.0, l2: float = 2.0,
            pause=None) -> "Timing":
        self.office = {}
        X, y, w = [], [], []
        for r in rets:
            if r.outcome not in TRAINABLE:
                continue
            if pause:
                pause()
            if r.form not in self.office:
                self.office[r.form] = hist.office_pace(r.form, ref)
            pstart = r.deadline + timedelta(days=start_rel(r))
            pace = self.pace_for(hist, r, pstart, self.office[r.form])
            rw = recency_weight(r.end, ref, half_life) * (1.0 if r.filed_exact else 0.5)
            s, e = start_rel(r), end_rel(r)
            hit = None if r.filed is None else min(max(r.rel_filed, s), e)
            last = hit if hit is not None else e
            for d in range(s, last + 1):
                event = hit is not None and d == hit
                if not event and (d - s) % 2:
                    continue                      # every other non-event day, at double weight
                X.append(self.row(d, pace))
                y.append(1.0 if event else 0.0)
                w.append(rw * (1.0 if event else 2.0))
        if not X or sum(y) == 0:
            self.beta = None
            return self
        self.beta = fit_logistic(np.array(X), np.array(y), np.array(w), l2=l2)
        return self

    def to_json(self) -> dict:
        return {"beta": None if self.beta is None else [round(float(b), 6) for b in self.beta],
                "k_shrink": self.k_shrink, "office": {f: list(v) for f, v in self.office.items()}}

    @classmethod
    def from_json(cls, d: dict) -> "Timing":
        return cls(d.get("beta"), d.get("k_shrink", 3.0), {f: tuple(v) for f, v in (d.get("office") or {}).items()})


# ------------------------------------------------------------------------------------ forgetting

def office_on_time(hist: History, ret: Ret) -> float:
    members = [r for r in hist.cohort.get((ret.form, ret.end), []) if r.outcome in TRAINABLE]
    if not members:
        return 0.0
    return sum(1 for r in members if r.outcome == ON_TIME) / len(members)


def slipped_label(hist: History, ret: Ret) -> int:
    """Late or missed while most of the office filed that period on time."""
    return 1 if ret.outcome in SLIPPED and office_on_time(hist, ret) >= 0.5 else 0


class Forget:
    def __init__(self, beta=None, mean=None, std=None, k_shrink: float = 3.0, office_rate: float = 0.1,
                 attn_median: dict | None = None):
        self.beta = None if beta is None else np.asarray(beta, dtype=float)
        self.mean = None if mean is None else np.asarray(mean, dtype=float)
        self.std = None if std is None else np.asarray(std, dtype=float)
        self.k_shrink = float(k_shrink)
        self.office_rate = float(office_rate)
        self.attn_median = dict(attn_median or {})

    def raw(self, hist: History, ret: Ret, day: date) -> list:
        f = hist.features(ret, day)
        prior = hist.prior(ret, day)
        num = den = 0.0
        for i, r in enumerate(reversed(prior)):
            wt = 0.8 ** i
            den += wt
            num += wt * slipped_label(hist, r)
        k = self.k_shrink
        rate = (num + k * self.office_rate) / (den + k)
        med = self.attn_median.get(ret.form, 1.0)
        return [
            rate, f["late_share"], f["missed_share"], math.log1p(f["attn_period"]),
            math.log((f["attn_prev3"] + 1.0) / (med + 1.0)),
            1.0 if (f["attn_period"] == 0 and f["cohort_share"] >= 0.5) else 0.0,
            f["gap_share"], 1.0 if f["cadence_changes"] > 0 else 0.0, 1.0 if f["n_hist"] < 3 else 0.0,
            f["cohort_pos"], f["started"],
        ]

    def _design(self, rows: np.ndarray) -> np.ndarray:
        z = (rows - self.mean) / self.std
        return np.hstack([np.ones((z.shape[0], 1)), z])

    def predict(self, hist: History, ret: Ret, day: date) -> float:
        if self.beta is None:
            return self.office_rate
        x = np.array([self.raw(hist, ret, day)])
        return float(sigmoid(self._design(x) @ self.beta)[0])

    def fit(self, hist: History, rets: list[Ret], ref: date, half_life: float = 12.0, l2: float = 1.0,
            pause=None) -> "Forget":
        train = [r for r in rets if r.outcome in TRAINABLE]
        if train:
            self.office_rate = max(0.01, min(0.9, sum(slipped_label(hist, r) for r in train) / len(train)))
        attn: dict = {}
        for r in train:
            attn.setdefault(r.form, []).append(
                hist.attention_between(r.client_id, P.shift_month(r.end, 1 - 3 * r.span), P.shift_month(r.end, 1)))
        import statistics
        self.attn_median = {f: float(statistics.median(v)) for f, v in attn.items() if v}
        X, y, w = [], [], []
        for r in train:
            if pause:
                pause()
            X.append(self.raw(hist, r, r.deadline - timedelta(days=FORGET_LEAD)))
            y.append(slipped_label(hist, r))
            w.append(recency_weight(r.end, ref, half_life))
        if len(X) < 20 or sum(y) < 3 or sum(y) > len(y) - 3:
            self.beta = None
            return self
        X = np.array(X)
        self.mean = X.mean(axis=0)
        self.std = X.std(axis=0)
        self.std[self.std < 1e-6] = 1.0
        self.beta = fit_logistic(self._design(X), np.array(y, dtype=float), np.array(w), l2=l2)
        return self

    def to_json(self) -> dict:
        r = lambda a: None if a is None else [round(float(v), 6) for v in a]
        return {"beta": r(self.beta), "mean": r(self.mean), "std": r(self.std), "k_shrink": self.k_shrink,
                "office_rate": self.office_rate, "attn_median": self.attn_median}

    @classmethod
    def from_json(cls, d: dict) -> "Forget":
        return cls(d.get("beta"), d.get("mean"), d.get("std"), d.get("k_shrink", 3.0),
                   d.get("office_rate", 0.1), d.get("attn_median"))


# ----------------------------------------------------------------------------------- the model

DEFAULT_PARAMS = {"open_threshold": 0.5, "lead_days": 7, "forget_weight": 1.0, "k_shrink": 3.0}


@dataclass
class Model:
    timing: Timing
    forget: Forget
    params: dict = field(default_factory=lambda: dict(DEFAULT_PARAMS))
    version: int = 0
    trained_at: str = ""
    trained_through: str = ""      # 'YYYY-MM' of the newest period close used for training
    scores: dict = field(default_factory=dict)
    beats_baseline: bool = False

    def to_json(self) -> dict:
        return {"version": self.version, "trained_at": self.trained_at, "trained_through": self.trained_through,
                "params": self.params, "timing": self.timing.to_json(), "forget": self.forget.to_json(),
                "scores": self.scores, "beats_baseline": self.beats_baseline}

    @classmethod
    def from_json(cls, d: dict) -> "Model":
        return cls(Timing.from_json(d.get("timing") or {}), Forget.from_json(d.get("forget") or {}),
                   {**DEFAULT_PARAMS, **(d.get("params") or {})}, int(d.get("version") or 0),
                   d.get("trained_at") or "", d.get("trained_through") or "", d.get("scores") or {},
                   bool(d.get("beats_baseline")))

    @classmethod
    def untrained(cls) -> "Model":
        return cls(Timing(), Forget())
