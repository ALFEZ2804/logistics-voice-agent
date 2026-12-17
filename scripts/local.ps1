param(
    [string]$Cli = "supabase",
    [ValidatePattern('^ops-dev-[a-f0-9]{32}$')]
    [string]$Dispatch = ("ops-dev-" + [guid]::NewGuid().ToString("N"))
)
$ErrorActionPreference = "Stop"
$localStatus = & $Cli status --output json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $localStatus.API_URL -ne "http://127.0.0.1:56321") {
    throw "Se requiere la instancia desechable ops-mvp-local."
}
$env:OPS_LOCAL = "1"
$env:DOCUMENT_SAMPLE_VERSION = "v2"
$env:SUPABASE_URL = $localStatus.API_URL
$env:SUPABASE_SECRET_KEY = $localStatus.SERVICE_ROLE_KEY
$env:SUPABASE_PUBLISHABLE_KEY = $localStatus.ANON_KEY
$env:LIVEKIT_AGENT_NAME = $Dispatch
$env:DOCUMENT_IP_HMAC_SECRET = [guid]::NewGuid().ToString("N")
$env:DOCUMENT_UPLOADS_ENABLED = "true"
$env:DOCUMENT_CALLS_ENABLED = "true"
$env:DOCUMENT_DEMO_TRACE = "false"
Write-Host "Perfil local preparado para $env:LIVEKIT_AGENT_NAME"
