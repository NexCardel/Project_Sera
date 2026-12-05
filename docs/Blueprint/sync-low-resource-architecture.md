# Sera Sync — Low-Resource Architecture Report

**Date:** 2026-12-04  
**Context:** Follow-up to the [2026-11-30 CPU investigation](../../docs/sync-cpu-investigation-2026-11-30.md) and [Sync CPU Blueprint (Parts A–E)](sync-cpu-blueprint.md).  
**Goal:** Explain *why* Sera Sync still burns unnecessary CPU and RAM even after Parts A–E and the Resource Governor, and lay out a concrete architecture that costs less by design—explained simply first, then mapped to exact files.

---

## 1. The 60-Second "Explain Like I'm an Idiot" Summary

Imagine 5 people working in an office. Every person has **two locked filing cabinets** on their desk:
- A small notebook (**`master.db`**, ~30 MB): client names, PANs, passwords, settings.
- A giant warehouse box (**`rawPayload.db`**, ~294 MB): huge raw snapshots of tax portal pages (`tracker_dump`).

### How Sera Sync works right now
1. **Everyone keeps unlocking the cabinets over and over.**  
   Even when nobody is working, different timers inside Sera unlock the filing cabinet, peek inside, lock it back, and throw away their notes—every 5 seconds, every 10 seconds, and on almost every single database query. Unlocking an encrypted SQLCipher database and reading pages costs **CPU** (AES decryption) and **RAM** (every open connection builds its own memory cache).
2. **Everyone gossips with everyone else (Mesh).**  
   If PC A adds one client, PC A shouts to B, C, D, and E. Then B, C, D, and E connect to each other anyway to double-check. Even when the office is dead silent, every PC wakes up every 5 s to check a fingerprint and forces a full encrypted TLS check-in with every other PC every 5 minutes.
3. **Every giant portal snapshot is stored twice and shipped raw.**  
   When one PC captures a big portal JSON page, it saves it in `tracker_dump` *and* makes a second full copy inside `_sync_changes` (plus per-column hash rows in `_sync_clock`). Then it loads hundreds of these giant JSON strings into Python memory, encodes them to JSON twice, and sends them uncompressed over the network.
4. **Everything happens inside the UI app.**  
   The heavy database decryption, JSON shuffling, and network sync run inside the same Python process as the desktop UI (`Amas_Sera.exe`). When sync allocates temporary objects, Python's memory swells up—so Sera has to play tricks (`gc.freeze()` and Windows `K32EmptyWorkingSet`) just to keep RAM down while minimized.

### How the recommended architecture fixes it
1. **One Gatekeeper for the Cabinets (Single Writer + Shared Read Pool):**  
   Instead of 6 different threads/timers opening their own encrypted connections, **one** component owns a single persistent writer queue and 1–2 small read connections. No more lock collisions, no more cold decryption, no more duplicate caches in RAM.
2. **One Receptionist / Hub (Dynamic Star Topology):**  
   Instead of everyone syncing with everyone ($N \times N$), PCs sync with **one Hub** (the Admin PC when online; if Admin is offline, the online PC with the lowest `device_id` steps in automatically). Traffic and active sessions drop from $O(N^2)$ to $O(N)$.
3. **Ship the Index Card Now, Compress and Lazy-Load the Heavy Box (`rawPayload.db`):**  
   Sync the tiny client/filing summary (~200 bytes) immediately so all screens, LTT, and DRS are instant. Compress the huge `raw_payload_json` blobs with `zlib`/`zstd` (5×–10× smaller!) and sync them slowly in the background—without duplicating them inside `_sync_changes`.
4. **Stop Checking the Clock Every 5 Seconds (Event-Driven + Clean Discovery):**  
   Remove the leftover legacy 5 s discovery service (`SyncPeerService` loops), stop opening `master.db` every 10 s inside beacons, and only run sealing/sync when an actual write happens.

---

## 2. What Still Costs CPU & RAM Today (Verified in Code)

Parts A–E fixed the worst bugs (the `tracker_dump` full-table scan every 5 s, re-sending batches on lock errors, scanning `_sync_changes` for every peer, and connecting when idle). What remains is **architectural overhead**:

