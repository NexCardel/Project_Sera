"""
core/sgt/engine/sdis2_rows.py - SDISv2 field reads into SGT (blueprint docv2/Blueprint/sdis-v2-production-blueprint.md)
=====================================================================================================================
The SDISv2 tap (tools/SDISv2/tap.py) reads a page's published fields on its own thread and hands the result
to take_sdis2(). SGT stays the only writer: results wait in a small inbox and are applied on SGT's own tick
(_apply_sdis2_results, next to the demotion answers):

  * the single values (by field name) feed the session's containers and Others values, as v1's fields do
    (ContainerSession.feed / feed_others). A field published with no tracker field, MCL column or dataset
    (result["untargeted"]) and in no container is kept as an Others value too, so it still rides on the
    session's rows (raw_payload.sdis.others) instead of being dropped;
  * each joined dataset record (result["datasets"]: one per dataset per session, a row per card when it
    has cards) becomes a V2Row of the session, queued as a tracker row when it changed. Its dataset key is
    built here from the session's CONFIRMED client, like every other SGT row: a row written before the
    client was known is rewritten under the client's key when they are (_queue_all, supersedes).
    Without datasets, the read's own tracker rows (result["rows"]) are used the same way.
  * a status only moves up the ladder (submit_level), as for v1's containers.

sdis2_client_of(session_id) is the tap's client_of: the session's confirmed PAN / GSTIN (read from the tap's
thread; a session being changed meanwhile gives None for that read).
"""

from __future__ import annotations

import collections
from datetime import datetime
from typing import Any, Dict, Optional

from core.dataset_key import compute_dataset_key
from core.sgt.containers import containers_for, load_doc
from core.sgt.specs.toolbox import SUBMIT_LEVELS, is_submit_level, submit_level
from .policy import CAPTURE_METHOD, CLIENT_KEYS, MODE_LIVE
from .session import Session, V2Row

INBOX_MAX = 256
# the tracker targets a row is keyed and written by (tools/SDISv2/engine/fields_live.KEY_PARTS)
FORM_KEYS = ("form", "dataset.form")
PERIOD_KEYS = ("period_label", "dataset.period", "dataset.tax_period", "dataset.fy")
PREF_KEYS = ("preference", "dataset.filing_type")
ROW_META = ("dataset_key", "card", "link", "identifier")


def values_for_sgt(result: Dict[str, Any]) -> Dict[str, str]:
    """The result's single values by field name; a per-card field gives "<field>#<card>" (as
    tools/SDISv2/reader.values_for_sgt, without importing the reader into SGT)."""
    out: Dict[str, str] = {}
    for name, val in (result.get("values") or {}).items():
        if isinstance(val, dict):
            for k, x in val.items():
                if x:
                    out[f"{name}#{k}"] = str(x)
        elif val:
            out[name] = str(val)
    return out


def _first(values: Dict[str, str], keys) -> str:
    return next((values[k] for k in keys if values.get(k)), "")


