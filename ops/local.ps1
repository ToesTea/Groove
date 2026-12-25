param([switch]$Live)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
if (!(Test-Path .venv\Scripts\python.exe)) {
    python -m venv .venv
    if ($LASTEXITCODE) {throw 'Python 3.11+ required'}
}
$python = '.venv\Scripts\python.exe'
& $python -m pip install -r requirements.txt
if ($LASTEXITCODE) {throw 'Python install failed'}
npm.cmd --prefix frontend ci
if ($LASTEXITCODE) {throw 'Node install failed'}
npm.cmd --prefix frontend run build
if ($LASTEXITCODE) {throw 'Build failed'}
if ($Live) {
    $env:GROOVE_DEMO='0'
    if (!(Test-Path .env)) {
        & $python -m ops.configure
        if ($LASTEXITCODE) {throw 'Configuration incomplete'}
    }
    & $python -m uvicorn backend.main:app --env-file .env --host 127.0.0.1 --port 8000 --no-access-log
} else {
    $env:GROOVE_DEMO='1'
    $env:GROOVE_ORIGIN='http://127.0.0.1:8118'
    & $python -m uvicorn backend.main:app --host 127.0.0.1 --port 8118 --no-access-log
}
