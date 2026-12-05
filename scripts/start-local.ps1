param(
    [ValidateRange(1024, 65535)][int]$Port = 8792,
    [string]$DatabaseUrl = $env:DATABASE_URL,
    [string]$Python = 'python'
)

$ErrorActionPreference = 'Stop'
if (!$DatabaseUrl) { throw 'Set DATABASE_URL to a PostgreSQL connection string.' }

$env:DATABASE_URL = $DatabaseUrl
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    & $Python -m uvicorn app:app --host 127.0.0.1 --port $Port
    if ($LASTEXITCODE -ne 0) { throw "Application exited with code $LASTEXITCODE." }
} finally {
    Pop-Location
}