class Sdis2Rows:
    """SDISv2 results into the session's containers and tracker rows (part of SgtEngine)."""

    def _init_sdis2(self) -> None:
        self._sdis2_inbox: "collections.deque" = collections.deque(maxlen=INBOX_MAX)
        self.sdis2_stats = {"taken": 0, "applied": 0, "no_session": 0, "rows": 0, "failed": 0}

    # ── the tap's thread ──────────────────────────────────────────────────────────
    def take_sdis2(self, session: str, portal: str, link: str, result: Dict[str, Any]) -> None:
        """The tap's on_result: queued for SGT's tick (deque.append is thread safe). Never raises."""
        try:
            self._sdis2_inbox.append((str(session or ""), portal, link, result))
            self.sdis2_stats["taken"] += 1
        except Exception:
            pass

    def sdis2_client_of(self, session_id: str) -> Optional[Dict[str, str]]:
        """The tap's client_of: the session's confirmed PAN / GSTIN, or None."""
        try:
            sessions = list(self._sessions.values()) + [x for lst in list(self._shelf.values()) for x in list(lst)]
            for s in sessions:
                if s.session_id == session_id:
                    return dict(self._client_ids(s)) or None
        except Exception:                       # the dicts changed under us: this read goes without
            return None
        return None

    # ── SGT's tick ───────────────────────────────────────────────────────────────
    def _apply_sdis2_results(self) -> None:
        while self._sdis2_inbox:
            sid, _portal, link, res = self._sdis2_inbox.popleft()
            s = next((x for x in self._all_sessions() if x.session_id == sid), None)
            if s is None:
                self.sdis2_stats["no_session"] += 1
                continue
            try:
                self._absorb_sdis2(s, link, res)
                self.sdis2_stats["applied"] += 1
            except Exception as e:              # one bad result never stops SGT
                self.sdis2_stats["failed"] += 1
                self._echo(f"[SGT] {self._tag} SDISv2 result not applied: {type(e).__name__}")

    def _absorb_sdis2(self, s: Session, link: str, res: Dict[str, Any]) -> None:
        values = values_for_sgt(res)
        if values:
            doc = load_doc()
            for inst in s.sdis.feed(doc, s.portal, values, link):
                self._event(s, "container", container=inst.container, form=inst.form, period=inst.period,
                            fields=sorted(inst.captured), level=inst.level, status=inst.status,
                            k_of_n=f"{inst.k} of {inst.n}", page=link, source="sdis2")
                if inst.keyed:
                    self._queue(s, inst)
            now = datetime.now().isoformat(timespec="seconds")
            changed = s.sdis.feed_others(doc, s.portal, values, now)
            changed += [f for f in self._sdis2_untargeted(s, doc, values, res, now) if f not in changed]
            if changed:
                self._event(s, "others", fields=changed, page=link, source="sdis2")
        records = res.get("datasets") or []
        if not records and res.get("rows"):
            # fields with tracker targets but in no dataset: the read's own rows, one implicit dataset per link
            records = [{"key": f"link:{link}", "name": link, "fields": res.get("values") or {},
                        "rows": res["rows"], "links": [link]}]
        for rec in records:
            for row in rec.get("rows") or []:
                self._absorb_sdis2_row(s, rec, row, link, res)

    @staticmethod
    def _sdis2_untargeted(s: Session, doc: Dict[str, Any], values: Dict[str, str], res: Dict[str, Any],
                          now: str) -> list:
        """The values of fields that write nowhere else into the session's Others; returns those that
        changed. A per-card value keeps its "<field>#<card>" name."""
        names = set(res.get("untargeted") or ())
        if not names:
            return []
        held = {f for c in containers_for(doc, s.portal) for f in (c.get("fields") or ())}
        changed = [k for k, v in values.items()
                   if k.split("#", 1)[0] in names and k.split("#", 1)[0] not in held and s.sdis.others.get(k) != v]
        for k in changed:
            s.sdis.others[k] = values[k]
        if changed:
            s.sdis.at = now
        return changed

    def _absorb_sdis2_row(self, s: Session, rec: Dict[str, Any], row: Dict[str, Any], link: str,
                          res: Dict[str, Any]) -> None:
        key = str(rec.get("key") or "")
        if not key:
            return
        ref = key + (f"#{row.get('link') or link}#{row['card']}" if "card" in row else "")
        vals = {k: str(v) for k, v in row.items() if k not in ROW_META and v not in (None, "")}
        r = s.sdis2.get(ref)
        if r is None:
            r = s.sdis2[ref] = V2Row(dataset=key, name=str(rec.get("name") or key))
        new = dict(r.values, **vals)
        # the ladder only moves up; a status that is not a ladder label is taken as given
        old_st, new_st = r.values.get("status"), vals.get("status")
        if old_st and new_st and is_submit_level(old_st) and is_submit_level(new_st) \
                and submit_level(new_st) < submit_level(old_st):
            new["status"] = old_st
        changed = new != r.values
        r.values, r.name = new, str(rec.get("name") or r.name)
        r.fields = dict(rec.get("fields") or {})
        r.links = list(rec.get("links") or r.links or [link])
        r.page = link
        r.ev = {"mcl": dict(res.get("mcl") or {}), "evidence": dict(res.get("evidence") or {}),
                "variant": res.get("variant")}
        if changed or r.sent_key is None:
            self._event(s, "dataset", change="SDISv2 read", dataset=r.name, fields=sorted(r.values), page=link)
            self._echo(f"[SGT] {self._tag} SDISv2 dataset {r.name}: {len(r.values)} value(s)")
            self._queue(s, r)

    def _sdis2_payload(self, s: Session, r: V2Row) -> Dict[str, Any]:
        """A V2Row's tracker row, keyed by the session's confirmed client (as SGT's own rows)."""
        prof = self._sdis_profile(s)
        for k, v in r.values.items():
            if k.startswith("profile.") and k[8:] not in CLIENT_KEYS + ("name",):
                prof.setdefault(k[8:], v)
        ids = self._client_ids(s)
        ident = ids.get("gstin") or ids.get("pan") or f"SGT{s.session_id}"
        form, period, pref = _first(r.values, FORM_KEYS), _first(r.values, PERIOD_KEYS), _first(r.values, PREF_KEYS)
        key = compute_dataset_key(s.portal, ident, form, period, pref if pref.lower() != "original" else "")
        status = r.values.get("status") or SUBMIT_LEVELS[0]
        supersedes = r.sent_key if r.sent_key and r.sent_key != key else None
        r.sent_key = key
        gstin = prof.get("gstin") or ""
        pan = prof.get("pan") or (gstin[2:12] if len(gstin) == 15 else "")
        dataset = {"form": form, "period": period, "status": status, "dataset": r.name, "values": dict(r.values),
                   "fields": dict(r.fields), "links": list(r.links)}
        payload = {
            "source": "sgt",
            "session_id": f"SGT-{s.session_id}",
            "portal": s.portal,
            "pan": pan,
            "gstin": gstin,
            "client_name": prof.get("name", ""),
            "dob": prof.get("dob", ""),
            "mobile": prof.get("phone", ""),
            "email": prof.get("email", ""),
            "filing_type": form,
            "filing_preference": pref,
            "period_label": period,
            "arn": r.values.get("arn_number") or "N/A",
            "status": status,
            "filing_date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "raw_text": "",                         # SGT never stores page text
            "capture_method": CAPTURE_METHOD,
            "capture_browser": s.browser,
            "identity_resolved": bool(pan),
            "page_url": r.page or s.last_url,
            "dataset_key": key,
            "supersedes_dataset_key": supersedes,
            "raw_payload": {
                "source": {"engine": "SGT", "mode": MODE_LIVE, "record": f"sdis2:{r.name}", "confidence": 0,
                           "identity": s.confirm_note or "not confirmed yet"},
                "sgt_dataset": dataset,
                "sdis2": {"dataset": r.dataset, "name": r.name, **r.ev},
                "client_profile": prof,
                "timeline": list(s.timeline),
                "session_id": f"SGT-{s.session_id}",
                "dataset_key": key,
            },
        }
        self._attach_sdis(s, payload)
        self._attach_verifier(s, r, payload)
        self.sdis2_stats["rows"] += 1
        return payload
