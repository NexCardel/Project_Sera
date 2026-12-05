# Per-node settings (Sera Sync → Settings)

Status: built 2026-12-05. The running description is in
[architecture.md → Settings: three places](../architecture.md#settings-three-places).

## Goal

From the admin PC, give each workstation (node) its own settings. No staff logins: a node is a PC,
identified by its Sera Sync `device_id`. The admin PC's own settings are the default for every node.

## Design

| Part | Where | What |
|------|-------|------|
| Table | `sera_db/schema.py` | `node_settings (device_id, key, value)`, primary key `(device_id, key)`, in master.db |
| Sync | `sera_sync/schema.py` | `admin_lww`, row key `(device_id, key)`: only the admin PC's signed changes are accepted, so a node cannot change its own overrides |
| Keys | `sera_db/node_settings.py` `NODE_KEYS` | General (theme, window mode, masking, clipboard, quick-copy, run in background), Action Buttons (show/hide), SCA (on, mode, uses), Tracker (SGT mode, page recording, SDIS recording, HUD, VSDC engines). Everything else stays office-wide |
| Reads | `sera_db/settings.py` | `get_setting()` / `get_all_settings()` put this PC's own overrides on top of `app_settings`; no reader changes |
| Writes | `NodeSettingsMixin.set_node_overrides()` | Only keys in `NODE_KEYS`; a value equal to the office value deletes the override |
| Dialog | `ui/dialogs/unified_settings_dialog.py` `node=` | Node mode: title names the PC, only the four pages above, rows about the PC the dialog runs on hidden (display scale, text rendering, sync pill motion, start at logon, ARN fixer, assist engine, UID pages, fleet health). Save writes only the values changed in the dialog; nothing on this PC (autostart, extension push, settings.ini, services) is touched. "Reset to admin PC's settings" clears the node |
| Lock | same dialog, normal mode | On a PC with its own overrides, those controls are disabled ("Set by the admin PC") and never saved office-wide |
| Tab | `ui/dialogs/sera_sync_dialog.py` | Fourth tab **Settings**: every office member by device name, the admin PC first as "Default", the others "Follows the admin PC" or "N own settings", with a gear. The gear works on the admin PC only |

## Decisions

- D7 ("every `app_settings` key is office-wide") still holds for `app_settings`; per-node values are a
  separate, admin-only table rather than per-PC keys in `app_settings`.
- Only changed values are stored, so a later office change still reaches every node that did not
  override that setting.
- Settings that are per PC today (`settings.ini` assist engine, `QSettings` display scale) are not
  moved; they could join `NODE_KEYS` later.

## Not done / later

- Applying a received override live: like office-wide changes, a node picks a value up the next
  time it reads it; theme and window mode at the next start of Sera.
- SCC / SCK per node.
