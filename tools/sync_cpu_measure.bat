@echo off
REM Measures Sera's CPU, disk reads and Sera Sync activity for 10 minutes (sync CPU blueprint,
REM Part E). Usage:  sync_cpu_measure.bat before-quiet
REM                  sync_cpu_measure.bat after-quiet -PySpy      (adds a 2-minute py-spy profile)
REM                  sync_cpu_measure.bat compare before-quiet after-quiet
REM Copy this file and sync_cpu_measure.ps1 together to the PC you measure.
if /i "%~1"=="compare" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0sync_cpu_measure.ps1" -Compare "%~2","%~3"
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0sync_cpu_measure.ps1" -Label "%~1" %2 %3 %4
)
pause
