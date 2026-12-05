<#
Removes Heer's supervision from this PC (the undo of ops\install-tasks.ps1; WS4a of the P0 plan).

Run it in an ELEVATED Windows PowerShell:
  powershell -NoProfile -ExecutionPolicy Bypass -File ops\uninstall-tasks.ps1 -WhatIf   # shows every step, changes nothing
  powershell -NoProfile -ExecutionPolicy Bypass -File ops\uninstall-tasks.ps1

  1. Stops and removes the tasks \Heer\Heer backend, tunnel and dashboard. Stopping a supervisor stops what it runs:
     Heer's backend, tunnel and dashboard go down now (calls in progress are cut), so do this outside calling hours.
  2. Puts the sleep settings saved by install-tasks.ps1 back (backend\data\power-before-heer.json, then renamed so a
     later install saves the values of that day). -NoPower leaves the sleep settings as they are.
Afterwards Heer runs as before: start-all.bat.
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

Write-Host "Removing Heer supervision for $Root$(if ($WhatIf) { ' (dry run: nothing is changed)' })"
if (-not $WhatIf -and -not (Test-Admin)) {
    throw "Run this in an elevated Windows PowerShell (right-click > Run as administrator), or add -WhatIf for a dry run."
}

Write-Host "1. Tasks"
foreach ($part in $Parts) {
    $name = Get-TaskName $part
    $task = Get-ScheduledTask -TaskPath $TaskPath -TaskName $name -ErrorAction SilentlyContinue
    if (-not $task) { Write-Host "  no task $TaskPath$name"; continue }
    Invoke-Step "stop and remove $TaskPath$name (its $part stops with it)" {
        Stop-ScheduledTask -TaskPath $TaskPath -TaskName $name -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskPath $TaskPath -TaskName $name -Confirm:$false
    }
}

Write-Host "2. Sleep settings"
$backup = Join-Path (Get-HeerPaths $Root).data $PowerBackupName
if ($NoPower) {
    Write-Host "  left as they are (-NoPower)"
} elseif (-not (Test-Path $backup)) {
    Write-Host "  nothing saved by install-tasks.ps1 ($backup): left as they are"
} else {
    $saved = [System.IO.File]::ReadAllText($backup) | ConvertFrom-Json
    foreach ($v in @($saved.values)) {
        Invoke-Step "set $($v.what) back to $($v.ac)" { Set-PowerAcValue $saved.scheme $v.sub $v.setting ([long]$v.ac) }
    }
    $done = $backup -replace '\.json$', ".restored-$(Get-Date -Format 'yyyyMMdd-HHmmss').json"
    Invoke-Step "keep the saved values as $done" { Move-Item -Path $backup -Destination $done }
}
Write-Host "Done$(if ($WhatIf) { ' (dry run)' }). Start Heer by hand again with start-all.bat."
