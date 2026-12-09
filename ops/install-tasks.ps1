<#
Installs Tara's supervision on this PC (audit 2026-12-02, T-1; WS4a of the P0 plan, decision D2).

Run it in an ELEVATED Windows PowerShell ("Run as administrator"), with the person responsible for this PC:
  powershell -NoProfile -ExecutionPolicy Bypass -File ops\install-tasks.ps1 -WhatIf   # shows every step, changes nothing
  powershell -NoProfile -ExecutionPolicy Bypass -File ops\install-tasks.ps1           # does it

  1. Sleep: saves the current values in backend\data\power-before-heer.json (written once, never overwritten), then
     on mains power sets "sleep after" and "hibernate after" to never and, on a laptop, "when the lid is closed" to
     do nothing. Battery settings are not touched. -NoPower skips this step.
  2. Task Scheduler tasks \Tara\Tara backend, \Tara\Tara tunnel and \Tara\Tara dashboard run ops\heer-supervisor.ps1
     at start-up (before anyone logs in) and at log-on, as this Windows account without storing its password (S4U).
     Windows restarts a task that fails, every minute. The dashboard task only when this folder has a built dashboard
     (a release made by ops\deploy.ps1 has one).
  3. Starts the tasks. A part still running in a start-all.bat window is left alone: its supervisor waits until that
     window is closed, then takes over within 30 seconds.

Run it from D:\Heer-live (the junction ops\deploy.ps1 makes, WS4b): the tasks then run whichever release the junction
points to, with the data folder, keys and Python named in its RELEASE.json. Run from a checkout, they run that folder.

Undo: ops\uninstall-tasks.ps1 (removes the tasks and puts the saved sleep values back).
start-all.bat keeps working for development: it skips the backend and the tunnel while they already run.
Keep this file ASCII (Windows PowerShell 5.1).
#>
[CmdletBinding()]
param(
    [switch]$WhatIf,
    [switch]$NoPower,
    [string]$Root = ""  # (set below: Windows PowerShell 5.1 leaves $PSScriptRoot empty in param() defaults under -File)
)

$ErrorActionPreference = "Stop"
if (-not $Root) { $Root = Split-Path -Parent $PSScriptRoot }
. (Join-Path $PSScriptRoot "heer-ops-common.ps1")

Write-Host "Tara supervision for $Root$(if ($WhatIf) { ' (dry run: nothing is changed)' })"
if (-not $WhatIf -and -not (Test-Admin)) {
    throw "Run this in an elevated Windows PowerShell (right-click > Run as administrator), or add -WhatIf for a dry run."
}

# ---------------------------------------------------------------- what the tasks will run
$supervisor = Join-Path $Root "ops\heer-supervisor.ps1"
$paths = Get-HeerPaths $Root
$python = $paths.python
$envFile = $paths.env
$dataDir = $paths.data
if ($paths.release) { Write-Host "  release $($paths.release) (data $dataDir)" }
$problems = @()
foreach ($f in @($supervisor, $python, $envFile, (Join-Path $Root "ngrok-policy.yml"))) {
    if (-not (Test-Path $f)) { $problems += "missing: $f" }
}
$ngrok = (Get-Command ngrok -ErrorAction SilentlyContinue).Source
if (-not $ngrok) { $problems += "ngrok is not installed for this Windows account" }
$node = (Get-Command node -ErrorAction SilentlyContinue).Source
$builtDashboard = Test-Path (Join-Path $Root "frontend\.next\BUILD_ID")
if (-not ($node -and $builtDashboard)) {
    $Parts = @($Parts | Where-Object { $_ -ne "dashboard" })
    Write-Host "  dashboard: not supervised (no built dashboard in $Root\frontend, or no node.exe): start-all.bat starts it"
}
$url = ""
if (Test-Path $envFile) {
    foreach ($line in [System.IO.File]::ReadAllLines($envFile)) {
        if ($line -match '^\s*PUBLIC_BASE_URL\s*=\s*(\S+)') { $url = $Matches[1].Trim('"', "'") }
    }
}
if (-not $url.StartsWith("https://")) { $problems += "PUBLIC_BASE_URL in backend\.env is not an https address" }
foreach ($p in $problems) { Write-Host "  PROBLEM: $p" }
if ($problems.Count -and -not $WhatIf) { throw "Fix the problems above first; nothing was changed." }
Write-Host "  backend: $python, port 8100"
Write-Host "  tunnel:  $ngrok -> $url"

