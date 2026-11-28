# 5. Security and privacy

## Keys

| Key | What it protects | Where it lives | Module |
|-----|------------------|----------------|--------|
| **Office data key (DEK)** — 32 random bytes | Both databases, on every PC (`PRAGMA key = "x'<hex>'"`) | `keys\office_key.dpapi` (Windows DPAPI, CurrentUser) so start-up needs no password; `keys\office_key.recovery` = the DEK wrapped with the **master password** (Argon2id → AES-256-GCM) | `sera_keys.py` |
| **Office admin key** — Ed25519 | Signs membership records, admin-only sync changes (`staff_users`, restores) | `keys\admin_key.dpapi` on the admin PC; `keys\admin_key.recovery` (master-password wrapped) is copied to every member, so any PC can become admin with the master password | `sync_admin.py` |
| **Device identity** — EC P-256 key + self-signed X.509 certificate (CN = device id) | Mutual TLS between PCs | `keys\device_cert.pem`, `keys\device_key.pem` (encrypted with a random passphrase kept in `device_key.pass.dpapi`; never the master password) | `sync_identity.py` |
| **Admin PIN** | Admin Mode in the UI | `app_settings.admin_pin_hash` (Argon2), office-wide | `security.py`, `ui/windows/admin_window.py` |

`keys\office.json` is plain text and not secret: office id and name, key id, admin public key.

**Recovery.** If DPAPI cannot decrypt the office key (another Windows user, a restored disk), the
Office recovery dialog unlocks it with the master password (5 attempts) or a `.serakit` recovery
file. **Options → Backup & Restore → Change Office Master Password** re-wraps the recovery copies and can export a
new recovery kit (`ui/dialogs/change_master_password_dialog.py`).

The old per-PC key (password + `sera.salt`, PBKDF2-SHA256 480k iterations) is gone; only the rejoin
importer still reads `sera.key`/`sera.salt` to open a PC's own legacy database once.

## Network exposure

| Port | Protocol | Who may talk | Purpose |
|------|----------|--------------|---------|
| 48765–48768 (127.0.0.1) | WebSocket | Only the Sera extension's own background page | App ↔ extension bridge |
| 49156 UDP | Beacon | Office members (beacon carries an HMAC office tag, not the office name, except while pairing is open) | Discovery, sync pokes |
| 49158 TCP | SPAKE2 + JSON | Anyone who knows the current 6-digit code; open 5 minutes, one joiner, 3 failed attempts close it | Pairing |
| 49159 TCP | Mutual TLS | Only certificates of active, non-revoked members (fingerprints pinned after the handshake) | Sync sessions, snapshots, SDIS corpus push |
| 49157 TCP | JSON | Legacy snapshot service (on-screen approval / one-time join code) | Old first-run join path |

The installer adds one Windows Firewall rule, "Amas Sera Sync", allowing inbound connections to
`Amas_Sera.exe`. On a network Windows marks *Public*, discovery broadcasts are blocked; the Sera
Sync panel detects this (`sync_network_probe.py`) and tells the user to switch the network to
Private.

**Bridge origin check** (`ui/ws_bridge.py`). The WebSocket handshake's `Origin` must be the Chrome
extension id derived from the manifest's public key (Edge uses the same id), or the Firefox
`moz-extension://` origin seen on the first connection ("trust on first connect", remembered in
`ws_bridge\firefox_origin.txt`). Web pages cannot fake their Origin, so no website can talk to the
app. The bridge does not defend against another program running as the same Windows user.

## What the capture engines may look at

- **Scope gate** (`core/capture/scope.py`): only the Income Tax e-Filing portal, the GST portal,
  and portals the admin registered by saving a service's login link and confirming its domain. The
  decision is made on the **parsed host name** of the address bar — never a substring:
  `google.com/search?q=incometax` and `incometax.gov.in.evil.example` are both out of scope. Local
  test pages need `VSDC_ALLOW_LOCAL_TEST=1`.
- Reading is through UI Automation property reads only: no clicks, no typing, no injected script.
  **A password box's value is never read** by any reader (SGT, SDIS recorder, SCA picker).
- Background tabs are never read; only windows that are actually visible (not minimised, cloaked,
  off-screen or fully covered), at most 3.

The only engines that **write** into a browser are OS Assist's fill (`core/os_assist/fill.py` is
the one module allowed to call SetValue / SetFocus / SendInput; it re-checks the page host right
before every write) and the extension's fill scripts.

## Passwords in motion

- **SCA v2 is pull-based**: copying a client ID sends an *arm* with no password. The password is
  read from the vault only when the extension (or OS engine) reports the ID entered on the matching
  portal's login page, and only that portal's password is sent, only to the host that asked.
  Arms expire and have a use count.
- The extension holds a password only between a grant and the fill; it never stores one.
- MECP / OS copy buttons use `secure_clipboard`: the text is kept out of Win+V clipboard history and
  cloud clipboard, and the clipboard is cleared after `clipboard_clear_seconds` (default 30).
- SCC rows (candidate passwords) live in memory for the life of an attempt; the ledger keeps labels
  ("copied: Combo 2"), never text.
- SCK candidates are memory-only per (service, window) and expire.
- Client Detail masks passwords (last-N / first-N / full dots, Options → General).

## Privacy rules in logs and outbound messages

Every log (`vsdc.log`, `sca.log`, `sync.log`, `os_assist.log`, …), the HUD, the daily digest, the
fleet-health records and phone alerts follow the same rule: **no password, PAN, GSTIN, ARN,
client name or page text**. They carry ids, counts, lengths, times and fixed sentences. Phone
alerts (ntfy, off until a topic is configured) send machine, form, time and a page path with every
identifier-shaped token removed, because an ntfy topic is only as private as its name.

Files that do hold client data stay on the PC that made them: SGT's log and corpus, the SDIS
capture files (pushed only to the admin PC over mTLS), ARN-fixer reports, the LTT/DRS workbooks
(PANs in plain text — which is why LTT is opt-in), Notes & Media screenshots.

SGT-I (when on) keeps only salted HMAC hashes of values (salt generated per PC, never synced) and
masked shapes (`AAAAA9999A`).

## Admin-only and destructive actions

- Admin Mode (PIN) gates Manage Clients, the Audit Log, Options and Sera Sync administration.
- Restoring a backup office-wide is admin-PC only, shows dry-run counts, and requires typing
  `RESTORE`; the current state is backed up first.
- Data-rewriting maintenance (ARN fixer, SGT repair) runs on the admin PC and writes an undo file.
- The audit log records actions (who, what, which client/service) and replicates from every PC.
