"""
sera_db/payload_codec.py
------------------------
Lean Sync P1 (docv2/Blueprint/sync-lean-blueprint.md, section 6): one place that packs and unpacks
portal page payloads (``tracker_dump.raw_payload_json`` and friends).

Two formats live side by side for as long as needed:

* plain JSON text (what every row holds today);
* ``SZ1`` + zlib (level 6) of the UTF-8 text, as ``bytes``.

``decode`` accepts both, so code that reads a payload through it keeps working whether or not the
row has been packed yet. Nothing writes the packed form until the blueprint's P4 (all members on a
v4 build); until then this module only has to be there and be correct.

No PySide6 imports. Never logs payload text.
"""

from __future__ import annotations

import zlib
from typing import Optional, Union

MARKER = b"SZ1"
LEVEL = 6

Payload = Union[str, bytes, bytearray, memoryview, None]


def is_packed(value: Payload) -> bool:
    """True if ``value`` is in the ``SZ1`` format."""
    if isinstance(value, memoryview):
        value = value.tobytes()
    return isinstance(value, (bytes, bytearray)) and bytes(value[:len(MARKER)]) == MARKER


def encode(text: str) -> bytes:
    """``SZ1`` + the zlib-compressed UTF-8 bytes of ``text``."""
    if not isinstance(text, str):
        raise TypeError("encode() takes the payload text (str)")
    return MARKER + zlib.compress(text.encode("utf-8"), LEVEL)


def decode(value: Payload) -> Optional[str]:
    """The payload text from either format. ``None`` stays ``None``; plain text passes through.

    Raises ``ValueError`` for a packed value that is damaged (never returns half a page), and for
    bytes that are neither format.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
        if raw[:len(MARKER)] == MARKER:
            try:
                return zlib.decompress(raw[len(MARKER):]).decode("utf-8")
            except (zlib.error, UnicodeDecodeError) as exc:
                raise ValueError("damaged packed payload") from exc
        try:                                   # a plain-text payload some driver handed back as bytes
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("payload is neither plain text nor SZ1") from exc
    raise TypeError(f"unsupported payload type: {type(value).__name__}")


def _sql_decode(value):
    try:
        return decode(value)
    except (ValueError, TypeError):
        return None                         # a damaged value reads as no payload, never half a page


SQL_FUNCTION = "sera_payload"


def register(conn) -> None:
    """Lean Sync P2: ``sera_payload(raw_payload_json)`` in SQL gives the payload text whichever
    format the row holds. Every SQL read of the column goes through it (enforced by a test), so
    LIKE / json_extract keep working on packed rows. Registered on every rawPayload.db connection."""
    try:
        conn.create_function(SQL_FUNCTION, 1, _sql_decode, deterministic=True)
    except TypeError:                       # a driver without the deterministic flag
        conn.create_function(SQL_FUNCTION, 1, _sql_decode)


def packed_size(value: Payload) -> int:
    """Stored size in bytes (UTF-8 length for text)."""
    if value is None:
        return 0
    if isinstance(value, str):
        return len(value.encode("utf-8"))
    return len(value)
