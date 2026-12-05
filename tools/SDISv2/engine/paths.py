"""
tools/SDISv2/engine/paths.py - where SDISv2 keeps its data
==========================================================
data_dir(): env SDISV2_DATA_DIR if set (tests set it), else ~/<SERA_DATA_DIR_NAME>/sdis2. Never v1's
sdis folder: the two engines keep their files apart. Also write_csv(), the engine's one CSV writer
(a copy of core/sdis/paths.write_csv).
"""

import csv
import os
from pathlib import Path
from typing import Any, Dict, List

ENV = "SDISV2_DATA_DIR"


# core.vsdc.vsdc_alerts.SERA_DATA_DIR_NAME (importing core.vsdc loads Qt, which a reader on a staff PC and
# the catalog's child process must not pay for). tests/test_sdisv2_engine.py checks the two stay equal.
SERA_DATA_DIR_NAME = "AmanAssociates_Sera"


def sera_dir() -> Path:
    """<home>/<SERA_DATA_DIR_NAME>: Sera's data folder on this PC."""
    return Path.home() / SERA_DATA_DIR_NAME


def data_dir() -> Path:
    env = os.environ.get(ENV)
    if env:
        return Path(env)
    return sera_dir() / "sdis2"


def write_csv(out: Path, fields: List[str], rows: List[Dict[str, Any]]) -> Path:
    """Write rows (UTF-8 with BOM, so Excel reads it right). When `out` is open in Excel (locked),
    write beside it as _2, _3... Returns the path written."""
    out.parent.mkdir(parents=True, exist_ok=True)
    stem = out.stem
    for n in range(2, 100):
        try:
            with open(out, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
                w.writeheader()
                w.writerows(rows)
            return out
        except PermissionError:
            out = out.with_name(f"{stem}_{n}.csv")
    raise SystemExit(f"Could not write {out} - close it in Excel and run again.")
