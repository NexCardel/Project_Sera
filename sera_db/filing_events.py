"""
sera_db/filing_events.py - Sera Insights Part A: the filing timeline (`filing_events`).

Blueprint: docv2/Blueprint/attention-recommender-blueprint.md, Part A (work package 1).

`tracker_dump` keeps one row per dataset and replaces it on every capture, so *when* a return went
Draft -> Submitted -> Verified is lost. `filing_events` keeps that: one append-only row each time a
dataset first reaches a status rank (core/vsdc/vsdc_assembler.get_status_rank, 0-5), replicated
office-wide like `audit_log` (sync_schema: APPEND, rawPayload.db).

Rules:
  - Written from insert_tracker_dump only when the rank goes UP (or the first time a dataset is seen
    at rank 0: work started). A repeat capture at the same or a lower rank writes nothing.
  - Never for SDIS carrier rows, VSDC247 flagged rows, SCK logins, SGT shadow rows, or keys with no
    real identifier / period.
  - Failure to write an event never stops the tracker row being written.
  - No secrets: statuses, dates, the dataset key, the portal label and the period only. The
    payload is read for its dates and never stored.
  - Rows are never updated or deleted. Two PCs may both record the same rank of the same dataset
    (each before it has seen the other's); readers take the earliest (`first_filing_events`).
  - `client_id` is the client when the event was written. A later re-link of the tracker row is
    not copied into the event (append rows never change once written); readers resolve the
    current client through tracker_dump's dataset_key (`get_filing_events`).

`at` is ISO 8601: a capture time is UTC with offset (as tracker_dump.created_at); a date read from
the portal or an ITR acknowledgement is a bare date `YYYY-MM-DD` (the portal's own day).
"""

import datetime
import json
import re

from core.dataset_key import SDIS_INFO_METHOD, VSDC247_VERIFY_METHOD

SCK_LOGIN_METHOD = "SCK_Login"          # sera_db.tracker_dump.SCK_LOGIN (not imported: circular)
SUBMIT_RANK = 2                         # "Submitted" on the status ladder
VERIFY_RANK = 4                         # "Submitted & Verified"

# at_source values
SRC_PORTAL = "portal"                   # the filing date the portal showed (SGT)
SRC_ACK = "ack"                         # the date an ITR acknowledgement number carries (DDMMYY)
SRC_CAPTURE = "capture"                 # the moment Sera captured it
SRC_SRPF = "srpf"                       # backfill only: the earliest capture in an SRPF filing_history
BACKFILL_PREFIX = "backfill_"           # backfilled events: backfill_ack, backfill_portal, ...

BACKFILL_SETTING = "filing_events_backfill"     # app_settings: set once the office backfill has run

_EARLIEST_DATE = datetime.date(2015, 1, 1)
_SGT_PORTAL_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2}) 00:00:00$")
_NO_ARN = ("", "N/A", "NA", "NONE", "UNKNOWN")

COLUMNS = ("gid", "dataset_key", "client_id", "rank", "at", "at_source", "pc", "portal",
           "period_label", "recorded_at")


