# Offline-First Agricultural OS (`agri-os-alpha`)

FarmOS / LiteFarm / Tania-grade dual-mode (**Production** ↔ **Agritourism**) offline-first agricultural operating system built in **[Blood `v0.0.26`](https://github.com/anomalyco/blood)** and **[Blood Native](https://github.com/erkamyaman/blood-native)** over a shared **`blood-core/`** engine (legacy Python/React prototype archived under [`legacy/`](./legacy)):

1. **Self-Hostable PC & Server Web Application (`blood-server/` + `docker-compose.yml`):**
   - Desktop-class **8-view FarmOS workspace** served from a single non-root (`USER agrios`) Blood `http` + `bsqlite` (WAL `transaction_immediate`) binary with **zero external CDN calls** and full XSS escaping:
     - **Dashboard** (8 KPI cards, 11 Quick-Form launchers, active REI/PHI/vet lockouts, interactive mini-map, activity feed)
     - **Map & 3D Planner** (2D parcel/bed/trail/30m-REI/biosecurity SVG map ↔ 3D orbit canvas, right-hand Inspector Drawer, per-structure `.GLB` / `.STEP`, `.KML` / `.GeoJSON` import & export, **real binary OGC GeoPackage `.gpkg` download** for QGIS/ArcGIS Pro, DEM ADA slope check)
     - **Assets Registry** (Beds CRUD, Plantings, Animals & Herds with paddock moves / weight→ADG / vet locks, Structures, Mushroom & Fiber Lots, FSMA GLN Locations)
     - **Logs & Quick Forms** (Unified filterable event journal + task-specific Quick Form modals for Harvest, Spray, Vet, Paddock Move, Dairy Vat, FSMA 204 CTE, ADA Trail, Field Note)
     - **Plans & Pipelines** (SVG Crop Succession Gantt Timeline, Nursery Bench occupancy + Cut-Flower reconciliation, Bast Fiber 5-Stage Kanban, Mushroom M:N Lineage DAG Lab + WOLS 1.5 ZPL)
     - **Commerce & Tours** (Production CSA Shares ↔ Agritourism Tours/U-Pick, 15-min holds & sweep, cutoff swaps, inline Unified Pack List + CSV/HTML, optional PocketBase Commerce Edge reconcile)
     - **Founder Agent OS** (Multi-thread chat, `/slash` tools, BYOK provider bar, server-enforced HTTP `202` HITL Approval Modal, Hybrid BM25+Trigram RRF Memory search, `.farm-os/skills/` browser)
     - **Compliance, Sync & Settings** (FSMA 204 <24h Mock Recall CSV preview & download, tamper-evident Audit Chain viewer, HLC Delta Sync & Android Device Pairing code generator, System Metrics, confirmed Blank/Demo reset)
   - Multi-arch `linux/amd64` + `linux/arm64` Docker image; detects Apple clients (server-side & client-side) to render `"filthy fucking apple user"`.
   - Optional compose profiles for **PocketBase Commerce Edge (`--profile commerce`)** and **OT Telemetry Store-and-Forward Gateway (`--profile ot`)**.
2. **Standalone Native Android APK (`blood-agri/` → `blood-agri/dist/agri-os-blood.apk`):**
   - Compiled ARM64 native Plasma app (`libbloodapp.so`, `liblayout.so`, `libbloodnative.so`) + **bundled native ARM64 `llama.cpp` (`libagrios_llama.so`)** with lazy-trigger GBNF tool-calling, persistent KV cache, live token streaming, mid-generation cancel, RAM-adaptive `n_ctx`, and SHA-256 + HTTP `Range` resumable GGUF downloads.
   - Persistent WAL 28-table relational Android SQLite (`AgriDatabase.java`), scoped `network_security_config.xml`, hardware AndroidKeyStore AES-256-GCM BYOK & Hub Bearer token vault, **QR/Code Device Pairing & real HLC Delta Sync (`/api/sync/push` & `/api/sync/pull`)**, adaptive portrait ↔ landscape UI, built-in `ExpoCamera` WOLS 1.5 QR scanner, direct Zebra ZPL (`:9100` TCP & Bluetooth SPP), and ISO 11784 RFID reader.

## Quick Start

### 1. Run Self-Hosted PC / Server App (1-Click Launchers)
```powershell
# Windows PC (Docker Desktop): starts http://localhost:8080 and opens browser
powershell -ExecutionPolicy Bypass -File scripts\run_pc_server.ps1
# Optional: add -Commerce and/or -Ot profiles
powershell -ExecutionPolicy Bypass -File scripts\run_pc_server.ps1 -Commerce -Ot
```
```bash
# Linux / macOS Docker
./scripts/run_pc_server.sh              # core FarmOS app on :8080
./scripts/run_pc_server.sh --commerce --ot
```

### 2. Verify Unified Blood Workspace
```powershell
$env:BLOOD_TOOLCHAIN = 'local'
blood check --all-errors
blood test --engine vm blood-core       # 34/34 passing
blood test --engine vm blood-agri/src   # 11/11 passing
blood test --engine vm blood-server     # 7/7 VM passing (+ native loopback in Docker/CI)
```

### 3. Build Signed Native ARM64 Android APK
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_blood_apk.ps1
# Output: blood-agri\dist\agri-os-blood.apk (verified with apksigner v3)
```

## License
Core application code is MIT-licensed. External copyleft tools (Sculta, Blender, Mycodo) remain isolated as external sidecars.
