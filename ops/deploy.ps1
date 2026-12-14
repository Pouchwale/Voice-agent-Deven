<#
Deploys Tara safely (audit 2026-12-02, T-5; WS4b of the P0 plan): no edited folder ever runs live, and no call is cut.

  powershell -NoProfile -ExecutionPolicy Bypass -File ops\deploy.ps1 -Source D:\Heer-dev-ws4b -DryRun   # build + check only
  powershell -NoProfile -ExecutionPolicy Bypass -File ops\deploy.ps1 -Source D:\Heer-dev-ws4b           # deploy it
  powershell -NoProfile -ExecutionPolicy Bypass -File ops\deploy.ps1 -Release <id>                      # an existing release
  powershell -NoProfile -ExecutionPolicy Bypass -File ops\deploy.ps1 -List                              # the releases

Steps:
  1. Build: the files git knows in -Source (tracked and new, never ignored ones such as backend\.env or data; no tests or
     sample folders) are copied to <ReleasesRoot>\<id>. id = the git commit (12 characters), plus "-dirty-<content hash>"
     when the folder has uncommitted changes. RELEASE.json names the data folder, the keys file, the Python and the
     node_modules the release uses (all from -DataHome: they never move). backend\.venv and frontend\node_modules are
     junctions to the shared ones. An existing release with the same id is reused.
     A source whose git history lacks the live release's commit is refused: it would drop code that runs now.
  2. Check: the backend code is imported once with an empty data folder and no keys (a broken file stops the deploy
     here); the dashboard is built (npm run build) unless -SkipDashboard.
  3. -DryRun stops here: nothing live has changed.
  4. Drain: POST /api/admin/drain. New calls pause (campaigns wait, Call now is refused, inbound callers hear the
     unavailable message) and the script waits until no call is in progress (-DrainTimeoutMin, then it gives up and
     lets calls go on: nothing changed).
  5. Switch <Live> to the new release, restart the backend cleanly (POST /api/admin/restart; the supervisor starts it
     again from <Live> at once) and wait until /api/health names the new release. If it does not within 3 minutes,
     <Live> goes back to the release before and the supervisor starts that one again (automatic rollback).
  6. The supervised dashboard is restarted from the new release.
