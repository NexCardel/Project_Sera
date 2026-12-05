"""
sera_db/srpf.py - SRPF client containers and identity resolution for captures.

Split out of database.py; methods are unchanged. Mixed into SeraDatabase.
"""

import datetime
import json
import re
from functools import lru_cache
from typing import Optional

from sera_db.common import payload_device_name


@lru_cache(maxsize=8)
def _profile_of_json(raw_payload_json: str) -> dict:
    """extract_profile_from_payload for a JSON string, remembered: one capture is profiled
    by both the container update and the client enrichment. Callers must not mutate it."""
    from ui.utils.profile_parser import extract_profile_from_payload
    return extract_profile_from_payload(raw_payload_json)


_NO_ARN = {"", "N/A", "NA", "-", "NONE", "NULL"}


def _real_arn(arn) -> str:
    """The ARN/ack number, or "" for the placeholders a capture without one carries ("N/A")."""
    a = str(arn or "").strip()
    return "" if a.upper() in _NO_ARN else a


def _form_key(portal) -> str:
    """The return form of a history portal, canonical: "GST Portal (GSTR-3B)" -> "GSTR3B"."""
    p = str(portal or "")
    m = re.search(r"\(([^()]*)\)\s*$", p)
    return re.sub(r"[^A-Z0-9]", "", (m.group(1) if m else p).upper())


def _same_filing_form(a, b) -> bool:
    """One filing re-captured: the same form, or a generic name and its numbered variant
    ("ITR" / "ITR4"). Different forms never share a history entry, even with the same ARN."""
    x, y = _form_key(a), _form_key(b)
    if not x or not y or x == y:
        return True
    short, long_ = sorted((x, y), key=len)
    return not short[-1].isdigit() and re.fullmatch(re.escape(short) + r"\d{1,2}", long_) is not None


_GSTIN_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def valid_gstin(text) -> str:
    """The GSTIN when it is well-formed and its check character agrees, else "". A misread
    GSTIN (one wrong character) must not become a second registration of the client."""
    g = str(text or "").strip().upper()
    if not re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]", g):
        return ""
    total = 0
    for i, ch in enumerate(g[:14]):
        v = _GSTIN_CHARS.index(ch) * (2 if i % 2 else 1)
        total += v // 36 + v % 36
    return g if _GSTIN_CHARS[(36 - total % 36) % 36] == g[14] else ""


def _light_history(hist: list) -> list:
    """A filing history without the (large) raw payload of each filing."""
    from sera_db.common import payload_original_author
    out = []
    for h in hist:
        entry = {k: v for k, v in h.items() if k != "raw_payload_json"}
        if not entry.get("original_author") and h.get("raw_payload_json"):
            author = payload_original_author(h["raw_payload_json"])
            if author:
                entry["original_author"] = author
        out.append(entry)
    return out


