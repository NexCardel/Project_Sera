# Sera Sync — low-CPU redesign — blueprint

**Status:** Parts A, B, C (without C4), D and E built (2026-12-02, branch `sync-cpu-part-a`).
Written from a design conversation with the
user the same day, on top of the investigation report
[docs/design/sync-cpu-investigation-2026-11-30.md](../../docs/sync-cpu-investigation-2026-11-30.md)
(branch `docs/sync-cpu-investigation`).

**In one line:** Sera Sync should cost CPU only when there is real data to move. Today it does a
full, expensive check-in with every PC every ~20 s whether anything changed or not.

**The problem in numbers** (office PC, v2.13.8, minimised to the tray): 30–55% of one core,
bursts to 180%, 2.9 GB read from disk in 8 minutes. About 70% of the app's work is Sera Sync.

| Part | What it does | Kind | Expected effect |
| :--- | :--- | :--- | :--- |
| A | Quick fixes: cheap beacon counts, reused connections, back-off for an unreachable PC | Patch | Roughly half of today's CPU, most of the disk reads |
| B | Sync only when something changed (fingerprint in the beacon) | Design | Idle sync cost near zero |
| C | Send and apply each change once (no resend loop) | Design | Busy-time cost follows real changes |
| D | Know what a PC lacks without scanning the change log | Design | Each session that does run is cheap |
| E | Measure before and after | Check | Real numbers instead of estimates |

Estimates (not measured): Part A alone should cut CPU by about half. A–D together should cut
**sync's** CPU by roughly 80–90%. Screen capture and the UI (about a third of today's load) are not
touched, so the app will not go to zero.

---

## 0. Rules over everything

1. **No data is ever skipped.** Every shortcut in this plan is only a way to *not do work that
   has nothing to do*. When in doubt, the old full session runs. A safety-net session with every
   PC still runs on a timer (Part B), so a wrong shortcut costs minutes, not data.
2. **Mixed versions must work.** During the rollout, PCs run old and new builds side by side.
   Every protocol change is an additive, optional field. An old PC ignores it and a new PC that
   doesn't see it behaves as today. `PROTO` stays 3.
3. **No new dependency, no framework change.** The time goes into decrypting and reading
   database pages and into repeated work, not into Python being slow (see §6).
4. **Follow [../sera-sync.md](../sera-sync.md)'s rules** for anything that writes to the databases.
   New indexes use the create-if-missing pattern in `sera_db/schema.py` / `sera_sync/tables.py`.
5. **One part at a time, each measured** (Part E) before the next one starts.
6. **Beacons are not trusted.** UDP beacons are unauthenticated, so a beacon may only *suggest*
   that work can be skipped or should happen sooner. It never decides what data is sent or
   accepted. That stays in the authenticated TLS session.

---

## 1. How it works today, and where the cost comes from

```
 every 20 ± 5 s, for each of the other PCs           (sync_engine._schedule_loop)
   └─ open TLS session ─ hello (own_vectors: 2 new DB connections)
        ├─ _send_changes: _next_batch scans the change log (full index walk)   ── 19%
        ├─ _receive_changes: apply batch, then own_vectors() again for the ACK
        │     └─ "database is locked" → whole batch rolled back, sent again   ── resend loop
        ├─ bye: own_vectors() again
        └─ _store_peer_vectors (can fail on the same lock → stale view of the peer)
   every step opens and closes its own encrypted connection                    ── 18%

 every 5 s (legacy beacon, sera_sync/peer.py)
   └─ get_sync_metrics(): COUNT(*) over all of tracker_dump in the 294 MB DB   ── 17%
      cache cleared by every write, so it almost always runs again
```

Findings from the code that shape this plan:

- **The per-PC limit already exists.** `sync_with` / `handle_session` take a per-peer lock, so
  two PCs never run two sessions with each other at once. Duplicates come from the **mesh**: a
  change made on PC D reaches PC A through B and through C at the same time.
- **Applies are already serialised inside the engine** (`_apply_locks` per DB,
  [sera_sync/engine.py:914](../../sync_engine.py)). The locks that fail are with the **other writers**:
  the sealer, the UI and `_store_peer_vectors`, against a 5 s `BEGIN IMMEDIATE` timeout
  (`sync_apply.apply_changes`).
- **The sender ignores what the receiver tells it.** Every `ack` carries the receiver's current
  vectors, but `_send_changes` keeps using the vectors from the start-of-session `hello`.
- **The expensive count feeds one column.** `get_sync_metrics()` exists for the legacy beacon,
  and the only reader of the peer counts is the "Data Counts" column of the Sera Sync dialog
  (`ui/dialogs/sera_sync_dialog.py:1502`). The legacy v2 protocol itself was removed in P4-1.