The first deploy (no <Live> yet) only builds and creates the junction; then install the tasks from it
(<Live>\ops\install-tasks.ps1, elevated). Rollback: ops\rollback.ps1. History: <ReleasesRoot>\history.log.
Keep this file ASCII (Windows PowerShell 5.1).
#>
[CmdletBinding()]
param(
    [string]$Source = "",  # (set below: Windows PowerShell 5.1 leaves $PSScriptRoot empty in param() defaults under -File)
    [string]$Release = "",
    [string]$ReleasesRoot = "D:\Heer-releases",
    [string]$Live = "D:\Heer-live",
    [string]$DataHome = "",
    [int]$Port = 8100,
    [int]$DashboardPort = 3100,
    [int]$DrainTimeoutMin = 15,
    [int]$StartTimeoutSec = 180,
    [switch]$SkipDashboard,
    [switch]$DryRun,
    [switch]$List
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
if (-not $Source) { $Source = Split-Path -Parent $PSScriptRoot }
. (Join-Path $PSScriptRoot "heer-release-common.ps1")
New-Item -ItemType Directory -Force -Path $ReleasesRoot | Out-Null
$liveTarget = Get-LiveTarget $Live

if ($List) {
    Write-Host "Releases in $ReleasesRoot (* = live through $Live):"
    foreach ($d in Get-ChildItem -LiteralPath $ReleasesRoot -Directory | Sort-Object LastWriteTime) {
        $m = Read-Manifest $d.FullName
        $mark = " "
        if ($liveTarget -and ($d.FullName.TrimEnd("\") -eq $liveTarget)) { $mark = "*" }
        $built = ""
        if ($m) { $built = "built $($m.built_at) from $($m.source)" }
        Write-Host (" {0} {1}  {2}" -f $mark, $d.Name, $built)
    }
    exit 0
}

# ---------------------------------------------------------------- where the data, keys and tools are (never moved)
$liveManifest = $null
if ($liveTarget) { $liveManifest = Read-Manifest $liveTarget }
if (-not $DataHome) {
    if ($liveManifest -and $liveManifest.home) { $DataHome = "$($liveManifest.home)" } else { $DataHome = "D:\GP3 Voice Agent" }
}
$dataDir = Join-Path $DataHome "backend\data"
$envFile = Join-Path $DataHome "backend\.env"
$python = Join-Path $DataHome "backend\.venv\Scripts\python.exe"
$nodeModules = Join-Path $DataHome "frontend\node_modules"
$problems = @()
if (-not (Test-Path -LiteralPath (Join-Path $dataDir "voice_agent.db"))) { $problems += "no database at $dataDir\voice_agent.db" }
if (-not (Test-Path -LiteralPath $envFile)) { $problems += "no keys file at $envFile" }
if (-not (Test-Path -LiteralPath $python)) { $problems += "no Python at $python" }
if (-not $SkipDashboard -and -not (Test-Path -LiteralPath $nodeModules)) { $problems += "no node_modules at $nodeModules" }
if (-not $SkipDashboard -and ([System.IO.Path]::GetPathRoot($ReleasesRoot) -ne [System.IO.Path]::GetPathRoot($nodeModules))) {
    # the dashboard build follows the node_modules link and needs a relative path to it: not possible across drives
    $problems += "$ReleasesRoot and $nodeModules are on different drives: the dashboard can't be built (keep them on one)"
}
foreach ($p in $problems) { Write-Host "  PROBLEM: $p" }
if ($problems.Count) { throw "Fix the problems above (or pass -DataHome); nothing was changed." }

# ---------------------------------------------------------------- 1. the release folder
if ($Release) {
    $id = $Release
    $folder = Join-Path $ReleasesRoot $id
    if (-not (Read-Manifest $folder)) { throw "There is no release $id in $ReleasesRoot (see -List)." }
    Write-Host "Deploying the existing release $id"
} else {
    $Source = (Resolve-Path -LiteralPath $Source).Path.TrimEnd("\")
    if (-not (Test-Path -LiteralPath (Join-Path $Source "backend\app\main.py"))) { throw "$Source does not hold Tara's code." }
    $prevEncoding = $null
    try { $prevEncoding = [Console]::OutputEncoding; [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
    try {
        $sha = "$(& git -C $Source rev-parse HEAD)".Trim()
        if ($LASTEXITCODE -ne 0 -or $sha.Length -ne 40) { throw "$Source is not a git folder (git rev-parse failed)." }
        $older = Get-SourceProblem $Source $liveManifest
        if ($older) {
            throw ("Not building a release: $older. Commit the work on top of the live code (or undo a change with " +
                   "git revert) and deploy that. Nothing was changed.")
        }
        if ($liveManifest -and $liveManifest.dirty) {
            Write-Host "  NOTE: the live release holds uncommitted changes, so this check is partial until a release built from a commit is live"
        }
        $listing = (& git -C $Source -c core.quotepath=off ls-files -z --cached --others --exclude-standard) -join ""
        $status = (& git -C $Source status --porcelain --untracked-files=all) -join "`n"
    } finally {
        if ($prevEncoding) { try { [Console]::OutputEncoding = $prevEncoding } catch { } }
    }
    $skip = @("backend/tests/", "llm-samples/", "voice-samples/", "stt-benchmark/")
    $files = @($listing.Split([char]0) | Where-Object { $_ } | Sort-Object -Unique | Where-Object {
        $f = $_
        -not ($skip | Where-Object { $f.StartsWith($_) }) -and (Test-Path -LiteralPath (Join-Path $Source $f) -PathType Leaf)
    })
    if ($files.Count -lt 50) { throw "Only $($files.Count) files found in ${Source}: refusing to build a release from it." }
    # Security S1 (14 Dec 2026): a copy of the keys file (".env.before-...") or a database is never packed into a
    # release, whatever .gitignore says. Only the two example files may travel.
    $keyFiles = @($files | Where-Object {
        $leaf = Split-Path -Leaf $_
        ($leaf -like ".env*" -and $leaf -notin @(".env.example", ".env.local.example")) -or
        $leaf -match '\.(pem|key|p12|pfx|db|sqlite|db-wal|db-shm)$'
    })
    if ($keyFiles.Count) {
        throw ("Refusing to build a release: key or database files are in ${Source}: $($keyFiles -join ', '). Move " +
               "them into backend\data (git-ignored) first. Nothing was changed.")
    }
    # one hash for the exact content (path + file hash), so two different dirty folders never share an id
    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    $lines = foreach ($f in ($files | Sort-Object -CaseSensitive)) {
        $bytes = [System.IO.File]::ReadAllBytes((Join-Path $Source $f))
        "{0} {1}" -f $f, ([BitConverter]::ToString($sha256.ComputeHash($bytes)).Replace("-", "").ToLower())
    }
    $content = [BitConverter]::ToString($sha256.ComputeHash([System.Text.Encoding]::UTF8.GetBytes(($lines -join "`n")))).Replace("-", "").ToLower()
    $dirty = [bool]$status.Trim()
    $id = $sha.Substring(0, 12)
    if ($dirty) { $id = "$id-dirty-$($content.Substring(0, 8))" }
    $folder = Join-Path $ReleasesRoot $id
    $existing = Read-Manifest $folder
    if ($existing -and "$($existing.content_sha256)" -eq $content) {
        Write-Host "Release $id is already built ($folder): using it"
    } else {
        if (Test-Path -LiteralPath $folder) { throw "$folder exists but is not this content: move it away first." }
        Write-Host "Building release $id from $Source ($($files.Count) files$(if ($dirty) { ', with uncommitted changes' }))"
        $building = "$folder.building"
        if (Test-Path -LiteralPath $building) {
            foreach ($link in @("backend\.venv", "frontend\node_modules")) {  # the links first: never into their targets
                if (Test-Path -LiteralPath (Join-Path $building $link)) { & cmd.exe /c "rmdir `"$building\$link`" >nul 2>nul" }
            }
            & cmd.exe /c "rmdir /S /Q `"$building`" >nul 2>nul"
            if (Test-Path -LiteralPath $building) { throw "an unfinished build at $building could not be removed" }
        }
        foreach ($f in $files) {
            $dest = Join-Path $building $f
            New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
            Copy-Item -LiteralPath (Join-Path $Source $f) -Destination $dest
        }
        $manifest = [ordered]@{
            id = $id; sha = $sha; dirty = $dirty; content_sha256 = $content; source = $Source
            built_at = (Get-Date).ToString("s"); built_by = "$env:USERDOMAIN\$env:USERNAME"
            home = $DataHome; data_dir = $dataDir; env_file = $envFile; python = $python; node_modules = $nodeModules
            dashboard_built = $false
        }
        [System.IO.File]::WriteAllText((Join-Path $building "RELEASE.json"), ($manifest | ConvertTo-Json), $Utf8NoBom)
        Rename-Item -LiteralPath $building -NewName (Split-Path -Leaf $folder)
    }
    foreach ($list in @(Get-ChangedPackageLists $folder $DataHome)) {
        $theirs = Join-Path $DataHome $list
        Write-Host "  NOTE: $list differs from $theirs (the installed packages): install them first if the check below fails"
    }
}

# ---------------------------------------------------------------- links to the shared Python and node_modules
# (made for an older release too, for example one built with -SkipDashboard)
$venvLink = Join-Path $folder "backend\.venv"
if (-not (Test-Path -LiteralPath $venvLink)) {
    & cmd.exe /c "mklink /J `"$venvLink`" `"$(Split-Path -Parent (Split-Path -Parent $python))`" >nul 2>nul"
}
if (-not $SkipDashboard) {
    $modulesLink = Join-Path $folder "frontend\node_modules"
    if (-not (Test-Path -LiteralPath $modulesLink)) { & cmd.exe /c "mklink /J `"$modulesLink`" `"$nodeModules`" >nul 2>nul" }
    $envLocal = Join-Path $DataHome "frontend\.env.local"
    if (-not (Test-Path -LiteralPath $envLocal)) { $envLocal = Join-Path $folder "frontend\.env.local.example" }
    $target = Join-Path $folder "frontend\.env.local"
    if ((Test-Path -LiteralPath $envLocal) -and -not (Test-Path -LiteralPath $target)) { Copy-Item -LiteralPath $envLocal -Destination $target }
}

# ---------------------------------------------------------------- 2. checks before anything live changes
Write-Host "Checking release $id"
$smoke = Join-Path ([System.IO.Path]::GetTempPath()) ("heer-check-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Force -Path $smoke | Out-Null
$saved = @{ d = $env:HEER_DATA_DIR; e = $env:HEER_ENV_FILE; s = $env:HEER_SUPERVISED }
try {
    $env:HEER_DATA_DIR = Join-Path $smoke "data"
    $env:HEER_ENV_FILE = Join-Path $smoke "no-keys.env"
    $env:HEER_SUPERVISED = ""
    $p = Start-Process -FilePath $python -ArgumentList @("-B", "-c", '"import app.main"') -WorkingDirectory (Join-Path $folder "backend") `
        -NoNewWindow -Wait -PassThru -RedirectStandardOutput (Join-Path $smoke "out.txt") -RedirectStandardError (Join-Path $smoke "err.txt")
    if ($p.ExitCode -ne 0) {
        $err = [System.IO.File]::ReadAllText((Join-Path $smoke "err.txt"))
        $tail = ($err -split "`n" | Select-Object -Last 15) -join "`n"
        throw "The backend code of release $id does not load (nothing live was changed):`n$tail"
    }
    Write-Step "backend code loads"
} finally {
    $env:HEER_DATA_DIR = $saved.d; $env:HEER_ENV_FILE = $saved.e; $env:HEER_SUPERVISED = $saved.s
    Remove-Item -LiteralPath $smoke -Recurse -Force -ErrorAction SilentlyContinue
}
$manifest = Read-Manifest $folder
if (-not $SkipDashboard -and -not $manifest.dashboard_built) {
    $frontend = Join-Path $folder "frontend"
    $log = Join-Path $folder "dashboard-build.log"
    Write-Step "building the dashboard (about a minute; $log)"
    $p = Start-Process -FilePath "cmd.exe" -ArgumentList "/c npm run build" -WorkingDirectory $frontend -NoNewWindow -Wait `
        -PassThru -RedirectStandardOutput $log -RedirectStandardError "$log.err"
    if ($p.ExitCode -ne 0) { throw "The dashboard of release $id did not build (see $log and $log.err); nothing live was changed." }
    $manifest.dashboard_built = $true
    [System.IO.File]::WriteAllText((Join-Path $folder "RELEASE.json"), ($manifest | ConvertTo-Json), $Utf8NoBom)
    Write-Step "dashboard built"
}
# SUPER S3-3: the replay gate. What the code decides on every customer turn of calls 95-105 and the written scenarios,
# the live release vs this one, on a copy of the database (free: no AI, no key). A difference stops here unless
# ops\replay-approved.json in this release names it (field, reason, by).
if ($liveTarget -and ($liveTarget -ne $folder.TrimEnd("\"))) {
    $gateTool = Join-Path $folder "backend\tools\eval_replay_gate.py"
    if (Test-Path -LiteralPath $gateTool) {
        Write-Step "replay gate: the live release vs $id (about half a minute)"
        & $python -B $gateTool gate --before (Join-Path $liveTarget "backend") --after (Join-Path $folder "backend") `
            --db (Join-Path $dataDir "voice_agent.db") --approved (Join-Path $folder "ops\replay-approved.json")
        if ($LASTEXITCODE -ne 0) {
            if (-not $Release) {
                throw "Replay gate: release $id decides differently from the live release (above). Approve each difference in ops\replay-approved.json or fix the change; nothing live was changed."
            }
            # a rollback (-Release: a release built and checked before) is never stopped: its differences are the ones
            # approved on the way up, seen backwards (W3-3.5)
            Write-Host "  NOTE: the differences above are shown, not enforced: release $id was built and checked before (a rollback)"
        }
    } else {
        Write-Host "  NOTE: this release has no replay gate tool (backend\tools\eval_replay_gate.py): not checked"
    }
}
if ($DryRun) {
    Write-Host "Dry run: release $id is built and checked at $folder. Nothing live was changed."
    if ($liveTarget) { Write-Host "  Live now: $liveTarget" } else { Write-Host "  There is no $Live yet." }
    exit 0
}

# ---------------------------------------------------------------- first deploy: only the junction
if (-not $liveTarget) {
    Set-LiveTarget $Live $folder
    Write-History $ReleasesRoot "first release $id (no backend restarted)"
    Write-Host "$Live now points to $id. Next: install the supervisor tasks from it, in an elevated Windows PowerShell:"
    Write-Host "  powershell -NoProfile -ExecutionPolicy Bypass -File $Live\ops\install-tasks.ps1 -WhatIf"
    exit 0
}
if ($liveTarget -eq $folder.TrimEnd("\")) {
    Write-Host "Release $id is already live."
    exit 0
}

# ---------------------------------------------------------------- 4. drain
$health = Get-Health
if (-not $health.ok) {
    # nothing runs: switching is enough, the supervisor (or the next start) uses the new release
    Set-LiveTarget $Live $folder
    Set-Content -LiteralPath (Join-Path $ReleasesRoot "previous.txt") -Value (Split-Path -Leaf $liveTarget) -Encoding ASCII
    Write-History $ReleasesRoot "switched to $id (was $(Split-Path -Leaf $liveTarget)); the backend was not running"
    Write-Host "The backend is not running on port ${Port}: $Live now points to $id; it starts from there."
    exit 0
}
if (-not $health.data.supervised) {
    throw ("The backend on port $Port was not started by the supervisor (a start-all.bat window?): a restart would " +
           "leave Tara down. Install the supervisor tasks ($Live\ops\install-tasks.ps1), then deploy again. Nothing was changed.")
}
$oldId = "$($health.data.release)"
Write-Host "Live: $oldId. Pausing new calls for release $id"
$r = Invoke-Heer "POST" "/api/admin/drain" @{ reason = "deploy of release $id" }
if (-not $r.ok) { throw "The backend refused to pause new calls ($($r.status) $($r.error)); nothing was changed." }
if (-not (Wait-Drained $DrainTimeoutMin)) {
    $null = Invoke-Heer "DELETE" "/api/admin/drain"
    Write-History $ReleasesRoot "deploy of $id called off: calls still in progress after $DrainTimeoutMin min"
    throw "Calls were still in progress after $DrainTimeoutMin minutes: deploy called off, calls allowed again, nothing changed."
}
Write-Step "no call in progress"

# ---------------------------------------------------------------- 5. switch, restart, verify (or roll back)
Set-LiveTarget $Live $folder
Write-Step "$Live -> $id"
$r = Invoke-Heer "POST" "/api/admin/restart"
if (-not $r.ok) {
    Set-LiveTarget $Live $liveTarget
    $null = Invoke-Heer "DELETE" "/api/admin/drain"
    throw "The backend refused to restart ($($r.status) $($r.error)): $Live points to $oldId again, calls allowed again."
}
Write-Step "restarting; waiting for release $id on /api/health"
if (Wait-Release $id $StartTimeoutSec) {
    Set-Content -LiteralPath (Join-Path $ReleasesRoot "previous.txt") -Value (Split-Path -Leaf $liveTarget) -Encoding ASCII
    Write-History $ReleasesRoot "deployed $id (was $oldId)"
    Write-Host "Release $id is live (it was $oldId). Rollback: ops\rollback.ps1"
} else {
    Write-Host "  Release $id did not come up within $StartTimeoutSec s: going back to $oldId"
    Set-LiveTarget $Live $liveTarget
    $h = Get-Health
    if ($h.ok -and "$($h.data.release)" -eq $id) {
        # (it came up late): stop it cleanly so the supervisor starts the old release
        $null = Invoke-Heer "POST" "/api/admin/drain" @{ reason = "automatic rollback to $oldId" }
        $null = Invoke-Heer "POST" "/api/admin/restart"
    }
    if (Wait-Release $oldId 300) {
        $null = Invoke-Heer "DELETE" "/api/admin/drain"  # (when the old process never stopped it is still paused)
        Write-History $ReleasesRoot "deploy of $id FAILED (no health within $StartTimeoutSec s); rolled back to $oldId"
        throw "Release $id did not start; $oldId runs again. See the logs folder in $dataDir (backend.log, supervisor-backend.log)."
    }
    Write-History $ReleasesRoot "deploy of $id FAILED and $oldId did not come back within 5 min"
    throw "Release $id did not start and $oldId is not back yet: check the supervisor ($dataDir\logs\supervisor-backend.log)."
}

# ---------------------------------------------------------------- 6. the dashboard
if (-not $SkipDashboard) { Restart-Dashboard $Live $DashboardPort }
