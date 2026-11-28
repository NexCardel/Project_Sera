# 8. The capture engine — how filings get into the Tracker Dump

Sera watches the tax portals the way a screen reader does: through **Windows UI Automation**
(UIA), from outside the browser, read-only. Nothing is injected into the page. Since 2026-09-26 the
one capture engine is **SGT — Sera Global Tracker**; the older engines are still in the code, off
by default.

```
VSDCWorker (QThread, tick 0.35 s)
 └─ VSDCRouter.evaluate_tick                     core/vsdc/vsdc_router.py (hosts SGT via SgtLink)
     └─ SGT capture loop                          core/sgt/capture/loop.py
         ├─ windows: which browser windows        core/capture/windows.py
         ├─ scope gate on the window's URL        core/capture/scope.py
         ├─ change gate (32×32 frame signature)   core/sgt/capture/gate.py
         ├─ RemoteReader ─frames─► capture worker core/capture/remote.py → SeraCaptureWorker.exe
         │      (lanes per window: content + scope threads; raw reads for SDIS; flash events)
         ├─ OCR lane for blind pages              core/sgt/capture/ocr_lane.py (Windows OCR)
         └─ SgtEngine.absorb(read)                core/sgt/engine/
              ├─ field specs resolve the lines     core/sgt/specs/ (sgt_fields.json)
              ├─ session / identity / draft / merge
              └─ rows ─► filing_captured signal ─► capture queue ─► outbox ─► tracker_dump
     ├─ copies to SDIS recorder, SCC-U host (SCC + SCK), SGT-I host (unhooked)
     └─ health monitor, spec health, daily digest, phone alerts
```

## Which windows and pages are read

- **Windows** (`core/capture/windows.py`): the browser window in front, plus up to 2 more browser
  windows that are visible but not in front (second monitor, side by side), each looked at every
  1 s. Minimised, cloaked (another virtual desktop), off-screen, hung or fully covered windows are
  left out. Browsers: Edge, Chrome, Firefox.
- **Scope gate**: the URL comes from the last read (Document URL first, address bar second) if
  younger than 2 s; otherwise a URL-only read is asked of the window's scope lane. Only Income Tax,
  GST and registered portal hosts pass (security-and-privacy.md).
- **Change gate**: a window's screenshot is shrunk to 32×32 grey levels; a page is re-read only
  when the URL changed, the signature moved (a toast or banner moves many cells, a caret does not),
  or 15 s passed. A still page costs one hash.

## The capture worker (UCW)

All UIA reads run in a separate process so a browser that stops answering UIA can never freeze
Sera.