| Area | What the code still does today | Where | Resource hit |
|---|---|---|---|
| **Duplicate discovery loops** | `SyncPeerService` still runs 5 threads (5 s beacon sender, 10 s manual-peer sender, 5 s reaper, UDP listener, TCP `fetch_snapshot` server) alongside `DiscoveryService` (10 s sender + early beacons). | [sera_sync/peer.py](../../sync_peer.py#L487-L925) | Wakes CPU every 5 s & 10 s; runs adapter enumeration (`ifaddr`) repeatedly |
| **DB open on every beacon** | `DiscoveryService.send_beacons_now()` opens a **fresh SQLCipher connection** to `master.db`, queries `_local_addresses`, and closes it—every 10 s and on every early beacon. | [sera_sync/discovery.py](../../sync_discovery.py#L1188-L1202) | Repeated AES key setup + cold DB reads |
| **Fresh connection per query / seal / apply** | `SeraDatabase._connect()` / `_connect_raw()` open a new connection per query (`cache_size = -8000` / `-4000`, `mmap_size = 32 MB`). `SealTimer` opens both DBs every `5.0 s`. `apply_batch()` opens 1–2 fresh connections per batch. | [database.py](../../database.py#L131-L250), [sera_sync/capture.py](../../sync_capture.py#L544-L799), [sera_sync/apply.py](../../sync_apply.py#L1189-L1197) | **High RAM** (each open SQLCipher connection holds its own decrypted page cache) + **CPU** (cold-cache decryption + lock retries) |
| **5 s polling in `SyncEngine`** | Scheduler wakes every `FINGERPRINT_REFRESH_SECONDS = 5.0` to query `PRAGMA data_version` and forces full TLS sessions every `SAFETY_NET_SECONDS = 300.0` with all peers. | [sera_sync/engine.py](../../sync_engine.py#L132-L134), [sera_sync/engine.py](../../sync_engine.py#L1821-L1868) | Periodic wakeups & TLS sessions even in an idle office |
| **Raw JSON duplication & batch RAM spikes** | `rawPayload.db` (~294 MB) goes through the same EAV column-diff + `_sync_clock` + `_sync_changes.data` pipeline as `master.db`, duplicating large JSON blobs. `_SendCursor` buffers up to `500` rows *per lagging stream* as Python dicts before checking `MAX_BATCH_BYTES = 1 MB`. | [sera_sync/engine.py](../../sync_engine.py#L1250-L1287), [sera_sync/capture.py](../../sync_capture.py#L711-L728) | **2× disk bloat**, heavy SQLCipher page decryption, and Python heap spikes |
| **All-in-one GUI process** | Sync, capture, and PySide6 share one Python process/GIL, requiring `gc.freeze()`, `K32EmptyWorkingSet()` trims (`40 MB` / `120 MB` ceilings), and Windows Job Object CPU caps (`50%` on low/mid PCs). | [core/memlog.py](../../core/memlog.py#L78-L163), [core/resource_governor.py](../../core/resource_governor.py#L53-L56) | UI/sync memory & GIL interference; working-set thrashing |

---

## 3. Recommended Architecture (Concrete & Intuitive)

The goal is simple: **make the cheap path the default path**, so idle sync uses **~0% CPU** and **predictable, flat RAM**.

```mermaid
flowchart LR
    subgraph App["Main App (PySide6 UI + Capture)"]
        UI["Screens / LTT / DRS"]
        Cap["Capture Outbox"]
    end

    subgraph Gate["1. Single DB & Sync Gateway"]
        WQ["Serialized Writer Queue<br/>(UI + Sealer + Sync Apply)"]
        RP["1-2 Persistent Read Connections<br/>(fixed 2 MB SQLCipher cache)"]
        Hot["Hot Delta Engine<br/>(master.db + tracker metadata)"]
        Cold["Cold Blob Engine<br/>(compressed rawPayload blobs)"]
    end

    subgraph Net["2. Dynamic Star Topology (LAN)"]
        Hub["Elected Hub<br/>(Admin PC if online, else lowest device_id)"]
        Spokes["Other Office PCs<br/>(sync with Hub only)"]
    end

    UI --> WQ
    Cap --> WQ
    UI --> RP
    WQ --> Hot
    WQ --> Cold
    Hot <--> Hub
    Cold <--> Hub
    Hub <--> Spokes
```

### Pillar 1 — Single DB Gatekeeper (One Writer Queue + Shared Read Pool)
Think of SQLCipher like a locked safe. Right now, 6 people keep their own keys and open/close the safe constantly, bumping into each other and forgetting what they read 2 seconds ago.

- **How it works:**
  - **1 persistent writer connection** per DB (`master.db`, `rawPayload.db`) owned by a single sequential writer thread/queue. Every write—UI edits, capture saves, `seal()`, and `apply_batch()`—submits a tiny job to that queue.
  - **1–2 persistent read connections** with a small, fixed page cache (`PRAGMA cache_size = -2000`, i.e., 2 MB each instead of transient 8 MB + 32 MB mmap).
- **Why it intuitively saves CPU & RAM:**
  - **RAM stays flat:** SQLCipher's decrypted page cache lives in 2–3 long-lived connections (~6–10 MB total) instead of multiplying across every thread and transient query.
  - **Zero `database is locked` errors:** Writers never collide, so `LOCK_RETRIES`, transaction rollbacks, and resend loops disappear completely.
  - **Zero key-setup churn:** `PRAGMA key` runs once at startup, not thousands of times a day.

### Pillar 2 — Dynamic Star Topology (Admin-First Hub)
Think of a notice board in the office vs everyone whispering to everyone else.

- **How it works:**
  - Keep existing device certs, Ed25519 admin signatures, and mTLS ([sera_sync/transport.py](../../sync_transport.py)).
  - **Rule:** When the **Admin PC** is online (seen in recent beacons), **every non-admin PC syncs only with the Admin PC**. The Admin PC receives changes and forwards them to the other spokes.
  - **No single point of failure:** If the Admin PC is off or unreachable for >60 seconds, all online PCs deterministically pick the online member with the **lowest `device_id`** (the exact rule [sera_sync/engine.py](../../sync_engine.py#L859) already uses for tie-breaking) as temporary Hub until Admin returns.
- **Why it intuitively saves CPU & RAM:**
  - A 6-PC office drops from **30 peer links** ($N \times (N-1)$) to **5 links** ($N-1$).
  - Concurrent TLS sessions, duplicate `already_here` batches, and competing apply bursts vanish.

### Pillar 3 — Split "Hot State" from "Cold Heavy Blobs" (`rawPayload.db`)
Right now, `rawPayload.db` (~294 MB) is ~10× bigger than `master.db` (~30 MB), yet Sera Sync pushes those huge JSON strings through the same per-column LWW diffing, `_sync_clock`, and `_sync_changes` duplication as tiny client fields.

- **How it works:**
  1. **Keep `master.db` + `tracker_dump` metadata in the fast delta lane:**  
     Metadata (PAN, form, AY, period, status, ARN, `payload_hash`) is only ~200 bytes per row. Every PC gets filing updates and updates LTT/DRS/UI almost instantly.
  2. **Compress `raw_payload_json` once (`zlib` / `zstd`):**  
     Tax portal JSON compresses **5×–10×** (294 MB → ~30–60 MB). Compressing before writing means SQLCipher has 5×–10× fewer database pages to AES-encrypt, read from disk, and hold in RAM.
  3. **Stop duplicating blobs in `_sync_changes`:**  
     Since captured snapshots are immutable per `(gid)` / `payload_hash`, store only the small reference `(gid, payload_hash, compressed_bytes_len)` in the change log and fetch the compressed blob directly by `gid`/`payload_hash` (in background 128–256 KB chunks, or on-demand when someone actually opens that capture).
- **Why it intuitively saves CPU & RAM:**
  - Cuts disk reads and SQLCipher decryption by **~80%** during catch-up or busy capture hours.
  - Stops `_sync_changes` from bloating when a laptop is offline for weeks (`STALE_MEMBER_DAYS = 60`).

### Pillar 4 — Purely Event-Driven Wakeups & Unified Discovery
Think of a doorbell instead of walking to the front door every 5 seconds to see if anyone is there.

- **How it works:**
  1. **Retire `SyncPeerService` completely:** Move `fetch_snapshot` onto port `49159` alongside `snapshot` / `shadow_snapshot` in [sera_sync/office.py](../../sync_office.py#L148-L170), and delete the 5 s legacy beacon sender, 10 s manual-peer sender, and 5 s reaper threads in [sera_sync/peer.py](../../sync_peer.py).
  2. **Zero DB access from beacons:** Keep `_local_addresses` cached in memory and update it only when a session succeeds or gossip adds a new IP. `DiscoveryService.send_beacons_now()` never touches SQLCipher.
  3. **Kill 5 s polling (`SealTimer` + `refresh_fingerprint`):**
     - Same-process writes trigger `seal()` + in-memory `vh` update immediately after commit.
     - External processes (`capture_worker`) signal a lightweight OS named event / local UDP loopback ping when they actually write a row, replacing the blind 5 s `SealTimer` poll.
     - In a quiet office, sync threads stay asleep (`0` DB queries, `0` wakeups) except for a slow 15–30 s lightweight UDP heartbeat and a 30–60 min safety-net check.
  4. **Stream batches by byte budget + compress wire frames:**  
     Replace `_SendCursor`'s `500 rows × N streams` pre-fetch with a strict global byte budget (e.g., 256 KB compressed per frame) and `zlib`-compress `changes` payloads on the wire.

### Optional Pillar 5 — Headless DB/Sync Sidecar Process (Best for 4 GB RAM PCs)
Even if sync is idle, keeping PySide6, Qt widgets, and sync in one Python process makes Windows working-set management harder (hence `freeze_heap()` in [core/memlog.py](../../core/memlog.py#L86)).
- Moving **Pillar 1–4** into a tiny headless background process (`sera_sync_agent`, no Qt/Playwright/numpy imports) keeps the entire database + sync engine under **~30–40 MB RAM** permanently, while the Qt UI connects to it over a local named pipe and can unload/sleep cleanly when minimized to the tray.

---

## 4. Before vs. After at a Glance

| Metric / Behavior | Current (after Parts A–E) | Recommended Architecture |
|---|---|---|
| **Idle wakeups** | 5 s `SealTimer` + 5 s `SyncPeerService` + 5 s `refresh_fingerprint` + 10 s `DiscoveryService` (with DB open!) | 1 lightweight UDP heartbeat (no DB open); **0 DB queries when idle** |
| **SQLCipher connections** | Opened/closed per query, per seal, per beacon, per apply + per sync thread | **1 writer + 1–2 persistent small-cache readers** |
| **Peer topology** | $O(N^2)$ full mesh + 5 min forced safety-net sessions | **$O(N)$ Dynamic Star** (Admin hub + deterministic fallback) |
| **`rawPayload.db` sync** | Uncompressed JSON duplicated in `_sync_changes` + `_sync_clock` | **Compressed blobs** + metadata-first sync (no `_sync_changes` copy) |
| **Batch RAM spike** | Up to `500` rows × active streams as Python dicts | Bounded streaming (`256 KB` compressed chunks) |
| **Write lock contention** | `BEGIN IMMEDIATE` races → `LOCK_RETRIES` sleeps | **Zero** (single serialized writer queue) |

---

## 5. Practical Phased Rollout

This does **not** require a risky big-bang rewrite. Each phase stands on its own and preserves `PROTO = 3` compatibility:

1. **Phase 1 — Stop the obvious leaks (Low risk, no protocol change):**
   - Cache `_local_addresses` in memory so `DiscoveryService` never opens `master.db` every 10 s.
   - Retire `SyncPeerService`'s legacy 5 s / 10 s threads (keep `fetch_snapshot` on `49159`).
   - Replace `SealTimer` + 5 s `refresh_fingerprint` polling with commit/worker-event signals; cap `_SendCursor` across streams by total bytes instead of `500 × N_streams`.
2. **Phase 2 — Single-Writer Queue + Shared Read Pool (Medium risk, huge RAM & lock win):**
   - Route `SeraDatabase`, `sync_capture`, and `sync_apply` writes through one serialized writer connection and shared bounded-cache read connections.
3. **Phase 3 — Dynamic Star Hub + Compressed/Split `rawPayload.db` (High payoff for scale):**
   - Add Hub election (Admin-first, lowest `device_id` fallback) in `SyncEngine`.
   - Store `raw_payload_json` compressed (`zlib`/`zstd`) and sync `tracker_dump` metadata separately from cold blobs.
4. **Phase 4 — Optional Headless Sidecar:**
   - Extract the DB/Sync gateway into a Qt-free worker process if tray RAM needs a strict ~35 MB ceiling on 4 GB machines.

---

## 6. Review Notes (2026-12-04)

Claims checked against the code and confirmed: `SyncPeerService` is still started ([main.py](../../main.py#L440)); beacons open `master.db` to read destinations ([sera_sync/discovery.py](../../sync_discovery.py#L1188)); `SEAL_TIMER_SECONDS = 5.0`, `FINGERPRINT_REFRESH_SECONDS = 5.0`, `SAFETY_NET_SECONDS = 300.0`, `MAX_BATCH_BYTES = 1 MB` and `STALE_MEMBER_DAYS = 60` all match.

Points to resolve before building:

1. **The 32 MB mmap is probably not a real cost.** [database.py](../../database.py#L142) sets `PRAGMA mmap_size = 33554432`, but SQLite turns memory-mapped I/O off when a codec is attached, so on SQLCipher databases the pragma most likely does nothing. The real per-connection RAM cost is the page cache (`cache_size`). Measure it on a real connection (`PRAGMA mmap_size;` after keying) before counting it as a saving.

2. **Hub election can split.** "Lowest online `device_id`" is only deterministic if every PC sees the same set of online PCs. If the LAN is partitioned (Wi-Fi isolation, a VLAN, a firewall on one PC), each side elects its own hub and the office runs as two stars that never exchange changes until the split heals. The design needs either (a) a fallback where a spoke that can't reach the elected hub syncs directly with any reachable peer, or (b) hubs that also sync with each other. Spell out what happens in the 60 s handover window (do spokes pause, or keep syncing with the last hub?).

3. **The hub carries all the relay load.** In a star, the Admin PC does every apply and every forward. If the Admin PC is one of the weak 4 GB machines, this concentrates the load on the PC least able to take it. Consider electing by capability (the resource-governor tier) rather than by Admin role, or at least letting Admin hand off the hub role on a low-tier PC. Role and hub are separate concerns: admin signatures don't need the admin PC to be the relay.

4. **Phase 3 is a protocol change, not `PROTO = 3`-compatible.** Section 5 says every phase keeps `PROTO = 3` compatibility. Putting only `(gid, payload_hash, compressed_bytes_len)` in `_sync_changes` and fetching blobs separately by `gid`/`payload_hash` adds a new message type and a new change-row shape. Older peers would receive a reference they can't resolve. This needs a protocol bump (or capability flag) and a mixed-version plan: what a v3 peer does when it gets a blob reference, and how long both formats coexist.

5. **Compressing `raw_payload_json` reaches well beyond sync.** The column is read directly in many places: `sera_db/tracker_dump.py`, `sera_db/srpf.py`, `sera_db/schema.py`, `sera_db/common.py`, `core/drs/engine.py`, `core/sdis/arn_fixer.py`, `core/sgt/*`, `core/vsdc/vsdc247_reconciler.py`, `ui/windows/tracker_dump_window.py`, `archive/SUDR/main.py`, `sera_sync/rejoin.py` and some tools. All of them would need one shared decode helper, and the existing ~294 MB of rows need a migration (one-shot, or decode-both-formats with lazy rewrite). SQL that reads inside the column (`json_extract(raw_payload_json, …)` / `LIKE`, found in `sera_db/schema.py`, `sera_db/srpf.py` and `sera_db/tracker_dump.py`) breaks on compressed bytes and must move into Python or into stored metadata columns. Size this work before committing to Phase 3.

6. **Compression savings are an estimate.** The 5×–10× figure is plausible for portal JSON but hasn't been measured on Sera's data. Sample a few thousand real `tracker_dump` rows with `zlib` level 6 and `zstd` (with and without a trained dictionary) before choosing; `zstd` also adds a dependency to the frozen build.

7. **The single writer queue changes every caller's semantics.** Today callers write synchronously and see their own commit immediately. Through a queue they need to either block until their job commits or accept read-after-write lag. Say which, and how errors (constraint violations, disk full) get back to the caller. This is the largest risk in Phase 2 and deserves its own design note.

**Recommendation:** Phase 1 is sound and low-risk, and can go ahead as written. Phases 2 and 3 need answers to points 2–7 first.

---

## 7. Additional Recommendations (2026-12-04)

Found while reviewing; none of these are covered by Pillars 1–5. Listed by expected payoff.

### 7.1 Stop rebuilding every tracker row after each sync (do this first)
When a synced batch touches `tracker_dump`, every receiving PC runs `refresh_after_sync()` ([core/ltt/monthly.py](../../core/ltt/monthly.py#L602)), which calls `re_resolve_all_tracker_dumps()` ([sera_db/tracker_dump.py](../../sera_db/tracker_dump.py#L1074)). That function:
- loads **every** `tracker_dump` row, `raw_payload_json` included, into Python memory (most of the ~294 MB database);
- re-parses the JSON for each row, and again inside a nested "nearby rows" loop that can approach N² parses (`payload_device_name()`, `_extract_identity_candidates_from_payload()`);
- then triggers a full DRS export (`schedule_drs_export`) and an LTT sheet rewrite (`export_month`).

The 5 s debounce collapses a burst into one run, but during capture hours another PC files something every few minutes, so every PC keeps repeating the full rebuild.

**Fix:**
1. **Store the facts the rebuild needs as columns at insert time.** Extract identity candidates and device name once, when the row is written, so the rebuild never parses `raw_payload_json`.
2. **Rebuild only what changed.** The `synced` engine event already reports which tables changed; extend it to report the changed row keys, and rebuild only the affected clients' containers.

This cuts the rebuild from "the whole table" to "a few rows". It also shrinks Pillar 3's cost: once the rebuild stops reading the raw JSON, far fewer places need to decode compressed blobs (see §6 point 5).

### 7.2 Refresh only the changed rows in open screens
After a sync, `_refresh_synced_screens()` ([main.py](../../main.py#L2656)) fully reloads the dashboard, search, admin and tracker windows; `tracker_dump_win` reruns `load_data` on the whole list. Hidden windows already wait until shown (`_refresh_when_seen`), which is good. Passing the changed row keys from 7.1 through to the windows would let visible ones patch only those rows.

### 7.3 Remove the old live-sync path explicitly with `SyncPeerService`
`_handle_live_sync_received_main_thread` ([main.py](../../main.py#L3178)) starts a second, separate full `re_resolve_all_tracker_dumps()` in a thread on every legacy push. It goes away when Phase 1 retires `SyncPeerService`; list it in Phase 1's scope so it doesn't survive on its own (the same pattern exists in `archive/SUDR/main.py`).

### 7.4 Per-row clock for `tracker_dump`
`_sync_clock` keeps one row per `(tbl, row_key, col)` ([sera_sync/tables.py](../../sync_tables.py#L222)). Captured tracker rows are effectively immutable after insert, so per-column last-writer-wins buys nothing for them. One clock row per tracker row would shrink `_sync_clock` and the sealing work. This is a sync-format change, so it belongs with Phase 3 and §6 point 4.

### 7.5 Correction to the cost model in §1–§2
The key is passed as raw hex (`PRAGMA key = "x'…'"`, [database.py](../../database.py#L136)), so opening a connection does no slow key derivation. The real cost of a fresh connection is the empty page cache and the re-decryption of every page it reads. Pillar 1 is still right, but for that reason, not "AES key setup churn".

### 7.6 Cap the WAL file size (small, cheap)
`master.db` and `rawPayload.db` run in WAL mode without a `journal_size_limit`. After a large catch-up the WAL can stay large on disk. Setting `PRAGMA journal_size_limit = 8388608` (8 MB) on the connections keeps it bounded. This can go into Phase 1.

### Suggested placement in the rollout
- **Phase 0 (before Phase 1, local only, no protocol change):** 7.1 and 7.2.
- **Phase 1:** add 7.3 and 7.6.
- **Phase 3:** add 7.4.
