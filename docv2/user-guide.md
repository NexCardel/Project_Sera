# 6. User guide — the screens

The main window (`ui/shell/app_shell.py`) is a sidebar plus one page at a time; details open in a
slide-over panel from the right. Closing the window hides it to the tray when **Keep app running in
background** is on (the default). Title: *Project Sera — Aman Associates — v<version>*.

## Keyboard shortcuts

| Keys | Action |
|------|--------|
| Ctrl+K, Ctrl+F | Go to All Clients and focus search |
| Ctrl+B | Collapse / expand the sidebar |
| Ctrl+= / Ctrl+- | Display scale up / down 5 % (applies at next start) |
| Ctrl+0 | Display scale back to Automatic |
| Ctrl+Z / Ctrl+Y | Undo / redo cell formatting in All Clients |

## Sidebar

```
Aman Associates · Project Sera          [Admin mode ◯]
CLIENTS   All Clients (Ctrl K) · Manage Clients* · Tracker Dump · DRS System · Audit Log*
TOOLS     Import CSV · Display
ADMIN*    Options
          sync status line ("Auto-sync active")         staff name
```
`*` = visible only in Admin Mode. Turning **Admin mode** on asks for the Admin PIN (created the
first time). In Admin Mode, clicking the staff name at the bottom of the sidebar opens **Sera
Sync**.

## All Clients (`ui/windows/search_window.py`)

The landing page: a spreadsheet-style grid of clients with the MCL columns marked *Show in search*.

- **Search** across every visible value, the client token and id. Typing filters as you go.
- **Quick filters**: All · Active today · Has services · No services · Highlighted · Archived, plus
  *More*: Most viewed / active, Has login credentials, Missing passwords, per-service filters.
- **Filing status strip**: per client, chips such as `[GSTR-1 · Jun 26]` coloured by the status
  ladder — the latest two captured periods per form, then the current period if it fits (see
  reports.md). It is **off by default**: the last column is then **Services** (service dots). Turn
  it on with the *Filing status* switch in the **Columns** menu (admin mode only) and the column
  becomes Filing status. The Columns menu is hidden in staff mode: column visibility is an admin choice.
- **Cell formatting**: right-click → fill colour / text colour / custom / clear; undo and redo.
  Colours replicate to every PC.
- **Quick-Copy**: click a value to copy it (columns allowed in Options → Quick-Copy Fields).
- Double-click (or Enter) a row to open **Client Detail**. The row menu also has Edit, Manage
  services, Archive and Delete (admin).
- The sync button refreshes the grid now; the grid also reloads itself when another PC's changes
  arrive (only when visible — otherwise on next show).

## Client Detail (`ui/windows/client_detail_window.py`)

Opens in the slide panel. Cards:

- **Header** — client name, the client token badge (click to copy), the ⋯ menu (Services…, Edit).
- **Services** — one button per attached service, labelled by its action:
  **Autofill** (Fast Autofill), **Assist** (SMTI Manual Assist), **Copy login** (MECP), plus the
  optional second action. See login-assistance.md for what each does. For an Income Tax client whose
  password is not SCC-verified, MECP opens in **SCC mode** (with the password combinations).
- **Identity** — identity columns with Copy buttons.
- **Logins** — user IDs and masked passwords with Copy / Show buttons (eye buttons can be turned
  off in Options → Action Buttons).
- **Notes**.
- **Portal values** — values SGT captured for Sera Distill's Profile builder and Others
  containers.

Every autofill and copy is recorded in the audit log and the per-PC activity counters.

## Manage Clients (Admin, `ui/windows/admin_window.py`)

- **Add New Client** — a form built from the MCL; identity fields validated.
- Edit a client, attach/detach services (click to toggle), archive / restore, **Delete
  permanently…** (with confirmation).
- Filters: All active clients, Archived only, Active today, Has attached services, Has login
  credentials, Missing passwords; bulk selection for archive/restore.
- Duplicate inspection ("Inspect conflicts…").

## Tracker Dump (`ui/windows/tracker_dump_window.py`)

The workspace for every captured filing.

- **Summary tiles** (click to filter): Client containers · Need a client · Awaiting e-verification
  · Not submitted · Captured today.
- **Views**: *Containers* (grouped by client container, SRPF) or *Raw captures* (one row per
  tracker row). Columns: Client, Filing, Period, Status, Actions, Updated, Device. Column chooser on
  the header's right-click.
- **Filters**: status (Submitted & E-verified, Submitted, Pending e-Verification, Other EVC, Not
  submitted), portal (Income Tax, GST, TRACES/TDS), client (Registered / Unregistered — action
  required), date (Today, 7 days, 30 days), source (Hide SGT / SGT only), free-text search.
  Paged (25 per page by default).
