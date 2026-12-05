"""
sera_db/tracker_dump.py - Tracker Dump captures: insert, de-duplicate, peers, re-resolve, read, delete.

Split out of database.py; methods are unchanged. Mixed into SeraDatabase.
"""

import datetime
import json
import time
from core.dataset_key import NOT_CARRIER_SQL, compute_dataset_key as _compute_dataset_key

from sera_db.common import (
    SKELETON_NAME_REGEX,
    is_filed_dataset,
    is_sgt_capture,
    payload_device_name,
    payload_original_author,
    stamp_payload_original_author,
)


SCK_LOGIN = "SCK_Login"         # capture_method of a login SCK kept (not a filing); see core/rotation/new_client.py
REDACTED = "[hidden]"


def redact_payload(raw):
    """`raw` (a JSON string or a dict) with the SCK login password hidden (decision D2). The one
    helper every reader of a tracker-dump payload goes through; a payload that holds no
    `sck_login` comes back unchanged, untouched and unparsed."""
    if isinstance(raw, str):
        if "sck_login" not in raw:
            return raw
        try:
            data = json.loads(raw)
        except Exception:
            return raw
        out = redact_payload(data)
        return json.dumps(out)
    if isinstance(raw, dict):
        login = raw.get("sck_login")
        if isinstance(login, dict) and login.get("password"):
            return {**raw, "sck_login": {**login, "password": REDACTED}}
    return raw


RECOVERED_NAME_MARK = "/-"      # follows the client name of a row the ARN fixer corrected

COMPLETE_RANK = 4               # "Submitted & Verified" and above (get_status_rank)


class _NeedFull(Exception):
    """The incremental rebuild cannot decide exactly; the full rebuild runs instead."""


def is_complete(status, arn) -> bool:
    """A complete dataset: it has an ARN and its status is verified or processed. Derived from the row, so
    it needs no column and every existing row is covered. Such a row is never lowered by a re-read of the
    portal or by a peer's older view of it - only by a status change the user confirmed."""
    if not arn or str(arn).strip().upper() in ("N/A", "NA", ""):
        return False
    from core.vsdc.vsdc_assembler import get_status_rank
    return get_status_rank(status) >= COMPLETE_RANK


def _user_confirmed(payload) -> bool:
    """The payload says a lowered status was confirmed by the user (SGT's demotion dialog)."""
    try:
        p = json.loads(payload) if isinstance(payload, str) else payload
    except Exception:
        return False
    return isinstance(p, dict) and bool(p.get("status_correction")) and bool(p.get("status_confirmed"))


