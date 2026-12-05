<#
.SYNOPSIS
  Measures Sera's CPU, disk reads and Sera Sync activity (sync CPU blueprint, Part E).

.DESCRIPTION
  Samples the running Sera (installed Amas_Sera.exe, or python/pythonw running main.py) once a
  second for -Minutes, then reads logs\sync.log for the same time window. Writes a per-second
  CSV and a summary (JSON + text) to -OutDir and prints the summary.

  Same procedure as docs/design/sync-cpu-investigation-2026-11-30.md section 6, so "before" and "after"
  runs can be compared with -Compare.

  Single file on purpose: copy it to an office PC that has no source checkout.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File sync_cpu_measure.ps1 -Label before-quiet
  powershell -ExecutionPolicy Bypass -File sync_cpu_measure.ps1 -Label after-quiet -PySpy
  powershell -ExecutionPolicy Bypass -File sync_cpu_measure.ps1 -Compare before-quiet, after-quiet
#>
param(
    [string]$Label = "run",
    [double]$Minutes = 10,
    [switch]$PySpy,                   # after sampling, a 2-minute py-spy profile (py-spy must be installed)
    [string]$SeraDir = "$env:USERPROFILE\AmanAssociates_Sera",
    [string]$OutDir = "",
    [string[]]$Compare = @()          # two labels (or summary.json paths): print before/after and exit
)

$ErrorActionPreference = "Stop"
if (-not $OutDir) { $OutDir = Join-Path $SeraDir "logs\cpu-measure" }

# ------------------------------------------------------------------ compare mode

function Read-Summary([string]$nameOrPath) {
    $path = $nameOrPath
    if (-not (Test-Path $path)) { $path = Join-Path (Join-Path $OutDir $nameOrPath) "summary.json" }
    if (-not (Test-Path $path)) { throw "No summary found for '$nameOrPath' ($path)" }
    return Get-Content $path -Raw | ConvertFrom-Json
}

if ($Compare.Count -eq 1 -and $Compare[0] -match ',') { $Compare = @($Compare[0] -split ',' | ForEach-Object { $_.Trim() }) }
if ($Compare.Count -gt 0) {
    if ($Compare.Count -ne 2) { throw "-Compare needs exactly two labels: before, after" }
    $a = Read-Summary $Compare[0]
    $b = Read-Summary $Compare[1]
    $rows = @(
        @("CPU average (% of one core)", "cpu_avg"),
        @("CPU 95th percentile", "cpu_p95"),
        @("CPU max", "cpu_max"),
        @("Disk read, MB per minute", "read_mb_per_min"),
        @("Seconds reading > 1 MB/s", "busy_read_seconds"),
        @("Sync sessions per minute", "sessions_per_min"),
        @("Sessions that moved data", "sessions_moved"),
        @("Changes received", "received"),
        @("'database is locked' lines", "locked_lines"),
        @("Vector store failures", "vector_store_failures"),
        @("Unreachable-PC attempts", "unreachable"),
        @("Skipped by back-off", "skipped_by_backoff"),
        @("Skipped as in sync", "skipped_in_sync"),
        @("Received already here", "already_here"),
        @("Lock waits", "lock_waits")
    )
    "{0,-30} {1,14} {2,14} {3,9}" -f "", $a.label, $b.label, "change"
    "{0,-30} {1,14} {2,14} {3,9}" -f "", "($($a.version))", "($($b.version))", ""
    foreach ($r in $rows) {
        $x = $a.($r[1]); $y = $b.($r[1])
        $chg = ""
        if ($null -ne $x -and $null -ne $y -and [double]$x -ne 0) {
            $chg = "{0:+0;-0;0}%" -f ((([double]$y - [double]$x) / [double]$x) * 100)
        }
        $xs = if ($null -eq $x) { "n/a" } else { "$x" }
        $ys = if ($null -eq $y) { "n/a" } else { "$y" }
        "{0,-30} {1,14} {2,14} {3,9}" -f $r[0], $xs, $ys, $chg
    }
    ""
    "Sessions per minute needs the 'sync activity' line in sync.log, which only builds with"
    "Part A (sync-cpu-part-a) write; on an older build it shows n/a."
    exit 0
}

