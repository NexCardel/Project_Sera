"""
tools/SDISv2 - SDIS v2: one maxPage per page link, fields picked on it, a structural reader on every PC
=======================================================================================================
Plan: docv2/Blueprint/sdis-v2-production-blueprint.md. Nothing here imports SDISv1 (core/sdis): the
engine's helpers that came from it (keys, align, labels, identity, tables, paths) are SDISv2's own copies.

  engine/            the pre-dev pieces (tools/pre_dev/class_diff), ported as one package: comp pages,
                     record sets and card match, pairing (serial + guarded rescue), the serial maxPage and its
                     variants, the prove step, the changelog, the ledger, the catalog and its UI, the field
                     resolver. engine/adapter.py cuts every read to the production read's shape (fix 2).

  reader.py          Part A  - the field reader on every PC: published fields read from the recorder's raw
                               read; the client from the SGT session; a page that fits no variant reads nothing
  recording.py       Part B  - the day file as a changelog (every read kept, at diff size)
  tap.py             A + B   - the hook SGT hands its pages to (the v1 recorder's face: offer / set_reader)
  catalog_process.py Part C  - the catalog's ingest and build in a child process (admin PC)
  published.py       Part D  - the published document, the synced table, the local file every PC reads
  publishing.py      Part D  - the catalog -> the synced table and the local file
  cli.py             python -m tools.SDISv2 ...

Data: <home>/AmanAssociates_Sera/sdis2 (engine/paths.py; SDISV2_DATA_DIR overrides it), the catalog in its
catalog/ folder. The recorder's day files stay in <Sera data>/sdis_capture.
"""

VERSION = "2.0.0"
