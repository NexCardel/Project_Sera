"""
tools/payload_inspect.py - Lean Sync P8: look at one stored portal page, packed or not
======================================================================================
    python tools/payload_inspect.py <tracker_dump id>            sizes and format only
    python tools/payload_inspect.py <tracker_dump id> --show     also print the decoded page text

Works whether the row holds plain JSON or the packed SZ1 form (sera_db/payload_codec.py). Read only.
Refuses while Sera is open. Without --show nothing but sizes is printed; the page holds client data.
"""

import json
import sys
from pathlib import Path
from typing import Any, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sera_db import payload_codec  # noqa: E402


def describe(value: Any) -> dict:
    """Format and sizes of one stored payload value (no page text)."""
    text = payload_codec.decode(value)
    out = {"format": "SZ1 (packed)" if payload_codec.is_packed(value) else "plain text",
           "stored_bytes": payload_codec.packed_size(value),
           "text_bytes": len((text or "").encode("utf-8"))}
    out["ratio"] = round(out["stored_bytes"] / out["text_bytes"], 3) if out["text_bytes"] else None
    try:
        json.loads(text or "")
        out["valid_json"] = True
    except ValueError:
        out["valid_json"] = False
    return out


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ids = [a for a in argv if not a.startswith("--")]
    if not ids or not ids[0].isdigit():
        print(__doc__.strip().splitlines()[0])
        print("usage: python tools/payload_inspect.py <tracker_dump id> [--show]")
        return 2
    from tools.sera_tool_common import app_dir_default, app_is_running, open_database
    if app_is_running():
        print("Close Sera first (this tool reads the database directly).")
        return 1
    db = open_database(app_dir_default())
    with db._connect_raw() as conn:
        row = conn.execute("SELECT raw_payload_json FROM tracker_dump WHERE id = ?", (int(ids[0]),)).fetchone()
    if row is None:
        print(f"No tracker_dump row {ids[0]}.")
        return 1
    if row[0] is None:
        print("The row has no page.")
        return 0
    try:
        info = describe(row[0])
    except ValueError as exc:
        print(f"Cannot decode: {exc}")
        return 1
    for k, v in info.items():
        print(f"{k}: {v}")
    if "--show" in argv:
        print(payload_codec.decode(row[0]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
