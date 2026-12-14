<#
Tara supervisor: keeps one part of Tara running on this PC (audit 2026-12-02, T-1; WS4a of the P0 plan).

  -Part backend   the FastAPI backend (uvicorn) on -Port (8100). Healthy = GET /api/health answers 200.
  -Part tunnel    the ngrok tunnel to -Port, started exactly like start-tunnel.ps1 (same URL, same traffic policy).
                  Healthy = the ngrok agent's local API (127.0.0.1:4040) lists the tunnel's URL.
  -Part dashboard the built dashboard (next start) on -Port (3100). Healthy = GET / answers 200. (WS4b)

-Root is the code: a development checkout, or D:\Heer-live, the junction to the live release (WS4b, audit T-5). The data
folder, the keys file and the Python to use come from -DataDir / -EnvFile / -Python, else from the release's
RELEASE.json (written by ops\deploy.ps1), else from the checkout itself (backend\data, backend\.env, backend\.venv). The
backend and the alert tool get them as HEER_DATA_DIR and HEER_ENV_FILE, so the code folder can change under a running
supervisor without moving any data.

Forever:
  * starts the part, but never a second copy: while something already listens on the port (backend) or another ngrok
    serves this tunnel (tunnel), for example a start-all.bat window, it waits and checks again;
  * writes every start, exit and restart to <DataDir>\logs\supervisor-<part>.log;
  * restarts it when it exits: after 3 s, or 10, 20, then every 30 s while it keeps failing;
  * checks its health every 30 s and restarts it after 3 failed checks in a row, or when a new start is not healthy
    within 2 minutes;
  * stops it when the supervisor itself stops (a Windows job object), so no orphan keeps the port;
  * tells the team through backend\tools\send_alert.py (the channels in backend\.env) when the part has failed to start
    3 times in a row, and when the tunnel had to be restarted (calls in progress were cut). A backend restart is
    reported by the backend itself once it is up again: it reads <DataDir>\supervisor_note.txt.
  * starts the backend again at once, with no note and no failure counted, when it stopped for an update
    (POST /api/admin/restart writes <DataDir>\planned_restart.txt first; ops\deploy.ps1 uses it).
  * (backend, W3-3.3) keeps Windows awake while the backend says it must (GET /api/ops/awake: a call in progress, or
    inside the calling days and window), asked at every health check; outside the window the PC's own sleep settings
    apply again. While the backend is down the last answer stands (asleep, nobody could start it again).
    -NoKeepAwake turns this off.

Run by the Task Scheduler tasks that ops\install-tasks.ps1 creates. By hand, for a test on a spare port:
  powershell -NoProfile -ExecutionPolicy Bypass -File ops\heer-supervisor.ps1 -Part backend -Port 8101
Ctrl+C stops the supervisor and the part with it.

