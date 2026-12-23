# One-command setup for Windows (PowerShell): checks the tools, makes a virtual environment, installs Saras,
# prepares Attendee (Docker Desktop with WSL2) and creates .env and saras.toml. Safe to run again.
#   $env:SARAS_SETUP_SKIP_DOCKER = "1"   skip the Attendee images
#   $env:SARAS_SETUP_SKIP_UI = "1"       skip building the page (needs Node.js)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$missing = $false

function Ok($m)  { Write-Host "  ok   $m" }
function Bad($m, $fix) { Write-Host "  MISSING  $m`n           $fix"; $script:missing = $true }
function Has($c) { return [bool](Get-Command $c -ErrorAction SilentlyContinue) }

Write-Host "Checking your computer"
$py = $null
foreach ($c in @("py", "python3", "python")) {
  if (Has $c) {
    $args1 = @(); if ($c -eq "py") { $args1 = @("-3") }
    & $c @args1 -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" 2>$null
    if ($LASTEXITCODE -eq 0) { $py = @($c) + $args1; break }
  }
}
if ($py) { $pyExe = $py[0]; $pyArgs = @($py | Select-Object -Skip 1); Ok "Python" } else { Bad "Python 3.12 or newer" "winget install Python.Python.3.12   (tick 'Add to PATH')" }
if (Has "git") { Ok "git" } else { Bad "git" "winget install Git.Git" }
if (Has "ffmpeg") { Ok "ffmpeg" } else { Bad "ffmpeg" "winget install Gyan.FFmpeg   (then open a new PowerShell)" }
if ($env:SARAS_SETUP_SKIP_DOCKER -eq "1") { Write-Host "  skip Docker (SARAS_SETUP_SKIP_DOCKER=1)" }
else {
  $dockerOk = $false
  if (Has "docker") { docker info *> $null; $dockerOk = ($LASTEXITCODE -eq 0) }
  if ($dockerOk) { Ok "Docker" } else { Bad "Docker Desktop (running)" "winget install Docker.DockerDesktop, turn on WSL2 when it asks, then start it" }
}
if ($missing) { Write-Host "`nInstall what is missing, then run .\setup.ps1 again."; exit 1 }

Write-Host "Installing Saras"
if (-not (Test-Path .venv)) { & $pyExe @pyArgs -m venv .venv }
$venvPy = ".\.venv\Scripts\python.exe"
& $venvPy -m pip install --quiet --upgrade pip
& $venvPy -m pip install --quiet -e ".[dev,modal]"
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
Ok "installed in .venv"

if (-not (Test-Path .env)) { Copy-Item .env.example .env; Ok ".env created from .env.example" }
if (-not (Test-Path saras.toml)) { Copy-Item saras.example.toml saras.toml; Ok "saras.toml created from saras.example.toml" }

if ($env:SARAS_SETUP_SKIP_DOCKER -ne "1") {
  Write-Host "Preparing Attendee (the first time takes a few minutes)"
  $compose = @("compose", "-f", "docker-compose.attendee.yml")
  if (-not (Test-Path .env.attendee)) { New-Item -ItemType File .env.attendee | Out-Null }  # compose reads it; filled in below
  docker @compose pull postgres redis
  docker @compose build
  if (-not (Test-Path .env.attendee) -or (Get-Item .env.attendee).Length -eq 0) {
    $out = docker @compose run --rm --no-deps app python init_env.py
    if ($LASTEXITCODE -ne 0) { throw "could not create .env.attendee" }
    [System.IO.File]::WriteAllText("$PWD\.env.attendee", (($out -join "`n") + "`n"))
  }
  docker @compose up -d postgres redis
  docker @compose run --rm app python manage.py migrate
  Ok "Attendee images ready"
}

if ($env:SARAS_SETUP_SKIP_UI -ne "1") {
  if (Has "npm") { Push-Location ui; npm install --silent; npm run build --silent; Pop-Location; Ok "your page is built" }
  else { Write-Host "  skip the page: Node.js is not installed (needed once, to build it; see docs/quick-start.md)" }
}

Write-Host @"

Done. Next:
  .\.venv\Scripts\Activate.ps1
  saras attendee up
  saras init        # a short wizard: your accounts, one step at a time
  saras doctor      # shows what is working and how to fix what is not
"@
