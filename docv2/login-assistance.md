# 7. Login assistance

Everything that helps staff get into a client's portal account. All of it starts from a
**service** (`services` table): a login link, the MCL columns holding the user ID and password,
and how to assist (see data-model.md).

## The three service actions

Client Detail shows one button per attached service, set by `services.automation_mode` (and an
optional second button from `automation_mode_2`). `automation.py` routes each one.

| Action | Stored mode | What happens |
|--------|-------------|--------------|
| **Fast Autofill** | `extension` | The extension opens (or reuses) the portal's login tab and fills the user ID, waits for the password page (two-step flow) or fills both (single-page flow), using the service's selectors, then stops — staff solve the CAPTCHA and press Login. |
| **SMTI Manual Assist** | `smti` | A card on the login page: client title, 👤 **Username** and 🔑 **Password** buttons that inject each value into the focused/located box, a 30 s timer bar (pause/resume/reset). Handles Flutter-rendered portals. |
| **MECP Manual Copy** | `manual` | A copy card: "User ID (PAN)" and "Password" rows with 📋 Copy, toasts, a 90 s lifetime. Nothing is filled. In **SCC mode** the card also lists the password combinations (see SCC). |

Every action writes an audit-log line and bumps the client's activity counters.

## Two assist engines

**Options → Action Buttons → Assist engine** chooses who does SMTI, MECP, SCA and SCK on this PC.
It is stored per PC in `settings.ini` (`[Automation] assist_engine`) and switches without a
restart.

### Extension engine (default) — the Companion extension

`sera_extension/` (Chrome/Edge) and `sera_extension_firefox/`, Manifest V3, version 2.13.9.

- `background.js` — the service worker. Connects to the app's WebSocket bridge (tries
  127.0.0.1:48765…48768 in order, reconnects within 3 s), receives `autofill`, SMTI, MECP, SCC
  card, SCK and SCA messages, opens/reuses tabs, injects the fill functions and the in-page widgets
  (`manualAssistWidget`, `mecpWidget`, `sckWidget`), reports results back.
- `sca/sca_coordinator.js` — SCA's extension side (one file shared by both browsers; a test fails
  if the copies differ).
- `content_scripts/login.js` + `sca_adapters.js` — registered on the SCA portal domains
  (Income Tax, GST, TRACES, MCA + registered services): notice that something shaped like a client
  ID was pasted/typed and tell the background. They never see an arm or a password.
