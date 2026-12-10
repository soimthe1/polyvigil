# PolyVigil developer commands. Run from anywhere: .\scripts\dev.ps1 <command>
#
#   setup    create .venv (Python 3.11) from requirements.txt, npm ci in web\, create .env from
#            .env.example, enable the git hooks (core.hooksPath .githooks)
#   start    stop leftovers, start engine + API (uvicorn :8000) + web (Vite :5173) in this window,
#            wait until healthy, open the browser. Ctrl+C stops all three.
#            options: -ApiPort 8000 -WebPort 5173 -SkipBrowser
#   stop     stop the dev processes started by start
#   status   show what is running
#   logs     follow logs of the dockerised dev stack (docker-compose.yaml)
#   test     compile + import check of api/engine, pytest, web production build
#   build    build the three images and save them to dist\<brand slug>-<timestamp>.tar
#   check    release check: would any committed file leak private data? (scripts/release_check.py)
#   publish  test, release check, commit everything with -Message, push (pre-push hook re-checks)
#            options: -Message "text"

param(
    [Parameter(Position = 0)]
    [ValidateSet("setup", "start", "stop", "status", "logs", "test", "build", "check", "publish", "help")]
    [string]$Command = "help",

    [int]$ApiPort = 8000,
    [int]$WebPort = 5173,
    [switch]$SkipBrowser,
    [string]$Message = ""
)

# Continue, not Stop: Windows PowerShell 5.1 turns any stderr line from a native
# tool (npm/pip/docker warnings) into a terminating error under Stop. Every native
# call below checks $LASTEXITCODE instead.
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$Web = Join-Path $Root "web"
# Absolute interpreter path: a bare "python" can resolve to a global install with
# different packages, which still starts and answers requests, so it fails silently.
$Py = Join-Path $Root ".venv\Scripts\python.exe"
$PidFile = Join-Path $Root ".dev-pids"
# Image and archive names: POLYVIGIL_IMAGE_PREFIX from .env (default polyvigil), brand slug.
$Prefix = "polyvigil"
$envFile0 = Join-Path $Root ".env"
if (Test-Path $envFile0) {
    $line = Select-String -Path $envFile0 -Pattern '^POLYVIGIL_IMAGE_PREFIX=(.+)$' | Select-Object -First 1
    if ($line) { $Prefix = $line.Matches[0].Groups[1].Value.Trim() }
}
$Images = @("$Prefix-engine:latest", "$Prefix-api:latest", "$Prefix-web:latest")

function Say($text, $color = "Cyan") { Write-Host $text -ForegroundColor $color }

function Stop-DevProcesses {
    if (Test-Path $PidFile) {
        foreach ($id in Get-Content $PidFile) {
            # taskkill /T also ends child processes (uvicorn reloader, Vite's node.exe).
            & taskkill /PID $id /T /F 2>$null | Out-Null
        }
        Remove-Item $PidFile -Force
    }
    # Windows lets a second process listen on a port that is already in use, so a
    # leftover API from a closed window would silently answer half the requests.
    foreach ($port in @($ApiPort, $WebPort)) {
        Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
            Select-Object -ExpandProperty OwningProcess -Unique |
            ForEach-Object { & taskkill /PID $_ /T /F 2>$null | Out-Null }
    }
}

function Wait-Http($url, $seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        try { Invoke-WebRequest $url -UseBasicParsing -TimeoutSec 3 | Out-Null; return $true } catch { Start-Sleep -Milliseconds 500 }
    }
    return $false
}

function Assert-Setup {
    if (-not (Test-Path $Py)) { throw ".venv missing - run: .\scripts\dev.ps1 setup" }
    if (-not (Test-Path (Join-Path $Web "node_modules"))) { throw "web\node_modules missing - run: .\scripts\dev.ps1 setup" }
    if (-not (Test-Path (Join-Path $Root ".env"))) { throw ".env missing - run: .\scripts\dev.ps1 setup" }
}

