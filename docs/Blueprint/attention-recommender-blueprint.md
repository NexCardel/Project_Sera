# Sera Insights — attention recommender — blueprint

**Status:** proposed 2026-11-28; Parts A–G built 2026-12-05 (Part H, the extension card, later).
Code: `sera_db/insights.py` (tables, rank-up hook, backfill, "not applicable" marks), `core/insights/`
(periods, dataset, models, rank, learn, service, hook), `ui/os_assist/insights_card.py` and
`ui/dialogs/insights_dialog.py` (Tracker Dump → Preferences → Insights…). Tests: `tests/test_insights.py`.
The §10 questions were not answered before the build; the defaults used are listed under §10.

**In one line:** when staff use any autofill (SMTI, MECP, SCA, …), a compact card slides in under
the autofill card listing the few clients **on the same portal** that need attention now, worked out
by a learning analytics module from the office's past filing data.

| Piece | What it does | Part |
| :--- | :--- | :--- |
| Filing timeline | Keeps *when* each return moved Draft → Submitted → Verified, from now on, plus a backfill of the past | A |
| Dataset builder | Turns the history into one row per client × form × period with features and an outcome | B |
| Timing model | Predicts *when* a client normally files, so they are recommended at the right moment | C |
| Forgetting model | Estimates which clients tend to slip through the cracks | D |
| Ranking | Combines both into one ordered list per portal, each entry with its reasons | E |
| Learning loop | Back-test, monthly retrain, keep a new model only if it beats the old one, accuracy trend | F |
| Card | The OS Assist card under the autofill card, fed by a cache | G |
| Extension card | The same card inside the web page for the extension engine | H (later) |

---

## 0. Rules over everything

1. **Same portal only** *(user, 2026-11-28)*. The card lists only clients registered on the portal
   the autofill was for, so the screen is never flooded with widgets.
2. **Informational only** *(user, 2026-11-28)*. The card has no click action. It never fills,
   opens or launches anything. It closes with the autofill card it sits under.
3. **OS Assist first** *(user, 2026-11-28)*. The first card is a desktop `DockCard`. The
   extension's in-page card (Part H) comes after the OS card has proved itself.
4. **It must learn** *(user, 2026-11-28)*. Accuracy has to improve with more data and time, and
   that improvement must be measured on the office's own history, not assumed (Part F).
5. **Timing and forgetting are required** *(user, 2026-11-28)*: when a client should be
   recommended (Part C), and which clients tend to be forgotten (Part D).
6. **Never slow an autofill.** The autofill path only reads a ready cache. Training and scoring run
   in the background. A missing or stale cache means no card, never a wait.
7. **No secrets, ever.** Insights reads statuses, periods, dates, ARNs and client names. It never
   reads, holds or logs a password or a login ID, and the card shows no PAN, GSTIN or password.
8. **No AI service, no new dependency.** Statistics with numpy and pandas (both already in
   `requirements.txt`). Nothing leaves the PC.
9. **Every recommendation carries its reasons** in plain words (§E). A score with no reason
   shown is a bug.
