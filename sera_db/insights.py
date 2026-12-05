"""
sera_db/insights.py - Sera Insights storage (docs/Blueprint/attention-recommender-blueprint.md).

  filing_events            rawPayload.db, append-only, replicated (Part A). One row the first time a
                           return (dataset_key) reaches a rank of the status ladder (0, 2, 3, 4, 5).
                           Written from insert_tracker_dump on a rank-up only, plus a one-time
                           backfill from the past (admin PC, then replicated).
  insights_not_applicable  master.db, LWW, replicated (Part D.3). Staff mark "client x form is not
                           applicable from period X"; the pair leaves the recommendations and training.

Holds no secrets: statuses, periods, dates, ARNs, identities (PAN / GSTIN) and client ids only.
Mixed into SeraDatabase.
"""

from __future__ import annotations

import datetime
import json
import re
import uuid

# Capture methods that are not filings of a return (blueprint Part A step 2)
NOT_FILINGS = ("SGT_sdis_info", "VSDC247_verify", "SCK_Login")
EVENT_RANKS = (0, 2, 3, 4, 5)

SRC_PORTAL = "portal"            # the date the portal showed (SGT read it)
SRC_ACK = "ack"                  # the DDMMYY tail of an ITR acknowledgement number
SRC_CAPTURE = "capture"          # the time this PC captured it
SRC_BACKFILL_ACK = "backfill_ack"
SRC_BACKFILL_PORTAL = "backfill_portal"
SRC_BACKFILL_SRPF = "backfill_srpf"
SRC_BACKFILL_CREATED = "backfill_created"
BACKFILL_SOURCES = (SRC_BACKFILL_ACK, SRC_BACKFILL_PORTAL, SRC_BACKFILL_SRPF, SRC_BACKFILL_CREATED)
# exact = the day the return really moved; the rest are "no later than"
EXACT_SOURCES = (SRC_PORTAL, SRC_ACK, SRC_CAPTURE, SRC_BACKFILL_ACK, SRC_BACKFILL_PORTAL)

BACKFILL_SETTING = "insights_backfill_done"
NA_NS = uuid.UUID("6b1f3c0e-8a52-4f5e-9d1e-2c7a43e0b9a1")

_EVENT_COLS = ("gid", "dataset_key", "client_id", "identity", "portal", "form", "period_label",
               "rank", "at", "at_source", "pc")


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _real_arn(arn) -> str:
    a = str(arn or "").strip().upper()
    return "" if a in ("", "N/A", "NA", "UNKNOWN") else a


def event_rank(status, arn) -> int:
    """The ladder rank of a capture; an ARN on a not-yet-submitted row means it was submitted."""
    from core.vsdc.vsdc_assembler import get_status_rank
    rank = get_status_rank(status)
    if rank < 2 and _real_arn(arn):
        rank = 2
    return rank


def is_filing_capture(capture_method) -> bool:
    m = str(capture_method or "")
    return bool(m) and m not in NOT_FILINGS and not m.startswith("SGT_shadow")


def _payload(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        p = json.loads(raw) if raw else {}
        return p if isinstance(p, dict) else {}
    except Exception:
        return {}


def _form_of(payload: dict, fallback: str = "") -> str:
    raw_p = payload.get("raw_payload") if isinstance(payload.get("raw_payload"), dict) else {}
    return str(payload.get("filing_type") or raw_p.get("filing_type") or fallback or "")


def _ack_date(form: str, portal: str, arn: str):
    """An ITR acknowledgement ends in its filing date (DDMMYY). Other forms: None."""
    if "ITR" not in (form or "").upper() and "INCOME" not in (portal or "").upper():
        return None
    a = _real_arn(arn)
    if not re.fullmatch(r"\d{12,}", a):
        return None
    from core.sgt.specs.toolbox import ddmmyy_tail_date
    d = ddmmyy_tail_date(a)
    if d is None or d.year < 2015 or d > datetime.date.today() + datetime.timedelta(days=1):
        return None
    return d


def _portal_date(payload: dict):
    """SGT stores the portal's own filing date as 'YYYY-MM-DD 00:00:00'; a capture time has a real time."""
    raw_p = payload.get("raw_payload") if isinstance(payload.get("raw_payload"), dict) else {}
    fd = str(payload.get("filing_date") or raw_p.get("filing_date") or "").strip()
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:[ T]00:00(?::00)?)?", fd)
    if not m:
        return None
    try:
        return datetime.date.fromisoformat(m.group(1))
    except ValueError:
        return None


