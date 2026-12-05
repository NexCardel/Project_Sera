# 3. Architecture

## Repository layout

```
main.py                 entry point: SeraApp (start-up, wiring, every cross-subsystem handler)
database.py             SeraDatabase: connections to both DBs, sync sealing, apply, snapshots
sera_db/                SeraDatabase mixins: schema & migrations, clients, MCL & services,
                        tracker_dump, SRPF containers, settings, audit/backup, maintenance, sdis
security.py             PBKDF2 / Argon2 helpers (Admin PIN hashing; legacy key derivation)
sera_keys.py            office data key (DEK): DPAPI store, master-password recovery copy
sca_protocol.py         Sera Clipboard Assist protocol v2 (message names, UID normalisation)
clipboard_watch.py      SCA desktop side: clipboard watcher, arms, password grants
automation.py           sends Autofill / SMTI / MECP / SCC / SCK payloads to the extension or OS cards
version.py, version.json   app version; in-app GitHub update check (fallback updater)
start_sera.bat          start the app from the venv without a console

sera_sync/              Sera Sync v3 (21 modules: engine, peer, transport, apply, capture, …;
                        no Qt inside any of them). Imported as `from sera_sync import engine as sync_engine`

core/
  capture/              UI Automation reading of the browser: reader lanes, scope gate, window
                        choice, capture-worker protocol, worker process, C# worker adapter
  sgt/                  Sera Global Tracker: capture loop, engine (15 part-modules), field specs,
                        evidence, corpus/replay, repair, spec health, digest, SDIS containers
  sdis/                 Sera Distill: recorder, excavator/transfer, mining, alignment, ARN fixer
  scc/                  SCC-U: Income Tax login detection on SGT's reads, the SCC card, guarded save
  rotation/             SCK: failed-login watcher, attempts, new-client creation, guarded save
  sca/                  SCA UID picker and UID-page watcher
  os_assist/            OS Assist: UIA worker, locate, the one writer (fill), launcher, SCA/SCK engines
  uia_render/           draws a raw UIA read as an HTML page (used by the UID picker)
  vsdc/                 VSDC router (hosts SGT), worker thread, older OCR/UIA engines, health, alerts
  drs/, ltt/            reports
  capture_outbox.py     never lose a captured row (retries + dead letter)
  dataset_key.py        canonical tracker key
  fleet_health.py, screentime.py, memlog.py, hang_watchdog.py, ui_lag.py, startup_boost.py,
  update_agent.py

ui/
  shell/                AppShell (main window), Sidebar, SlidePanel
  windows/              SearchWindow (All Clients), ClientDetailWindow, AdminWindow (Manage
                        Clients), TrackerDumpWindow, LTT rules dialog
  dialogs/              Options (unified_settings_dialog), Sera Sync, Audit Log, first run,
                        recovery, rejoin, DRS config, Distill, MCL/service managers, …
  os_assist/            the docked desktop cards (DockCard base, SMTI, MECP, SCA, SCA chip, SCK)
  components/kit.py     the UI kit every screen is built from; toast, HUD pill, SCA notice popup
  utils/tokens.py       design tokens (from docs/mockups/fleet/index.html); theme, ui_scale, responsive
  ws_bridge.py          the WebSocket bridge to the extension

sera_extension/, sera_extension_firefox/   Companion extension (MV3), Chrome/Edge and Firefox
native/capture_worker/                      C# capture worker (SeraCaptureWorker.exe)
tracker_dump_parser/                        staged parser for old text tracker dumps + MCL enricher
build_tools/                                PyInstaller spec, build scripts, installer, updater agent
tools/                                      CLIs, probes, dispatchers (not shipped)
scripts/                                    count_loc.bat; scripts/dev/ holds the dispatcher launchers
tests/                                      ~280 test modules (pytest)
docs/                                       this documentation
docs/design/                                older design documents and dispatcher tracking files
                                            (see legacy-docs-map.md)
docs/mockups/                               HTML design mockups and rendered PNGs of the UI
archive/                                    frozen old copies (not used by the app)
```