10. **Additive schema and sync rules.** New tables follow `sera_db/schema.py`'s create-if-missing
    pattern. Any replicated table is registered with Sera Sync exactly as
    [../sera-sync.md](../sera-sync.md) requires (gid, merge mode, both databases' bookkeeping).

---

## 1. The whole plan on one page

```
  tracker_dump ─┐                                  LTT rules (deadlines,
  SRPF history ─┼─► Part A  filing_events ──┐       extensions, grace days)
  payload dates ┘   (timeline, replicated)  │                │
                                            ▼                ▼
  client_services ───────────────►  Part B  dataset: client × form × period
  audit_log (shared) ─────────────►         features + outcome (on time / late / missed / n.a.)
                                            │
                          ┌─────────────────┴─────────────────┐
                          ▼                                   ▼
                 Part C  timing model              Part D  forgetting model
                 (discrete-time hazard:            (P(slip) from past slips,
                  P(filed by day d))                attention, going quiet)
                          └─────────────────┬─────────────────┘
                                            ▼
                                   Part E  ranking per portal  ──►  cache (per PC)
                                            ▲                              │
                 Part F  back-test · monthly retrain · champion/challenger │
                         · accuracy trend  (admin PC trains, model replicated)
                                                                           ▼
     autofill (SMTI / MECP / SCA) ──► notify_autofill() ──► Part G  card under the autofill card
```

---

## 2. What the data can and cannot tell us today

Findings from the code (2026-11-28), and what each means for this plan.

| Fact | Where | Consequence |
| :--- | :--- | :--- |
| One `tracker_dump` row per dataset key. A new capture of the same return **deletes the old row and inserts a new one** with `created_at = now`. | `sera_db/tracker_dump.py`, `insert_tracker_dump` | The table holds only the *latest* capture time. When a return went Draft → Submitted → Verified is lost. → Part A. |
| SRPF containers append each capture to `filing_history`, but they are **local per PC** and rebuilt from replicated tracker rows. | `sera_db/srpf.py` | A partial timeline exists on each PC, different per PC. Usable for backfill only. |
| SGT rows carry `filing_date` in the payload: the portal's own date when read, otherwise the capture time. | `core/sgt/engine/rows.py` | The best source for *when it was filed*, but read-from-portal and capture-time values must be told apart. |
| An ITR acknowledgement number ends in its filing date (DDMMYY). | `core/sgt/specs/toolbox.py` | An exact filing date for every ITR with an ack, past rows included. |
| `audit_log` is replicated from every PC and records `autofill`, `autofill_extension`, `manual_assist`, `manual_copy`, `sca_autofill`, `view`, … per client and service. | `sera_db/audit_backup.py`, `sera_sync/apply.py` | The office-wide attention signal (Part D). |
| `client_activity_stats` / `client_recent_activity` are **local only**. | data-model.md | Not used: they differ per PC. |
| The Filing-status strip already works out, per client and form, the current period, the client's cadence (monthly, quarterly, yearly) and the best status per period, GSTIN by GSTIN. | `core/drs/strip.py` `build_filing_strips` | Reused for "where is this client now". The period logic is not rewritten. |
| The LTT engine turns admin rules into deadlines: anchor + gap, grace days, overrides for extensions, holidays, month-end. | `core/ltt/engine.py`, `core/ltt/rules.py` | The one source of deadlines. Insights never keeps its own due-date table. |
| The status ladder: Not Submitted 0 → Submitted 2 → Submitted (Not Verified) 3 → Submitted & Verified 4 → Processed 5. | `core/vsdc/vsdc_assembler.get_status_rank` | Outcome labels and "stuck" states are defined on this ladder only. |
| The strip already has a "Not Applicable" level. | `core/drs/strip.py` | Reused so a closed business or a dropped form is not "forgotten" forever (§D.3). |

---

## Part A — Filing timeline (`filing_events`)

**What is wrong:** the time a return reached each status is overwritten (§2).

**What changes:**

1. New table `filing_events` in `rawPayload.db`, **append-only, replicated** (same merge mode as
   `audit_log`):

   | Column | Meaning |
   | :--- | :--- |
   | `gid` | Sync id |
   | `dataset_key` | The return (`PORTAL:ID:FORM:PERIOD[:PREF]`) |
   | `client_id` | Matched client or NULL (re-linked like tracker rows) |
   | `rank` | Status rank on the ladder (0–5) |
   | `at` | When that rank was reached |
   | `at_source` | `portal` (date read from the portal), `ack` (from the ITR ack), `capture` (capture time), `backfill_*` |
   | `pc` | The PC that wrote it |

2. Written from `insert_tracker_dump` **only when a return's rank goes up** (the first time a
   dataset reaches rank 2, 3, 4 or 5) and the first time a dataset appears at rank 0 (work
   started). A repeat capture at the same rank writes nothing. Never written for
   `SGT_sdis_info` or `VSDC247_verify` rows. Failure to write an event never stops the tracker row
   being written.
3. **Backfill once** (admin PC, then replicated). Sources, best first: the ITR ack date →
   a portal-read `filing_date` → the earliest capture of that rank in any SRPF `filing_history` →
   the surviving `created_at`. Each event records which source it came from in `at_source`, so the
   models can weight or exclude the weak ones.
4. **Capture gaps are not filings.** A return with no event at all for a period is recorded in the
   dataset as `unknown`, not as `missed` (§B), until the period is closed *and* other clients on
   the same portal were captured in that period (proof that capture was working).

---

## Part B — Dataset builder (`core/insights/dataset.py`)

One row per **client × form × period** for every client registered on a service that files that
form, rebuilt from the database in the background.

**Keys and context:** client, form (canonical, as the strip), period end, cadence, GSTINs counted,
deadline (from LTT, with extensions), period close (deadline + LTT grace days).

**Features** (all computed *as of* a reference day, so the same code feeds training and live
scoring with no leakage from the future):

