# Sera Sync CPU investigation (2026-11-30)

**Symptom:** on an office PC, an installed Amas Sera (v2.13.8, minimised to the tray) used far more
CPU than expected.
**Finding:** the CPU goes to **Sera Sync**, not to screen capture or the UI. Four things make it
expensive. All four are confirmed by a py-spy profile of the running app.
**Status:** diagnosis only. No code has been changed yet; the proposed fixes are at the end.

Line numbers below refer to `main` at 2.13.9. The installed 2.13.8 build has the same code; only
the `database.py` and `main.py` line numbers differ.

---

## 1. What was measured

| Measurement | Value |
|---|---|
| Process | `Amas_Sera.exe` (one process, parent `explorer.exe`, no child processes) |
| Average CPU since start | ~30% of one core over the first 8 min (4-core PC), rising to ~55% later |
| Peaks | 90–180% of a core, in bursts of a few seconds |
| CPU with no sync data moving | ~27% of a core |
| Disk reads | **2.9 GB read in the first 8 minutes**, in 10–48 MB/s bursts; only 14 MB written |
| Window state | Minimised to the tray (`memory.log`: "trim (window minimised)") |

The app was re-reading its own databases: `master.db` (~30 MB) and `rawPayload.db` (~294 MB),
both SQLCipher-encrypted, so every page read is also decrypted.

Sampling CPU and disk reads once a second for 90 s and lining them up with `logs/sync.log` showed
that **every CPU and disk burst coincided with a sync session**. In a quiet minute with no data
moving, both dropped.

## 2. What the sync log shows

In the first ~10 minutes after start-up:

- **The same changes are exchanged again and again.** Within one minute:
  `237 sent, 462 received` (PC B), `698 sent, 0 received` (PC C; 698 = 236 + 462),
  `236 sent, 462 received` (PC D), and `236 sent, 462 received` (PC B again).
  Earlier rounds show 174, 236, 400 and 462 received from different peers. The same few hundred
  changes keep travelling between the four PCs.
- **`database is locked` errors** happen both when applying a batch
  (`batch from … not applied (will retry next round): OperationalError`) and when recording a
  peer's vectors (`could not store the vectors of …`). A failed apply rolls back the whole batch,
  so it is sent again next round. A failed vector store leaves the peer's view of this PC stale.
  `sync.log.1` shows the same errors back to at least 2026-11-18.
- **One peer is unreachable** and is retried every ~20 s (`unreachable: ConnectionClosed`, 29
  times in 10 min) with no back-off. Each attempt is cheap, but it never stops.
- The LTT and DRS monthly export files were rewritten right after a sync burst (`main.py:3079`
  triggers a container rebuild and sheet export whenever synced changes touch `tracker_dump`).

## 3. Profile (py-spy)

`py-spy record --native --threads --rate 25` against the running process for 2 minutes:
21,345 samples. On Windows, py-spy also samples threads that are just waiting, so samples ending
in a wait call (`ZwWaitForSingleObject`, `NtUserGetMessage`, socket waits, …) were removed. That
left **7,113 samples where the app was working** (on CPU or reading disk).

> Caveat: `--native` pauses the process on each sample, so the app ran slower while profiled and
> the sampler fell behind. The percentages are each item's **share of the app's work**; they are
> not absolute timings.

### Share of the app's work, by cause