- **The change log already has the right index** for range reads per stream:
  `UNIQUE(origin, origin_seq)` on `_sync_changes` ([sera_sync/tables.py:213](../../sync_tables.py)).

---

## Part A — quick fixes (report §5, items 1, 2, 5, 6)

Small, low-risk changes. They ship first, so the office gets relief while B–D are built.

**A1. Beacon counts.**
- Add `CREATE INDEX IF NOT EXISTS idx_tracker_dump_method_created ON tracker_dump(capture_method, created_at)`
  so the count reads a small index instead of every row's payload.
- Stop `_bump_sync_revision_if_configured()` from clearing the cache on every write. Recompute the
  counts at most every 5 minutes, on a background thread, never inside the beacon send.
- The counts are display-only ("Data Counts" column), so being a few minutes old is fine. Show the
  time they were taken next to them.

**A2. One connection per thread.** Replace `SyncEngine._conn` (open → one query → close) with a
thread-local connection per DB file that stays open while the thread lives, keeping its page
cache. The same for the sealer's `sync_capture._open` callers on the sync threads. Connections are
closed when the engine stops and reopened after a restore / go-live switch (those already restart
the engine).

**A3. Keep "my vectors" in memory.** `own_vectors()` is called at hello, after every ack and at
bye, each time opening two connections. Keep the vectors in memory, updated by the sealer and by
`_apply` when they change. Read them from disk only at start-up.

**A4. Back-off for an unreachable PC.** 20 s → 40 s → … capped at 10 minutes. Reset when its
beacon is seen again or it pokes this PC.

**A5. Fewer stall checks.** Run `_check_stalls()` once per round, not after every session that
received data.

---

## Part B — sync only when something changed

The core design change. Today the timer is the trigger. After this change the timer only
*checks* and real work starts only when there's a difference.

**B1. A fingerprint in the v3 beacon.** Every v3 beacon (`sync_discovery`, every 10 s) gets one
extra optional field `vh`: a short hash of this PC's in-memory vectors (A3), both streams, all
origins, in a fixed order. Old PCs ignore the field (rule 2).

**B2. The timer round skips PCs that already match.** In `_schedule_loop`, before dialling a
member on the timer:

- its last beacon is fresh (less than 30 s old), **and**
- its `vh` equals this PC's own `vh`

→ skip it. Equal fingerprints mean both PCs hold exactly the same changes, so there is nothing to
exchange in either direction. In a quiet office every PC has the same vectors, so every timer
round is skipped and no session, connection or query happens at all.

**B3. Pokes are unchanged.** A local change still pokes the members and they sync within about a
second. A change applied from a peer changes this PC's `vh`, and the next beacon shows it.

**B4. Safety net.** Each PC still runs a full session with each member at least every
**5 minutes**, fingerprints or not. This covers a lost poke, a forged or stale beacon (rule 6), a
PC that runs an old build without `vh`, membership changes and the shadow digest checks.

**B5. Faster beacon only when needed.** If 10 s turns out to be too slow for a changed `vh` to be
seen, send one extra beacon right after `vh` changes (rate-limited, like pokes). No change to the
regular interval.

**Open question for B:** `members_rev` and mode/accepts differences should also end the skip.
Either add them into the `vh` hash or leave them to the 5-minute safety net. Decide when building.

**As built (2026-12-02):**
- The question above: `vh` hashes the vectors **and** `members_rev`, schema version, mode and
  accepts, so any of them differing ends the skip. Vector entries at 0 are left out so two PCs
  that agree don't differ on an empty row.
- `SyncEngine.refresh_fingerprint()` runs on the scheduler thread every 5 s, before each timer
  round and after each session. It uses the kept-open connections, and `members_rev`/schema are
  read again only when `master.db`'s data_version moved. `DiscoveryService` reads the cached value
  (`fingerprint_fn`), so the beacon never touches the database for it.
- B5 built: a changed fingerprint calls `DiscoveryService.send_beacon_soon()` (at most one extra
  beacon a second). The regular interval stays 10 s.
- A skipped PC sets `in_sync_at`, which counts as "Online" and "Last sync" in the Sera Sync panel,
  so a quiet PC doesn't show Offline between safety-net sessions.
- The `sync activity:` line ends with `N skipped as in sync`. `tools/sync_cpu_measure.ps1` reports
  it.
- Tests: `tests/test_sync_cpu_part_b.py` (beacon field, mixed old/new builds, safety net, poke,
  scheduler rounds).
