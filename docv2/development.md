# 13. Development

## Running tests

Always use the venv's Python (the system Python has no pytest or dependencies).

**Full suite** — use the live T/F/S plugin (`tools/live_tf.py`); plain `pytest` crashes during
collection because one test module closes stdout:

```powershell
$env:PYTHONPATH="tools"; venv\Scripts\python.exe -m pytest -p live_tf -p no:terminal -p no:cacheprovider tests > "$env:TEMP\sera_tests.log" 2>&1
Get-Content -Path "$env:TEMP\sera_tests.log" -Wait -Tail 20     # watch it in another window
```

One line per test (`T` pass, `F` fail, `S` skip), then a summary and the failed tests.
`tools/sgt_never_miss_suite.py` runs the same thing for unattended workers.

**One file or one test** — plain pytest is fine:

```powershell
venv\Scripts\python.exe -m pytest tests\test_sgt_engine.py
venv\Scripts\python.exe -m pytest "tests\test_sync_apply.py::test_name"
```

For a small change, run the affected test files rather than the whole suite.

### Test layout (`tests/`, ~280 modules)

| Area | Prefix (count) | Notes |
|------|----------------|-------|
| SGT engine, specs, capture loop, reader | `test_sgt_*` (45) | `tests/sgt_golden/` fictional golden pages; `tests/sgt_sim/` simulations |
| Sera Sync | `test_sync_*` (31) | `tests/sync_harness.py` runs several in-process "PCs" |
| UI | `test_ui_*` (28) | Offscreen Qt; `test_ui_kit.py` covers the kit |
| SDIS | `test_sdis_*` (26), `test_class_diff_*` (12) | `tests/class_diff_align/`, `tests/class_diff_tables/` fixtures |
| VSDC engines | `test_vsdc*` (32) | `tests/fixtures/vsdc247_verify/` |
| OS Assist, SCC, SCK, SCA | `test_os_*`, `test_scc_*`, `test_sck_*`, `test_sca_*` | |
| Tracker, DRS, startup, update, … | various | |
| JavaScript | `tests/js/` | extension logic (SCA coordinator, MECP/SCK/SMTI widgets, tab opening, Chrome/Firefox parity) run with `node` from pytest wrappers such as `test_sca_v2.py` — Node must be installed for those tests |
| HTML mocks | `tests/test_page_*.html`, `test_portal_success.html`, … | local portal simulations used by tests and probe tools |

Tests that touch the scope gate set `VSDC_ALLOW_LOCAL_TEST=1`; SGT/SDIS tests redirect their data
folders with `SGT_SHADOW_DIR` / `SDIS_DATA_DIR`. No test may need a real portal or real client
data.

## Tools (`tools/`, not shipped)

| Group | Tools |
|-------|-------|
| **SGT** | `sgt_replay.py` (baseline / diff a spec change against the recorded corpus), `sgt_repair_moved.py`, `sgt_probe_pack.py` (WP0 measurements on a real PC), `sgt_soak_report.py` (pass/fail after a soak, from the logs), `sgt_lines_equivalence.py`, `sgt_atlas.py`, `sgt_i_*` probes and benches |
| **Capture / UIA probes** | `vsdc_uia_probe.py`, `ucw_probe.py` (capture-worker costs), `sgt_i_key_probe.py`, `browser_parity.py` (same fictional pages in every browser), `test_local_html_pages.py` |
| **Older engines** | `vsdc247_e2e_test.py`, `vsdc247_verify_e2e_test.py`, `vsdc247_verify_ocr_check.py`, `vsdc_x_*_test.py`, `vsdc_console_watch.py`, `vsdc_alert_test.py` |
| **SDIS / recovery** | `sdis_regress.py` (counts-only regression over captures), `mr_fixer.py` (ARN fixer CLI), `inject_unknown_gst_arn.py`, `sera_tool_common.py` (app-running gate, open the encrypted DB from a script) |
| **Reports** | `ltt_engine.py`, `build_ltt_tracker.py` |
| **UI** | `ui_gallery.py` (render the kit to PNG), `ui_snapshots.py` (every window offscreen with fake data, at given sizes/scales), `ui_lag_report.py` (rank what made the window lag from `ui_lag.log`) |
| **Build / misc** | `make_logo.py`, `maintenance/` (version bump, Firefox policy installer), `split_database.py` (the one-off split of database.py into `sera_db/`), `patches/` (old one-off patch scripts) |
| **Pre-dev experiments** | `pre_dev/class_diff/` (SDIS research: key probe, compare, snapshot diff, cards, shape map, render, views UI), `pre_dev/os_assist/` (fill spike, perf probe) |