Keep this file ASCII: Windows PowerShell 5.1 reads a file without a byte-order mark as ANSI.
#>
[CmdletBinding()]
param(
    [ValidateSet("backend", "tunnel", "dashboard")][string]$Part = "backend",
    [string]$Root = (Split-Path -Parent $PSScriptRoot),
    [int]$Port = 8100,
    [string]$DataDir = "",
    [string]$EnvFile = "",
    [string]$Python = "",
    [string]$Node = "",
    [string]$Ngrok = "ngrok",
    [string]$Url = "",
    [int[]]$TunnelApiPorts = @(4040, 4041, 4042, 4043, 4044, 4045),
    [int]$HealthEverySec = 30,
    [int]$HealthFailures = 3,
    [int]$HealthTimeoutSec = 10,
    [int]$StartGraceSec = 120,
    [int]$BusyRecheckSec = 30,
    [int]$AlertRepeatMin = 30,
    [string]$AwakeUrl = "",
    [switch]$NoKeepAwake
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
# a release folder names the data folder, the keys file and the Python to use (RELEASE.json, written by ops\deploy.ps1)
$Manifest = $null
$ManifestFile = Join-Path $Root "RELEASE.json"
if (Test-Path -LiteralPath $ManifestFile) {
    try { $Manifest = [System.IO.File]::ReadAllText($ManifestFile) | ConvertFrom-Json } catch { $Manifest = $null }
}
function Get-ManifestValue([string]$Name) {
    if ($Manifest -and $Manifest.$Name) { return "$($Manifest.$Name)" }
    return ""
}
if (-not $DataDir) { $DataDir = Get-ManifestValue "data_dir" }
if (-not $DataDir) { $DataDir = Join-Path $Root "backend\data" }
if (-not $EnvFile) { $EnvFile = Get-ManifestValue "env_file" }
if (-not $EnvFile) { $EnvFile = Join-Path $Root "backend\.env" }
if (-not $Python) { $Python = Get-ManifestValue "python" }
if (-not $Python) { $Python = Join-Path $Root "backend\.venv\Scripts\python.exe" }
if ($Part -eq "dashboard" -and -not $PSBoundParameters.ContainsKey("Port")) { $Port = 3100 }
if ($Part -eq "dashboard" -and -not $Node) {
    $cmd = Get-Command node -ErrorAction SilentlyContinue
    if ($cmd) { $Node = $cmd.Source }
}
# what the backend and the alert tool read: the data and the keys stay put whichever release folder runs the code
$env:HEER_DATA_DIR = $DataDir
$env:HEER_ENV_FILE = $EnvFile
if ($Part -eq "backend") { $env:HEER_SUPERVISED = "1" }  # a restart for an update needs someone to start it again
$LogDir = Join-Path $DataDir "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$LogFile = Join-Path $LogDir "supervisor-$Part.log"
$NoteFile = Join-Path $DataDir "supervisor_note.txt"
$PlannedFile = Join-Path $DataDir "planned_restart.txt"
$Utf8 = New-Object System.Text.UTF8Encoding $false
$Delays = @(3, 10, 20, 30)

function Write-Log([string]$Message) {
    $line = "{0} [{1}] {2}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Part, $Message
    try {
        if ((Test-Path $LogFile) -and ((Get-Item $LogFile).Length -gt 5MB)) { Move-Item -Force $LogFile "$LogFile.1" }
        [System.IO.File]::AppendAllText($LogFile, $line + "`r`n", $Utf8)
    } catch { }
    Write-Host $line
}

function Format-Span([TimeSpan]$Span) {
    if ($Span.TotalHours -ge 1) { return "{0} h {1:00} min" -f [int][Math]::Floor($Span.TotalHours), $Span.Minutes }
    if ($Span.TotalMinutes -ge 1) { return "{0} min {1:00} s" -f [int][Math]::Floor($Span.TotalMinutes), $Span.Seconds }
    return "{0} s" -f [int]$Span.TotalSeconds
}

function Read-PublicUrl {
    if (Test-Path -LiteralPath $EnvFile) {
        foreach ($line in [System.IO.File]::ReadAllLines($EnvFile)) {
            if ($line -match '^\s*PUBLIC_BASE_URL\s*=\s*(\S+)') { return $Matches[1].Trim('"', "'") }
        }
    }
    return ""
}

# A job object: everything this supervisor starts is stopped by Windows when the supervisor ends, however it ends.
$JobCode = @"
using System;
using System.Runtime.InteropServices;
public static class HeerSupervisorJob {
    [StructLayout(LayoutKind.Sequential)] struct BasicLimits {
        public long PerProcessUserTimeLimit; public long PerJobUserTimeLimit; public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize; public UIntPtr MaximumWorkingSetSize; public uint ActiveProcessLimit;
        public UIntPtr Affinity; public uint PriorityClass; public uint SchedulingClass; }
    [StructLayout(LayoutKind.Sequential)] struct IoCounters {
        public ulong ReadOperationCount; public ulong WriteOperationCount; public ulong OtherOperationCount;
        public ulong ReadTransferCount; public ulong WriteTransferCount; public ulong OtherTransferCount; }
    [StructLayout(LayoutKind.Sequential)] struct ExtendedLimits {
        public BasicLimits Basic; public IoCounters Io; public UIntPtr ProcessMemoryLimit; public UIntPtr JobMemoryLimit;
        public UIntPtr PeakProcessMemoryUsed; public UIntPtr PeakJobMemoryUsed; }
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateJobObject(IntPtr attributes, string name);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetInformationJobObject(IntPtr job, int infoClass, ref ExtendedLimits info, uint length);
    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);
    static IntPtr job = IntPtr.Zero;
    public static bool Adopt(IntPtr process) {
        if (job == IntPtr.Zero) {
            IntPtr created = CreateJobObject(IntPtr.Zero, null);
            if (created == IntPtr.Zero) return false;
            ExtendedLimits info = new ExtendedLimits();
            info.Basic.LimitFlags = 0x2000; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if (!SetInformationJobObject(created, 9, ref info, (uint)Marshal.SizeOf(typeof(ExtendedLimits)))) return false;
            job = created;
        }
        return AssignProcessToJobObject(job, process);
    }
}
"@
$JobReady = $false
$AwakeCode = @"
using System;
using System.Runtime.InteropServices;
public static class HeerKeepAwake {
    [DllImport("kernel32.dll")] static extern uint SetThreadExecutionState(uint flags);
    // ES_CONTINUOUS | ES_SYSTEM_REQUIRED while held; ES_CONTINUOUS alone lets the PC sleep again
    public static bool Hold(bool on) { return SetThreadExecutionState(on ? 0x80000001u : 0x80000000u) != 0; }
}
"@
try { Add-Type -TypeDefinition $JobCode; $JobReady = $true }
catch { Write-Log "warning: no job object ($($_.Exception.Message)): the $Part may outlive the supervisor" }

