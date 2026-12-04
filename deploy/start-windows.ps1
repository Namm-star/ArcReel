$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot '.venv/Scripts/python.exe'
$frontend = Join-Path $projectRoot 'frontend/dist/index.html'
$settings = Join-Path $projectRoot '.env'
$logDir = Join-Path $projectRoot 'projects/runtime'
$address = 'http://127.0.0.1:1241'

if (!(Test-Path -LiteralPath $python) -or !(Test-Path -LiteralPath $frontend)) {
    throw 'Install the ArcReel Python environment and build the frontend before starting the application.'
}

try {
    $health = Invoke-RestMethod -Uri "$address/health" -TimeoutSec 2
    if ($health) {
        Write-Output "ArcReel is already responding at $address"
        return
    }
} catch {
    if (Get-NetTCPConnection -LocalPort 1241 -State Listen -ErrorAction SilentlyContinue) {
        throw 'Port 1241 is already in use.'
    }
}

if (!(Test-Path -LiteralPath $settings)) {
    Copy-Item -LiteralPath (Join-Path $projectRoot '.env.example') -Destination $settings
}
New-Item -Path $logDir -ItemType Directory -Force | Out-Null

Push-Location -LiteralPath $projectRoot
try {
    $providerEnvironmentKeys = & $python -c 'from lib.config.env_keys import PROVIDER_SECRET_KEYS; print(*sorted(PROVIDER_SECRET_KEYS), sep=chr(10))'
    if ($LASTEXITCODE -ne 0) { throw 'Could not load the ArcReel provider environment rules.' }
    $environmentKeys = @($providerEnvironmentKeys) + @('PYTHONUTF8')
    $savedEnvironment = @{}
    foreach ($name in $environmentKeys) {
        $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
    try {
        $env:PYTHONUTF8 = '1'
        $process = Start-Process -FilePath $python -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
            -ArgumentList '-m', 'uvicorn', 'server.app:app', '--host', '127.0.0.1', '--port', '1241', '--timeout-graceful-shutdown', '10' `
            -RedirectStandardOutput (Join-Path $logDir 'windows-stdout.log') `
            -RedirectStandardError (Join-Path $logDir 'windows-stderr.log')
    } finally {
        foreach ($name in $environmentKeys) {
            [Environment]::SetEnvironmentVariable($name, $savedEnvironment[$name], 'Process')
        }
    }
} finally {
    Pop-Location
}

for ($attempt = 0; $attempt -lt 30; $attempt++) {
    if ($process.HasExited) { break }
    try {
        $homePage = Invoke-WebRequest -Uri "$address/app/" -TimeoutSec 2
        if ($homePage.StatusCode -eq 200) {
            Write-Output "ArcReel is available at $address (PID $($process.Id))."
            return
        }
    } catch {
        Start-Sleep -Seconds 1
    }
}
throw "ArcReel did not become ready. See $(Join-Path $logDir 'windows-stderr.log')."
