#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
COMPOSE_FILE="${REPO_ROOT}/docker-compose.yml"

COMMERCE=0
OT=0
STOP=0
NO_BROWSER=0
PORT="${PORT:-8080}"

usage() {
  cat <<'EOF'
Usage: ./scripts/run_pc_server.sh [OPTIONS]

1-Click Self-Hosted PC Launcher for Offline-First Agricultural OS (Blood Edition).

Options:
  --commerce      Enable PocketBase CSA/visitor commerce storefront (port 8090)
  --ot            Enable OT Edge Telemetry Gateway sidecar
  --port <PORT>   Host port for AgriOS Web UI & API (default: 8080)
  --stop          Stop all AgriOS Docker Compose containers (preserves data volumes)
  --no-browser    Do not automatically open the web browser
  -h, --help      Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --commerce) COMMERCE=1; shift ;;
    --ot) OT=1; shift ;;
    --stop) STOP=1; shift ;;
    --no-browser) NO_BROWSER=1; shift ;;
    --port)
      if [[ $# -lt 2 ]]; then echo "ERROR: --port requires a value" >&2; exit 1; fi
      PORT="$2"; shift 2 ;;
    --port=*)
      PORT="${1#*=}"; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      echo "ERROR: Unknown option '$1'" >&2
      usage >&2
      exit 1 ;;
  esac
done

if [[ ! -f "${COMPOSE_FILE}" ]]; then
  echo "ERROR: docker-compose.yml not found at ${COMPOSE_FILE}" >&2
  exit 1
fi

show_docker_install_help() {
  cat <<'EOF' >&2

==================================================================
  Docker (with Compose) is not installed or not on PATH.
==================================================================

Linux (Debian/Ubuntu/Fedora/Arch):
  curl -fsSL https://get.docker.com | sh
  sudo usermod -aG docker "$USER" && newgrp docker
  ./scripts/run_pc_server.sh

macOS (Homebrew):
  brew install --cask docker
  open -a Docker
  ./scripts/run_pc_server.sh

EOF
}

if ! command -v docker >/dev/null 2>&1; then
  show_docker_install_help
  exit 1
fi

if docker compose version >/dev/null 2>&1; then
  COMPOSE_CMD=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE_CMD=(docker-compose)
else
  echo "ERROR: Neither 'docker compose' nor 'docker-compose' was found." >&2
  show_docker_install_help
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  echo "ERROR: Docker daemon is not running or you lack permissions (try 'sudo systemctl start docker' or open Docker Desktop)." >&2
  exit 1
fi

cd "${REPO_ROOT}"

if [[ "${STOP}" -eq 1 ]]; then
  echo "==> Stopping AgriOS PC self-hosted stack..."
  "${COMPOSE_CMD[@]}" --profile commerce --profile ot down
  echo "AgriOS containers stopped (persistent SQLite data volumes preserved)."
  exit 0
fi

PROFILE_ARGS=()
if [[ "${COMMERCE}" -eq 1 ]]; then
  PROFILE_ARGS+=(--profile commerce)
fi
if [[ "${OT}" -eq 1 ]]; then
  PROFILE_ARGS+=(--profile ot)
fi

echo "==> Starting AgriOS Blood Server on http://localhost:${PORT} ..."
if [[ "${COMMERCE}" -eq 1 ]]; then echo "    + PocketBase Commerce profile enabled (http://localhost:8090)"; fi
if [[ "${OT}" -eq 1 ]]; then echo "    + OT Edge Telemetry Gateway profile enabled"; fi

PORT="${PORT}" "${COMPOSE_CMD[@]}" "${PROFILE_ARGS[@]}" up -d --build

HEALTH_URL="http://127.0.0.1:${PORT}/health"
UI_URL="http://localhost:${PORT}"
READY=0

if command -v curl >/dev/null 2>&1; then
  echo "==> Waiting for ${HEALTH_URL} ..."
  for _ in $(seq 1 30); do
    if curl -fsS "${HEALTH_URL}" >/dev/null 2>&1; then
      READY=1
      break
    fi
    sleep 1
  done
fi

echo ""
if [[ "${READY}" -eq 1 ]]; then
  echo "AgriOS PC Server is READY!"
else
  echo "AgriOS container started. Check status with: docker compose logs -f agri-os"
fi
echo "  FarmOS Web UI : ${UI_URL}"
echo "  Health Check  : ${HEALTH_URL}"
if [[ "${COMMERCE}" -eq 1 ]]; then
  echo "  PocketBase UI : http://localhost:8090/_/"
fi
if [[ "${OT}" -eq 1 ]]; then
  echo "  OT Gateway    : container agri-os-ot-gateway (docker logs -f agri-os-ot-gateway)"
fi
echo "  Stop Stack    : ./scripts/run_pc_server.sh --stop"
echo ""

if [[ "${NO_BROWSER}" -eq 0 ]]; then
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "${UI_URL}" >/dev/null 2>&1 || true
  elif command -v open >/dev/null 2>&1; then
    open "${UI_URL}" >/dev/null 2>&1 || true
  fi
fi
