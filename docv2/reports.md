# 10. Reports and office views

All reports are built from the same two sources: the vault (clients, MCL values, services) and the
tracker (`tracker_dump`). They all use the 4-level status ladder **Not Submitted → Draft →
Submitted (Not Verified) → Submitted & Verified** (plus *Not captured* / *Not applicable*) and the
same colours.

## DRS — Deadline Reminder System (`core/drs/`)

Sidebar → **DRS System** opens its configuration; the workbook itself is written to
`DRS\DRS_YYYY-MM.xlsx` in the data folder, with companion CSVs.

- **Engine** (`engine.py`): links each detected filing form to its portal and services, maps the
  latest period and status per client and form, handles several GSTINs per client for GST returns,
  and fills clients with no capture as *no captures yet*.
- **Config** (`config.py`, stored in `master.db`; dialog `ui/dialogs/drs_config_dialog.py`): per
  form sheet, which columns (any MCL column, the DRS status/period columns, tracker fields) and their
  order; *extract from tracker dump only* (LTT mode: only clients with captures); roster scope
  (whole MCL roster or service-enrolled clients only).
- **Export** (`export.py`): one sheet per form plus an overview (Form, Clients, Latest period,
  counts per level, No captures, Updated), styled like LTT, with Power Query pulling the CSVs so an
  open workbook refreshes live. A workbook with an older layout stamp is rebuilt.
- **When**: only when tracker captures arrive — after a local capture and after a sync brings
  another PC's captures (`schedule_drs_export`, debounced) — never on a timer.

### The Filing status strip (`core/drs/strip.py`)

A one-row DRS per client inside **All Clients**: for every form the client files, chips such as
`[GSTR-1 · Jun 26]` coloured by status —

- the latest **captured** periods of that form for the client, newest first (up to 2);
- then, if the current period is not among them, an optional *Not captured* chip for it, drawn only
  if there is room (it never counts toward the "+N" overflow). The current period is the latest
  period any client has for that form, snapped to the client's own cadence (monthly / quarterly /
  yearly);
- a GST form filed under several GSTINs shows the worst status, with the count.

Rebuilt quickly and not for audit/activity writes (only for tracker/client changes).

## LTT — the monthly "latest period filed" workbook (`core/ltt/`)

Tracker Dump → Tools → **Open LTT sheet**. One workbook per calendar month,
`LTT\LTT_YYYY-MM.xlsx`, one sheet per return form, one row per (client, form) holding the **latest
period captured** (by period, so a late capture of an old March return never replaces September):
PAN, GSTIN, Name, Latest period, Status, ARN, Captured on. The data is in CSVs beside it; Power
Query refreshes the open workbook every minute. A new sheet (a new form appearing) needs a rebuild,
which needs Excel installed. While the month runs, the CSVs are rewritten after captures and after
sync; once the month is over nothing writes them again.

It holds PANs in plain text, so it is **opt-in**: nothing is written until *Open LTT sheet* has
created the `LTT` folder.

Supporting modules: `engine.py` (previous / current / upcoming period of a repeating deadline, with
grace days and notified extensions; CLI `tools/ltt_engine.py`), `rules.py` (`ltt_rules.json`: per
form how often, one example due date, which month it covers — `month_before`, `same_month`,
`fy_end` — and include/exclude PAN lists), `feed.py` (rows for the older single-sheet LTT tracker,
`tools/build_ltt_tracker.py`).

## Capture health and the daily digest

- **Options → Tracker → Capture health**: every PC's latest capture-health record (shared through
  `app_settings` rows `capture_health:<device>`), how often this PC shares it, and a copyable fleet
  report (`core/fleet_health.py`).
- **Daily digest** (`core/sgt/digest.py`): once a day on the admin PC — see capture-engine.md.

## Screentime (`core/screentime.py`)

`screentime.txt` gets one line each time Sera starts and closes on the PC:

```
2026-10-12 09:01:22 | FRONT-DESK-1 | STARTED
2026-10-12 13:04:51 | FRONT-DESK-1 | CLOSED
2026-10-12 17:30:00 | FRONT-DESK-1 | CLOSED (not a clean close - last seen)
```

A file touched every minute while Sera runs lets the next start close a session that ended in a
crash or power cut at the last time it was seen. The records are also published through
`app_settings`, so **Options → Screentime** lists every PC. Only times and PC names.

## Audit log

Every PC's audit log replicates (append-only), so **Audit Log** shows the whole office — see
user-guide.md.