### Project dispatchers

`tools/sgt_overhaul.py`, `autofill_tweaks.py`, `sdis.py`, `os_assist.py`, `sgt_never_miss.py`,
`sync_v3_tracker.py` / `build_sync_v3_tracker.py` run large projects as **work packages**: a fixed
plan JSON (WPs, dependencies, model per WP), one fresh Claude Code CLI session per WP with a runner
prompt, retries, usage-limit sleeps, questions by pop-up (default after 4 minutes), and status /
runs / decisions / checks / questions CSVs viewed live in an Excel workbook through Power Query.
Their files live in the project's `docs/<project>/` folder. Started by the `run_*.bat` files; watched
with `watch_*_worker.bat`. They are development machinery, not part of the app.

## UI rules

- Screens are built from `ui/components/kit.py` (cards, rows, setting rows, nav items, switches,
  segmented controls, tables, dialogs frames, message boxes) and `ui/utils/tokens.py` only. No
  colour, radius or size literals in screens, no `setStyleSheet` with literals, no new widget
  classes outside the kit — add to the kit first, with a gallery state.
- Tokens come from the `:root` block of `Mockups/fleet/index.html`. `Mockups/` holds the HTML
  mockups and rendered PNGs (`baseline/`, `current/`, `built/`, `fleet/`).
- Pages adapt to their own width (`ui/utils/responsive.py`, two thresholds with a gap) and the
  per-PC scale (`ui/utils/ui_scale.py`).
- Heavy pages load lazily on first show; long work runs off the Qt thread and comes back by signal.

## Engineering rules the codebase follows

1. **Privacy first** — never log or send a password, PAN, GSTIN, ARN, client name or page text.
   Use ids, counts, lengths. Applies to prints, logs, HUD text, alerts, test output.
2. **Read-only observers** — anything that watches SGT's pages gets a frozen copy, its own thread,
   a time budget and an off switch; it can ask for more reads, never fewer, and cannot change a
   capture.
3. **Configuration is self-testing** — specs and rule files carry examples and counter-examples;
   a bad edit is refused and the last good version keeps running.
4. **Never lose, never misattribute** — a capture under the wrong client is worse than a missed one,
   and a missed one is not acceptable: contradiction ends sessions, rows are idempotent and
   retried, statuses only climb.
5. **No Qt in sync, keys or capture-worker modules.**
6. **Never delete data in a migration** — move it aside.
7. **Every replicated table is registered** in `sync_schema.py`.
8. Explain "why" in module docstrings — most modules start with a docstring describing the decision
   and the incident that led to it. Keep that habit.

## Frozen and legacy folders

| Folder | What it is |
|--------|-----------|
| `SUDR/` | An old snapshot of the app entry point and the SDC extension scripts (native-host era). Not imported. |
| `.restore_points/` | Copies of old files kept as restore points (`pre_crosshair_5_fix`, `ready_for_use`). Not imported. |
| `tracker_dump_parser/` | Stages A–H of a parser for old text tracker dumps, plus `mcl_enricher.py` / `name_resolver.py` used for enrichment. |
| `artifacts/`, `installer_output/`, `package_*` | Build outputs. |
| `sgt_fields.json` (repo root) | **Not** a stale copy: when running from source this is SGT's *local override* file (`specs.override_path()`). It holds four SGT-lab-accepted `mined.income_tax.*` profile specs (gender, address, residential status, Aadhaar). The built-in file is `core/sgt/specs/sgt_fields.json`. |
| `core/sgt/capture/{reader,scope,uia_text,windows}.py` | Aliases of the modules moved to `core/capture/` (same module objects). |
| `GEMINI.md` | Working rules for another coding agent (never read the database files directly, ask before reading logs or corpus files, ask before pushing). The rules are worth following for any agent. |
