# SDIS rework experiments: progress and open problems

Last updated: 2026-12-01 (the catalog, every link of every portal: section 6.11.8). Before that: 2026-12-01
(serial cards prototype: section 6.11.6). Before that: 2026-11-29 (maxPage
built as a pre-dev tool: section 6.11.5). Before that: 2026-11-28
(experiment 6, pairing by position vs serial order: section 6.10; the maxPage concept: section 6.11). Before that: 2026-11-25 (card match, match groups and group decode; the page map and comp page pages;
the changelog; page diff and client diff; the arrangement experiment removed: section 6.9). Before that:
2026-11-13 (experiment 5, the three finders run on the recorder corpus: section 6.8, not yet reviewed by
the owner); 2026-10-17 (experiment 4, container shapes over the whole page,
plus the table and geometry measurements: section 6.7). This file is written to be read **on its own**: it does not assume access to the
repository. File names are given only so that the owner can find things; a reader does not need to open
them. It holds no client values (counts, shapes and pixel numbers only).

If you are a consultant reading this: section 9 says what we want from you. The full design report for
experiment 3 (`cards-solution.md`, about 500 lines) may be uploaded alongside this file. Section 6 gives
the parts of it that matter here.

## 1. Background

**Sera** is a desktop app (Windows, Python) for a tax-practice office in India. Staff work on government
portals in an ordinary browser (Edge, Chrome or Firefox). These are the Income Tax e-filing portal (ITR)
and the GST portal, each holding the pages of many clients. Sera watches what is on screen and records the
datapoints of each client: return filed, acknowledgement number, filing date, status, and so on.

**How a page is read.** Sera reads the browser through **Windows UI Automation (UIA)**, not the HTML. A
UIA read is a tree of elements. Each element has a type (Group, Text, Hyperlink, Button, Edit, ComboBox,
Image, ListItem, Table, Tab and so on), a name (its text), an automation id, a class, and a **screen box**
(left, top, width, height in pixels). UIA is not the DOM:
- browsers drop or add wrapper elements differently (Chrome, Edge and Firefox give different trees for the same page);
- a parent's name is often its children's texts joined;
- there is no reliable "this is a table header" flag;
- background tabs can be exposed as well (handled elsewhere).

**SDIS ("Sera Distill")** is the engine meant to find a portal's datapoints by itself, so that nobody
has to hand-write a field spec for every page. The idea is **differential analysis**: compare the same
page (same link) across different clients. Text that is the same for every client is the template (labels,
furniture); text that differs is data. The owner then picks datapoints in a dialog. The datapoints are
ranked by plain maths and statistics.

**Capture.** While a page is open, Sera takes a UIA read about every second (a snapshot). A capture is all
the snapshots of one visit to one page. In experiment 1 the snapshots of a capture are merged into one
**comp page** (section 3).

## 2. The owner's rules (hard constraints on any solution)

1. **Fix the kind, not the case.** The code knows no portal, class name, wording, language or browser.
   Shapes, boxes, texts and counts only. A fix must work for every portal, not just the page in front of us.
2. **No AI, no machine learning, no cloud.** Plain maths and statistics: counting, voting, distances, alignment.
3. **No quick heuristics.** Every cut-off is **measured** on real captures with a stated rule. The usual
   rule is the middle of the widest empty gap in a histogram. If a measurement shows no clear separation,
   the method says so and refuses to pick a number. Patches such as "same value type + has a letter or
   digit" were rejected and reverted.
4. **Deterministic.** The same input always gives the same output.
5. **Prove it on real captures.** No engineered corpora, and "feed it more clients" does not count as a
   proof. Fictional test fixtures are allowed for cases the real captures lack, but they were designed by
   the same AI that wrote the method (a known weakness, P21).
6. **Privacy.** Production must not store client values. Reports and logs hold counts and shapes only.
7. Experiments are **pre-development tools** (`tools/pre_dev/class_diff/`). The production engine
   (`core/sdis/`) is not changed by them.

## 3. Experiments so far

| # | Experiment | What it does | State |
|---|---|---|---|
| 1 | **Comp page** | All snapshots of one capture are merged into one page. An anchor page is fixed once the loaded page sits still for a poll. Nodes that appear later are attached at the end, and nodes that leave keep `present = false`. Every node keeps the list of values it showed (`values`). | Built, committed (2026-10-07) |
| – | **UIA renderer** | Draws a raw UIA read as an HTML page from the screen boxes only, so a person can see what the engine sees. Pre-dev tool only. | Built |
| 2 | **Cards and rows, tree method** | In the UIA tree, siblings are grouped by likeness: Jaccard similarity of their element-type signatures ≥ θ. Each group is cut into slots, cards are paired across clients by a name slot, and lists are compared by template. | Built, reviewed and fixed 2026-10-11 |
| 3 | **Arrangement ("packing pattern")** | Ignores the tree. The leaf elements and the direction from each leaf to the next form a string, and repeats in that string are the cards. | Designed and prototyped 2026-10-12/15. **Built 2026-10-16** (WP1–WP5, pre-dev). Works on the ITR cards; **finds no tiles on the real GST dashboard**. See section 6.6. **Removed 2026-11-25** (section 6.9.5). |
| 4 | **Container shapes / record sets from boxes** | Every container outlined; record sets are lined-up boxes whose contents match. | Built 2026-10-17, record set rule changed 2026-11-16. Section 6.7. |
| 5 | **The three finders on the recorder corpus** | Shape, tree and arrangement run on 17,609 production reads. | Run 2026-11-13. Section 6.8. |
| – | **Card match, groups, decode** | Compares the cards of a record set node by node; groups and generalizes them. | Built 2026-11-16 to 11-25. Section 6.9.1. |
| – | **Page map, comp page pages, changelog** | A comp page over time; one link showing several screens; reads stored as diffs. | Built 2026-11-19 to 11-24. Sections 6.9.2-6.9.3. |
| – | **Page diff, client diff, page structure file** | The same link for two clients: what differs, and why. | Built 2026-11-25. Section 6.9.4. |
| 6 | **Position vs serial pairing** | Two clients' nodes paired by boxes, by order, or both, scored on blinded sure pairs. | Run 2026-11-26. Section 6.10. |

Pre-dev tests (2026-11-25): 156 test functions in 11 files (`tests/test_class_diff_*.py`). Not run for
this note. The October count was 71 pass (cards 29, render 16, align 26), with one cards test failing for
an unrelated reason (P-X1, section 7).

**What a comp page node holds** (the input to every method): `id`, `parent`, `depth`, `type`, `text`,
`key` (an 8-character ID of a path such as `Group[2]/Text[1]`, with sibling counters; since 28 Nov the
path itself sits once in the file's `paths` table and `keys.path_of(key)` gives it back), `loose` (the
path with element types only),
`cls`, `values` (every text it showed), `present`, `left` / `came_back` (snapshot counts), and the raw
UIA fields (`rect` = screen box, automation `id`, `role`, `aria`, and so on).

## 4. Measured values

- **θ = 0.4167** (experiment 2, sibling likeness cut-off). Over 15 real files, the widest empty gap is
  0.33 to 0.50, and θ is its middle.
- **ρ not set** (experiment 2, name-recurrence cut-off). Per slot, r is the share of one page's texts that
  also appear on another client's page. On today's captures r comes out only as 0.00, 0.50 or 1.00. That
  gives two equal gaps, and the widest-gap rule picks nothing.
- Experiment 3 (from two ITR pages, **provisional**):
  - same-line vertical overlap: empty band 0 to 8 px, cut-off **4 px**;
  - same-column |dx|: empty band 1 to 10 px, cut-off **5 px**;
  - edits per period token between card members: true members ≤ 0.037, nearest false candidate 0.333,
    cut-off **0.185**.
- Experiment 3 as built, re-measured 2026-10-16 on six captures (three ITR, two GST dashboards, one GSTR-1
  summary page):
  - edits per token: gap 0.037 to 0.250, cut-off **0.14**;
  - the empty bands narrowed to overlap (0, 5) px and dx (1, 6) px. The 4 px and 5 px cut-offs still lie
    inside but are no longer the middles (2.5 and 3.5). Re-measuring them is an open owner decision.

## 5. Problems (bugs) from the cards and rows work

Status codes: ✅ fixed and stays fixed · 🟡 solved in the experiment 3 design, still to be confirmed on
real captures · ❌ open.

