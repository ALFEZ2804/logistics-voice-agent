# Alternativa para CLI 3.5/3.6 si el registro no sirve PostgREST 17.1.
param([string]$Cli = "supabase")
$ErrorActionPreference = "Stop"
$localConfig = & $Cli status -o json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $localConfig.API_URL -ne "http://127.0.0.1:56321") {
    throw "Se requiere la instancia desechable ops-mvp-local."
}
$previousJwt = $env:PGRST_JWT_SECRET
$previousUri = $env:PGRST_DB_URI
try {
    $env:PGRST_JWT_SECRET = $localConfig.JWT_SECRET
    $env:PGRST_DB_URI = "postgresql://authenticator:postgres@supabase_db_ops-mvp-local:5432/postgres"
    docker run -d --name supabase_rest_ops-mvp-local --network supabase_network_ops-mvp-local `
        --network-alias rest -e PGRST_JWT_SECRET -e PGRST_DB_URI -e PGRST_DB_ANON_ROLE=anon `
        -e PGRST_DB_SCHEMAS=public public.ecr.aws/supabase/postgrest:v16.6
    if ($LASTEXITCODE -ne 0) { throw "No se pudo iniciar PostgREST local." }
} finally {
    $env:PGRST_JWT_SECRET = $previousJwt
    $env:PGRST_DB_URI = $previousUri
}
