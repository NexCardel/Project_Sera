"""tools/sync_sim_peer.py
-----------------------
Simulated second PC for measuring Sera Sync under load (sync CPU blueprint, Part E "busy").

Builds a throwaway N-PC office (default 4) in a temp folder (real pairing, real mutual TLS, real SQLCipher
databases, real ``SyncEngine`` in mode live) and runs each PC as its own process, so the CPU and
memory of each side can be measured on its own. Never touches the real Sera data folder.

  setup    python tools/sync_sim_peer.py setup --dir <folder> [--nodes 4] [--seed-clients 1500]
  run      one process per PC, all started together:
           python tools/sync_sim_peer.py run --dir <folder> --index <i> --role sender|receiver --minutes 10

The sender "enters data": client edits / new clients / audit lines / tracker_dump rows at
``--ops-per-min``, plus a bulk burst of ``--burst-rows`` rows every ``--burst-every`` seconds
(an import or a big capture). Each process samples its own CPU (% of one core) and working set
once a second into ``<dir>/pc<i>-<role>-samples.csv`` and writes ``<dir>/pc<i>-<role>-summary.txt``.

What this does not include: Sera's UI, capture worker, discovery beacons and the UI refresh that
follows applied changes. Add the idle app's own cost (tools/sync_cpu_measure.ps1, quiet run) on top.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import random
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))


# ------------------------------------------------------------------ setup

def cmd_setup(args) -> None:
    from sync_harness import SyncHarness
    base = Path(args.dir)
    if base.exists() and any(base.iterdir()):
        sys.exit(f"{base} is not empty; give a new folder")
    h = SyncHarness(num_nodes=args.nodes, base_dir=base)
    try:
        if args.seed_clients:
            print(f"seeding {args.seed_clients} clients on node 0 and syncing them to all {args.nodes} PCs ...")
            rng = random.Random(7)
            for start in range(0, args.seed_clients, 500):          # several commits, like real use
                n = min(500, args.seed_clients - start)
                h.nodes[0].write(lambda conn, n=n, s=start: _seed_range(conn, s, n, rng))
            h.run_until_quiet(timeout=600)
        meta = {
            "nodes": [{"index": n.index, "name": n.name, "dir": str(n.app_dir), "device_id": n.device_id,
                       "hex_key": n.hex_key} for n in h.nodes],
            "admin_pubkey": h.nodes[0].office.admin_pubkey,
        }
        (base / "cluster.json").write_text(json.dumps(meta, indent=1))
        sizes = {p.name: p.stat().st_size // 1024 for p in (base / "node_1").glob("*.db")}
        print(f"ready: {base}  (node_1 db sizes KB: {sizes})")
    finally:
        for n in h.nodes:
            n.close()


def _seed_range(conn, start: int, n: int, rng: random.Random) -> None:
    for i in range(start, start + n):
        cid = conn.execute(
            "INSERT INTO clients (notes, is_archived, created_at, updated_at, client_id_token) "
            "VALUES (?, 0, ?, ?, ?)",
            (f"seed client {i}", "2026-11-01T10:00:00Z", "2026-11-01T10:00:00Z", f"SEED-{i:05d}")).lastrowid
        for col in range(1, 9):
            conn.execute("INSERT OR IGNORE INTO client_values (client_id, column_id, value) VALUES (?, ?, ?)",
                         (cid, col, f"v{col}-{rng.randrange(10**9):09d}"))


# ------------------------------------------------------------------ self-sampling

class _PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def _mem_mb():
    pmc = _PMC()
    pmc.cb = ctypes.sizeof(pmc)
    k = ctypes.WinDLL("kernel32")
    psapi = ctypes.WinDLL("psapi")
    k.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
    psapi.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    return pmc.WorkingSetSize / 2**20, pmc.PagefileUsage / 2**20, pmc.PeakWorkingSetSize / 2**20


class Sampler(threading.Thread):
    def __init__(self, csv_path: Path):
        super().__init__(daemon=True, name="sim-sampler")
        self.csv_path = csv_path
        self.rows: list[tuple[float, float, float]] = []      # cpu % one core, ws MB, private MB
        self._halt = threading.Event()

    def run(self):
        with open(self.csv_path, "w", encoding="utf-8") as f:
            f.write("time,cpu_pct_one_core,ws_mb,private_mb\n")
            last_c, last_t = time.process_time(), time.perf_counter()
            while not self._halt.wait(1.0):
                c, t = time.process_time(), time.perf_counter()
                cpu = (c - last_c) / max(1e-3, t - last_t) * 100
                last_c, last_t = c, t
                ws, priv, _ = _mem_mb()
                self.rows.append((cpu, ws, priv))
                f.write(f"{time.strftime('%H:%M:%S')},{cpu:.1f},{ws:.1f},{priv:.1f}\n")
                f.flush()

    def stop(self):
        self._halt.set()
        self.join(3)


def _pct(vals, q):
    s = sorted(vals)
    return s[int((len(s) - 1) * q)] if s else 0.0


# ------------------------------------------------------------------ run one PC

def cmd_run(args) -> None:
    from sera_sync import engine as sync_engine
    from sera_sync import discovery as sync_discovery
    from sera_sync import identity as sync_identity
    from database import SeraDatabase
    from sera_sync.transport import MemberSet, SyncTransport

    base = Path(args.dir)
    meta = json.loads((base / "cluster.json").read_text())
    me = meta["nodes"][args.index]
    others = [n for n in meta["nodes"] if n["index"] != args.index]
    app_dir = Path(me["dir"])
    role = args.role
    tag = f"pc{args.index}-{role}"

    logging.basicConfig(filename=str(base / f"{tag}-sync.log"), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    db = SeraDatabase(str(app_dir / "master.db"), me["hex_key"], raw_db_path=str(app_dir / "rawPayload.db"),
                      defer_startup_maintenance=True, key_mode="office")
    identity = sync_identity.load_device_identity(app_dir)
    own_pem = identity.cert_pem.decode("ascii")
    with db._connect() as conn:
        members = MemberSet.from_db(conn, meta["admin_pubkey"], own_pem)
    transport = SyncTransport(sync_identity.load_cert_chain_args(app_dir), members)

    stats = {"applied_events": 0, "events": {}}

    def on_event(kind, info):
        stats["events"][kind] = stats["events"].get(kind, 0) + 1

    from sera_sync import office as sync_office
    engine_box = {}
    server = transport.serve(lambda s: sync_office.dispatch_session(s, app_dir, engine_box["e"]),
                             host="127.0.0.1", port=0)
    port = server.address[1]
    (base / f"port_{args.index}").write_text(str(port))

    # wait for every other PC's port, then put them in the address book
    deadline = time.time() + 120
    peer_ports = {}
    for other in others:
        pf = base / f"port_{other['index']}"
        while not pf.exists() or not pf.read_text().strip():
            if time.time() > deadline:
                sys.exit(f"PC {other['index']} did not start within 2 minutes")
            time.sleep(0.2)
        peer_ports[other["device_id"]] = int(pf.read_text())
    with db._connect() as conn:
        for dev, p in peer_ports.items():
            sync_discovery.upsert_address(conn, dev, "127.0.0.1", p, source="manual")

    interval = sync_engine.SYNC_INTERVAL_SECONDS * args.interval_factor
    engine = sync_engine.SyncEngine(
        db, transport, app_dir=app_dir, admin_pubkey=meta["admin_pubkey"], own_cert_pem=own_pem,
        poke_listen=("127.0.0.1", port), poke_port_for=lambda dev, p: p,
        on_event=on_event, interval=interval)
    engine_box["e"] = engine
    db.set_seal_listener(lambda *a, **k: engine.notify_local_change())

    sampler = Sampler(base / f"{tag}-samples.csv")
    print(f"[{tag}] pid {os.getpid()} port {port} peers {sorted(peer_ports.values())} interval {interval:.0f}s", flush=True)
    (base / f"{tag}.pid").write_text(str(os.getpid()))
    engine.start()
    sampler.start()

    end = time.time() + args.minutes * 60
    ops = {"edit": 0, "create": 0, "audit": 0, "tracker": 0, "burst_rows": 0}
    try:
        if role == "sender":
            _sender_loop(db, args, end, ops, seed=11 + args.index)
        else:
            while time.time() < end:
                time.sleep(1)
    finally:
        sampler.stop()
        engine.stop()
        server.stop()
        (base / f"port_{args.index}").unlink(missing_ok=True)

    with db._connect() as conn:
        n_clients = conn.execute("SELECT COUNT(*) FROM clients").fetchone()[0]
    rows = sampler.rows
    cpu = [r[0] for r in rows]
    ws = [r[1] for r in rows]
    priv = [r[2] for r in rows]
    peak_ws = _mem_mb()[2]
    text = (
        f"Simulated {tag} ({os.cpu_count()} logical CPUs), {len(rows)} s, sync interval {interval:.0f}s\n"
        f"CPU (% of one core)  avg {sum(cpu)/max(1,len(cpu)):.1f}  median {_pct(cpu,.5):.1f}  "
        f"p95 {_pct(cpu,.95):.1f}  max {max(cpu or [0]):.1f}\n"
        f"Working set MB       avg {sum(ws)/max(1,len(ws)):.0f}  max {max(ws or [0]):.0f}  peak {peak_ws:.0f}\n"
        f"Private MB           avg {sum(priv)/max(1,len(priv)):.0f}  max {max(priv or [0]):.0f}\n"
        f"Ops entered          {json.dumps(ops)}\n"
        f"Engine events        {json.dumps(stats['events'])}\n"
        f"clients now          {n_clients}\n"
    )
    (base / f"{tag}-summary.txt").write_text(text)
    print(text, flush=True)


def _sender_loop(db, args, end, ops, seed: int = 11) -> None:
    rng = random.Random(seed)
    period = 60.0 / args.ops_per_min if args.ops_per_min > 0 else 1e9
    next_op = time.time()
    next_burst = time.time() + args.burst_every * (0.5 + rng.random()) if args.burst_rows else 1e18   # PCs out of step
    n_new = 0
    while time.time() < end:
        now = time.time()
        if now >= next_burst:
            with db._connect() as conn:          # one bulk commit, like an import / big capture
                for i in range(args.burst_rows):
                    conn.execute(
                        "INSERT INTO audit_log (actor, action, ts, detail) VALUES ('sim', 'import', ?, ?)",
                        (time.strftime("%Y-%m-%dT%H:%M:%SZ"), f"row {i} " + "x" * 120))
            with db._connect_raw() as rconn:
                for i in range(args.burst_rows):
                    rconn.execute(
                        "INSERT INTO tracker_dump (portal, arn_number, created_at, status) VALUES ('GST', ?, ?, 'submitted')",
                        (f"ARN{rng.randrange(10**12):012d}", time.strftime("%Y-%m-%dT%H:%M:%SZ")))
            ops["burst_rows"] += 2 * args.burst_rows
            next_burst = now + args.burst_every
        if now >= next_op:
            op = rng.choices(["edit", "create", "audit", "tracker"], [5, 1, 2, 2])[0]
            ts = time.strftime("%Y-%m-%dT%H:%M:%SZ")
            if op == "tracker":
                with db._connect_raw() as rconn:
                    rconn.execute(
                        "INSERT INTO tracker_dump (portal, arn_number, created_at, status) VALUES ('GST', ?, ?, 'submitted')",
                        (f"ARN{rng.randrange(10**12):012d}", ts))
            else:
                with db._connect() as conn:
                    if op == "edit":
                        row = conn.execute("SELECT id FROM clients ORDER BY RANDOM() LIMIT 1").fetchone()
                        if row:
                            conn.execute("UPDATE clients SET notes = ?, updated_at = ? WHERE id = ?",
                                         (f"note {rng.randrange(10**6)}", ts, row[0]))
                            conn.execute("INSERT OR REPLACE INTO client_values (client_id, column_id, value) VALUES (?, ?, ?)",
                                         (row[0], rng.randint(1, 8), f"e{rng.randrange(10**9)}"))
                    elif op == "create":
                        n_new += 1
                        cid = conn.execute(
                            "INSERT INTO clients (notes, is_archived, created_at, updated_at, client_id_token) "
                            "VALUES (?, 0, ?, ?, ?)", ("new", ts, ts, f"SIM-{os.getpid()}-{n_new}")).lastrowid
                        for col in range(1, 9):
                            conn.execute("INSERT OR IGNORE INTO client_values (client_id, column_id, value) VALUES (?, ?, ?)",
                                         (cid, col, f"n{col}-{rng.randrange(10**9)}"))
                    else:
                        conn.execute("INSERT INTO audit_log (actor, action, ts, detail) VALUES ('sim', 'edit', ?, 'detail')",
                                     (ts,))
            ops[op] += 1
            next_op += rng.expovariate(1.0 / period)
        time.sleep(0.05)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup")
    s.add_argument("--dir", required=True)
    s.add_argument("--seed-clients", type=int, default=1500)
    s.add_argument("--nodes", type=int, default=4, help="PCs in the office")
    r = sub.add_parser("run")
    r.add_argument("--dir", required=True)
    r.add_argument("--index", type=int, required=True, choices=range(0, 16))
    r.add_argument("--role", required=True, choices=("sender", "receiver"))
    r.add_argument("--minutes", type=float, default=10)
    r.add_argument("--ops-per-min", type=float, default=60, help="sender: single edits per minute")
    r.add_argument("--burst-rows", type=int, default=200, help="sender: rows per bulk burst (0 = none)")
    r.add_argument("--burst-every", type=float, default=120, help="sender: seconds between bursts")
    r.add_argument("--interval-factor", type=float, default=1.5, help="sync timer x (1.5 = mid tier, the i3)")
    a = ap.parse_args()
    {"setup": cmd_setup, "run": cmd_run}[a.cmd](a)


if __name__ == "__main__":
    main()
