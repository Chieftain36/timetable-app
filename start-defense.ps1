param(
    [string]$DatabaseName = 'timetable_sprint7_demo_20261122',
    [string]$PythonPath,
    [string]$PgBin = 'C:/Program Files/PostgreSQL/18/bin',
    [ValidateRange(1024,65535)][int]$Port = 8002,
    [switch]$CheckOnly,
    [switch]$UpgradeRooms
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

if (-not $PythonPath) {
    foreach ($candidate in @('.venv/Scripts/python.exe', 'test-results/demo-native-venv/Scripts/python.exe')) {
        if (Test-Path -LiteralPath $candidate) {
            & $candidate -c 'import asyncpg, fastapi, uvicorn, pydantic' *> $null
            if ($LASTEXITCODE -eq 0) {
                $PythonPath = $candidate
                break
            }
        }
    }
    if (-not $PythonPath) { throw 'No usable Python environment found. Create .venv and install requirements.txt, or pass -PythonPath.' }
}

if (-not $env:DATABASE_URL) {
    $cluster = Join-Path $PSScriptRoot 'test-results/demo-native-pgdata'
    $passwordFile = Join-Path $PSScriptRoot 'test-results/demo-native-pg-password.txt'
    $pgCtl = Join-Path $PgBin 'pg_ctl.exe'
    if (-not ((Test-Path -LiteralPath $pgCtl) -and
              (Test-Path -LiteralPath (Join-Path $cluster 'PG_VERSION')) -and
              (Test-Path -LiteralPath $passwordFile))) {
        throw 'Set DATABASE_URL for a restored/imported database, or prepare the local demo cluster.'
    }
    & $pgCtl -D $cluster status *> $null
    if ($LASTEXITCODE -ne 0) {
        & $pgCtl -D $cluster -l (Join-Path $cluster 'server.log') -o '-p 55443 -h 127.0.0.1' -w start
        if ($LASTEXITCODE -ne 0) { throw 'The local defense database did not start.' }
    }
    $password = [uri]::EscapeDataString((Get-Content -LiteralPath $passwordFile -Raw).Trim())
    $env:DATABASE_URL = "postgresql://timetable:${password}@127.0.0.1:55443/$DatabaseName"
}
if (-not $env:JWT_SECRET_KEY) {
    $jwtFile = Join-Path $PSScriptRoot 'test-results/demo-sprint7-jwt.txt'
    if (-not (Test-Path -LiteralPath $jwtFile)) { throw 'Set JWT_SECRET_KEY for the selected database.' }
    $env:JWT_SECRET_KEY = (Get-Content -LiteralPath $jwtFile -Raw).Trim()
}

$launchArgs = @('-m', 'tools.defense_runtime', '--database', $DatabaseName, '--port', $Port)
if ($CheckOnly) { $launchArgs += '--check' }
if ($UpgradeRooms) { $launchArgs += '--upgrade-rooms' }
& $PythonPath @launchArgs
if ($LASTEXITCODE -ne 0) { throw 'Defense startup check failed.' }
