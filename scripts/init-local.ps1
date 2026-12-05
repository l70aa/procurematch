param([switch]$Force)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$envFile = Join-Path $root '.env'
if ((Test-Path -LiteralPath $envFile) -and -not $Force) {
    throw '.env already exists. Use -Force only if you intend to replace local secrets.'
}
function New-Secret([int]$Bytes = 32) {
    $buffer = [byte[]]::new($Bytes)
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($buffer) } finally { $rng.Dispose() }
    return [Convert]::ToBase64String($buffer).TrimEnd('=').Replace('+','-').Replace('/','_')
}
$content = @(
    'POSTGRES_DB=n8n'
    'POSTGRES_USER=n8n'
    "POSTGRES_PASSWORD=$(New-Secret)"
    "N8N_ENCRYPTION_KEY=$(New-Secret)"
    "REVIEWER_API_KEY=$(New-Secret)"
    "WORKFLOW_API_KEY=$(New-Secret)"
    'N8N_PORT=5678'
    'APP_PORT=8792'
    'POSTGRES_PORT=55440'
    'N8N_WEBHOOK_URL=http://localhost:5678/'
    'TZ=Asia/Baghdad'
)
[System.IO.File]::WriteAllLines($envFile, $content, [System.Text.UTF8Encoding]::new($false))
Write-Host "Created local secrets at $envFile"