if ($Part -eq "dashboard" -and -not $Node) {
    Write-Log "node.exe was not found (install Node.js, or pass -Node): the dashboard can't be started"
    exit 2
}
if ($Part -eq "tunnel") {
    if (-not $Url) { $Url = Read-PublicUrl }
    $Url = "$Url".TrimEnd("/")
    if (-not $Url.StartsWith("https://")) {
        Write-Log "PUBLIC_BASE_URL in backend\.env is not an https address: the tunnel can't be started"
        exit 2
    }
}

$script:Child = $null
$script:LastAlert = @{}
$script:Awake = $null      # the last keep-awake answer: $null = never asked
$script:DownSince = $null  # when the part stopped working, for "down since HH:MM"
$KeepAwake = ($Part -eq "backend") -and -not $NoKeepAwake
if ($KeepAwake) {
    try { Add-Type -TypeDefinition $AwakeCode } catch { $KeepAwake = $false; Write-Host "warning: no keep-awake ($($_.Exception.Message))" }
    if (-not $AwakeUrl) { $AwakeUrl = "http://127.0.0.1:$Port/api/ops/awake" }
}

function Update-Awake {
    # Asks the backend whether the PC must stay awake now and holds Windows awake (or lets it sleep) accordingly.
    if (-not $KeepAwake) { return }
    try { $answer = Invoke-RestMethod -Uri $AwakeUrl -TimeoutSec 5 } catch { return }  # (an older backend: no answer)
    $want = [bool]$answer.keep_awake
    if ($want -ne $script:Awake) {
        $null = [HeerKeepAwake]::Hold($want)
        if ($want) { Write-Log "keeping the PC awake: $($answer.why)" } else { Write-Log "the PC may sleep again: $($answer.why)" }
        $script:Awake = $want
    }
}

function Get-Busy {
    # Something that is not ours already does the job: never start a second copy.
    if ($Part -ne "tunnel") {
        $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($c) {
            $owner = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue
            return "port $Port is in use by PID $($c.OwningProcess) ($($owner.ProcessName))"
        }
        return $null
    }
    $mine = 0
    if ($script:Child) { $mine = $script:Child.Id }
    $other = @(Get-CimInstance Win32_Process -Filter "Name = 'ngrok.exe'" -ErrorAction SilentlyContinue | Where-Object {
        $_.ProcessId -ne $mine -and $_.CommandLine -and ($_.CommandLine -match "http $Port\b" -or $_.CommandLine.Contains($Url))
    })
    if ($other.Count -gt 0) { return "another ngrok (PID $($other[0].ProcessId)) already runs this tunnel" }
    return $null
}

function Start-Part {
    $out = Join-Path $LogDir "$Part-console.log"
    $err = Join-Path $LogDir "$Part-console.err.log"
    foreach ($f in @($out, $err)) { if (Test-Path $f) { Move-Item -Force $f "$f.1" } }
    if ($Part -eq "backend") {
        $exe = $Python
        $dir = Join-Path $Root "backend"
        $argList = @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$Port", "--ws-max-size", "1048576",
                     "--no-access-log")
    } elseif ($Part -eq "dashboard") {
        $exe = $Node
        $dir = Join-Path $Root "frontend"
        $next = Join-Path $dir "node_modules\next\dist\bin\next"
        $argList = @(('"' + $next + '"'), "start", "-H", "127.0.0.1", "-p", "$Port")
    } else {
        $exe = $Ngrok
        $dir = $Root
        $policy = Join-Path $Root "ngrok-policy.yml"
        $argList = @("http", "$Port", "--url", $Url, "--traffic-policy-file", ('"' + $policy + '"'), "--log", "stdout",
                     "--log-level", "warn")
    }
    $p = Start-Process -FilePath $exe -ArgumentList $argList -WorkingDirectory $dir -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $out -RedirectStandardError $err
    $null = $p.Handle  # keeps the exit code readable after the process ends
    if ($JobReady -and -not [HeerSupervisorJob]::Adopt($p.Handle)) {
        Write-Log "warning: PID $($p.Id) could not join the job object: it may outlive the supervisor"
    }
    return $p
}

