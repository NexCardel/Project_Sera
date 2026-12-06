# 9. Sera Distill (SDIS)

> **Retired from the app 2026-12-06.** The Distill dialog, the miner (`--sdis-mine`,
> `mine_process.py`, `miner_client.py`) and spec drafting are gone; SDISv2
> ([blueprint](Blueprint/sdis-v2-production-blueprint.md)) picks fields instead. Still in use: the
> containers (Tracker dump → Tools → SDIS containers…), the `sdis_fields` specs already registered
> (written to `sdis_fields.json` by `core/sdis/register.py`), and the shared helpers (`keys`, `config`,
> `recorder`, `excavator` / `transfer`, `identity`, `labels`, `tables`, `portals`, the ARN fixer). The
> mining modules stay only for `tools/pre_dev/class_diff`. The text below describes v1 as it was.

Sera Distill learns which values on a portal page are **data** (they differ per client) and which
are **template** (labels, menus, notices), by comparing the same page across many clients. The
admin then names and registers the datapoints worth keeping, and **SGT starts capturing them on
every PC** — no code change. Package: `core/sdis/`. Data lives in `data_dir()` =
`%USERPROFILE%\AmanAssociates_Sera\sdis` (admin PC) and is never logged.

```
staff PCs                               admin PC
SGT read ─► recorder ─► sdis_capture/   ─► excavator push (mTLS 49159) ─► sdis/corpus/<device>/
                                                                       + its own sdis_capture/
                                        Find datapoints (mining child process)
                                          sources → link_map → memory → labels/relevance/classes
                                        Distill… dialog: decide, label, register
                                          ─► sdis_fields / sdis_decisions / sdis_mcl / sdis_config (synced)
every PC: sdis_fields.json + sdis_containers.json ─► SGT spec loader + containers
```

## 1. Recording — `recorder.py` (Part K)

Setting: *Record pages for Sera Distill (SDIS)* (`sdis_record`, on by default). SGT offers every
page its change gate let through; the recorder keeps a size-1 slot (a newer page replaces one not
yet taken), reads the page's **raw-view** node tree (parents, screen boxes, ids, classes, aria —
never a password box's value) with its own UIA object, and writes one JSON line per page to
`sdis_capture\sdis_YYYY-MM-DD.jsonl`:

```
{v: 1, ts, started, session, portal, url, link, title, browser, docs}
```

Reads over 1.5 s or with no nodes are dropped. The folder is capped at 500 MB.

## 2. Transfer — `excavator.py`, `transfer.py` (Part P)