| # | Problem | Seen on | Status |
|---|---|---|---|
| 1 | The IFF tile was paired with the GSTR-1 tile. A shared description text became an anchor, and the tiles' insides were then paired by position. | GST returns dashboard | ✅ cards are paired by name text only |
| 2 | Groups at the document's top level were never checked | GST dashboard, Chrome | ✅ (exp. 3 has no tree at all) |
| 3 | One CSS class (`disableClick`) made one tile unlike the other tiles | GST dashboard, Chrome | ✅ element types only, classes never read |
| 4 | Table cells were grouped as fake cards | GSTR-1 B2B | ✅ a Table is handled by a separate table extractor |
| 5 | Two unrelated groups shared one "identity" and blocked each other | GST dashboard | ✅ each group is paired once |
| 6 | Client labels were guessed by hand, and the same client's values were counted as names | ρ measuring | ✅ client identity (PAN/GSTIN) read from the page |
| 7 | Firefox: the GSTR-1 tile has no wrapper element, so its parts lie loose and the tree method misses it | GST dashboard, Firefox | 🟡 exp. 3 ignores wrappers. On a Firefox-shaped fixture, tree method 3 of 5 tiles, arrangement 5 of 5. ❌ **Real Firefox dashboard (2026-10-16): the arrangement finds no tile at all** (section 6.6). The tree finds 4 tiles in one group and 3 more elsewhere. |
| 8 | Firefox: the GSTR-1A tile has an extra inner Group, so its likeness drops below θ and it is missed | GST dashboard, Firefox | ❌ same as 7: solved on the fixture, not on the real page |
| 9 | Four unrelated single-text boxes were grouped as cards by type likeness | GST dashboard | 🟡 a one-leaf period is never a group. On the real dashboards the arrangement forms only small 2- to 4-leaf groups; whether those are real has not been checked by eye. |
| 10 | Field rows inside a card were paired with another card's field rows, and every value was reported twice. Of 8 inner-group pairs, **7 joined rows of different cards.** | ITR filed returns, Edge | 🟡 nested groups are compared only inside their paired card. Prototype on the real pair: 4 card pairs, 80 fixed + 28 variable slots, each value once. |
| 11 | Label vs value is guessed from shape (`variable_alignment`): 5 false alarms on the ITR pair, all short status words | since 10-07 | 🟡 **inside groups only.** A value's label is the nearest constant ("label") slot before it in the card. The direction is recorded: right of the label for field rows, below it for the status column and the timeline. **Outside groups: still open.** |
| 12 | Chrome and Firefox trees differ, so comparing across browsers breaks | Firefox vs Chrome | 🟡 the leaf token strings are identical across Edge, Chrome and Firefox on a fixture (0 edits), while boxes move by up to 12 px. A text that wraps in one browser and not the other is still a risk. Not testable on the real dashboard while no tiles are found there. |
| 13 | ρ cannot be chosen, and r drops when one client has fewer cards | ρ measuring | ❌ **reframed.** r is replaced by a corpus-wide recurrence R per slot (section 6.4). Its cut-off needs ≥ 3 captures per link (clients × periods), which we do not have. Until then cards are compared as lists. |
| 14 | A tie between two name-slot candidates (description vs code) was broken by sort order | GST dashboard | 🟡 the earliest position in the card wins |
| 15 | Hover-opened menus and popups get into reads | GST dashboard render | ❌ nodes that came and left are dropped, but a popup open for the whole capture still gets in. Needs a visibility signal in the read. |
| 16 | The rendered page is very wide (one element outside the visible area) | GST dashboard render | ❌ renderer issue only. Cut to the visible area. |
| 17 | Ticking text (a live clock or counter) keeps every snapshot | ITR status | ❌ handled, not decided. A leaf that showed 2+ values is flagged `ticking` and is never a name. Whether snapshots are kept at all is the owner's call (P-X2). |

## 6. Experiment 3: the arrangement method (the design under review)

### 6.1 The idea (owner's)

Take the leaf elements and their screen boxes. Write down, for each leaf, its kind and where the next
leaf sits relative to it. Elements held together by a **repeating arrangement** form one card or row.
Nesting falls out by itself: small repeats sit inside big ones. Two clients are then compared top-down,
by arrangement (directions and order, not pixels): cards are paired by their name text, and fields by
their place in the matched card. Known limit: two cards with identical layouts (IFF vs GSTR-1) can only
be told apart by their name text.

### 6.2 The method, as designed and prototyped

1. **Leaves** are nodes that have a text, or whose type is Button, Edit, ComboBox, CheckBox, RadioButton
   or Image. The box must have positive width and height, and on a comp page the node must be `present`.
   Document (DOM) order is kept. Each Table becomes one leaf.
2. **Token** = (element type, step to the next leaf). The step is one of nine directions taken from the
   boxes:
   - same line: `R`, `L` or `O` (overlapping). "Same line" means the vertical overlap is more than OVL px;
   - other line: `D` or `U`, plus `L` or `R` when the left edges differ by more than TOLX px.
3. **Runs** are tandem repeats of the token string, with period ≥ 2. When members are compared, the
   **last token's step is left free**: it points out of the member, and without this a 2-card page never repeats.
4. Members may differ by a few edits per period token (E). This lets a card with one optional extra
   link still join the run.
5. **Phase**: `ABC ABC` is also `BCA BCA`, so a repeat has no natural start. The rotation with the
   smallest total member-box area is taken. Likeness cannot decide it: a window shifted by one leaf still
   matches 26 of 27 tokens.
6. **Nesting**: a run inside one member of another run is nested in it. The **label witness** sets the
   period. It is the smallest multiple of rows at which some position shows the same text in every
   member. This merges rows into the cards they belong to.
7. **Slots** = positions in the period. Each slot gets a role across the members: `label` (same text in
   every member), `distinct`, `mixed`, `look` (no text) or `ticking`.
8. **Kind** of a group:
   - `cards` when a slot is a name (section 6.4);
   - otherwise `list` when the member count varies;
   - otherwise `fields`.
9. **Comparing two pages**:
   - groups are paired by period likeness;
   - cards by equal name text, fields by place, lists by template and counts;
   - nested groups only inside the paired member;
   - everything outside groups goes through the existing sequence alignment;
   - every value is reported once.
10. The tree method is retired as the finder and kept only as a "does the tree agree" column.

### 6.3 Results on the real captures

The only real captures in this experiment are two ITR "View Filed Returns" pages, both in Edge, from two
clients.
- One page has 497 nodes and 205 leaves. The method finds **5 cards of 27 leaves**, each with 5 nested
  field rows and a 3-step timeline.
- The other page has 429 nodes and 179 leaves. It finds **4 cards** of 27, 28, 27 and 27 leaves: one card
  has an optional extra link, which breaks the exact repeat. Edit tolerance and phase recover it.
- Cost: 11 to 21 ms per page in plain Python.

A wrapped text changes the UIA tree (an extra Group level) but not the leaf sequence. That is why
experiment 2 split the timeline slots and experiment 3 does not.

### 6.4 What replaces ρ

For each slot, over all captures of the link (all clients, all periods):

    R = 1 − (distinct texts − members of the largest capture) / (occurrences − members of the largest capture)

R is 1 when the slot's vocabulary is closed (the same names on every capture) and 0 when every capture
brings new texts. It does not depend on which page is "this" one. On the ITR pair the card title slot has
R = 1.00, one slot 0.25, and five slots 0.00. The cut-off on R can only be measured once ≥ 3 captures per
link exist. Until then the name slot is `unknown` and cards are compared as a list.

### 6.5 Risks the design itself names

- Identical layouts with different meaning can only be separated by name text. With one client or one
  period there is no recurrence, so nothing is paired.
- A text that wraps differently between browsers or clients turns an R step into a D step and breaks a
  token. One token in a 27-leaf card is within tolerance; one token in a 2-leaf row is not. **Lists of
  short rows are the exposed case.**
- Two different groups with the same period side by side would merge into one run. Gaps between blocks
  (110+ px, against 0 to 20 px inside a block) could split them, but this is not built.
- Anonymous rows (no label) with an optional leaf: a wrong phase can win. This is untested.
- A list of single values (period 1, for example one ARN per line) is never a group. It falls back to
  sequence alignment and its known limit (P15).
- A list whose rows all share one value makes that value a `label`.
- DOM order is not screen order when a portal places a column out of order (a sticky side panel first in
  the DOM). Runs still form, but "nearest label before the value" can point at the wrong label.
- All cut-offs (OVL 4 px, TOLX 5 px, E 0.185) come from **two pages of one portal in one browser.**

### 6.6 Built, and run on new real captures (2026-10-16)

The method was built as a pre-dev tool (`arrange.py`, with `compare.py --arrange` and `render.py --arrange`)
and run on six real captures: three ITR "View Filed Returns" pages (two in Edge, a third client in Chrome),
the GST returns dashboard in Chrome and in Firefox, and one GSTR-1 summary page.

**Results, both methods** (top-level repeating groups, counts only):

| Capture | Tree method (experiment 2) | Arrangement (experiment 3) |
|---|---|---|
| ITR, client 1, Edge | 5 cards | 5 cards, 10 nested groups |
| ITR, client 2, Edge | 4 cards (one with an extra link) | 4 cards, 8 nested |
| ITR, client 3, Chrome | 6 cards | 6 cards, 12 nested (5 before the comp page fix below) |
| GST dashboard, Chrome | tiles found but split in two groups (3 + 2) | **no tile group** |
| GST dashboard, Firefox | 4 tiles in one group, plus a 3-member group | **no tile group** |

**Why the arrangement finds no GST tiles.** The method looks for a layout that repeats. The real tiles
do not share one layout: each return form shows its own set of parts.
- GSTR-1: a description, the code, the frequency, a status and 2 buttons.
- GSTR-1A: a description, the code and 1 button.
- GSTR-3B: a description, the code, the frequency, a due date and 2 buttons.
- GSTR-2A: a description, the code and 2 buttons.