class TrackerDumpMixin:

    # The canonical key lives in core/dataset_key.py so SGT (live) builds exactly the same one.
    compute_dataset_key = staticmethod(_compute_dataset_key)

    def delete_sgt_rows_by_dataset_key(self, dataset_key: str) -> int:
        """Removes SGT's own row(s) for a dataset key it has superseded. Only rows SGT wrote
        (capture method "SGT...") are touched, so another engine's row under the same key -
        possible now that live SGT rows share the canonical keys - is never deleted."""
        if not dataset_key:
            return 0
        with self._connect_raw() as r_conn:
            cur = r_conn.execute(
                "DELETE FROM tracker_dump WHERE dataset_key = ? AND capture_method LIKE 'SGT%'", (dataset_key,))
            return cur.rowcount or 0

    def annotate_vsdc247(self, arn: str, block: dict) -> int:
        """Annotates SGT's row(s) for arn with the vsdc247 verification block (plan 6.4).
        Idempotent: merges raw_payload["vsdc247"] and raw_payload["vsdc247-v"],
        leaves all other keys and columns unchanged.
        Never goes through insert_tracker_dump. Returns count of updated rows."""
        clean_arn = (arn or "").strip().upper()
        if not clean_arn or not isinstance(block, dict):
            return 0
        v_block = dict(block)
        if "verified" not in v_block:
            v_block["verified"] = True
        if "status" not in v_block:
            v_block["status"] = "verified"
        updated = 0
        with self._connect_raw() as r_conn:
            rows = r_conn.execute(
                "SELECT id, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump "
                "WHERE capture_method LIKE 'SGT%' AND UPPER(TRIM(arn_number)) = ?",
                (clean_arn,),
            ).fetchall()
            for r_id, r_json in rows:
                try:
                    payload = json.loads(r_json) if r_json else {}
                except Exception:
                    payload = {}
                if not isinstance(payload, dict):
                    payload = {}
                if "raw_payload" in payload and isinstance(payload["raw_payload"], dict):
                    payload["raw_payload"]["vsdc247"] = dict(v_block)
                    payload["raw_payload"]["vsdc247-v"] = dict(v_block)
                payload["vsdc247"] = dict(v_block)
                payload["vsdc247-v"] = dict(v_block)
                new_json = json.dumps(payload, ensure_ascii=False)
                r_conn.execute(
                    "UPDATE tracker_dump SET raw_payload_json = ? WHERE id = ?",
                    (new_json, r_id),
                )
                updated += 1
        return updated

    def attach_arn_to_sgt_row(self, row_id: int, arn: str, block: dict = None) -> int:
        """Plan 6.5 fallback: SGT stored a filed return under its identity but without an ARN
        (the returns calendar row carries 'N/A'). Fill that missing ARN in place, so the OCR
        ledger's ARN and the SGT row become one dataset and later ARN lookups resolve. A row that
        already holds a real ARN is never overwritten. Returns 1 when the row was updated."""
        clean_arn = (arn or "").strip().upper()
        if not row_id or not clean_arn:
            return 0
        with self._connect_raw() as r_conn:
            row = r_conn.execute(
                "SELECT arn_number, sera_payload(raw_payload_json) AS raw_payload_json, capture_method FROM tracker_dump WHERE id = ?",
                (row_id,),
            ).fetchone()
            if not row:
                return 0
            current_arn, r_json, capture_method = row
            if not str(capture_method or "").startswith("SGT") or capture_method == "SGT_sdis_info":
                return 0
            current = (current_arn or "").strip().upper()
            if current and current not in ("N/A", "NA", "NONE", "UNKNOWN"):
                return 0
            try:
                payload = json.loads(r_json) if r_json else {}
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            if isinstance(block, dict) and block:
                v_block = dict(block)
                v_block.setdefault("verified", True)
                v_block.setdefault("status", "verified")
                if isinstance(payload.get("raw_payload"), dict):
                    payload["raw_payload"]["vsdc247"] = dict(v_block)
                    payload["raw_payload"]["vsdc247-v"] = dict(v_block)
                payload["vsdc247"] = dict(v_block)
                payload["vsdc247-v"] = dict(v_block)
                r_conn.execute(
                    "UPDATE tracker_dump SET arn_number = ?, raw_payload_json = ? WHERE id = ?",
                    (clean_arn, json.dumps(payload, ensure_ascii=False), row_id),
                )
            else:
                r_conn.execute(
                    "UPDATE tracker_dump SET arn_number = ? WHERE id = ?", (clean_arn, row_id))
            return 1

    def insert_vsdc247_flagged_row(self, row_dict: dict) -> int:
        """Inserts or updates an independent flagged row for an ARN missed by SGT (plan 6.5).
        capture_method = 'VSDC247_verify'
        dataset_key = 'V247:GST:<ARN>'"""
        arn = (row_dict.get("arn") or "").strip().upper()
        if not arn:
            return 0
        d_key = row_dict.get("dataset_key") or f"V247:GST:{arn}"
        portal = row_dict.get("portal") or "GST Portal"
        period = row_dict.get("period_label") or ""
        status = row_dict.get("status") or "Submitted"
        client_name = row_dict.get("client_name") or f"Pending_{arn}"
        unassigned_id = f"Pending_{arn}"
        capture_method = "VSDC247_verify"
        raw_payload = row_dict.get("raw_payload") or {}
        raw_json = json.dumps(raw_payload, ensure_ascii=False) if isinstance(raw_payload, dict) else str(raw_payload)
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with self._connect_raw() as r_conn:
            existing = r_conn.execute(
                "SELECT id FROM tracker_dump WHERE dataset_key = ? AND capture_method = 'VSDC247_verify'",
                (d_key,),
            ).fetchone()
            if existing:
                r_conn.execute(
                    "UPDATE tracker_dump SET raw_payload_json = ?, status = ?, period_label = ? WHERE id = ?",
                    (raw_json, status, period, existing[0]),
                )
                return existing[0]

            cur = r_conn.execute(
                """INSERT INTO tracker_dump
                   (client_id, unassigned_identity, service_id, portal, period_label, arn_number, capture_method, status, raw_payload_json, captured_by, created_at, dataset_key)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (None, unassigned_id, None, portal, period, arn, capture_method, status, raw_json, "VSDC247-V", now, d_key),
            )
            return cur.lastrowid

    def remove_vsdc247_flagged_row(self, arn: str) -> int:
        """Removes the independent flagged row when SGT later delivers the ARN (plan 6.5)."""
        clean_arn = (arn or "").strip().upper()
        if not clean_arn:
            return 0
        d_key = f"V247:GST:{clean_arn}"
        with self._connect_raw() as r_conn:
            cur = r_conn.execute(
                "DELETE FROM tracker_dump WHERE capture_method = 'VSDC247_verify' AND (arn_number = ? OR dataset_key = ?)",
                (clean_arn, d_key),
            )
            return cur.rowcount or 0


    @staticmethod
    def _convert_sgt_shadow_rows(conn) -> int:
        """
        SGT went live (2026-09-26): the rows it wrote in shadow mode become ordinary live rows.
        Each takes the canonical key (core/dataset_key.py) and merges with whatever row already
        holds that key - another engine's or another SGT row. The row with the higher submit
        status wins (the newer one on a tie), and the winner keeps the loser's ARN if it has
        none. Idempotent: once no "SGT_shadow" row is left it does nothing.
        """
        from core.vsdc.vsdc_assembler import get_status_rank
        rows = conn.execute(
            "SELECT id, portal, period_label, arn_number, status, sera_payload(raw_payload_json) AS raw_payload_json, created_at, dataset_key, unassigned_identity "
            "FROM tracker_dump WHERE capture_method = 'SGT_shadow' ORDER BY created_at, id").fetchall()
        converted = 0
        for r_id, r_port, r_period, r_arn, r_status, r_json, r_created, r_key, r_unassigned in rows:
            if conn.execute("SELECT 1 FROM tracker_dump WHERE id = ?", (r_id,)).fetchone() is None:
                continue                        # lost a merge to an earlier row in this loop
            try:
                p = json.loads(r_json) if r_json else {}
            except Exception:
                p = {}
            if not isinstance(p, dict):
                p = {}
            raw = p.get("raw_payload") if isinstance(p.get("raw_payload"), dict) else {}
            ident = p.get("gstin") or p.get("pan")
            if not ident:
                # Written before the client was known: keep it apart per SGT session, as live does.
                old = str(r_key or "").split(":")
                ident = old[2] if len(old) >= 5 and old[0] == "SGT" else (r_unassigned or "UNKNOWN")
            form = p.get("filing_type") or ""
            period = r_period or ""
            if not period and r_arn and r_arn != "N/A":
                period = f"ARN {r_arn}"
            key = _compute_dataset_key(r_port, ident, form, period)

            winner = (r_id, r_status, r_arn, r_created)
            losers = []
            for o_id, o_status, o_arn, o_created in conn.execute(
                    "SELECT id, status, arn_number, created_at FROM tracker_dump WHERE dataset_key = ? AND id != ?",
                    (key, r_id)).fetchall():
                challenger = (o_id, o_status, o_arn, o_created)
                if (get_status_rank(o_status), str(o_created or "")) > (get_status_rank(winner[1]), str(winner[3] or "")):
                    losers.append(winner)
                    winner = challenger
                else:
                    losers.append(challenger)
            arn = winner[2]
            if not arn or arn == "N/A":
                arn = next((l[2] for l in losers if l[2] and l[2] != "N/A"), arn)
            for l in losers:
                conn.execute("DELETE FROM tracker_dump WHERE id = ?", (l[0],))
            if winner[0] == r_id:
                p["capture_method"] = "SGT_live"
                p["dataset_key"] = key
                p.pop("supersedes_dataset_key", None)
                if raw:
                    raw["dataset_key"] = key
                    if isinstance(raw.get("source"), dict):
                        raw["source"]["mode"] = "live"
                conn.execute(
                    "UPDATE tracker_dump SET capture_method = 'SGT_live', dataset_key = ?, arn_number = ?, raw_payload_json = ? WHERE id = ?",
                    (key, arn, json.dumps(p, ensure_ascii=False), r_id))
            elif arn != winner[2]:
                conn.execute("UPDATE tracker_dump SET arn_number = ? WHERE id = ?", (arn, winner[0]))
            converted += 1
        if converted:
            print(f"[SGT] {converted} shadow-mode tracker row(s) converted to live rows")
        return converted

    def insert_tracker_dump(self, client_id: int = None, service_id: int = None, portal: str = None,
                            period_label: str = None, arn_number: str = None,
                            capture_method: str = "DOM_Tracker", status: str = "submitted",
                            raw_payload_json: str = None, captured_by: str = "System",
                            pan: str = None, session_id: str = None, filing_type: str = None,
                            dataset_key: str = None) -> dict:
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        candidates = self._extract_identity_candidates_from_payload(arn_number=arn_number, pan=pan, raw_payload_json=raw_payload_json)

        # If no identity found in wizard payload, attempt proximity resolution from same portal session.
        # Never for SGT: a row it sends without a PAN is one whose client it has NOT identified,
        # and "whoever was captured on this portal in the last 15 minutes" is how a filing lands
        # on the previous client. SGT re-sends the row under its client once it reads the PAN.
        # Only from a capture of THIS PC (see re_resolve_all_tracker_dumps): another PC's screen says
        # nothing about who this one was on.
        device = payload_device_name(raw_payload_json)
        near = False                    # the client came from a capture made shortly before
        if not candidates and portal and device and not is_sgt_capture(capture_method):
            prox_cand = self._resolve_session_proximity_candidate(portal, now, max_seconds=900, session_id=session_id,
                                                                  device=device)
            if prox_cand:
                candidates = [prox_cand]
                near = True

        valid_id = None
        valid_gid = None
        unassigned_identity = None
        matched_cand = None             # the candidate a saved client holds (core/sgt/evidence)
        ex_json = None                  # the payload of the row this one replaces

        # 1. Authoritative Match: Resolve identity against master.db vault
        with self._connect() as m_conn:
            m_cols = {r[1] for r in m_conn.execute("PRAGMA table_info(clients)").fetchall()}
            has_gid = "gid" in m_cols
            gid_col = ", c.gid" if has_gid else ""
            for cand in candidates:
                cand_clean = cand.strip().upper()
                row = m_conn.execute(
                    f"""SELECT cv.client_id{gid_col} FROM client_values cv
                       JOIN clients c ON c.id = cv.client_id
                       WHERE c.is_archived = 0 AND UPPER(TRIM(cv.value)) = ?
                       LIMIT 1""",
                    (cand_clean,)
                ).fetchone()
                if row:
                    valid_id = row[0]
                    matched_cand = cand_clean
                    if has_gid and len(row) > 1:
                        valid_gid = row[1]
                    break

            if not valid_id:
                if candidates:
                    unassigned_identity = candidates[0]
                elif client_id:
                    c_gid_col = ", gid" if has_gid else ""
                    row = m_conn.execute(
                        f"SELECT id{c_gid_col} FROM clients WHERE id = ? AND is_archived = 0", (client_id,)
                    ).fetchone()
                    if row:
                        valid_id = row[0]
                        if has_gid and len(row) > 1:
                            valid_gid = row[1]
                if not valid_id and not unassigned_identity:
                    unassigned_identity = f"Pending_{arn_number}" if arn_number and arn_number != "N/A" else "Unassigned"

        # Resolve incoming dataset key components
        page_url_norm = None
        incoming_form = filing_type or ""
        incoming_pref = ""
        status_correction = False
        user_confirmed = False
        p_obj = None
        cli_key = f"CLI_{valid_gid}" if valid_gid else (f"CLI_{valid_id}" if valid_id else None)
        taxpayer_id = pan or unassigned_identity or (candidates[0] if candidates else None) or cli_key
        
        if raw_payload_json:
            try:
                p_obj = json.loads(raw_payload_json) if isinstance(raw_payload_json, str) else raw_payload_json
                if isinstance(p_obj, dict):
                    raw_p = p_obj.get("raw_payload") if isinstance(p_obj.get("raw_payload"), dict) else {}
                    dataset_key = dataset_key or p_obj.get("dataset_key") or raw_p.get("dataset_key")
                    incoming_form = p_obj.get("filing_type") or raw_p.get("filing_type") or incoming_form
                    incoming_pref = p_obj.get("filing_preference") or raw_p.get("filing_preference") or ""
                    status_correction = bool(p_obj.get("status_correction"))
                    user_confirmed = status_correction and bool(p_obj.get("status_confirmed"))
                    taxpayer_id = p_obj.get("gstin") or p_obj.get("pan") or raw_p.get("gstin") or raw_p.get("pan") or taxpayer_id
                    page_url = p_obj.get("page_key") or p_obj.get("url") or raw_p.get("page_key") or raw_p.get("url")
                    if page_url and isinstance(page_url, str):
                        page_url_norm = page_url.strip().split("?")[0].rstrip("/").lower()
                    if valid_id:
                        cand_name = (
                            p_obj.get("client_name") or p_obj.get("name") or p_obj.get("taxpayer_name") or
                            raw_p.get("client_name") or raw_p.get("taxpayer_name") or raw_p.get("name") or ""
                        )
                        if cand_name and not SKELETON_NAME_REGEX.search(cand_name):
                            self._upgrade_client_name_if_placeholder(valid_id, cand_name)
            except Exception:
                page_url_norm = None

        final_dataset_key = dataset_key
        if not final_dataset_key or final_dataset_key.count(":") < 3 or "\n" in final_dataset_key:
            final_dataset_key = self.compute_dataset_key(
                portal=portal,
                identifier=taxpayer_id,
                form_type=incoming_form or filing_type,
                period_label=period_label,
                preference=incoming_pref
            )

        # 2. Write capture to rawPayload.db and update SRPF container
        is_replaced = False
        # SGT in SHADOW mode keeps its own rows. Every clean-up below - pending placeholders,
        # burst duplicates, draft supersession - only ever looks at rows of the SAME side, so a
        # shadow row can never replace, drop or purge another engine's capture and no other
        # engine can remove one. LIVE SGT rows (capture method "SGT_live", canonical keys) are
        # an ordinary engine's rows and merge with everyone else's.
        is_sgt_shadow = str(capture_method or "").startswith("SGT_shadow")
        same_engine = ("capture_method LIKE 'SGT_shadow%'" if is_sgt_shadow
                       else "(capture_method IS NULL OR capture_method NOT LIKE 'SGT_shadow%')")
        # SGT re-sends a row only when that dataset really changed (e.g. its status climbed
        # seconds after the ARN was read), under a stable key that already replaces the old
        # row - the 10-second ARN burst guard would throw exactly that update away.
        burst_guard = not str(capture_method or "").startswith("SGT")
        with self._connect_raw() as r_conn:
            td_cols = {r[1] for r in r_conn.execute("PRAGMA table_info(tracker_dump)").fetchall()}
            order_sec = "gid DESC" if "gid" in td_cols else "id DESC"

            # An unattributed capture (VSDC247 saw an ARN before it knew the client) is stored
            # as "Pending_<ARN>". When the SAME ARN arrives again with an identity it replaces
            # that placeholder - it must neither be dropped as a duplicate by the check below
            # nor leave the placeholder behind as a second row for one filing.
            incoming_resolved = bool(valid_id) or bool(
                unassigned_identity and not str(unassigned_identity).startswith("Pending_")
                and unassigned_identity != "Unassigned"
            )
            if arn_number and arn_number != "N/A" and incoming_resolved:
                r_conn.execute(
                    f"DELETE FROM tracker_dump WHERE unassigned_identity = ? AND arn_number = ? AND {same_engine}",
                    (f"Pending_{arn_number}", arn_number),
                )

            # Deduplication Check (for immediate identical bursts within 10s)
            if burst_guard and arn_number and arn_number != "N/A":
                cur = r_conn.execute(
                    f"SELECT id, client_id FROM tracker_dump WHERE arn_number = ? AND created_at >= ? AND {same_engine}",
                    (arn_number, (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(seconds=10)).isoformat())
                )
                row = cur.fetchone()
                if row:
                    return {
                        "id": row[0], "client_id": row[1], "service_id": service_id,
                        "portal": portal, "period_label": period_label, "arn_number": arn_number,
                        "capture_method": capture_method, "status": status, "created_at": now, "duplicate": True
                    }

            preserved_raw_notes = None
            preserved_raw_screenshot = None
            preserved_raw_screenshot_2 = None
            media_source_ids = []

            # Exact Dataset Matching: Unconditionally purge ALL older duplicates for this dataset_key
            # Monotonicity Guard: A submitted status must NEVER demote back to 'Not Submitted'!
            if final_dataset_key and not final_dataset_key.endswith(":UNKNOWN:FORM:CURRENT"):
                # Snapshot user notes/screenshots before purging duplicate rows
                try:
                    for m_id, m_notes, m_spath, m_spath2 in r_conn.execute(
                        f"SELECT id, notes, screenshot_path, screenshot_path_2 FROM tracker_dump WHERE dataset_key = ? "
                        f"AND ((notes IS NOT NULL AND notes != '') OR (screenshot_path IS NOT NULL AND screenshot_path != '') "
                        f"OR (screenshot_path_2 IS NOT NULL AND screenshot_path_2 != '')) "
                        f"ORDER BY created_at DESC, {order_sec}, id DESC",
                        (final_dataset_key,)
                    ).fetchall():
                        media_source_ids.append(m_id)
                        if preserved_raw_notes is None and m_notes:
                            preserved_raw_notes = m_notes
                        if preserved_raw_screenshot is None and m_spath:
                            preserved_raw_screenshot = m_spath
                        if preserved_raw_screenshot_2 is None and m_spath2:
                            preserved_raw_screenshot_2 = m_spath2
                except Exception:
                    pass
                ex_row = r_conn.execute(
                    f"SELECT status, arn_number, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump WHERE dataset_key = ? ORDER BY created_at DESC, {order_sec}, id DESC LIMIT 1",
                    (final_dataset_key,)
                ).fetchone()
                if ex_row:
                    ex_status, ex_arn, ex_json = ex_row
                    ex_author = payload_original_author(ex_json)
                    # A complete dataset (ARN + verified) is locked: the portal read again, a dashboard tile or an
                    # unasked "correction" cannot lower it. Only a change the user confirmed gets through.
                    if status_correction and not user_confirmed and is_complete(ex_status, ex_arn):
                        status_correction = False
                    try:
                        from core.vsdc.vsdc_assembler import get_status_rank
                        if get_status_rank(ex_status) > get_status_rank(status) and not status_correction:
                            status = ex_status
                    except Exception:
                        pass
                    # An ARN, once captured, is never dropped by a later row without one - also at an
                    # equal status (a dashboard tile "Filed" re-read after the filing carries no ARN).
                    if (not arn_number or arn_number == "N/A") and ex_arn and ex_arn != "N/A" and not status_correction:
                        arn_number = ex_arn
                    if ex_author and is_filed_dataset(ex_status, ex_arn) and isinstance(p_obj, dict):
                        # The first live filing owns the dataset: any later capture of it - another
                        # PC's live re-capture included, not only a history scan - keeps that author.
                        # An in-progress row has no author to lock: the PC that files it becomes one.
                        p_obj["original_author"] = ex_author
                        if isinstance(p_obj.get("raw_payload"), dict):
                            p_obj["raw_payload"]["original_author"] = ex_author
                        raw_payload_json = json.dumps(p_obj, ensure_ascii=False)
                del_cur = r_conn.execute("DELETE FROM tracker_dump WHERE dataset_key = ?", (final_dataset_key,))
                if del_cur.rowcount > 0:
                    is_replaced = True

            # If the dataset is completed (has an ARN), ensure original_author is filled with device_name()
            # if not already established by an earlier capture or incoming payload. Once filled, immutable.
            if is_filed_dataset(status, arn_number) and isinstance(p_obj, dict):
                if not payload_original_author(p_obj):
                    from core.vsdc.vsdc_alerts import device_name
                    dev_author = device_name()
                    p_obj["original_author"] = dev_author
                    if isinstance(p_obj.get("raw_payload"), dict):
                        p_obj["raw_payload"]["original_author"] = dev_author
                    raw_payload_json = json.dumps(p_obj, ensure_ascii=False)

            # Unsubmitted Draft Supersession Guard:
            # Only ONE unsubmitted draft can exist per (assessee, portal, period).
            # If an unsubmitted draft arrives, check if a submitted return already exists
            # for this assessee and period (if so, promote to submitted to avoid regressing).
            # Otherwise, purge any older unsubmitted draft rows for this assessee and period.
            if period_label:
                assessee_conds = []
                assessee_params = [portal, period_label]
                if valid_id:
                    assessee_conds.append("client_id = ?")
                    assessee_params.append(valid_id)
                if taxpayer_id:
                    assessee_conds.append("unassigned_identity = ?")
                    assessee_params.append(taxpayer_id)
                    assessee_conds.append("dataset_key LIKE ?")
                    assessee_params.append(f"%:{taxpayer_id}:%")

                if assessee_conds:
                    is_draft = status in ("Not Submitted", "Draft", "Visited / In Progress", "Draft / Personal Info", "Form Selected", "Pending")
                    if is_draft:
                        # Check if already submitted under any form for this period
                        chk_sql = f"""
                            SELECT id, client_id, status, arn_number, dataset_key FROM tracker_dump
                            WHERE portal = ?
                              AND period_label = ?
                              AND status NOT IN ('Not Submitted', 'Draft', '', 'Pending', 'Visited / In Progress', 'Draft / Personal Info', 'Form Selected')
                              AND status IS NOT NULL
                              AND ({' OR '.join(assessee_conds)})
                              AND {same_engine}
                            ORDER BY created_at DESC, {order_sec}, id DESC LIMIT 1
                        """
                        filed_row = r_conn.execute(chk_sql, assessee_params).fetchone()
                        if filed_row:
                            # Monotonicity Guard: Return is ALREADY filed for this assessee & period!
                            # Do not insert an unsubmitted draft alongside an already completed return.
                            return {
                                "id": filed_row[0], "client_id": filed_row[1], "service_id": service_id,
                                "portal": portal, "period_label": period_label, "arn_number": filed_row[3],
                                "capture_method": capture_method, "status": filed_row[2], "created_at": now,
                                "duplicate": True, "dataset_key": filed_row[4]
                            }

                    # Snapshot notes/screenshots from drafts about to be purged
                    try:
                        purge_media_sql = f"""
                            SELECT id, notes, screenshot_path, screenshot_path_2 FROM tracker_dump
                            WHERE portal = ?
                              AND period_label = ?
                              AND (status IN ('Not Submitted', 'Draft', 'Visited / In Progress', 'Draft / Personal Info', 'Form Selected', 'Pending') OR status IS NULL OR status = '')
                              AND ({' OR '.join(assessee_conds)})
                              AND {same_engine}
                              AND ((notes IS NOT NULL AND notes != '') OR (screenshot_path IS NOT NULL AND screenshot_path != '')
                                   OR (screenshot_path_2 IS NOT NULL AND screenshot_path_2 != ''))
                            ORDER BY created_at DESC, {order_sec}, id DESC
                        """
                        for m_id, m_notes, m_spath, m_spath2 in r_conn.execute(purge_media_sql, assessee_params).fetchall():
                            media_source_ids.append(m_id)
                            if preserved_raw_notes is None and m_notes:
                                preserved_raw_notes = m_notes
                            if preserved_raw_screenshot is None and m_spath:
                                preserved_raw_screenshot = m_spath
                            if preserved_raw_screenshot_2 is None and m_spath2:
                                preserved_raw_screenshot_2 = m_spath2
                    except Exception:
                        pass

                    # Purge prior unsubmitted drafts for this assessee & period
                    purge_sql = f"""
                        DELETE FROM tracker_dump
                        WHERE portal = ?
                          AND period_label = ?
                          AND (status IN ('Not Submitted', 'Draft', 'Visited / In Progress', 'Draft / Personal Info', 'Form Selected', 'Pending') OR status IS NULL OR status = '')
                          AND ({' OR '.join(assessee_conds)})
                          AND {same_engine}
                    """
                    del_unsub = r_conn.execute(purge_sql, assessee_params)
                    if del_unsub.rowcount > 0:
                        is_replaced = True

            # Fallback: URL check if dataset_key was insufficient on legacy rows
            if not is_replaced and page_url_norm and (capture_method == "DOM_Tracker" or capture_method.startswith("SDC_")):
                id_clauses = []
                id_vals = []
                if valid_id:
                    id_clauses.append("client_id = ?")
                    id_vals.append(valid_id)
                if unassigned_identity:
                    id_clauses.append("unassigned_identity = ?")
                    id_vals.append(unassigned_identity)
                if id_clauses:
                    url_sql = (f"SELECT id, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump WHERE ({' OR '.join(id_clauses)}) "
                               f"AND {same_engine} ORDER BY created_at DESC, {order_sec}, id DESC")
                    cur = r_conn.execute(url_sql, id_vals)
                    for r_id, r_json in cur.fetchall():
                        if r_json:
                            try:
                                c_obj = json.loads(r_json)
                                c_raw = c_obj.get("raw_payload") if isinstance(c_obj.get("raw_payload"), dict) else {}
                                c_url = c_obj.get("page_key") or c_obj.get("url") or c_raw.get("page_key") or c_raw.get("url")
                                if c_url and c_url.strip().split("?")[0].rstrip("/").lower() == page_url_norm:
                                    try:
                                        m_row = r_conn.execute("SELECT notes, screenshot_path, screenshot_path_2 FROM tracker_dump WHERE id = ?", (r_id,)).fetchone()
                                        if m_row:
                                            media_source_ids.append(r_id)
                                            if preserved_raw_notes is None and m_row[0]:
                                                preserved_raw_notes = m_row[0]
                                            if preserved_raw_screenshot is None and m_row[1]:
                                                preserved_raw_screenshot = m_row[1]
                                            if preserved_raw_screenshot_2 is None and m_row[2]:
                                                preserved_raw_screenshot_2 = m_row[2]
                                    except Exception:
                                        pass
                                    r_conn.execute("DELETE FROM tracker_dump WHERE id = ?", (r_id,))
                                    is_replaced = True
                                    break
                            except Exception:
                                pass

            # SGT's evidence block: how this row's client record was chosen, the blocks of the row it
            # replaces, and the user's wrong-client mark. Never allowed to stop the row being written.
            if isinstance(p_obj, dict):
                try:
                    from core.sgt import evidence
                    if evidence.finish_row(p_obj, candidates, matched_cand, near,
                                               bool(valid_id) and matched_cand is None, ex_json):
                        raw_payload_json = json.dumps(p_obj, ensure_ascii=False)
                except Exception as e:
                    print(f"[database] insert_tracker_dump: evidence notice: {e}")

            cur = r_conn.execute(
                """INSERT INTO tracker_dump
                   (client_id, unassigned_identity, service_id, portal, period_label, arn_number, capture_method, status, raw_payload_json, captured_by, created_at, dataset_key)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (valid_id, unassigned_identity, service_id, portal, period_label, arn_number, capture_method, status, raw_payload_json, captured_by, now, final_dataset_key)
            )
            dump_id = cur.lastrowid
            # Sera Insights Part A: the first time this return reaches a status rank. Never raises.
            self._record_filing_event(
                r_conn, dataset_key=final_dataset_key, client_id=valid_id,
                identity=taxpayer_id or unassigned_identity, portal=portal, period_label=period_label,
                status=status, arn=arn_number, capture_method=capture_method,
                raw_payload_json=raw_payload_json, filing_type=incoming_form or filing_type or "",
                captured_at=now)

            if (preserved_raw_notes is not None or preserved_raw_screenshot is not None
                    or preserved_raw_screenshot_2 is not None):
                upd_cur = r_conn.execute(
                    "UPDATE tracker_dump SET notes = COALESCE(?, notes), screenshot_path = COALESCE(?, screenshot_path), "
                    "screenshot_path_2 = COALESCE(?, screenshot_path_2) WHERE id = ?",
                    (preserved_raw_notes, preserved_raw_screenshot, preserved_raw_screenshot_2, dump_id)
                )
                if upd_cur.rowcount == 0:
                    print(f"[database] insert_tracker_dump: WARNING media could not be re-applied to new row id={dump_id} "
                          f"for dataset_key={final_dataset_key!r} (old source ids={media_source_ids})")

            # Update SRPF Unified Container (Key normalized by client_id if registered)
            if valid_id:
                container_key = f"CLI-{valid_id:05d}"
            elif candidates:
                container_key = candidates[0]
            else:
                container_key = unassigned_identity or f"UNASSIGNED_{dump_id}"

            self._update_srpf_container(
                r_conn,
                identity_key=container_key,
                client_id=valid_id,
                dump_row={
                    "portal": portal,
                    "period_label": period_label,
                    "arn_number": arn_number,
                    "capture_method": capture_method,
                    "status": status,
                    "raw_payload_json": raw_payload_json,
                    "captured_by": captured_by,
                    "created_at": now
                }
            )

        # A capture for an already registered client may carry details its MCL record lacks
        if valid_id and raw_payload_json:
            try:
                self.enrich_client_from_capture(valid_id, raw_payload_json)
            except Exception as e:
                print(f"[database] MCL enrichment from capture notice: {e}")

        self._bump_sync_revision_if_configured()

        return {
            "id": dump_id, "client_id": valid_id, "unassigned_identity": unassigned_identity, "service_id": service_id,
            "portal": portal, "period_label": period_label, "arn_number": arn_number,
            "capture_method": capture_method, "status": status, "created_at": now, "replaced": is_replaced,
            "dataset_key": final_dataset_key
        }

    def deduplicate_tracker_dumps(self) -> int:
        """
        Cleans up duplicate tracker_dump records in rawPayload.db, retaining
        only the most recent record per dataset_key or identical capture burst.
        Returns the number of deleted duplicate rows.
        """
        deleted_count = 0
        with self._connect_raw() as r_conn:
            cols = {r[1] for r in r_conn.execute("PRAGMA table_info(tracker_dump)").fetchall()}
            order_sec = "gid DESC" if "gid" in cols else "id DESC"

            # Remember the first live author of every dataset before collapsing duplicates: the
            # surviving (newest) row must inherit it, or a later capture from another PC would
            # become the "original author" of a return that PC never filed.
            author_by_key = {}
            for d_key, r_status, r_arn, r_json in r_conn.execute(
                f"SELECT dataset_key, status, arn_number, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump "
                f"WHERE dataset_key IS NOT NULL AND dataset_key != '' "
                f"AND dataset_key NOT LIKE '%:UNKNOWN:FORM:CURRENT' "
                f"AND sera_payload(raw_payload_json) LIKE '%original_author%' "
                f"ORDER BY created_at ASC, {order_sec}"
            ):
                author = payload_original_author(r_json)
                if author and is_filed_dataset(r_status, r_arn) and d_key not in author_by_key:
                    author_by_key[d_key] = author
            author_by_arn = {}
            for portal, arn, r_status, r_json in r_conn.execute(
                f"SELECT portal, arn_number, status, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump "
                f"WHERE arn_number IS NOT NULL AND arn_number != '' AND arn_number != 'N/A' "
                f"AND sera_payload(raw_payload_json) LIKE '%original_author%' "
                f"ORDER BY created_at ASC, {order_sec}"
            ):
                author = payload_original_author(r_json)
                if author and is_filed_dataset(r_status, arn) and (portal, arn) not in author_by_arn:
                    author_by_arn[(portal, arn)] = author

            # 1. Deduplicate by non-empty dataset_key (keep newest by created_at, gid)
            cur = r_conn.execute(f"""
                DELETE FROM tracker_dump
                WHERE rowid NOT IN (
                    SELECT rowid FROM (
                        SELECT rowid, ROW_NUMBER() OVER (
                            PARTITION BY dataset_key
                            ORDER BY created_at DESC, {order_sec}, id DESC
                        ) AS rn
                        FROM tracker_dump
                        WHERE dataset_key IS NOT NULL AND dataset_key != '' AND dataset_key NOT LIKE '%:UNKNOWN:FORM:CURRENT'
                    ) WHERE rn = 1
                )
                AND dataset_key IS NOT NULL AND dataset_key != '' AND dataset_key NOT LIKE '%:UNKNOWN:FORM:CURRENT'
            """)
            deleted_count += cur.rowcount

            # 2. Deduplicate exact duplicates by non-empty ARN
            cur2 = r_conn.execute(f"""
                DELETE FROM tracker_dump
                WHERE rowid NOT IN (
                    SELECT rowid FROM (
                        SELECT rowid, ROW_NUMBER() OVER (
                            PARTITION BY portal, arn_number
                            ORDER BY created_at DESC, {order_sec}, id DESC
                        ) AS rn
                        FROM tracker_dump
                        WHERE arn_number IS NOT NULL AND arn_number != '' AND arn_number != 'N/A'
                    ) WHERE rn = 1
                )
                AND arn_number IS NOT NULL AND arn_number != '' AND arn_number != 'N/A'
            """)
            deleted_count += cur2.rowcount

            # 3. Deduplicate exact duplicate bursts by (captured_by, created_at)
            cur3 = r_conn.execute(f"""
                DELETE FROM tracker_dump
                WHERE rowid NOT IN (
                    SELECT rowid FROM (
                        SELECT rowid, ROW_NUMBER() OVER (
                            PARTITION BY captured_by, created_at
                            ORDER BY created_at DESC, {order_sec}, id DESC
                        ) AS rn
                        FROM tracker_dump
                    ) WHERE rn = 1
                )
            """)
            deleted_count += cur3.rowcount

            # 4. Deduplicate unsubmitted drafts: Keep newest per (portal, period_label, client)
            cur4 = r_conn.execute(f"""
                DELETE FROM tracker_dump
                WHERE (status = 'Not Submitted' OR status IS NULL OR status = '' OR status = 'Pending')
                  AND rowid NOT IN (
                      SELECT rowid FROM (
                          SELECT rowid, ROW_NUMBER() OVER (
                              PARTITION BY portal, period_label, COALESCE(client_id, unassigned_identity)
                              ORDER BY created_at DESC, {order_sec}, id DESC
                          ) AS rn
                          FROM tracker_dump
                          WHERE (status = 'Not Submitted' OR status IS NULL OR status = '' OR status = 'Pending')
                      ) WHERE rn = 1
                  )
            """)
            deleted_count += cur4.rowcount

            # 5. Purge unsubmitted drafts if a submitted return already exists for that assessee + period
            cur5 = r_conn.execute("""
                DELETE FROM tracker_dump
                WHERE (status = 'Not Submitted' OR status IS NULL OR status = '' OR status = 'Pending')
                  AND EXISTS (
                      SELECT 1 FROM tracker_dump sub
                      WHERE sub.portal = tracker_dump.portal
                        AND sub.period_label = tracker_dump.period_label
                        AND COALESCE(sub.client_id, sub.unassigned_identity) = COALESCE(tracker_dump.client_id, tracker_dump.unassigned_identity)
                        AND sub.status NOT IN ('Not Submitted', '', 'Pending')
                        AND sub.status IS NOT NULL
                  )
            """)
            deleted_count += cur5.rowcount

            # Re-stamp the surviving rows with the dataset's first live author.
            for d_key, author in author_by_key.items():
                survivor = r_conn.execute(
                    f"SELECT id, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump WHERE dataset_key = ? "
                    f"ORDER BY created_at DESC, {order_sec}, id DESC LIMIT 1",
                    (d_key,)
                ).fetchone()
                if survivor and survivor[1]:
                    new_json = stamp_payload_original_author(survivor[1], author)
                    if new_json != survivor[1]:
                        r_conn.execute(
                            "UPDATE tracker_dump SET raw_payload_json = ? WHERE id = ?",
                            (new_json, survivor[0]))
            for (portal, arn), author in author_by_arn.items():
                survivor = r_conn.execute(
                    f"SELECT id, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump "
                    f"WHERE portal = ? AND arn_number = ? "
                    f"ORDER BY created_at DESC, {order_sec}, id DESC LIMIT 1",
                    (portal, arn)
                ).fetchone()
                if survivor and survivor[1]:
                    new_json = stamp_payload_original_author(survivor[1], author)
                    if new_json != survivor[1]:
                        r_conn.execute(
                            "UPDATE tracker_dump SET raw_payload_json = ? WHERE id = ?",
                            (new_json, survivor[0]))

        if deleted_count > 0:
            print(f"[database] deduplicate_tracker_dumps: Purged {deleted_count} duplicate tracker dump row(s).")
        return deleted_count

    def store_peer_tracker_dumps(self, dumps: list[dict]):
        """
        Receives pushed tracker_dump records from a peer workstation (via LAN sync)
        and inserts them into the local rawPayload.db, deduplicating by dataset_key,
        ARN, or capture timestamps and updating SRPF unified containers.
        """
        if not dumps:
            return
        
        inserted_any = False
        with self._connect_raw() as r_conn:
            for d in dumps:
                captured_by = d.get("captured_by")
                created_at = d.get("created_at")
                arn_number = (d.get("arn_number") or "").strip()
                portal = (d.get("portal") or "").strip()
                dataset_key = (d.get("dataset_key") or "").strip()

                # 1. Dataset Key Deduplication:
                # If dataset_key is present and specific, replace older duplicates or skip if incoming is older
                if dataset_key and not dataset_key.endswith(":UNKNOWN:FORM:CURRENT"):
                    td_cols = {r[1] for r in r_conn.execute("PRAGMA table_info(tracker_dump)").fetchall()}
                    order_sec = "gid DESC" if "gid" in td_cols else "id DESC"
                    cur = r_conn.execute(f"SELECT id, created_at, status, arn_number, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump WHERE dataset_key = ? ORDER BY created_at DESC, {order_sec}, id DESC", (dataset_key,))
                    existing = cur.fetchall()
                    if existing:
                        # A complete dataset here is not replaced by a lower view of it from another PC, however
                        # new - unless that PC's user confirmed the lowering.
                        try:
                            from core.vsdc.vsdc_assembler import get_status_rank
                            if (any(is_complete(e[2], e[3]) for e in existing)
                                    and get_status_rank(d.get("status")) < max(get_status_rank(e[2]) for e in existing)
                                    and not _user_confirmed(d.get("raw_payload_json"))):
                                continue
                        except Exception:
                            pass
                        existing_newest_created = existing[0][1] or ""
                        # If incoming record is newer or same timestamp, purge older duplicates and replace
                        if str(created_at or "") >= str(existing_newest_created):
                            # Keep the dataset's first live author (existing rows are newest-first),
                            # but only if that row is an actual filing.
                            ex_author = ""
                            for e in reversed(existing):
                                if not is_filed_dataset(e[2], e[3]):
                                    continue
                                ex_author = payload_original_author(e[4])
                                if ex_author:
                                    break
                            if ex_author:
                                d["raw_payload_json"] = stamp_payload_original_author(
                                    d.get("raw_payload_json"), ex_author)
                            r_conn.execute("DELETE FROM tracker_dump WHERE dataset_key = ?", (dataset_key,))
                        else:
                            # Incoming snapshot is older than what we already have
                            continue
                elif arn_number and arn_number != "N/A":
                    # 2. Duplicate check by (portal, arn_number) or (captured_by, created_at)
                    cur = r_conn.execute(
                        "SELECT id FROM tracker_dump WHERE (portal = ? AND arn_number = ?) OR (captured_by = ? AND created_at = ?)",
                        (portal, arn_number, captured_by, created_at)
                    )
                    if cur.fetchone():
                        continue
                else:
                    # 3. Fallback duplicate check by exact (captured_by, created_at)
                    cur = r_conn.execute(
                        "SELECT id FROM tracker_dump WHERE captured_by = ? AND created_at = ?",
                        (captured_by, created_at)
                    )
                    if cur.fetchone():
                        continue

                cur = r_conn.execute(
                    """INSERT INTO tracker_dump
                       (client_id, unassigned_identity, service_id, portal, period_label, arn_number, capture_method, status, raw_payload_json, captured_by, created_at, dataset_key)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        d.get("client_id"), d.get("unassigned_identity"), d.get("service_id"),
                        d.get("portal"), d.get("period_label"), d.get("arn_number"),
                        d.get("capture_method"), d.get("status"), d.get("raw_payload_json"),
                        d.get("captured_by"), d.get("created_at"), d.get("dataset_key")
                    )
                )
                dump_id = cur.lastrowid
                inserted_any = True

                # Update SRPF Unified Container on receiving node
                valid_id = d.get("client_id")
                unassigned_identity = d.get("unassigned_identity")
                if valid_id:
                    container_key = f"CLI-{valid_id:05d}"
                elif unassigned_identity:
                    container_key = unassigned_identity
                else:
                    container_key = f"UNASSIGNED_{dump_id}"

                try:
                    self._update_srpf_container(
                        r_conn,
                        identity_key=container_key,
                        client_id=valid_id,
                        dump_row={
                            "portal": portal,
                            "period_label": d.get("period_label"),
                            "arn_number": d.get("arn_number"),
                            "capture_method": d.get("capture_method"),
                            "status": d.get("status"),
                            "raw_payload_json": d.get("raw_payload_json"),
                            "created_at": created_at or ""
                        }
                    )
                except Exception as exc:
                    pass

        if inserted_any:
            # (The get_sync_metrics() cache is no longer cleared here: the counts are
            # display-only and refresh on their own, sync CPU blueprint A1.)

            # Trigger resolution in case new unassigned dumps matched an existing client
            try:
                now_ts = time.time()
                if now_ts - self._last_reresolve_ts > 10.0:
                    self.re_resolve_all_tracker_dumps()
                    self._last_reresolve_ts = now_ts
            except Exception:
                pass

    def upsert_sdc_session_timeline(self, session_data: dict) -> dict:
        """Upserts a full SDC Session Timeline audit trail in rawPayload.db."""
        if not session_data or not isinstance(session_data, dict):
            return None
        session_id = str(session_data.get("session_id") or "").strip()
        if not session_id:
            return None

        pan = str(session_data.get("pan") or "").strip().upper()
        client_name = str(session_data.get("client_name") or session_data.get("name") or "").strip()
        portal = str(session_data.get("portal") or "Income Tax").strip()
        status = str(session_data.get("status") or "active").strip()
        start_time = str(session_data.get("start_time") or datetime.datetime.now(datetime.timezone.utc).isoformat())
        end_time = session_data.get("end_time")
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()

        timeline = session_data.get("timeline") or []
        timeline_json = json.dumps(timeline, ensure_ascii=False)
        total_steps = len(timeline)

        # Resolve client_id if PAN exists
        client_id = session_data.get("client_id")
        if not client_id and pan:
            with self._connect() as m_conn:
                cur = m_conn.execute(
                    """SELECT cv.client_id FROM client_values cv
                       JOIN clients c ON c.id = cv.client_id
                       WHERE c.is_archived = 0 AND UPPER(TRIM(cv.value)) = ?
                       LIMIT 1""",
                    (pan,)
                )
                row = cur.fetchone()
                if row:
                    client_id = row[0]

        # Upgrade placeholder client name in master.db if a real scraped name arrived
        if client_id and client_name and not SKELETON_NAME_REGEX.search(client_name):
            try:
                self._upgrade_client_name_if_placeholder(client_id, client_name)
            except Exception as e:
                print(f"[database] Notice upgrading placeholder name for client #{client_id}: {e}")

        with self._connect_raw() as r_conn:
            r_conn.execute(
                """INSERT INTO sdc_session_timelines
                   (session_id, client_id, pan, client_name, portal, status, start_time, end_time, total_steps, timeline_json, last_updated)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                       client_id = COALESCE(excluded.client_id, sdc_session_timelines.client_id),
                       pan = CASE WHEN excluded.pan != '' THEN excluded.pan ELSE sdc_session_timelines.pan END,
                       client_name = CASE WHEN excluded.client_name != '' THEN excluded.client_name ELSE sdc_session_timelines.client_name END,
                       portal = excluded.portal,
                       status = excluded.status,
                       end_time = excluded.end_time,
                       total_steps = excluded.total_steps,
                       timeline_json = excluded.timeline_json,
                       last_updated = excluded.last_updated""",
                (session_id, client_id, pan, client_name, portal, status, start_time, end_time, total_steps, timeline_json, now)
            )

        self._bump_sync_revision_if_configured()

        return {
            "session_id": session_id,
            "client_id": client_id,
            "pan": pan,
            "client_name": client_name,
            "status": status,
            "total_steps": total_steps
        }

    def link_unassigned_tracker_dumps(self, client_id: int, identity_value: str) -> int:
        """Retroactively links all unassigned tracker_dump rows matching identity_value (PAN/TAN/GSTIN) to client_id in rawPayload.db."""
        clean = str(identity_value or "").strip().upper()
        if not clean or not client_id:
            return 0
        with self._connect_raw() as conn:
            cur = conn.execute(
                """UPDATE tracker_dump
                   SET client_id = ?, unassigned_identity = NULL
                   WHERE (client_id IS NULL OR client_id = 0)
                     AND (
                       UPPER(TRIM(unassigned_identity)) = ?
                       OR UPPER(TRIM(arn_number)) LIKE ?
                       OR UPPER(sera_payload(raw_payload_json)) LIKE ?
                     )""",
                (client_id, clean, f"%{clean}%", f"%{clean}%")
            )
            count = cur.rowcount
            # Also update client_raw_containers
            conn.execute("UPDATE client_raw_containers SET client_id = ? WHERE UPPER(identity_key) = ?", (client_id, clean))
            return count

    # ---------------------------------------------------------------- container rebuild (Lean Sync L1)

    _NOTES_UPSERT = """
        INSERT INTO client_container_notes (identity_key, client_id, notes, screenshot_path, screenshot_path_2, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(identity_key) DO UPDATE SET
            client_id = COALESCE(excluded.client_id, client_container_notes.client_id),
            notes = CASE WHEN client_container_notes.notes IS NULL OR client_container_notes.notes = '' THEN excluded.notes ELSE client_container_notes.notes END,
            screenshot_path = CASE WHEN client_container_notes.screenshot_path IS NULL OR client_container_notes.screenshot_path = '' THEN excluded.screenshot_path ELSE client_container_notes.screenshot_path END,
            screenshot_path_2 = CASE WHEN client_container_notes.screenshot_path_2 IS NULL OR client_container_notes.screenshot_path_2 = '' THEN excluded.screenshot_path_2 ELSE client_container_notes.screenshot_path_2 END,
            updated_at = excluded.updated_at
    """
    _NOTES_WHERE = ("((notes IS NOT NULL AND notes != '') OR (screenshot_path IS NOT NULL AND screenshot_path != '') "
                    "OR (screenshot_path_2 IS NOT NULL AND screenshot_path_2 != ''))")
    _DUMP_COLS = ("id, client_id, unassigned_identity, portal, period_label, arn_number, capture_method, status, "
                  "sera_payload(raw_payload_json) AS raw_payload_json, captured_by, created_at")

    def _identity_map_now(self) -> tuple:
        """(unarchived client ids -> token, identity -> client id) from master.db, as the rebuild uses them."""
        with self._connect() as m_conn:
            all_clients = {r[0]: r[1] for r in m_conn.execute("SELECT id, client_id_token FROM clients WHERE is_archived = 0").fetchall()}
            identity_to_cid = {}
            for cid in all_clients:
                cdata = self._fetch_client_full(m_conn, cid)
                if cdata:
                    for col_id, val in cdata.get("values", {}).items():
                        if val and isinstance(val, str):
                            clean_v = val.strip().upper()
                            if len(clean_v) in (10, 15):
                                identity_to_cid[clean_v] = cid
                                if len(clean_v) == 15:
                                    identity_to_cid[clean_v[2:12]] = cid
        return all_clients, identity_to_cid

    def _preserved_notes(self, r_conn, keys=None) -> dict:
        """identity_key -> (notes, screenshot, screenshot 2, client id) to carry across a rebuild;
        ``keys``: only these keys (None = all)."""
        preserved = {}
        for table in ("client_container_notes", "client_raw_containers"):
            try:
                for row in r_conn.execute(
                        f"SELECT identity_key, notes, screenshot_path, screenshot_path_2, client_id FROM {table} WHERE {self._NOTES_WHERE}"):
                    if (keys is None or str(row[0]).strip().upper() in keys) and row[0] not in preserved:
                        preserved[row[0]] = (row[1], row[2], row[3], row[4])
            except Exception:
                pass
        return preserved

    def _migrate_container_notes(self, r_conn, preserved: dict, old_ckey: str, c_key: str, new_cid) -> None:
        """A row's container key changed (e.g. PAN -> CLI-00005): its old key's notes move to the new key."""
        if old_ckey == c_key or old_ckey not in preserved:
            return
        old_n, old_s, old_s2, _ = preserved.pop(old_ckey)
        if c_key not in preserved:
            preserved[c_key] = (old_n, old_s, old_s2, new_cid)
        from datetime import datetime
        try:
            r_conn.execute("DELETE FROM client_container_notes WHERE identity_key = ?", (old_ckey,))
            r_conn.execute(self._NOTES_UPSERT, (c_key, new_cid, old_n, old_s, old_s2, datetime.now().isoformat()))
            print(f"[database] re_resolve_all_tracker_dumps: notes/screenshot for identity_key={old_ckey!r} "
                  f"could not be carried over under the old key (migrated to {c_key}); preserved in client_container_notes.")
        except Exception:
            pass

    def _restore_container_notes(self, r_conn, preserved: dict) -> None:
        from datetime import datetime
        now_iso = datetime.now().isoformat()
        for identity_key, val in preserved.items():
            notes, screenshot_path, screenshot_path_2 = val[0], val[1], val[2]
            cid = val[3] if len(val) > 3 else None
            try:
                r_conn.execute(self._NOTES_UPSERT, (identity_key, cid, notes, screenshot_path, screenshot_path_2, now_iso))
            except Exception:
                pass
            cur = r_conn.execute(
                "UPDATE client_raw_containers SET notes = ?, screenshot_path = ?, screenshot_path_2 = ? WHERE identity_key = ?",
                (notes, screenshot_path, screenshot_path_2, identity_key))
            r_conn.execute("UPDATE client_raw_container_light SET notes = ? WHERE identity_key = ?", (notes, identity_key))
            if cur.rowcount == 0:
                print(f"[database] re_resolve_all_tracker_dumps: notes/screenshot for identity_key={identity_key!r} "
                      f"could not be carried over (no container has that key after the rebuild); safely preserved in client_container_notes.")

    def _fold_row(self, r_conn, c_key: str, new_cid, d: dict) -> None:
        self._update_srpf_container(
            r_conn, identity_key=c_key, client_id=new_cid,
            dump_row={"portal": d["portal"], "period_label": d["period_label"], "arn_number": d["arn_number"],
                      "capture_method": d["capture_method"], "status": d.get("status"),
                      "raw_payload_json": d["raw_payload_json"], "captured_by": d.get("captured_by"),
                      "created_at": d["created_at"]})

    def _direct_facts(self, d: dict) -> tuple:
        """(identity candidates, capturing PC) read from one row's payload."""
        return (self._extract_identity_candidates_from_payload(arn_number=d["arn_number"], raw_payload_json=d["raw_payload_json"]),
                payload_device_name(d.get("raw_payload_json")))

    def re_resolve_all_tracker_dumps(self) -> int:
        """Scans all rows in tracker_dump (rawPayload.db), matches true PAN/GSTIN/TAN against master.db, and rebuilds unified containers.
        Also refills every row's facts (Lean Sync L1), so later rebuilds can be incremental."""
        from sera_db import tracker_facts as tf
        updated_count = 0
        all_clients, identity_to_cid = self._identity_map_now()
        with self._connect_raw() as r_conn:
            tf.ensure_tables(r_conn)
            # One write transaction from the read to the facts: a row changed by another writer
            # meanwhile cannot get facts marked fresh that describe its old content.
            r_conn.execute("BEGIN IMMEDIATE")
            cur = r_conn.execute(f"SELECT {self._DUMP_COLS} FROM tracker_dump ORDER BY created_at, id")
            dumps = [dict(zip([col[0] for col in cur.description], row)) for row in cur.fetchall()]
            r_conn.execute("DELETE FROM tracker_dump_facts")
            r_conn.execute("DELETE FROM tracker_dump_fact_cands")
            if not dumps:
                tf.store_identity_map(r_conn, identity_to_cid, all_clients)
                return 0

            # 1. Proximity matching for wizard submissions with empty candidates.
            # Never for SGT (as in insert_tracker_dump): a row it sends without a PAN/GSTIN is one whose
            # client it has NOT identified, and it re-sends the row under its client once it reads it.
            # This loop used to give such a row the client of whatever row came before it on the
            # portal - from ANY PC, since the tracker is office-wide - so a filing done on one PC sat on
            # the client open on another PC until SGT re-sent it (2026-10-13), and for good when the
            # session ended without the client. For the other engines: only a row of the SAME PC.
            earlier = {}          # (portal, device) -> rows so far, in rebuild order
            for d in dumps:
                d["cands"], d["device_name"] = self._direct_facts(d)
                group = earlier.setdefault((d.get("portal"), d["device_name"]), [])
                d["effective_candidates"] = tf.effective_candidates(
                    d["cands"], d, group, is_sgt_capture(d.get("capture_method")))
                group.append(d)

            # 2. Update tracker_dump and rebuild client_raw_containers cleanly.
            # notes/screenshots are user-entered, not derived from tracker_dump.
            # Preserve from client_container_notes (stable primary table) and client_raw_containers (cache).
            preserved_notes = self._preserved_notes(r_conn)
            r_conn.execute("DELETE FROM client_raw_containers")
            r_conn.execute("DELETE FROM client_raw_container_light")
            for d in dumps:
                cands = d["effective_candidates"]
                new_cid, new_unassigned, c_key, old_ckey = tf.resolve(d, cands, identity_to_cid, all_clients)
                if d["client_id"] != new_cid or d["unassigned_identity"] != new_unassigned:
                    r_conn.execute("UPDATE tracker_dump SET client_id = ?, unassigned_identity = ? WHERE id = ?",
                                   (new_cid, new_unassigned, d["id"]))
                    updated_count += 1
                self._migrate_container_notes(r_conn, preserved_notes, old_ckey, c_key, new_cid)
                self._fold_row(r_conn, c_key, new_cid, d)
                tf.write_facts(r_conn, d["id"], d["cands"], d["device_name"], d.get("portal"),
                               d.get("created_at"), d.get("capture_method"), c_key)

            self._restore_container_notes(r_conn, preserved_notes)
            tf.store_identity_map(r_conn, identity_to_cid, all_clients)
        self.last_rebuild = {"mode": "full", "rows": len(dumps), "containers": None, "keys": None}
        return updated_count

    def re_resolve_tracker_dumps(self) -> dict | None:
        """Lean Sync L1: rebuilds only the containers touched since the last rebuild, giving exactly
        what re_resolve_all_tracker_dumps() would. Affected rows = rows whose facts are stale (any
        insert / update / delete since, from any writer) + their nearby rows (same portal and PC,
        within 15 minutes) + rows whose identities or client changed in master.db + every row of
        every container those rows were in before or are in after.

        Returns {"rows", "containers", "keys", "updated"} or None when the full rebuild must run
        instead (rows without facts, an old FACTS_VERSION, no stored identity map, or more than
        MAX_INCREMENTAL_ROWS affected rows). Writes nothing when it returns None."""
        from sera_db import tracker_facts as tf
        norm = tf.norm_key
        all_clients, identity_to_cid = self._identity_map_now()
        with self._connect_raw() as r_conn:
            tf.ensure_tables(r_conn)
            r_conn.execute("BEGIN IMMEDIATE")
            if tf.needs_full(r_conn):
                return None
            old_ident, old_clients = tf.load_identity_map(r_conn)
            if old_ident is None and (identity_to_cid or all_clients):
                return None

            def facts_of(ids) -> dict:
                out = {}
                ids = list(ids)
                for i in range(0, len(ids), 500):
                    part = ids[i:i + 500]
                    for r in r_conn.execute(
                            "SELECT id, stale, container_key, candidates_json, device_name, portal, created_at, capture_method "
                            f"FROM tracker_dump_facts WHERE id IN ({','.join('?' * len(part))})", part):
                        out[r[0]] = {"id": r[0], "stale": r[1], "container_key": r[2],
                                     "cands": json.loads(r[3]) if r[3] else [], "device_name": r[4] or "",
                                     "portal": r[5], "created_at": r[6], "capture_method": r[7]}
                return out

            def rows_of(ids) -> dict:
                out = {}
                ids = list(ids)
                for i in range(0, len(ids), 500):
                    part = ids[i:i + 500]
                    cur = r_conn.execute(f"SELECT {self._DUMP_COLS} FROM tracker_dump WHERE id IN ({','.join('?' * len(part))})", part)
                    names = [c[0] for c in cur.description]
                    for r in cur.fetchall():
                        out[r[0]] = dict(zip(names, r))
                return out

            def neighbours(f) -> set:
                """Rows of the same portal and PC within the nearby window of ``f`` (a facts dict)."""
                if not f.get("created_at") or not f.get("device_name"):
                    return set()
                try:
                    t0 = tf.parse_ts(f["created_at"])
                except Exception:
                    raise _NeedFull()
                out = set()
                for rid, ca in r_conn.execute(
                        "SELECT id, created_at FROM tracker_dump_facts WHERE device_name = ? AND portal IS ?",
                        (f["device_name"], f.get("portal"))):
                    try:
                        if ca and abs((tf.parse_ts(ca) - t0).total_seconds()) <= tf.NEARBY_SECONDS:
                            out.add(rid)
                    except Exception:
                        raise _NeedFull()
                return out

            try:
                # 1. Stale rows: refresh their facts from the payload (only these are parsed).
                stale = {r[0]: r[1] for r in r_conn.execute("SELECT id, stale FROM tracker_dump_facts WHERE stale > 0")}
                if len(stale) > tf.MAX_INCREMENTAL_ROWS:
                    return None
                before = facts_of(stale)
                current = rows_of(stale)
                rows, keys = set(), set()
                fresh = {}                        # id -> facts dict for rows whose facts are recomputed
                for rid, f in before.items():
                    if f["container_key"]:
                        keys.add(norm(f["container_key"]))
                    rows |= neighbours(f)
                    d = current.get(rid)
                    if d is None:
                        continue                  # deleted: its old container and neighbours are rebuilt
                    cands, device = self._direct_facts(d)
                    nf = {"id": rid, "cands": cands, "device_name": device, "portal": d.get("portal"),
                          "created_at": d.get("created_at"), "capture_method": d.get("capture_method")}
                    fresh[rid] = nf
                    rows.add(rid)
                    rows |= neighbours(nf)
                    keys.add(norm(tf.stored_key(d)))
                    if cands:
                        keys.add(norm(cands[0]))        # where insert_tracker_dump may have folded a new row
                deleted = [rid for rid in before if rid not in current]

                # 2. Clients whose identities or archive state changed in master.db.
                changed_cids, changed_idents = set(), set()
                for ident in set(old_ident or {}) | set(identity_to_cid):
                    a, b = (old_ident or {}).get(ident), identity_to_cid.get(ident)
                    if a != b:
                        changed_idents.add(ident)
                        changed_cids |= {c for c in (a, b) if c}
                changed_cids |= set(old_clients or ()) ^ set(all_clients)
                for ident in changed_idents:
                    rows |= {r[0] for r in r_conn.execute("SELECT id FROM tracker_dump_fact_cands WHERE cand = ?", (ident,))}
                for cid in changed_cids:
                    keys.add(norm(f"CLI-{cid:05d}"))
                    rows |= {r[0] for r in r_conn.execute("SELECT id FROM tracker_dump WHERE client_id = ?", (cid,))}
                rows -= set(deleted)

                # 3. Close over containers: every row of every key before / after.
                facts = facts_of(rows)
                facts.update(fresh)
                expanded, resolved = set(), {}
                data = {}
                while True:
                    todo_keys = keys - expanded
                    for k in todo_keys:
                        rows |= {r[0] for r in r_conn.execute("SELECT id FROM tracker_dump_facts WHERE container_key = ?", (k,))}  # stored normalised
                    expanded |= todo_keys
                    rows -= set(deleted)
                    if len(rows) > tf.MAX_INCREMENTAL_ROWS:
                        return None
                    missing = rows - set(data)
                    if missing:
                        data.update(rows_of(missing))
                        facts.update(facts_of(missing - set(facts)))
                        rows &= set(data) & set(facts)   # a row gone without a facts change (should not happen)
                    # resolve rows not resolved yet
                    for rid in sorted(rows - set(resolved)):
                        d, f = data[rid], facts[rid]
                        d["device_name"] = f["device_name"]
                        group = self._earlier_rows(r_conn, f, fresh, facts_of)
                        eff = tf.effective_candidates(f["cands"], d, group, is_sgt_capture(d.get("capture_method")))
                        resolved[rid] = tf.resolve(d, eff, identity_to_cid, all_clients)
                        keys |= {norm(resolved[rid][2]), norm(resolved[rid][3])}
                        if f.get("container_key"):
                            keys.add(norm(f["container_key"]))
                    if not (keys - expanded) and not (rows - set(resolved)):
                        break
            except _NeedFull:
                return None

            # 4. Write: tracker_dump columns, notes moves, then the containers of every key, from scratch.
            order = sorted(rows, key=lambda rid: (data[rid].get("created_at") is not None, data[rid].get("created_at") or "", rid))
            preserved = self._preserved_notes(r_conn, keys)
            for k in keys:
                r_conn.execute("DELETE FROM client_raw_containers WHERE identity_key = ?", (k,))
                r_conn.execute("DELETE FROM client_raw_container_light WHERE identity_key = ?", (k,))
            updated = 0
            for rid in order:
                d = data[rid]
                new_cid, new_unassigned, c_key, old_ckey = resolved[rid]
                if d["client_id"] != new_cid or d["unassigned_identity"] != new_unassigned:
                    r_conn.execute("UPDATE tracker_dump SET client_id = ?, unassigned_identity = ? WHERE id = ?",
                                   (new_cid, new_unassigned, rid))
                    updated += 1
                self._migrate_container_notes(r_conn, preserved, old_ckey, c_key, new_cid)
                self._fold_row(r_conn, c_key, new_cid, d)
            for rid in order:
                f = facts[rid]
                tf.write_facts(r_conn, rid, f["cands"], f["device_name"], f.get("portal"),
                               f.get("created_at"), f.get("capture_method"), resolved[rid][2])
            for rid in deleted:
                r_conn.execute("DELETE FROM tracker_dump_facts WHERE id = ?", (rid,))
                r_conn.execute("DELETE FROM tracker_dump_fact_cands WHERE id = ?", (rid,))
            self._restore_container_notes(r_conn, preserved)
            if changed_idents or changed_cids:
                tf.store_identity_map(r_conn, identity_to_cid, all_clients)
        result = {"rows": len(rows), "containers": len(keys), "keys": sorted(keys), "updated": updated,
                  "changed_ids": sorted(rows | set(deleted))}
        self.last_rebuild = dict(result, mode="incremental")
        return result

    def _earlier_rows(self, r_conn, f: dict, fresh: dict, facts_of) -> list:
        """Rows of ``f``'s portal and PC that come before it in rebuild order (created_at, id), each
        {created_at, cands}; facts recomputed in this run win over stored ones."""
        if not f.get("created_at") or not f.get("device_name"):
            return []
        ids = [r[0] for r in r_conn.execute(
            "SELECT f.id FROM tracker_dump_facts f JOIN tracker_dump t ON t.id = f.id "
            "WHERE f.device_name = ? AND f.portal IS ?", (f["device_name"], f.get("portal")))]
        got = facts_of(ids)
        got.update(fresh)                 # a changed row's new PC / portal counts, not its stored one
        key = (f.get("created_at") is not None, f.get("created_at") or "", f["id"])
        group = [g for g in got.values()
                 if g["device_name"] == f["device_name"] and g.get("portal") == f.get("portal")
                 and (g.get("created_at") is not None, g.get("created_at") or "", g["id"]) < key]
        group.sort(key=lambda g: (g.get("created_at") is not None, g.get("created_at") or "", g["id"]))
        return group


    @staticmethod
    def _payload_field_sql(*paths: str) -> str:
        """SQL that reads the first non-empty of some JSON paths out of raw_payload_json (NULL when the
        payload is not JSON at all, so one bad row cannot fail the whole list query)."""
        parts = [f"NULLIF(json_extract(sera_payload(raw_payload_json), '{p}'), '')" for p in paths]
        return f"CASE WHEN json_valid(sera_payload(raw_payload_json)) THEN COALESCE({', '.join(parts)}) END"

    def get_tracker_dumps(self, client_id: int = None, limit: int = 200, search_query: str = None,
                          slim: bool = False, dump_id: int = None) -> list[dict]:
        """Reads tracker_dump entries from rawPayload.db and enriches them with client names from master.db.

        slim=True is for the list view: the payload itself is not transferred. The three things the
        list shows from it (the submission status, the device name, the client name) are read out of
        the payload inside SQLite, so the rows are the same as a full read would give them. Slim rows
        have raw_payload_json == "" and "_slim": True; fetch one row with dump_id=... when its payload
        is needed. limit=-1 means no limit."""
        with self._connect_raw() as r_conn:
            extra = ""
            if slim:
                extra = (", " + self._payload_field_sql("$.status", "$.raw_payload.status") + " AS payload_status"
                         + ", " + self._payload_field_sql("$.device_name", "$.raw_payload.device_name") + " AS device_name"
                         + ", " + self._payload_field_sql("$.client_name", "$.name", "$.taxpayer_name",
                                                          "$.raw_payload.client_name", "$.raw_payload.client_temp_name")
                         + " AS payload_name"
                         + ", " + self._payload_field_sql("$.raw_payload.recovered_by.tool", "$.recovered_by.tool") + " AS recovered_tool"
                         + ", " + self._payload_field_sql("$.original_author", "$.raw_payload.original_author") + " AS payload_original_author")
            payload_col = "''" if slim else "sera_payload(raw_payload_json) AS raw_payload_json"
            sql = ("SELECT id, client_id, unassigned_identity, service_id, portal, "
                   "period_label, arn_number, capture_method, status, "
                   f"{payload_col}, captured_by, created_at, dataset_key, notes{extra} "
                   "FROM tracker_dump WHERE " + NOT_CARRIER_SQL)     # SDIS carrier rows are not datasets (S.4)
            params = []
            if client_id:
                sql += " AND client_id = ?"
                params.append(client_id)
            if dump_id is not None:
                sql += " AND id = ?"
                params.append(dump_id)
            if search_query:
                sql += " AND (arn_number LIKE ? OR portal LIKE ? OR period_label LIKE ? OR unassigned_identity LIKE ? OR dataset_key LIKE ?)"
                q = f"%{search_query}%"
                params.extend([q, q, q, q, q])
            sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
            params.append(limit)

            cur = r_conn.execute(sql, params)
            rows = cur.fetchall()

        if not rows:
            return []

        # Enrich client names and tokens from master.db (Batch Optimized)
        client_map = {}
        with self._connect() as m_conn:
            unique_cids = {r[1] for r in rows if r[1]}
            if unique_cids:
                try:
                    client_map = self._fetch_clients_batch(m_conn, unique_cids)
                except Exception:
                    client_map = {}
            for cid in unique_cids:
                if cid not in client_map:
                    client_map[cid] = {"name": f"CLI-{cid:05d}", "pan": "", "is_unassigned": False}

        # Batch resolve names for unassigned identities from client_raw_containers
        unassigned_map = {}
        unique_unassigned = {r[2] for r in rows if not r[1] and r[2]}
        if unique_unassigned:
            with self._connect_raw() as r_conn:
                try:
                    placeholders = ",".join("?" for _ in unique_unassigned)
                    c_rows = r_conn.execute(
                        f"SELECT identity_key, company_name, proprietor_name FROM client_raw_containers WHERE identity_key IN ({placeholders})",
                        list(unique_unassigned)
                    ).fetchall()
                    for c_row in c_rows:
                        c_key = c_row[0]
                        c_comp = c_row[1] or ""
                        c_prop = c_row[2] or ""
                        cand = c_prop or c_comp
                        if cand and not SKELETON_NAME_REGEX.search(cand):
                            unassigned_map[c_key] = cand
                except Exception:
                    pass

        results = []
        for r in rows:
            cid = r[1]
            unassigned_id = r[2]
            slim = len(r) > 14
            raw_json_str = r[9] or ""
            p_obj = None
            if raw_json_str and raw_json_str != "{}":
                try:
                    p_obj = json.loads(raw_json_str) if isinstance(raw_json_str, str) else raw_json_str
                except Exception:
                    pass
            elif slim and r[16]:
                # slim row: the payload's name fields, read in SQL, stand in for the payload below
                p_obj = {"client_name": r[16]}

            # A row mr_fixer corrected (core/sdis/arn_fixer.py) shows "/-" right after the client's name.
            if slim:
                recovered = bool(r[17]) if len(r) > 17 else False
            else:
                rp = p_obj.get("raw_payload") if isinstance(p_obj, dict) else None
                recovered = isinstance(rp, dict) and isinstance(rp.get("recovered_by"), dict) and bool(rp["recovered_by"].get("tool"))
            mark = RECOVERED_NAME_MARK if recovered else ""

            if cid and cid in client_map:
                info = dict(client_map[cid])
                info["name"] = f"{info['name']}{mark}"
            elif unassigned_id:
                # 1. Try container map
                c_name = unassigned_map.get(unassigned_id, "")
                # 2. Try raw_payload_json if container lookup didn't yield a real name
                if not c_name or SKELETON_NAME_REGEX.search(c_name):
                    if isinstance(p_obj, dict):
                        c_name = (
                            p_obj.get("client_name") or p_obj.get("name") or p_obj.get("taxpayer_name") or
                            (p_obj.get("raw_payload", {}).get("client_name") if isinstance(p_obj.get("raw_payload"), dict) else "") or
                            (p_obj.get("raw_payload", {}).get("client_temp_name") if isinstance(p_obj.get("raw_payload"), dict) else "") or ""
                        )
                if c_name and not SKELETON_NAME_REGEX.search(c_name):
                    info = {"name": f"{c_name}{mark} ({unassigned_id})", "pan": unassigned_id, "is_unassigned": True}
                else:
                    info = {"name": f"Unregistered (PAN: {unassigned_id})", "pan": unassigned_id, "is_unassigned": True}
            else:
                info = {"name": "Unregistered Client", "pan": "", "is_unassigned": True}

            row = {
                "id": r[0], "client_id": cid, "unassigned_identity": unassigned_id,
                "is_unassigned": info.get("is_unassigned", False),
                "client_name": info["name"], "pan": info["pan"],
                "service_id": r[3], "service_name": r[4] or "Portal", "portal": r[4] or "",
                "period_label": r[5] or "", "arn_number": r[6] or "N/A", "capture_method": r[7] or "DOM_Tracker",
                "status": r[8] or "submitted", "raw_payload_json": redact_payload(r[9] or "{}"), "captured_by": r[10] or "System",
                "created_at": r[11], "dataset_key": r[12] if len(r) > 12 else "", "notes": r[13] if len(r) > 13 else ""
            }
            if slim:
                orig_author_val = (r[18] if len(r) > 18 else "") or ""
                row.update({
                    "_slim": True,
                    "payload_status": r[14],
                    "device_name": r[15] or "",
                    "original_author": orig_author_val,
                    "payload_original_author": orig_author_val,
                })
            else:
                orig_author_val = ""
                if isinstance(p_obj, dict):
                    orig_author_val = (
                        p_obj.get("original_author") or
                        (p_obj.get("raw_payload", {}).get("original_author") if isinstance(p_obj.get("raw_payload"), dict) else "") or ""
                    )
                row["original_author"] = orig_author_val
            results.append(row)

        # Default chronological entry organisation: latest entry at top
        results.sort(key=lambda x: (str(x.get("created_at") or ""), x.get("id") or 0), reverse=True)
        return results

    def get_sck_login(self, dump_id: int) -> dict:
        """The unredacted `sck_login` block (user_id, identity, name_found, password) of an
        SCK_Login row, for creating the client from it. {} for any other row."""
        with self._connect_raw() as conn:
            row = conn.execute("SELECT capture_method, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump WHERE id = ?",
                               (dump_id,)).fetchone()
        if not row or row[0] != SCK_LOGIN:
            return {}
        try:
            data = json.loads(row[1] or "{}")
        except Exception:
            return {}
        login = data.get("sck_login") if isinstance(data, dict) else None
        return dict(login) if isinstance(login, dict) else {}

    def strip_sck_password(self, dump_id: int) -> bool:
        """Remove `sck_login.password` from the row once the client was saved with it."""
        with self._connect_raw() as conn:
            row = conn.execute("SELECT sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump WHERE id = ? AND capture_method = ?",
                               (dump_id, SCK_LOGIN)).fetchone()
            if not row:
                return False
            try:
                data = json.loads(row[0] or "{}")
            except Exception:
                return False
            login = data.get("sck_login") if isinstance(data, dict) else None
            if not isinstance(login, dict) or "password" not in login:
                return False
            login.pop("password", None)
            login["password_moved_to_client"] = True
            conn.execute("UPDATE tracker_dump SET raw_payload_json = ? WHERE id = ?",
                         (json.dumps(data), dump_id))
            conn.commit()
        return True

    # ── SGT evidence (core/sgt/evidence.py) ──────────────────────────────────
    def is_tracker_dump_marked_wrong(self, dump_id: int) -> bool:
        with self._connect_raw() as conn:
            row = conn.execute("SELECT sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump WHERE id = ?", (dump_id,)).fetchone()
        from core.sgt import evidence
        return bool(row) and evidence.is_marked_wrong(row[0] or "")

    def mark_tracker_dump_wrong_client(self, dump_id: int, wrong: bool = True) -> bool:
        """Sets or clears the user's "this row is on the wrong client" mark. It lives in the payload,
        so Sera Sync carries it to every PC. Nothing else about the row changes."""
        from core.sgt import evidence
        from core.vsdc.vsdc_alerts import device_name
        with self._connect_raw() as conn:
            row = conn.execute("SELECT sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump WHERE id = ?", (dump_id,)).fetchone()
            if not row:
                return False
            new_json = evidence.set_wrong_mark(row[0], wrong, device_name(),
                                                   datetime.datetime.now().isoformat(timespec="seconds"))
            if new_json is None:
                return False
            conn.execute("UPDATE tracker_dump SET raw_payload_json = ? WHERE id = ?", (new_json, dump_id))
        self._bump_sync_revision_if_configured()
        return True

    def sgt_evidence_entries(self) -> list[dict]:
        """The SGT tracker rows worth a look, for the evidence export: rows marked wrong, rows whose
        evidence block carries a flag, and rows sitting on a client that does not hold the row's own
        PAN / GSTIN (this last check also covers rows older than the evidence block)."""
        from core.sgt import evidence
        cols = ("id", "client_id", "unassigned_identity", "portal", "period_label", "arn_number",
                "capture_method", "status", "raw_payload_json", "captured_by", "created_at", "dataset_key")
        with self._connect_raw() as r_conn:
            rows = [dict(zip(cols, r)) for r in r_conn.execute(
                f"SELECT {', '.join(cols)} FROM tracker_dump WHERE capture_method LIKE 'SGT%' "
                f"AND {NOT_CARRIER_SQL} ORDER BY created_at DESC, id DESC").fetchall()]
        ids_by_client = {}
        wanted = {r["client_id"] for r in rows if r["client_id"]}
        if wanted:
            with self._connect() as m_conn:
                for cid, value in m_conn.execute("SELECT client_id, value FROM client_values").fetchall():
                    if cid in wanted:
                        ids_by_client.setdefault(cid, set()).update(evidence.id_forms([value]))
        out = []
        for r in rows:
            cid = r["client_id"]
            entry = evidence.export_entry(r, ids_by_client.get(cid, set()) if cid else None)
            if entry is not None:
                out.append(entry)
        return out

    def get_tracker_dump_media(self, dump_id: int) -> dict:
        with self._connect_raw() as conn:
            cur = conn.execute("SELECT notes, screenshot_path, screenshot_path_2 FROM tracker_dump WHERE id = ?", (dump_id,))
            row = cur.fetchone()
            if row:
                return {"notes": row[0] or "", "screenshot_path": row[1] or "", "screenshot_path_2": row[2] or ""}
            return {"notes": "", "screenshot_path": "", "screenshot_path_2": ""}

    def save_tracker_dump_media(self, dump_id: int, notes: str, screenshot_path: str,
                                screenshot_path_2: str | None = None) -> bool:
        """Saves notes and up to two screenshots. `screenshot_path_2=None` preserves the existing
        second screenshot (so older callers cannot wipe it); pass "" to clear it."""
        with self._connect_raw() as conn:
            # One read up front: an autosave that changes nothing must not rewrite the row
            # (or its payload JSON) every second. Only a changed notes value touches
            # raw_payload_json; screenshot paths alone are two cheap columns.
            row = conn.execute(
                "SELECT notes, screenshot_path, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump WHERE id = ?",
                (dump_id,)
            ).fetchone()
            old_notes = (row[0] if row else "") or ""
            old_path = (row[1] if row else "") or ""
            raw_json = row[2] if row else None
            keep_slot2 = screenshot_path_2 is None
            old_path_2 = None
            if not keep_slot2:
                try:
                    r2 = conn.execute(
                        "SELECT screenshot_path_2 FROM tracker_dump WHERE id = ?", (dump_id,)
                    ).fetchone()
                    old_path_2 = (r2[0] if r2 else "") or ""
                except Exception:
                    old_path_2 = None
            new_path_2 = old_path_2 if keep_slot2 else (screenshot_path_2 or "")

            if (row is not None and old_notes == (notes or "")
                    and old_path == (screenshot_path or "")
                    and (old_path_2 is None or old_path_2 == new_path_2)):
                return True

            if keep_slot2:
                cur = conn.execute(
                    "UPDATE tracker_dump SET notes = ?, screenshot_path = ? WHERE id = ?",
                    (notes, screenshot_path, dump_id)
                )
            else:
                cur = conn.execute(
                    "UPDATE tracker_dump SET notes = ?, screenshot_path = ?, screenshot_path_2 = ? WHERE id = ?",
                    (notes, screenshot_path, screenshot_path_2, dump_id)
                )

            # Also store notes inside raw_payload_json so it connects seamlessly to DRS and sync
            if raw_json and old_notes != (notes or ""):
                try:
                    payload = json.loads(raw_json) if isinstance(raw_json, str) else raw_json
                    if isinstance(payload, dict):
                        payload["notes"] = notes
                        conn.execute(
                            "UPDATE tracker_dump SET raw_payload_json = ? WHERE id = ?",
                            (json.dumps(payload), dump_id)
                        )
                except Exception:
                    pass
            return cur.rowcount > 0

    def delete_tracker_dump(self, dump_id: int) -> bool:
        with self._connect_raw() as conn:
            cur = conn.execute("DELETE FROM tracker_dump WHERE id = ?", (dump_id,))
            res = cur.rowcount > 0
        return res

    def clear_tracker_dumps(self) -> int:
        with self._connect_raw() as conn:
            cur = conn.execute("DELETE FROM tracker_dump")
            count = cur.rowcount
        return count
