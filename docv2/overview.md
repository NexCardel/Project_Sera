# 1. Overview

## The big picture

```
                         ┌──────────────────────────── one office PC ────────────────────────────┐
                         │                                                                        │
  Browser (Edge/Chrome/  │   Amas_Sera.exe  (PySide6 / Qt, Python)                                │
  Firefox) showing a     │   ┌──────────────┐   ┌───────────────────┐   ┌────────────────────┐   │
  tax portal  ◄──────────┼──►│ Login assist │   │ Capture (SGT)     │   │ UI: All Clients,   │   │
    ▲   ▲                │   │ SCA/SCC/SCK, │   │ reads pages via   │   │ Tracker Dump, DRS, │   │
    │   │  UI Automation │   │ Autofill/SMTI│   │ UI Automation     │   │ Options, Sync…     │   │
    │   └────────────────┼───┤ /MECP        │   │ (capture worker   │   └─────────┬──────────┘   │
    │      (read; OS     │   └──────┬───────┘   │  process, C#)     │             │              │
    │       Assist also  │          │           └─────────┬─────────┘             │              │
    │       fills)       │          │ WebSocket           │ rows                  │              │
    │                    │          │ 127.0.0.1:48765-8   ▼                       ▼              │
  Companion extension ◄──┼──────────┘           ┌─────────────────────────────────────────┐     │
  (fills logins, shows   │                      │ master.db  (clients, MCL, services,     │     │
   cards on the page)    │                      │            settings, audit log)          │     │
                         │                      │ rawPayload.db (tracker_dump, SDIS tables)│     │
                         │                      │  — both SQLCipher, keyed by office key — │     │
                         │                      └──────────────────┬──────────────────────┘     │
                         └─────────────────────────────────────────┼────────────────────────────┘
                                                                   │ Sera Sync v3 (mTLS, LAN)
                                                                   ▼
                                                     the other office PCs (same data)
```

Everything runs on the office PCs. There is no server. The only outside network traffic is:
the update check (GitHub `version.json` and release download), optional phone alerts through
ntfy, and the browser itself.

## Features at a glance

| Area | Feature | Where |
|------|---------|-------|
| Vault | Clients with configurable columns (the **Master Column List**), portal services per client, notes, archive, cell colour highlighting, CSV import/export | All Clients, Manage Clients, Options |
| Login | **Fast Autofill** — extension fills ID + password on the portal login page | Client Detail → service button |
| Login | **SMTI Manual Assist** — a card on the page with Username / Password inject buttons and a 30 s timer | Client Detail |
| Login | **MECP Manual Copy** — a card with Copy buttons; nothing is filled | Client Detail |
| Login | **SCA Clipboard Assist** — copy a client's PAN/GSTIN/login ID anywhere; when it is entered on the portal's login page the password is filled | Always on (Options → SCA) |
| Login | **SCC** — try the office's password patterns for an Income Tax client whose password is not verified; save the one that worked | Options → SCC Vault Presets |
| Login | **SCK Credential Keeper** — a login that fails shows a card to enter the new password, test it, and save it | Options → Credential Keeper |
| Login | **OS Assist** — SMTI, MECP, SCA and SCK as Sera desktop cards docked over the browser, filling through UI Automation instead of the extension | Options → Action Buttons → Assist engine |
| Tracker | **SGT** (Sera Global Tracker) captures every return worked on or filed on the Income Tax and GST portals (and registered portals) into the Tracker Dump | Options → Tracker |
| Tracker | Tracker Dump workspace: search, filters, grouped view, payload inspector, notes & screenshots per row, create client from a capture, CSV export | Sidebar → Tracker Dump |
| Tracker | Capture health per PC, phone alerts (ntfy), a daily digest, crash-safe capture outbox | Options → Tracker |
| Reports | **DRS** (Deadline Reminder System) monthly Excel workbook; the **Filing status** strip in All Clients | Sidebar → DRS System |
| Reports | **LTT** monthly workbook of the latest period filed per client per form | Tracker Dump → Tools |
| Learning | **Sera Distill (SDIS)** — records page structure, mines datapoints across clients, lets the admin register new fields that SGT then captures | Tracker Dump → Tools → Distill… (admin PC) |
| Learning | ARN fixer — repairs GST rows that hold only an ARN, from the SDIS corpus | Automatic on the admin PC |
| Office | **Sera Sync v3** — LAN replication, pairing with a 6-digit code, shadow → live roll-out, conflicts panel | Sidebar → Sera Sync |
| Office | Daily backups (14 kept), office-wide restore, audit log replicated from every PC | Options → Backup & Restore, Audit Log |
| Office | Screentime (when Sera was open on each PC) | Options → Screentime |
| Ops | Silent updates (SYSTEM scheduled task), start at logon, tray mode, per-PC display scale | — |

