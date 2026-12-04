# Sera Sync — Lean Sync — blueprint

**Status:** Phases 0, 1 and 3 built on branch `sync-lean` (2026-12-04; hub routing off by default); Phase 2: G0 approved, gatekeeper steps 1–2 built (steps 3–5 to do); Phase 4 awaits the P0 measurement. See §9a.
Written from a design conversation with the user the same day, on top of
[sync-low-resource-architecture.md](sync-low-resource-architecture.md) (the report, its review notes §6
and extra recommendations §7) and [sync-cpu-blueprint.md](sync-cpu-blueprint.md) (Parts A–E, built).
Every drawback raised in that conversation has its mitigation built into the part it belongs to; the
user approved all of them.

**In one line:** after Parts A–E, Sera Sync no longer talks when nothing changed, but it still does far
too much work *when* something changes, and still wakes up on timers while idle. Lean Sync makes the
cost follow the size of the change, not the size of the database.

---

## 0. Rules over everything

1. **Nothing users rely on today goes away.** The checklist in §9 is run before every phase ships.
2. **Each phase ships on its own** and leaves the office working if the next phase never comes.
3. **No sync protocol change until Phase 4.** Phases 0–3 talk `PROTO = 3` and mix freely with PCs
   that haven't updated. Phase 4 bumps to `PROTO = 4` and keeps speaking v3 to older PCs.
4. **Every new behaviour has an off switch** (an office setting or a constant), so a bad release is
   turned off, not rolled back.
5. **Measure, don't guess.** The Part E measuring script records a baseline before Phase 0 and a
   reading after each phase, on the same office PC (see §8).
6. **Backups before any data rewrite** (`sync_backup.backup_before_migration`).
7. **Tests:** the affected test files for each part, plus the multi-PC sync harness
   (`tests/sync_harness.py`). The full suite before each phase is merged.

---

## 1. The plan at a glance

| Phase | Part | What it does | Kind | Risk | Expected effect (estimate) |
|---|---|---|---|---|---|
| 0 | **L1** | Rebuild only the tracker rows a sync changed | Local | Low | Biggest cut in busy-hour CPU and RAM spikes |
| 0 | **L2** | Open windows patch only the changed rows | Local | Low | No full window reloads after a sync |
| 1 | **Q1** | Retire the legacy `SyncPeerService` (and the old live-sync path) | Local | Low–medium | Removes 5 s / 10 s threads and a second full rebuild |
| 1 | **Q2** | Beacons never open the database | Local | Low | No DB open every 10 s |
| 1 | **Q3** | Seal and refresh on events, not 5 s timers | Local | Low–medium | Idle CPU close to zero |
| 1 | **Q4** | Send by byte budget across streams | Local | Low | No 500 × N row RAM spikes |
| 1 | **Q5** | Cap the write log (WAL) size | Local | Very low | Disk only |
| 2 | **G** | One database gatekeeper: single writer, small shared read pool | Local | Medium | Flat RAM, no `database is locked` |
| 3 | **H** | Hub: PCs sync through the best PC, mesh as fallback | Beacon fields only | Medium | 30 links → 5 in a 6-PC office |
| 4 | **P** | Compress portal pages; sync summary first, page in background | `PROTO = 4` | High | `rawPayload.db` ~294 MB → ~30–60 MB (to be measured) |
| 4 | **K** | One clock entry per tracker row for captured columns (optional) | `PROTO = 4` | Medium | Smaller sync bookkeeping |
| 5 | **S** | Sync in a separate small background program (optional) | Local | High | ~30–40 MB for sync on 4 GB PCs |

Phase order is by risk, not by payoff: P saves more than H, but it is the only part that changes the
protocol and the stored data, so it goes last among the required parts.

### 1.1 Who builds what (for agents)

Before picking up a part, check its tier. If you are a smaller model and the part is Tier 3, stop
and say so; don't build it. Any other model: work out which tier you match, by Sonnet- or Opus-level
capability, and follow that tier.