- **`SeraCaptureWorker.exe`** (C#, `native/capture_worker/*.cs`, ~60 KB) is the default
  (`capture_worker = csharp`). Each UIA property read is a direct COM call. JSON frames over
  stdin/stdout; `core/capture/cs_worker.py` turns them back into the Python objects.
- `capture_worker = process` runs the Python worker (`main.py --capture-worker`,
  `core/capture/worker_main.py`, pickle frames). `inproc` reads inside Sera (pre-UCW behaviour).
- **Reader** (`core/capture/reader.py`): a read is a ticket (`ReadContext` → `ReadResult`). Each
  watched window has its own lane with two MTA threads — content (page reads) and scope (URL-only).
  A heavy page on one window never delays another. Reads stuck in the browser are abandoned;
  when too many workers are wedged the worker process exits and is restarted fresh.
- **Supervisor** (`core/capture/remote.py`): a worker that stops beating (or exits) is killed and
  restarted with backoff; requests in flight come back as `worker-restart` and are asked again.
  Crashes inside COM leave a stack in `logs\capture_worker_fault.log`.
- **Protocol** (`core/capture/protocol.py`): `request`, `close_lane`, `abandon`, `raw` (SDIS),
  `flash_watch` (SGT-I) → `ready`, `beat`, `result`, `gone`, `raw`.
- Page-change WinEvents (`page_events.py`) can start a URL read at once; off unless
  `SERA_CAPTURE_EVENTS=on`.

**Blind pages**: when UIA returns nothing useful (canvas-painted pages, Flutter's "Enable
accessibility" button), the screenshot goes to the **OCR lane** (Windows.Media.Ocr, 45–100 ms a
scan, at most once per gap per window). OCR results may only **add** to what a session holds
(`SOURCE_POLICY`).

## SGT field specs — `core/sgt/specs/sgt_fields.json`

Nothing about an individual datapoint is in code. The file has these sections:

| Section | What it describes |
|---------|-------------------|
| `profile` | Client profile datapoints (16 today: ITR header/profile names, PAN, DOB, email, phone, TAN; GST welcome name, GSTIN, header name, login username, aggregate turnover). Latch once found, except `merge: promote_longer` (a longer name extends a shorter one). |
| `profile_rules` | How profile parts compose (e.g. first/middle/last → name). |
| `records` | Repeating blocks that each describe one dataset: ITR dataset cards, ITR submit success, ITR e-verification success, GST submit success, GST returns calendar, GST track-return-status, ITR filed-returns history. Each has a `start` line pattern, `max_lines`, `require`d fields and per-field specs. |
| `current_dataset` | The dataset being worked on, built from pieces on any page: form and period from the link, title, labels, selected options; GST form, FY, tax period, status. `complete_when` rules say when it is a whole dataset. |
| `submit_rules` | Which identifier proves which submit level. |
| `dataset_rules` | Checks on a whole dataset before it is written (e.g. an ITR period must be an assessment year); a dataset that breaks one is held, with the reason in the SGT log. |

A spec: `name`, `field`, `portals`, how to find it (`take: anywhere` / `nearest_above`, `labels`
+ `within`), `pattern`, `transforms` and `checks` (named tools from `toolbox.py`, e.g. `upper`,
`ay_label`, `gstin_checksum`, `years_consecutive`), `confidence`, `note`, and mandatory
`examples` / `counter_examples`.

**Policing** (`specs.py`): every pattern is compiled under a size bound and a nesting check (no
`(x+)+`, no back-references), timed against an adversarial string, its tools must exist, and its
examples are run. A failing spec is refused with a console line; on a live edit the last good
version keeps running.

**Three files, loaded in order**: the built-in file; a local override `sgt_fields.json` (installed:
beside the exe if present, else in the data folder; from source: the repo-root `sgt_fields.json` —
same name replaces, `"disabled": true` removes; the SGT lab writes accepted proposals here); and
`sdis_fields.json` (fields registered from Sera Distill, rewritten from the synced `sdis_fields`
table).

The **resolver** (`resolver.py`) only sees lines of text, so UIA and OCR pages follow the same
rules. A label counts only when the text after it is the value; a profile value shown twice
differently on one page is dropped as ambiguous; a dataset needs all its required fields.

## The SGT engine — `core/sgt/engine/`

One class, `SgtEngine`, split into part-modules: `boundaries`, `reading`, `identity`, `draft`,
`merge`, `demotion`, `rows`, `sdis_rows`, `ending`, `persistence`, `journal`, `evidence_hooks`,
`session`, `policy`.

- **Sessions** — one client per browser window/tab. Another tab or portal only *sets the session
  aside*; it comes back with the window. A session ends on a login/logout keyword in the link, 4 h
  idle, the window closing or app quit. Parked sessions can be resumed for 12 h (also on disk).
- **Identity** — the first sighting of the client's PAN/GSTIN attributes the session. The
  protection is *contradiction*, not repetition: a different PAN/GSTIN appearing ends the session
  there; nothing is overwritten. A portal user ID can name the client through the saved client that
  holds that ID (`core/sgt/client_link.py`, strict: exactly one match).
- **Datasets** — never latch. A slot per dataset keyed by ARN, else (form, period). Status climbs
  one ladder shared by every portal: form + period → Draft; + ARN → Submitted (Not Verified);
  + a submit message → whatever its wording says. Only promotes. A list page keeps only the latest
  period; a card naming another client is not attributed.
- **Current dataset** — built across pages; each piece belongs to the page it came from (change or
  clear it there and it changes). It becomes a dataset on submission, when another period opens, or
  at session end — only if complete.
- **Rows** — written to the tracker as soon as a dataset can be keyed, and again whenever it
  changes (`capture_method = SGT_live`, canonical dataset key). The HUD pill shows real captures
  only ("SGT (Live)").
- **Demotion** — a page showing a lower status for a filing that has an ARN is never applied on its
  own; the user is asked (`sgt_demotion_signal`) and the answer applied on SGT's next tick.
- **Unknown client** — a submission whose client never became known is written unattributed and
  raises the phone alert.
- **Crash safety** — open and parked sessions are snapshotted to `sessions_state.json`; the next
  start finishes them.
- **Evidence** (`core/sgt/evidence.py`) — every SGT row carries `raw_payload["sgt_ev"]` (~1 KB):
  app version, PC, session id, how the session was born, which read named the client and set each
  field, tabs, and how the tracker matched the row to a client. It replicates with the row.
  Tracker Dump → Tools → Export SGT Evidence.
- **Journal** — SGT's log `sgt_shadow\sgt_shadow_<date>.jsonl` (one JSON object per line, local),
  HUD events, heartbeat counts for `vsdc.log`.

## Never losing a row — `core/capture_outbox.py`

Rows are written one at a time by the capture-row worker thread. A lock longer than the
connection's 5 s wait, a full disk or any write failure is retried with growing pauses, then the
row goes to `sgt_shadow\undelivered_rows.jsonl`, replayed at start-up and every 10 minutes. Order
is kept (new rows wait behind the dead letter). Rows are idempotent (one per dataset key), so a
row written twice is safe. At quit, the queue is flushed for up to 5 s.

## Watching the watcher

| Piece | What it does |
|-------|--------------|
| `core/vsdc/vsdc_health.py` HealthMonitor | One state per PC: ok, blind, stalled, … On a change: a HUD event, a phone alert, a `vsdc.log` line. Records counts and fixed sentences only. |
| `core/fleet_health.py` | Each PC shares its health record as `app_settings` row `capture_health:<device>`; Options → Tracker shows every PC and a copyable report. |
| `core/vsdc/vsdc_diag.py` | `logs\vsdc.log`: slow/abandoned UIA reads, worker restarts, tick errors, settings applied, a heartbeat every minute (what was in front, reads, timings). A missing heartbeat = a dead or stuck worker. |
| `core/sgt/spec_health.py` | Per portal per day: pages read, OCR share, matches per spec. Alerts when a usually-matching spec goes quiet (the portal reworded a page) or a portal goes blind (moved to canvas). |
| `core/sgt/digest.py` | Once a day (admin PC): PCs with blind/stalled minutes, rows without a client, OCR-only rows, unsaved rows, ITR returns still Submitted (Not Verified) after 7 days, PCs on an old build, PCs without phone alerts. Counts and device names only. |
| `core/vsdc/vsdc_alerts.py` | Phone alerts through ntfy; off until a topic is configured (`vsdc_alert.json` or `VSDC_ALERT_*`). `tools/vsdc_alert_test.py` sends a test. |

## Corpus, replay and repair

- **Corpus** (`core/sgt/corpus.py`, setting *Record pages for SGT testing*, on by default): the text
  lines of every page SGT resolved, local, 30 days, unchanged pages not rewritten. v2/v3 records
  add node dumps.
- **Replay** (`core/sgt/replay.py`, `tools/sgt_replay.py baseline | diff`): run recorded pages (or
  the fictional golden pages in `tests/sgt_golden/`) through a fresh engine and diff what it would
  write — before a spec change goes live.
- **Repair** (`core/sgt/repair.py`, `tools/sgt_repair_moved.py`): undoes the 2026-10-06 bug that
  moved finished GST rows to another period. Plans are built per PC from its SGT log and applied on
  the admin PC.

## Pages handed to other components

After SGT resolves a page it hands **frozen copies** to:

- the **SDIS recorder** (raw-view node tree, own UIA object, 1.5 s budget) — sera-distill.md;
- the **SCC-U host** — SCC outcome reading and SCK's failed-login watcher (login-assistance.md);
  attached when SCC detect is on or SCK is on;
- the **SGT-I host** — see below.

They can ask for *more* reads (bounded windows), never fewer, and cannot change what SGT captures.

## SGT-I — the intelligence half (built, unhooked)

`core/sgt_i/` learns each portal's structure without changing capture: page maps (zones, sections,
label→value pairs), an atlas of each portal's pages, a GPS of routes, page-kind and assertion
classifiers (NegEx-style), an evidence ledger, residues (values no spec claimed), checksum and shape
induction, UIA flash events, and a **miner** that drafts new field specs as proposals for the **SGT
lab** (Options → Tracker → SGT lab; Accept writes to the local override file). Privacy: salted
hashes and masked shapes only.