- `content_scripts/sera_dom.js` — shared DOM rules (visibility, the portal's hidden-password decoy)
  injected on demand before a fill.
- `popup.html/js` — connection status and SCA on/off.

The extension **no longer captures filings**: the old SDC DOM crosshairs and the API interceptor
are retired. Capture is entirely OS-level (capture-engine.md).

The app keeps the extension folders in the data folder (`ensure_permanent_extension`) so the browser
can load them from a fixed path. Installers ship a signed CRX (Chrome/Edge) and a Mozilla-signed XPI
(Firefox, installed by policy).

### OS engine — OS Assist (`core/os_assist`, `ui/os_assist`)

The same features as Sera desktop windows ("cards") docked over the browser window, filling through
UI Automation. No extension needed.

- `worker.py` — one daemon thread owns its own UIA object; every OS Assist UIA call runs there.
- `locate.py` — read-only: find the browser window, its page Document, the login boxes.
- `fill.py` — **the only writer** (SetValue / SetFocus / SendInput). Checks the page host right
  before writing; a box that ignores SetValue is typed into. Logs `user|pass outcome reason` only.
- `launcher.py` — SMTI/MECP: reuse a window already on the login page, else open the login link in
  the default browser and wait (up to 20 s, event-driven through `win_events.py`) for a window on
  the service's host, then dock the card to it.
- `win_events.py` — WinEvent hook hub (move, minimise, title, foreground, focus, value) so cards
  follow the window at once.
- `secure_clipboard.py` — copies kept out of clipboard history and cloud clipboard.
- Cards (`ui/os_assist/`): `DockCard` base (frameless, never takes focus so the browser stays
  active), `SmtiCard`, `MecpCard`, `ScaCard` (Inject Password), `ScaChip` ("Filled <portal> for
  <client>", 2.4 s), `SckCard` (the one card with a text box, so it takes focus).

## SCA — Sera Clipboard Assist

Copy a client's PAN, GSTIN or login ID (from Excel, Sheets, Notepad, a CSV — anywhere) and Sera
fills that client's password when the ID is entered on the matching portal's login page.

Protocol v2 (`sca_protocol.py`, `clipboard_watch.py`), pull-based:

1. **Copy** an ID that matches a client exactly → the desktop sends an **ARM**: which client,
   which portals, which UIDs trigger it, when it expires (5 min). **No password.** A repeat copy
   within 2 s is ignored; a client armed 5 times without a fill is paused.
2. The ID is **pasted/typed on a login page** → the extension (or OS engine) checks the UID and the
   page host against the arm and sends `SCA_PASSWORD_REQUEST` for that one portal.
3. The desktop **checks again** (arm live, uses left — `sca_max_uses`, default 1 —, host belongs
   to that portal), reads the password from the vault at that moment and answers only that host
   (`SCA_PASSWORD_GRANT` / `SCA_PASSWORD_DENIED`).
4. The password is filled in the frame where the UID was entered; `SCA_FILL_RESULT` is reported;
   a "Filled … for …" chip appears.

**Action mode** (Options → SCA): *autofill* (fill silently) or *widget* (a 1-click "Inject
Password" card). An Income Tax password that SCC has not verified yet is not auto-filled; the
widget is shown with an amber note instead.

**UID sources** — for portals where staff do not copy the ID but the login page itself shows it
(page 2 of a two-step login, or the username box's value): Options → SCA → per service, set the
**UID page link** and press **Pick UID**. The picker (`core/sca/uid_picker.py`) waits for that page
with a visible password box, reads it once by UIA, draws it as an HTML page (`core/uia_render`) on a
one-shot localhost server with a one-time token, and lets you click the node that holds the UID; a
rule (GSTIN / PAN / EMAIL / LOGIN_ID / WHOLE) extracts the UID from its text. The fingerprint is
saved in `services.uid_node`. At run time `uid_source_watch.py` finds that node on every visit
(strict key → label → shape stages; never a guess) and arms SCA from it. Problems ("no client has
this UID", "the UID box changed") are shown on the always-on-top SCA notice.

Every SCA step is logged to `logs\sca.log` (ids and lengths only).
**SCA Diagnostics** (`ui/dialogs/sca_diagnostics_dialog.py`) shows the current state.

## SCC — Sera Credential Capture (Income Tax password patterns)

For an Income Tax client whose saved password is not verified ("Password verified via SCC"), the
office has typical password patterns. **Options → SCC Vault Presets** holds two PAN-based formulas
and two fixed passwords (`scc_opt1..4_label / _fixed_str`); `db.generate_scc_passwords` builds the
candidates.

**Manual path (always available):** MECP on such a client opens the card in **SCC mode** with the
combinations plus the saved password. Staff copy one, try it, and press **This one worked** on the
row that logged in → the guarded save.

**Automatic path — SCC-U** (Options → SCC → Detect login automatically, `scc_detect_mode`):
runs on read-only copies of SGT's page reads, on its own thread (`core/scc/host.py`: 1 s budget per
page, trips off on an error or a hang).

1. **Notice** (`attempts.py`) — SGT's `itr_pan` on the Income Tax password page names the PAN.
2. **Decide** — registered + verified → nothing; registered, not verified → an attempt with the
   saved password as an extra row; unregistered → an attempt. One card per PAN per window.
3. **Card** (`card.py`) — the MECP card in SCC mode; copies are recognised by comparing the
   clipboard with the rows in memory.
4. **Outcome** (`outcome.py`, wording in `scc_rules.json` with self-tests) — *worked* (logged-in
   header, PAN/name must agree), *wrong password* (the last copied row is crossed out, the next is
   highlighted), *locked* (stop), *neutral* (OTP, e-verification — keep waiting), *no conclusion*.
5. **Which row** (`which.py`) — exactly one distinct row copied since the last refusal gets the
   credit; otherwise the card asks (including "None — I typed my own").
6. **Save** (`save.py`) — same as saved → mark verified; none saved → save + verify; a different
   saved password → replaced (audit says "replaced"); PAN not in Sera → client added. Income Tax
   only; never logs the password.
7. **Counts** (`counts.py`, `scc\counts.json`) — attempts, worked, failed, locked, no conclusion,
   asked, saved, not understood; shown in Options.

An attempt ends without a conclusion on a new login link, another PAN in the same window, or after
10 minutes.

## SCK — Sera Credential Keeper

Keeps passwords current when a client changes one on the portal. On by default (Options →
Credential Keeper, `sck_enabled`). Portal-agnostic, and includes verified clients (a stale
"verified" password is exactly what fails).

- **Detect** (`core/rotation/watcher.py`, an SCC-U host handler): a failed login on any registered
  service (or a login with an ID Sera does not know) shows the **new-password card** — the
  extension's in-page `sckWidget`, or the OS `SckCard` (bottom-right, red accent, persistent).
- **Fill & Test** — the typed password is kept as the attempt's candidate (memory only, per
  service and browser window, 10-minute expiry) and filled into the portal's password box; staff
  solve the CAPTCHA and log in. SCK never presses Login.
- **Worked** — the dashboard / logged-in page is seen in the same window → the candidate is saved
  through `core/rotation/detector.save_verified_for_rotation` (normal DB calls, so it syncs; audit
  line without the password).
- **Save Directly** — store without testing (`tested=False`).
- **Unknown ID** (`new_client.py`) — when the internal-PK value and a name are known, a client is
  created with the service, user ID and password (tagged verified if tested) and earlier tracker
  rows are linked; otherwise an `SCK_Login` tracker row is written so someone can create the client
  from the Tracker Dump. A duplicate PK (created on another PC meanwhile) falls back to updating
  that client.
- **Locked** — the card says so and stops.

`core/rotation/attempts.py` keeps one attempt per (service, window) — so a login that worked in
window B never saves what was typed for window A — and pauses SCA for that service while a card is
open.
