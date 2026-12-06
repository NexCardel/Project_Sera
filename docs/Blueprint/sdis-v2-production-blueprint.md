# SDISv2 in production: from pre-dev pieces to the app

Status: Parts A to D built 2026-12-05 in `tools/SDISv2/` and wired into the app 2026-12-06 (see "Wired
into the app" below). The pieces came from the pre-dev tools in `tools/pre_dev/class_diff/`; their history and measurements are in
[docs/design/sdis_experiments/progress.md](../design/sdis_experiments/progress.md) (sections 6.9 to 6.11).
Today's production engine (SDISv1) is described in [sera-distill.md](../sera-distill.md).

## Goal

Replace SDISv1's middle (mining, the Distill dialog, text specs drafted from labels) with SDISv2:
one maxPage per page link, fields picked on it, and a structural reader on every PC. Recording and
the staff-to-admin transfer stay as they are.

## Where things stand

**SDISv1 (production):** SGT offers each page → the recorder makes a raw read → day files are pushed
to the admin PC → mining (`link_map`, `memory`, `relevance`, `classes`) → the Distill dialog →
`register.draft_spec()` writes a **text spec** (label + value pattern) to `sdis_fields.json` → SGT
matches it against the page's text lines.

**SDISv2 (pre-dev, `tools/pre_dev/class_diff/`):**

| Piece | Module | State |
|-------|--------|-------|
| Comp page, comp page pages | `snapshot_diff.py` | built; split cut-offs not measured |
| Record sets, card match, match groups | `shape_map.py`, `card_match.py` | built; `GROUP_MIN` not measured |
| Pairing: serial, then guarded rescue | `max_page.py` (`pair`) | built; 489 of 489 truth pairs, no error (exp. 6) |
| Serial maxPage + variants, prove step | `max_page_serial.py`, `max_page.py` | built; variants proved on fixtures only |
| Changelog: every read as diffs, exact replay | `changelog.py` | built; checked on real captures (below) |
| Ledger: one summary per maxPage node | `ledger.py` | built 2026-12-05; checked on real captures (below) |
| Catalog + picker UI, fields ok/moved/lost | `catalog.py`, `catalog_server.py`, `catalog_ui.html` | built; 41 links, 288 captures |
| Field reader: variant → pairing → values | `fields_live.py` (`resolve`, `would_write`) | built; offline 7 of 7 fields on ITR; not run on a live portal |

**The gap:** a v2 field is a **node in a maxPage variant**, not a text line. SGT's text-spec matcher
cannot run it, so production needs its own structural reader.

## Measured on real captures (2026-12-05)

**Changelog** (the three Oct staff-PC recorder day files and one key_probe capture). Every read
replays exactly from its changelog.

| Source | Reads | Full | Changelog | Gzipped | Build |
|--------|------:|-----:|----------:|--------:|------:|
| Staff PC A, 10 Oct | 14,311 | 314.7 MB | 30.4 MB | 3.5 MB (90×) | 44 s |
| Staff PC B, 10 Oct | 2,060 | 64.1 MB | 4.6 MB | 0.6 MB (104×) | 9 s |
| Staff PC B, 11 Oct | 1,238 | 40.6 MB | 2.7 MB | 0.35 MB (117×) | 5 s |
| key_probe GST dashboard, 28 Nov | 30 | 1.4 MB | 0.05 MB | 0.01 MB (271×) | <1 s |

The busiest thread, GSTR-1 B2B invoice add (one session, 866 reads, 381 different): 31.2 MB to
1.55 MB (0.21 MB gzipped), one full base, median 0.1 KB per read, 580 text changes stored as patches.

**Ledger** (same link, a scratch copy of the catalog): 4 captures (sessions), 3 clients, 3 full kept
and 1 evicted; 630 node rows: 63 constant, 5 variable (the buyer GSTIN, the header name and GSTIN),
198 unknown (too few identified clients yet), 364 empty.

**Why both are kept (owner's decision, 2026-12-05).** They answer different questions:
- the **ledger** folds one comp page per session, so a session of 866 reads is one observation and
  each node keeps one text per session. It is what the catalog and the picker need, and its size
  follows the page, not the number of captures;
- the **changelog** keeps everything that happened on the page: every invoice typed during a form
  session. The ledger loses that.

## Production design

```
STAFF PC                                                   ADMIN PC
SGT page read ─► recorder raw read (via UCW) ─┬─► changelog day file ─► push (Part P) ─► catalog ingest
                                              │                                              │
                                              ▼                                              ▼
                                  sdis2 field reader                       fold: maxPage, then ledger
                                  variant → pairing → values               keep the last 3 full captures
                                  client id from the SGT session                             │
                                              │                                              ▼
                                              ▼                               Catalog / picker (admin only)
                                  SGT containers / tracker rows               pick → prove → publish
                                  (one writer, as today)                                     │
                                              ▲                                              │
                                              └────── synced: per link maxserial + fields (structure only)
```

### Part A: the field reader (every PC)

- New package `core/sdis2/`, reading half only: `pair` and the guarded rescue, `choose` (the
  variant), `resolve`, `would_write`. No fold or build code on staff PCs.
- Input: the raw read the recorder already makes for every page SGT offers (no extra UIA read).
  Exp. 6 timings: 5 to 44 ms per page.
- A page that fits no variant reads nothing and is logged (counts only); there is no closest-variant
  fallback (progress.md 6.11.3, decision 2).
- The client identifier comes from the SGT session's PAN / GSTIN, not from the page. Measured: on
  GSTR-1 B2B summary the client's own GSTIN is on every read in only 2 of 5 sessions (the other
  GSTINs are buyers); on ITR `itrStatus` there is no PAN at all.
- Output goes through `ContainerSession` / the tracker rows, so SGT stays the only writer.

### Part B: recording keeps every read, as a changelog (every PC)

- The recorder writes changelog lines (`ChangelogWriter`: one line per read) instead of full reads. The
  day file name and the push (Part P) stay.
- Crash safe (2026-12-05): a line cut off by a crash is cut from the file when it is opened again, so the
  next line never lands glued to it (that lost lines and could make a whole day file fail to replay). The
  replay checks each thread's line numbers and skips a thread whose chain broke until its next full read.
- A restart only counts the day file's lines (no replay); each thread's next read is written in full. The
  writer keeps the last read of its 256 most recent threads only, so its memory does not grow over the day.
- Expected size: about 30 MB on a heavy day instead of about 315 MB (measured above).
- Decides P-X2 (progress.md section 7): keep every read, at diff size.

### Part C: catalog, maxPage and ledger (admin PC)

- `catalog.py`'s store, fold, ledger and eviction move into `core/sdis2/`, run as a child process the
  way v1's miner is (`miner_client.py` / `mine_process.py`).
- Ingest reads the pushed changelog files (replayed to reads) as well as full-read files.
- Two files as today: `catalog.db` (structure only) and `catalog_local.db` (client data, admin PC
  only, `purge-local`). A link keeps its last `KEEP_FULL` (3) full captures; older ones are folded
  into the maxPage and the ledger first, then evicted.
- The changelog day files stay as the record of what happened. How long they are kept is an open
  owner decision (below).

### Part D: picking and publishing (admin PC)

- The catalog UI replaces the Distill dialog (Tracker Dump → Tools). Fields are checked on the
  server; path, card chain and `{variant: node}` map come from the maxPage only.
- Publish: per link, the serial maxPage plus its fields go into a new **synced** table (structure
  only, no client values). Every PC writes them to a local file the Part A reader loads.
- Lost fields (no node, or several, hold the path after a rebuild) are listed for the owner; nothing
  re-picks them automatically.
- **Evidence fields** (`engine/evidence.py`): a pick is a *value* (its node's text is written) or
  *evidence* (the node's presence or text stands for values the owner gives). Rules are tried in order:
  `present`, `equals`, `contains` or `regex` on the node's text → set tracker fields and/or MCL columns
  (e.g. "File processed" present → `status = Submitted`); an optional *when absent* set applies when the
  page fits a variant but the node is not on it. An evidence read in every card is judged per card and
  writes tracker fields only. An evidence's values win over a value field's text on the same target.
- **Datasets**: a named group of fields and evidence of one portal, from one page or several. One field
  can be in many datasets. A dataset has a fixed key (a slug of its first name) and constant tracker
  values (e.g. `form = GSTR1` where no page shows the form). Each link's published document carries
  its fields' dataset keys and those datasets' definitions (published format version 2). On every PC
  the reader joins each session's pages into one record per dataset (`reader.DatasetJoin`, memory
  only, the last 64 sessions): page values merge (later wins), card rows belong to their page, the
  session's client fills `identifier`. The result carries `evidence` and `datasets` for SGT to feed.

### Part E: retiring SDISv1

- `link_map`, `memory`, `relevance`, `classes`, `drafting`, `register` and the Distill dialog are
  removed once each existing `sdis_fields` text spec has been re-picked in v2. Until then those text
  specs keep running in SGT.
- `recorder`, `excavator` / `transfer`, `identity`, `keys`, `links`, `labels`, `tables`, `portals` and the
  ARN fixer stay.

## Must be fixed before going live

1. **A card number is a position, not an identity.** On a newest-first list (ITR returns) a new filing
   moves every card down one, and a "card 2" pick then reads another year with no error. "Every card"
   fields are safe; a single-card pick needs a key slot (for example the A.Y.).
2. **Numeric control types in old recorder files.** The Oct day files store type ids, so their paths
   read `50026[1] / 50020[1]`. If the current recorder writes type names, old and new captures of one
   link may not pair. Needs the corpus adapter (progress.md 6.9.7, item 1).
3. **Unmeasured cut-offs (rule 3):** `GROUP_MIN`, `SPLIT_SHARE` / `MIN_PAGE_TEXTS` / `BACK_SHARE`, the
   variant-fit rule and the rescue guard. Each is measured on real captures, or the method refuses.
4. **`catalog.py ledger` crashes on "₹"** when the console is not UTF-8 (`UnicodeEncodeError`).

## Built so far (2026-12-05)

`tools/SDISv2/` holds Parts A to D. It imports nothing from `core/sdis`: the helpers it needed (keys,
align, labels, identity, tables, paths) are its own copies, and learned key tokens are switched off so
keys match on every PC. Tests: `tests/test_sdisv2_*.py` (56). The ported engine gives the same maxPages,
ledgers and field reads as pre-dev on all 41 links of the pre-dev catalog.

| Part | Module | State |
|---|---|---|
| A | `reader.py`, `tap.py` | Built. Reads published fields from the recorder's raw read; client from the SGT session |
| B | `recording.py` | Built. Day file as changelog; restart-safe; `.v2.jsonl` beside an old full-read day file |
| C | `catalog_process.py`, `engine/catalog.py` | Built. Child process with JSON-lines progress |
| D | `published.py`, `publishing.py`, catalog UI "Publish portal" | Built. Table `sdis2_published` + local file |
| D+ | `engine/evidence.py`, catalog schema 3, catalog UI "Datasets" | Built. Evidence fields and datasets (see Part D) |
| E | - | Partly done (2026-12-06): Distill dialog, miner and spec drafting removed; containers editor is its own window (Tools → SDIS containers…). The registered `sdis_fields` specs keep running until re-picked; the mining modules stay for `tools/pre_dev/class_diff` |

Fixes: 2 done (`engine/adapter.py` cuts every read to the production shape; the catalog keys under the
`production` profile and only such a catalog publishes) and 4 done (UTF-8 console). Fixes 1 and 3 are
still open.

### Wired into the app (2026-12-06)

| Piece | Where | What it does |
|---|---|---|
| Tap in SGT | `core/sgt/router_link.py` (`_make_sdis_tap`) | `SdisV2Tap` takes v1's `SdisRecorder` place (owner, 2026-12-06): one raw read per offered page, changelog day files in `sdis_capture` (push unchanged), published fields read. The "Record pages for SDIS" switch now stops recording only; with it off, a page is read only when its link has published fields. v1's Distill mining gets no new captures (it cannot read changelogs); v1's text specs keep running in SGT |
| Results into SGT | `core/sgt/engine/sdis2_rows.py` | `on_result` queues into SGT (`take_sdis2`); applied on SGT's tick, so SGT stays the only writer. Single values feed `ContainerSession.feed` / `feed_others`; each joined dataset record (a row per card) is a `V2Row` of the session, written as a tracker row keyed by the session's **confirmed** client (else `SGT<session>`, rewritten with `supersedes` once confirmed). Status only climbs. `result["mcl"]` and `result["evidence"]` ride in `raw_payload.sdis2`; nothing writes MCL columns yet. `client_of` = the session's confirmed PAN / GSTIN |
| Synced table | `sera_db/schema.py`, `sera_sync/schema.py` | `sdis2_published` in rawPayload.db, LWW on `link`; `publish_rows` upserts (rowid kept, so capture triggers see an update) |
| Local file | `core/sdis2_bridge.refresh`, `main.py` | At start and after a sync bringing `sdis2_published`: table -> `<SDISv2 data>/sdis2_published.json`. On the admin PC the file is taken into the table first (never when the file is missing) |
| Catalog | Tracker Dump -> Preferences -> "SDIS v2 catalog..." (admin only), `core/sdis2_bridge.CatalogHost` | The catalog web UI runs as a child process (`--sdis2-serve` frozen, `python -m tools.SDISv2 catalog serve` from source) on a free 127.0.0.1 port. The databases are encrypted, so the child never opens them: its Publish writes the local file and the app takes it into the synced table (watched every 2 s while it runs) |
| Frozen flags | `main.py` | `--sdis2-catalog` (catalog_process: ingest + build child), `--sdis2-serve` (the catalog UI). The local build spec bundles `tools/SDISv2` |

Tests: `tests/test_sdisv2_app_wiring.py`.

Privacy note: the published maxPage keeps 48-bit text hashes of nodes. A short structured value (a PAN)
could in principle be guessed from its hash, so the nodes the ledger calls **variable** are published with a
fixed marker instead (`published.MASKED_H`). Their hash only matched the client it came from. Checked on all
41 links of the pre-dev catalog (80 captures, every node read as a field): no variant changed and no node
read a different value; in 5 captures (3 links) a few nodes paired or stopped pairing when the very capture
the maxPage was built from is read again, which is what every other client's page already got. Nodes still
"unknown" (too few clients yet) keep their hash.

## Build order

The owner tests by deploying to the office PC for a few days; there is no shadow mode.

1. Part A with tests; one link live (ITR `itrStatus`, "every card" fields only) on the office PC.
2. Part B: the recorder writes changelogs; check the size and replay on a real office day.
3. Part C on the admin PC from the pushed corpus.
4. Part D: catalog UI, publishing, the synced table.
5. Fix 1 (key slot), then single-card picks; measure the cut-offs (fix 3) from the office captures.
6. Add links; Part E once every v1 field is re-picked.

## Open owner decisions

- How long changelog day files are kept on the admin PC once their sessions are in the ledger.
- Whether the catalog UI stays a local web page (127.0.0.1, per-run token) or is embedded in a Sera
  dialog.
- Captures still missing (progress.md section 8): the GST dashboard from a second client per browser,
  one client in two periods, the bank page from a second client.
