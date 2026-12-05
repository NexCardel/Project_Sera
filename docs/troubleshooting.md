# 14. Troubleshooting

The installed app has no console. Everything worth knowing goes to files under
`%USERPROFILE%\AmanAssociates_Sera\`. None of the log files below contain passwords, PANs, GSTINs,
names or page text (by design) — they are safe to send to a developer. The SGT log, corpus and SDIS
capture files **do** contain client data; keep them on the PC.

## Log files

| File | Written by | Look here when… |
|------|-----------|-----------------|
| `logs\vsdc.log` (+ `.1`) | `core/vsdc/vsdc_diag.py` | Capture stopped or is slow. One heartbeat a minute (what was in front, in scope or not, reads, UIA timings, stuck workers); slow/abandoned reads; worker restarts; tick errors; engine settings applied. **No heartbeat = the capture thread is dead or stuck.** |
| `logs\capture_worker_fault.log` | capture worker | The capture worker crashed inside COM (stack). |
| `logs\sync.log` | Sera Sync | Sync sessions, errors, stalls. |
| `logs\sca.log` (+ `.1`) | `core/sca/sca_log.py` | Where an SCA attempt stopped: page seen → node found → UID matched → arm sent → browser acknowledged → result. |
| `logs\os_assist.log` | OS Assist | A card did not dock or fill (`user|pass outcome reason`). |
| `logs\hang.log` (+ `.1`) | `core/hang_watchdog.py` | Windows said "Not responding": every thread's stack and CPU every few seconds during the stall (same stack each time = stuck loop; moving stack = slow work). |
| `logs\ui_lag.log` | `core/ui_lag.py` | The UI feels slow: hitches ≥ 100 ms with sampled stacks. Rank with `tools/ui_lag_report.py`. |
| `logs\memory.log` (+ `.1`) | `core/memlog.py` | Memory at each start-up stage and every 10 min (working set and private commit). |
| `logs\gst_reconciliation.txt`, `logs\vsdc247_verify.jsonl` | VSDC247-V | Verifier results (only if it is on). |
| `vsdc_startup_error.log` | main.py | The capture engines failed to start. |
| `sgt_shadow\sgt_shadow_<date>.jsonl` | SGT | What SGT decided, session by session (contains client data). |
| `screentime.txt` | screentime | When Sera was open. |
| `%ProgramData%\AmasSera\updater\agent.log`, `last_result.json` | update agent | Updates not installing. |

Options → Tracker → **Capture health** shows each PC's state and a copyable fleet report; the daily
digest lists what needs a human.

## Common problems

**Nothing is captured on one PC.**
1. Options → Tracker: SGT mode must be *Live*.
2. `vsdc.log`: is there a heartbeat every minute? Does it say *in scope* for the portal page? A page
   on a host that is not Income Tax / GST / a registered service domain is never read.
3. Is the window covered, minimised or on another virtual desktop? Those are skipped.
4. Worker restarts in `vsdc.log` or a `capture_worker_fault.log`: the browser is not answering
   UIA; check `SeraCaptureWorker.exe` is next to `Amas_Sera.exe` (an install without it reads no
   pages). `capture_worker = process` switches to the Python worker for comparison.
5. A portal redesign: spec health raises "a spec went quiet" / "portal went blind" alerts. Replay
   the corpus against a fixed spec with `tools/sgt_replay.py`.

**A filing is under the wrong client / no client.** Open the row's payload: the `sgt_ev` evidence
block says which read named the client and how the row was matched. Rows without a client link
automatically once the client exists with that PAN/GSTIN (Re-Resolve Identities in Tracker Dump →
Tools runs it now). Use *+ Create Client* on the row, or mark it as wrong client.

**A status went down / up unexpectedly.** Statuses only climb; a lower one is applied only after the
"lower this filing's status?" question was answered yes.

**Rows say "could not be saved".** They are in `sgt_shadow\undelivered_rows.jsonl` and are retried
every 10 minutes and at start-up — not lost.

**The extension is not connecting.** The popup shows the bridge status. Sera must be running (the
bridge binds 127.0.0.1:48765–48768 as soon as it starts). For Firefox, the first connecting
extension origin is remembered (`ws_bridge\firefox_origin.txt`); a reinstalled Firefox extension
has a new origin — delete that file and restart Sera. Alternatively switch the PC to the **OS**
assist engine.

**SCA did not fill.** `logs\sca.log` shows the last step reached. Common causes: the copied text is
not an exact client value; the arm expired (5 min) or its uses are spent; the page host is not the
service's portal; an Income Tax password not yet SCC-verified (the widget is shown instead); the
client was armed 5 times without a fill and is paused.

**Sync is not working.**
- Sera Sync panel → Sync status. A *Public network* warning means Windows blocks discovery: set the
  network to Private.
- The firewall rule "Amas Sera Sync" must exist (reinstall restores it).
- Add the other PC's address manually if broadcasts do not cross the network.
- *Stalled stream*: this PC holds later changes of a stream but not the next one; it waits for the
  PC that has it (nothing is skipped).
- Parked changes older than 7 days are listed in the panel.

**DPAPI cannot open the office key** (new Windows user, restored disk): the Office recovery dialog
appears; use the master password or a `.serakit` file.

**The window freezes.** `logs\hang.log` has the stacks. Send it with `ui_lag.log`.

**An update keeps not installing.** `agent.log` / `last_result.json`. The agent tries a version 3
times; the app closes itself for an update at most twice a day per version.
