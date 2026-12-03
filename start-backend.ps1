# Starts the FastAPI backend on http://localhost:8100  (run from the project root)
Set-Location "$PSScriptRoot\backend"
# In a release folder (ops\deploy.ps1, WS4b) the Python, the data folder and the keys are named in RELEASE.json and
# backend\.venv is a link to the shared one: nothing to create here.
$release = Test-Path "$PSScriptRoot\RELEASE.json"
if (-not $release -and -not (Test-Path ".venv")) {
    python -m venv .venv
    .\.venv\Scripts\pip install -r requirements.txt
}
if (-not $release -and -not (Test-Path ".env")) { Copy-Item ".env.example" ".env"; Write-Host "Created backend\.env - fill in your API keys." }
.\.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8100 --ws-max-size 1048576
