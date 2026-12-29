# Offline-First Agricultural OS (`agri-os-alpha`)

Dual-mode (**Production** ↔ **Agritourism**) offline-first agricultural operating system rebuilt in **[Blood `v0.0.26`](https://github.com/anomalyco/blood)** and **[Blood Native](https://github.com/erkamyaman/blood-native)** with a shared **`blood-core/`** engine powering two standalone deployment targets:

1. **Standalone Native Android APK (`blood-agri/` → `blood-agri/dist/agri-os-blood.apk`):**
   - Real compiled ARM64 native Plasma app (`libbloodapp.so`, `libbloodnative.so`, `liblayout.so`) **plus bundled native ARM64 `llama.cpp` (`libagrios_llama.so`)** for zero-PC offline GGUF inference!
   - 21-table normalized relational Android SQLite (`PRAGMA foreign_keys=ON`), hardware AndroidKeyStore AES-256-GCM BYOK vault, zero-CORS native HTTP (`HttpURLConnection`), native `AlertDialog` HITL approval modals, native Android Share Sheet & `.sqlite`/`.glb`/`.step`/`.kml`/`.geojson`/`.csv`/`.html`/`.zpl` file exports, and bidirectional LAN sync to `blood-server`.
2. **Self-Hostable Docker Server (`blood-server/` + `docker-compose.yml`):**
   - Single static Blood `http` + `bsqlite` 21-table relational SQLite server built for `linux/amd64` and `linux/arm64` (runs on Linux, Windows Docker Desktop, and macOS Docker).
   - Serves an interactive 3D orbit/click-to-place GIS + `.glb` canvas, full 7-domain REST API, multi-turn BYOK Agent Chat with HITL modal, and `/api/sync/*` endpoints to Windows and Linux browsers.
   - Detects Apple clients (`Macintosh`, `Mac OS`, `iPhone`, `iPad`, `iPod`, `Darwin`, `Sec-CH-UA-Platform`, plus client-side JS fallback) and renders `"filthy fucking apple user"` on the webpage.

## Shared `blood-core/` Capabilities (Phases 1–5 Complete)
- **21-Table Relational SQLite Engine:** Normalized tables (`beds`, `crop_plans`, `spray_lockouts`, `bench_allocations`, `cut_flower_logs`, `fiber_lots`, `animals`, `paddock_moves`, `vet_treatments`, `lots`, `lot_edges`, `csa_items`, `csa_holds`, `csa_swaps`, `trails`, `structures`, `field_logs`, `chat_threads`, `chat_messages`, `agent_memory`, `sync_snapshots`) with **Start Blank Farm / Reset Demo** controls.
- **Full 7-Domain Invariants:** Crop bed CRUD + overlap rejection + botanical rotation warnings + spray/PHI locks; Nursery peak bench overflow + cut-flower reconciliation; Bast fiber 5-stage 14% baling block + 14–16% decortication warning + 2% 1-to-N `lot_edges`; Livestock paddock moves + weight→ADG + hard vet withdrawal lock + FSMA 204 M:1 lot merge; Mycology M:N DAG cycle detection + Split/Merge + BE% + contamination upstream/sibling quarantine + WOLS 1.5 ZPL; Atomic CSA/tour holds (15-min expiry sweep) + cutoff-enforced swaps + unified pack list CSV/HTML; Agritourism ADA `<= 8%` trails + 30m REI biosecurity exclusion.
- **3D CAD & GIS Engine:** Natural-language `L x W` prompt parser, genuine watertight **binary glTF 2.0 (`.glb`)** and **ISO 10303-21 (`.step`)** synthesizers, KML/GeoJSON import & mode-filtered export, interactive 2D GIS / 3D Isometric pan+zoom canvas on Android (Option 3A) and 3D orbit canvas in Docker Web UI.
- **Standalone Multi-Turn Tool-Calling Agent OS:**
  - **9 Providers:** On-Device ARM64 `llama.cpp` (with 1-tap `Qwen2.5-0.5B-Instruct-Q4_K_M.gguf` downloader), Local `llama-server`, Ollama, Groq (sanitized), Gemini, OpenRouter, NVIDIA NIM, Anthropic Claude, OpenAI — governed by `OfflinePrivate` vs `CloudBurst` network policy + Test Ping.
  - **Real Tool-Calling Loop:** 7 auto-executed read-only tools + 8 HITL-gated mutating tools (`MAX_STEPS=8`, `MAX_REPEATS=2`, 4,000-char truncation, self-repair prompt), multi-thread chat with pin/delete/auto-compaction, **Hybrid BM25 + Trigram-Cosine RRF Memory**, real embedded `.farm-os/skills/*/SKILL.md` progressive disclosure, and deterministic offline `/slash` commands.

## Build & Run

### 1. Typecheck & Test Unified Blood Workspace
```powershell
$env:BLOOD_TOOLCHAIN = 'local'
blood check --all-errors
blood test --engine vm blood-core
blood test --engine vm blood-agri/src
blood test --engine vm blood-server
```

### 2. Build Native Android APK (with ARM64 `llama.cpp`)
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_blood_apk.ps1
# Output: blood-agri\dist\agri-os-blood.apk (verified with apksigner v3)
```

### 3. Run Self-Hostable Docker Server (Windows / Linux / macOS Docker)
```bash
docker compose up -d --build
# Open http://localhost:8080 (SQLite persists in the agri_os_data Docker volume)
```

## License
Core application code is permissively licensed (MIT). Copyleft external tools remain isolated as optional external sidecars.