switch ($Command) {
    "setup" {
        if (-not (Test-Path $Py)) {
            Say "Creating .venv (Python 3.11)..."
            & py -3.11 -m venv (Join-Path $Root ".venv")
            if ($LASTEXITCODE) { throw "Could not create the venv - is Python 3.11 installed (py -3.11)?" }
        }
        Say "Installing Python packages..."
        & $Py -m pip install --disable-pip-version-check -q -r (Join-Path $Root "requirements.txt")
        if ($LASTEXITCODE) { throw "pip install failed." }
        Say "Installing web packages..."
        Push-Location $Web; try { & npm ci } finally { Pop-Location }
        if ($LASTEXITCODE) { throw "npm ci failed." }
        $envFile = Join-Path $Root ".env"
        if (-not (Test-Path $envFile)) {
            Copy-Item (Join-Path $Root ".env.example") $envFile
            Say "Created .env from .env.example - fill in the secrets. Settings are in config\config.yaml." Yellow
        }
        & git -C $Root config core.hooksPath .githooks
        Say "Setup complete. Next: .\scripts\dev.ps1 start" Green
    }

    "start" {
        Assert-Setup
        Say "Stopping leftovers from a previous start..."
        Stop-DevProcesses
        $env:PYTHONPATH = $Root
        $env:APP_ENV = "dev"
        $engine = Start-Process -FilePath $Py -WorkingDirectory $Root -NoNewWindow -PassThru `
            -ArgumentList "-m", "engine.main"
        $api = Start-Process -FilePath $Py -WorkingDirectory $Root -NoNewWindow -PassThru `
            -ArgumentList "-m", "uvicorn", "api.main:app", "--reload", "--port", $ApiPort
        $ui = Start-Process -FilePath "cmd.exe" -WorkingDirectory $Web -NoNewWindow -PassThru `
            -ArgumentList "/c", "npm run dev -- --port $WebPort --strictPort"
        Set-Content $PidFile @($engine.Id, $api.Id, $ui.Id)
        try {
            # The API applies database migrations before it answers, with retries for a slow Postgres.
            if (-not (Wait-Http "http://localhost:$ApiPort/api/health" 120)) { throw "API did not answer on port $ApiPort within 120s - see the output above." }
            if (-not (Wait-Http "http://localhost:$WebPort" 60)) { throw "Web did not answer on port $WebPort within 60s - see the output above." }
            Say "Ready: http://localhost:$WebPort  (API docs http://localhost:$ApiPort/docs; engine logs below). Ctrl+C stops all three." Green
            if (-not $SkipBrowser) { Start-Process "http://localhost:$WebPort" }
            while (-not ($engine.HasExited -or $api.HasExited -or $ui.HasExited)) { Start-Sleep -Seconds 1 }
            Say "A dev process exited - stopping the others." Yellow
        }
        finally { Stop-DevProcesses }
    }

    "stop" { Stop-DevProcesses; Say "Dev processes stopped." Green }

    "status" {
        $alive = @()
        if (Test-Path $PidFile) { $alive = Get-Content $PidFile | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue } }
        if ($alive) { Say ("Started by dev.ps1 start: PIDs {0}" -f ($alive -join ", ")) Green } else { Say "No processes from dev.ps1 start (engine has no port; this is its only indicator)." Yellow }
        foreach ($item in @(@("api", $ApiPort), @("web", $WebPort))) {
            $conn = Get-NetTCPConnection -LocalPort $item[1] -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($conn) { Say ("{0,-4} port {1}: running (PID {2})" -f $item[0], $item[1], $conn.OwningProcess) Green }
            else { Say ("{0,-4} port {1}: not running" -f $item[0], $item[1]) Yellow }
        }
    }

    "logs" { & docker compose -f (Join-Path $Root "docker-compose.yaml") logs -f }

    "test" {
        if (-not (Test-Path $Py)) { throw ".venv missing - run: .\scripts\dev.ps1 setup" }
        $env:PYTHONPATH = $Root
        Push-Location $Root
        try {
            Say "Python: compile check..."
            & $Py -m compileall -q api engine shared migrations scripts tests
            if ($LASTEXITCODE) { throw "Compile check failed." }
            Say "Python: import check (engine imports torch; this can take a few minutes)..."
            & $Py -c "import api.main, engine.main, engine.scheduler; print('import OK')"
            if ($LASTEXITCODE) { throw "Import check failed." }
            Say "Python: tests (pytest)..."
            & $Py -m pytest -q tests
            if ($LASTEXITCODE) { throw "Config tests failed." }
        }
        finally { Pop-Location }
        Say "Web: type check and production build..."
        Push-Location $Web; try { & npm run build } finally { Pop-Location }
        if ($LASTEXITCODE) { throw "Web build failed." }
        Say "All checks passed." Green
    }

    "build" {
        foreach ($ignore in @(".dockerignore", "web\.dockerignore")) {
            if (-not (Test-Path (Join-Path $Root $ignore))) { throw "$ignore missing - it keeps .venv, node_modules, *.tar and .env* out of the build context." }
        }
        Say "Building images: $($Images -join ', ')..."
        & docker compose -f (Join-Path $Root "docker-compose.yaml") build
        if ($LASTEXITCODE) { throw "docker compose build failed." }
        $dist = Join-Path $Root "dist"
        New-Item -ItemType Directory -Force $dist | Out-Null
        $slug = (& $Py -c "from shared.brand import brand; print(brand()['slug'])").Trim()
        if (-not $slug) { $slug = $Prefix }
        $tar = Join-Path $dist ("{0}-{1}.tar" -f $slug, (Get-Date -Format "yyyyMMdd-HHmm"))
        Say "Saving images to $tar ..."
        & docker save -o $tar @Images
        if ($LASTEXITCODE) { throw "docker save failed." }
        Say ("Done: {0} ({1:N0} MB)" -f $tar, ((Get-Item $tar).Length / 1MB)) Green
        Say "Copy to the target: the .tar, docker-compose.prod.yaml, .env.prod.example, config\, branding\, FIRST_DEPLOYMENT.md" Green
    }

    "check" {
        & $Py (Join-Path $Root "scripts
elease_check.py")
        if ($LASTEXITCODE) { throw "Release check: NOT ready." }
    }

    "publish" {
        if (-not $Message) { throw 'publish needs -Message "what changed"' }
        & $PSCommandPath test
        if ($LASTEXITCODE) { throw "Tests failed - not publishing." }
        & $PSCommandPath check
        if ($LASTEXITCODE) { throw "Release check failed - not publishing." }
        & git -C $Root config core.hooksPath .githooks
        & git -C $Root add -A
        & git -C $Root commit -m $Message
        if ($LASTEXITCODE) { throw "git commit failed (nothing to commit?)." }
        & git -C $Root push origin HEAD
        if ($LASTEXITCODE) { throw "git push failed (the pre-push hook prints the reason)." }
        Say "Published." Green
    }

    default { Get-Content $PSCommandPath -TotalCount 16 | ForEach-Object { $_ -replace "^# ?", "" } }
}
