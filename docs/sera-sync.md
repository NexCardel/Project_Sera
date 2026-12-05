# 11. Sera Sync v3 — office replication

Every PC holds the whole office's data. PCs exchange **changes** (not files) over the LAN, field by
field, with mutual TLS between known members. There is no server: any PC syncs with any reachable
member, and changes are forwarded, so PCs that never meet directly still converge.

The design document is `docs/design/sera-sync-v3-blueprint.md` (work packages P0–P4). This chapter
describes the built system. All `sync_*.py` modules are Qt-free; the UI is
`ui/dialogs/sera_sync_dialog.py` (+ `sera_sync/panel.py` helpers).

## Identity and membership

| Piece | Module |
|-------|--------|
| Office data key (DEK) — encrypts the DBs; also derives the **office tag** `hmac(dek, "sera-office-tag-v1")[:16]` that beacons carry | `sera_keys.py` |
| Device identity — EC P-256 key + self-signed certificate per PC; device id derived from the public key | `sera_sync/identity.py` |
| Office admin key — Ed25519; signs `member` and `office_admin` records (`_sync_members`) and admin-scoped changes. A record with a higher `rev` and a valid signature replaces a lower one. Revoked members drop out of the trust store. | `sera_sync/admin.py` |
| First run: create office / join office; "Add workstation" on the admin PC; routing the 49159 server's first frame to a sync session or a snapshot request | `sera_sync/office.py` |

## Pairing a new PC (`sera_sync/pairing.py`)

Admin PC → **Add workstation**: a random 6-digit code (shown `123 456`) and a TCP listener on
**49158** for 5 minutes, one joiner, 3 wrong codes close it. Both sides run **SPAKE2** over the
code; the shared key authenticates an exchange of the office info, the joiner's certificate (the
admin signs its member record) and the wrapped keys. The joiner then downloads the **snapshot**.

## Discovery (`sera_sync/discovery.py`)

UDP beacons on **49156** every 10 s — `{"magic":"sera-sync-v3","office":<tag>,"dev","name","port":49159,"pair":bool}` —
to the broadcast address, directed broadcasts of each adapter, and unicast to every known member
address. While pairing is open the beacon also names the office and the pairing port. Sightings
stay in memory (a flood of fake beacons cannot grow the disk). Addresses that worked go to the
local-only `_local_addresses` table. A UDP **poke** after a local change makes members sync within
about a second. Manual peer addresses can be added (`sync_manual_peers`). The legacy v2 beacon
listener (`sera_sync/peer.py`) shares the same socket.

Optional field `vh`: a 16-hex **fingerprint** of the PC's sync data (both databases' vectors,
members rev, schema version, mode, accepts). The engine recomputes it every 5 s and after each session.
When it changes, an extra beacon goes out at once (at most one a second). Older builds ignore the
field and send none.

## Transport (`sera_sync/transport.py`)

Mutual TLS on **49159**. Trust store = certificates of active members + this PC; after the handshake
the peer certificate's SHA-256 must equal a member's certificate (member certs are self-signed CAs,
so a chain issued by one would otherwise verify), and the client checks it reached the device it
dialled. Frames: 4-byte big-endian length + UTF-8 JSON with a `"t"` type, ≤ 16 MB; binary data as
`{"t":"chunk","n":…}` + raw bytes. A frame must arrive within 30 s; a session ends after 10 min.

## Change capture (`sera_sync/tables.py`, `sera_sync/capture.py`, `sera_sync/schema.py`)

- **Registry** (`sera_sync/schema.py`): every table's database, **merge mode**, row key and foreign keys
  (see the table below and data-model.md).
- **gids**: every replicated table keyed by `gid` gets a `gid TEXT` column, a unique index, a
  back-fill, and an insert trigger that assigns one. Seed rows get deterministic gids so two PCs
  seeded separately agree.