_MONTHS = {m: i + 1 for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"))}


def _period_date(label) -> Optional[datetime.date]:
    """When a period label starts, to order periods: "September (FY 2026-27)", "AY 2026-27", "Jun - 2026".
    None when the label is not a readable period."""
    from core.sgt.specs.toolbox import period_start
    d = period_start(label)
    if d:
        return d
    text = str(label or "")
    m = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", text, re.I)
    y = re.search(r"\b(20\d{2})\b", text)
    return datetime.date(int(y.group(1)), _MONTHS[m.group(1).lower()], 1) if m and y else None


def headline_entry(hist: list) -> Optional[dict]:
    """The filing a container's list row stands for. The latest period captured (by the period itself, the
    capture order when a label cannot be read); in it, the form that has been submitted - the last captured
    of them if several - otherwise the form captured last. Its status is the period's status."""
    from core.vsdc.vsdc_assembler import get_status_rank
    entries = [h for h in hist if isinstance(h, dict)]
    if not entries:
        return None
    dated = [(_period_date(h.get("period_label")), i, h) for i, h in enumerate(entries)]
    known = [t for t in dated if t[0] is not None]
    if known:
        top = max(t[0] for t in known)
        group = [t[2] for t in known if t[0] == top]
    else:
        group = [entries[-1]]
    group.sort(key=lambda h: str(h.get("created_at") or ""))
    submitted = [h for h in group if get_status_rank(h.get("status")) >= 2]
    return (submitted or group)[-1]


def _latest_payload_status(hist: list, entry: Optional[dict] = None) -> Optional[str]:
    """The status the latest filing's payload states itself (what the tracker's status
    resolver looks for), or None. entry: that filing, when it is not the last of the history."""
    if not hist:
        return None
    raw = (entry if entry is not None else hist[-1]).get("raw_payload_json")
    try:
        obj = json.loads(raw) if isinstance(raw, str) and raw else raw
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    inner = obj.get("raw_payload") if isinstance(obj.get("raw_payload"), dict) else {}
    return obj.get("status") or inner.get("status") or None

from core.dataset_key import SDIS_INFO_METHOD


def _json_obj(raw) -> dict:
    try:
        obj = json.loads(raw) if isinstance(raw, str) and raw else raw
    except Exception:
        return {}
    return obj if isinstance(obj, dict) else {}


def sdis_info_of(payload: dict):
    """A tracker row's SDIS key (blueprint S.4): {portal, portal_profile, others, at}, or None."""
    raw = payload.get("raw_payload") if isinstance(payload.get("raw_payload"), dict) else {}
    info = raw.get("sdis") or payload.get("sdis")
    return info if isinstance(info, dict) else None


def fold_sdis(aggregates: dict, profiles: dict, info) -> None:
    """Folds one row's SDIS key into the container's two JSON columns, in place:
    raw_aggregates {portal: {field: {value, updated_at, history: [{value, at}]}}} - the value with
    the latest `at` wins and every change is kept (D20); a value carried again unchanged is no
    change - and portal_profiles {portal: {field: value}}, latching (a longer value that contains
    the held one replaces it). The same rows give the same columns in any rebuild."""
    if not isinstance(info, dict) or not info.get("portal"):
        return
    portal, at = str(info["portal"]), str(info.get("at") or "")
    for fld, value in (info.get("others") or {}).items():
        if value in (None, ""):
            continue
        value = str(value)
        held = (aggregates.get(portal) or {}).get(fld) or {}
        hist = [h for h in held.get("history") or () if isinstance(h, dict)]
        if not any(h.get("value") == value and h.get("at") == at for h in hist):
            hist.append({"value": value, "at": at})
        hist.sort(key=lambda h: str(h.get("at") or ""))
        changes = []
        for h in hist:
            if not changes or changes[-1]["value"] != h["value"]:
                changes.append(h)
        aggregates.setdefault(portal, {})[fld] = {"value": changes[-1]["value"], "updated_at": changes[-1]["at"],
                                                  "history": changes}
    for fld, value in (info.get("portal_profile") or {}).items():
        if value in (None, ""):
            continue
        value = str(value)
        pp = profiles.setdefault(portal, {})
        held = pp.get(fld)
        if not held or (len(value) > len(held) and held in value):
            pp[fld] = value


def sdis_value_rows(aggregates: dict, profiles: dict, labels: dict) -> list:
    """[(portal, [(label, shown value)])] for the client detail window and the container view:
    Profile builder values first, then Others values (with how many values were seen)."""
    out = []
    for portal in sorted(set(aggregates or {}) | set(profiles or {})):
        pairs = [(labels.get(f) or f, str(v)) for f, v in sorted((profiles.get(portal) or {}).items()) if v]
        for f, slot in sorted((aggregates.get(portal) or {}).items()):
            if not isinstance(slot, dict) or slot.get("value") in (None, ""):
                continue
            n = len(slot.get("history") or ())
            pairs.append((labels.get(f) or f, str(slot["value"]) + (f"  ({n} values seen)" if n > 1 else "")))
        if pairs:
            out.append((portal, pairs))
    return out


class SrpfMixin:

    def sdis_field_labels(self) -> dict:
        """{sdis_mcl field name: label}; {} when the table cannot be read."""
        try:
            return {r["name"]: r.get("label") or r["name"] for r in self.list_sdis_mcl()}
        except Exception:
            return {}

    # ---------------- Tracker Dump Subsystem (VSDC & Extension) ----------------

    def _extract_identity_candidates_from_payload(self, arn_number: str = None, pan: str = None, raw_payload_json: str = None) -> list[str]:
        """Extracts all legal identity candidates (PAN, GSTIN, TAN) from payload and ARN."""
        import re
        candidates = []

        def _add(val):
            if val and isinstance(val, (str, int)):
                cleaned = str(val).strip().upper()
                if not cleaned:
                    return
                # Valid 10-char PAN
                if re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", cleaned):
                    if cleaned not in candidates:
                        candidates.append(cleaned)
                # Valid 15-char GSTIN
                elif re.match(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$", cleaned):
                    if cleaned not in candidates:
                        candidates.append(cleaned)
                    pan_part = cleaned[2:12]
                    if re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", pan_part) and pan_part not in candidates:
                        candidates.append(pan_part)
                # Valid 10-char TAN
                elif re.match(r"^[A-Z]{4}[0-9]{5}[A-Z]$", cleaned):
                    if cleaned not in candidates:
                        candidates.append(cleaned)

        if pan:
            _add(pan)

        if arn_number:
            arn_str = str(arn_number).strip()
            if arn_str.upper().startswith("PROFILE-") or arn_str.upper().startswith("PROF-"):
                token = arn_str.split("-", 1)[1].strip()
                _add(token)
            elif re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", arn_str.upper()):
                _add(arn_str)

        def _scan_deep(item, depth=6):
            if depth <= 0 or item is None:
                return
            if isinstance(item, dict):
                # SGT-I's advisory notes are never identity evidence (blueprint 14.2 rule 4)
                # ... nor is SGT's evidence block: it describes the capture, it must never steer it
                item = {k: v for k, v in item.items() if k not in ("sgt_i", "sgt_ev")}
                # Priority target keys first
                for k, v in item.items():
                    k_lower = str(k).lower()
                    if any(target in k_lower for target in ("entitynum", "entityid", "userpan", "pan", "gstin", "tan", "userid", "taxpayer", "submitby", "acknum")):
                        if isinstance(v, (str, int)):
                            _add(v)
                # Traverse child objects and values
                for k, v in item.items():
                    if isinstance(v, (dict, list)):
                        _scan_deep(v, depth - 1)
                    elif isinstance(v, (str, int)):
                        _add(v)
            elif isinstance(item, list):
                for v in item:
                    _scan_deep(v, depth - 1)

        if raw_payload_json:
            try:
                payload = json.loads(raw_payload_json) if isinstance(raw_payload_json, str) else raw_payload_json
                _scan_deep(payload)
            except Exception:
                pass

        return candidates

    def _update_srpf_container(self, r_conn, identity_key: str, client_id: Optional[int], dump_row: dict):
        """SRPF Stage 1: Groups raw capture entries into a unified client container in rawPayload.db."""
        from ui.utils.profile_parser import extract_profile_from_payload
        if not identity_key:
            return
        clean_key = str(identity_key).strip().upper()
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        dump_ts = dump_row.get("created_at") or now
        cur = r_conn.execute("SELECT * FROM client_raw_containers WHERE identity_key = ?", (clean_key,))
        existing = cur.fetchone()

        payload_obj = dump_row.get("raw_payload_json") or "{}"
        if isinstance(payload_obj, str):
            try:
                payload_obj = json.loads(payload_obj)
            except Exception:
                payload_obj = {}

        raw_for_profile = dump_row.get("raw_payload_json")
        new_profile = (_profile_of_json(raw_for_profile) if isinstance(raw_for_profile, str) and raw_for_profile
                       else extract_profile_from_payload(payload_obj))
        sdis = sdis_info_of(payload_obj) if isinstance(payload_obj, dict) else None
        # An SDIS carrier row only carries Others / Profile builder values: never a filing, never a capture.
        carrier = dump_row.get("capture_method") == SDIS_INFO_METHOD
        # the registration this filing belongs to (a PAN can hold several GSTINs, each filing its own returns)
        entry_gstin = (valid_gstin(payload_obj.get("gstin") if isinstance(payload_obj, dict) else "")
                       or valid_gstin(new_profile.get("gstin")))
        from sera_db.common import payload_original_author
        entry_author = payload_original_author(payload_obj)

        if existing:
            # existing schema: (identity_key, client_id, company_name, proprietor_name, pan, gstin, tan, phone, email, dob, user_id, portal_profiles, filing_history, raw_aggregates, total_captures, last_updated)
            cid = client_id or existing[1]
            comp = existing[2] or new_profile.get("company_name") or ""
            prop = existing[3] or new_profile.get("proprietor_name") or ""
            pan_val = new_profile.get("pan") or existing[4] or ""
            gst_val = new_profile.get("gstin") or existing[5] or ""
            tan_val = new_profile.get("tan") or existing[6] or ""
            ph_val = new_profile.get("phone") or existing[7] or ""
            em_val = new_profile.get("email") or existing[8] or ""
            dob_val = new_profile.get("dob") or existing[9] or ""
            uid_val = new_profile.get("user_id") or existing[10] or ""

            try:
                hist = json.loads(existing[12]) if existing[12] else []
            except Exception:
                hist = []

            tot_caps = (existing[14] or 0) + (0 if carrier else 1)
            existing_ts = str(existing[15] or "")
            final_last_updated = max(existing_ts, dump_ts) if existing_ts else dump_ts
            profiles, aggregates = _json_obj(existing[11]), _json_obj(existing[13])
            fold_sdis(aggregates, profiles, sdis)

            arn_str = _real_arn(dump_row.get("arn_number"))
            status_val = dump_row.get("status") or ""
            payload_str = dump_row.get("raw_payload_json") or ""

            if carrier:
                pass
            elif arn_str:
                # A re-capture of the same filing updates its entry. "N/A" is not an ARN (it used to
                # match the first ARN-less entry of ANY form and overwrite it), and the form must agree.
                matched_idx = None
                for idx, h in enumerate(hist):
                    if _real_arn(h.get("arn")) == arn_str and _same_filing_form(h.get("portal"), dump_row.get("portal")):
                        matched_idx = idx
                        break
                if matched_idx is not None:
                    if dump_row.get("portal") and len(_form_key(dump_row.get("portal"))) >= len(_form_key(hist[matched_idx].get("portal"))):
                        hist[matched_idx]["portal"] = dump_row.get("portal")
                    if status_val:
                        hist[matched_idx]["status"] = status_val
                    if payload_str:
                        hist[matched_idx]["raw_payload_json"] = payload_str
                    if dump_row.get("period_label"):
                        hist[matched_idx]["period_label"] = dump_row.get("period_label")
                    if dump_row.get("captured_by"):
                        hist[matched_idx]["captured_by"] = dump_row.get("captured_by")
                    hist[matched_idx]["created_at"] = dump_ts
                    if entry_gstin:
                        hist[matched_idx]["gstin"] = entry_gstin
                    if not hist[matched_idx].get("original_author") and entry_author:
                        hist[matched_idx]["original_author"] = entry_author
                else:
                    hist.append({
                        "portal": dump_row.get("portal"),
                        "arn": arn_str,
                        "period_label": dump_row.get("period_label"),
                        "capture_method": dump_row.get("capture_method"),
                        "status": status_val,
                        "raw_payload_json": payload_str,
                        "captured_by": dump_row.get("captured_by"),
                        "created_at": dump_ts,
                        "gstin": entry_gstin,
                        "original_author": entry_author,
                    })
            elif dump_row.get("period_label"):
                hist.append({
                    "portal": dump_row.get("portal"),
                    "arn": "N/A",
                    "period_label": dump_row.get("period_label"),
                    "capture_method": dump_row.get("capture_method"),
                    "status": status_val,
                    "raw_payload_json": payload_str,
                    "captured_by": dump_row.get("captured_by"),
                    "created_at": dump_ts,
                    "gstin": entry_gstin,
                    "original_author": entry_author,
                })

            hist.sort(key=lambda h: str(h.get("created_at") or ""))

            r_conn.execute("""
                UPDATE client_raw_containers
                SET client_id = ?, company_name = ?, proprietor_name = ?, pan = ?, gstin = ?, tan = ?, phone = ?, email = ?, dob = ?, user_id = ?, portal_profiles = ?, filing_history = ?, raw_aggregates = ?, total_captures = ?, last_updated = ?
                WHERE identity_key = ?
            """, (cid, comp, prop, pan_val, gst_val, tan_val, ph_val, em_val, dob_val, uid_val, json.dumps(profiles),
                  json.dumps(hist), json.dumps(aggregates), tot_caps, final_last_updated, clean_key))
            self._write_container_light(r_conn, clean_key, hist, tot_caps, final_last_updated)
        else:
            hist = []
            profiles, aggregates = {}, {}
            fold_sdis(aggregates, profiles, sdis)
            arn_str = dump_row.get("arn_number")
            status_val = dump_row.get("status") or ""
            payload_str = dump_row.get("raw_payload_json") or ""
            if carrier:
                pass
            elif arn_str:
                hist.append({
                    "portal": dump_row.get("portal"),
                    "arn": arn_str,
                    "period_label": dump_row.get("period_label"),
                    "capture_method": dump_row.get("capture_method"),
                    "status": status_val,
                    "raw_payload_json": payload_str,
                    "captured_by": dump_row.get("captured_by"),
                    "created_at": dump_ts,
                    "gstin": entry_gstin,
                    "original_author": entry_author,
                })
            elif dump_row.get("period_label"):
                hist.append({
                    "portal": dump_row.get("portal"),
                    "arn": "N/A",
                    "period_label": dump_row.get("period_label"),
                    "capture_method": dump_row.get("capture_method"),
                    "status": status_val,
                    "raw_payload_json": payload_str,
                    "captured_by": dump_row.get("captured_by"),
                    "created_at": dump_ts,
                    "gstin": entry_gstin,
                    "original_author": entry_author,
                })
            r_conn.execute("""
                INSERT INTO client_raw_containers
                (identity_key, client_id, company_name, proprietor_name, pan, gstin, tan, phone, email, dob, user_id, portal_profiles, filing_history, raw_aggregates, total_captures, last_updated)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                clean_key, client_id,
                new_profile.get("company_name", ""), new_profile.get("proprietor_name", ""),
                new_profile.get("pan", ""), new_profile.get("gstin", ""), new_profile.get("tan", ""),
                new_profile.get("phone", ""), new_profile.get("email", ""), new_profile.get("dob", ""),
                new_profile.get("user_id", ""), json.dumps(profiles), json.dumps(hist), json.dumps(aggregates),
                0 if carrier else 1, dump_ts
            ))
            self._write_container_light(r_conn, clean_key, hist, 0 if carrier else 1, dump_ts)

    def get_client_raw_container(self, client_id: int = None, identity_key: str = None) -> Optional[dict]:
        """SRPF Stage 1: Retrieves unified raw container by client_id or identity_key (PAN/GSTIN/TAN) from rawPayload.db."""
        with self._connect_raw() as conn:
            if identity_key:
                cur = conn.execute("SELECT * FROM client_raw_containers WHERE UPPER(identity_key) = ?", (identity_key.strip().upper(),))
            elif client_id:
                cur = conn.execute("SELECT * FROM client_raw_containers WHERE client_id = ? ORDER BY total_captures DESC LIMIT 1", (client_id,))
            else:
                return None
            row = cur.fetchone()
            if not row:
                return None
            return {
                "identity_key": row[0],
                "client_id": row[1],
                "company_name": row[2] or "",
                "proprietor_name": row[3] or "",
                "pan": row[4] or "",
                "gstin": row[5] or "",
                "tan": row[6] or "",
                "phone": row[7] or "",
                "email": row[8] or "",
                "dob": row[9] or "",
                "user_id": row[10] or "",
                "portal_profiles": json.loads(row[11]) if row[11] else {},
                "filing_history": json.loads(row[12]) if row[12] else [],
                "raw_aggregates": json.loads(row[13]) if row[13] else {},
                "total_captures": row[14] or 0,
                "last_updated": row[15]
            }

    def _fetch_clients_batch(self, m_conn, client_ids: set[int]) -> dict[int, dict]:
        """High-performance batch fetcher for multiple client records in a single query."""
        if not client_ids:
            return {}
            
        mcl_cols = self.get_mcl_columns()
        c_list = list(client_ids)
        placeholders = ",".join("?" for _ in c_list)
        
        # 1. Fetch client tokens and archived status
        cur = m_conn.execute(f"SELECT id, client_id_token FROM clients WHERE id IN ({placeholders})", c_list)
        client_tokens = {row[0]: row[1] for row in cur.fetchall()}
        
        # 2. Fetch all values in one batch
        cur = m_conn.execute(f"SELECT client_id, column_id, value FROM client_values WHERE client_id IN ({placeholders})", c_list)
        client_values = {}
        for cid, col_id, val in cur.fetchall():
            if cid not in client_values:
                client_values[cid] = {}
            client_values[cid][col_id] = val
            
        # 3. Assemble map
        client_map = {}
        for cid in client_ids:
            c_vals = client_values.get(cid, {})
            name_val = ""
            pan_val = ""
            gst_val = ""
            for col in mcl_cols:
                lbl = col.get("label", "").lower()
                val = str(c_vals.get(col["id"], "") or "").strip()
                if val and not name_val and any(k in lbl for k in ["name", "party", "client"]):
                    name_val = val
                elif val and not pan_val and re.search(r'\bpan\b', lbl) and "pass" not in lbl:
                    cleaned_pan = val.upper()
                    if len(cleaned_pan) == 10 and re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", cleaned_pan):
                        pan_val = cleaned_pan
                    elif len(cleaned_pan) == 15 and re.match(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]", cleaned_pan):
                        pan_val = cleaned_pan[2:12]
                elif val and not gst_val and any(k in lbl for k in ["gstin", "gst"]):
                    gst_val = val.upper()

            # If no direct PAN found, derive from GSTIN if available
            if not pan_val and gst_val and len(gst_val) >= 12:
                derived = gst_val[2:12]
                if re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", derived):
                    pan_val = derived

            token = client_tokens.get(cid, f"CLI-{cid:05d}")
            client_map[cid] = {
                "name": name_val or token,
                "pan": pan_val,
                "client_id_token": token,
                "is_unassigned": False
            }
        return client_map

    @staticmethod
    def _write_container_light(r_conn, identity_key: str, hist: list, total_captures: int, last_updated: str) -> None:
        """Mirrors what the tracker LIST needs from a container into client_raw_container_light.

        The list used to read these from client_raw_containers, but SQLite keeps a row's big
        filing_history column in overflow pages, and reading any column stored AFTER it
        (total_captures, last_updated, notes) means walking that whole overflow chain."""
        r_conn.execute(
            """INSERT INTO client_raw_container_light (identity_key, history_light, payload_status, total_captures, last_updated, notes)
               VALUES (?, ?, ?, ?, ?, (SELECT notes FROM client_raw_containers WHERE identity_key = ?))
               ON CONFLICT(identity_key) DO UPDATE SET history_light = excluded.history_light,
                   payload_status = excluded.payload_status, total_captures = excluded.total_captures,
                   last_updated = excluded.last_updated, notes = excluded.notes""",
            (identity_key, json.dumps(_light_history(hist)), _latest_payload_status(hist), total_captures, last_updated, identity_key),
        )

    def _backfill_container_light(self, r_conn) -> None:
        """Containers written before the light table existed (or restored from a backup that
        lacks it): build their light rows once from the full container."""
        todo = r_conn.execute(
            """SELECT c.identity_key, c.filing_history, c.total_captures, c.last_updated FROM client_raw_containers c
               WHERE NOT EXISTS (SELECT 1 FROM client_raw_container_light l WHERE l.identity_key = c.identity_key)"""
        ).fetchall()
        for key, raw, total, last_updated in todo:
            try:
                hist = json.loads(raw) if raw else []
            except Exception:
                hist = []
            self._write_container_light(r_conn, key, hist, total or 0, last_updated)

        # Also refresh any cached light rows where full filing_history carries original_author but history_light is missing it
        stale = r_conn.execute(
            """SELECT c.identity_key, c.filing_history, c.total_captures, c.last_updated
               FROM client_raw_containers c
               JOIN client_raw_container_light l ON l.identity_key = c.identity_key
               WHERE c.filing_history LIKE '%original_author%' AND l.history_light NOT LIKE '%original_author%'"""
        ).fetchall()
        for key, raw, total, last_updated in stale:
            try:
                hist = json.loads(raw) if raw else []
            except Exception:
                hist = []
            self._write_container_light(r_conn, key, hist, total or 0, last_updated)

    def get_srpf_containers(self, limit: int = 200, search_query: str = None, slim: bool = False, identity_key: str = None) -> list[dict]:
        """SRPF Phase 1 Filtration: Returns grouped client containers from rawPayload.db.
        Each distinct client or unregistered entity is aggregated into exactly ONE container row.

        slim=True is for list views. The filings' raw payloads make up nearly all of a
        container's size, so a slim read takes the payload-free history_light column instead of
        filing_history (SQLite never reads the big column's pages) plus the latest payload's own
        status as "payload_status". Slim rows have raw_payload_json == "" and "_slim": True; fetch
        one container with identity_key=... (slim=False) when the full payloads are needed."""
        with self._connect_raw() as r_conn:
            # 1. Auto-sync tracker_dump records into client_raw_containers if needed
            cur = r_conn.execute("SELECT COUNT(*) FROM client_raw_containers")
            container_count = cur.fetchone()[0]
            if container_count == 0:
                self.re_resolve_all_tracker_dumps()
            if slim:
                self._backfill_container_light(r_conn)

            # 2. Query containers
            early = "c.identity_key, c.client_id, c.company_name, c.proprietor_name, c.pan, c.gstin, c.tan, c.phone, c.email, c.dob, c.user_id, c.portal_profiles"
            if slim:
                # nothing stored after filing_history is read from the main table (see _write_container_light)
                sql = (f"SELECT {early}, l.history_light, '{{}}', l.total_captures, l.last_updated, l.notes, l.payload_status "
                       "FROM client_raw_containers c JOIN client_raw_container_light l ON l.identity_key = c.identity_key WHERE 1=1")
                order = "l.last_updated"
            else:
                sql = (f"SELECT {early}, c.filing_history, c.raw_aggregates, c.total_captures, c.last_updated, c.notes, NULL "
                       "FROM client_raw_containers c WHERE 1=1")
                order = "c.last_updated"
            params = []
            if identity_key:
                sql += " AND c.identity_key = ?"
                params.append(identity_key)
            if search_query:
                q = f"%{search_query}%"
                sql += " AND (c.identity_key LIKE ? OR c.company_name LIKE ? OR c.proprietor_name LIKE ? OR c.pan LIKE ? OR c.gstin LIKE ? OR c.phone LIKE ? OR c.email LIKE ?)"
                params.extend([q, q, q, q, q, q, q])
            sql += f" ORDER BY {order} DESC LIMIT ?"
            params.append(limit)

            cur = r_conn.execute(sql, params)
            rows = cur.fetchall()

        if not rows:
            return []

        # 3. Enrich with master.db client info (Batch Optimized)
        client_map = {}
        with self._connect() as m_conn:
            unique_cids = {r[1] for r in rows if r[1]}
            if unique_cids:
                try:
                    client_map = self._fetch_clients_batch(m_conn, unique_cids)
                except Exception:
                    client_map = {}

        containers = []
        for r in rows:
            cid = r[1]
            identity_key = r[0]
            comp_name = r[2] or ""
            prop_name = r[3] or ""
            pan_val = r[4] or ""
            gst_val = r[5] or ""
            tan_val = r[6] or ""
            phone_val = r[7] or ""
            email_val = r[8] or ""
            dob_val = r[9] or ""
            user_id_val = r[10] or ""
            try:
                filing_hist = json.loads(r[12]) if r[12] else []
            except Exception:
                filing_hist = []

            latest_arn = filing_hist[-1].get("arn", "N/A") if filing_hist else "N/A"
            latest_portal = filing_hist[-1].get("portal", "Portal") if filing_hist else "Portal"
            latest_period = filing_hist[-1].get("period_label", "") if filing_hist else ""
            capture_method = filing_hist[-1].get("capture_method", "") if filing_hist else ""
            captured_by_val = filing_hist[-1].get("captured_by", "") if filing_hist else ""

            periods = [h.get("period_label") for h in filing_hist if h.get("period_label") and h.get("period_label") != "N/A"]
            if len(periods) > 1:
                period_summary = f"{len(filing_hist)} Filings ({periods[0]} to {periods[-1]})"
            elif len(periods) == 1:
                period_summary = f"1 Filing ({periods[0]})"
            else:
                period_summary = f"{len(filing_hist) or r[14] or 1} Capture(s)"

            is_unassigned = not bool(cid)
            registered_name = ""
            if cid and cid in client_map:
                c_info = client_map[cid]
                registered_name = str(c_info.get("name") or "").strip()
                c_pan = c_info.get("pan") or pan_val or ""
                if len(c_pan) == 15 and re.match(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z]", c_pan):
                    c_pan = c_pan[2:12]
                display_name = f"{c_info['name']} ({c_pan or identity_key})"
                display_pan = c_pan
                id_token = c_info.get("client_id_token", f"CLI-{cid:05d}")
            elif comp_name or prop_name:
                cand_pan = pan_val
                if (not cand_pan or len(cand_pan) != 10) and gst_val and len(gst_val) >= 12:
                    cand_pan = gst_val[2:12]
                chosen_nm = prop_name or comp_name
                display_name = f"{chosen_nm} ({cand_pan or gst_val or identity_key})"
                display_pan = cand_pan or gst_val or identity_key
                id_token = "Unregistered"
            else:
                display_name = f"Unregistered ({identity_key})"
                display_pan = identity_key
                id_token = "Unregistered"

            latest_status = filing_hist[-1].get("status", "") if filing_hist else ""
            latest_payload = filing_hist[-1].get("raw_payload_json", "") if filing_hist else ""
            payload_status = r[17] if len(r) > 17 else None

            # The row shows the latest period captured, with the submitted form's status (see headline_entry).
            head = headline_entry(filing_hist)
            if head is not None and head is not filing_hist[-1]:
                latest_portal = head.get("portal", "Portal")
                latest_arn = head.get("arn", "N/A")
                latest_status = head.get("status", "")
                latest_payload = head.get("raw_payload_json", "")
                payload_status = None if slim else _latest_payload_status(filing_hist, head)
            if head is not None:
                latest_period = head.get("period_label", "") or latest_period
                latest_portal = head.get("portal", "Portal") or latest_portal

            containers.append({
                "identity_key": identity_key,
                "client_id": cid,
                "client_id_token": id_token,
                "is_unassigned": is_unassigned,
                "display_name": display_name,
                "company_name": comp_name,
                "proprietor_name": prop_name,
                "registered_name": registered_name,
                "pan": display_pan,
                "gstin": gst_val,
                "tan": tan_val,
                "phone": phone_val,
                "email": email_val,
                "dob": dob_val,
                "user_id": user_id_val,
                "portal": latest_portal,
                "period_summary": period_summary,
                "latest_period": latest_period,         # what the Filings & History column shows
                "latest_arn": latest_arn,
                "status": latest_status,
                "latest_status": latest_status,
                "raw_payload_json": latest_payload,
                "capture_method": capture_method,
                "captured_by": captured_by_val,
                "device_name": captured_by_val,
                "total_captures": len(filing_hist) or r[14] or 1,
                "filing_history": filing_hist,
                "portal_profiles": _json_obj(r[11]),
                "raw_aggregates": _json_obj(r[13]),
                "last_updated": r[15],
                "notes": r[16] if len(r) > 16 else "",
                "payload_status": payload_status,
                "_slim": slim,
            })

        # Default chronological entry organisation: latest entry at top
        containers.sort(key=lambda c: str(c.get("last_updated") or ""), reverse=True)
        return containers

    def delete_srpf_container(self, identity_key: str) -> bool:
        """Deletes a container and ONLY the captures that belong to it from rawPayload.db.

        A capture belongs to a container when it files under the same container key as
        _update_srpf_container: "CLI-<id>" for a registered client, otherwise the first
        identity candidate (or the unassigned identity). Captures of other containers that
        merely mention this identity in their payload (e.g. a GSTIN capture mentioning the
        PAN) are left alone.
        """
        if not identity_key:
            return False
        clean = str(identity_key).strip().upper()
        with self._connect_raw() as conn:
            conn.execute("DELETE FROM client_raw_container_light WHERE UPPER(identity_key) = ?", (clean,))
            conn.execute("DELETE FROM client_raw_containers WHERE UPPER(identity_key) = ?", (clean,))
            owned_ids = []
            m = re.match(r"^CLI-(\d+)$", clean)
            if m:
                owned_ids = [r[0] for r in conn.execute(
                    "SELECT id FROM tracker_dump WHERE client_id = ?", (int(m.group(1)),)
                ).fetchall()]
            else:
                m = re.match(r"^UNASSIGNED_(\d+)$", clean)
                if m:
                    owned_ids = [int(m.group(1))]
                else:
                    rows = conn.execute(
                        "SELECT id, unassigned_identity, arn_number, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump "
                        "WHERE client_id IS NULL OR client_id = 0"
                    ).fetchall()
                    for rid, unassigned, arn, payload in rows:
                        cands = self._extract_identity_candidates_from_payload(arn_number=arn, raw_payload_json=payload)
                        row_key = cands[0] if cands else str(unassigned or "").strip().upper()
                        if row_key == clean:
                            owned_ids.append(rid)
            for i in range(0, len(owned_ids), 500):
                chunk = owned_ids[i:i + 500]
                conn.execute(
                    f"DELETE FROM tracker_dump WHERE id IN ({','.join('?' for _ in chunk)})", chunk
                )
        return True

    def _resolve_session_proximity_candidate(self, portal: str, timestamp_str: str, max_seconds: int = 900, session_id: str = None,
                                             device: str = None) -> Optional[str]:
        """Resolves PAN/GSTIN candidate from the immediate most recent session capture (registered or unregistered)
        made on the same PC (`device`, the payload's device_name). No device = no candidate: the tracker is
        office-wide, and a row from another PC names whoever was open THERE (2026-10-13)."""
        if not portal or not timestamp_str or not device:
            return None
            
        base_portal = portal.split(" (")[0].strip().lower()
        
        try:
            import re
            from datetime import datetime
            t0 = datetime.fromisoformat(timestamp_str)
            with self._connect_raw() as r_conn:
                t_cols = {r[1] for r in r_conn.execute("PRAGMA table_info(tracker_dump)").fetchall()}
                order_sec = "gid DESC" if "gid" in t_cols else "id DESC"

                # 1. If session_id is provided, search specifically for it first
                if session_id:
                    cur = r_conn.execute(
                        f"SELECT arn_number, unassigned_identity, sera_payload(raw_payload_json) AS raw_payload_json, created_at, client_id FROM tracker_dump WHERE sera_payload(raw_payload_json) LIKE ? ORDER BY created_at DESC, {order_sec}, id DESC LIMIT 50",
                        (f'%"{session_id}"%',)
                    )
                    for arn_num, unassigned_id, raw_json, c_at, cid in cur.fetchall():
                        if payload_device_name(raw_json) != device:
                            continue
                        if unassigned_id and re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", str(unassigned_id).strip().upper()):
                            return str(unassigned_id).strip().upper()
                        cands = self._extract_identity_candidates_from_payload(arn_number=arn_num, raw_payload_json=raw_json)
                        if cands:
                            return cands[0]
                        if cid:
                            with self._connect() as m_conn:
                                cur_m = m_conn.execute(
                                    "SELECT cv.value FROM client_values cv JOIN mcl_columns mc ON mc.id = cv.column_id WHERE cv.client_id = ? AND mc.is_internal_pk = 1 LIMIT 1",
                                    (cid,)
                                )
                                row_m = cur_m.fetchone()
                                if row_m and row_m[0] and re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", str(row_m[0]).strip().upper()):
                                    return str(row_m[0]).strip().upper()

                # 2. Fallback to time-based proximity matching (ordered by (created_at, gid) descending)
                cur = r_conn.execute(
                    f"""SELECT arn_number, unassigned_identity, sera_payload(raw_payload_json) AS raw_payload_json, created_at, portal, client_id 
                       FROM tracker_dump 
                       WHERE created_at IS NOT NULL 
                       ORDER BY created_at DESC, {order_sec}, id DESC LIMIT 100"""
                )
                for arn_num, unassigned_id, raw_json, c_at, p_name, cid in cur.fetchall():
                    if not c_at or not p_name:
                        continue
                        
                    if p_name.split(" (")[0].strip().lower() != base_portal:
                        continue
                    if payload_device_name(raw_json) != device:
                        continue
                        
                    try:
                        tn = datetime.fromisoformat(c_at)
                        if abs((t0 - tn).total_seconds()) <= max_seconds:
                            if unassigned_id and re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", str(unassigned_id).strip().upper()):
                                return str(unassigned_id).strip().upper()
                            cands = self._extract_identity_candidates_from_payload(arn_number=arn_num, raw_payload_json=raw_json)
                            if cands:
                                return cands[0]
                            if cid:
                                with self._connect() as m_conn:
                                    cur_m = m_conn.execute(
                                        "SELECT cv.value FROM client_values cv JOIN mcl_columns mc ON mc.id = cv.column_id WHERE cv.client_id = ? AND mc.is_internal_pk = 1 LIMIT 1",
                                        (cid,)
                                    )
                                    row_m = cur_m.fetchone()
                                    if row_m and row_m[0] and re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", str(row_m[0]).strip().upper()):
                                        return str(row_m[0]).strip().upper()
                    except Exception:
                        pass
        except Exception:
            pass
        return None

    def get_srpf_container_media(self, identity_key: str) -> dict:
        with self._connect_raw() as conn:
            # 1. Primary read from client_container_notes
            try:
                cur = conn.execute("SELECT notes, screenshot_path, screenshot_path_2 FROM client_container_notes WHERE identity_key = ?", (identity_key,))
                row = cur.fetchone()
                if row and (row[0] or row[1] or row[2]):
                    return {"notes": row[0] or "", "screenshot_path": row[1] or "", "screenshot_path_2": row[2] or ""}
            except Exception:
                pass

            # 2. Compatibility fallback to client_raw_containers
            try:
                cur = conn.execute("SELECT notes, screenshot_path, screenshot_path_2 FROM client_raw_containers WHERE identity_key = ?", (identity_key,))
                row = cur.fetchone()
                if row:
                    return {"notes": row[0] or "", "screenshot_path": row[1] or "", "screenshot_path_2": row[2] or ""}
            except Exception:
                pass
            return {"notes": "", "screenshot_path": "", "screenshot_path_2": ""}

    def save_srpf_container_media(self, identity_key: str, notes: str, screenshot_path: str,
                                  client_id: int | None = None, screenshot_path_2: str | None = None) -> bool:
        """Saves notes and up to two screenshots. `screenshot_path_2=None` preserves the existing
        second screenshot (so older callers cannot wipe it); pass "" to clear it."""
        from datetime import datetime
        now_str = datetime.now().isoformat()
        keep_slot2 = 1 if screenshot_path_2 is None else 0
        slot2_value = "" if screenshot_path_2 is None else screenshot_path_2
        with self._connect_raw() as conn:
            if client_id is None:
                if str(identity_key or "").startswith("CLI-"):
                    try:
                        client_id = int(str(identity_key)[4:])
                    except ValueError:
                        pass
                if client_id is None:
                    try:
                        row = conn.execute("SELECT client_id FROM client_raw_containers WHERE identity_key = ?", (identity_key,)).fetchone()
                        if row and row[0] is not None:
                            client_id = row[0]
                    except Exception:
                        pass

            success = False

            # 1. Primary write to client_container_notes
            try:
                conn.execute("""
                    INSERT INTO client_container_notes (identity_key, client_id, notes, screenshot_path, screenshot_path_2, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(identity_key) DO UPDATE SET
                        client_id = COALESCE(excluded.client_id, client_container_notes.client_id),
                        notes = excluded.notes,
                        screenshot_path = excluded.screenshot_path,
                        screenshot_path_2 = CASE WHEN ? = 1 THEN client_container_notes.screenshot_path_2 ELSE excluded.screenshot_path_2 END,
                        updated_at = excluded.updated_at
                """, (identity_key, client_id, notes, screenshot_path, slot2_value, now_str, keep_slot2))
                success = True
            except Exception as e:
                print(f"[database] Warning: Failed to write client_container_notes: {e}")

            # 2. Compatibility mirror to client_raw_containers, its light cache, and the
            #    filing_history JSON so notes also travel through sync and DRS.
            try:
                row = conn.execute("SELECT filing_history FROM client_raw_containers WHERE identity_key = ?", (identity_key,)).fetchone()
                hist = None
                if row and row[0]:
                    hist = json.loads(row[0]) if isinstance(row[0], str) else row[0]
                if isinstance(hist, list) and hist:
                    hist[-1]["notes"] = notes
                    new_hist_json = json.dumps(hist)
                    cur = conn.execute(
                        "UPDATE client_raw_containers SET notes = ?, screenshot_path = ?, "
                        "screenshot_path_2 = CASE WHEN ? = 1 THEN screenshot_path_2 ELSE ? END, "
                        "filing_history = ? WHERE identity_key = ?",
                        (notes, screenshot_path, keep_slot2, slot2_value, new_hist_json, identity_key)
                    )
                else:
                    cur = conn.execute(
                        "UPDATE client_raw_containers SET notes = ?, screenshot_path = ?, "
                        "screenshot_path_2 = CASE WHEN ? = 1 THEN screenshot_path_2 ELSE ? END "
                        "WHERE identity_key = ?",
                        (notes, screenshot_path, keep_slot2, slot2_value, identity_key)
                    )
                conn.execute("UPDATE client_raw_container_light SET notes = ? WHERE identity_key = ?", (notes, identity_key))
                success = success or cur.rowcount > 0
            except Exception:
                pass
            return success

    # ---------------- Capture -> MCL mapping (client record enrichment) ----------------

    _MCL_MAPPING_SETTING = "tracker_mcl_mappings"

    @staticmethod
    def _flatten_payload_leaves(payload, depth: int = 6) -> list[tuple[str, str]]:
        """Returns [(leaf_key_lower, value)] for every scalar in a payload (sgt_i notes excluded)."""
        out: list[tuple[str, str]] = []

        def walk(item, d):
            if d <= 0 or item is None:
                return
            if isinstance(item, dict):
                for k, v in item.items():
                    if k == "sgt_i":
                        continue
                    if isinstance(v, (dict, list)):
                        walk(v, d - 1)
                    elif isinstance(v, (str, int, float)) and not isinstance(v, bool):
                        sv = str(v).strip()
                        if sv and sv.lower() not in ("null", "none", "undefined", "n/a"):
                            out.append((str(k).strip().lower(), sv))
            elif isinstance(item, list):
                for v in item:
                    walk(v, d - 1)

        walk(payload, depth)
        return out

    @staticmethod
    def _payload_to_obj(raw_payload_json):
        if isinstance(raw_payload_json, dict):
            return raw_payload_json
        try:
            obj = json.loads(raw_payload_json) if raw_payload_json else {}
        except Exception:
            return {}
        return obj if isinstance(obj, (dict, list)) else {}

    def get_capture_mcl_mappings(self) -> list[dict]:
        """User-defined mappings [{"source": <captured datapoint key>, "column_id": <MCL column id>}]."""
        try:
            data = json.loads(self.get_setting(self._MCL_MAPPING_SETTING, "") or "[]")
        except Exception:
            return []
        result = []
        for m in data if isinstance(data, list) else []:
            if isinstance(m, dict) and m.get("source") and isinstance(m.get("column_id"), int):
                result.append({"source": str(m["source"]).strip().lower(), "column_id": m["column_id"]})
        return result

    def save_capture_mcl_mappings(self, mappings: list[dict]) -> None:
        clean, seen = [], set()
        for m in mappings or []:
            src = str(m.get("source") or "").strip().lower()
            cid = m.get("column_id")
            if src and isinstance(cid, int) and (src, cid) not in seen:
                seen.add((src, cid))
                clean.append({"source": src, "column_id": cid})
        self.set_setting(self._MCL_MAPPING_SETTING, json.dumps(clean))

    def get_capture_datapoints(self, limit: int = 300, auto_limit: int = 40) -> list[dict]:
        """Lists the datapoints (leaf keys) seen in recent captures for the mapping dialog.

        Each entry: {"key", "count", "sample", "auto_column_id"} where auto_column_id is the MCL
        column the built-in auto-mapper already sends this datapoint's value to (or None).
        """
        from ui.utils.profile_parser import extract_profile_from_payload, map_profile_to_mcl_columns
        mcl_cols = self.get_mcl_columns()
        with self._connect_raw() as conn:
            rows = conn.execute(
                "SELECT sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump WHERE sera_payload(raw_payload_json) IS NOT NULL "
                "ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        points: dict[str, dict] = {}
        for n, (raw,) in enumerate(rows):
            payload = self._payload_to_obj(raw)
            if not payload:
                continue
            auto_by_value = {}
            # the profile parser is the costly part: only the newest payloads are probed for
            # "auto-mapped to"; every payload still counts towards the key statistics
            if n < auto_limit:
                try:
                    mapped = map_profile_to_mcl_columns(extract_profile_from_payload(payload), mcl_cols)
                    auto_by_value = {str(v).strip(): c for c, v in mapped.items() if str(v).strip()}
                except Exception:
                    pass
            for key, val in self._flatten_payload_leaves(payload):
                if len(val) > 200:
                    continue
                pt = points.setdefault(key, {"key": key, "count": 0, "sample": val, "auto_column_id": None})
                pt["count"] += 1
                if pt["auto_column_id"] is None and val in auto_by_value:
                    pt["auto_column_id"] = auto_by_value[val]
        return sorted(points.values(), key=lambda p: (-p["count"], p["key"]))

    def _build_client_enrichment(self, client_id: int, payload, raw_json: Optional[str] = None) -> dict[int, str]:
        """Safe MCL changes for one registered client from one capture payload: fills blank
        columns, or improves an incomplete name. User mappings win over the auto-mapper."""
        from tracker_dump_parser.mcl_enricher import build_mcl_updates
        from ui.utils.profile_parser import extract_profile_from_payload
        mcl_cols = self.get_mcl_columns()
        with self._connect() as m_conn:
            client = self._fetch_client_full(m_conn, client_id)
        if not client:
            return {}
        existing = client.get("values", {})
        id_col_ids = {c["id"] for c in mcl_cols if c.get("field_type") == "id"}

        updates: dict[int, str] = {}
        mappings = self.get_capture_mcl_mappings()
        if mappings:
            leaves = self._flatten_payload_leaves(payload)
            for m in mappings:
                col_id = m["column_id"]
                if col_id in updates or col_id in id_col_ids:
                    continue
                if str(existing.get(col_id) or "").strip():
                    continue
                for key, val in leaves:
                    if key == m["source"]:
                        updates[col_id] = val
                        break

        label_by_id = {c["id"]: (c.get("label") or "").lower() for c in mcl_cols}
        profile = _profile_of_json(raw_json) if isinstance(raw_json, str) and raw_json else extract_profile_from_payload(payload)
        for col_id, val in build_mcl_updates(mcl_cols, existing, [profile]).items():
            lbl = label_by_id.get(col_id, "")
            # a generic "...date..." column is not a date-of-birth column
            if "date" in lbl and not any(t in lbl for t in ("dob", "birth", "incorp")):
                continue
            current = str(existing.get(col_id) or "").strip()
            if current:
                # an existing name is only completed (e.g. "Simran" -> "Simran Kaur"), never replaced
                cur_tokens = set(re.findall(r"[a-z0-9]+", current.lower()))
                if not cur_tokens <= set(re.findall(r"[a-z0-9]+", val.lower())):
                    continue
            updates.setdefault(col_id, val)
        return {c: v for c, v in updates.items() if c not in id_col_ids}

    def enrich_client_from_capture(self, client_id: int, raw_payload_json) -> dict[int, str]:
        """Writes newly captured details of an already registered client into its MCL record."""
        if not client_id:
            return {}
        payload = self._payload_to_obj(raw_payload_json)
        if not payload:
            return {}
        updates = self._build_client_enrichment(client_id, payload, raw_payload_json)
        if not updates:
            return {}
        for col_id, val in updates.items():
            self.update_client_single_field(client_id, col_id, val, log_action=False)
        labels = {c["id"]: c.get("label") for c in self.get_mcl_columns()}
        try:
            self.log_action(
                actor="System", action="update", client_id=client_id,
                detail="Updated from capture: " + ", ".join(str(labels.get(c, c)) for c in updates),
            )
        except Exception:
            pass
        self._bump_sync_revision_if_configured()
        return updates

    def enrich_registered_clients_from_containers(self) -> int:
        """Retrospective pass: applies every registered client's captured payloads to its MCL
        record (oldest first, so the newest capture's improvements win). Returns clients changed."""
        with self._connect_raw() as conn:
            rows = conn.execute(
                "SELECT client_id, sera_payload(raw_payload_json) AS raw_payload_json FROM tracker_dump "
                "WHERE client_id IS NOT NULL AND client_id != 0 AND sera_payload(raw_payload_json) IS NOT NULL "
                "ORDER BY created_at"
            ).fetchall()
        changed = set()
        for cid, raw in rows:
            try:
                if self.enrich_client_from_capture(cid, raw):
                    changed.add(cid)
            except Exception:
                pass
        return len(changed)