| Tier | Who | Parts | Why |
|---|---|---|---|
| **1** | Sonnet | Baseline measurement (§8), Q5, Q2, Q4, L2, P0, P1, P8, H1 | Exact spec, small blast radius, easy to test |
| **2** | Sonnet builds, **Opus reviews** before merge | P2 (route every payload reader through the codec), Q1 (retire `SyncPeerService`) | Repetitive but wide: one missed reader, or one forgotten job of the old service (Join office, manual peers, beacon listener), breaks something silently |
| **3** | **Opus** | L1, Q3, G0 + G, H2/H3, P4–P7, K, S | Correctness depends on timing, several PCs at once, or data that must never be lost |

Notes for Tier 3:
- **L1:** the incremental rebuild must give exactly the full rebuild's result (neighbours, notes
  carried across a key change, no back-and-forth echo of the same change between PCs).
- **Q3:** a lost signal means a change that is never sent; it also involves signals between separate processes.
- **G:** threads and locking: deadlock, writer crash recovery, every write path.
- **H2/H3:** all PCs must agree on one hub; handover and a split network must be safe.
- **P4–P7:** rewrites stored data, mixes old and new versions, and must lose no page.
- **K:** rules for which edit wins between PCs; a mistake loses edits.

Suggested split inside a Tier 3 part: Opus writes the design and the tricky core; Sonnet may then do
the follow-up edits and tests, with Opus checking the result.

---

## 2. Phase 0 — Rebuild only what changed

### L1. Incremental tracker rebuild