- Seen while testing (also before Part B): when a PC applies a batch, it can produce changes of
  its own that go back on the next session. The fingerprints stay different until they do, so
  this costs one extra session, not a skip. Worth a look in Part C.

---

## Part C — send and apply each change once

**C1. The sender listens to acks.** `_send_changes` updates the peer's vectors from every `ack`
before reading the next batch, and stops as soon as the peer has everything. Changes the peer got
from another PC in the meantime are no longer sent.

**C2. Drop what's already here before opening a transaction.** In `_receive_changes`, filter the
batch against the in-memory vectors (A3): any change with `origin_seq <= my vector[origin]` was
already applied and is dropped without touching the database. Most duplicates from the mesh never
reach `apply_changes`. The existing "already seen → skipped" check in `sync_apply` stays as the
real guard.

**C3. A locked database is a wait, not a failure.** Today a `database is locked` aborts the
session (`apply_failed`), rolls the batch back, and the peer resends it next round. Instead:
retry the same batch up to 3 times, 1–2 s apart, inside the same session, before giving up. The
same for `_store_peer_vectors`.

**C4. Fewer competing writers.** Look at what the sealer and the UI write while sync is applying,
and see if the sealer can run on the same thread as the applies (it already seals inside the apply
transaction, `_seal_pending_in_transaction`). This turns most lock waits into ordered work. To be
measured with C3 in place first; it may not be needed.

**C5. Retry parked changes less often.** `retry_parked()` / `_load_parked_keys()` run after every
batch ([sera_sync/apply.py:1072](../../sync_apply.py)). Run them once per session that applied
something, and only if anything is parked.

**As built (2026-12-02), C1–C3 and C5; C4 not built (measure first):**
- C1: `_send_changes` merges each ACK's vectors into its copy of the peer's vectors (only ever
  raising them) before reading the next batch. The cursor still only moves forward, so a change the
  peer can't take is still sent once per session, not forever.
- C2: `_receive_changes` drops items with `origin_seq <=` this PC's vector (`own_vectors()`, the
  A3 cache) before `_apply`. A batch that is all known gets an ACK without opening a transaction.
  The vector only counts changes held without a gap, so nothing past a gap is dropped. Malformed
  items are never dropped here; `sync_apply` still rejects them.
- C3: a `database is locked` / `busy` OperationalError is retried up to `LOCK_RETRIES` (3) times,
  1–2 s apart, for a batch (inside the peer's 120 s ACK wait) and for `_store_peer_vectors`. Any
  other error fails the batch as before. Logged as `... waited for a locked database (try n of 3)`,
  not as "database is locked", so the measure script's lock count still means real failures.
- C5: in mode live the engine applies with `apply_changes(..., retry_parked=False)`: no parked
  retry and no raw re-pointing after each batch (re-pointing still runs right after a batch that
  queued a job). After the session — after the final bye, so the peer isn't kept waiting, and also
  after an interrupted session — `SeraDatabase.retry_parked_changes()` runs once, only if something
  is parked or a re-pointing job is left (checked on the kept-open connections). Shadow mode still
  retries per batch. Direct callers of `apply_changes` keep the old default.
- The `sync activity:` line ends with `N received already here, N lock waits`;
  `tools/sync_cpu_measure.ps1` reports both.
- Tests: `tests/test_sync_cpu_part_c.py`.
- Not looked at yet: the Part B note (a PC applying a batch emits merge changes that go back).

---

## Part D — know what a PC lacks without scanning

**D1. Skip without a query.** Compare the peer's vectors (from hello, updated by acks, C1) with
this PC's in-memory vectors (A3). A stream where the peer is not behind is not queried. A peer
that's up to date costs no database read at all.

**D2. Range reads for the streams that differ.** For the streams where the peer is behind, read
`origin = ? AND origin_seq > ?` using the existing `UNIQUE(origin, origin_seq)` index, instead of
walking the whole HLC index with a JSON join. Batches stay in HLC order across streams (sort the
rows that came back) so that `sync_apply` sees parents before children as today. Measure whether
mixed-stream batches park more changes (`missing_parent`) than before; if they do, keep HLC order
over the chosen streams only.

**As built (2026-12-02):**
- D1 compares the peer's vectors with `SyncEngine.held_tops(which)` — the highest `origin_seq`
  **held** per stream — not with `own_vectors()`. The vector stops at a gap, so comparing with it
  would hide a change this PC holds past the gap that the peer lacks (rule 1). `held_tops` reads the
  stream list with a skip-scan of the `UNIQUE(origin, origin_seq)` index (two index seeks per
  stream, no row data) and is cached per kept-open connection like `own_vectors` (A3). An origin
  doesn't always have a `_sync_vector` row (the shadow receipt path only adds one when the vector
  moves), which is why it isn't read from there.
