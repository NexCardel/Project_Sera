@echo off
REM SDIS catalog (pre-dev, not in the app): every link of every portal, one picker page each, fields kept in SQLite.
REM Opens the catalog in your browser at http://127.0.0.1:8765/ - close this window to stop it.
REM Data: tools\pre_dev\class_diff\output\catalog\ (catalog.db = structure only, catalog_local.db = client data, this PC only).
cd /d "%~dp0..\..\.."
set PYTHONIOENCODING=utf-8
if exist venv\Scripts\python.exe (
  venv\Scripts\python.exe tools\pre_dev\class_diff\catalog.py serve %*
) else (
  python tools\pre_dev\class_diff\catalog.py serve %*
)
pause
