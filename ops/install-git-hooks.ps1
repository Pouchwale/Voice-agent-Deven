# Installs the pre-push secret scan (security S1, 14 Dec 2026) into the repository's shared hooks folder, so every
# worktree uses it. Safe to run again: it only overwrites its own two files.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$common = (& git -C $root rev-parse --git-common-dir).Trim()
if (-not [System.IO.Path]::IsPathRooted($common)) { $common = Join-Path $root $common }
$hooks = Join-Path $common "hooks"
New-Item -ItemType Directory -Force -Path $hooks | Out-Null
Copy-Item -Force (Join-Path $PSScriptRoot "git-hooks\pre-push") (Join-Path $hooks "pre-push")
Copy-Item -Force (Join-Path $root "backend\tools\secret_scan.py") (Join-Path $hooks "secret_scan.py")
Copy-Item -Force (Join-Path $root "backend\tools\secret_scan_allow.txt") (Join-Path $hooks "secret_scan_allow.txt")
Write-Host "pre-push secret scan installed in $hooks"
