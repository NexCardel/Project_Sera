# Project Sera — Documentation

Written 2026-11-28 against the code at commit `825968f` (app version **2.13.9**, extension **2.13.9**).
It describes the app **as it is now**. The older documents in [design/](design/) are a mix of plans,
blueprints and reports written while features were being built; many of them describe designs that
were later changed or removed. Where an old document is still the best deep reference for one subsystem, the
chapters here link to it. [legacy-docs-map.md](legacy-docs-map.md) lists which old documents are
current, which are history, and which are wrong.

## What Sera is

Project Sera ("Amas Sera" when installed) is a Windows desktop app for Aman Associates, a tax-practice
office. It runs on every office PC and does four jobs:

1. **Client vault.** An encrypted database of the office's clients: their identity details (PAN,
   GSTIN, names, contacts) and the login IDs and passwords for each government portal they use
   (Income Tax e-Filing, GST, TRACES, MCA, …). The columns are configurable.
2. **Login assistance.** Helps staff log in to a client's portal account without seeing or typing
   the password: full autofill, an on-page assist card, a copy card, and *clipboard assist* (copy a
   client's ID anywhere, paste it on the portal, and the password is filled in).
3. **Filing tracker.** Watches the tax portals on screen (read-only, through Windows UI Automation,
   with no code inside the browser) and records every return being worked on and filed: client,
   form, period, status and ARN/acknowledgement number. This is the **Tracker Dump**.
4. **Office sync.** Every PC holds a full copy of the data. PCs on the office LAN replicate changes
   to each other, field by field, over mutual TLS (**Sera Sync v3**).

On top of that it produces deadline/filing-status reports (DRS, LTT workbooks), learns new data
points from captured pages (Sera Distill), and keeps passwords current when they change on a portal
(Credential Keeper).

## Chapters

| # | File | What it covers |
|---|------|----------------|
| 1 | [overview.md](overview.md) | Features, the big picture, glossary of every acronym (SGT, SCA, SCC, SCK, SDIS, DRS, LTT, MCL, …) |
| 2 | [getting-started.md](getting-started.md) | Running from source, first run (New office / Join office), data folder, launch flags |
| 3 | [architecture.md](architecture.md) | Repository layout, start-up sequence, threads and processes, logging |
| 4 | [data-model.md](data-model.md) | The two databases, every table, the MCL (EAV) model, tracker rows, dataset keys, status ladder |
| 5 | [security-and-privacy.md](security-and-privacy.md) | Office key, DPAPI, recovery, Admin PIN, admin signing key, scope gate, privacy rules |
| 6 | [user-guide.md](user-guide.md) | Every screen: All Clients, Client Detail, Manage Clients, Tracker Dump, DRS, Audit Log, Options |
| 7 | [login-assistance.md](login-assistance.md) | Services, Autofill / SMTI / MECP, the extension, OS Assist, SCA, SCC, SCK |
| 8 | [capture-engine.md](capture-engine.md) | How filings are captured: capture worker, SGT, field specs, sessions, rows, health, older engines |
| 9 | [sera-distill.md](sera-distill.md) | SDIS: recording page trees, mining datapoints, registering fields, containers, the ARN fixer |
| 10 | [reports.md](reports.md) | DRS workbook, filing-status strip, LTT workbook, screentime, fleet health, daily digest |
| 11 | [sera-sync.md](sera-sync.md) | Office sync v3: identity, pairing, discovery, transport, change capture, merge, shadow/live, backup, restore |
| 12 | [build-and-release.md](build-and-release.md) | Building the exe and installer, extension packaging, release manifest, silent updater |
| 13 | [development.md](development.md) | Tests, tools catalogue, coding rules the codebase follows, legacy folders |
| 14 | [troubleshooting.md](troubleshooting.md) | Log files, what each tells you, common problems |
| — | [legacy-docs-map.md](legacy-docs-map.md) | Status of every document in the old `docs/` folder |

## Blueprints

Plans for features not built yet live in [Blueprint/](Blueprint/). Every new blueprint is written
there; once a feature is built, the chapter it belongs to describes it as it is.

| File | Feature | Status |
|------|---------|--------|
| [Blueprint/attention-recommender-blueprint.md](Blueprint/attention-recommender-blueprint.md) | Sera Insights: the "needs attention" card under autofill cards, and the learning analytics behind it | Parts A–G built 2026-12-05 (H later) |
| [Blueprint/node-settings-blueprint.md](Blueprint/node-settings-blueprint.md) | Per-node settings: the admin PC sets settings for each workstation from Sera Sync → Settings | Built 2026-12-05 |
| [Blueprint/sdis-v2-production-blueprint.md](Blueprint/sdis-v2-production-blueprint.md) | SDISv2 in production: the maxPage field reader on every PC, recorder changelogs, catalog + ledger on the admin PC, picking and publishing, retiring SDISv1 | Parts A-D built in tools/SDISv2 2026-12-05; wired into the app 2026-12-06 |
| [Blueprint/sync-cpu-blueprint.md](Blueprint/sync-cpu-blueprint.md) | Sera Sync low-CPU redesign: sync only when something changed, send each change once, no change-log scans | A–E built 2026-12-02 (C4 not needed yet) |
| [Blueprint/sync-low-resource-architecture.md](Blueprint/sync-low-resource-architecture.md) | Sera Sync low-resource architecture report: single DB gatekeeper, dynamic star hub, compressed/split `rawPayload.db`, event-driven sync; review notes and extra recommendations (§6–7) | Proposed 2026-12-04 |
| [Blueprint/sync-lean-blueprint.md](Blueprint/sync-lean-blueprint.md) | Lean Sync: the build plan from that report, phased by risk: incremental tracker rebuild, event-driven sync, DB gatekeeper, hub chosen by hardware and screen time, compressed portal pages (`PROTO = 4`); every drawback with its mitigation | Phases 0, 1, 3 built 2026-12-04 (hub off by default, switch in the Sera Sync panel); G steps 1–2 built (3–5 to do); P4+ awaits P0 |
| [Blueprint/sync-lean-g0-gatekeeper-design.md](Blueprint/sync-lean-g0-gatekeeper-design.md) | Lean Sync G0: the database gatekeeper design (one writer per database, read pool, chunked big jobs, supervisor) and the list of every writer, for approval before Phase 2 | Approved 2026-12-04; steps 1–2 built |

## Reading order

- **New to the project:** overview → getting-started → architecture → data-model.
- **Working on capture:** capture-engine, then sera-distill.
- **Working on login features:** login-assistance, security-and-privacy.
- **Touching sync or anything that writes to the database:** sera-sync and data-model first — every
  replicated table has rules about keys and merge modes.
- **Shipping a build:** build-and-release.