| Group | Features |
| :--- | :--- |
| Now | current rank; days since work started; days to deadline (negative when past) |
| Own pace | median and spread of the client's filing day relative to the deadline over past periods; number of past periods; trend (getting later or earlier) |
| Own record | share of past periods late; share missed; longest run filed on time; periods since the last late one |
| Attention | autofill / assist / view events for this client in this period and the last 3 (from `audit_log`); days since anyone touched the client |
| Cohort | share of the portal's clients already filed for this period by today; this client's position in that order in past periods |
| Shape | cadence changes; gaps in history; number of forms the client files; nil-return history where the payload shows it |
| ITR only | days left in the 30-day e-verification window after submission |

**Outcome** for a closed period: `on_time` (rank ≥ 2 by the deadline), `late` (rank ≥ 2 after the
deadline, inside or after grace), `missed` (never reached rank 2 and capture was working),
`not_applicable` (marked by staff, §D.3), `unknown` (capture gap, §A.4). `unknown` and
`not_applicable` rows are left out of training.

---

## Part C — Timing model: *when* to recommend

**Method:** a discrete-time hazard model (survival analysis). For each open client × form ×
period and each day *d* of the period, it estimates the chance the return is filed on day *d*
given it has not been filed before. Fitted as a logistic regression on client-period-day rows,
in numpy. The cumulative curve gives **P(filed by day d)** for this client.

**Personal pace with shrinkage.** Each client's own pace is pulled towards the office average for
that form, more strongly the less history the client has (empirical Bayes). A new client behaves
like the office average. A client with two years of monthly GST history is judged almost entirely
on their own pattern. Accuracy therefore improves per client as their history grows.

**When the client enters the list (the recommendation window):**

- opens when the client's own P(filed by today) — what *should* have happened by now at their
  normal pace — passes an opening threshold, *or* the deadline is within a lead time, whichever is
  first;
- urgency rises as they fall behind their own pace: the gap between P(should have filed by today)
  and "still not filed";
- closes when the return reaches rank 2 (then a separate "verify" entry may open for ITR at rank
  3 while the 30-day window runs) or the period closes.

Thresholds and lead time are learned in Part F, not hand-set. Their starting values are listed
in §10.

**Annual forms** (ITR) give one example per client per year, so their timing leans on the office
average and the deadline until enough years exist. That is expected and shown in the accuracy
report per form.

---

## Part D — Forgetting model: who tends to be forgotten

**What it estimates:** P(slip). This is the chance this client × form ends up late or missed
*although* the office as a whole was on time. It is not the same as "always late": a client who
files late every month on purpose is predictable, not forgotten.

**Signals** (from Part B): past slips weighted by recency; low attention (few autofills or views
compared with similar clients); going quiet (no activity this period while the portal cohort is
moving); irregular history (gaps, cadence switches); small or nil-return clients if the history
shows they are pushed back.

**Method:** a logistic regression on closed periods, labels = slipped / not slipped, with the same
shrinkage for clients with little history.