def _day_iso(d: datetime.date) -> str:
    """A date-only source as an instant: noon UTC, so it stays on that day in India."""
    return datetime.datetime(d.year, d.month, d.day, 12, 0, tzinfo=datetime.timezone.utc).isoformat()


def when_reached(rank: int, form: str, portal: str, arn, payload: dict, captured_at: str,
                 backfill: bool = False) -> tuple[str, str]:
    """(at, at_source) for a capture at `rank`, best source first (blueprint Part A step 3). The
    portal's filing date and the ITR ack date are SUBMISSION dates, so they only date rank 2."""
    if rank == 2:
        d = _ack_date(form, portal, arn)
        if d is not None:
            return _day_iso(d), (SRC_BACKFILL_ACK if backfill else SRC_ACK)
        d = _portal_date(payload)
        if d is not None:
            return _day_iso(d), (SRC_BACKFILL_PORTAL if backfill else SRC_PORTAL)
    return captured_at, (SRC_BACKFILL_CREATED if backfill else SRC_CAPTURE)


def _device() -> str:
    try:
        from core.vsdc.vsdc_alerts import device_name
        return device_name() or ""
    except Exception:
        return ""


class InsightsMixin:

    # ---------------------------------------------------------------- filing_events (Part A)

    def _record_filing_event(self, r_conn, *, dataset_key: str, client_id, identity, portal: str,
                             period_label: str, status, arn, capture_method, raw_payload_json,
                             filing_type: str = "", captured_at: str = "") -> bool:
        """Called inside insert_tracker_dump's transaction, after the row is written. Writes one
        event when this return first reaches a rank (any of 2..5), or first appears at all (rank 0).
        Never raises: a failure here must never stop the tracker row being written."""
        try:
            if not dataset_key or not is_filing_capture(capture_method) or not period_label:
                return False
            if dataset_key.endswith(":UNKNOWN:FORM:CURRENT"):
                return False
            rank = event_rank(status, arn)
            if rank not in EVENT_RANKS:
                return False
            row = r_conn.execute("SELECT MAX(rank), COUNT(*) FROM filing_events WHERE dataset_key = ?",
                                 (dataset_key,)).fetchone()
            best, n = (row[0], row[1]) if row else (None, 0)
            if n and rank <= (best if best is not None else -1):
                return False                       # no rank-up: a repeat capture writes nothing
            if rank == 0 and n:
                return False
            p = _payload(raw_payload_json)
            form = _form_of(p, filing_type)
            ranks = [rank]
            if rank >= 3 and (not n or best is None or best < 2):
                ranks.insert(0, 2)                 # first seen already verified: it was submitted too
            dev = _device()
            for r in ranks:
                at, src = when_reached(r, form, portal or "", arn, p, captured_at or _utc_now())
                r_conn.execute(
                    "INSERT INTO filing_events (gid, dataset_key, client_id, identity, portal, form, period_label, "
                    "rank, at, at_source, pc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (uuid.uuid4().hex, dataset_key, client_id, identity, portal, form, period_label,
                     r, at, src, dev))
            return True
        except Exception as e:
            print(f"[insights] filing event not written: {type(e).__name__}: {e}")
            return False

    def list_filing_events(self) -> list[dict]:
        with self._connect_raw() as conn:
            rows = conn.execute(f"SELECT {', '.join(_EVENT_COLS)} FROM filing_events ORDER BY at, id").fetchall()
        return [dict(zip(_EVENT_COLS, r)) for r in rows]

    def count_filing_events(self) -> int:
        with self._connect_raw() as conn:
            return conn.execute("SELECT COUNT(*) FROM filing_events").fetchone()[0]

    def backfill_filing_events(self, pause=None) -> int:
        """Once per office (the admin PC; the rows replicate): events for the past, from the ITR
        ack date, a portal-read filing date, the earliest capture of that rank in SRPF
        filing_history, then the surviving created_at. Only (dataset_key, rank) pairs that have
        no event yet are written. Returns how many were written."""
        if str(self.get_setting(BACKFILL_SETTING, "") or "") == "1":
            return 0
        best: dict = {}                            # (dataset_key, rank) -> candidate

        def offer(key, rank, at, src, info):
            if not key or rank not in EVENT_RANKS or not at:
                return
            k = (key, rank)
            order = BACKFILL_SOURCES.index(src)
            cur = best.get(k)
            if cur is None or (order, at) < (cur["order"], cur["at"]):
                best[k] = {**info, "rank": rank, "at": at, "src": src, "order": order}

        with self._connect_raw() as conn:
            rows = conn.execute(
                "SELECT dataset_key, client_id, unassigned_identity, portal, period_label, status, arn_number, "
                "capture_method, sera_payload(raw_payload_json) AS raw_payload_json, created_at "
                "FROM tracker_dump").fetchall()
        by_key_ident: dict = {}
        for key, cid, ident, portal, period, status, arn, method, raw, created in rows:
            if pause:
                pause()
            if not key or not is_filing_capture(method) or not period or key.endswith(":UNKNOWN:FORM:CURRENT"):
                continue
            p = _payload(raw)
            form = _form_of(p)
            ident = p.get("gstin") or p.get("pan") or ident or ""
            info = {"client_id": cid, "identity": ident, "portal": portal, "form": form, "period_label": period}
            by_key_ident[(str(ident).upper(), str(portal or ""), str(period or ""))] = (key, info)
            rank = event_rank(status, arn)
            for r in ([2, rank] if rank >= 3 else [rank]):
                at, src = when_reached(r, form, portal or "", arn, p, created, backfill=True)
                offer(key, r, at, src, info)

        # SRPF history: earlier captures of the same returns, kept per container on this PC
        try:
            containers = self.get_srpf_containers(limit=1_000_000) or []
        except Exception:
            containers = []
        for c in containers:
            for h in c.get("filing_history") or []:
                if pause:
                    pause()
                if not is_filing_capture(h.get("capture_method") or "x"):
                    continue
                p = _payload(h.get("raw_payload_json"))
                ident = str(h.get("gstin") or p.get("gstin") or p.get("pan") or c.get("pan") or "").upper()
                key_info = by_key_ident.get((ident, str(h.get("portal") or ""), str(h.get("period_label") or "")))
                key = p.get("dataset_key") or (key_info[0] if key_info else None)
                if not key:
                    continue
                info = key_info[1] if key_info else {
                    "client_id": c.get("client_id"), "identity": ident, "portal": h.get("portal"),
                    "form": _form_of(p), "period_label": h.get("period_label")}
                rank = event_rank(h.get("status"), h.get("arn"))
                for r in ([2, rank] if rank >= 3 else [rank]):
                    at, src = when_reached(r, info.get("form") or "", h.get("portal") or "", h.get("arn"), p,
                                           str(h.get("created_at") or ""), backfill=True)
                    if src == SRC_BACKFILL_CREATED:
                        src = SRC_BACKFILL_SRPF
                    offer(key, r, at, src, info)

        written = 0
        dev = _device()
        with self._connect_raw() as conn:
            have = {(k, r) for k, r in conn.execute("SELECT dataset_key, rank FROM filing_events")}
            for (key, rank), c in sorted(best.items(), key=lambda kv: kv[1]["at"]):
                if (key, rank) in have:
                    continue
                conn.execute(
                    "INSERT INTO filing_events (gid, dataset_key, client_id, identity, portal, form, period_label, "
                    "rank, at, at_source, pc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (uuid.uuid4().hex, key, c.get("client_id"), c.get("identity"), c.get("portal"), c.get("form"),
                     c.get("period_label"), rank, c["at"], c["src"], dev))
                written += 1
        self.set_setting(BACKFILL_SETTING, "1")
        return written

    # ---------------------------------------------------------------- Not applicable (Part D.3)

    def _client_gid(self, conn, client_id) -> str:
        row = conn.execute("SELECT gid FROM clients WHERE id = ?", (client_id,)).fetchone()
        return (row[0] if row and row[0] else f"local-{client_id}")

    def set_not_applicable(self, client_id: int, form: str, from_period: str = "", active: bool = True,
                           set_by: str = "") -> str:
        """Mark (or unmark) client x form as not applicable from `from_period` ('YYYY-MM', '' = always).
        One row per pair on every PC (its gid is derived from the client and form), so two PCs that
        mark the same pair write the same row."""
        from core.ltt.rules import canon
        f = canon(form)
        with self._connect() as conn:
            gid = uuid.uuid5(NA_NS, f"{self._client_gid(conn, client_id)}:{f}").hex
            now = _utc_now()
            row = conn.execute("SELECT id FROM insights_not_applicable WHERE gid = ?", (gid,)).fetchone()
            if row:
                conn.execute("UPDATE insights_not_applicable SET client_id = ?, form = ?, from_period = ?, "
                             "active = ?, set_by = ?, updated_at = ? WHERE gid = ?",
                             (client_id, f, from_period or "", 1 if active else 0, set_by, now, gid))
            else:
                conn.execute("INSERT INTO insights_not_applicable (gid, client_id, form, from_period, active, "
                             "set_by, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (gid, client_id, f, from_period or "", 1 if active else 0, set_by, now))
        return gid

    def list_not_applicable(self, active_only: bool = True) -> list[dict]:
        cols = ("gid", "client_id", "form", "from_period", "active", "set_by", "updated_at")
        sql = f"SELECT {', '.join(cols)} FROM insights_not_applicable"
        if active_only:
            sql += " WHERE active = 1"
        with self._connect() as conn:
            return [dict(zip(cols, r)) for r in conn.execute(sql + " ORDER BY id").fetchall()]

    # ---------------------------------------------------------------- attention (Part B)

    ATTENTION_ACTIONS = ("autofill", "autofill_extension", "autofill_playwright", "manual_assist",
                         "manual_copy", "sca_autofill", "sca_widget", "view")

    def list_attention_events(self, since_iso: str = "") -> list[tuple]:
        """(ts, action, client_id, service_id) from the shared audit_log, for the attention features."""
        marks = ", ".join("?" for _ in self.ATTENTION_ACTIONS)
        sql = (f"SELECT ts, action, client_id, service_id FROM audit_log WHERE client_id IS NOT NULL "
               f"AND action IN ({marks})")
        args = list(self.ATTENTION_ACTIONS)
        if since_iso:
            sql += " AND ts >= ?"
            args.append(since_iso)
        with self._connect() as conn:
            return conn.execute(sql + " ORDER BY ts", args).fetchall()

    # ---------------------------------------------------------------- clients, without secrets

    def insights_client_registry(self) -> list[dict]:
        """Active clients as {id, name, pan, gstins, service_ids}. Reads ONLY the identity, PAN and
        GSTIN columns: never a password or login-id column (blueprint rule 7). search_clients()
        is not used because it returns every value of the client, passwords included."""
        pan_re = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
        gstin_re = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]{3}$")
        with self._connect() as conn:
            cols = conn.execute("SELECT id, label, field_type, is_identity FROM mcl_columns "
                                "ORDER BY sort_order, id").fetchall()
            secret_ids = {r[0] for r in conn.execute(
                "SELECT userid_column_id FROM services UNION SELECT password_column_id FROM services")}
            wanted, name_ids = [], []
            for cid, label, ftype, is_ident in cols:
                lbl = str(label or "").lower()
                if ftype == "password" or "pass" in lbl or cid in secret_ids:
                    continue
                if is_ident or "pan" in lbl or "gst" in lbl:
                    wanted.append(cid)
                    if is_ident:
                        name_ids.append(cid)
            ccols = {r[1] for r in conn.execute("PRAGMA table_info(clients)")}
            tok = "client_id_token" if "client_id_token" in ccols else "NULL"
            out = {r[0]: {"id": r[0], "name": "", "pan": "", "gstins": [], "service_ids": [], "_token": r[1] or ""}
                   for r in conn.execute(f"SELECT id, {tok} FROM clients WHERE is_archived = 0")}
            if wanted:
                marks = ", ".join("?" for _ in wanted)
                vals: dict = {}
                for client_id, col_id, value in conn.execute(
                        f"SELECT client_id, column_id, value FROM client_values WHERE column_id IN ({marks})", wanted):
                    if client_id in out and value:
                        vals.setdefault(client_id, {})[col_id] = str(value).strip()
                for client_id, v in vals.items():
                    c = out[client_id]
                    for col_id in name_ids:
                        val = v.get(col_id, "")
                        if val and not pan_re.match(val.upper()) and not gstin_re.match(val.upper()):
                            c["name"] = val
                            break
                    for val in v.values():
                        u = val.upper()
                        if pan_re.match(u) and not c["pan"]:
                            c["pan"] = u
                        elif gstin_re.match(u) and u not in c["gstins"]:
                            c["gstins"].append(u)
                    if not c["pan"] and c["gstins"]:
                        c["pan"] = c["gstins"][0][2:12]
            for client_id, sid in conn.execute("SELECT client_id, service_id FROM client_services"):
                if client_id in out:
                    out[client_id]["service_ids"].append(sid)
        for c in out.values():                    # no name column filled: the client's token, never a PAN
            token = c.pop("_token")
            if not c["name"]:
                c["name"] = f"Client {token}" if token else f"Client #{c['id']}"
        return list(out.values())

    def insights_services(self) -> list[dict]:
        """{id, name, login_page_link} of every service: no selectors, no column ids."""
        with self._connect() as conn:
            return [{"id": r[0], "name": r[1] or "", "login_page_link": r[2] or ""}
                    for r in conn.execute("SELECT id, name, login_page_link FROM services ORDER BY id")]
