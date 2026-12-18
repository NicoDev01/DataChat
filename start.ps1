# DataChat mit einem Befehl starten (Windows):
#   powershell -ExecutionPolicy Bypass -File start.ps1
# Braucht uv (https://docs.astral.sh/uv/) und Node.js 22. Python 3.12 holt uv bei Bedarf selbst.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$port = if ($env:PORT) { $env:PORT } else { "8090" }

foreach ($tool in "uv", "npm") {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        $hint = if ($tool -eq "uv") { "winget install astral-sh.uv" } else { "winget install OpenJS.NodeJS.LTS" }
        Write-Host "$tool fehlt. Installieren mit: $hint" -ForegroundColor Red
        exit 1
    }
}

if (-not (Test-Path .venv)) {
    Write-Host "Lege Python-Umgebung an ..."
    uv venv --python 3.12 .venv
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}
Write-Host "Prüfe Python-Pakete ..."
uv pip install --quiet --python .venv\Scripts\python.exe -r backend\requirements.txt
if ($LASTEXITCODE) { exit $LASTEXITCODE }

# Oberfläche nur neu bauen, wenn sie fehlt oder der Quellcode neuer ist.
$built = Get-Item frontend\dist\index.html -ErrorAction SilentlyContinue
$newest = Get-ChildItem frontend\src, frontend\package-lock.json, frontend\index.html -Recurse -File |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $built -or $newest.LastWriteTime -gt $built.LastWriteTime) {
    Write-Host "Baue Oberfläche ..."
    npm --prefix frontend ci --no-audit --no-fund
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
    npm --prefix frontend run build
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}

$url = "http://127.0.0.1:$port"
# Browser öffnen, sobald der Server antwortet.
Start-Job -ScriptBlock {
    param($url)
    for ($i = 0; $i -lt 60; $i++) {
        try { Invoke-WebRequest "$url/api/health" -UseBasicParsing -TimeoutSec 1 | Out-Null; Start-Process $url; return } catch { Start-Sleep 1 }
    }
} -ArgumentList $url | Out-Null

Write-Host "DataChat läuft auf $url (Beenden mit Strg+C)" -ForegroundColor Green
Set-Location backend
& ..\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port $port