**D.3 Not applicable.** A client who no longer files a form, has closed, or moved to another firm
would look forgotten forever. Staff mark client × form as *Not applicable from period X* (reusing
the strip's existing "Not Applicable" level). The mark is replicated, and it removes that pair from
the recommendations and from training. Where the mark is set (Client Detail, the strip's chip
menu) is decided in Part G's work package.

---

## Part E — Ranking (`core/insights/rank.py`)

For each portal (service), every open client × form × period gets:

```
priority = urgency(timing, deadline)  ×  (1 + forget_weight · P(slip))
```

Both weights are fitted in Part F. A client appears once per portal (their most urgent form). The
client just autofilled is left out. The card shows at most `insights_card_max` entries (default 4).

**Reasons** come from the parts that pushed the score up, at most two per entry, for example:

- `GSTR-3B Oct 26 not captured · due in 3 days`
- `usually filed by the 12th · now 4 days behind`
- `often missed · no activity this month`
- `ITR submitted, not e-verified · 6 days left`

---

## Part F — Learning loop

1. **Back-test on history.** For every closed period, replay day by day using only data available
   that day (Part B's *as of* rule). Measures, per form and overall:
   - **ranking quality:** of the clients that ended late or missed, how many were in the top *k*
     of their portal list *n* days before the deadline (recall@k), and precision@k;
   - **timing quality:** how many days before the deadline (or before their own slip) the client
     first entered the list; how often a client was listed long before they needed to be (too-early
     rate);
   - **calibration** of P(slip): predicted versus actual slip rate in bands.
2. **Monthly retrain, champion / challenger.** After each period closes, a challenger is trained on
   all history up to that period and scored on the newest closed period it has not seen. It
   replaces the champion only if it is at least as good on the main measure (recall@k at 5 days
   before deadline) and not worse on calibration. The decision and both scores are recorded.
3. **Recent data counts more.** Older periods are down-weighted, so the models follow changes such
   as new staff, extended deadlines or a client switching cadence.
4. **Where it runs.** The **admin PC** trains, as Sera Distill's mining does. The model (weights,
   shrinkage parameters, thresholds, version, scores) is stored as JSON in `app_settings` key
   `insights_model`, so every PC scores with the same model. Every PC builds its own dataset and
   cache from the replicated data.
5. **Accuracy trend.** A small report (Tracker Dump → Tools → Insights) shows the measures per month
   and per form, the champion's version, and when it last changed. This is how rule 4 (§0) is
   checked.
6. **Before any card appears** the back-test must beat a simple baseline (rank by days to deadline,
   then by "not captured") on the office's real data. If it does not, Part G waits.

---

## Part G — The OS Assist card

1. **One hook.** `core/insights/hook.notify_autofill(kind, client_id, service_id)` is called
   where those autofills are already audit-logged: Client Detail's `autofill`,
   `autofill_extension`, `manual_assist` and `manual_copy`, and SCA's `sca_autofill`
   (`core/os_assist/sca_engine.py`). It reads the cache and returns immediately.
2. **The card.** `ui/os_assist/insights_card.py`, a `DockCard` subclass. It docks **directly
   under** the autofill card it belongs to and follows it, which needs a small "dock below card X"
   option in `dock_card.py`. It slides in after the autofill card, has no buttons other than ✕,
   holds no secrets, and is dismissed together with its autofill card.
3. **Nothing to show, no card.** An empty list, a cold cache or a portal with no model coverage
   shows nothing.
4. **Settings** (office-wide `app_settings`): `insights_enabled` (default off until Part F step 6
   passes), `insights_card_max`.

## Part H — Extension card (later)

The same list sent over the WebSocket bridge (`ui/ws_bridge.py`) and drawn under the extension's
SMTI / MECP card in both `sera_extension/` and `sera_extension_firefox/`, identically. Planned in
its own blueprint once Part G is in use.

---

## 9. Work packages

| WP | Parts | Done when |
| :--- | :--- | :--- |
| 1 | A | `filing_events` written on rank-ups, replicated, backfilled; tests for rank-up only, no secrets, sync registration |
| 2 | B | Dataset builds from a test database; the *as of* rule is tested (no feature uses data after its day) |
| 3 | C, D, E | Models fit on fixtures; ranking and reasons tested |
| 4 | F | Back-test report on the real office data; baseline comparison; monthly retrain and champion/challenger |
| 5 | G | Hook, card under SMTI / MECP / SCA, settings; card never delays the autofill (timed test) |
| — | H | Separate blueprint |

WP 1 can start at once: every month it runs before WP 4 is one more month of exact timeline data.

---

## 10. Open questions for the user

1. **Starting thresholds** before Part F has tuned them: open the window when P(should have filed)
   ≥ 0.5, or 7 days before the deadline? Card size 4?
2. **Who can mark "Not applicable"** (§D.3): any staff, or admin only?
3. **Accuracy bar for switching the card on** (Part F step 6): beat the baseline by any margin, or
   by a set amount?
4. **Per-staff view:** should the list ever be filtered to the clients the current staff member
   usually handles (from `audit_log` actors), or stay portal-wide?

**Defaults used in the build (2026-12-05), until the user decides otherwise:**

1. Starting thresholds: open at P ≥ 0.5 or 7 days before the deadline, card size 4. The monthly
   retrain then tunes threshold (0.3 / 0.5 / 0.7), lead (3 / 5 / 7 / 10 days) and forget weight.
2. Any staff member can mark "Not applicable" (Insights window). Not yet on the strip's chip menu.
3. The card shows (`insights_enabled` = `auto`) once the model beats the baseline by any margin
   on the month it was not trained on (`insights_min_gain`, default 0). It can be forced on or off.
4. The list stays portal-wide; no per-staff filter.

Measures chosen in the build: the main measure is recall@10 five days before the deadline (§F1);
a period closes 30 days after its deadline (`insights_grace_days`); a "slip" counts only when most
of the office filed that period on time.