- D2: `_next_batch` keeps a `_SendCursor` per DB: the position in each stream the peer is behind
  on and up to `MAX_BATCH_CHANGES` rows read ahead per stream. Batches are a k-way merge of the
  stream heads by `(hlc, origin, origin_seq)`, so they come out in the same order as the old
  single query. ACK vectors (C1) drop rows the peer now has. No JSON join, no walk of the HLC index.
- A peer that is up to date costs one cached `held_tops` per DB and no change-log read.
- Query plans checked in the tests: every read is an index `SEARCH`, never a `SCAN`.
- Parking: batch order is unchanged, so no more `missing_parent` parks are expected. Still worth
  watching in the Part E busy measurement.
- Tests: `tests/test_sync_cpu_part_d.py`; the existing batch tests in `test_sync_engine.py` pass
  unchanged.

---

## Part E — measure

Before Part A and after each part, on the same office PC, with the same procedure as the report
(§6 of the investigation):

- CPU and disk-read rate of `Amas_Sera.exe` sampled every second for 10 minutes, minimised to the
  tray: once quiet, once while another PC is entering data;
- a 2-minute py-spy profile;
- from `sync.log`: sessions per minute, changes received vs applied, `database is locked` count.

**Done when:** in a quiet office, sync sessions happen only on pokes and every 5 minutes, disk
reads stay near zero between them, and `database is locked` no longer appears in `sync.log`.

**Tool:** [tools/sync_cpu_measure.ps1](../../tools/sync_cpu_measure.ps1) (with `sync_cpu_measure.bat`;
copy both to the PC). It finds the running Sera (installed `Amas_Sera.exe` or `main.py` from source),
samples CPU and disk reads once a second, reads `logs\sync.log` for the same window and saves
`samples.csv` + `summary.txt` under `%USERPROFILE%\AmanAssociates_Sera\logs\cpu-measure\<label>`.
From Part A on, the engine logs one `sync activity:` line every 5 minutes (sessions dialled /
answered, failures, back-off skips, stall checks), so the rate of sessions that move nothing can be
counted. Older builds don't have it: their "sessions per minute" shows n/a.

How to test a part (Part A as the example), on the same office PC each time:

1. Current build, Sera running at least 10 minutes, minimised to the tray:
   `sync_cpu_measure.bat before-quiet` (nobody entering data), then `sync_cpu_measure.bat before-busy`
   while another PC enters data.
2. Install the build of this part on that PC only. Part A changes no protocol, so the other PCs can
   stay on the old build.
3. After 10 minutes: `sync_cpu_measure.bat after-quiet` and `sync_cpu_measure.bat after-busy`.
4. `sync_cpu_measure.bat compare before-quiet after-quiet` (and the same for busy).
5. Optional profile: add `-PySpy` (needs `pip install --user py-spy`); it runs after the sampling,
   because py-spy slows the app down while it profiles.

Tests for each part go next to the existing sync tests (`tests/test_sync_*`), including a mixed
old/new build test for B1/B2 (a peer without `vh` is still synced every round).

---

## 5. Order of work

1. **E** baseline measurement.
2. **A1–A5** (one release). Measure.
3. **B1–B4**. Measure the quiet-office case.
4. **C1–C3, C5**. Measure the busy case. C4 only if locks still show up.
5. **D1–D2**. Measure.
6. Update [../sera-sync.md](../sera-sync.md) ("Sessions" and "Discovery") to describe the new
   behaviour, and mark this blueprint as built in [../README.md](../README.md).

---

## 6. Options considered and not chosen

| Option | Why not |
| :--- | :--- |
| Rewrite sync in Rust / Go | The cost is decrypting and reading database pages and repeating work, not Python. A rewrite would repeat the same reads, and it would replace ~16,000 lines of working sync code |
| Off-the-shelf sync engine (e.g. cr-sqlite) | Doesn't fit SQLCipher-encrypted databases; would drop per-PC signing, compaction, backups, rejoin and shadow mode |
| A central server (one PC hosts the database) | No sync cost at all, but that PC must always be on, the others can't work without it, and it's a very large rewrite |
| Star topology (all PCs sync only via the admin PC) | Fewer sessions, but one PC becomes a single point of failure; Parts B–C already remove most duplicate work in a 4-PC mesh |
| Sync in its own process at lower priority | Doesn't lower total CPU. A possible later addition for UI smoothness, not a fix |
