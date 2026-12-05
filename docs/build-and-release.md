# 12. Build and release

## Version numbers

Four places must agree, or the build refuses to run:

| File | Field |
|------|-------|
| `version.py` | `APP_VERSION` |
| `build_tools/installer_setup.iss` | `#define MyAppVersion` |
| `sera_extension/manifest.json` | `version` |
| `sera_extension_firefox/manifest.json` | `version` |

`tools/maintenance/bump_version.py` / `bump_ver.py` update them (check the result — the script
still knows about some old paths).

## Build the executable — `build_tools/build_package.py`

```powershell
venv\Scripts\python build_tools\build_package.py
```

1. **Preflight** — every runtime module importable in this interpreter (PySide6, qtawesome,
   sqlcipher3, cryptography, argon2, openpyxl, pandas, numpy, lxml, PIL, comtypes, the winrt OCR
   modules, …); comtypes' `UIAutomationClient` wrapper generated now so the bundle ships it; the
   extension signing key `build_tools/sera_extension.pem` present (a new key would mean a new
   extension id and break every installed copy); the four version numbers equal. Any failure: nothing
   is built.
2. **Extension packages** (`build_extension.py`) — a signed CRX for Chrome/Edge (CRX3, signed with
   `sera_extension.pem`) and the Firefox XPI, into `package_assets/extension/`
   (`ProjectSeraCompanion.crx`, `extension_id.txt`, `extension_version.txt`).
3. **PyInstaller** with `build_tools/Amas_Sera.spec` → `package_dist/Amas_Sera/Amas_Sera.exe`
   (work files in `package_build/`).
4. **C# capture worker** — `native/capture_worker/build.bat` compiles it with the .NET Framework C#
   compiler that ships with Windows, and it is copied next to `Amas_Sera.exe`. The build stops if it
   fails ("an installer without it would read no pages").

## Build the installer — Inno Setup

```powershell
& "C:\Program Files\Inno Setup 7\ISCC.exe" build_tools\installer_setup.iss
```

Output: `installer_output\Amas_Sera_Setup_v<version>.exe`. The installer:

- installs to `Program Files\Aman Associates\Amas Sera`, with the extension files and the updater
  scripts;
- adds the firewall rule **Amas Sera Sync** (inbound, `Amas_Sera.exe`, all profiles);
- registers the SYSTEM scheduled task **`\Amas Sera\Updater`** (`register_update_task.ps1`);
- on uninstall removes the firewall rule, the updater task and the per-user `Startup-*` tasks.

## Firefox signing — `build_tools/sign_firefox.py`

Release Firefox installs only Mozilla-signed add-ons. Signing is unlisted/self-distributed through
addons.mozilla.org with `WEB_EXT_API_KEY` / `WEB_EXT_API_SECRET` in the environment (never
committed). The signed XPI is installed on staff PCs by
`tools/maintenance/setup_firefox_permanent_policy.bat`. Details: `docs/design/firefox-extension-signing.md`.

## Publish a release

1. Build the installer.
2. Upload it as GitHub release `v<version>` of the repository.
3. `venv\Scripts\python build_tools\release_manifest.py "Release notes"` writes
   `installer_output\version.json.next` with the installer's **SHA-256** and download URL.
4. Commit it to `main` as `version.json`. The update feed is that file on `main`:

```json
{ "version": "2.13.9", "min_required_version": "2.9.9", "mandatory": true,
  "download_url": "https://github.com/…/releases/download/v2.13.9/Amas_Sera_Setup_v2.13.9.exe",
  "sha256": "…", "release_notes": "…" }
```

The order matters: the agent installs only an installer whose hash matches `version.json`, so the
feed must be generated from the exact uploaded file.

## How PCs update

**Silent agent (installed builds)** — `build_tools/updater/sera_update_agent.ps1`, run as SYSTEM
at boot and every 30 minutes:

1. Read `version.json` on GitHub `main`; stop unless it is newer than the installed version
   (Inno's DisplayVersion).
2. Download the release asset (must be a release asset of this repository; a feed without
   `sha256` is ignored) into `%ProgramData%\AmasSera\updater`, verify SHA-256.
3. Write `pending.json`. The running app (`core/update_agent.py`) sees it and **closes itself once
   no capture has come in for 30 s** and none is being written — at most twice a day per version, so
   a failing install cannot keep closing it. A hidden relauncher in the user's session starts the
   agent task, waits for the install, and reopens the app (the old version too if the install
   failed).
4. Once `Amas_Sera.exe` is not running: silent install, `last_result.json`. At most 3 attempts per
   version. Log: `%ProgramData%\AmasSera\updater\agent.log`.

**In-app updater (source runs, old installs without the agent)** — `version.py`
`BackgroundUpdateManager` checks the same feed every 2 hours, downloads, and installs on exit
(needs a UAC prompt). An update is **mandatory** when `mandatory` is true or the running version is
below `min_required_version`; `ui/dialogs/update_dialog.py` then blocks the app until it updates.

## Start at logon — `ui/utils/autostart.py`

A per-user Task Scheduler task `\Amas Sera\Startup-<user>` with an "At log on" trigger (starts
sooner than a Run registry entry), launching with `--startup` (`core/startup_boost.py`: higher
priority during boot, single-instance mutex, retry a locked database). Toggled in Options → General
→ *Launch at Windows startup*.

## Logo and icons

`tools/make_logo.py` generates every logo asset (app/installer icon, sidebar mark, extension
icons) from one geometry.
