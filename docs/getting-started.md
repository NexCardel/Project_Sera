# 2. Getting started

## Requirements

- Windows 10/11 (the app uses DPAPI, UI Automation, Windows OCR, WinEvents and Task Scheduler —
  it does not run elsewhere).
- Python 3.12 (the project venv is built on it), and the packages in `requirements.txt`:
  PySide6 (UI), qtawesome (icons), sqlcipher3-wheels (encrypted SQLite), argon2-cffi,
  cryptography, spake2 (pairing), ifaddr (LAN adapters), comtypes (UI Automation), Pillow +
  winrt-Windows.Media.Ocr (screenshots + OCR), pandas / numpy / lxml / openpyxl (data and Excel),
  nameparser, pyinstaller (packaging). Playwright is only used by dev/test tools.
- A browser: Edge, Chrome or Firefox. The Companion extension is needed for the extension assist
  engine; SGT capture and OS Assist need no extension.
- The C# capture worker `native/capture_worker/bin/SeraCaptureWorker.exe` (built with
  `native/capture_worker/build.bat`; prebuilt in the repo).

## Run from source

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python main.py            # or start_sera.bat (pythonw, no console)
```

Use `venv\Scripts\python.exe` for everything (tests, tools): the system Python does not have the
dependencies.

## First run

On a PC with no `keys/office.json` and no `master.db`, the **Initial Setup** dialog
(`ui/dialogs/first_run_dialog.py`) offers:

1. **Create a New Office** — this PC becomes the admin PC. Sera creates the office data key
   (DEK), the office admin signing key, an empty `master.db`, and its own membership record. You
   choose an office name and a **master password**. The master password is not needed day to day:
   it wraps a recovery copy of the office key (and the admin key) for when DPAPI cannot open them
   (`sync_office.create_new_office`).
2. **Join an Existing Office** — on the admin PC, open **Sera Sync → Add workstation**; it shows a
   6-digit code (`123 456`) for 5 minutes. Enter it on the new PC. The two PCs pair over SPAKE2 on
   TCP 49158 and the new PC downloads a snapshot of both databases from the admin PC
   (`sync_office.join_office`, `sync_pairing`, `sync_snapshot`). If the download fails after pairing,
   the next start offers to resume it.

After that, every start unlocks the vault silently with the DPAPI-protected office key. If DPAPI
cannot decrypt it (new Windows profile, restored disk), the **Office recovery** dialog asks for the
master password (5 tries) or a `.serakit` recovery file.

A PC that has an old `master.db` but no office key (an install from before Sera Sync v3) is offered
**Rejoin office**: its old files are moved to `legacy/<timestamp>/`, it pairs and downloads the
office snapshot, then it can salvage clients and captures only it had (`sera_sync/rejoin.py`).

**Admin Mode** is protected by an **Admin PIN**. The first time someone turns Admin Mode on, they
create the PIN (stored as an Argon2 hash in the synced `app_settings.admin_pin_hash`, so it is the
same on every PC). There is no default PIN.

The staff name shown in the sidebar is the first line of `device_identity.txt` (the PC's host name
when the file is missing).

## The data folder

Everything Sera keeps is in `%USERPROFILE%\AmanAssociates_Sera\`:

```
master.db, rawPayload.db     the two SQLCipher databases (see data-model.md)
keys\                        office.json (not secret), office_key.dpapi / .recovery,
                             admin_key.dpapi / .recovery, device_cert.pem, device_key.pem
                             (+ .pass.dpapi), sync_seq.json
settings.ini                 per-PC settings: [Automation] assist_engine, the MCL seed, ...
device_identity.txt          this PC's display name
backups\                     daily-<date>\ (14 kept), pre-restore-*, pre-go-live-*, peer_logs-*
incoming\                    staged joins, restores, catch-ups, pending swaps (installed at start-up)
legacy\<ts>\                 files moved aside by Rejoin office
shadow\                      Sera Sync shadow-mode replica databases
logs\                        vsdc.log, sync.log, sca.log, os_assist.log, memory.log, hang.log,
                             ui_lag.log, capture_worker_fault.log, gst_reconciliation.txt,
                             vsdc247_verify.jsonl  (see troubleshooting.md)
sgt_shadow\                  SGT's own log (sgt_shadow_*.jsonl), sessions_state.json (crash
                             snapshot), undelivered_rows.jsonl (capture dead letter)
sgt_corpus\                  page text SGT read (replay corpus, 30 days, local only)
sdis_capture\                SDIS recorder output (sdis_YYYY-MM-DD.jsonl, 500 MB cap)
sdis\                        admin PC only: corpus\<device>\, memory.json.gz, mr_fixer\
sgt_i\                       left over from the removed SGT-I (only if it was ever on; safe to delete)
scc\                         counts.json
media\                       Notes & Media screenshots attached to tracker rows
DRS\, LTT\                   generated workbooks + CSV feeds
screentime.txt               STARTED / CLOSED lines for this PC
sdis_fields.json, sdis_containers.json, ltt_rules.json, sgt_fields.json (optional local override)
sera_extension\, sera_extension_firefox\   stable copies of the extension folders
```

Do not copy the databases with Syncthing, OneDrive or similar — they are SQLCipher files written
continuously; use Sera Sync.

## Launch arguments and environment variables

`main.py` checks two flags **before importing Qt or opening any database**:

| Argument | What runs |
|----------|-----------|
| `--capture-worker` | The Python capture worker process (`core/capture/worker_main.py`). Sera starts it itself when `capture_worker = process`. |
| `--sdis-mine --captures <dir> [--state <file>] [--rebuild]` | SDIS "Find datapoints" mining child (`core/sdis/mine_process.py`); prints JSON progress lines. |
| `--startup` | Passed by the logon task: raise priority during boot, single-instance mutex, retry a locked database (`core/startup_boost.py`). |

| Variable | Effect |
|----------|--------|
| `SERA_CAPTURE_WORKER` = `csharp` / `process` / `inproc` | Overrides the `capture_worker` setting (default `csharp`). |
| `SERA_CAPTURE_EVENTS=on` | Turns on the page-change WinEvent listener in the capture worker (off by default: a desktop-wide hook once made Edge stop answering). |
| `SERA_UI_LAG=off` | Turns off the UI lag sampler (`core/ui_lag.py`). |
| `SGT_MODE` | Overrides the SGT mode setting (`off` / `live`). |
| `SGT_SHADOW_DIR` | Where SGT's log, crash snapshot and dead letter go (tests). |
| `SDIS_DATA_DIR` | Where SDIS keeps its data (tests, regression runner). |
| `VSDC_ALLOW_LOCAL_TEST=1` | Lets the scope gate accept `file://` and `localhost` pages (tests and dev tools only). |
| `VSDC_ALERT_TOPIC`, `VSDC_ALERT_SERVER` | ntfy phone-alert topic and server (or `vsdc_alert.json` next to the program). |
| `GST_RECONCILIATION_LOG` | Path of the VSDC247-V reconciliation log. |

## Helper batch files (repo root)

| File | Purpose |
|------|---------|
| `start_sera.bat` | Start the app from the venv with `pythonw` (no console). |
| `run_sdis.bat`, `run_os_assist.bat`, `run_autofill_tweaks.bat`, `run_sgt_never_miss.bat`, `run_sgt_overhaul.bat` | Development dispatchers that run a project's work packages one by one with Claude Code CLI sessions (see development.md). Not part of the app. |
| `watch_*_worker.bat` | Live view of the current dispatcher worker. |
| `count_loc.bat` | Lines of code by extension. |
