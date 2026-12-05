# SDISv2 in production: from pre-dev pieces to the app

Status: proposed 2026-12-05. Nothing here is built in `core/` yet. The pieces are pre-dev tools in
`tools/pre_dev/class_diff/`; their history and measurements are in
[docs/sdis_experiments/progress.md](../../docs/sdis_experiments/progress.md) (sections 6.9 to 6.11).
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

- The recorder writes changelog lines (`ChangelogWriter`: one line per read, a cut-off last line
  skipped, a restart carries on) instead of full reads. The day file name and the push (Part P) stay.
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
