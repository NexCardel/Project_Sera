# Project Sera

Project Sera ("Amas Sera" when installed) is a Windows desktop app for Aman Associates, a tax-practice
office. It runs on every office PC and does four jobs:

1. **Client vault**: an encrypted database of clients and their government-portal logins.
2. **Login assistance**: fills portal logins without staff seeing or typing the password
   (autofill, assist cards, clipboard assist).
3. **Filing tracker**: reads the tax portals on screen (Windows UI Automation, read-only) and
   records every return being worked on and filed, in the **Tracker Dump**.
4. **Office sync**: PCs on the office LAN replicate changes to each other (**Sera Sync v3**).

**Documentation: [docs/README.md](docs/README.md).** Start with
[overview.md](docs/overview.md) (features and a glossary of every acronym) and
[architecture.md](docs/architecture.md) (how the code fits together).

---

## Folder map

```text
main.py               app entry point (SeraApp: start-up and wiring)
start_sera.bat        start the app from the venv, no console window
database.py           SeraDatabase: both encrypted databases, sync sealing, snapshots
security.py, sera_keys.py, sca_protocol.py, clipboard_watch.py, automation.py, version.py
                      app modules that sit beside main.py (see docs/architecture.md)

sera_db/              database mixins: schema & migrations, clients, tracker, settings, …
sera_sync/            Sera Sync v3: discovery, pairing, transport, engine, apply, … (no Qt)
core/                 everything that isn't UI: screen capture (SGT, VSDC), Distill (SDIS),
                      login assistance (SCA, SCC, SCK, OS Assist), reports (DRS, LTT), …
ui/                   the Qt user interface: main window, windows, dialogs, desktop cards, UI kit
sera_extension/       companion browser extension for Chrome / Edge
sera_extension_firefox/   the same extension for Firefox
native/               C# capture worker (SeraCaptureWorker.exe)
tracker_dump_parser/  parser for old text tracker dumps + MCL enricher

tests/                pytest suite (~290 modules)
tools/                developer CLIs, probes and dispatchers (not shipped)
build_tools/          PyInstaller packaging, Inno Setup installer, updater agent
scripts/              count_loc.bat; scripts/dev/ holds the dispatcher launchers
docs/                 documentation; docs/design/ older design notes, docs/mockups/ UI mockups
archive/              frozen old copies, not used by the app
```

Settings for AI coding assistants are in `CLAUDE.md` and `GEMINI.md`.

---

## Quick start

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium
python main.py            # or start_sera.bat
```

On first launch Sera asks whether to create a **New office** or **Join office** (6-digit code shown
on the admin PC). The office key is kept per PC under `keys/`, protected by Windows DPAPI, so Sera
starts without a password prompt. Admin Mode stays behind the Admin PIN. More in
[getting-started.md](docs/getting-started.md).

## Running the tests

```powershell
$env:PYTHONPATH="tools"; venv\Scripts\python -m pytest -p live_tf -p no:terminal -p no:cacheprovider tests
```

The `live_tf` plugin prints one line per test (`T` pass, `F` fail, `S` skip). Plain `pytest` crashes
during collection because one test module closes stdout. To see one failure's traceback, run that
test alone: `venv\Scripts\python -m pytest <test id>`.

## Runtime data

Sera keeps its data in the user profile, not in this folder:

```text
%USERPROFILE%\AmanAssociates_Sera\
|-- master.db           SQLCipher-encrypted client vault
|-- rawPayload.db       SQLCipher storage for tracker_dump filings (same office key)
|-- keys\               office key (DPAPI + master-password copy), office.json, device certificate
|-- backups\            daily backups (14 kept), pre-restore / pre-go-live copies
|-- incoming\           staged joins, restores and catch-ups (installed at start-up)
`-- logs\
```

Staff PCs share data only through **Sera Sync** (Admin → Sera Sync). Don't copy the database files
with Syncthing or cloud-sync tools. See [sera-sync.md](docs/sera-sync.md).

## Build and release

```powershell
venv\Scripts\python build_tools\build_package.py
& "C:\Program Files\Inno Setup 7\ISCC.exe" build_tools\installer_setup.iss
```

The installer is written to `installer_output\Amas_Sera_Setup_v<version>.exe`. The full release
steps are in [build-and-release.md](docs/build-and-release.md). Changes by version are in
[CHANGELOG.md](CHANGELOG.md).