## Processes

| Process | Started by | Role |
|---------|-----------|------|
| `Amas_Sera.exe` (or `python main.py`) | user / logon task | The app: Qt UI, databases, sync, login assistance, SGT engine. |
| `SeraCaptureWorker.exe` | the app (`core/capture/cs_worker.py`) | Every UI Automation read of the browser for SGT and the SDIS recorder. Talks JSON frames over stdin/stdout. Restarted by a supervisor if it stops beating. |
| `Amas_Sera.exe --capture-worker` | the app, when `capture_worker = process` | The same worker in Python (pickle frames). |
| `Amas_Sera.exe --sdis-mine …` | Distill dialog → Find datapoints | SDIS mining, admin PC only. |
| `sera_update_agent.ps1` | SYSTEM scheduled task `\Amas Sera\Updater` | Downloads, verifies and installs updates. |

## Start-up sequence (`SeraApp.__init__`)

1. **Before Qt:** `--sdis-mine` / `--capture-worker` dispatch; `OPENBLAS_NUM_THREADS=1`; icon fonts
   limited to Material Design Icons; per-PC UI scale chosen (must precede `QApplication`).
2. Copy the extension folders to a stable place (`ensure_permanent_extension`).
3. Create `QApplication`; bind the **WebSocket bridge** (port 48765–48768) at once so a waiting
   extension connects within ~1 s; messages are held until handlers are wired (`mark_ready`).
4. Start the **capture-row worker thread** (`_capture_worker_loop`) which drains `_capture_queue`
   through the capture outbox into the database.