- **Triggers** `_sync_ai_/_sync_au_/_sync_ad_/_sync_ak_<table>` write every local insert/update/
  delete to `_sync_pending` — unless `_sync_flags.applying = 1` (a remote change being applied).
- **Sealing**: every 5 s (and on demand) `seal()` turns pending rows into `_sync_changes` records,
  one **HLC** each (`<ms:13>.<counter:4>.<device_id>`, compared as strings), with per-origin
  sequence numbers; updates `_sync_clock` and `_sync_tombstones`. Admin-scoped changes are signed.
- 11 `_sync_*` tables in each database: `_sync_pending`, `_sync_changes`, `_sync_clock`,
  `_sync_vector`, `_sync_peer_vectors`, `_sync_tombstones`, `_sync_parked`, `_sync_conflicts`,
  `_sync_alias`, `_sync_flags`, `_sync_meta`.

### Merge modes

| Mode | Tables | Rule |
|------|--------|------|
| `lww` | clients, client_values, mcl_columns, services, cell_formatting, app_settings, tracker_dump, sdis_*, sdc_session_timelines, client_container_notes, insights_not_applicable | Per column, the highest `(hlc, origin)` wins |
| `admin_lww` | staff_users, node_settings | LWW, accepted only with a valid admin signature |
| `append` | audit_log, filing_events | Insert-only, union by gid, never conflicts |
| `set` | client_services | Add/remove per membership pair |
| `local` | client_activity_stats, client_recent_activity, client_raw_containers, client_raw_container_light, `_local_*` | Never replicated |

## Applying remote changes (`sera_sync/apply.py`)

One transaction per batch: set `applying`, seal local pending edits first (so an incoming change is
compared with this PC's latest), then apply changes in HLC order, each in a savepoint:

- already seen → skipped (idempotent); unsigned `admin_lww` → dropped;
- HLC more than an hour ahead → **parked** (`clock_ahead`); a missing parent row → parked
  (`missing_parent`), later changes of that row behind it; parked changes are retried after every
  batch and listed in the panel after 7 days;
- per-column LWW against `_sync_clock`;
- **tombstones**: for gid rows delete always wins (an edit after delete is discarded and recorded
  in `_sync_conflicts`); for natural/composite keys the later of delete and edit wins;
- **merges**: `services.name` / `staff_users.name` collisions and two active **clients with the
  same internal-PK value** become one row — the smaller gid wins, the loser's children move to the
  winner (including tracker rows in rawPayload.db), `_sync_alias(loser → winner)` redirects later
  changes, and an audit line `CLIENT_MERGED` records it. The merge decision is itself sent as a
  change so every PC does the same.

## Sessions (`sera_sync/engine.py`)

`hello` (protocol, schema version, office tag, per-stream vectors, members rev, mode, accepts) →
`members` if revisions differ → initiator's `changes` batches (≤ 500 changes / ~1 MB, each `ack`ed
after it is applied) → `done` → responder's changes → `done` → `bye` with final vectors. Streams:
`master` and `raw`. An interrupted session resumes from the vectors. The sender reads only the streams where it holds more than the peer's vector (highest change held, so changes past a gap still go), each with a range read on `(origin, origin_seq)`, merged in HLC order; a peer that is up to date costs no change-log read. The sender raises its view of the peer's vectors from every `ack`, so what the peer got from another PC meanwhile isn't sent again; the receiver drops changes at or below its own vectors without opening a transaction, retries a batch that hit a locked database up to 3 times (1–2 s apart) in the same session, and retries parked changes once after the session instead of after every batch. Scheduler: each reachable
member every 20 ± 5 s, at most one session per peer and 3 in total. A timer round **skips** a member
whose beacon (under 30 s old) shows this PC's own fingerprint, as long as a session with it completed
in the last 5 minutes; otherwise it dials as before. Pokes are never skipped. A member on an older
build (no `vh`) is dialled every round. A skip counts as "Online" and as "Last sync" in the panel.
Beacons are unauthenticated, so a forged one can at most delay a timer session until the 5-minute
safety net. When two PCs dial each other at
once, the smaller device id keeps its session. A stream that cannot advance for a while is reported
as **stalled**; nothing is skipped.

