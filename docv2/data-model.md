# 4. Data model

Two SQLCipher (AES-256) database files in the data folder, both keyed with the office key
(`PRAGMA key = "x'<dek hex>'"`):

- **`master.db`** — the vault: clients, their values, columns, services, settings, staff, audit log.
- **`rawPayload.db`** — captures and learning: `tracker_dump`, SDIS tables, SRPF containers.

All access goes through `SeraDatabase` (`database.py` + the mixins in `sera_db/`). It opens
connections with a 5 s busy wait, keeps "generation" counters so screens know when to reload, and
— in office mode — arms the Sera Sync capture (see sera-sync.md). Schema changes are additive:
`sera_db/schema.py` creates missing tables and `_ensure_column` adds missing columns on every start,
so there is no separate migration system.

## master.db

### `mcl_columns` — the Master Column List

The client table has no fixed columns. Each column is a row here:

| Column | Meaning |
|--------|---------|
| `label` | Column name shown to staff ("PAN", "GST ID", "GST Password", …) |
| `field_type` | `text`, `id`, `password`, `dropdown`, `date`, `number`, `alphanumeric` (drives the editor widget, masking and copy behaviour) |
| `dropdown_options` | Options for a dropdown column |
| `is_identity` | Column holds an identity value used to match captures to clients (PAN, GSTIN, …) |
| `is_internal_pk` | The one column that identifies a client across PCs (usually PAN) — used by rejoin salvage, SCK new-client creation and the "ID / Primary Key column" setting |
| `show_in_search`, `admin_show_in_search`, `allow_quick_copy` | Visibility in All Clients, in Manage Clients, and Quick-Copy |
| `sort_order` | Column order |
| `gid` | Sync id |

The first set of columns is seeded from the MCL section of `settings.ini`; afterwards they are
edited in **Options → Master Column List**.

### `clients` and `client_values` (EAV)

`clients` holds only `id`, `gid`, `notes`, `created_at`, `updated_at`, `is_archived` and
`client_id_token` (a short per-client token shown on Client Detail and in SCA chips; tokens made
on each PC carry that PC's letter — `A-12` on the admin PC, `B-7` on the next — so two PCs never
hand out the same one; older numeric tokens keep their numbers). Every actual
value is a row of `client_values (client_id, column_id, value)`. Archived clients are hidden from
search, from capture matching and from SCA.

### `services` — portal logins

| Column | Meaning |
|--------|---------|
| `name` (unique) | "Income Tax", "GST Portal", "TRACES", … |
| `login_page_link` | The login URL. Its domain, once confirmed, also **registers the portal** with the capture scope gate (SDIS Part T). |
| `dashboard_page_link` | The page reached after a successful login (SCK uses it) |
| `uid_page_link`, `uid_node` | SCA's UID page and the picked node fingerprint (see login-assistance.md) |
| `userid_column_id`, `password_column_id` | Which MCL columns hold this portal's user ID and password |
| `username_selector`, `password_selector`, `success_selector`, `arn_selector` | CSS selectors for the extension's fill |
| `automation_mode` | Primary action: `extension` (Fast Autofill), `smti` (Manual Assist) or `manual` (MECP copy) |
| `automation_mode_2` | Optional second action button |
| `extension_flow` | `double` (username page, then password page) or `single` |
| `browser` | Preferred browser for this portal ('' = default) |
| `sort_order`, `gid` | |

`client_services (client_id, service_id)` attaches services to clients.

### Other master.db tables

| Table | Contents | Sync |
|-------|----------|------|
| `app_settings (key, value)` | Every office-wide setting (see the settings keys below) | LWW per key |
| `staff_users (name, alias, gid)` | The staff alias matrix | admin-signed LWW |
| `audit_log (ts, actor, action, client_id, service_id, detail, gid)` | Who did what; never holds a password | append-only |
| `cell_formatting (client_id, column_key, bg_color, fg_color)` | Highlight colours in All Clients (`column_key` = MCL id, or `services`) | LWW |
| `client_activity_stats`, `client_recent_activity` | Per-PC view/action counters ("Active today", "Most viewed") | local only |
| `_sync_*` | Sera Sync bookkeeping (11 tables, also in rawPayload.db) | — |
| `_sync_members` | Signed membership and office-admin records | — |
| `_local_addresses` | Sync address book | local only |

### Settings keys (selection)

