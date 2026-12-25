$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
$expected = '"' + $python + '" -m uvicorn backend.main:app --host 127.0.0.1 --port 8118 --no-access-log'
$listener = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort 8118 -State Listen -ErrorAction SilentlyContinue
if (!$listener) { Write-Output 'Preview is already stopped.'; return }
$owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
if ($owner.CommandLine -ne $expected) { throw 'Another process owns port 8118. No action taken.' }
$live = Invoke-RestMethod -Uri 'http://127.0.0.1:8118/api/live' -TimeoutSec 5
if ($live.demo -ne $true) { throw 'Not the demo. No action taken.' }
Stop-Process -Id $owner.ProcessId
Write-Output 'Stopped the local GROOVE demo.'