# ---------------------------------------------------------------- 1. sleep on mains power
if ($NoPower) {
    Write-Host "1. Sleep settings: left as they are (-NoPower)"
} else {
    Write-Host "1. Sleep settings on mains power"
    $backup = Join-Path $dataDir $PowerBackupName
    $scheme = Get-ActiveScheme
    $saved = @()
    foreach ($s in Get-SleepSettings) {
        $now = Get-PowerAcValue $scheme $s.Sub $s.Setting
        if ($null -eq $now) { Write-Host "  ($($s.What): not on this PC, skipped)"; continue }
        Write-Host "  $($s.What): now $now (0 = never / do nothing)"
        $saved += [ordered]@{ sub = $s.Sub; setting = $s.Setting; what = $s.What; ac = $now }
    }
    if (Test-Path $backup) {
        Write-Host "  the values from before Tara are already saved in $backup (kept as they are)"
    } else {
        $json = [ordered]@{ saved_at = (Get-Date).ToString("s"); scheme = $scheme; values = $saved } | ConvertTo-Json -Depth 4
        Invoke-Step "save them in $backup" {
            New-Item -ItemType Directory -Force -Path (Split-Path $backup) | Out-Null
            [System.IO.File]::WriteAllText($backup, $json, (New-Object System.Text.UTF8Encoding $false))
        }
    }
    foreach ($s in $saved) {
        if ($s.ac -ne 0) { Invoke-Step "set $($s.what) to 0" { Set-PowerAcValue $scheme $s.sub $s.setting 0 } }
    }
}

# ---------------------------------------------------------------- 2. the tasks
Write-Host "2. Task Scheduler tasks (run as $env:USERDOMAIN\$env:USERNAME, password not stored)"
$user = "$env:USERDOMAIN\$env:USERNAME"
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType S4U -RunLevel Limited
$taskSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew
$triggers = @((New-ScheduledTaskTrigger -AtStartup), (New-ScheduledTaskTrigger -AtLogOn -User $user))
foreach ($part in $Parts) {
    $arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$supervisor`" -Part $part -Root `"$Root`""
    if ($part -eq "tunnel") { $arguments += " -Ngrok `"$ngrok`"" }
    if ($part -eq "dashboard") { $arguments += " -Node `"$node`"" }
    $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arguments -WorkingDirectory $Root
    $name = Get-TaskName $part
    Invoke-Step "register $TaskPath$name at start-up and log-on: powershell.exe $arguments" {
        Register-ScheduledTask -TaskPath $TaskPath -TaskName $name -Action $action -Trigger $triggers -Principal $principal `
            -Settings $taskSettings -Force `
            -Description "Keeps Tara's $part running (ops\heer-supervisor.ps1). Remove with ops\uninstall-tasks.ps1." | Out-Null
    }
}

# ---------------------------------------------------------------- 3. start them
Write-Host "3. Start"
$listening = Get-NetTCPConnection -LocalPort 8100, 3100 -State Listen -ErrorAction SilentlyContinue
$tunnelWindow = @(Get-CimInstance Win32_Process -Filter "Name = 'ngrok.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -match 'http 8100\b' })
if ($listening -or $tunnelWindow.Count) {
    Write-Host "  Parts of Tara already run in start-all.bat windows. Close those windows when no call is"
    Write-Host "  in progress: the supervisors take over within 30 seconds."
}
foreach ($part in $Parts) {
    $name = Get-TaskName $part
    Invoke-Step "start $TaskPath$name" { Start-ScheduledTask -TaskPath $TaskPath -TaskName $name }
}
$logs = Join-Path $dataDir "logs"
Write-Host "Done$(if ($WhatIf) { ' (dry run)' }). Logs: $logs\supervisor-<part>.log (backend, tunnel, dashboard)."
Write-Host "Check: Task Scheduler > Task Scheduler Library > Tara. Undo: ops\uninstall-tasks.ps1"
