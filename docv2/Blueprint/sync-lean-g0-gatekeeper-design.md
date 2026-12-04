# Sera Sync — Lean Sync — G0: database gatekeeper design note

**Status:** Proposed 2026-12-04, **awaiting the user's approval.** No gatekeeper code exists yet.
Part of [sync-lean-blueprint.md](sync-lean-blueprint.md) §4 (Phase 2). The blueprint says Phase 2 starts only
after this note is approved.

**In one line:** inside the main app, every write to `master.db` / `rawPayload.db` goes through one writer
thread per database, and reads use two kept-open connections per database, instead of each call opening
a fresh SQLCipher connection.

---

## 1. Why

Today every `with self._connect()` / `with self._connect_raw()` opens a **new** SQLCipher connection
(`PRAGMA key`, WAL, an 8 MB / 4 MB page cache that starts cold), and writes from the UI thread, the sealer,
the sync engine, the capture worker hand-off and background jobs race for the write lock. Costs:

| Cost | Where it shows |
|---|---|
| A cold page cache per call | RAM spikes and disk reads on busy screens |
| Key setup per open | CPU on every small read |
| Lock fights inside one process | `database is locked`, retries, the 0.25 s after-commit seal timeout |

## 2. Every writer today (the G0 list)

Counted on branch `sync-lean`, 2026-12-04. "Opens" = `_connect()` / `_connect_raw()` calls, or direct
`sqlite3.connect` / `sync_capture._open`.

### 2.1 Inside the main app process (move behind the gatekeeper)

| Module | Opens | Writes |
|---|---|---|
| `sera_db/clients.py` | 29 | clients, client_values, cell formatting, activity |
| `sera_db/tracker_dump.py` | 28 | tracker_dump, containers, notes, facts (L1) |
| `sera_db/mcl_services.py` | 17 | MCL columns, services |
| `sera_db/srpf.py` | 12 | containers, container notes |
| `sera_db/sdis.py` | 12 | SDIS fields, decisions, config |
| `sera_db/settings.py` | 10 | app_settings, staff |
| `sera_db/schema.py` | 9 | schema / migrations (start-up only: may stay direct) |
| `sera_db/maintenance.py` | 8 | dedup, compaction, optimize (big jobs: chunked) |
| `core/sdis/arn_fixer.py` | 8 | tracker_dump ARN fixes (background) |
| `ui/dialogs/sera_sync_dialog.py` | 9 | sync mode, members (via db) |
| `sync_shadow.py` | 4 | replica, own-change mirror |
| `main.py`, `database.py` | 8 | sync mode, revision, seal |
| `sera_db/audit_backup.py` | 3 | backups (read-mostly) |
| `sync_office.py`, `core/vsdc/vsdc247_reconciler.py`, `core/sgt/repair.py` | 3 | small updates |
| `sync_capture.seal` (`_open`) | 1 | `_sync_changes`, `_sync_pending` |
| `sync_apply.apply_batch` / `retry_parked` / `run_raw_repoints` (`_open`) | 6 | every replicated table |
| `sync_compaction` (`_open`) | 1 | `_sync_changes` pruning |
| `sync_engine._conn` (kept-open, A2) | 2 | vectors, peer vectors |

### 2.2 Other processes (keep their own connection and `busy_timeout`)

Capture worker (UIA / DOM / SDC parsers), SUDR, `sync_rejoin` / `sync_restore` / `sync_migrate` /
`sync_snapshot` / `sync_backup` (run while the app is closed or the DB is being replaced). The gatekeeper
removes lock fights **inside** the main app only, as the blueprint says (§4 item 7).

## 3. Design

1. **One writer thread per database**, owning one long-lived connection. API:
   `db.write(fn, *, which="master"|"raw", label="") -> result`. `fn(conn)` runs on the writer thread
   inside `BEGIN IMMEDIATE … COMMIT`; the caller blocks until it commits and gets the return value, or the
   original exception (constraint, disk full) re-raised in its own thread. So "write then read" still
   sees its own data.
2. **Nesting:** a `db.write` called from inside a write job (same writer thread) runs inline in the
   current transaction. A write job may not wait on the *other* database's writer while holding its own
   (master → raw order only, the order the sealer already uses), which rules out a cross-DB deadlock.
3. **Big jobs are chunked** (dedup, full container rebuild, compaction, backfill, imports): each chunk is
   one `db.write` of about 200 ms, so a UI save waits at most one chunk. The L1 incremental rebuild is
   already small; the full rebuild becomes "one chunk per 200 rows".
4. **Supervisor:** if the writer thread dies, the in-flight job fails with `DatabaseError`, a new thread
   and connection start, and the sync status pill shows "Database writer restarted". Three restarts in
   five minutes stops retrying and shows an error that asks for a restart of Sera.
5. **Readers:** two kept-open connections per database (`cache_size = -2000`, 2 MB each), checked out
   per call with a 5 s wait; a third caller waits rather than opening more. WAL lets them read while the
   writer writes. `_connect()` used only for reading is routed to the pool.
6. **Sealing:** the after-commit seal (`_seal_after_commit`) becomes a job queued on the same writer right
   after the user's write, so it never times out on the app's own lock. The Q3 data_version watcher stays
   for other processes' writes.
7. **Sync apply** runs as writer jobs (one per batch), so a UI save waits for at most one batch.
8. **`PRAGMA mmap_size`** (database.py:144, 32 MB) is removed after checking on a real keyed connection
   whether SQLCipher uses it (it decrypts page by page, so mapped reads likely bring nothing but address
   space).

## 4. Rollout (each step mergeable, each behind `LEAN_GATEKEEPER`)

1. Writer thread + `db.write` + supervisor + tests (crash, nesting, error propagation, ordering).
2. Seal and sync apply go through it.
3. `sera_db` mixins one module at a time, `_connect()` → `db.write(...)` for writes and the read pool for
   reads (order: settings, sdis, mcl_services, clients, srpf, tracker_dump, maintenance).
4. A test fails if any main-process code opens a write connection outside the gatekeeper (a connection
   factory that refuses writes when `LEAN_GATEKEEPER` is on, checked with `PRAGMA query_only`).
5. Measure (§8 of the blueprint): RAM flat during sync, no `database is locked` in a busy hour.

## 5. Questions for the user

1. **Approve the design** as above (writer per database, callers block, chunking, supervisor)?
2. **Big-job chunking changes timing:** a full container rebuild becomes many small transactions, so a
   reader can briefly see half-rebuilt containers. Acceptable (the L1 incremental rebuild makes full
   rebuilds rare), or should the full rebuild stay one transaction and block saves for its duration?
3. **Rollout pace:** one PR per step in §4, or steps 1–2 together?

**Off switch:** `LEAN_GATEKEEPER = False` sends writes straight to fresh connections, as today.