5. Install anything staged in `incoming\`: pending sync swap, **rejoin**, **shadow start**,
   **go-live**, **restore**, **catch-up** — all before any database is opened.
6. Resolve the encryption key: office key via DPAPI → recovery dialog if needed → first-run
   dialog if there is nothing yet.
7. Open `SeraDatabase` (retried at logon), start the 5 s **seal timer** (sync change capture),
   start the daily **backup scheduler**, seed default settings.
8. Start **SCA** (clipboard watcher and UID-page watcher) so cold-boot copies are armed.
9. Start **Sera Sync**: the legacy beacon/snapshot service, v3 discovery, the v3 session engine and
   its mTLS server on 49159, the SDIS excavator, shadow-mode checks (every 30 min).
10. Capture outbox replay (now and every 10 min); update agent check (or in-app updater).
11. Build the UI (`_build_ui`): shell, sidebar, All Clients grid. Other pages are built lazily on
    first open. Tray icon, window mode, shortcuts.
12. Connect bridge handlers, OS Assist hooks, screentime; `bridge.mark_ready()`.
13. Paint the window, then on the first event-loop turn **start the capture engines**
    (`_start_capture_engines`: `VSDCWorker`, HUD pill, SGT wiring, SCC/SCK handlers).
14. Background: ARN autofix (admin PC), memory sampling, hang watchdog, UI lag sampler, deferred
    start-up maintenance (re-link tracker rows to clients, tidy names), then push settings to the
    extension.

## Threads inside the app

| Thread | What it does |
|--------|--------------|
| Qt main thread | UI, all database writes that come from the UI, bridge handlers, OS Assist cards. |
| `VSDCWorker` (QThread) | The capture tick (every 0.35 s): `VSDCRouter.evaluate_tick` → SGT's capture loop. |
| RemoteReader writer / reader / supervisor | Frames to and from the capture worker process; restarts it. |
| Capture-row worker | Writes captured rows (`_process_extension_result`) one at a time through the outbox. |
| SCC-U host | Read-only copies of pages, own time budget, trips off on error. |
| SDIS recorder | Raw-view page reads with its own UIA object; drops reads over 1.5 s. |
| OS Assist UIA worker, WinEvent hub | All OS Assist UIA calls; window events. |
| SCA UID-source watch | Reads the picked UID node on a service's UID page. |
| Sync: discovery, engine scheduler, server, seal timer, backup scheduler, excavator | Sera Sync v3. |
| Watchdogs | hang watchdog (500 ms heartbeat), UI lag sampler (25 ms), memory sampler. |

Cross-thread results reach the UI through Qt signals on `SyncSignalBridge` (main.py) — e.g.
`capture_processed_signal`, `engine_synced_signal`, `sgt_demotion_signal`, `scc_saved_signal`.

## How a capture flows

```
browser ─UIA─► capture worker (C#) ─frames─► RemoteReader ─► SGT capture loop (core/sgt/capture/loop)
   ─► SgtEngine (core/sgt/engine): session per window/tab, profile + datasets via field specs
   ─► row dict ─► VSDCWorker.filing_captured signal ─► SeraApp._handle_extension_result
   ─► _capture_queue ─► capture outbox ─► _process_extension_result ─► db.insert_tracker_dump
   ─► rawPayload.db tracker_dump ─► seal (sync) ─► other PCs
   └► HUD pill, Tracker Dump refresh, DRS refresh
```

The name `_handle_extension_result` is historical: filings used to arrive from the extension's
DOM scripts (SDC). The extension no longer captures anything; every row now comes from the
OS-level engines.

## Lazy loading and memory

Start-up memory is watched closely (`core/memlog.py` marks every stage). Heavy packages are imported
late: `core.vsdc` resolves its exports lazily (PEP 562), OCR/numpy/UIA load only when the capture
engines start, windows other than All Clients are built on first open, SQLite caches are kept
small. A minute after start-up, and when the window is minimised, the working set is trimmed — but
never while the window is in use (a trim made the next click page everything back in).

## Settings: three places

- **Office-wide**: the `app_settings` table in `master.db`. It replicates with LWW, so a setting
  changed on one PC applies on every PC (theme, engine switches, SCA mode, Admin PIN hash, …).
  The admin PC's Settings dialog edits these, and they are the default for every workstation.
- **Per node, set from the admin PC**: the `node_settings` table (`device_id`, `key`, `value`),
  replicated admin-signed. In Sera Sync → **Settings** the admin PC lists every office member by
  device name; the gear opens the Settings dialog for that workstation (node mode: General,
  Action Buttons, SCA and Tracker only, rows about the PC the dialog runs on hidden). Saving
  stores only what was changed there; a value equal to the office value removes the override, so
  the node follows later office changes for everything it does not override. "Reset to admin
  PC's settings" removes all of a node's overrides. Only keys in `sera_db/node_settings.py`
  `NODE_KEYS` can be set per node. `get_setting()` / `get_all_settings()` return this PC's own
  override on top of the office value, so readers need no change; the normal Settings dialog on
  a PC with overrides shows those controls locked and never writes them office-wide. A node
  applies a new value when it next reads it (some only at the next start of Sera), as with
  office-wide changes.
- **Per-PC**: `settings.ini` (`[Automation] assist_engine`, MCL seed) and `QSettings` (display
  scale, sharp text). These never sync.

## Coding conventions the code follows

- No PySide6 import in any `sera_sync/` module, `sera_keys.py` or the capture worker modules; Qt
  lives in `ui/` and `main.py`.
- Nothing logs a password, PAN, GSTIN, client name or page text (see security-and-privacy.md).
  Logs carry ids, counts, lengths and fixed sentences.
- Engines that watch pages are read-only and must never disturb capture: hosts give components a
  frozen copy, a time budget and an off switch.
- Configuration files that hold patterns (SGT field specs, SCC rules, SDIS containers) are checked
  at load against their own examples; a refused edit leaves the last good version running.
- Data is never deleted by migrations: old files are moved to `backups\` or `legacy\`.
