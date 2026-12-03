# Shared by ops\install-tasks.ps1 and ops\uninstall-tasks.ps1 (dot-sourced: runs in the caller's scope, so Invoke-Step
# sees the caller's -WhatIf). Keep this file ASCII: Windows PowerShell 5.1 reads a file without a byte-order mark as ANSI.

$TaskPath = "\Heer\"
$Parts = @("backend", "tunnel", "dashboard")
$PowerBackupName = "power-before-heer.json"

# Where the data, the keys and the Python are: a release (D:\Heer-live, WS4b) names them in RELEASE.json, a checkout
# keeps them in backend\.
function Get-HeerPaths([string]$Root) {
    $m = $null
    $file = Join-Path $Root "RELEASE.json"
    if (Test-Path -LiteralPath $file) { try { $m = [System.IO.File]::ReadAllText($file) | ConvertFrom-Json } catch { } }
    $paths = @{ release = $null; data = (Join-Path $Root "backend\data"); env = (Join-Path $Root "backend\.env")
                python = (Join-Path $Root "backend\.venv\Scripts\python.exe") }
    if ($m) {
        $paths.release = "$($m.id)"
        if ($m.data_dir) { $paths.data = "$($m.data_dir)" }
        if ($m.env_file) { $paths.env = "$($m.env_file)" }
        if ($m.python) { $paths.python = "$($m.python)" }
    }
    return $paths
}

function Get-TaskName([string]$Part) { return "Heer $Part" }

function Test-Admin {
    $me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    return $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Invoke-Step([string]$Text, [scriptblock]$Action) {
    if ($WhatIf) { Write-Host "  would: $Text" } else { Write-Host "  $Text"; & $Action }
}

# The sleep settings Heer needs on mains power: 0 = never sleep, never hibernate, do nothing when the lid closes.
function Get-SleepSettings {
    $list = @(
        @{ Sub = "SUB_SLEEP"; Setting = "STANDBYIDLE"; What = "sleep after (mains power)" },
        @{ Sub = "SUB_SLEEP"; Setting = "HIBERNATEIDLE"; What = "hibernate after (mains power)" }
    )
    if (@(Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue).Count -gt 0) {  # a laptop: closing the lid sleeps
        $list += @{ Sub = "SUB_BUTTONS"; Setting = "LIDACTION"; What = "when the lid is closed (mains power)" }
    }
    return $list
}

function Get-ActiveScheme {
    $line = "$(powercfg /getactivescheme)"
    if ($line -match '([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})') { return $Matches[1] }
    throw "powercfg did not name the active power scheme"
}

function Get-PowerAcValue([string]$Scheme, [string]$Sub, [string]$Setting) {
    # (stderr redirected inside cmd: in Windows PowerShell 5.1 with "Stop", 2>$null on a native program throws)
    $out = @(& cmd.exe /c "powercfg /query $Scheme $Sub $Setting 2>nul")
    if ($LASTEXITCODE -ne 0) { return $null }  # the setting does not exist on this PC
    $labelled = $out | Where-Object { $_ -match 'Current AC Power Setting Index:\s*0x([0-9a-fA-F]+)' } | Select-Object -First 1
    if (-not $labelled) {
        # Another display language: the last two hex values are the current AC and DC values, in that order.
        $hex = @($out | Where-Object { $_ -match '0x[0-9a-fA-F]+' })
        if ($hex.Count -lt 2) { return $null }
        $labelled = $hex[$hex.Count - 2]
    }
    if ("$labelled" -match '0x([0-9a-fA-F]+)') { return [Convert]::ToInt64($Matches[1], 16) }
    return $null
}

function Set-PowerAcValue([string]$Scheme, [string]$Sub, [string]$Setting, [long]$Value) {
    powercfg /setacvalueindex $Scheme $Sub $Setting $Value
    if ($LASTEXITCODE -ne 0) { throw "powercfg could not set $Sub $Setting to $Value" }
    if ($Scheme -eq (Get-ActiveScheme)) { powercfg /setactive $Scheme | Out-Null }
}
