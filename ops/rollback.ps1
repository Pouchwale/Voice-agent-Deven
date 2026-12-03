<#
Puts back the release that was live before the last deploy (audit 2026-12-02, T-5; WS4b of the P0 plan), the same safe
way as a deploy: new calls pause, the script waits until no call is in progress, <Live> switches, the backend restarts
cleanly through the supervisor and /api/health must name the old release.

  powershell -NoProfile -ExecutionPolicy Bypass -File ops\rollback.ps1              # the release before the last deploy
  powershell -NoProfile -ExecutionPolicy Bypass -File ops\rollback.ps1 -To <id>     # any built release (deploy.ps1 -List)

Run it from any release (the scripts are the same): it reads <ReleasesRoot>\previous.txt.
Keep this file ASCII (Windows PowerShell 5.1).
#>
[CmdletBinding()]
param(
    [string]$To = "",
    [string]$ReleasesRoot = "D:\Heer-releases",
    [string]$Live = "D:\Heer-live",
    [int]$Port = 8100,
    [int]$DashboardPort = 3100,
    [int]$DrainTimeoutMin = 15,
    [switch]$SkipDashboard
)

$ErrorActionPreference = "Stop"
if (-not $To) {
    $file = Join-Path $ReleasesRoot "previous.txt"
    if (-not (Test-Path -LiteralPath $file)) { throw "No previous release is recorded in ${file}: name one with -To <id>." }
    $To = "$(Get-Content -LiteralPath $file -TotalCount 1)".Trim()
}
Write-Host "Rolling back to release $To"
$deploy = Join-Path $PSScriptRoot "deploy.ps1"
& $deploy -Release $To -ReleasesRoot $ReleasesRoot -Live $Live -Port $Port -DashboardPort $DashboardPort `
    -DrainTimeoutMin $DrainTimeoutMin -SkipDashboard:$SkipDashboard
