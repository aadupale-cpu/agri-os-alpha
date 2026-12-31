<#
.SYNOPSIS
  1-Click Self-Hosted PC Launcher for Offline-First Agricultural OS (Blood Edition).

.DESCRIPTION
  Starts the AgriOS Blood Server (and optional PocketBase Commerce and OT Telemetry Gateway
  sidecars) using Docker Compose, waits for the /health endpoint, and opens the dashboard.

.PARAMETER Commerce
  Enable the PocketBase CSA/visitor commerce storefront profile (port 8090).

.PARAMETER Ot
  Enable the OT Edge Telemetry Gateway sidecar profile.

.PARAMETER Port
  Host port to bind AgriOS Web UI & API (default: 8080).

.PARAMETER Stop
  Stop all running AgriOS Docker Compose containers (including optional profiles).

.PARAMETER NoBrowser
  Do not automatically open the browser after startup.

.EXAMPLE
  .\scripts\run_pc_server.ps1
  .\scripts\run_pc_server.ps1 -Commerce -Ot -Port 8080
  .\scripts\run_pc_server.ps1 -Stop
#>
[CmdletBinding()]
param(
    [switch]$Commerce,
    [switch]$Ot,
    [int]$Port = 8080,
    [switch]$Stop,
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$ComposeFile = Join-Path $RepoRoot "docker-compose.yml"

if (-not (Test-Path $ComposeFile)) {
    Write-Error "docker-compose.yml not found at $ComposeFile"
    exit 1
}

function Show-DockerInstallHelp {
    Write-Host ""
    Write-Host "==================================================================" -ForegroundColor Yellow
    Write-Host "  Docker is not installed or not on PATH." -ForegroundColor Yellow
    Write-Host "==================================================================" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "Option 1 — Install Docker Desktop for Windows (Recommended):" -ForegroundColor Cyan
    Write-Host "  winget install -e --id Docker.DockerDesktop"
    Write-Host "  # Or download: https://www.docker.com/products/docker-desktop/"
    Write-Host "  # After installing, start Docker Desktop and re-run:"
    Write-Host "  .\scripts\run_pc_server.ps1"
    Write-Host ""
    Write-Host "Option 2 — Run via WSL2 (Ubuntu + Docker Engine):" -ForegroundColor Cyan
    Write-Host "  wsl --install -d Ubuntu"
    Write-Host "  # Inside WSL2 Ubuntu:"
    Write-Host "  curl -fsSL https://get.docker.com | sh"
    Write-Host "  sudo usermod -aG docker `$USER && newgrp docker"
    Write-Host "  ./scripts/run_pc_server.sh"
    Write-Host ""
}

$dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
if (-not $dockerCmd) {
    Show-DockerInstallHelp
    exit 1
}

& docker compose version *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: 'docker compose' plugin is missing. Please update Docker Desktop." -ForegroundColor Red
    Show-DockerInstallHelp
    exit 1
}

& docker info *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: Docker daemon is not running. Start Docker Desktop and wait for it to become ready, then re-run this script." -ForegroundColor Red
    exit 1
}

Push-Location $RepoRoot
try {
    if ($Stop) {
        Write-Host "==> Stopping AgriOS PC self-hosted stack..." -ForegroundColor Cyan
        & docker compose --profile commerce --profile ot down
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        Write-Host "AgriOS containers stopped (persistent SQLite data volumes preserved)." -ForegroundColor Green
        exit 0
    }

    $env:PORT = "$Port"
    $composeArgs = @()
    if ($Commerce) { $composeArgs += @("--profile", "commerce") }
    if ($Ot)       { $composeArgs += @("--profile", "ot") }
    $composeArgs += @("up", "-d", "--build")

    Write-Host "==> Starting AgriOS Blood Server on http://localhost:$Port ..." -ForegroundColor Cyan
    if ($Commerce) { Write-Host "    + PocketBase Commerce profile enabled (http://localhost:8090)" -ForegroundColor DarkCyan }
    if ($Ot)       { Write-Host "    + OT Edge Telemetry Gateway profile enabled" -ForegroundColor DarkCyan }

    & docker compose @composeArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Host "ERROR: docker compose up failed (exit $LASTEXITCODE)." -ForegroundColor Red
        exit $LASTEXITCODE
    }

    $healthUrl = "http://127.0.0.1:$Port/health"
    $ready = $false
    Write-Host "==> Waiting for $healthUrl ..." -ForegroundColor Cyan
    for ($i = 0; $i -lt 30; $i++) {
        try {
            $resp = Invoke-WebRequest -Uri $healthUrl -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -eq 200) {
                $ready = $true
                break
            }
        } catch {
            Start-Sleep -Seconds 1
        }
    }

    $uiUrl = "http://localhost:$Port"
    Write-Host ""
    if ($ready) {
        Write-Host "AgriOS PC Server is READY!" -ForegroundColor Green
    } else {
        Write-Host "AgriOS container started (still warming up). Check logs with: docker compose logs -f agri-os" -ForegroundColor Yellow
    }
    Write-Host "  FarmOS Web UI : $uiUrl"
    Write-Host "  Health Check  : $healthUrl"
    if ($Commerce) {
        Write-Host "  PocketBase UI : http://localhost:8090/_/"
    }
    if ($Ot) {
        Write-Host "  OT Gateway    : container agri-os-ot-gateway (docker logs -f agri-os-ot-gateway)"
    }
    Write-Host "  Stop Stack    : .\scripts\run_pc_server.ps1 -Stop"
    Write-Host ""

    if (-not $NoBrowser) {
        Start-Process $uiUrl
    }
} finally {
    Pop-Location
}