# ------------------------------------------------------------------ find Sera

function Find-Sera {
    # A venv's pythonw.exe (and a one-file exe) is only a launcher that starts the real process
    # as its child with the same command line: prefer the child, which does the work.
    $cands = @(Get-CimInstance Win32_Process -Filter "Name='Amas_Sera.exe'")
    if ($cands.Count -eq 0) {
        $cands = @(Get-CimInstance Win32_Process -Filter "Name='pythonw.exe' OR Name='python.exe'" |
            Where-Object { $_.CommandLine -match '(^|[\s"\\/])main\.py' })
    }
    if ($cands.Count -eq 0) { return $null }
    $ids = @($cands | ForEach-Object { $_.ProcessId })
    $child = $cands | Where-Object { $ids -contains $_.ParentProcessId } | Sort-Object CreationDate | Select-Object -First 1
    $pick = if ($child) { $child } else { $cands | Sort-Object CreationDate | Select-Object -First 1 }
    return Get-Process -Id $pick.ProcessId
}

$proc = Find-Sera
if (-not $proc) { throw "Sera is not running (no Amas_Sera.exe, no python running main.py)." }
$procId = $proc.Id
$version = "source"
try {
    if ($proc.Path -and $proc.ProcessName -eq "Amas_Sera") {
        $version = (Get-Item $proc.Path).VersionInfo.ProductVersion
        if (-not $version) { $version = (Get-Item $proc.Path).VersionInfo.FileVersion }
    }
} catch { }

$runDir = Join-Path $OutDir $Label
New-Item -ItemType Directory -Force -Path $runDir | Out-Null
$csvPath = Join-Path $runDir "samples.csv"

$seconds = [int]([math]::Round($Minutes * 60))
Write-Host ("Measuring {0} (pid {1}, version {2}) for {3} s -> {4}" -f $proc.ProcessName, $procId, $version, $seconds, $runDir)
Write-Host "Keep Sera minimised to the tray and leave the PC alone until this finishes."

# ------------------------------------------------------------------ sample once a second

function Read-Io([int]$id) {
    $c = Get-CimInstance Win32_Process -Filter "ProcessId=$id" -Property ReadTransferCount
    if (-not $c) { return $null }
    return [double]$c.ReadTransferCount
}

$cores = [Environment]::ProcessorCount
$start = Get-Date
$sw = [Diagnostics.Stopwatch]::StartNew()
$proc.Refresh()
$lastCpu = $proc.TotalProcessorTime.TotalSeconds
$lastRead = Read-Io $procId
$lastT = $sw.Elapsed.TotalSeconds
$samples = New-Object System.Collections.Generic.List[object]
"time,cpu_pct_one_core,read_mb_s" | Out-File -FilePath $csvPath -Encoding utf8

for ($i = 1; $i -le $seconds; $i++) {
    $wait = $i - $sw.Elapsed.TotalSeconds
    if ($wait -gt 0) { Start-Sleep -Milliseconds ([int]($wait * 1000)) }
    try { $proc.Refresh() } catch { Write-Warning "Sera exited during the measurement."; break }
    if ($proc.HasExited) { Write-Warning "Sera exited during the measurement."; break }
    $t = $sw.Elapsed.TotalSeconds
    $cpu = $proc.TotalProcessorTime.TotalSeconds
    $read = Read-Io $procId
    if ($null -eq $read) { Write-Warning "Sera exited during the measurement."; break }
    $dt = [math]::Max(0.001, $t - $lastT)
    $cpuPct = [math]::Round((($cpu - $lastCpu) / $dt) * 100, 1)
    $readMbS = [math]::Round((($read - $lastRead) / 1MB) / $dt, 2)
    $lastCpu = $cpu; $lastRead = $read; $lastT = $t
    $samples.Add([pscustomobject]@{ cpu = $cpuPct; read = $readMbS })
    ("{0},{1},{2}" -f (Get-Date).ToString("HH:mm:ss"), $cpuPct, $readMbS) | Out-File -FilePath $csvPath -Append -Encoding utf8
    if ($i % 60 -eq 0) { Write-Host ("  {0} of {1} min" -f ($i / 60), [math]::Round($seconds / 60, 1)) }
}
$end = Get-Date