- **Row menu**: View Raw Payload / Inspect Client Container (Overview and Raw JSON tabs),
  **Notes & Media** (notes plus two screenshots per row, with OCR of a pasted screenshot),
  **+ Create Client** from a capture (prefilled from the payload), mark as wrong client, Delete.
  The Actions column can launch a service action for the row's client.
- **Tools menu**: Re-Resolve Identities (SRPF) · Map Datapoints to MCL Columns… · Open LTT sheet ·
  Open GST Reconciliation Log · Export Captures (CSV) · Export SGT Evidence (JSON) · **Distill…**
  (admin PC) · Clear All Captures. (The LTT form rules dialog, `ui/windows/ltt_rules_dialog.py`,
  still exists in code but is not on the menu.)

## DRS System (`ui/dialogs/drs_config_dialog.py`)

Configures and opens the Deadline Reminder System workbook: per return form, which columns its sheet
shows and in which order, and whether it lists only clients with captures (LTT mode); for all forms,
the roster scope (whole MCL roster or service-enrolled only). "Save & refresh" rewrites the
workbook. See reports.md.

## Audit Log (Admin, `ui/dialogs/audit_log_dialog.py`)

The replicated audit log of every PC: time, actor, action (autofill, copy, edit, SCC save, SCK
save, restore, …), client, service, detail. Filterable; exportable.

## Import CSV

Imports clients from a CSV file, mapping CSV columns to MCL columns (`csv_import_dialog.py`).

## Display

Per-PC display scale (Automatic or a manual percentage) and sharp text; applies at the next start
(`display_scale_dialog.py`). Open to all staff.

## Options (Admin, `ui/dialogs/unified_settings_dialog.py`)

| Section | Page | What it sets |
|---------|------|--------------|
| App Settings | **General** | Theme, window mode (fullscreen / square / 950×680), password masking mode and visible characters, auto clipboard clear, Quick-Copy on/off, keep running in background, launch at Windows start-up, run the ARN fixer automatically, the ID / Primary Key column, display scale |
| | **Action Buttons** | Show/Hide eye buttons, **Assist engine** (Extension / OS — per PC) |
| | **SCC Vault Presets** | SCC on/off, detect login automatically, the two PAN-based password formulas and two fixed passwords (labels + values), SCC counts |
| | **Credential Keeper** | SCK on/off |
| | **SCA** | SCA on/off, action mode (autofill / widget), uses per copied UID, UID sources (UID page link + **Pick UID** per service) |
| | **Tracker** | SGT mode (Live / Off), record pages for SGT testing, record pages for SDIS, HUD pill; older engines (VSDC, VSDC-X, VSDC 24/7, SGT Verifier); capture health card (share every N minutes, fleet report, daily digest) |
| | **Screentime** | Every PC's open/close times |
| Column Schema | **Master Column List** | Add / rename / reorder / type columns, identity and PK flags |
| | **Services** | Add/edit services: login link, user-ID and password columns, selectors, action modes, flow, browser, dashboard and UID page links |
| Visibility | **Main Screen / Quick-Copy Fields / Admin Screen** | Which columns show where |
| Data Tools | **Export CSV** | Export clients |
| | **Backup & Restore** | Back up now; restore from a backup; **Restore backup for the whole office** (admin); **Change Office Master Password** |
| | **Purge Duplicates** | Find and merge duplicate clients |

Settings are saved with the footer Save button and apply at once (the capture engines are
reconfigured without a restart).

## Sera Sync dialog (`ui/dialogs/sera_sync_dialog.py`)

Cards: **Live activity** (what sync is doing, SDIS excavator lines, ARN fixer lines) · **Office
members** (PCs, last seen, addresses; **Add workstation**) · **Sync status** (pending outgoing
changes per member, parked changes, stalled streams, Public-network warning) · **Shadow mode**
(start shadow mode, shadow check results with **Run now**, **Go live**) · **Conflicts** (keep the
current value or use the discarded one). See sera-sync.md.

## Tray, HUD and pop-ups

- **Tray icon** — restore, quit; a hint the first time the window hides to the tray.
- **HUD pill** — bottom-left, click-through, shows captures as they happen (tag "SGT (Live)").
- **Alerts** — the in-window toast (bottom-left of Sera's window), plus the always-on-top **SCA
  notice** (top-right of the screen the cursor is on) for warnings that happen while the browser is
  in front. SCK's card sits bottom-right.
