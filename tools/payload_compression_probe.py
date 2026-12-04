"""
tools/payload_compression_probe.py - Lean Sync P0: how well do real portal pages compress?
==========================================================================================
Reads a sample of tracker_dump.raw_payload_json from this PC's rawPayload.db (read only), compresses
each with zlib (levels 1, 6, 9) and, if the `zstandard` package is installed, with zstd (levels 3 and
19, with and without a trained dictionary), and prints sizes, ratios and time per page.

    python tools/payload_compression_probe.py [--rows 3000] [--seed 1]

Decision rule (blueprint section 6, P0): use zlib (built in) unless zstd is at least 30% smaller.
Refuses while Sera is open. Prints counts, bytes and times only - never page text.
"""

import random
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import zlib  # noqa: E402


def measure(samples: Sequence[bytes], name: str, pack: Callable[[bytes], bytes]) -> Dict[str, float]:
    """Total packed bytes and mean milliseconds per page for ``pack`` over ``samples``."""
    total_in = sum(len(s) for s in samples)
    t0 = time.perf_counter()
    total_out = sum(len(pack(s)) for s in samples)
    ms = (time.perf_counter() - t0) * 1000.0 / max(1, len(samples))
    return {"name": name, "in": total_in, "out": total_out,
            "ratio": total_out / total_in if total_in else 0.0, "ms": ms}


def run(samples: Sequence[bytes]) -> List[Dict[str, float]]:
    """All measurements, zlib first."""
    results = [measure(samples, f"zlib level {lv}", lambda b, lv=lv: zlib.compress(b, lv)) for lv in (1, 6, 9)]
    try:
        import zstandard as zstd
    except ImportError:
        return results
    for lv in (3, 19):
        c = zstd.ZstdCompressor(level=lv)
        results.append(measure(samples, f"zstd level {lv}", c.compress))
    train, test = list(samples[::2]), list(samples[1::2])
    if len(train) >= 100 and test:
        try:
            dic = zstd.train_dictionary(112_640, train)
            c = zstd.ZstdCompressor(level=3, dict_data=dic)
            results.append(measure(test, "zstd level 3 + dictionary (held-out half)", c.compress))
            results.append(measure(test, "zstd level 3 alone (same half)", zstd.ZstdCompressor(level=3).compress))
        except Exception as exc:                                 # too little or too uniform data
            print(f"(zstd dictionary skipped: {exc})")
    return results


def verdict(results: Sequence[Dict[str, float]]) -> str:
    zl = next((r for r in results if r["name"] == "zlib level 6"), None)
    zs = [r for r in results if r["name"].startswith("zstd") and "alone" not in r["name"]]
    if not zl or not zs:
        return "zstd not measured: use zlib (blueprint P0)."
    best = min(zs, key=lambda r: r["ratio"])
    if best["ratio"] <= 0.70 * zl["ratio"]:
        return f"{best['name']} is at least 30% smaller than zlib 6: worth the extra dependency."
    return "zstd is not 30% smaller than zlib 6: use zlib (blueprint P0)."


def load_samples(rows: int, seed: int) -> List[bytes]:
    from tools.sera_tool_common import app_dir_default, app_is_running, open_database
    if app_is_running():
        raise SystemExit("Close Sera first (this tool reads the database directly).")
    db = open_database(app_dir_default())
    with db._connect_raw() as conn:
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM tracker_dump WHERE raw_payload_json IS NOT NULL AND raw_payload_json != ''")]
        random.Random(seed).shuffle(ids)
        out: List[bytes] = []
        for i in ids[:rows]:
            row = conn.execute("SELECT raw_payload_json FROM tracker_dump WHERE id = ?", (i,)).fetchone()
            if row and row[0]:
                from sera_db.payload_codec import decode
                out.append(decode(row[0]).encode("utf-8"))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    rows = int(argv[argv.index("--rows") + 1]) if "--rows" in argv else 3000
    seed = int(argv[argv.index("--seed") + 1]) if "--seed" in argv else 1
    samples = load_samples(rows, seed)
    if not samples:
        print("No portal pages found.")
        return 1
    print(f"{len(samples)} pages, {sum(map(len, samples)) / 1_048_576:.1f} MB as text")
    results = run(samples)
    for r in results:
        print(f"  {r['name']:<42} {r['out'] / 1_048_576:8.2f} MB   {r['ratio'] * 100:5.1f}% of original   {r['ms']:.2f} ms/page")
    print(verdict(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