## Modes: off → shadow → live

`db.get_sync_mode()`: **off**, **shadow** or **live**.

- **off** — sessions still exchange hello and membership records.
- **shadow** (`sera_sync/shadow.py`) — capture and sessions run, but remote changes go to a **replica**
  (`shadow\replica_master.db`, `replica_raw.db`) and never to the live databases; own changes are
  mirrored into the replica too. Periodic **shadow checks** (every 30 min, *Run now* in the panel)
  compare replica and live, and a digest exchange between shadow peers checks convergence. Starting
  shadow mode installs the admin's replica at the next start-up and offers the rejoin salvage
  (`ui/dialogs/shadow_start_dialog.py`).
- **live** — remote changes are applied. **Go live** (`stage_go_live`) seals, switches the live DBs
  off, exports the replicas, and the next start installs them as the live databases
  (`apply_pending_go_live`). "Go live on every PC, one after the other."

## Snapshots, catch-up and compaction

- **Snapshot** (`sera_sync/snapshot.py`): `sqlcipher_export` of both DBs, local-only tables and rows
  removed, a manifest with SHA-256s, streamed in chunks. Used for joining and catch-up; a download
  is staged in `incoming\` and installed at the next start-up.
- **Compaction** (`sera_sync/compaction.py`): in live mode, `_sync_changes` rows every active member has
  acknowledged are deleted (floor per stream; members not seen for 60 days are left out; nothing is
  compacted when no other member was seen in 60 days). Tombstones are kept 180 days. A peer below
  the floor gets `need_snapshot` and downloads a **catch-up** snapshot (installed at restart).

## Backups and restore

- **Daily backup** (`sera_sync/backup.py`): `sqlcipher_export` of both DBs at the first idle moment after
  13:00 into `backups\daily-<date>\`, 14 kept; also before every restore, migration or go-live.
- **Restore for the whole office** (`sera_sync/restore.py`, admin PC, live mode): `plan_restore` checks
  the backup and shows dry-run counts (clients that come back, clients created since that will be
  removed, fields that revert); the user types `RESTORE`; the current state is backed up; the
  backup is staged in `incoming\restore\` and applied at the next start-up **before any database
  opens**, with every change signed by the admin key so every PC takes it.

## Rejoin and salvage (`sera_sync/rejoin.py`, `ui/dialogs/rejoin_office_dialog.py`)

For a PC whose data diverged before v3 (or with no office key): move `master.db`, `rawPayload.db`,
`sera.key`, `sera.salt` to `legacy\<ts>\` (nothing deleted), pair and download the office snapshot,
then salvage: open the legacy DB read-only (a temp copy) with its old password, match clients on the
internal-PK column, and import what only this PC had after the user confirms the dry run.
`sync_migrate.check_legacy_password` only verifies that old password.

## The Sera Sync panel

Admin Mode → click the staff name in the sidebar. Live activity, office members (Add workstation,
remove, make admin with the master password), sync status (pending per member, parked, stalled,
Public-network warning from `sera_sync/network_probe.py`), shadow mode and go-live, conflicts (keep, or
use the discarded value). The sidebar's sync line shows "Auto-sync active" / "Live sync · HH:MM".

## Rules for code that writes to the databases

- Write through `SeraDatabase`; the triggers capture the change. Never write to the DB files from
  outside the app while it runs.
- A new table must be registered in `sera_sync/schema.py` with a merge mode (or listed in
  `EXCLUDED_TABLES` with a reason); a test checks every live table is classified.
- Keys that reference other rows must be translatable to gids (declare them as `fk`).
- Never delete user data in a migration: move it to `backups\` or `legacy\`.