**Today.** After any synced batch that touches `tracker_dump`, every PC runs
`refresh_after_sync()` ([core/ltt/monthly.py:602](../../core/ltt/monthly.py#L602)) →
`re_resolve_all_tracker_dumps()` ([sera_db/tracker_dump.py:1074](../../sera_db/tracker_dump.py#L1074)).
It loads **every** row with its `raw_payload_json`, parses each payload (and again inside the 15-minute
"nearby rows" loop), rebuilds every client container (`DELETE FROM client_raw_containers` then
re-inserts all), then rewrites the LTT sheet. The 5 s debounce only merges bursts.

**Change.**

1. **Stored facts, local table.** New table `tracker_dump_facts` in `rawPayload.db`:
   `gid` (PK), `candidates_json`, `device_name`, `portal`, `created_at`, `facts_version`.
   Registered **LOCAL** in [sync_schema.py](../../sync_schema.py) so it never syncs and needs no
   protocol change. Each PC derives it from its own `tracker_dump`.
2. **Filled at write time**: in `insert_tracker_dump`, `store_peer_tracker_dumps`, every place that
   edits `raw_payload_json` (`annotate_vsdc247`, `attach_arn_to_sgt_row`, `strip_sck_password`, …), and
   in sync apply for `tracker_dump` rows. One helper, `facts_for(row)`, used everywhere.
3. **Backfill** for existing rows: a background job at idle, 200 rows per chunk, lowest priority,
   resumable (it picks rows with no facts or an old `facts_version`).
4. **`FACTS_VERSION` constant.** Bump it whenever identity matching rules change; the backfill then
   refreshes old facts on its own.
5. **`re_resolve_tracker_dumps(changed_gids)`**, the incremental form:
   - **affected rows** = the changed rows
     + their **neighbours** (same portal and device, within 15 minutes; this keeps the nearby-row
       matching correct)
     + every row in the **containers** those rows were in before and are in after.
   - Rebuild **only those containers** (delete and re-insert per `identity_key`, not the whole
     table). Notes and screenshots are preserved per key, exactly as the full rebuild does.
   - Reads facts from `tracker_dump_facts`, never parses `raw_payload_json`.
6. **Client edits count too.** When a synced batch changes `clients` / `client_values` (a PAN or
   GSTIN edited), the affected rows are those whose candidates match the old or new identities, plus
   the rows in that client's container.
7. **The engine says what changed.** The `synced` event ([sync_engine.py](../../sync_engine.py)) grows
   from "tables touched" to "tables touched + row keys per table", collected in sync apply. Above
   2,000 keys in one event it sends "too many" instead, and the receiver falls back to the full rebuild.
8. **LTT / DRS exports** run only when an affected row changed status, ARN or period, and only for
   the months those rows belong to.
9. **Searches inside the JSON move to facts.** `link_unassigned_tracker_dumps` uses
   `UPPER(raw_payload_json) LIKE ?` ([tracker_dump.py:1052](../../sera_db/tracker_dump.py#L1052)); it and
   the other JSON-searching SQL (`json_extract` / `LIKE` in `sera_db/schema.py`, `sera_db/srpf.py`,
   `sera_db/tracker_dump.py`) read `tracker_dump_facts` instead. This is also step one of Phase 4.

**Drawbacks → mitigations.**

| Drawback | Mitigation |
|---|---|
| A change can affect rows beyond itself (nearby-row matching) | Neighbours + before/after containers are in the affected set (step 5) |
| Existing rows need facts filled once | Idle, chunked, resumable backfill (step 3); until a row has facts, the full rebuild still runs |
| Facts go stale if matching rules change | `FACTS_VERSION` (step 4) |
| A bug in the incremental path drifts from the truth | Admin's full rebuild at startup stays ([sera_db/maintenance.py](../../sera_db/maintenance.py)); a hidden test compares incremental vs full on the same data |
| Rebuild on receiving PCs writes `tracker_dump.client_id`, a synced column | Test: after one round of sync in a quiet office, no PC has new `_sync_changes` rows (no echo) |

**Off switch:** `LEAN_INCREMENTAL_REBUILD = True` in `core/ltt/monthly.py`; `False` = today's full rebuild.

**Tests:** incremental equals full rebuild on fixture data (random edits, neighbours, PAN edits,
notes carried across a key change); facts backfill resume; the "too many keys" fallback; no echo.

**Done when:** a synced filing on one PC makes the others process only a handful of rows, measured
by a log line `[ltt] rebuilt N rows in K containers`.

### L2. Patch only the changed rows in open windows

**Today.** `_refresh_synced_screens()` ([main.py:2656](../../main.py#L2656)) fully reloads dashboard,
search, admin and tracker windows; hidden windows already wait until shown.

**Change.** Pass L1's row keys through. Visible windows update, insert or remove only those rows
(tracker window) or those clients (dashboard, search).

| Drawback | Mitigation |
|---|---|
| A missed update leaves a window showing old data | Full reload whenever a window is opened, on the Refresh button, and whenever the event says "too many" or has no keys |

**Off switch:** `LEAN_PATCH_WINDOWS`. **Tests:** window model gets the right inserts/updates/removals
for a key list; fallback triggers.

---

## 3. Phase 1 — Stop the idle and leftover work

### Q1. Retire `SyncPeerService` (includes the old live-sync path)

`SyncPeerService` ([sync_peer.py](../../sync_peer.py), started at [main.py:439](../../main.py#L439))
still runs 5 threads. Before it can go, each job it still does moves somewhere else:

| Job it does today | Moves to |
|---|---|
| UDP listener on the beacon port; v3 beacons reach `DiscoveryService` through `on_v3_beacon` (discovery runs with `listen=False`) | `DiscoveryService` listens itself (`listen=True`) |
| `fetch_snapshot` for first-run **Join office** (P0-6), and the join-approval callback | The permanent port 49159 dispatcher in [sync_office.py](../../sync_office.py) (`dispatch_session`), next to `snapshot` / `shadow_snapshot` |
| **Manual peer IPs** (office setting `sync_manual_peers`) | `DiscoveryService.manual_destinations`, loaded at start and reloaded when the setting changes |
| `on_sync_received` / `on_live_sync_received` → `_handle_live_sync_received_main_thread` ([main.py:3178](../../main.py#L3178)), which runs a **second** full rebuild | Deleted. The v3 engine's `synced` event (L1) covers it. Same removal in `SUDR/main.py` |
| 5 s legacy beacon sender, 10 s manual-peer sender, 5 s reaper | Deleted |

| Drawback | Mitigation |
|---|---|
| Join office or manual peers silently break | Both are on the §9 checklist and get harness tests before the service is removed |
| An old-version PC still sends legacy pushes | It still speaks v3 sessions, so its changes still arrive; only the duplicate legacy push is ignored |

### Q2. Beacons never open the database

`DiscoveryService.send_beacons_now()` opens a fresh SQLCipher connection to read `_local_addresses`
every 10 s and on every early beacon. Keep the addresses in memory, loaded once at start, written
through to the DB only when a session succeeds or gossip adds an address.

The beacon interval **stays 10 s**: without the DB open a beacon costs almost nothing, and Part B's
"latest beacon under 30 s old" rule depends on it. So new PCs are noticed as fast as today.

### Q3. Seal and refresh on events, not timers

Today `SealTimer` ([sync_capture.py:782](../../sync_capture.py#L782), `SEAL_TIMER_SECONDS = 5.0`) opens
both DBs every 5 s, and the engine re-reads its fingerprint every 5 s
(`FINGERPRINT_REFRESH_SECONDS`, [sync_engine.py:132](../../sync_engine.py#L132)).

1. **Same process:** after a write commits, `SeraDatabase` signals "sealing needed". Seal runs
   (debounced 1 s), then updates the fingerprint in memory and sends an early beacon (already exists).
2. **Capture worker (separate process):** after it writes, it sends a one-byte loopback UDP ping to
   the main app, which triggers the same seal.
3. **Safety check every 60 s** instead of every 5 s: `PRAGMA data_version` on a kept-open connection.
   It reads no pages, so it is nearly free, and it catches any write whose signal was lost.
4. **Safety-net session** (`SAFETY_NET_SECONDS`, [sync_engine.py:134](../../sync_engine.py#L134)) from
   300 s to 1,800 s, only after 1–3 have run a week in the office without a missed change.

| Drawback | Mitigation |
|---|---|
| A lost signal leaves a change unsent | The 60 s `data_version` check (step 3); worst case 60 s, not 30 min |
| A write path that forgets to signal | Same 60 s check; a test lists every writer and checks it signals |

**Off switch:** `LEAN_EVENT_SEAL = False` restores the 5 s timers.

### Q4. Send by byte budget

`_SendCursor` ([sync_engine.py:238](../../sync_engine.py#L238)) buffers up to 500 rows *per stream* as
Python dicts before `MAX_BATCH_BYTES` is checked. Replace with one budget across all streams
(256 KB of row data per frame), still in HLC order. Local change only; frames stay v3.

### Q5. Cap the write log

Today the WAL is only emptied at startup (`optimize_storage()`,
[sera_db/maintenance.py:312](../../sera_db/maintenance.py#L312)). Add
`PRAGMA journal_size_limit = 8388608` (8 MB) wherever a connection sets `journal_mode = WAL`
(`database.py`, `sync_capture.py`, sync apply). Startup truncation stays.

**Phase 1 tests:** sync harness with the legacy service gone: join a new PC, manual-peer-only PC,
capture-worker write reaches other PCs, lost-signal recovery within 60 s, idle office makes 0 DB
opens in 5 minutes (counted by a debug counter).

---

## 4. Phase 2 — G: One database gatekeeper

**G0 — design note first.** Before code, a short note in this folder settles the questions below and
lists every writer. Phase 2 starts only after the user approves it.

**Design.**

1. **One writer per database** (`master.db`, `rawPayload.db`): a thread that owns one long-lived
   connection. All writes in the main app go through `db.write(fn)`.
2. **Callers wait for their own write.** `db.write` blocks until the job commits and returns its
   result, or raises the original error (constraint violation, disk full) in the caller's thread.
   So code that writes and then reads sees its own data, as today.
3. **No deadlock on nesting.** A `db.write` called from inside a write job runs inline.
4. **Big jobs are chunked** (imports, full rebuild, dedup, compaction, backfill) into steps of about
   200 ms, so a UI save waits at most one step.
5. **A supervisor** restarts the writer and its connection if the thread dies, fails the in-flight
   job with an error, and shows the problem in the sync status pill.
6. **Readers:** 2 kept-open connections per database, `cache_size = -2000` (2 MB each), checked out
   per call. WAL lets them read while the writer writes.
7. **Other processes** (capture worker, SUDR) keep their own connection and `busy_timeout`; the
   gatekeeper removes lock fights inside the main app, not between processes.
8. **Remove `PRAGMA mmap_size`** after confirming on a real keyed connection that SQLCipher ignores it.

**Rollout inside the phase:** route seal and sync apply first, then `SeraDatabase` writes one module
at a time. Each step is mergeable.

| Drawback | Mitigation |
|---|---|
| A slow write blocks others | Chunking (step 4) |
| Writer thread crash stops all saving | Supervisor (step 5) |
| Read-after-write lag | Callers block until commit (step 2) |
| Hidden write paths bypass the queue | G0 lists every writer; a test fails if a connection outside the gatekeeper writes in the main app |

**Off switch:** `LEAN_GATEKEEPER = False` sends writes straight to fresh connections, as today.

---

## 5. Phase 3 — H: Hub chosen by strength and screen time

### H1. Hub score

Each PC computes its own score (0–100) every 10 minutes (when screen time publishes) and when power
or tier changes, and puts it in its beacon.

| Part | Weight | Source |
|---|---|---|
| Hardware strength | 40% | Tier, cores, RAM ([core/resource_governor.py](../../core/resource_governor.py)) |
| Expected time on today | 40% | Screen-time history: average hours Sera is open on this weekday over the last 4 weeks ([core/screentime.py](../../core/screentime.py), `screentime:<device id>`) |
| Condition now | 20% | Free RAM, CPU load, on mains or battery, how long Sera has been running this session |

Hard rules: a **low-tier** PC scores 0 unless it is the only PC online; a laptop **on battery**
scores at most 10. A PC whose Resource Governor reports pressure (memory near its limit, CPU ceiling
hit) lowers its own score.

### H2. Election

1. **Everyone picks the highest score heard in beacons from the last 30 s**, ties to the lowest
   `device_id`. Scores travel in beacons, so all PCs decide from the same numbers.
2. **Stickiness:** the current hub keeps the role until it is unheard for 60 s, or another PC scores
   at least 25% more for 10 minutes. A handover happens only between sessions, never in the middle.
3. **Admin and hub are separate.** The Admin keeps signing; the hub only carries traffic.

Beacon additions (old PCs ignore unknown fields): `hs` (score), `hub` (the hub this PC follows),
`tier`.

### H3. Behaviour

- **Spokes** sync only with the hub. The hub syncs with every spoke and forwards changes from every
  origin (v3 already sends changes of all streams it holds).
- **Fallback:** a spoke that can't reach the hub for 60 s syncs directly with any PC it can reach,
  until it can reach a hub again.
- **Split network:** if a PC hears two hubs, the hubs sync with each other and the lower score steps
  down, so the halves merge.
- **During a handover** spokes keep syncing with the old hub or any reachable PC; nothing is lost,
  because each PC keeps its changes until every member has acked them (compaction floor).
- **Old-version PCs** (no `hs` in beacon) are treated as mesh peers: the hub syncs with them directly.

| Drawback | Mitigation |
|---|---|
| One extra hop (a second or two) | Accepted; the hub forwards right after applying |
| The hub works harder | Chosen by strength; steps down under pressure (H1) |
| Harder to test | Harness cases: election agreement, handover, hub killed mid-session, partition and heal, old-version PC, laptop on battery |

**Off switch:** office setting `sync_topology = mesh | hub` (default `hub` after testing).

---

## 6. Phase 4 — `PROTO = 4`: compressed pages and split sync

### P. Compress and split portal pages

1. **P0 Measure first.** Compress a few thousand real `tracker_dump` payloads with `zlib` level 6 and
   `zstd` (with and without a dictionary). Use `zlib` (built in) unless `zstd` is at least 30% smaller.
2. **P1 One codec.** `sera_db/payload_codec.py`: `encode(text) -> bytes` with a format marker
   (`SZ1` + compressed bytes), `decode(value) -> str` that accepts both plain JSON text and `SZ1`. Both
   formats live side by side for as long as needed.
3. **P2 Every reader through the codec:** tracker window, DRS, LTT, ARN fixer, VSDC reconciler, SUDR,
   `sync_rejoin`, tools, and SGT / SDIS too (inactive now, but they must not break if switched back on).
   A test fails if code reads `raw_payload_json` without the codec.
4. **P3 JSON-searching SQL** is already on `tracker_dump_facts` (L1 step 9).
5. **P4 Gradual conversion.** Once every member runs a v4 build: backup first, new rows are written
   compressed, old rows are repacked at idle in chunks or when touched. `VACUUM` at a quiet startup
   once most rows are repacked, only if free disk is at least twice the database size.
6. **P5 Split sync (v4 only).** A `tracker_dump` change carries the summary columns + `payload_hash` +
   length, not the page. Pages move as separate chunked blob frames (256 KB), **sent automatically in
   the background right after the summary**, from any PC that has the page (normally the hub).
   - The page is not copied into `_sync_changes`; it is read from `tracker_dump` when sent.
   - **No page is lost:** the origin keeps offering the page until every member reports having it;
     a change's compaction waits for that too.
   - An edited page (`strip_sck_password`, `annotate_vsdc247`, …) gets a new hash and travels again;
     the old one is dropped.
7. **P6 Mixed office.** To a v3 peer, a v4 PC sends the full row in the old shape (decoded text), so
   v3 PCs keep working. The v3 path is removed 30 days after the last v3 member is gone.
8. **P7 UI.** Opening a capture whose page hasn't arrived shows "Loading page…" and fetches it at once.
9. **P8 Inspection tool.** `tools/payload_inspect.py` decodes a row for debugging.
10. **Wire compression** of change frames, negotiated in HELLO, comes with the same bump.

| Drawback | Mitigation |
|---|---|
| Every reader must unpack | One codec, enforced by a test (P1–P2) |
| JSON SQL breaks | Moved to facts in Phase 0 (P3) |
| One-time conversion risk | Backup, gradual, resumable, both formats readable (P4) |
| Old-version PCs | They get the old format until they update (P6) |
| Page arrives after its summary | Background send right away; "Loading page…" (P5, P7) |
| A page lost if its PC dies early | Offered until every member has it (P5) |
| Hard to inspect by hand | `payload_inspect.py` (P8) |
| New dependency | `zlib` unless measurement says otherwise (P0) |

### K. One clock entry per tracker row (optional)

`_sync_clock` keeps one row per column. For `tracker_dump`, keep **one clock for the captured columns
together** and **per-column clocks for the columns that change after capture** (`client_id`,
`unassigned_identity`, and any column G0's writer list shows is updated later). So two PCs updating
different later-changed columns never lose an edit. Build only if `_sync_clock` measures large after
Phase 0–3; otherwise skip.

---

## 7. Phase 5 — S: Separate sync program (optional)

Decision gate: after Phases 0–4, measure a low-tier (4 GB) PC in the tray. Build S only if Sera still
holds more than ~150 MB there, or the UI still stutters during sync.

Outline: a Qt-free `sera_sync_agent` process owns the gatekeeper, engine, discovery and transport;
the UI talks to it over a local named pipe. The UI restarts it if it dies, it is adopted into the
Resource Governor's job object, and it is signed and packaged with the main build so antivirus sees
a known file. A design note precedes any code.

---

## 8. Measuring

| When | What |
|---|---|
| Before Phase 0 | Part E script on one office PC: 10 min idle, 10 min busy capture. CPU, RAM, disk reads, DB opens |
| After each phase | Same script, same PC, same scenario |
| Phase 4 P0 | Compression ratio and speed on real payloads |

Expected (estimates, to be replaced by readings):

| Situation | Today | After Phase 0–1 | After Phase 0–4 |
|---|---|---|---|
| Quiet office | Wake-ups every 5–10 s with DB opens | Close to 0% CPU | Close to 0% CPU |
| Busy filing hours (sync's share) | Full rebuild per filing on every PC | ~70–80% less | ~80–90% less |
| RAM during sync | Spikes of hundreds of MB | Spikes mostly gone | Flat |
| `rawPayload.db` on disk | ~294 MB + change-log copies | Same | ~30–60 MB |
| Network links, 6 PCs | 30 | 30 | 5 (more only in fallback) |

---

## 9. What must keep working (checked before every phase ships)

- Add and edit clients and filings on any PC; seen on all PCs
- Captures from every PC, including the capture worker
- Admin approvals and signed changes
- **Join office / Add workstation** (first-run snapshot)
- **Manual peer IPs** for PCs where broadcast is blocked
- A laptop returning after weeks: catch-up and snapshot
- Conflicts list
- Daily and pre-migration backups
- Compaction of the change log
- Screen time office view
- Sync status pill
- SUDR app
- Encryption between PCs and at rest

---

## 9a. Progress (as built)

Built by a Sonnet agent on branch `sync-lean`, 2026-12-04 (Tier 1 parts only; each has its own tests):

| Part | State | Notes |
|---|---|---|
| Baseline (§8) | Quiet baseline taken on the dev PC (`lean-baseline-quiet`: CPU avg 2.4%, 2.1 MB/min disk reads, 10 min). Disturbed by test runs; **busy baseline and the office-PC reading still to do by hand.** | `tools/sync_cpu_measure.bat` |
| Q5 | Built | `journal_size_limit = 8 MB` on the master, raw and sealer connections |
| Q2 | Built | Address-book IPs cached in `DiscoveryService`, reloaded only when the address book changed (generation counter in `sync_discovery.py`) |
| Q4 | Built | `MAX_BATCH_BYTES` 256 KB; each refill reads its share of the budget (`MIN_REFILL_BYTES` 16 KB) |
| H1 | Built | `sync_hub_score.py`; beacon fields `hs` and `tier`; wired in `main.py`. No election yet (H2, Opus) |
| P1 | Built | `sera_db/payload_codec.py`. Nothing writes the packed form yet (P4) |
| P0 | Tool built, **not run** | `tools/payload_compression_probe.py` needs the real database; run it on the Admin PC with Sera closed |
| P8 | Built | `tools/payload_inspect.py` |

Built by Opus on the same branch, 2026-12-04 (Tier 2 and Tier 3):

| Part | State | Notes |
|---|---|---|
| L1 | Built | `sera_db/tracker_facts.py`. Facts are kept fresh by **triggers on tracker_dump** (`lean_facts_ai/au/ad`), not by each write path, so every writer in every process counts. `re_resolve_tracker_dumps()` refolds stale rows + nearby rows + every row of their before/after containers in one write transaction; client edits are found by comparing a stored identity map (`tracker_identity_map`). Rows without facts, an old `FACTS_VERSION`, or more than 2,000 rows hand over to the full rebuild, which now also refills facts (so no separate backfill job is needed: the first sync after the update runs one full rebuild). Equality with the full rebuild tested on 24 random scenarios + edge cases. Step 7 (row keys in the `synced` event) was not needed: the stale flags already say what changed, including local edits. Step 9 is covered by P2/P3 below instead. Off: `core/ltt/monthly.LEAN_INCREMENTAL_REBUILD` |
| L2 | Built (tracker window) | `TrackerDumpWindow.patch_rows`; dashboard / search still reload (they read master.db, not the containers). Off: `SeraApp.LEAN_PATCH_WINDOWS` |
| Q3 | Built, with one change | `sync_capture.DataVersionWatcher`: `PRAGMA data_version` on kept-open connections every 5 s, seals only a DB another connection left pending rows in. No DB opens and no key setup while idle, and other processes' writes are still sealed within 5 s, so the loopback ping (step 2) was not needed. Engine fingerprint: on events + 60 s safety. `SAFETY_NET_SECONDS` stays 300 until a week in the office (step 4). Off: `sync_capture.LEAN_EVENT_SEAL`, `sync_engine.LEAN_EVENT_FINGERPRINT` |
| Q1 | Built for office-mode PCs | `sync_status.SyncStatusHub` replaces `SyncPeerService` (activity log, network warning, devices list from v3 beacons, manual peers into `DiscoveryService.manual_destinations`, reloaded when `app_settings` syncs); discovery listens itself. First-run Join office never used the legacy service (it uses `sync_pairing`), and the legacy `fetch_snapshot` refuses office-mode PCs anyway. A legacy-key PC keeps the old service (it has no v3). The devices table now shows "—" for the client/dump counts (v3 beacons do not carry them). `SUDR/main.py` (a frozen old copy the app does not import, docv2/development.md) only lost its second full rebuild after a live sync, as this section says; its own `SyncPeerService` stays, since it is that copy's only sync. Off: `SeraApp.LEAN_RETIRE_PEER_SERVICE` |
| H2/H3 | Built, **off by default** | `sync_hub.py`. Election + stickiness + "the lower of two announced hubs steps down" (needed: a PC that starts before hearing anyone would otherwise keep itself as hub). Spokes dial/poke the hub (+ older builds, + another hub); fallback to mesh after 60 s of hub failure; the hub pokes everyone after receiving. Beacon field `hub`. Office setting `sync_topology` defaults to `mesh` until tried on the office network; switched in the Sera Sync panel (Sync status tab, "Sync routing": stored office-wide, applied at once through `HubPolicy.reload()`, other PCs reload it when `app_settings` syncs in). The six harness cases (election agreement, handover, hub killed, partition and heal, older build, laptop on battery) run on real engines in `tests/test_lean_h3_hub_harness.py` |
| P2 / P3 | Built | `sera_payload()` SQL function (the codec) on every rawPayload.db connection; every SQL read of `raw_payload_json` (SELECT, LIKE, json_extract) uses it, enforced by `tests/test_lean_p2_codec_readers.py`, which also packs every row and compares the readers |
| G0 | Approved 2026-12-04 | [sync-lean-g0-gatekeeper-design.md](sync-lean-g0-gatekeeper-design.md); answers: design as written, the full rebuild is chunked (a reader may briefly see half-rebuilt containers), steps 1–2 together |
| G steps 1–2 | Built | `sera_db/gatekeeper.py`: one writer thread per database with supervisor; sealing (after-commit seal queued, 0.25 s wait as before) and sync apply run on it. Details in the G0 note §6. Off: `database.LEAN_GATEKEEPER` |

Not built, and why:

| Part | Gate |
|---|---|
| G steps 3–5 | Approved, not built yet: `sera_db` mixins onto `db.write` + read pool (one module at a time), the guard test, measurements |
| P4–P7 + wire compression (`PROTO = 4`) | P0 has not been run on the real database (needs the Admin PC with Sera closed); P4 needs every member on a v4 build; P5/P6 change the protocol and need multi-PC testing. P1–P3 (codec, readers) are ready for it |
| K | Optional: only if `_sync_clock` measures large after Phases 0–3 |
| S | Optional: decision gate after Phases 0–4 measurements on a 4 GB PC |
| Measurements | Busy baseline and the after-phase readings on the office PC (§8) are still to be taken by hand |

---

## 10. Order of work

1. Baseline measurement (§8).
2. Phase 0: L1, then L2.
3. Phase 1: Q2, Q5, Q4, then Q3, then Q1 (Q1 last because it depends on discovery listening and the
   49159 dispatcher being ready).
4. G0 design note → user approval → Phase 2.
5. Phase 3: H.
6. Phase 4: P0 measurement → P1–P4 (local) → P5–P8 with `PROTO = 4` → K if measured worthwhile.
7. Phase 5 decision gate.
