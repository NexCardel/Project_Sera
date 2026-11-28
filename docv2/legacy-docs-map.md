# Map of the old `docs/` folder

Status of each document as of 2026-11-28, checked against the code. **Current** = still accurate
and the best deep reference for its subject. **Partly current** = right in outline, wrong in some
details (read with the docv2 chapter beside it). **History** = describes a design that was built and
later replaced, or a one-off plan that is done; keep for the reasoning, not as a description.
**Outdated** = describes removed features; do not rely on it.

## Overview documents

| Document | Status | Notes |
|----------|--------|-------|
| `README.md` (repo root) | Outdated | Feature list is from v2.9.9: SDC extension crosshairs, Gemini enricher, VSDC as the main engine. Use docv2/overview.md. |
| `docs/project-structure.md`, `docs/WORKSPACE_LAYOUT.md` | Outdated | Predate `core/capture`, `core/sgt/engine`, `sera_db/`, OS Assist. Use docv2/architecture.md. |
| `docs/codebase-architecture-nodes.md` (+ PDF) | Outdated | 2026-09-22 architecture. |
| `docs/setup.md` | Outdated | Use docv2/getting-started.md. |
| `docs/features-security.md` | Partly current | Security controls mostly right; feature list old. Use docv2/security-and-privacy.md. |
| `docs/build-release.md` | Partly current | Build steps right; read docv2/build-and-release.md for the update agent and release manifest. |
| `docs/firefox-extension-signing.md` | Current | |
| `docs/operations-sync.md` | Current | Operator's guide to Sera Sync v3 (recovery kit, hand over / become admin, client token letters per PC). Complements docv2/sera-sync.md. |

## Capture

| Document | Status | Notes |
|----------|--------|-------|
| `docs/sgt-blueprint.md` | Partly current | SGT's founding design and §14 (SGT-I). Shadow mode was removed (SGT is off / live); SGT-I is unhooked. |
| `docs/sgt-never-miss-blueprint.md` | Current | Reader v2, lanes, change gate, OCR lane, background windows. |
| `docs/ucw/ucw-plan.md` | Current | The capture worker process (C# default). |
| `docs/sgt-refactor-status.md` | Current | The split of the engine into `core/sgt/engine/` parts. |
| `docs/sgt_v2/sgtv2-design.md` | History | SGTv2 was dropped; only its evidence collector (`core/sgt/evidence.py`) was built. |
| `docs/sgt-dataset-gating-plan.md`, `sgt-gst-fixes-plan.md`, `sgt-idle-resume-plan.md`, `sgt-reader-a1-b4-plan.md`, `sgt-recovery-spec-notes.md`, `sgt-stress-problem-report.md` | History | Implemented plans and incident reports. |
| `docs/sgt-overhaul-*.{md,csv,json}`, `docs/sgt_never_miss/` | History | Dispatcher plan/status files of finished projects. |
| `docs/vsdc-x-engine-guide.md`, `docs/Blueprints/Sera_Visual_Screen_Harvester_Blueprint.md`, `docs/vsdc247-safety-net.md` | History | The older engines, now off by default. Accurate for how they work if switched on. |
| `docs/vsdc247-sgt-verifier-plan.md`, `docs/vsdc247-verify-wp0-fixtures.md` | Current | VSDC247-V (off by default). |
| `docs/tracker-status-matrix-and-storage.md` | Partly current | Status ladder is right; storage details predate dataset keys and SGT rows. |
| `docs/file-submission-tracker.md`, `docs/fst-classifier-and-lifecycle-engine.md` | Outdated | The FST classifier of the extension-capture era. |
| `docs/api-payloads-matrix.md` | Outdated | The API interceptor (SAD) is retired. |
| `docs/dom-parser-1-guide.md`, `docs/simpleParser.md`, `docs/TEMP_SDC_ITR_AY_ISSUE.md`, `docs/Blueprints/SDC_Blueprint.md`, `docs/Blueprints/SDC_GST_Submission_Routing_Plan.md` | Outdated | The SDC extension capture is retired. |
| `docs/Blueprints/sera-timeline-decoder-blueprint.md` | History | `tracker_dump_parser/`. |

## Sera Distill

| Document | Status | Notes |
|----------|--------|-------|
| `docs/sdis/sdis-blueprint.md`, `docs/sdis/README.md` | Current | All Parts (K, O, P, Q, S, T, …) referenced by the code. |
| `docs/datapoint-engine-goal.md` | Current | The goal statement. |
| `docs/sdis_experiments/*`, `docs/cards_rows/*` | Current (active research) | `progress.md` is being updated now. |
| `docs/gst_arn_recovery/*` | Current | ARN fixer and test injector plans. |
| `docs/uia_render/plan.md` | Current | |

## Login assistance

| Document | Status | Notes |
|----------|--------|-------|
| `docs/sera-clipboard-assist.md` | Partly current | SCA v2 protocol; add UID sources from `sca-uid-node-plan.md`. |
| `docs/sca-uid-node-plan.md`, `docs/sca-v2-framework.md` | Current | UID page / picked node. |
| `docs/sca-redesign-blueprint.md` | History | Pre-v2 SCA. |
| `docs/autofill_tweaks/autofill-tweaks-blueprint.md` | Current | Part G = SCC-U. |
| `docs/os_assist/os-assist-blueprint.md` (+ report, merge-readiness) | Current | |
| `docs/sck/sck-os-plan.md` | Current | SCK at OS level and new-client capture. |
| `docs/browser-automation-extension.md` | Partly current | Extension roles right; check against docv2/login-assistance.md. |
| `docs/app-extension-communication-report.md` | History | Why the WebSocket bridge replaced native messaging. |
| `docs/model-b-desktop-test-fill-blueprint.md` | History | Superseded by the SCK card (extension widget and OS card). |
| `docs/tracker_dump_autofill_button_plan.md` | History | Implemented (Tracker Dump Actions column). |

## Sync

| Document | Status | Notes |
|----------|--------|-------|
| `docs/sera-sync-v3-blueprint.md` | Current | The design every `sync_*.py` docstring cites (§ numbers, WP ids). |
| `docs/sera-sync-v3-open-problems.txt`, `-plan.json`, `-status.csv`, `-checks.csv`, `-agents.xlsx` | History | Project tracking for the v3 build. |

## UI

| Document | Status | Notes |
|----------|--------|-------|
| `docs/Sera_UI.md` | Partly current | Design system intent; the authority is now `ui/components/kit.py` + `ui/utils/tokens.py` + `Mockups/fleet/`. |
| `docs/ui-scale-adaptive-layout-plan.md` | Current | Per-PC scale and width modes. |
| `docs/ui_perf/plan.md` | Current | UI speed work (lazy pages, lag sampler). |
| `docs/Blueprints/Sera_UI_UX_Redesign_Blueprint.md`, `Sera_Audit_Log_Improvement_Blueprint.md` | History | |
| `docs/notes_media_fix_plan.txt` | History | |

## Reports

| Document | Status | Notes |
|----------|--------|-------|
| `docs/Blueprints/DRS_Deadline_Reminder_System_Specification.md` | Current | |