On its own timer (a sync event only nudges it): a staff PC pushes finished files (never today's) to
the admin PC over Sera Sync's mutual-TLS transport — `sdis_push` manifest with SHA-256s, chunk
frames, `sdis_ack`. The admin stores them in `sdis\corpus\<peer device id>\` and acks only files
whose hash matches; the staff PC deletes exactly the acked files. Admin unknown or unreachable →
files are **parked**, with a live line in the Sera Sync panel; retries at 1, 2, 5, then every 15
minutes. The admin PC mines its own folder in place.

## 3. Mining — "Find datapoints" (Part O)

Run from the Distill dialog. `miner_client.py` starts a child process
(`<exe> --sdis-mine --captures <folder> --state <file>`, `mine_process.py`) that prints JSON
progress lines; cancel kills it, and nothing is lost because `mine()` saves its state after every
client map (`store.py` → `sdis\memory.json.gz`). Mining is incremental: unchanged files are not
opened, only new snapshots are taken.

Pipeline (pure functions; nothing knows any portal's wording):

| Module | Step |
|--------|------|
| `sources.py` | Recorder lines → (stamp, session, page link, read) |
| `keys.py` | A structural **key** for every node: `D2 / Group.container[1] / Group.card[2] / Text[2]` (type, `#id`, `.classes`, `[n]` per parent). Also the short-ID form used by the SCA UID picker. |
| `links.py` | Page links that carry client values (`/returns/2026-27/…`, `#/auth/ARN123`) are masked to `{v}` so every client's page is the same link (Part N). |
| `identity.py` | Who the client of a session is (SGT session id + PAN/GSTIN fingerprints, Part D). |
| `align.py` | Pair two pages' elements like a text diff: anchors (same shape + same text, in order), then shape-only pairing between anchors. |
| `link_map.py` | One map per client per page link: every node ever read, merged by alignment, with distinct values and the reads that brought new parts (**events**: a popup, a submission message). |
| `screens.py` | Tell different screens on one link apart by rarity-weighted matching (Part G). |
| `memory.py` | Every client's map of a link folded into the link's **memory**: fixed / variable / semi-variable / furniture / … per node. |
| `noise.py` | Rotating banners, day-by-day changes, furniture heuristics, carousel positions (Part C). |
| `labels.py` | Value types (period, label, sentence, amount, …) and composites. |
| `relevance.py` | Rank datapoints by how many clients show them (one client = one vote) and slot-type consistency (Part J). |
| `classes.py` | Suggest a class per datapoint: **profile** (same on every observation), **dataset** (differs between a client's periods, same within one), **info** (Part S.1). |
| `tables.py` | Rebuild real tables (rows × columns, spans, headers) from screen boxes, and render them back as text/HTML for checking. |

## 4. The Distill dialog — `ui/dialogs/sdis_dialog.py`

Tracker Dump → Tools → **Distill…**, admin PC only, non-modal. Shows the datapoints found (pages as
collapsible children), a **Please check** list, and the containers panel. Decisions are saved at
once to the synced tables (`core/sdis/distill.py` holds the logic):

| Decision row signature | Meaning |
|------------------------|---------|
| `label|<key>` | The name the admin gave a datapoint |
| `move|<key>` | Put it in another class (profile / dataset / info) |
| `dismiss|<key>` | Never list it again |
| `reg|<key>` | Registered as this `sdis_mcl` field |
| `va|<json>` | A variable-alignment text: keep = data, reject = template |

Decisions are fed back into the mining state, so the next run honours them.

## 5. Registering — `register.py` (Part Q)

`draft_spec()` drafts an SGT field spec from the datapoint (label, value type, masked value shapes
— letters → `A`, digits → `9`; no values). The row goes into `sdis_fields`; every PC rewrites
`sdis_fields.json`, which SGT's spec store loads third. A Profile-builder field becomes a latching
`profile` spec; a dataset or Others field becomes a `current_dataset` spec whose hits go to the
SDIS **containers**, never to SGT's own dataset. Fields are never deleted — retiring is a status
update, so it reaches every PC.

## 6. Containers — `config.py`, `core/sgt/containers.py`, `ui/dialogs/sdis_containers_dialog.py`

The containers document (`sdis_containers.json`, built-in file empty, office copy in the synced
`sdis_config` row) defines dataset containers (one instance per client, form and period), the
Profile builder and Others, and **completion levels** (names and thresholds live only in the file).
Every edit is checked; a refused document keeps the last good one running. Inside SGT, container
values ride on the session's tracker rows, or on a carrier row (`SGT_sdis_info`) when there is no
dataset row; Client Detail shows them under **Portal values**.

## Portals — `portals.py` (Part T)

The built-in Income Tax and GST Portal plus every portal registered from a service's login link
(`scope.service_domains()`). The same list names SDIS containers and the scope gate's extra hosts.

## The ARN fixer — `arn_fixer.py`, `arn_autofix.py`, `tools/mr_fixer.py`

SGT can (rarely) write a GST filing as a row that holds only an ARN — no client, form or period.
The fixer finds those rows, looks their client, form and period up in the SDIS corpus, and fixes them
the way SGT would.

- **Automatic** (`arn_autofix.py`, Options → General → *Run the ARN fixer automatically*): a few
  seconds after start-up on the admin PC (or a stand-alone PC), once. Only results that come out
  `sure` are applied; rows younger than a minimum age are left for a live SGT session. Every run
  that changes anything writes a full report and an undo file to `sdis\mr_fixer\`. A file named
  `disabled` in that folder turns it off.
- **By hand**: `python tools/mr_fixer.py scan | report | apply <report.csv> | undo <report.csv>`
  (apply/undo refuse while Sera is open).
- `tools/inject_unknown_gst_arn.py` makes synthetic failed rows for testing.

Plan documents: `docs/design/sdis/sdis-blueprint.md` (all Parts), `docs/design/gst_arn_recovery/`.