`app_settings` keys used by the app include: `sca_enabled`, `sca_action_mode`, `sca_max_uses`,
`clipboard_clear_seconds`, `scc_enabled`, `scc_detect_mode`, `scc_opt1..4_label/_fixed_str`,
`sck_enabled`, `sgt_mode`, `sgt_record_pages`, `sdis_record`, `sgt_i_mode`, `vsdc_enabled`,
`vsdc_x_enabled`, `vsdc247_enabled`, `vsdc_hud_enabled`, `capture_worker`, `arn_autofix_enabled`,
`theme`, `window_mode`, `run_in_background`, `admin_pin_hash`, `sync_manual_peers`,
`capture_health:<device_id>` (each PC's capture-health record), screentime records, and
`sgt_live_rollout_done`. Every key is office-wide by design.

## rawPayload.db

### `tracker_dump` — one row per dataset

| Column | Meaning |
|--------|---------|
| `client_id` | The matched client, or NULL |
| `unassigned_identity` | When no client matched: the PAN/GSTIN seen, `Pending_<ARN>`, or `Unassigned` |
| `service_id`, `portal` | Which portal |
| `period_label` | Return period (e.g. `AY 2026-27`, `May 2026`, `Jul-Sep 2026`) |
| `arn_number` | ARN / acknowledgement number |
| `status` | Status text on the ladder below |
| `capture_method` | Which engine wrote it (below) |
| `dataset_key` | Canonical key (below) |
| `raw_payload_json` | The full capture: form, preference, profile fields, the SGT evidence block `sgt_ev`, SGT-I and VSDC247-V sections, SDIS container values |
| `captured_by` | Staff/PC name |
| `notes`, `screenshot_path`, `screenshot_path_2` | Notes & Media |
| `created_at`, `gid` | |

**Capture methods**: `SGT_live` (the main engine), `SGT_sdis_info` (a carrier row that only holds
SDIS container values — excluded from tracker views), `VSDC247_verify` (a flagged row from the
verifier, excluded too), `VSDC_<crosshair>` / `VSDC-X_<crosshair>` and `VSDC247_<kind>` (older
engines), `SCK_Login` (details
of a working login for an unknown ID, so someone can create the client), and legacy `DOM_Tracker` /
`SDC_*` rows from the retired extension capture.

**Dataset key** (`core/dataset_key.compute_dataset_key`):

```
PORTAL:IDENTIFIER:FORM:PERIOD[:PREFERENCE]
GST:19BHPPM3529R1ZB:GSTR1:AY_2026_27_MAY
ITR:ABCPD1234E:ITR4:AY_2026_27:REVISED        (preference added unless Original / absent)
```

`insert_tracker_dump` keeps **one row per key**: a second capture of the same dataset (from any
engine, on any PC) updates the existing row. The status **only moves up** the ladder; a lower status
is applied only as an explicit correction the user confirmed (SGT asks before demoting a filing
that has an ARN).

**Client matching** in `insert_tracker_dump`: identity candidates (PAN, GSTIN, ids from the
payload) are looked up against `client_values` of non-archived clients. No match → the row is kept
with `unassigned_identity` and is linked automatically later when the client is created or the
value is added (`link_unassigned_tracker_dumps`, `re_resolve_all_tracker_dumps` at start-up). SGT
rows are never matched by "whoever was captured on this portal in the last 15 minutes" — that
proximity guess is only used for non-SGT captures from the same PC.

### The status ladder

| Rank | Status (as stored) |
|------|--------------------|
| 0 | Not Submitted / Draft / in progress / form selected |
| 2 | Submitted / Filing submitted |
| 3 | Submitted (Not Verified) / pending e-verification |
| 4 | Submitted & Verified / e-verified / filed & verified |
| 5 | Processed (with or without refund/demand) |

`core/vsdc/vsdc_assembler.get_status_rank` is the one ranking function. Reports show the 4-level
ladder **Not Submitted → Draft → Submitted (Not Verified) → Submitted & Verified**.

### SRPF containers

`client_raw_containers` groups every capture of one identity (`identity_key`: company, proprietor,
PAN, GSTIN, TAN, phone, email, DOB, user ID, portal profiles, filing history, aggregates).
`client_raw_container_light` is a slim index of it. Both are **local** (rebuilt per PC from the
replicated tracker rows). `client_container_notes` (notes and screenshots on a container) **does**
replicate. These back the Tracker Dump's grouped view and "Inspect Client Container".

### SDIS tables (all replicated)

| Table | Contents |
|-------|----------|
| `sdis_fields` | Datapoints registered from Distill: `name`, `portal`, `section`, `spec_json` (an SGT field spec), `label`, `status` (`active` / retired — never deleted), `mcl_gid` |
| `sdis_decisions` | The admin's decisions in Distill: `signature` (`label|…`, `move|…`, `dismiss|…`, `reg|…`, `va|…`), `decision`, `label` |
| `sdis_mcl` | The SDIS field library (name, label, value type, class, portal) |
| `sdis_config` | The containers document (one row, `doc_json`, `version`) |

After a change, every PC rewrites `sdis_fields.json` (SGT's third spec file) and
`sdis_containers.json` from these rows.

### `sdc_session_timelines`

Per-session step timelines from the retired SDC extension capture. Still replicated; no longer
written by new code paths.

### `filing_events` — when each return reached each status

Sera Insights Part A (`sera_db/filing_events.py`, blueprint
[Blueprint/attention-recommender-blueprint.md](Blueprint/attention-recommender-blueprint.md)).
`tracker_dump` keeps only the latest capture of a dataset, so this table keeps the timeline:
one row each time a dataset **first** reaches a rank on the status ladder. **Append-only,
replicated** (merge mode `append`, like `audit_log`): rows are never updated or deleted.

| Column | Meaning |
|--------|---------|
| `gid` | Sync id |
| `dataset_key` | The return (`PORTAL:ID:FORM:PERIOD[:PREF]`) |
| `client_id` | The client when the event was written, or NULL. Not re-linked later: `get_filing_events()` returns `current_client_id` from the dataset's tracker row |
| `rank` | 0–5 on the status ladder (`get_status_rank`) |
| `at` | When that rank was reached: a capture time (UTC ISO, like `created_at`), or a bare `YYYY-MM-DD` read from the portal or an ITR ack |
| `at_source` | `capture`, `portal` (SGT's portal-read filing date), `ack` (the DDMMYY tail of an ITR ack), or `backfill_ack` / `backfill_portal` / `backfill_srpf` / `backfill_capture` |
| `pc` | The PC that wrote it (`device_name()`) |
| `portal`, `period_label` | The tracker row's own labels, so a reader can re-key an event if a dataset key is recomputed |
| `recorded_at` | When the row was written |

- **Written by `insert_tracker_dump`** only when the rank goes up (against both the recorded
  events and the row being replaced), and the first time a dataset is seen at rank 0 (work
  started). A dataset first seen verified also records its submission when the portal or the
  ack gives the date. Never for SDIS carrier, VSDC247 flagged, SCK login or SGT shadow rows, or
  keys with no identifier (`UNKNOWN`) or period (`CURRENT`). A failure never stops the tracker
  row being written.
- **No secrets**: the payload is read for its dates only and never stored.
- **Duplicates are expected**: two PCs can each record the same rank before seeing the other's
  row. `first_filing_events()` folds them into the earliest.
- **Backfill**: once per office, on the admin PC during start-up maintenance
  (`run_filing_events_backfill_once`). It writes the past from what survives (best first: ITR ack
  date, portal date, earliest SRPF capture, the tracker row's `created_at`) and then sets the
  `filing_events_backfill` setting (`{at, pc, events}`), so it never runs again.

## Files that are data, not databases

| File | Written by | Holds |
|------|-----------|-------|
| `sgt_shadow\sgt_shadow_*.jsonl` | SGT | One JSON object per event (sessions, rows, payloads) — local, contains captured values |
| `sgt_shadow\sessions_state.json` | SGT | Open and parked sessions, for crash recovery |
| `sgt_shadow\undelivered_rows.jsonl` | capture outbox | Rows the database could not take; replayed at start-up and every 10 min |
| `sgt_corpus\` | SGT corpus | Page text lines per page (v2/v3 add node dumps), 30 days |
| `sdis_capture\sdis_YYYY-MM-DD.jsonl` | SDIS recorder | Raw-view node trees of pages; pushed to the admin PC |
| `sdis\memory.json.gz` | SDIS mining | Mining state (admin PC) |
| `scc\counts.json` | SCC | Outcome counts |
| `screentime.txt` | screentime | Start/close times of this PC |