function Test-Health {
    try {
        if ($Part -eq "backend") {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/api/health" -UseBasicParsing -TimeoutSec $HealthTimeoutSec
            return ($r.StatusCode -eq 200)
        }
        if ($Part -eq "dashboard") {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/" -UseBasicParsing -TimeoutSec $HealthTimeoutSec
            return ($r.StatusCode -eq 200)
        }
        foreach ($apiPort in $TunnelApiPorts) {
            try { $answer = Invoke-RestMethod -Uri "http://127.0.0.1:$apiPort/api/tunnels" -TimeoutSec 3 } catch { continue }
            foreach ($t in @($answer.tunnels)) {
                if ("$($t.public_url)".TrimEnd("/") -eq $Url) { return $true }
            }
        }
        return $false
    } catch {
        return $false
    }
}

function Stop-Child {
    # The whole tree: the PID started here can be a launcher (a venv's python.exe starts the real interpreter as its
    # child, and that child holds the port).
    if ($script:Child -and -not $script:Child.HasExited) {
        # (redirected inside cmd: in Windows PowerShell 5.1 with "Stop", a native program's redirected error output throws)
        & cmd.exe /c "taskkill /PID $($script:Child.Id) /T /F >nul 2>nul"
        try { Stop-Process -Id $script:Child.Id -Force -ErrorAction SilentlyContinue } catch { }
        try { $null = $script:Child.WaitForExit(15000) } catch { }
    }
    if ($Part -ne "tunnel") {  # the port is free again before anything new is started on it
        $until = (Get-Date).AddSeconds(15)
        while ((Get-Date) -lt $until -and
               (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)) {
            Start-Sleep -Milliseconds 500
        }
    }
}

function Send-Alert([string]$Kind, [string]$Text, [string]$Severity = "error") {
    $now = Get-Date
    if ($script:LastAlert.ContainsKey($Kind) -and ($now - $script:LastAlert[$Kind]).TotalMinutes -lt $AlertRepeatMin) {
        Write-Log "alert $Kind not repeated: $Text"
        return
    }
    $script:LastAlert[$Kind] = $now
    Write-Log "ALERT ${Kind}: $Text"
    try {
        $tool = Join-Path $Root "backend\tools\send_alert.py"
        $argList = @("-B", ('"' + $tool + '"'), $Kind, ('"' + $Text.Replace('"', "'") + '"'), "--severity", $Severity)
        $null = Start-Process -FilePath $Python -ArgumentList $argList -WorkingDirectory (Join-Path $Root "backend") `
            -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $LogDir "send-alert.log") `
            -RedirectStandardError (Join-Path $LogDir "send-alert.err.log")
    } catch {
        Write-Log "alert $Kind could not be sent: $($_.Exception.Message)"
    }
}