def create_table(conn) -> None:
    """Creates `filing_events` in rawPayload.db (additive: create-if-missing)."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS filing_events (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            gid           TEXT,
            dataset_key   TEXT NOT NULL,
            client_id     INTEGER,
            rank          INTEGER NOT NULL,
            at            TEXT NOT NULL,
            at_source     TEXT NOT NULL,
            pc            TEXT,
            portal        TEXT,
            period_label  TEXT,
            recorded_at   TEXT NOT NULL
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_filing_events_key ON filing_events(dataset_key, rank);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_filing_events_client ON filing_events(client_id);")


# ------------------------------------------------------------------ pure helpers

def _rank(status) -> int:
    from core.vsdc.vsdc_assembler import get_status_rank
    return get_status_rank(status)


def is_event_source(capture_method, dataset_key) -> bool:
    """A tracker row that may write events: a real dataset of a real engine."""
    method = str(capture_method or "")
    if method in (SDIS_INFO_METHOD, VSDC247_VERIFY_METHOD, SCK_LOGIN_METHOD) or method.startswith("SGT_shadow"):
        return False
    parts = str(dataset_key or "").split(":")
    if len(parts) < 4 or "\n" in str(dataset_key):
        return False
    _, ident, _, period = parts[:4]
    return ident not in ("", "UNKNOWN") and period not in ("", "CURRENT")


def _payload(raw):
    if isinstance(raw, dict):
        return raw
    try:
        p = json.loads(raw) if raw else None
    except Exception:
        return None
    return p if isinstance(p, dict) else None


def _plausible(d: datetime.date):
    return d if d and _EARLIEST_DATE <= d <= datetime.date.today() + datetime.timedelta(days=1) else None


def ack_date(dataset_key, arn):
    """The filing date an ITR acknowledgement number carries in its last six digits (DDMMYY)."""
    if not str(dataset_key or "").startswith("ITR:"):
        return None
    value = str(arn or "").strip()
    if not re.fullmatch(r"\d{15}", value):
        return None
    from core.sgt.specs.toolbox import ddmmyy_tail_date
    return _plausible(ddmmyy_tail_date(value))


def portal_filing_date(payload):
    """The filing date SGT read from the portal. SGT writes the portal's date as `YYYY-MM-DD
    00:00:00` and falls back to the capture time (with a real clock time) when the page shows none,
    so only the midnight form is the portal's own date."""
    p = _payload(payload)
    if not p or str(p.get("source") or "").lower() != "sgt":
        return None
    m = _SGT_PORTAL_DATE.match(str(p.get("filing_date") or "").strip())
    if not m:
        return None
    try:
        return _plausible(datetime.date.fromisoformat(m.group(1)))
    except ValueError:
        return None


def submission_date(dataset_key, arn, payload):
    """(date, source) the return was submitted on, best source first, or (None, None)."""
    d = ack_date(dataset_key, arn)
    if d:
        return d, SRC_ACK
    d = portal_filing_date(payload)
    if d:
        return d, SRC_PORTAL
    return None, None


def plan_events(rank: int, existing_max: int, sub_at, sub_source, at: str, at_source: str = SRC_CAPTURE):
    """The (rank, at, at_source) events a dataset seen at `rank` writes, given the highest rank
    already recorded for it (-1 for none). `at` is the time of this sighting; `sub_at` (ISO text)
    when it was submitted, if known. Pure: shared by the live writer and the backfill."""
    if rank <= existing_max:
        return []
    if rank < SUBMIT_RANK:
        return [(rank, at, at_source)] if existing_max < 0 else []
    out = []
    if rank < VERIFY_RANK:
        if sub_at:
            out.append((rank, sub_at, sub_source))
        else:
            out.append((rank, at, at_source))
    else:
        # Verified / processed: the submission is a moment of its own when its date is known.
        if existing_max < SUBMIT_RANK and sub_at:
            out.append((SUBMIT_RANK, sub_at, sub_source))
        out.append((rank, at, at_source))
    return out


def _device():
    try:
        from core.vsdc.vsdc_alerts import device_name
        return device_name()
    except Exception:
        return None


def _existing_max(conn, dataset_key) -> int:
    row = conn.execute("SELECT MAX(rank) FROM filing_events WHERE dataset_key = ?", (dataset_key,)).fetchone()
    return row[0] if row and row[0] is not None else -1


def _insert(conn, dataset_key, client_id, events, pc, portal, period_label, recorded_at) -> int:
    for rank, at, source in events:
        conn.execute(
            "INSERT INTO filing_events (dataset_key, client_id, rank, at, at_source, pc, portal, period_label, recorded_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (dataset_key, client_id, rank, at, source, pc, portal, period_label, recorded_at))
    return len(events)


def record_capture(conn, *, dataset_key, client_id, status, capture_method, arn, portal, period_label,
                   payload, captured_at, prior_status=None) -> int:
    """Writes the events one tracker capture causes, on `conn` (rawPayload.db, the caller's
    transaction). `prior_status` is the status of the tracker row this capture replaces: a rank the
    dataset already had before (also from before filing_events existed, or from a PC that wrote no
    event) is not a rank-up, and is left to the backfill. Returns the number written. Never raises:
    a failure is printed and the capture goes on."""
    try:
        if not is_event_source(capture_method, dataset_key):
            return 0
        rank = _rank(status)
        existing = _existing_max(conn, dataset_key)
        if prior_status is not None:
            existing = max(existing, _rank(prior_status))
        if rank <= existing:
            return 0
        arn_clean = None if str(arn or "").strip().upper() in _NO_ARN else arn
        sub_date, sub_source = submission_date(dataset_key, arn_clean, payload)
        events = plan_events(rank, existing, sub_date.isoformat() if sub_date else None, sub_source, captured_at)
        return _insert(conn, dataset_key, client_id, events, _device(), portal, period_label, captured_at)
    except Exception as e:
        print(f"[database] filing_events: not recorded for {dataset_key!r}: {e}")
        return 0


# ------------------------------------------------------------------ backfill

def _srpf_index(conn):
    """SRPF filing_history entries, indexed for matching a tracker row: by real ARN, and by
    (container client id or identity, portal, period). Each value: list of (rank, created_at)."""
    by_arn, by_period = {}, {}
    try:
        rows = conn.execute("SELECT identity_key, client_id, filing_history FROM client_raw_containers").fetchall()
    except Exception:
        return by_arn, by_period
    for identity_key, cid, hist_json in rows:
        try:
            hist = json.loads(hist_json) if hist_json else []
        except Exception:
            continue
        owner = f"C{cid}" if cid else f"I{str(identity_key or '').strip().upper()}"
        for h in hist if isinstance(hist, list) else []:
            if not isinstance(h, dict) or not h.get("created_at"):
                continue
            item = (_rank(h.get("status")), str(h["created_at"]))
            arn = str(h.get("arn") or "").strip().upper()
            if arn not in _NO_ARN:
                by_arn.setdefault(arn, []).append(item)
            if h.get("period_label"):
                by_period.setdefault((owner, h.get("portal"), h.get("period_label")), []).append(item)
    return by_arn, by_period


def _earliest(items, min_rank=None, max_rank=None):
    times = [at for r, at in items
             if (min_rank is None or r >= min_rank) and (max_rank is None or r <= max_rank)]
    return min(times) if times else None


def backfill(conn, pc=None, now=None) -> int:
    """Writes the past timeline from what survives, once, on `conn` (rawPayload.db). For every
    current tracker dataset not yet at its rank in filing_events. Sources, best first: the ITR
    ack date, a portal-read filing date, the earliest SRPF capture of that rank, the surviving
    created_at. Each event's at_source is `backfill_<source>`. Returns the events written."""
    now = now or datetime.datetime.now(datetime.timezone.utc).isoformat()
    by_arn, by_period = _srpf_index(conn)
    existing = dict(conn.execute("SELECT dataset_key, MAX(rank) FROM filing_events GROUP BY dataset_key").fetchall())
    rows = conn.execute(
        "SELECT dataset_key, client_id, unassigned_identity, portal, period_label, arn_number, capture_method, "
        "status, raw_payload_json, created_at FROM tracker_dump WHERE dataset_key IS NOT NULL ORDER BY created_at"
    ).fetchall()
    written = 0
    for key, cid, unassigned, portal, period, arn, method, status, payload, created_at in rows:
        if not is_event_source(method, key) or not created_at:
            continue
        rank = _rank(status)
        have = existing.get(key, -1)
        if rank <= have:
            continue
        arn_clean = str(arn or "").strip().upper()
        arn_clean = None if arn_clean in _NO_ARN else arn_clean
        owner = f"C{cid}" if cid else f"I{str(unassigned or '').strip().upper()}"
        items = list(by_arn.get(arn_clean, [])) if arn_clean else []
        items += by_period.get((owner, portal, period), [])

        sub_date, sub_source = submission_date(key, arn_clean, payload)
        sub_at = sub_date.isoformat() if sub_date else None
        if sub_source:
            sub_source = BACKFILL_PREFIX + sub_source
        if not sub_at:
            srpf_sub = _earliest(items, min_rank=SUBMIT_RANK)
            if srpf_sub and srpf_sub < str(created_at):
                sub_at, sub_source = srpf_sub, BACKFILL_PREFIX + SRC_SRPF

        srpf_at = _earliest(items, min_rank=rank)
        if srpf_at and srpf_at < str(created_at):
            at, at_source = srpf_at, BACKFILL_PREFIX + SRC_SRPF
        else:
            at, at_source = str(created_at), BACKFILL_PREFIX + SRC_CAPTURE

        events = plan_events(rank, have, sub_at, sub_source, at, at_source)
        # Work started: an earlier draft capture in SRPF, for a dataset with nothing recorded yet.
        if have < 0 and rank > 0:
            started = _earliest(items, max_rank=SUBMIT_RANK - 1)
            first = min((e[1] for e in events), default=None)
            if started and (first is None or started < first):
                events.insert(0, (0, started, BACKFILL_PREFIX + SRC_SRPF))
        written += _insert(conn, key, cid, events, pc, portal, period, now)
        existing[key] = max(have, max((e[0] for e in events), default=have))
    return written


# ------------------------------------------------------------------ the database mixin

class FilingEventsMixin:

    def get_filing_events(self, dataset_key: str = None, client_id: int = None) -> list[dict]:
        """Every filing event, oldest first, with `current_client_id`: the client the dataset's
        tracker row is linked to now, else the one stored when the event was written."""
        sql = (f"SELECT {', '.join('e.' + c for c in COLUMNS)}, "
               "COALESCE((SELECT t.client_id FROM tracker_dump t WHERE t.dataset_key = e.dataset_key "
               "          AND t.client_id IS NOT NULL ORDER BY t.created_at DESC LIMIT 1), e.client_id) "
               "AS current_client_id FROM filing_events e")
        where, params = [], []
        if dataset_key:
            where.append("e.dataset_key = ?")
            params.append(dataset_key)
        sql += (" WHERE " + " AND ".join(where)) if where else ""
        sql += " ORDER BY e.at, e.id"
        with self._connect_raw() as conn:
            cur = conn.execute(sql, params)
            names = [d[0] for d in cur.description]
            out = [dict(zip(names, r)) for r in cur.fetchall()]
        if client_id is not None:
            out = [e for e in out if e["current_client_id"] == client_id]
        return out

    def first_filing_events(self, dataset_key: str = None) -> dict:
        """{(dataset_key, rank): earliest event} - the office-wide timeline, duplicates from
        several PCs folded into the earliest sighting."""
        first = {}
        for e in self.get_filing_events(dataset_key=dataset_key):
            k = (e["dataset_key"], e["rank"])
            if k not in first or str(e["at"]) < str(first[k]["at"]):
                first[k] = e
        return first

    def backfill_filing_events(self) -> int:
        """Writes the past timeline (see `backfill`). Idempotent: datasets already at their rank
        are skipped. Returns the events written."""
        with self._connect_raw() as conn:
            return backfill(conn, pc=_device())

    def run_filing_events_backfill_once(self):
        """The office backfill: on the admin PC only, once for the whole office (the
        `filing_events_backfill` setting replicates). Returns the events written, or None when
        it did not run."""
        if not self.is_admin_pc() or self.get_setting(BACKFILL_SETTING):
            return None
        count = self.backfill_filing_events()
        self.set_setting(BACKFILL_SETTING, json.dumps({
            "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "pc": _device(),
            "events": count,
        }))
        print(f"[database] filing_events backfill: {count} events written")
        return count
