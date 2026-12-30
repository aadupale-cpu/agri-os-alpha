# Offline-First Agricultural OS (`agri-os-alpha`)

Production-hardened dual-mode (**Production** ↔ **Agritourism**) offline-first agricultural operating system built in **[Blood `v0.0.26`](https://github.com/anomalyco/blood)** and **[Blood Native](https://github.com/erkamyaman/blood-native)** over a shared **`blood-core/`** engine (legacy Python/React prototype archived under [`legacy/`](./legacy)):

1. **Standalone Native Android APK (`blood-agri/` → `blood-agri/dist/agri-os-blood.apk`):**
   - Compiled ARM64 native Plasma app (`libbloodapp.so`, `liblayout.so`, `libbloodnative.so`) + **bundled native ARM64 `llama.cpp` (`libagrios_llama.so`)** with **lazy-trigger GBNF tool-calling**, **persistent KV prefix caching**, **live token streaming**, **mid-generation cancel**, **RAM-adaptive `n_ctx`**, and **SHA-256 + HTTP `Range` resumable GGUF downloads**.
   - Persistent WAL 28-table relational Android SQLite (`AgriDatabase.java`, `PRAGMA foreign_keys=ON`, `busy_timeout=5000`), scoped `network_security_config.xml`, hardware AndroidKeyStore AES-256-GCM BYOK vault, bundled `.farm-os/skills/*/SKILL.md` assets, adaptive portrait ↔ landscape (74dp left rail + split panes) UI, built-in `ExpoCamera` + ZXing WOLS 1.5 QR scanner, direct Zebra ZPL (`:9100` TCP & Bluetooth RFCOMM SPP), ISO 11784 RFID reader, and WAL-checkpointed `.sqlite`/`.glb`/`.step`/`.kml`/`.geojson`/`.csv`/`.html`/`.zpl` exports.
2. **Self-Hostable Multi-Arch Docker Server (`blood-server/` + `docker-compose.yml`):**
   - Non-root (`USER agrios`) Blood `http` + `bsqlite` (`transaction_immediate` WAL) server supporting `linux/amd64` and `linux/arm64` (Linux, Windows Docker Desktop, macOS Docker).
   - Serves an XSS-safe interactive 3D orbit/click-to-place GIS canvas, full 7-domain + FSMA 204 + HLC delta sync + device-pairing RBAC + server-enforced HTTP `202` HITL REST API to Windows & Linux browsers, while detecting Apple clients (server-side & client-side) to render `"filthy fucking apple user"`.
   - Optional compose profiles for **PocketBase Commerce Edge (`--profile commerce`)** and **OT Telemetry Store-and-Forward Gateway (`--profile ot`)**.

## Build, Test & Run

### 1. Unified Blood Verification Gate
```powershell
$env:BLOOD_TOOLCHAIN = 'local'
blood check --all-errors
blood test --engine vm blood-core       # 34/34 passing
blood test --engine vm blood-agri/src   # 8/8 passing
blood test --engine vm blood-server     # 5/5 VM passing (+ native loopback in Docker/CI)
```

### 2. Build Signed Native ARM64 Android APK
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_blood_apk.ps1
# Supports optional release signing via ANDROID_KEYSTORE_PATH / PASS / ALIAS / KEY_PASS
# Output: blood-agri\dist\agri-os-blood.apk (verified with apksigner v3)
```

### 3. Self-Host via Docker Compose
```bash
# Core Blood server only (http://localhost:8080)
docker compose up -d --build

# With optional PocketBase commerce storefront (:8090) and/or OT telemetry gateway
docker compose --profile commerce --profile ot up -d --build
```

## Architecture & CI
- **CI Pipeline:** [`.github/workflows/ci.yml`](./.github/workflows/ci.yml) runs `blood check` + `blood test`, non-root Docker smoke + Apple UA regression, and `edge/ot-gateway/gateway.py --self-test`.
- **License:** Core application code is MIT-licensed. External copyleft tools (Sculta, Blender, Mycodo) remain isolated as external sidecars.