| Share | Where | What it does |
|---:|---|---|
| **19.4%** | `SyncEngine._next_batch` — [sera_sync/engine.py:841](../sync_engine.py#L841) | Per peer session, per DB: walks `_sync_changes` in HLC order to find what the peer lacks |
| **18.5%** | `sync_capture._open` — [sera_sync/capture.py:326](../sync_capture.py#L326), `SyncEngine._conn` — [sera_sync/engine.py:310](../sync_engine.py#L310), `SeraDatabase._connect` — [database.py:129](../database.py#L129) | Opens a **new SQLCipher connection for almost every query** (key, WAL pragma, schema load, cold page cache) |
| **16.9%** | `SeraDatabase.get_sync_metrics` — [database.py:430](../database.py#L430) (query at [:467](../database.py#L467)) | Beacon metrics: counts every `tracker_dump` row in `rawPayload.db` (see §4) |
| 10.1% | VSDC capture (window enumeration, router tick) | Normal background capture work |
| 6.6% | `apply_batch` / `_Applier.run` — [sera_sync/apply.py:1007](../sync_apply.py#L1007) | Applying received batches, mostly ones it has already seen |
| 5.3% | `SyncEngine._check_stalls` — [sera_sync/engine.py:1093](../sync_engine.py#L1093) | `GROUP BY origin` over `_sync_changes` in both DBs, after every round and every session that received data |
| 3.6% | Qt main thread | UI, fine |
| ~10% | other (TLS handshakes, discovery, own_vectors, sealer, …) | |

**About 70% of the app's work is Sera Sync.** By thread: `sera-sync-session` 30.6% (sessions
other PCs open with this one), `sync-beacon-sender` 19.8%, `sera-sync-scheduler` 12.9%,
MainThread 8.4%.

The innermost native frame is the SQLCipher module (`_sqlite3.pyd`) for ~38% of the work samples
and `NtReadFile` / `ZwCreateFile` for ~12%. The time is spent decrypting and reading database
pages, which matches the 10–48 MB/s disk reads.

## 4. Root causes

### 4.1 The beacon re-reads all of `rawPayload.db` every few seconds (new finding)

`sync-beacon-sender` runs every `BEACON_INTERVAL_SEC = 5` ([sera_sync/peer.py:49](../sync_peer.py#L49)) and
calls `get_sync_metrics()`, which runs:

```sql
SELECT COUNT(*), MAX(created_at) FROM tracker_dump
WHERE (capture_method IS NULL OR capture_method != 'SGT_sdis_info')
```

- No index covers `capture_method` (the existing `idx_tracker_dump_created` cannot serve the
  `WHERE`), so this is a **full table scan**.
- In `tracker_dump`, `created_at` is stored **after** `raw_payload_json`, a large text column. To
  read `created_at`, SQLite has to follow each row's overflow-page chain through the whole
  payload. In effect the scan reads and decrypts nearly the entire 294 MB `rawPayload.db`.
- The result is cached for 15 s, but `_bump_sync_revision_if_configured()`
  ([database.py:111](../database.py#L111)) clears the cache on **every write**. While sync applies
  changes all the time, the cache is almost always empty, so the full scan repeats about every 5 s.

### 4.2 A new encrypted connection for nearly every query

`SyncEngine._conn` opens a fresh SQLCipher connection, uses it for one or two queries, then closes
it. One session opens many: HELLO/`own_vectors`, `_send_changes` (one per batch), apply,
`_store_peer_vectors`, `_check_stalls`, `connect_order`, `_member_name`, and so on. Each new
connection pays for its setup, and its page cache starts empty, so every query reads and decrypts
pages again. `SeraDatabase._connect` does the same for the app's own queries. It also sets a 64 MB
cache that is thrown away with each connection.

### 4.3 `_next_batch` scans the whole change log for every peer

The query in [sera_sync/engine.py:841](../sync_engine.py#L841) joins `_sync_changes` against
`json_each(<peer vectors>)`. Its filter `origin_seq > COALESCE(v.value, 0)` can't use an index, so
for a peer that is already up to date it still walks the full `ix_sync_changes_hlc` index (both
DBs) and evaluates the JSON join for every row. Sessions run every ~20 s per peer, plus extra ones
triggered by "pokes" (the nudges PCs send each other after a change), across 4 peers.

### 4.4 A resend loop driven by lock contention

- Up to `MAX_TOTAL_SESSIONS` sessions run at once. Each one sends changes based on the vectors in
  the peer's HELLO, captured at the start of the session, so two concurrent sessions send the
  same batch.
- Applies use `BEGIN IMMEDIATE` with a 5 s timeout. With several sessions, the sealer and the UI
  all writing, they hit `database is locked`. The whole batch is rolled back and sent again next
  round.
- `_store_peer_vectors` fails the same way, so this PC's record of what each peer holds goes stale.
- Every batch also re-runs `retry_parked()` and `_load_parked_keys()` twice
  ([sera_sync/apply.py:1072](../sync_apply.py#L1072)), and every session that received data re-runs
  `_check_stalls()`.

Result: the same ~700 changes keep moving between the PCs, and each round pays for 4.2 and 4.3
again.

## 5. Proposed fixes (in order of payoff)

1. **Beacon metrics (4.1):** add `CREATE INDEX idx_tracker_dump_method_created ON
   tracker_dump(capture_method, created_at)` so the count never touches the payload. Better still,
   maintain the counts as you go. Stop clearing the metrics cache on every write: recompute at
   most every 30–60 s, or only when tracker rows were actually inserted.
2. **Connection reuse (4.2):** keep one long-lived connection per sync thread (thread-local) for
   `master.db` and `rawPayload.db`, keeping its page cache, instead of opening one per query.
3. **`_next_batch` (4.3):** skip streams where the peer's vector already equals ours, before
   querying at all. Use the vectors that come back in each `F_ACK` to shrink what's left to send.
   Consider an index on `(origin, origin_seq)`-ordered reads per stream.
4. **Lock contention / resend loop (4.4):** let only one session apply a given DB at a time (queue
   rather than collide). On `database is locked`, retry the batch after a short wait instead of
   rolling back and dropping it. Retry `_store_peer_vectors` too.
5. **Unreachable peer:** use exponential back-off (e.g. 20 s → 40 s → … capped at 10 min) for
   peers that keep failing to connect, and reset it on a beacon sighting or a poke.
6. **Smaller:** run `_check_stalls` once per round instead of after every session that received
   data; check whether LTT/DRS re-export after sync should be throttled further.

After the fixes, repeat the measurements above (CPU, disk-read rate, and a py-spy profile) on the
same PC to confirm.

## 6. How to reproduce the measurements

```powershell
# CPU / disk-read rate of the app, sampled every second
$id = (Get-Process Amas_Sera).Id
Get-CimInstance Win32_Process -Filter "ProcessId=$id" | Select ReadTransferCount, ReadOperationCount

# Python stacks of every thread (py-spy: pip install --user py-spy)
py-spy dump --pid $id
py-spy record --pid $id --duration 120 --rate 25 --format raw --threads --native -o sera_profile.txt
```

Then drop samples whose innermost native frame is a wait call, and group the rest by function.
Logs used: `~/AmanAssociates_Sera/logs/sync.log`, `vsdc.log`, `memory.log`, `hang.log`.