In leaf tokens the tiles differ by 8 to 21 positions out of about 25. The method allows about 0.14 edits
per position, measured on the ITR cards, which really are identical. This holds on the plain last snapshot
as well, so it is the method, not the comp page. The tree method finds the tiles because they are sibling
subtrees, whatever they hold.

**Why the design report said it worked.** The report had only the two ITR captures, and on those its
numbers were reproduced exactly. For the GST dashboard and the Firefox bugs (7, 8, 9, 12) it had no
capture, and said so (its section 2.3 and question 1). It tested them on a fictional dashboard built by the
same AI. In that fixture every tile holds the same five parts (a link, the code, "Status-", a status word,
a View button); only the texts differ. So the fixture repeated perfectly and the real page does not. This
is exactly problem P21 (fixtures designed by the method's author).

**A comp page bug found and fixed on the way.** In all three new captures the anchor page was fixed at
+0.0 s: the first read already showed text and the next 5 to 9 polls saw no change, so the settle rule
worked as written. Content that loaded later (the 6th ITR card at +9 s, GST tile parts at +11 s and +25 s)
was then appended at the END of the comp page, away from its siblings. Now a new node goes where its
snapshot showed it, and the comp page is walked as a tree, so a subtree is never split. That brought the
third ITR client from 5 to 6 cards. It does not change the GST result.

**A compare bug found and fixed in review.** With no name cut-off measured, two pages with the same number
of tiles were paired by position, so IFF was paired with GSTR-1 (bug 1 back). Now a group that may hold a
name is compared by template until the name cut-off exists.

**Where this leaves the choice.** On pages with identical cards (ITR), the arrangement is as good as the
tree and better at nesting. On pages whose repeating units hold different contents (GST tiles), only the
tree method finds anything. Neither method is enough on its own. Two directions are open (question J in
section 9):
1. a different notion of "repeating unit": things that sit side by side and play the same role, even when
   their contents differ;
2. a hybrid: the tree proposes sibling groups (it finds the tiles), and the arrangement checks and repairs
   them with leaves and boxes (it handles missing or extra wrappers, bugs 7 and 8).

### 6.7 Experiment 4: container shapes over the whole page (2026-10-17)

**The idea (owner's).** Outline every container of the page, not only those with a look, and see which
containers have the same shape. A container's **shape** is its key without the `[n]` sibling counters
(element types, stable ids, cleaned classes, from the document root down). Its **loose shape** keeps only
the types. Unlike the tree method of experiment 2, the grouping is over the **whole page**, not only among
siblings under one parent.

**Tools built (pre-dev, committed `9589a55`).**
- `render.py --outline`: every container outlined, coloured by depth. Hovering a container highlights
  every container of the same shape (strict or loose) with a count; `[` and `]` walk to the parent and
  child; a click pins the highlight. A toggle hides wrappers that hold fewer than 2 texts.
- `shape_map.py`: a wireframe map (text boxes as grey bars, never their text) and these inference rules:
  - **record set** (changed 16 Nov, see "Record sets from boxes" below; the rule before that was: a
    strict shape with 2+ disjoint instances of 2+ texts whose text counts are alike, `LIKE = 0.5`):
    2+ containers of 2+ texts whose **boxes line up** and whose **contents match**, not inside another
    record set. No type, id or class is read to find them.
  - **layout:** column, row, grid or scattered, with the gaps between neighbours and the size spread.
  - **parts and nested lists:** repeated shapes inside the members, counted per member. 1 per member is a
    part, k per member is a nested list, anything else "varies" (optional or a list). They are nested as
    a tree.
  - **lift:** when the instances' ancestors stay one per instance, disjoint and of one loose shape, the
    record is probably that ancestor (the tile around the part found).
  - **loose merge:** 2+ strict shapes that share one loose shape, are disjoint and line up (the same
    record with a class that differs).
- `views_ui.py` + `views.bat`: one window to pick a capture and make any of the six HTML views (render,
  groups, arrangement, outline, shape map, tables), or start a new capture.

**Results on real captures** (top-level record sets, counts only):

| Page | Shape map | Tree method (exp. 2) | Arrangement (exp. 3) |
|---|---|---|---|
| ITR "View Filed Returns", 2 clients | ✅ 6 and 4 cards (27-28 texts, gap 23 px every time). Inside each card: 1 details block, 1 stepper → **list of 3 steps** → a date line that varies, 1 side block, 1 button area | ✅ | ✅ |
| GST returns dashboard, capture 005952 | ✅ **4 tiles** in one set (360×238, size spread 0, 4-8 texts) | 🟡 3 + 2 | ❌ none |
| GST returns dashboard, capture 005456 | 🟡 4 links found inside the tiles, **lifted** 1 level up to the tiles (2-12 texts: check by eye) | 🟡 | ❌ |
| ITR "My Bank Account" (17 Oct) | ✅ **4 bank cards** (`mat-mdc-card`, same size, 2-column grid, 8-10 texts) + the 10-item profile menu | ✅ the same 4 containers | ❌ 2 of 4: only the two cards with identical contents (17 leaves); the other two hold 8 and 9 texts |
| ITR-4 Personal Information (a form) | ✅ no records among the fields (each field has its own id, so no two share a shape). Small widget repeats only: 2 radio questions (5 and 4 options), 2 toggles | — | — |
| GSTR-1 summary | nothing useful: the rows are a real table (`tables.py`'s job) | — | — |

**Reading.** For **finding** records, the shape method was right on every page type tried. It is the only
method that found both the identical ITR cards and the GST tiles and bank cards whose contents differ, so
it partly answers question J. The arrangement is only reliable when the members are identical inside. Its
value is lining up the **slots inside** records already found, not finding them. Noise: small real
repeats that are not records (a page header twice, 3 status circles). In the picker the user would ignore
them.

**Geometry alone, measured the same day.** Two box-only signals, no tree:
- **Translation votes:** pairs of texts of the same type and height, counted by shift. On ITR the top
  shift is the card step (dy = 368 = 366 px card + 2 px), but cards of different height split the votes
  (368 against 388).
- **Same-size containers in a line:** this catches the GST tiles (3 of 360×238 in a row) but misses the ITR
  cards (heights 366 against 386).

Each geometry signal fails where the other works. Neither beats shapes, so geometry is kept only as a
possible check.

**Record sets from boxes (16 Nov, after the card match).** The strict shape failed on the GSTR-1 page
(capture 124102): the page title, 6 taxpayer fields and the 13 return tiles are all a classless `Group` in
a classless `Group`, so they were one "record set" of 20, scattered, card match 43.9 %. The record set rule
is now:
- **Line up:** two boxes are in one column (same left edge and width, one below the other) or one row
  (same top and height, side by side), within `TOL`. The size **along** the line is free, which is what
  the same-size signal above lacked: ITR cards of 344 and 365 px stay together. A grid links both ways.
- **Match inside:** a lined-up pair is linked only when `card_match.structural_score` ≥ `MATCH_MIN`. It is
  the card match with every plain text read as one kind, so a date field and a name field are the same
  structure. `MATCH_MIN = 50` is **provisional**: on the two pages measured, lined-up pairs score either
  ≤ 41.6 or ≥ 60 (GSTR-1: 169 pairs, none between 42 and 80; ITR status: 681 pairs, none between 40 and 60).
- **Sets** are the groups of linked boxes. Of a wrapper and the box in it, the outer one is kept. A set
  wholly inside another set's members is a part. A set of cards that leaves a card out loses to the part
  found in every card (the lift then walks back up).

- **In the views window:** a "match inside %" box sends `--match-min` to both shape map views. The page
  has a "Record sets from boxes" panel (pairs lined up, pairs matched, the highest score turned down) and
  a "found by boxes: layout, weakest link %" line on each set.

| Page | Before | Now |
|---|---|---|
| GSTR-1 (124102) | 20 mixed boxes, 43.9 % | 13 tiles, grid 4x4, 92.2 %; 8 taxpayer fields, grid 2x4 (2 strict shapes), 62.5 %; the 2 header strips (8.3 %) are no longer a set |
| ITR status (125541) | 5 cards, 99.3 % | the same |
| ITR status, 12 Oct (121513, 121834) | — | 5 and 4 cards, 99.3 % and 97.0 % |

Not checked: the GST dashboard tiles and the bank cards in the table above (those captures are no longer on
this PC). Their members differ more inside (4-8 and 8-10 texts), so they are the test for `MATCH_MIN`.

**Tables (measured over the whole corpus on this PC: 22,473 reads, 42 page links).** 4,900+ tables
appear on 9 links, all GST except one Google page.
- No grid holes and no rows out of page order on any GST table.
- Column headers are the same across clients and sessions (B2B summary: 3 sessions, row counts 4, 8 and 11,
  always the same 6 columns; GSTR-3B: 10 of 11 sessions).
- No ITR page has a single table: dashboard, itrStatus, profile, file ITR and my-CA list are all cards or
  forms.

So tables are the solved part. Three gaps remain, none of them method problems:
1. `role=rowheader` cells are ignored, so the `fowelcome` matrix (1,721 tables) gets no header.
2. Full-width section rows (the GSTR-1 summary: 109 × 8, with 35 section titles) are not yet used as the
   key of the rows under them.
3. `cards.py` drops table groups on comp pages, because it gets no raw docs there.

**Also measured: anchor-relative Y in the look-alike score** (`exp_anchor_y.py`, `anchor-y-results.md`,
commit `f6223a3`). On 8 comp-page comparisons the ambiguous flags fell from 14 to 2 at W ≥ 1, but no pair
changed. The term makes the pairing more confident, not more correct. It needs list pages with an extra row
to show a real gain.

**Picker direction (discussed, not designed).** A catalog of a portal's rendered pages where the user
clicks the values to capture.
- Repeated records: the click **seeds** the record finder (shape first). The user confirms or corrects it,
  marks a **key slot** (period, ARN, form name) and optionally a **filter** ("only the card where Form =
  GSTR-3B"). The rule is checked against the whole corpus before it is saved.
- Capture reads the field from **every** card, one instance per key, never by position.
- Tables: pick a column and a key column.
- Prior art for this workflow: Lixto (visual wrapper generation) and FlashExtract (extraction by
  examples, program synthesis, no ML).
- This is to be written up as a blueprint Part before any build.

**Next.**
- Run `--outline` and the shape map on pages not seen yet: list pages of short rows, Firefox captures, the
  bank page from a second client.
- Measure `MATCH_MIN` on more pages, first the GST dashboard tiles and the bank cards (contents differ).
- Fix the three table gaps.
- Draft the picker Part.

### 6.8 Experiment 5: the three finders on the recorder corpus (2026-11-13)

**Not reviewed by the owner yet.** Nothing in `core/` or in the pre-dev tools was changed. The scripts
are in `docs/design/sdis_experiments/scripts/corpus/` (they write only to the git-ignored `output/` folder).

**The corpus.** The production recorder's files on the office PC (`<Sera data>/sdis/corpus/`, two
devices): **17,609 reads, 25 page links**. The experiments before this one never used it; they used
`key_probe` captures only.
- GST returns dashboard: 8,932 reads, 10 sessions, **8 clients** (by GSTIN). GSTR-1: 8 clients. B2B
  summary: 16 identity sets.
- Gaps: GST only (no ITR page at all), Chrome only (15 Firefox reads, all of the login page), **two days
  only** (10 and 11 Oct). Nothing recorded since 11 Oct; the cause was not checked.

**Format gap between corpus records and the pre-dev tools.** A corpus node holds `parent`, `depth`,
`ctype`, `name`, `rect`, `role` and sometimes `aid`, `grid`, `value`. It has **no class names**, no
`type_name`, and the automation id is under `aid`, not `id`. So:
- `keys.flatten` gives numeric types; `cards.py` and `arrange.py` compare type names, and the tree
  finder returns **0 groups on every corpus read** until type names are added;
- the "strict shape" of experiment 4 (types, ids, classes) is **types only** on production reads.

**Sample.** Per (link, session) the first 12 distinct page structures: 703 reads. Type names were
added from `ctype` before running. Top-level groups only.

| Finder | Dashboard reads with every tile isolated and nothing else (23 reads with tiles, 7 clients) | Tiles isolated (of 86) | Sets proposed per dashboard read (median) |
|---|---|---|---|
| Shape (exp. 4) | 21 | 84 | 1 |
| Tree (exp. 2) | 21 | 86 | 5 |
| Arrangement (exp. 3) | 0 | 42 | 4 |

- Truth for this check only: the on-screen form-code texts (one per tile).
- The 2 misses are reads showing **one tile**. Nothing repeats there, so no repetition finder can work.
- Feeding `aid` as the id changes nothing on the dashboard.
- Cost per read: shape 15 ms, tree 13 ms, arrangement 34 ms.

**`LIKE` cannot be measured.** Over 1,821 repeated disjoint shapes the min/max text ratio has no clear
gap (widest: 0.909 to 1.0, then 0.054 wide). The true tile sets sit at **0.667**. `LIKE` from 0 to 0.5
gives the same dashboard result; 0.75 loses every tile. By rule 3 it should be removed, not tuned.

**The name statistic (ρ, R) fails with one period.** On the dashboard the two due dates are shown for
7 of 8 clients, exactly as often as the form codes, and like them are distinct within a page.
Recurrence across clients cannot tell a name from a shared due date until several periods exist.

**Direction proposed (owner to decide): propose, pick, prove.**
- **Propose:** the shape finder (types only, no `LIKE`), with the tree finder as a second witness. The
  arrangement only lines up slots inside records already found.
- **Pick:** the owner clicks the value on a rendered page and marks the key slot. This takes ρ/R, name
  ties (13, 14), label vs value outside groups (11) and P15 out of the statistics. A click-to-pick tool
  exists since 2026-11-07 for SCA (`core/sca/uid_picker.py`); how much can be reused was not checked.
- **Prove:** before a rule is saved it is run over the whole corpus (reads and clients hit), in place
  of fixtures written by the method's author (P21).
- A saved rule recognises a record by its shape even when the page shows one.

**Not solved by this:** Firefox tiles with no wrapper (7, 8: no Firefox dashboard read in the corpus),
hover popups (15), furniture by day (P5), ITR pages (none in the corpus; the ITR-4 form result of
experiment 4 relied on ids).

**Next, waiting for the owner:**
1. A pre-dev adapter so the tools read corpus records (type names, `aid`), then re-measure on all reads.
2. Find out why recording stopped after 11 Oct.
3. Decide whether the recorder should store class names.
4. Write the picker as a blueprint Part before any build.

### 6.9 Card match, page tools and differential analysis (2026-11-16 to 11-25)

All of this is pre-dev (`tools/pre_dev/class_diff/`, plus `core/uia_render/render.py` for drawing). The
production engine `core/sdis/` was not changed. The record finder is the shape map (experiment 4, record
sets from boxes). This section looks **inside** the record sets and compares **two clients**. That is
the "pick" step of the propose, pick, prove direction in section 6.8, built before its blueprint Part
was written.

#### 6.9.1 Card match: how alike the cards of one record set are (`card_match.py`)

**Card match (16 Nov, `1fd956e`).** Each card is cut into its leaves (drawn texts, plus drawn boxes with
no text such as an icon button) in page order. Each leaf gets a **kind** (a control: button, link, edit,
combo, check, radio, image; or for plain text its value type from `core/sdis/labels.value_type`: text,
number, date, period, amount, code and so on) and a **path** (its key below the card, without `[n]`
counters). Two cards are compared in layers, each giving a percentage:
1. **composition:** node counts per kind, Σ min(count A, count B) / max(nodes A, nodes B);
2. **adjacency:** the leaves are aligned in page order (longest common subsequence, same kind needed,
   same path preferred). Each aligned pair scores 1/3 each for the same path, left neighbours aligned
   and right neighbours aligned.

**Overall** = the mean of the layers. The equal weights are **provisional, not measured**. More layers can be
added as one function each. `structural_score` is the same match with every plain text read as one kind;
the record set rule uses it (`MATCH_MIN`, section 6.7).

**Shared structure.** The medoid card (the one that matches the others best) is the reference. Each of its
leaves becomes a **slot**, with the number of cards it was found in, and whether its text is the same in
all cards (label) or differs (value). A value's label is the nearest same-text slot before it in the same
block (the card's direct child). Leaves no slot took are **extras**, grouped by (kind, path). Nothing
returned holds a text.

**Match groups (19 Nov, `a9ba341`).** Two cards of a set are linked when their pair is ≥ `GROUP_MIN`,
and a group is every card reached over links (transitive). `GROUP_MIN` was 80 %, and **dropped to 50 % on
24 Nov. Neither value was measured.** This splits a set whose cards hold different contents (GST tiles
with and without a status) into groups that are each alike.

**Card match view in the render (19 Nov).** `render.py --cards` outlines every card of every record set
and makes slot nodes pickable. A pick lights the same slot in every card, and a bar lists the picks to
copy. This is the first click-to-pick prototype for records.

**Group structure (24 Nov, `4a53476`).** `group_structure()` gives each match group a **generalized card**:
each slot sits at the lower median box (x, y, w, h relative to the card) of its copies, with a jitter
(how far the copies stray). The shape map's "Group structure" tab draws it beside each card of the group.
Slots are coloured by role, dashed when they are not in every card, and extras are orange. Hovering a slot
lights it in every card.

**Group decode (25 Nov, `dbd7f1d`).** `decode_group()` / `decode_groups()` read each match group as a
skeleton:
- **core slots with generalized element paths**, so a class or id that drifts, or an extra wrapper in one
  card, does not split a slot;
- a second pass pairs **compatible kind shifts**, the same slot read as another value type;
- **anomalies** in 1 or 2 cards: missing slots, extra elements, kind shifts, path drifts, card shape
  differences;
- each smaller group is **diffed against the largest (primary) group**.

The shape map has a "Group decode" view for it, with an **Example** column.

**Privacy note (open).** The Example column shows a node's latest text, so a shape map HTML page now
holds client values. It stays in the git-ignored `output/` folder. The shape map module text still says
its HTML "never" draws text, and should be corrected or the column made opt-in.

#### 6.9.2 The comp page over time (`snapshot_diff.py`, `comp_map.py`)

**Page map (19 Nov, `e399100`).** Each comp node now records the snapshots it was on (`seen` runs) and its
text at each change (`steps`). That is enough to rebuild the page at any snapshot. `comp_map.py` draws the
comp page with the renderer's looks and adds time, for a reader who is not technical:
- **Everything:** every item, coloured by its story (there from the start, appeared later, went away,
  came back, value changed). Items that went away are drawn faded behind the live page, so a closed popup
  no longer covers it.
- **At a moment:** a slider and Play.
- **What happened:** a plain-words timeline.
- **Click an item:** a plain card for that item.

Comp files from before 19 Nov are rebuilt from their capture when it is still on the PC. Otherwise their
times are marked approximate. This makes hover popups (bug 15) easy to see by eye, but **it does not fix
them**: a popup open for the whole capture still looks like content.

**Comp page pages (21 Nov, `aaf4251`).** One link can show several screens (a single-page app moving to its
next step, search results filling the area under a form). Once the anchor page is fixed, a snapshot starts
**page 2, 3...** of the same comp page when at least `SPLIT_SHARE` = 20 % of its texts, and at least
`MIN_PAGE_TEXTS` = 10, are new to the current page. It goes **back** to an earlier page when more than
`BACK_SHARE` = 50 % of those new texts match that page. Parts that stay (header, menu) are on every page
they showed on. Each node lists `pages` and `present_pages`. `render.py` draws one section per page. The
page map, shape map and card match read the whole comp page as one doc, so no node is lost. **The three
cut-offs are not measured** (rule 3).

#### 6.9.3 Changelog: every read stored as only what changed (`changelog.py`, 24 Nov, `d6d947e`)

Keeping every read of every client page costs **300 to 400 MB a day**. A changelog keeps a page's first
read in full and every later read as diffs. **Replay gives back every read exactly** (same fields, order
and values).
- One JSON line per read. A thread is one session (one client) on one link.
- Diff ops per doc: unchanged run, field patch (`~`), gone (`-`), new (`+`).
- Nodes are matched with `difflib` on their content **without** name, value, box and parent. So a block
  that appears above a value does not renumber the value, and a changed text is a patch, not gone plus new.
- It is crash-safe: a cut-off last line is skipped, and a restarted writer carries on as if it never
  stopped.
- Nothing is judged at storage time, so a better compare algorithm later never finds the stored data
  wrong.

`key_probe.py` writes `reads_<start>.jsonl` and `changelog_<start>.jsonl` for every capture and checks the
replay at the end (`--no-changelog` skips it). The views window had a changelog view for one day; it was
dropped on 25 Nov, but `changelog.py FILE` still makes the page. This is an answer to **P-X2** (keep
snapshots or not): keep all of them, at diff size. **The size saving on real captures is not recorded
here yet.**

#### 6.9.4 Differential analysis: one link, two clients

**Page diff (25 Nov, `ac010bb`).** `page_diff.py` takes two clients' comp pages, captures or reads (or session
stamps with `--page`) and writes a `.txt` report of every difference that `compare.py`'s pairing finds:
- values that differ, with their labels;
- texts on one side only, grouped into blocks by box;
- moved texts, listed but never counted as data;
- page facts that differ.

It ends with a summary of counts and the most significant differences. No new matching was invented. The
views window gained a **Differential analysis** panel: client A is the picked file, and client B defaults
to the same page from another session.

**Client diff (25 Nov, `e48ac18`).** `client_diff.py` pairs **every** node of the two comp pages, containers
included (align.py: shape and text anchors, then shape between anchors, then moved blocks). It reports
two vectors.
- **Vector 1, the node changes:**
  - **only on A or only on B**, counted as blocks: one more card is one change, not twelve;
  - **property:** role, required, disabled or present differs;
  - **moved:** more than `TOL` px against its nearest boxed ancestor, and only when nothing explains it
    (a longer name or an extra line above it is not a move).
- **Every vector 1 change goes through the repetition finders**, in this order:
  1. record sets, sibling groups or table rows on its own client;
  2. same-shape siblings under paired parents, counted unequally;
  3. a block that structurally matches a card of a record set (≥ `MATCH_MIN`).

  A match gives **"more of the same: A has n, B has m"**. Nothing matched gives **"page structure"**.
- **Vector 2, the value changes:** a paired text that differs, or a value-like property (value, help,
  desc, aria) that differs, each with its label and whether it sits in a card.

**Page structure file (`page_structure.py`).** The "page structure" nodes are added to
`output/structure_<page>.json`: id = node shape + block shape, `seen` (which comparisons),
`clients` (masked), `picked`. It holds **no client values**, and the same input gives the same bytes. The
views window's **Page structure...** button is a picker: tick nodes and save. The page map marks these
nodes with a dashed frame, solid once picked. This is the second click-to-pick prototype, for non-repeating
datapoints. It covers part of label vs value outside groups (bug 11) and of P15.

#### 6.9.5 Removed: the arrangement experiment (25 Nov, `ed1c1fd`)

`arrange.py`, `compare.py --arrange`, `render.py --arrange` and their tests (about 1,500 lines) were
removed. The views window had already lost its "groups" and "arrangement" views on 21 Nov, when card
match replaced them. Experiment 3 is closed: section 6.8 found it the weakest finder, and lining up slots
inside a record is now card match's job. The tree finder (`cards.py`) stays, because `client_diff.py`
uses its sibling groups as a repetition finder.

#### 6.9.6 Cut-offs in use, and how they were set

| Cut-off | Value | Where | Measured? |
|---|---|---|---|
| `TOL` | 4 px | shape_map line-up, client_diff moves | from experiment 3 (two ITR pages) |
| `MATCH_MIN` | 50 % | record set link, client_diff finder 3 | provisional: two pages, empty band 42-80 and 40-60 (section 6.7) |
| `GROUP_MIN` | 50 % (was 80 %) | match groups | **no** |
| layer weights | equal | card match overall | **no** |
| `SPLIT_SHARE` / `MIN_PAGE_TEXTS` / `BACK_SHARE` | 20 % / 10 / 50 % | comp page pages | **no** |

#### 6.9.7 Where experiment 5's "next" list stands

1. Corpus adapter (type names, `aid`): **not done.**
2. Why recording stopped after 11 Oct: **not checked.**
3. Class names in the recorder: **not decided.** Group decode now tolerates class and id drift, which
   makes class names less needed.
4. Picker blueprint Part: **not written.** Two picker prototypes exist instead: slot picks in
   `render.py --cards` (records) and the page structure picker (non-repeating nodes).

#### 6.9.8 Next

- Measure `GROUP_MIN`, the card match layer weights and the comp page page cut-offs on real captures,
  or remove them (rule 3).
- Run card match, group decode and client diff on the GST dashboard tiles and the bank cards from two
  clients. Their contents differ, so they are the real test of match groups.
- Record the changelog's size saving on a day of real captures, and decide P-X2.
- Fix the shape map privacy note (the Example column).
- Write the picker blueprint Part, from the two prototypes, together with the "prove" step (run a picked
  rule over the whole corpus before it is saved).

### 6.10 Experiment 6: pairing by position or by serial order? (2026-11-26)

**The question (SDIS v2, concept 3).** Can two clients' pages be paired by the nodes' screen boxes (what the
rendered page shows), and is that better than the serial pairing `core/sdis/align.py` does (shape and text,
in page order)? The rendered HTML is drawn from the UIA `rect` fields, so it holds nothing the JSON lacks.
The real question is geometry against order. Script: `exp_geo_vs_serial.py` (pre-dev). Test:
`tests/test_class_diff_geo_vs_serial.py` (harness only, 5 pass).

**Truth with no hand labelling ("leave anchors out").** There are two truth sets:
- **Page-unique texts:** a text leaf whose (shape, text) occurs once on each page, present and boxed on both,
  is paired with its twin.
- **In-card look-alikes:** the case P15 lives in. Twin cards are cards whose page-unique texts (the card key)
  all fall in one card on the other page. Inside twin cards, a text unique within the card but repeated on
  the page (a label in every card) is paired with its twin.

The truth is split into 5 folds. Each fold's texts are **blinded**: on A "x" + the text's pattern, on B
"y" + the pattern. So they never match as text but keep their value type, which is what a differing client
value looks like. Every method pairs the whole page, and only blinded nodes are scored.

**Methods.** A same element type is required by every geometric method.
- **serial:** align + pair_moved with `_column` off.
- **serial+col:** as shipped.
- **serial+y:** the anchor-relative Y term from exp_anchor_y, W = 1.
- **geo-abs:** boxes against the page's first node, closest first (greedy).
- **geo-shape:** geo-abs, but a pair must also share its shape.
- **geo-anchor:** offset from the nearest unique-text anchor, carried to the anchor's twin.
- **serial+rescue:** as shipped, then only serial's leftovers are paired by geometry (same shape, offset
  from the nearest serially paired node).

**Data.** Every local capture: 3 ITR itrStatus pages (2 Edge, 1 Chrome) and 2 GSTR-3B pages (Chrome, 2
clients by GSTIN). That is 8 directed pairs, 314 page-unique and 175 in-card truth pairs. `client_ids`
returns nothing on the ITR pages, so their clients are unconfirmed. Section 6.3 says the two Edge captures
are two clients.

| Method | Page-unique (314) | of which shifted > 4 px (170) | In-card look-alikes (175) | of which shifted (130) | Wrong / unpaired (all) | ms per run |
|---|---|---|---|---|---|---|
| serial | 98.7 % | 98.8 % | 96.6 % | 95.4 % | **0** / 10 | 5-22 |
| serial+col (as shipped) | 98.7 % | 98.8 % | 96.6 % | 95.4 % | 0 / 10 | 5-22 |
| serial+y | 98.7 % | 98.8 % | 96.6 % | 95.4 % | 0 / 10 | 5-23 |
| geo-abs | 77.1 % | 57.6 % | 55.4 % | 40.0 % | 133 / 17 | 80-510 |
| geo-shape | 99.4 % | 98.8 % | 56.6 % | 41.5 % | 78 / 0 | 180-1000 |
| geo-anchor | 99.0 % | 98.2 % | 79.4 % | 72.3 % | 35 / 4 | 75-460 |
| **serial+rescue** | **100 %** | 100 % | **100 %** | 100 % | 0 / 0 | 9-44 |

**Reading.**
- **Pure geometry is not usable.** It is perfect where nothing shifted (100 % on every unshifted pair). But
  about half the truth pairs shifted by more than 4 px between clients or browsers. On shifted look-alikes
  geometry picks the **neighbouring card**: the wrong partner sits 367-389 px from the twin, one card step.
  Its failures are **wrong pairs** (silent errors). Serial's failures are **unpaired** (an honest "not
  found").
- **For page-unique (fixed) nodes the two are equal** once geometry is told the shape (99.4 % vs 98.7 %). So
  for fixed nodes geometry is a valid second witness, not a replacement.
- **The geometric tie-breaks in the shipped align never changed a pair:** `_column` and the anchor-Y term
  gave the same pairs as no geometry at all. This agrees with the anchor-Y result in section 6.7.
- **Serial first, geometry for the leftovers** paired all 489 truth pairs with no error, at about twice
  serial's time.
- **Speed.** Serial is the cheapest. The geometric methods here are naive all-pairs greedy in pure Python. A
  spatial index would cut their cost, but not below serial's.

**Not yet proved, so not built.**
- **Over-pairing.** serial+rescue pairs every leftover of the smaller page: 429 pairs where serial made 409.
  The truth sets only hold nodes that have a twin, so a pair forced between two nodes that are each truly
  one-sided (an extra card on A, an unrelated notice of the same shape on B) is never scored.
- **A guard needs a measured rule.** The rescue needs either a measured distance cut-off (rule 3) or a
  structural guard: pair a leftover only under parents that are already paired. That needs a real page
  pair where both sides hold one-sided content of the same shape.
- **The sample is small.** It is 2 links and at most 3 sessions per link, with no Firefox, no GST dashboard
  tiles and no bank cards.

### 6.11 maxPage, one picker page per link (designed 2026-11-28, built 2026-11-29)

6.11.1 to 6.11.4 record the owner's design and the decisions taken with it. 6.11.5 says what was built,
where the build had to settle something the design left open, and what is still open. **Nothing is
measured yet.**

**The problem.** The picker must show the owner one page per link to pick datapoints from. Clients'
copies of a link differ: one client has fields, cards or a whole section another lacks. Picking from one
client's page misses what only other clients have. Picking from a merged page risks the capture worker
taking a node from a page that does not truly hold that field.

**The idea (owner's).** Each link has one **maxPage**: the fullest structure seen for it across clients.
The first capture of a link becomes its maxPage. A later client whose page holds the same nodes plus
extras replaces it. A tree that no earlier page had goes onto a page of its own, not into the main page.
A capture almost never satisfies "holds every node" literally (an empty optional field, a status shown
only to some clients), so the rule works piece by piece, as below.

#### 6.11.1 How a capture is folded in

Every comparison is on **structure only**: shape, path and labels. Values are blinded, as in experiment
6. The steps run in this order:

1. **Repeating elements first.** Card detection and group structure (section 6.9.1) reduce every record
   set (cards, table rows) to one **generalized card** per match group. maxPage holds the skeleton, never
   the copies, so 3 cards against 30 is no difference. Doing this first removes the largest source of
   false "extras". A record set with several match groups (GST tiles with and without a status) is one
   card with a primary group plus variant groups: the same front/back split as the page (6.11.2), one
   level down.
2. **Layers out.** Menus and popups drawn over the page (`find_layers`, section 6.9.2) are not page
   structure. They are left out, so a client with a menu open does not grow maxPage.
3. **Fixed elements.** Page-unique nodes are paired by serial + rescue (section 6.10: all 489 truth pairs
   paired, no error).
4. **Dynamic elements.** What is still unpaired is sorted:

| Unpaired | Rule | Effect |
|---|---|---|
| maxPage node the capture lacks | stays; count the clients that lacked it | **optional** flag ("on the page for 4 of 6 clients"); the picker can warn the datapoint may be absent |
| capture extra, **anchored** (parent paired, and at least one paired neighbour) | added into maxPage at that spot; the paired neighbours fix its place | shown in place, marked "some clients only" |
| capture extra, **unanchored** (parent not paired) | goes to a separate backend page (variant), recording what it attaches to | its own page; expected to be rare |

When a capture holds the whole maxPage, it becomes the **base drawing**: a real page with the most
content. Extras from other clients are drawn at their anchor from the capture they came from. So the
picker only ever shows geometry that was really captured, never an invented layout.

#### 6.11.2 Backend and frontend

- **Backend maxPage:** one link can hold **several pages (variants)**, one for each kind of node tree
  the link really gives. Each variant is a real structure built from real captures.
- **Frontend maxPage:** the one page the user sees and picks from. It is the primary tree plus the rarer
  nodes, shown in place where they are anchored.

This keeps the fields JSON unambiguous, and the capture worker never takes a node from a tree that does
not hold that field.

#### 6.11.3 Decisions

1. **Frontend-to-backend mapping is automatic.** A pick is stored once, against the frontend node, with a
   map `{variant: node}` for every variant that holds it. The map is not hand-made. It is what the pairing
   already produces each time a capture is folded in (6.11.1): every paired node gets its variant's entry
   at no extra cost. Picks are keyed by node shape and path, so they survive a change of base drawing.
   The parts automation cannot settle alone:
   - **look-alikes inside cards**: these are mapped through the generalized card's slot, not page order
     (section 6.10's in-card truth);
   - **wrong pairs**: these are the over-pairing risk of section 6.10. The guard is the same condition as
     the anchored rule (parent already paired) and needs the same real page pair to prove it;
   - **the "prove" step** (section 6.9.8): before a pick is saved, run its map over the whole corpus. A
     variant where the field resolves to zero or several nodes is reported, not saved.
2. **The capture worker checks the variant first.** For a live page it first decides which backend
   variant the page is, then reads only the fields mapped in that variant. **A live page that fits no
   variant captures nothing and is logged.** It never falls back to the closest variant.
3. **One rule for "new variant" and "next page".** An unanchored tree making a new variant, and the comp
   page pages split (`SPLIT_SHARE` / `MIN_PAGE_TEXTS` / `BACK_SHARE`, section 6.9.2), are the same
   question: is this another screen of the link? They must use one rule, and its cut-offs are measured
   (rule 3).

#### 6.11.4 Open, and next

- **How rare are unanchored extras?** Count it with `client_diff` on the capture pairs we have: how often
  one side holds the other whole, and how often the rest is only anchored extras and optional nodes.
- The variant-check rule (decision 2) needs a measured cut-off: how alike a live page must be to a
  variant.
- Folding back: when a new base drawing absorbs a tree that sat on a variant, that variant is rechecked
  and removed if it is now empty.
- Privacy: maxPage, its variants and the map hold structure only, no client values (rule 6). The base
  drawing keeps a real page's boxes, never its texts.

#### 6.11.5 Built (29 Nov, `max_page.py`, pre-dev)

`tools/pre_dev/class_diff/max_page.py` folds each capture of a link into `output/maxpage_<page>.json` and
draws `maxpage_<page>.html`: the main page, plus one next page per backend variant. Commands: `fold FILE...`
(comp, capture or `reads_*.jsonl`), `view`, `pick LINK FRONT_ID --name`, and `read FILE` (the capture
worker's read). Test: `tests/test_class_diff_max_page.py` (17 pass, fictional fixtures).

**As designed:**
- Repeats are collapsed first: each match group of every repeat (record sets, sibling groups, table rows)
  is kept as one card, the one with the most leaves, which records how many copies it stood for.
- Layers are left out (`find_layers`).
- Pairing is serial, then the guarded rescue.
- Missing nodes become optional (seen < of), and an extra block with a paired sibling is added inline.
- A capture that holds the whole variant is its base drawing. Inserted nodes keep an offset from an
  anchor node, so they follow a new base.
- Picks are stored once against a frontend id, with a `{variant: node}` map that folding fills in. The
  prove step runs on every pick after every fold.
- `read` decides the variant first. A page that fits none reads nothing and is logged. A pick inside a
  card reads the value in every copy of that card (same path below the card).

**Settled in the build (owner to confirm):**
1. **Which blocks are new sections.** The design said a new tree is "unanchored" when its parent is not
   paired. But the topmost node of an extra block always has a paired parent, so that rule never fires.
   Following the owner's example (the "Refund details" block goes to the next page), a block is a **new
   section** when nothing beside it is paired, **or** when it alone passes the comp page split rule. The
   capture becomes a new backend variant when its new sections, together, pass that rule. Below the rule,
   a section with no paired sibling goes in under its parent, drawn as "loose".
2. **One rule (decision 3).** The rule is `snapshot_diff`'s own `SPLIT_SHARE` (20 %) and `MIN_PAGE_TEXTS`
   (10): the same constants, not a copy, so the two can only change together. They are still not measured.
3. **Main page + section + more.** Such a capture fits the section's variant best, so it becomes that
   variant's base. Folding back (6.11.4) only happens when the main page grows until a variant's section is
   no longer another screen of it. A first build that let such a capture take over the main page was
   dropped: every capture of a variant would have collapsed the variant.
4. **Pairs must agree with the tree.** A pair is kept only when the two parents are partners too, so no
   node sits in two places. On the ITR pair this lost no pair (176 of 177).
5. **Privacy.** Texts are kept as hashes, for pairing only. A text becomes a plain label only when two
   **identified** clients (by PAN / GSTIN) show it the same. A page with no ids is an unknown client and
   never makes a label, because two sessions may be one client. `fold --sessions-are-clients` overrides
   this when the owner knows they are different clients. A value two clients really share (a period both
   filed) does become a label: it is a template text by SDIS's own definition.

**On real captures:**
- **ITR itrStatus, 2 Edge sessions:** 177 nodes after the collapse (10 repeats; one sibling group split
  into match groups). The second capture paired 176 of 177. 3 nodes are optional and 2 were added inline.
  There is no second variant.
- **GST dashboard:** 1 capture, 91 nodes.
- Both were folded in under a second.
- No capture pair we have produces a backend variant, so variants, folding back and "fits no variant"
  are proved only on fictional fixtures.

**Still open:**
- The views window has no maxPage button yet (command line only).
- Picks are made by frontend id on the command line. The page shows each node's id and the command, but
  there is no click-to-pick yet.
- Card extras: the kept card is the fullest copy, so a slot that only another copy has is not in the
  maxPage.
- The capture worker (`core/`) does not use it yet (rule 7: pre-dev first).

#### 6.11.6 Prototype: serial cards instead of collapsing (1 Dec, owner's idea, `max_page_serial.py`)

The review of 6.11.5's output found the collapse merging different fields: the 3 GST filter dropdowns
(year, quarter, period) became one card "standing for 3". The owner's alternative: keep every card, take
the client with the most cards as the base, and number the cards so a pick says which card (1st, 2nd).

Built as a separate pre-dev prototype, not in the app and not replacing `max_page.py`:
`tools/pre_dev/class_diff/max_page_serial.py` (`build`, `pick`, `read`; writes `output/maxserial_*`). It
reuses `max_page.py`'s pairing, folding, prove step and read. It changes only the capture:
- every copy of a repeat is kept and numbered in page order (`nth`, `copies`);
- captures are folded most cards first, so the fullest client is the base drawing;
- a pick is one node of one card. A client with fewer cards has the later cards as optional, and a pick on
  one of those is reported absent.
- **Record sets and table rows carry their number in the path** (`...card[2]{#2} / ...`), so card n
  pairs only with card n. Small sibling groups are numbered for the picker only. On the ITR pair a
  2-step stepper was a repeat in one client and not the other, so numbering it split one node in two.

**On real captures:**

| | Collapsed (6.11.5) | Serial, page order only (`--no-ordinal`) | Serial, numbered record sets |
|---|---|---|---|
| ITR main page nodes | 177 | 518 | 506 |
| 2nd capture paired | 176 | 408 | 420 |
| optional | 3 | 110 | 86 (70 = card 5, which client 2 lacks) |
| extras inline / loose | 2 / 0 | 18 / 3 | 8 / 1 |
| position shifts | - | 1 | 1 (a stepper step, display only) |

- In page order only, client 2's extra row in card 2 slid the pairing and mispaired card 4 (22 optional,
  10 inline). Numbered record sets fixed it: what is left is real (card 5, a stepper step in card 1, a
  link row in card 2).
- A pick of one value per card read 5 distinct values from client 1 and 4 from client 2 (card 5 absent).
- GST: the 3 dropdowns are now record set #1, #2 and #3 of 3, three separate fields.
- Test: `tests/test_class_diff_max_page_serial.py` (6 pass, fictional fixtures).

**Still open for the owner:**
- A card number is a position, not an identity. On a list sorted newest first (ITR returns), a new
  filing moves every card down one, and a pick on card 2 then reads a different year with no error.
- Pagination caps "most cards" at the page size.
- Labels are still hashes, so the picker cannot say which card is which (as in 6.11.5).

#### 6.11.7 Prototype: the HTML picker and a fields.json tested through the capture worker (1 Dec)

Two more pre-dev prototypes on top of 6.11.6. Neither is connected to the app: no database is opened, and
nothing in Sera starts them.

**`picker.py FILE...`** writes `output/picker_<page>.html` (and rebuilds the serial maxPage):
- **Readable page.** The page is drawn from the captures' own texts at their own boxes: buttons, links and
  inputs are styled, and record cards are tagged `#n of N`. These texts are client data. The file stays in
  `output/` (git-ignored). `--mask` keeps only template texts: a maxPage label, a text typed as a label,
  or a text that repeats in 2 or more cards.
- **Every UIA node can be picked:** by a click on the page (Alt+click or "Up" for the container), or from
  the full node tree with a search box. The ITR picker has 506 nodes.
- **The field form:** SDIS field name (registered names offered from `sdis_fields.json` when it exists),
  label (defaults to the nearest label text), value type, and for a node in a numbered card, **this
  card only** or **every card**. It maps to an **MCL column** (`--mcl FILE`, else a default list; the real
  list is in master.db, which is not opened) and a **tracker dump field**: the tracker_dump columns that
  make the dataset key (identifier, form, period_label, preference, arn_number, status) plus SGT's
  `current_dataset` and `profile` fields from `sgt_fields.json`.
- **Download / Load fields.json.** The file holds structure and the owner's labels, no values. Each field
  carries its frontend id, path, card chain and the proved `{variant: node}` map.

**`fields_live.py FIELDS.json --live | --file FILE...`** reads a page and prints what Sera **would**
write: the MCL columns and one tracker_dump row per card, each with its `compute_dataset_key`. Nothing
is written. `--log` appends a counts-only line to `output/fields_runs.jsonl`.
- `--live` starts its own capture worker the way Sera does (`RemoteReader`; the C# `SeraCaptureWorker.exe`,
  or `--worker python`). It needs no running Sera.
  - First comes a normal page read (`ReadContext`, as SGT asks). It opens the window's lane, and the raw
    read needs one: without it the worker answers `no-lane`. It also gives the worker's own URL and
    scope verdict. Then come `--reads` raw reads (`read_raw`, the recorder's read), merged into one page.
  - **The raw read has no scope gate of its own.** It returned 6 Documents of a non-browser window. So the
    tester refuses a page the page read did not find in scope, unless `--link` is given.
- **Smoke test (no portal open):** both workers started (C# 0.12 s, Python 0.32 s). The page read took
  131 / 109 ms and the raw read 115 / 78 ms. **Not yet run on a live portal page.**
- **On the ITR captures** (offline, 7 fields: acknowledgement no., A.Y., form, filing type, status,
  filing date on every card, and the profile name):
  - client 1 read 7 of 7 fields and gave 5 tracker rows;
  - client 2 read 7 of 7 fields and gave 4 rows (`ITR:<id>:ITR4:AY_2026_27` to `AY_2023_24`), plus the
    MCL "Name";
  - the identifier is `UNKNOWN`: this page shows no PAN, so a field from another page (or the session's
    identity) would have to supply it.
- A page of another link is skipped. Tests: `tests/test_class_diff_picker_fields.py` (10 pass, fictional
  fixtures, a fake reader for the worker).

#### 6.11.8 The catalog: every link of every portal (1 Dec, `catalog.py`, pre-dev)

6.11.7's picker works on one link at a time, from files named on the command line, and keeps its picks in
the browser. The catalog does the same for **whole portals**. It is not connected to the app: nothing in
Sera opens it, and the app's databases are never opened. Start it with `catalog.bat`, which opens
`http://127.0.0.1:8765/`.

- **Backend: SQLite, two files** under `output/catalog/`, split by privacy (rule 6):
  - `catalog.db` holds **structure only**: portals, links, each link's serial maxPage (texts as hashes),
    capture metadata (session, browser, masked client id, counts), the fields and their history. A test
    checks that no fixture value appears in it.
  - `catalog_local.db` holds **client data, this PC only**: each capture's comp page, the page texts and
    the window titles. `catalog.py purge-local` deletes it. The catalog then shows labels only and cannot
    rebuild.
- **Ingest:**
  - Sources are the recorder's day files, `reads_*.jsonl`, `comp_*.json` / `capture_*.json`, or a folder
    of them. Each becomes one comp page per (session, link).
  - An unchanged file is skipped; a grown day file is read again.
  - When the same session appears twice at one link, the copy with more nodes is kept.
  - A touched link is marked "needs build".
- **Build:** each link gets a serial maxPage (6.11.6) from all its captures, the fullest client being the
  base. Then every field of the link is resolved again:
  - **ok**: its node still holds the same path;
  - **moved**: exactly one other node holds its path, so the field follows it;
  - **lost**: no node, or several, hold its path. The field is kept and flagged, and the owner re-picks it.
    It is never a guess.
- **Fields are checked on the server:**
  - the node must exist, and a name is unique within its link;
  - "every card" is allowed only inside a numbered card;
  - path, type, card chain and the `{variant: node}` map come from the maxPage, never from the browser.
- **Test:** every field is read from every capture of the link (`fields_live.resolve`, offline). Values
  are shown in the local UI, never stored.
- **Export:** `fields_<link>.json` (fields_live format) plus its `maxserial_<link>.json` for each link with
  fields, and a `catalog_<portal>.json` manifest per portal. An export can be imported into another link
  or catalog, where fields are matched by path.
- **UI (`catalog_ui.html`, served by `catalog_server.py`):**
  - views: Overview, Portal, All fields, and per link the Page (the picker), Fields, Captures, Test and
    History tabs;
  - "Add captures" and "Build changed" run as background jobs;
  - "Mask values" hides page texts, window titles and read values, for screen sharing;
  - the server listens on 127.0.0.1 only, refuses a foreign Host header, and needs a random per-run token
    on every API call.

**On the real corpus** (the recorder folder, the experiment captures and `output/`):
- 13 files gave 288 captures and 41 links across 3 portals (Income Tax 10, GST 8, Email 23). All 41
  built, none failed.
- A full ingest plus build took 1 min 45 s. The largest link, `www.google.com/search` (28 captures, 11
  pages, 11,722 nodes), built in about 13 s and opens in the UI in 0.3 s.
- On ITR `itrStatus` (13 captures, 4 pages), a field saved in the UI stayed `ok` through a forced re-ingest
  and rebuild. The test read all 13 captures; each fitted a page variant.
- 72 of the 288 captures identify a client by PAN or GSTIN, most of them on the ITR password page. On
  other links labels are rare, and masked pages show little text. The "count every session as a different client" setting changes this, when the owner knows
  the sessions are different clients.

Tests: `tests/test_class_diff_catalog.py` (19 pass, fictional fixtures).

**Open:**
- Lost fields need the owner; nothing re-picks them automatically.
- The capture worker (`core/`) does not read the catalog yet (rule 7).

## 7. Other open SDIS problems (outside the cards work)

| # | Problem | Notes |
|---|---|---|
| P5 | Furniture counted as data: rotating notices, "Site last updated on …" | It changes by day or visit, not by client. Needs the same client over time, so captures on different days. |
| P15 | Two look-alike values with no anchor between them, one missing on the other page: the first is paired silently | The information is not on the page. The plan is to mark these as ambiguous (low %), then use screen position, value type and many clients. Period-1 lists land here. |
| P18 | A capture that never shows a PAN or GSTIN cannot be told apart from a capture of the same client | No identity on the pages visited. Ignore such captures, or count them with a lower weight? |
| P21 | The fictional tests were designed by the same AI that designed the method | The real proof is a real-portal page with different list lengths. |
| `variable_alignment` outside groups | Label vs value for page-level fields (not in a repeating group) | The design says "a page-level field block is a fields group of one member" and applies the same nearest-label rule. Not designed in detail. |
| Corpus mining | Staff PCs send their capture files to the admin PC, but the miner never reads the received files, and same-named day files from two PCs collide | Engineering, not method. |
| P-X3 | Comp page order: content that loaded after the anchor page was fixed went to the end of the page | **Fixed 2026-10-16** (section 6.6). The settle rule ("fixed after one quiet poll") is unchanged. Pages that pause while loading still get fixed early, which is harmless now that order is kept. |
| P-X1 | One pre-dev test fails because of an unrelated missing `Any` import in another module | Engineering. Queued separately. |
| P-X2 | Keep snapshots, or build the comp page during capture and drop them? | The owner leans to dropping them. Since 2026-11-24 a third option exists: keep every read as a changelog (diffs, exact replay, section 6.9.3). The decision waits for the size measurement. |

Relevance ranking itself (which datapoints matter, shown as percentages) is planned but not designed in
detail. The rough plan:
- template vs data by voting across clients;
- noise vs data over time;
- pairing confidence from nearby label, screen position and value type;
- each slot learns what it usually holds.

It needs about 5 or more clients per page.

## 8. Captures we have, and what is missing

| Have | Missing |
|---|---|
| ITR "View Filed Returns": 3 clients (2 in Edge, 1 in Chrome), 1 period | GST dashboard from a **second client** in each browser (the name cut-off needs ≥ 3 captures from ≥ 2 clients) |
| GST returns dashboard: Chrome and Firefox (2026-10-16), one client each; GSTR-1 summary page (Chrome) | One client in two periods (needed for the R cut-off) |
| Earlier GST dashboard captures (experiment 2, Chrome and Edge) | |
| 2026-10-17: GSTR-1 summary (sectioned table, 109 × 8), ITR-4 Personal Information and Schedules Summary (forms), ITR My Bank Account (4 cards) | The bank page from a second client; the ITR-4 form with Bank Details expanded; a list page of short rows |
| Fictional fixtures: one page read live in Edge, Chrome and Firefox; a tables page in 3 browsers | A page with a real list inside a card (list vs fields); a div-row list page; a page with no repetition; a real hover popup |

## 9. Open questions (what we want a second opinion on)

**Owner decisions pending** (from the design report; each has the designer's recommendation):

1. **Captures first?** Should the GST dashboard (Chrome + Firefox), a third ITR client and a second period
   be captured before any cut-off is fixed? *Rec.: yes. The build can start with test values meanwhile.*
2. **Equal-count nested runs:** compare them as fields (row 1 with row 1), or as a list whenever each row
   carries its own repeated label? *Rec.: "count varies" is the only list rule for now.*
3. **The tree method:** keep it as a witness column, or drop it right away? *Rec.: keep it until the
   dashboard overlays in two browsers have been checked by eye.*
4. **Period-1 runs:** never a group, or a list when the leaves sit on a lattice? *Rec.: never a group.*

**Questions for the consultant:**

- A. Is the arrangement method sound as a general record finder for UIA reads, or is there a simpler or
  better-founded formulation? Examples: a known string algorithm for approximate tandem repeats, a
  2-D layout grammar, or a grid or lattice model of the boxes.
- B. Is "smallest total member-box area" a principled phase rule? When would it fail?
- C. The wrap risk (an `R` step becoming `D`): is there a direction encoding or a tolerance that survives
  text wrapping without becoming a heuristic?
- D. R as a replacement for ρ: is the formula sound? Is there a better statistic for "this slot names a
  thing" that works with very few captures (2 to 5)?
- E. How should the method behave when the data is too thin to measure a cut-off? It currently refuses
  and falls back to "list". Is that the right fallback?
- F. Label vs value outside repeating groups (bug 11's remaining half), and look-alike values with no
  anchor (P15): what would you do, within the rules in section 2?
- G. Hover popups (bug 15) with no visibility flag in UIA: any signal in boxes, timing or the comp
  page's present/left history that separates a popup from real content?
- H. Which risk in section 6.5 would you test first, and with what kind of real page?
- I. Prior art we should know beyond RoadRunner, MDR/DEPTA, VIPS and ViNTs/ViPER (all HTML-based)?
  Anything on accessibility trees or UIA?
- **J. (Most important, added 2026-10-16.) Repeating units whose contents differ.** The real GST dashboard
  tiles do not share one layout (section 6.6): GSTR-1 has a status and 2 buttons, GSTR-1A has 1 button,
  GSTR-3B has a due date. The arrangement finds no tiles; the tree method finds them because they are
  sibling subtrees, but splits them across groups. How should a method find "units that sit side by side
  and play the same role" when their contents differ, within the rules in section 2 (no AI, measured
  cut-offs, nothing known about a portal or browser)? Is the hybrid sound (the tree proposes sibling
  groups, the arrangement checks and repairs them with leaves and boxes)? Or is there a better single
  formulation, for example one built on what tiles always share (a code or title in the same place, a
  similar box size, a grid of equal positions)?
- K. Fixtures written by the method's author passed while the real page failed (P21). How would you test
  such a method so this cannot happen again, given that only a few real captures exist per page?
