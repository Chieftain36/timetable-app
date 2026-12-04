param(
    [string]$DatabaseName = 'timetable_sprint7_demo_20261122',
    [string]$PythonPath,
    [string]$PgBin = 'C:/Program Files/PostgreSQL/18/bin',
    [ValidateRange(1024,65535)][int]$Port = 8000,
    [switch]$CheckOnly,
    [switch]$VerifyDemo,
    [switch]$UpgradeRooms,
    [switch]$UpgradeSectionLoads,
    [switch]$UpgradeFinal,
    [string]$OriginalPdf,
    [string]$RuntimeDirectory = (Join-Path $PSScriptRoot 'test-results')
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

if ($VerifyDemo -and ($UpgradeRooms -or $UpgradeSectionLoads -or $UpgradeFinal -or $OriginalPdf)) {
    throw 'Use -VerifyDemo separately from database upgrade flags.'
}

if ($VerifyDemo) {
    if (-not $PythonPath) {
        $localPython = Join-Path $RuntimeDirectory 'demo-native-venv/Scripts/python.exe'
        $PythonPath = if (Test-Path -LiteralPath $localPython) {
            $localPython
        } else { '.venv/Scripts/python.exe' }
    }
    if (-not (Test-Path -LiteralPath $PythonPath)) { throw 'Set -PythonPath to the Python environment for demo verification.' }
    $previewAccess = Join-Path $PSScriptRoot 'test-results/PREVIEW_DEFENSE_ACCESS_RU.md'
    $accessFile = if ($Port -eq 8003 -and (Test-Path -LiteralPath $previewAccess)) {
        $previewAccess
    } else { Join-Path $RuntimeDirectory 'DEFENSE_ACCESS_RU.md' }
    & $PythonPath -m tools.verify_demo --port $Port --access-file $accessFile
    exit $LASTEXITCODE
}

if (-not $CheckOnly -and (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
    Where-Object LocalAddress -In @('127.0.0.1', '0.0.0.0', '::1', '::'))) {
    throw "Port $Port is already in use. Stop the running site and try again. For the Docker version, run: docker compose stop app"
}

if (-not $PythonPath) {
    foreach ($candidate in @('.venv/Scripts/python.exe', (Join-Path $RuntimeDirectory 'demo-native-venv/Scripts/python.exe'))) {
        if (Test-Path -LiteralPath $candidate) {
            try {
                & $candidate -c 'import asyncpg, fastapi, uvicorn, pydantic' *> $null
            } catch {
                # Windows PowerShell 5.1 can turn stderr from a broken venv into a terminating error.
                continue
            }
            if ($LASTEXITCODE -eq 0) {
                $PythonPath = $candidate
                break
            }
        }
    }
    if (-not $PythonPath) { throw 'No usable Python environment found. Create .venv and install requirements.txt, or pass -PythonPath.' }
}

if (-not $env:DATABASE_URL) {
    $cluster = Join-Path $RuntimeDirectory 'demo-native-pgdata'
    $passwordFile = Join-Path $RuntimeDirectory 'demo-native-pg-password.txt'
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
    $jwtFile = Join-Path $RuntimeDirectory 'demo-sprint7-jwt.txt'
    if (-not (Test-Path -LiteralPath $jwtFile)) { throw 'Set JWT_SECRET_KEY for the selected database.' }
    $env:JWT_SECRET_KEY = (Get-Content -LiteralPath $jwtFile -Raw).Trim()
}

$launchArgs = @('-m', 'tools.defense_runtime', '--database', $DatabaseName, '--port', $Port)
if ($CheckOnly) { $launchArgs += '--check' }
if ($UpgradeRooms) { $launchArgs += '--upgrade-rooms' }
if ($UpgradeSectionLoads) { $launchArgs += '--upgrade-section-loads' }
if ($UpgradeFinal) { $launchArgs += '--upgrade-final' }
if ($OriginalPdf) { $launchArgs += @('--original-pdf', $OriginalPdf) }
& $PythonPath @launchArgs
if ($LASTEXITCODE -ne 0) { throw 'Defense startup check failed.' }