## Glossary

| Term | Meaning |
|------|---------|
| **ARN** | Application Reference Number — the GST portal's 15-character filing receipt. Income Tax uses a 15-digit **Acknowledgement number**; Sera stores both in `arn_number`. |
| **AY / FY** | Assessment Year / Financial Year (Income Tax periods, e.g. `AY 2026-27`). |
| **Capture worker** | A separate process (`SeraCaptureWorker.exe`, C#; or the app's own exe with `--capture-worker`) that does every UI Automation read of the browser. |
| **Corpus** | Recorded pages: SGT's text corpus (`sgt_corpus/`, for replaying spec changes) and the SDIS node-tree corpus (`sdis_capture/`, `sdis/corpus/`). |
| **Dataset** | One filing: a client + form + period (+ filing preference), with status and ARN. One tracker row per dataset. |
| **Dataset key** | `PORTAL:IDENTIFIER:FORM:PERIOD[:PREFERENCE]` — the canonical key that merges rows from every engine (`core/dataset_key.py`). |
| **DEK / office key** | The 32-byte office data key that encrypts both databases on every PC. |
| **DPAPI** | Windows Data Protection API; the office key is stored DPAPI-protected per Windows user so Sera starts without a password. |
| **DRS** | Deadline Reminder System — the monthly status workbook and the Filing-status strip. |
| **HUD pill** | The small click-through overlay at the bottom-left of the screen that shows captures. |
| **HLC** | Hybrid logical clock used by Sera Sync to order changes. |
| **LTT** | The monthly "latest period filed" workbook (and its rules editor). |
| **MCL** | Master Column List — the admin-defined columns of the client table (PAN, Name, GST ID, GST Password, …). Client values are stored per column (EAV). |
| **MECP** | Manual Extension Copy/Paste — the copy card. |
| **Office mode** | The only key mode left: data keyed by the office key (the old per-PC password + salt mode was removed). |
| **OS Assist** | SMTI/MECP/SCA/SCK implemented as Sera desktop cards that fill through UI Automation (assist engine `os`). |
| **Portal / service** | A *service* is a row in the `services` table: a portal login (name, login link, which MCL columns hold the user ID and password, how to assist). |
| **SCA** | Sera Clipboard Assist — clipboard-armed password fill. |
| **SCC** | Sera Credential Capture ("SCC Vault Presets" in Options) — the office's password patterns (PAN-based formulas and fixed strings) tried for an Income Tax client whose password is not verified. **SCC-U** is the part that watches the login outcome on SGT's reads. |
| **SCK** | Sera Credential Keeper — catches failed logins and saves the new password. |
| **Scope gate** | The rule that only the Income Tax and GST portals (plus admin-registered portal domains) are ever read (`core/capture/scope.py`). |
| **SDIS** | Sera Distill — the page-structure recorder and datapoint miner. |
| **SGT** | Sera Global Tracker — the main capture engine. **SGT-C** = its core; **SGT-I** = its "intelligence" half (built, currently unhooked). |
| **Shadow / live** | Sera Sync roll-out modes: in *shadow* remote changes go to a replica only; in *live* they are applied. |
| **SMTI** | "SMTI Manual Assist" — the assist card with Username / Password inject buttons (the code never expands the letters). |
| **SRPF** | Sera Raw Payload Filter — per-client "containers" grouping a client's raw captures, and identity resolution for captures. |
| **UCW** | Universal Capture Worker — the project that moved all UIA reads into the capture worker process. |
| **UIA** | Windows UI Automation — the accessibility API screen readers use; Sera reads (and, for OS Assist, fills) the browser through it. |
| **VSDC / VSDC-X / VSDC247 / VSDC247-V** | Older capture engines: OCR crosshairs, UIA crosshairs, an OCR submission safety net, and an OCR verifier of SGT. All off by default since SGT became the main engine (2026-09-26). |
