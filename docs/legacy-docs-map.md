# Map of `docs/design/` (the older design documents)

On 2026-12-05 the older `docs/` folder moved to `docs/design/`, and the current documentation
(formerly `docv2/`) became `docs/` itself. The file names below are relative to `docs/design/`.

On 2026-11-28 the old documents that described removed features, or that the current docs replace, were
deleted from the old `docs/` (list at the bottom; all recoverable from git history, e.g.
`git show 825968f:docs/setup.md`). What remains is kept for one of three reasons:

- **Design reference** — the deep design of a subsystem, cited by section/WP number in the code's
  docstrings. The current docs summarise; these hold the reasoning and decisions.
- **Cited by code or tests** — a finished plan or report that a module or test names as its source.
- **Tool data** — plan/status/runner files that the development dispatchers (`tools/*.py`) and
  their tests read and write. Deleting them breaks those tools.

## What remains

| Document | Kept as | Notes |
|----------|---------|-------|
| `operations-sync.md` | Design reference | Operator's guide to Sera Sync v3 (recovery kit, hand over / become admin, token letters per PC). Complements [sera-sync.md](sera-sync.md). |
| `sera-sync-v3-blueprint.md` | Design reference + tool data | Cited throughout `sync_*.py`; `tests/test_sync_v3_tracker.py` copies it. |
| `sera-sync-v3-plan.json`, `-status.csv`, `-checks.csv`, `-agents.xlsx`, `-open-problems.txt` | Tool data / cited | `tools/sync_v3_tracker.py`, `build_sync_v3_tracker.py`, `sera_sync/shadow.py`, tests. |
| `sgt-blueprint.md` | Design reference | SGT's founding design and §14 (SGT-I). Shadow mode and SGT-I have since been removed. |
| `sgt-never-miss-blueprint.md`, `sgt_never_miss/` | Design reference + tool data | Reader v2, lanes, change gate. |
| `ucw/ucw-plan.md` | Design reference | The capture worker process. |
| `sgt-refactor-status.md` | Design reference | The split of the engine into `core/sgt/engine/`. |
| `sgt-dataset-gating-plan.md`, `sgt-gst-fixes-plan.md`, `sgt-recovery-spec-notes.md` | Cited | Named by SGT tests and `sgt_fields.json` notes. |
| `sgt-stress-problem-report.md` | Cited | The problem statement behind the never-miss blueprint and the verifier plan. |
| `sgt_v2/sgtv2-design.md` | Cited | SGTv2 was dropped; only its evidence collector (`core/sgt/evidence.py`, which cites it) was built. |
| `sgt-overhaul-*` | Tool data | `tools/sgt_overhaul.py` and its test. |
| `vsdc-x-engine-guide.md`, `vsdc247-safety-net.md`, `Blueprints/Sera_Visual_Screen_Harvester_Blueprint.md` | Design reference | The older engines (still in the code, off by default). |
| `vsdc247-sgt-verifier-plan.md`, `vsdc247-verify-wp0-fixtures.md` | Design reference + cited | VSDC247-V. |
| `sdis/`, `datapoint-engine-goal.md`, `sdis_experiments/`, `cards_rows/` | Design reference + tool data | SDIS blueprint (all Parts), active research (`sdis_experiments/progress.md`). |
| `gst_arn_recovery/` | Design reference | ARN fixer and test injector. |
| `uia_render/plan.md` | Design reference | |
| `sca-uid-node-plan.md`, `sca-v2-framework.md` | Design reference | SCA UID page / picked node. |
| `autofill_tweaks/` | Design reference + tool data | Part G = SCC-U. |
| `os_assist/` | Design reference + tool data | OS Assist blueprint, report, merge readiness. |
| `sck/sck-os-plan.md` | Design reference | SCK at OS level and new-client capture. |
| `app-extension-communication-report.md` | Cited | Why the WebSocket bridge replaced native messaging (cited by `background.js`, `test_ws_bridge.py`). |
| `firefox-extension-signing.md` | Design reference | |
| `Sera_UI.md` | Cited | Design-system intent (cited by `docs/mockups/`); the authority is now `ui/components/kit.py` + `ui/utils/tokens.py`. |
| `ui-scale-adaptive-layout-plan.md`, `ui_perf/plan.md` | Design reference | |
| `Blueprints/DRS_Deadline_Reminder_System_Specification.md` | Design reference | |

## Deleted on 2026-11-28

| Deleted | Why | Now covered by |
|---------|-----|----------------|
| `project-structure.md`, `WORKSPACE_LAYOUT.md`, `codebase-architecture-nodes.md`, `Blueprints/codebase-architecture-nodes.pdf` | Pre-dated today's layout | architecture.md |
| `setup.md` | Out of date | getting-started.md |
| `features-security.md` | Out of date | overview.md, security-and-privacy.md |
| `build-release.md` | Missing the update agent and release manifest | build-and-release.md |
| `browser-automation-extension.md`, `sera-clipboard-assist.md`, `sca-redesign-blueprint.md`, `model-b-desktop-test-fill-blueprint.md` | Superseded designs | login-assistance.md |
| `tracker-status-matrix-and-storage.md` | Out of date | data-model.md |
| `file-submission-tracker.md`, `fst-classifier-and-lifecycle-engine.md`, `api-payloads-matrix.md`, `dom-parser-1-guide.md`, `simpleParser.md`, `TEMP_SDC_ITR_AY_ISSUE.md`, `Blueprints/SDC_Blueprint.md`, `Blueprints/SDC_GST_Submission_Routing_Plan.md` | Features removed (extension capture, API interceptor) | capture-engine.md |
| `Blueprints/Sera_UI_UX_Redesign_Blueprint.md`, `Blueprints/Sera_Audit_Log_Improvement_Blueprint.md`, `Blueprints/sera_client_detail_mockup.svg` | Superseded by the kit and `docs/mockups/` | user-guide.md, development.md |
| `Blueprints/sera-timeline-decoder-blueprint.md` | Finished one-off (`tracker_dump_parser/`) | development.md |
| `tracker_dump_autofill_button_plan.md`, `notes_media_fix_plan.txt`, `sgt-idle-resume-plan.md`, `sgt-reader-a1-b4-plan.md` | Finished plans | capture-engine.md, user-guide.md |