$what = @{ backend = "Tara's backend"; tunnel = "The ngrok tunnel"; dashboard = "Tara's dashboard" }[$Part]
$failedStarts = 0   # starts in a row that never became healthy
$delayIndex = 0
$lastBusy = $null
Write-Log "supervisor started (PID $PID, port $Port, code $Root, data $DataDir, keys $EnvFile)"
try {
    while ($true) {
        try {
            $busy = Get-Busy
            if ($busy) {
                if ($busy -ne $lastBusy) { Write-Log "not starting: $busy (checking again every $BusyRecheckSec s)" }
                $lastBusy = $busy
                Start-Sleep -Seconds $BusyRecheckSec
                continue
            }
            $lastBusy = $null
            $script:Child = Start-Part
            $child = $script:Child
            $started = Get-Date
            Write-Log "started PID $($child.Id)"
            $healthy = $false
            $fails = 0
            $killedFor = $null
            $next = $started.AddSeconds(2)
            while (-not $child.HasExited) {
                Start-Sleep -Milliseconds 500
                if ((Get-Date) -lt $next) { continue }
                if (Test-Health) {
                    if (-not $healthy) { Write-Log ("healthy after {0}" -f (Format-Span ((Get-Date) - $started))) }
                    $healthy = $true
                    $script:DownSince = $null
                    Update-Awake
                    $fails = 0
                    $failedStarts = 0
                } elseif ($healthy) {
                    $fails++
                    Write-Log "health check failed ($fails of $HealthFailures)"
                    if ($fails -ge $HealthFailures) {
                        $killedFor = "it stopped answering its health check ($fails checks in a row)"
                        break
                    }
                } elseif (((Get-Date) - $started).TotalSeconds -ge $StartGraceSec) {
                    $killedFor = "it was still not healthy $StartGraceSec s after it started"
                    break
                }
                if ($healthy) { $next = (Get-Date).AddSeconds($HealthEverySec) } else { $next = (Get-Date).AddSeconds(2) }
            }
            if ($killedFor) {
                Write-Log "stopping PID $($child.Id): $killedFor"
                Stop-Child
            }
            $null = $child.WaitForExit(30000)
            $ran = (Get-Date) - $started
            $code = $child.ExitCode
            Write-Log ("PID {0} ended (exit code {1}) after {2}" -f $child.Id, $code, (Format-Span $ran))
            if (-not $script:DownSince) { $script:DownSince = Get-Date }
            if ($Part -eq "backend" -and -not $killedFor -and (Test-Path -LiteralPath $PlannedFile)) {
                # it stopped for an update (POST /api/admin/restart): start the new code at once, nothing to report
                $plannedAt = (Get-Item -LiteralPath $PlannedFile).LastWriteTime
                $why = ""
                try { $why = [System.IO.File]::ReadAllText($PlannedFile).Trim() } catch { }
                Remove-Item -LiteralPath $PlannedFile -Force -ErrorAction SilentlyContinue
                if (((Get-Date) - $plannedAt).TotalMinutes -le 10) {
                    Write-Log "planned restart ($why): starting it again now"
                    $delayIndex = 0
                    $failedStarts = 0
                    Start-Sleep -Seconds 1
                    continue
                }
                Write-Log "an old planned-restart note ($why, $plannedAt) was removed: this stop was not planned"
            }
            if (-not $healthy) { $failedStarts++ }
            if ($killedFor) { $why = "the supervisor restarted it because $killedFor" }
            else { $why = "the process ended by itself (exit code $code) after running $(Format-Span $ran)" }
            if ($Part -eq "backend") {
                $note = "At {0} {1}" -f (Get-Date -Format "HH:mm"), $why
                if ($failedStarts -gt 1) { $note += "; it had failed to start $failedStarts times in a row" }
                [System.IO.File]::WriteAllText($NoteFile, $note + ".", $Utf8)
            } elseif ($healthy) {
                $text = ("The ngrok tunnel stopped at {0} ({1}); the supervisor is starting it again. Calls in " +
                         "progress at that moment were cut.") -f (Get-Date -Format "HH:mm"), $why
                Send-Alert "tunnel_restarted" $text "warning"
            }
            if ($failedStarts -ge 3) {
                if ($Part -eq "backend") { $impact = "Phone calls can't be made or answered until it starts." }
                elseif ($Part -eq "dashboard") { $impact = "The dashboard can't be opened; calls are not affected." }
                else { $impact = "Phone calls can't connect and inbound callers can't reach Tara until it starts." }
                $text = ("{0} is down since {4} and has failed to start {1} times in a row (last time {2}). The " +
                         "supervisor keeps trying every 30 s. {3} The logs folder in the data folder has the details.") -f `
                         $what, $failedStarts, $why, $impact, $script:DownSince.ToString("HH:mm")
                Send-Alert "$($Part)_down" $text "error"
            }
            if ($healthy -and $ran.TotalMinutes -ge 5) { $delayIndex = 0 }
            $wait = $Delays[[Math]::Min($delayIndex, $Delays.Count - 1)]
            $delayIndex++
            Write-Log "starting again in $wait s"
            Start-Sleep -Seconds $wait
        } catch {
            Write-Log "supervisor error: $($_.Exception.Message) (trying again in 30 s)"
            Start-Sleep -Seconds 30
        }
    }
} finally {
    if ($KeepAwake -and $script:Awake) { $null = [HeerKeepAwake]::Hold($false) }
    Stop-Child
    Write-Log "supervisor stopped"
}