# ------------------------------------------------------------------ sync.log for the same window

$logDir = Join-Path $SeraDir "logs"
$logLines = New-Object System.Collections.Generic.List[string]
foreach ($name in @("sync.log.3", "sync.log.2", "sync.log.1", "sync.log")) {
    $p = Join-Path $logDir $name
    if (-not (Test-Path $p)) { continue }
    # Sera keeps sync.log open for writing: open it shared, or Windows refuses.
    $share = [IO.FileShare]"ReadWrite, Delete"
    $fs = New-Object IO.FileStream -ArgumentList $p, ([IO.FileMode]::Open), ([IO.FileAccess]::Read), $share
    $reader = New-Object IO.StreamReader($fs)
    try { while ($null -ne ($l = $reader.ReadLine())) { $logLines.Add($l) } } finally { $reader.Close() }
}

$s = @{ sessions_moved = 0; sent = 0; received = 0; locked_lines = 0; vector_store_failures = 0;
        unreachable = 0; failed = 0; activity_lines = 0; activity_sessions = 0; activity_seconds = 0;
        skipped_by_backoff = 0; stall_checks = 0; skipped_in_sync = 0; in_sync_lines = 0;
        already_here = 0; lock_waits = 0; part_c_lines = 0 }
$inWindow = $false
foreach ($l in $logLines) {
    if ($l.Length -ge 19 -and $l[4] -eq '-' -and $l[10] -eq ' ') {
        $ts = [datetime]::MinValue
        $inWindow = [datetime]::TryParseExact($l.Substring(0, 19), "yyyy-MM-dd HH:mm:ss",
            [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::None, [ref]$ts) -and
            $ts -ge $start -and $ts -le $end
    }
    if (-not $inWindow) { continue }                       # traceback lines follow their header line
    if ($l -match 'synced with \S+: (\d+) sent, (\d+) received') {
        $s.sessions_moved++; $s.sent += [int]$Matches[1]; $s.received += [int]$Matches[2]
    }
    if ($l -match 'database is locked') { $s.locked_lines++ }
    if ($l -match 'could not store the vectors') { $s.vector_store_failures++ }
    if ($l -match 'did not complete: (.*)') {
        $s.failed++
        if ($Matches[1] -match '^unreachable') { $s.unreachable++ }
    }
    if ($l -match 'sync activity: (\d+) s, (\d+) sessions .* (\d+) skipped by back-off, (\d+) stall checks') {
        $s.activity_lines++
        $s.activity_seconds += [int]$Matches[1]; $s.activity_sessions += [int]$Matches[2]
        $s.skipped_by_backoff += [int]$Matches[3]; $s.stall_checks += [int]$Matches[4]
    }
    if ($l -match 'sync activity: .* (\d+) skipped as in sync') {     # Part B on
        $s.in_sync_lines++; $s.skipped_in_sync += [int]$Matches[1]
    }
    if ($l -match 'sync activity: .* (\d+) received already here, (\d+) lock waits') {     # Part C on
        $s.part_c_lines++; $s.already_here += [int]$Matches[1]; $s.lock_waits += [int]$Matches[2]
    }
}

# ------------------------------------------------------------------ summary

$cpuVals = @($samples | ForEach-Object { $_.cpu } | Sort-Object)
$readVals = @($samples | ForEach-Object { $_.read })
$n = $cpuVals.Count
if ($n -eq 0) { throw "No samples taken." }
$minutesTaken = [math]::Round($n / 60.0, 2)
$sessionsPerMin = $null
if ($s.activity_seconds -gt 0) { $sessionsPerMin = [math]::Round($s.activity_sessions / ($s.activity_seconds / 60.0), 2) }

$summary = [ordered]@{
    label = $Label
    version = $version
    process = $proc.ProcessName
    cores = $cores
    started = $start.ToString("yyyy-MM-dd HH:mm:ss")
    minutes = $minutesTaken
    cpu_avg = [math]::Round(($cpuVals | Measure-Object -Average).Average, 1)
    cpu_median = $cpuVals[[int][math]::Floor(($n - 1) * 0.5)]
    cpu_p95 = $cpuVals[[int][math]::Floor(($n - 1) * 0.95)]
    cpu_max = $cpuVals[$n - 1]
    read_mb_total = [math]::Round(($readVals | Measure-Object -Sum).Sum, 1)
    read_mb_per_min = [math]::Round(($readVals | Measure-Object -Sum).Sum / [math]::Max(0.01, $minutesTaken), 1)
    busy_read_seconds = @($readVals | Where-Object { $_ -gt 1 }).Count
    sessions_per_min = $sessionsPerMin
    sessions_moved = $s.sessions_moved
    sent = $s.sent
    received = $s.received
    locked_lines = $s.locked_lines
    vector_store_failures = $s.vector_store_failures
    failed = $s.failed
    unreachable = $s.unreachable
    skipped_by_backoff = if ($s.activity_lines) { $s.skipped_by_backoff } else { $null }
    stall_checks = if ($s.activity_lines) { $s.stall_checks } else { $null }
    skipped_in_sync = if ($s.in_sync_lines) { $s.skipped_in_sync } else { $null }
    already_here = if ($s.part_c_lines) { $s.already_here } else { $null }
    lock_waits = if ($s.part_c_lines) { $s.lock_waits } else { $null }
}
$summary | ConvertTo-Json | Out-File -FilePath (Join-Path $runDir "summary.json") -Encoding utf8

$text = @"
Sera CPU measurement '$Label'  ($($summary.process) $version, $cores cores)
Window: $($summary.started), $minutesTaken min

CPU (% of one core)     average $($summary.cpu_avg), median $($summary.cpu_median), 95th pct $($summary.cpu_p95), max $($summary.cpu_max)
Disk reads              $($summary.read_mb_total) MB total, $($summary.read_mb_per_min) MB/min, $($summary.busy_read_seconds) s above 1 MB/s

sync.log in the same window
  sessions per minute   $(if ($null -eq $sessionsPerMin) { 'n/a (no "sync activity" line: older build, or under 5 min)' } else { $sessionsPerMin })
  moved data            $($s.sessions_moved) sessions, $($s.sent) sent, $($s.received) received
  database is locked    $($s.locked_lines) lines
  vector store failed   $($s.vector_store_failures)
  failed sessions       $($s.failed) ($($s.unreachable) unreachable)
  skipped by back-off   $(if ($s.activity_lines) { $s.skipped_by_backoff } else { 'n/a' })
  stall checks          $(if ($s.activity_lines) { $s.stall_checks } else { 'n/a' })
  skipped as in sync    $(if ($s.in_sync_lines) { $s.skipped_in_sync } else { 'n/a (before Part B)' })
  received already here $(if ($s.part_c_lines) { $s.already_here } else { 'n/a (before Part C)' })
  lock waits            $(if ($s.part_c_lines) { $s.lock_waits } else { 'n/a (before Part C)' })
"@
$text | Out-File -FilePath (Join-Path $runDir "summary.txt") -Encoding utf8
Write-Host ""
Write-Host $text

# ------------------------------------------------------------------ optional profile

if ($PySpy) {
    $spy = Get-Command py-spy -ErrorAction SilentlyContinue
    if (-not $spy) {
        Write-Warning "py-spy not found (pip install --user py-spy); profile skipped."
    } else {
        $out = Join-Path $runDir "profile.txt"
        Write-Host "Profiling for 120 s (the app runs slower while profiled) -> $out"
        & $spy.Source record --pid $procId --duration 120 --rate 25 --format raw --threads --native -o $out
    }
}
Write-Host ""
Write-Host "Saved in $runDir"