`main.py` currently passes `sgt_i=False` to the router: SGT-I is never attached, whatever
`sgt_i_mode` says. The SGT lab and `tools/sgt_atlas.py` still read whatever an earlier run left.

## The older engines (off by default)

Settings → Tracker → *Older engines*. A one-time roll-out (`sgt_live_rollout_done`) switched every
office PC to SGT live and these off.

| Engine | Setting | What it is |
|--------|---------|------------|
| **VSDC** | `vsdc_enabled` | URL "crosshairs" (12 ITR, 8 GST; `vsdc_crosshairs.py`) dispatch to OCR of the window (`vsdc_ocr.py`), regex extraction with optical self-repair (`vsdc_regex.py`), name parsing, session assembly (`vsdc_assembler.py`). |
| **VSDC-X** | `vsdc_x_enabled` | The same crosshairs reading exact text through UIA (`core/capture/uia_text.py`). |
| **VSDC247** | `vsdc247_enabled` | Crosshair-independent safety net: on any page of the two portals, a label-anchored ARN/ack in a confirmation (green box, modal) is captured; the frame is saved as evidence in Notes & Media. |
| **VSDC247-V** | `vsdc247_verify` (SGT Verifier) | OCR verifier of SGT on three GST pages (login username, GSTR-1 and GSTR-3B filing): keeps a ledger of ARNs OCR saw and reconciles it with SGT rows — matched / client differs / missed / SGT only. Log: `logs\gst_reconciliation.txt`, `vsdc247_verify.jsonl`. |

`core/vsdc/vsdc_router.py` (3,000+ lines) still hosts all of them plus SGT; `vsdc_worker.py` is the
QThread.
