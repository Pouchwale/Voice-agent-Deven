# Shared by ops\deploy.ps1 and ops\rollback.ps1 (dot-sourced). Audit 2026-12-02, T-5; WS4b of the P0 plan.
# Keep this file ASCII: Windows PowerShell 5.1 reads a file without a byte-order mark as ANSI.
#
# Layout:  <ReleasesRoot>\<id>\           one folder per release: the code only, never data or keys
#          <ReleasesRoot>\history.log     every deploy / rollback, one line each
#          <ReleasesRoot>\previous.txt    the release that was live before the last switch (rollback goes there)
#          <Live>                         a junction to the release that runs; the supervisor tasks start from it

$Utf8NoBom = New-Object System.Text.UTF8Encoding $false

function Write-Step([string]$Text) { Write-Host "  $Text" }

function Get-LiveTarget([string]$Live) {
    # the release folder the junction points to, or $null when there is no junction yet
    if (-not (Test-Path -LiteralPath $Live)) { return $null }
    $item = Get-Item -LiteralPath $Live -Force
    if ($item.LinkType -ne "Junction") { throw "$Live exists but is not a junction: move it away first (nothing was changed)" }
    return "$(@($item.Target)[0])".TrimEnd("\")
}

function Set-LiveTarget([string]$Live, [string]$Target) {
    # rmdir on a junction removes the link only, never the release it points to (Remove-Item -Recurse could)
    if (Test-Path -LiteralPath $Live) {
        $null = Get-LiveTarget $Live  # refuses a real folder
        & cmd.exe /c "rmdir `"$Live`" >nul 2>nul"
        if (Test-Path -LiteralPath $Live) { throw "the junction $Live could not be removed" }
    }
    & cmd.exe /c "mklink /J `"$Live`" `"$Target`" >nul 2>nul"
    if ((Get-LiveTarget $Live) -ne $Target.TrimEnd("\")) { throw "the junction $Live could not be pointed to $Target" }
}

function Read-Manifest([string]$Folder) {
    $file = Join-Path $Folder "RELEASE.json"
    if (-not (Test-Path -LiteralPath $file)) { return $null }
    try { return [System.IO.File]::ReadAllText($file) | ConvertFrom-Json } catch { return $null }
}

function Get-ChangedPackageLists([string]$Release, [string]$Installed) {
    # the package lists whose text in the release differs from the installed ones (the deploy notes them). Line endings
    # do not count: the live folder and a worktree can hold the same file with LF and with CRLF (3 Dec dry run).
    foreach ($list in @("backend\requirements.txt", "frontend\package-lock.json")) {
        $mine = Join-Path $Release $list
        $theirs = Join-Path $Installed $list
        if ((Test-Path -LiteralPath $mine) -and (Test-Path -LiteralPath $theirs)) {
            $a = [System.IO.File]::ReadAllText($mine).Replace("`r`n", "`n")
            $b = [System.IO.File]::ReadAllText($theirs).Replace("`r`n", "`n")
            if ($a -cne $b) { $list }
        }
    }
}

function Get-SourceProblem([string]$Source, $LiveManifest) {
    # Why a release built from $Source would drop code that runs now, or $null when it may be built (roadmap A1, 3 Dec):
    # a release from an older folder, such as the main folder still at 6808351, would silently remove all the P0 work.
    # The live release's commit must be in the source's history; and when that release also held uncommitted changes, a
    # source still at that same commit cannot hold them. A later commit passes (git cannot tell whether it holds them),
    # so this check is complete only once a release built from a commit is live.
    # git runs through cmd.exe with its messages dropped: Windows PowerShell 5.1 can turn them into errors.
    if (-not $LiveManifest -or "$($LiveManifest.sha)".Length -ne 40) { return $null }  # the first deploy
    $live = "$($LiveManifest.sha)"
    $out = & cmd.exe /c "git -C `"$Source`" rev-parse HEAD 2>nul"  # (not inside "$(...)": that eats the inner quotes)
    $head = "$out".Trim()
    if ($head.Length -ne 40) { return "$Source is not a git folder" }
    & cmd.exe /c "git -C `"$Source`" merge-base --is-ancestor $live HEAD >nul 2>nul"
    $code = $LASTEXITCODE
    if ($code -eq 1) {
        return "$Source (at $($head.Substring(0, 12))) does not contain the live release's commit $($live.Substring(0, 12))"
    }
    if ($code -ne 0) { return "the live release's commit $($live.Substring(0, 12)) is not in the git history of $Source" }
    if ($LiveManifest.dirty -and $head -eq $live) {
        return ("the live release is $($live.Substring(0, 12)) plus changes that were never committed, and $Source is " +
                "still at that commit, so a release from it would drop them")
    }
    return $null
}

function Write-History([string]$ReleasesRoot, [string]$Text) {
    $line = "{0} {1} (by {2}\{3})" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Text, $env:USERDOMAIN, $env:USERNAME
    [System.IO.File]::AppendAllText((Join-Path $ReleasesRoot "history.log"), $line + "`r`n", $Utf8NoBom)
}

function Invoke-Heer([string]$Method, [string]$Path, $Body = $null, [int]$TimeoutSec = 15) {
    # the local backend; returns @{ ok; status; data; error }
    $uri = "http://127.0.0.1:$Port$Path"
    $headers = @{ "X-Actor" = "deploy script" }
    try {
        if ($null -ne $Body) {
            $json = $Body | ConvertTo-Json -Compress
            $data = Invoke-RestMethod -Method $Method -Uri $uri -Headers $headers -Body $json -ContentType "application/json" `
                -TimeoutSec $TimeoutSec
        } else {
            $data = Invoke-RestMethod -Method $Method -Uri $uri -Headers $headers -TimeoutSec $TimeoutSec
        }
        return @{ ok = $true; status = 200; data = $data; error = "" }
    } catch {
        $status = 0
        if ($_.Exception.Response) { $status = [int]$_.Exception.Response.StatusCode }
        $detail = "$($_.ErrorDetails.Message)"
        if (-not $detail) { $detail = $_.Exception.Message }
        return @{ ok = $false; status = $status; data = $null; error = $detail }
    }
}

function Get-Health { return (Invoke-Heer "GET" "/api/health" $null 5) }

function Wait-Drained([int]$TimeoutMin) {
    # $true once no call is in progress; prints who is still talking whenever that changes
    $until = (Get-Date).AddMinutes($TimeoutMin)
    $last = -1
    while ((Get-Date) -lt $until) {
        $r = Invoke-Heer "GET" "/api/admin/drain"
        if ($r.ok) {
            $n = [int]$r.data.active_calls
            if ($n -eq 0) { return $true }
            if ($n -ne $last) {
                $calls = @($r.data.calls | ForEach-Object { "$($_.direction) $($_.channel) call $($_.uuid.Substring(0, 8)) ($($_.status))" })
                Write-Step ("waiting for {0} call(s) to end: {1}" -f $n, ($calls -join "; "))
                $last = $n
            }
        } else {
            Write-Step "the backend did not answer ($($r.error)); asking again"
        }
        Start-Sleep -Seconds 5
    }
    return $false
}

function Wait-Release([string]$Id, [int]$TimeoutSec) {
    # $true once /api/health names this release
    $until = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $until) {
        $h = Get-Health
        if ($h.ok -and "$($h.data.release)" -eq $Id) { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}

function Restart-Dashboard([string]$Live, [int]$DashboardPort) {
    # the supervised dashboard runs node from <Live>\frontend: stop it and its supervisor starts the new release
    $c = Get-NetTCPConnection -LocalPort $DashboardPort -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $c) { Write-Step "dashboard: nothing listens on port $DashboardPort (its supervisor will start it)"; return }
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $($c.OwningProcess)" -ErrorAction SilentlyContinue
    $cmdLine = "$($proc.CommandLine)"
    if ($cmdLine.IndexOf("$Live\frontend", [StringComparison]::OrdinalIgnoreCase) -lt 0) {
        Write-Step "dashboard: the one on port $DashboardPort does not run from $Live (a start-all.bat window?); restart it yourself"
        return
    }
    & cmd.exe /c "taskkill /PID $($c.OwningProcess) /T /F >nul 2>nul"
    $until = (Get-Date).AddSeconds(150)
    while ((Get-Date) -lt $until) {
        Start-Sleep -Seconds 3
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:$DashboardPort/" -UseBasicParsing -TimeoutSec 5
            if ($r.StatusCode -eq 200) { Write-Step "dashboard: running the new release"; return }
        } catch { }
    }
    Write-Step "dashboard: not back within 150 s; its supervisor keeps trying (see supervisor-dashboard.log)"
}
