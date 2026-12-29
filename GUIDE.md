# Offline-First Agricultural OS — Comprehensive Build, Usage & Customization Guide

This guide explains **everything that was built**, **how to run and use every feature** (Desktop WebView, Farm Hub API, and Android APK), and **how others can customize, extend, and deploy it** for their own farm, nursery, mushroom lab, ranch, or agritourism operation.

For the authoritative engineering contract and mission checklist, also see [INDEX.md](./INDEX.md), [SPEC.md](./SPEC.md), and [MISSIONS.md](./MISSIONS.md).

---

## 1. Architecture & What Was Built

The Offline-First Agricultural OS is a **permissively licensed (MIT / Apache-2.0)** monorepo combining a Python FastAPI + SQLite WAL local hub, a 100% offline-bundled React/TypeScript visual WebView, an embedded multi-provider Agent OS, isolated hardware/CAD/GIS sidecars, a PocketBase direct-to-consumer edge, and a Capacitor Android APK.

```text
┌─────────────────────────────────────────────────────────────────────────┐
│             Seamless Portrait <-> Landscape UI / Android APK            │
│  Mode 1: PRODUCTION (Crops, Nursery, Fiber, Livestock, Mushrooms, CSA)  │
│  Mode 2: AGRITOURISM (Tours/U-Pick, ADA Trails, Pavilions, REI Buffers) │
│  Offline Visuals: ECharts · Cytoscape M:N DAG · MapLibre + Three.js 3D  │
└───────────────────┬─────────────────────────────────┬───────────────────┘
                    │ Native @capacitor-community/    │ Optional Local LAN
                    │ sqlite (zero-network field use) │ HTTP/SSE Sync
┌───────────────────▼──────────────────┐   ┌──────────▼───────────────────┐
│   Shared Operational & GIS Ledger    │   │   Founder OS Agent Brain     │
│  • SQLite WAL (backend/app/db/)      │   │  • Multi-Provider LLM Router │
│  • Universal M:N lot_edges DAG       │   │    (Local llama-server first,│
│  • OGC GeoPackage (gis/property.gpkg)│   │     NIM/Groq/Gemini/OR burst)│
│  • QGIS / ArcGIS / Google Maps KML   │   │  • .farm-os/ SKILL.md loader │
└───────────────────┬──────────────────┘   │  • Local MCP + LangGraph     │
                    │                      │    HITL interrupt() writes   │
                    │                      └──────────┬───────────────────┘
┌───────────────────▼─────────────────────────────────▼───────────────────┐
│                Isolated OT, Commerce & Headless CAD Sidecars            │
│  • Mycodo/InfluxDB batch rollup   • WeMush WOLS 1.5 QR + Zebra ZPL      │
│  • PocketBase atomic checkout     • Sculta / build123d / IFC / Blender  │
└─────────────────────────────────────────────────────────────────────────┘
```

### Repository Map

| Path | Role |
| :--- | :--- |
| `backend/app/db/schema.sql` | Authoritative SQLite DDL (`WAL`, `foreign_keys = ON`, 14 asset types, `lot_edges` M:N DAG, `structure_designs`, `csa_inventory`, `csa_reservations`). |
| `backend/app/db/dag.py` | Cycle-checked M:N transformation graph engine (`add_lot_edge`, `trace_upstream`, `trace_downstream`, `find_siblings_via_parents`, `verify_mass_balance`). |
| `backend/app/db/seed.py` | Idempotent dual-mode demo farm seeder (populates SQLite, `gis/property.gpkg`, and watertight `.glb` models). |
| `backend/app/modules/` | Core domain engines: `crops.py`, `nursery.py`, `fiber.py`, `livestock.py`, `mycology.py`, `csa.py`, `structures.py`. |
| `backend/app/agent_os/` | `router.py` (5-provider OpenAI-compatible router + sanitizer + cooldown failover), `skill_loader.py` (`SKILL.md` + dated memory recency gate), `mcp_server.py` (flat GBNF-safe schemas + intent routing), `graph.py` (LangGraph HITL `interrupt()` + loop caps). |
| `backend/app/sidecars/` | `mycodo_rollup.py`, `zpl_wols.py`, `pocketbase_sync.py`, `cad_bridge.py`, `gis_bridge.py`. |
| `backend/app/main.py` | FastAPI local hub REST API + SSE event stream (`/api/events/stream`). |
| `frontend/src/` | Offline-bundled Vite + React + TypeScript UI (`layouts/AppShell.tsx`, `visuals/ProductionVisuals.tsx`, `visuals/AgritourismVisuals.tsx`, `visuals/LotDagGraph.tsx`, `visuals/PropertyContainer3D.tsx`, `db/sqliteAdapter.ts`). |
| `frontend/android/` | Capacitor Android Gradle project configured for unrestricted `sensor` rotation, zero-reload `configChanges`, `shortEdges` notch cutout, native SQLite, and LAN-scoped `network_security_config.xml`. |
| `.farm-os/` | Standing SOP rules (`CLAUDE.md`), dated vault memory (`MEMORY.md`, `memory/`), and 6 `agentskills.io` `SKILL.md` modules. |
| `edge/pocketbase/` | Atomic stock/tour reservation schema and JS hook (`UPDATE csa_stock ... WHERE qty_available >= :qty`) + 15-minute expiry sweep. |
| `edge/google-sites/SHELL_GUIDE.md` | Static marketing & visitor shell setup guide (zero stock-raced forms). |
| `config/` | `llm_router.yaml.example` and `mcp_sidecars.json` templates (zero hardcoded secrets). |
| `gis/` | Master OGC GeoPackage (`property.gpkg`), offline basemap style (`basemaps/style.json`), and synthesized 3D models (`models/*.glb`, `.step`, `.png`). |
| `scripts/` | `open_webview.ps1` (desktop WebView launcher), `verify_apk.ps1`, and `verify_apk.sh`. |

---

## 2. Installation & Quick Start

### Prerequisites
- **Python 3.11 or 3.12** (or `uv`)
- **Node.js 20+** and `npm`
- **Optional (only for compiling Android APKs):** JDK 17 + Android SDK 34 (`platforms;android-34`, `build-tools;34.0.0`)
- **Optional external sidecars (never required to run core):** `llama-server` / Ollama, `sculta` / `sculta-mcp`, `ogr2ogr` (GDAL), `IfcConvert`, `blender`, PocketBase, InfluxDB/Mycodo

### 2.1 Clone & Bootstrap Backend
```bash
git clone https://github.com/aadupale-cpu/agri-os-alpha.git
cd agri-os-alpha

# Option A: Using uv (recommended, fastest)
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -e "backend[dev]"   # Windows
# uv pip install --python .venv/bin/python -e "backend[dev]"        # macOS/Linux

# Option B: Standard python venv
python -m venv .venv
.venv/bin/pip install -e "backend[dev]"
```

### 2.2 Bootstrap Frontend
```bash
npm --prefix frontend install
```

### 2.3 Run the Live Hub + Desktop WebView
Start the FastAPI local hub in Terminal 1:
```bash
# Windows
.venv\Scripts\uvicorn.exe app.main:app --app-dir backend --host 127.0.0.1 --port 8000

# macOS / Linux
.venv/bin/uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Start the Vite WebView UI (auto-proxied to `/api` on port `8000`) in Terminal 2:
```bash
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173/` in any browser, or on Windows launch it as a frameless desktop WebView app:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\open_webview.ps1
```

### 2.4 Install the Android APK (Zero Build Needed)
Download `agri-os-alpha-debug.apk` directly from the [GitHub Releases](https://github.com/aadupale-cpu/agri-os-alpha/releases) page and install it on any Android 5.1+ (API 22+) phone or tablet. It works **100% offline in the field** with zero internet connectivity.

To build the APK from source:
```bash
npm --prefix frontend run build
npx --prefix frontend cap sync android
cd frontend/android
./gradlew assembleDebug
# Output: frontend/android/app/build/outputs/apk/debug/agri-os-alpha-debug.apk
```

---

## 3. How to Use Every Feature

### 3.1 Dual Operating Modes (`Production` ↔ `Agritourism`)
Use the **Production / Agritourism** toggle in the top header at any time. Both modes read and write the **exact same SQLite + GeoPackage ledger** without reloading the page or clearing unsaved form entries:

- **Production Mode (`Ops` tab):**
  - **Food Crops Gantt:** Visualizes bed successions, intercrop/companion flags, and active **PHI/REI spray lockouts** (harvesting before `phi_until` fails closed).
  - **Ornamentals Heatmap & Reconciliation:** Displays weekly peak bench occupancy (including potting-on overlap weeks) and cut-flower fulfilled / surplus / shortfall buy-in counts.
  - **Bast Fiber Pipeline:** Tracks the 5-stage state machine (`HARVESTED_STALK -> RETTING -> BALED_STORAGE -> DECORTICATED -> GRADED_SALEABLE`), moisture gauge (12–14% safe baling, 14–16% optimal decortication), and 1-to-N co-product mass balance (`bast_fiber + tow + hurd + dust_loss` within 2%).
  - **Livestock ADG, Vet Withdrawals & Mushroom BE%:** Tracks Average Daily Gain (`(w2 - w1) / days`), active veterinary withdrawal locks (hard-blocking meat/milk/egg sales until strictly after `withdrawal_end_date`), and multi-flush Biological Efficiency (`BE% = (fresh_kg / dry_substrate_kg) * 100`).
- **Agritourism Mode (`Ops` tab):**
  - **Tour & U-Pick Capacity:** Shows booked vs. open time-slot inventory backed by atomic holds.
  - **ADA Trail Elevation & Grade Profile:** Verifies visitor path slopes stay `<= 8%`.
  - **Biosecurity & REI Guest-Exclusion Alerts:** Automatically flags recently sprayed beds and `biosecurity_restricted` zones (e.g., sterile mushroom cleanrooms, quarantine pens) so visitors and guest structures stay clear.

### 3.2 Interactive M:N Lineage DAG (`DAG` tab)
Displays the `lot_edges` transformation graph (e.g., `1 Liquid Culture -> N Grain Spawn Jars -> M Fruiting Blocks`, or `3 Coop Egg Lots -> 1 FSMA 204 TLC Lot`):
- Automatically switches flow direction between **Top-to-Bottom (`TB`)** in portrait and **Left-to-Right (`LR`)** in landscape.
- Tap any node to inspect its TLC/WOLS ID, stage, remaining quantity, and health status (`clean`, `suspect`, `contaminated`).

### 3.3 Whole-Property 3D Container & Single-Prompt CAD (`3D` tab)
1. Choose **Production** or **Agritourism** mode in the top bar.
2. Enter a single natural-language prompt (or click **Load production/agritourism preset**), e.g.:
   - *Production:* `"Place a 12m x 6m gothic-arch greenhouse with 3m eaves on Zone B south slope, oriented E-W, with rainwater catchment gutters and 4 nursery benches."`
   - *Agritourism:* `"Place an 8m x 6m open timber tasting pavilion with wraparound shade deck overlooking the east pond, ADA access path from the parking lot, seating 32 guests."`
3. Click **Synthesize**. The backend validates parcel setbacks, DEM slope, ADA `<= 8%` path grade, and 30m REI/biosecurity exclusion buffers, synthesizes a watertight `.glb` + `.step` + 4-view `.png`, computes deterministic mode-aware stats (`rainwater_L_yr = roof_catchment_m2 * annual_rainfall_mm * 0.85`, bench/guest capacity, BOM), and pauses at a **HITL Approval Card**.
4. Click **Approve Placement** to persist the structure into SQLite (`assets` + `structure_designs`) and `gis/property.gpkg`, or **Reject** to discard without mutating the ledger.

### 3.4 CSA & Visitor Commerce (`CSA` tab)
- Displays live fulfillment pack-rate progress, mode-filtered inventory (`csa_share`/`addon` in Production, `tour_slot`/`upick_slot` in Agritourism), and the **Unified Single-Sheet Pack List** consolidating each member's base share, add-ons, and swaps onto one row.
- API endpoint `POST /api/csa/reserve` enforces atomic SQLite decrement (`WHERE id = ? AND qty_available >= ?`) and returns HTTP `409 INSUFFICIENT_STOCK` instead of overselling.

### 3.5 Agent OS Console, Backups & GIS / Label Exports (`Agent` tab & API)
- View all indexed `.farm-os/skills/` metadata and approve/reject queued HITL writes.
- Use **Backup `.sqlite`** and **Export `.gpkg`** in the field strip for one-tap offline backups.
- Export Google Maps / Google Earth KML or GeoJSON directly from the API:
  - Staff full-operations KML: `GET /api/gis/export?fmt=kml&mode=production`
  - Visitor-safe Agritourism KML (auto-strips `staff_only` & `biosecurity_restricted` zones): `GET /api/gis/export?fmt=kml&mode=agritourism`
  - WOLS 1.5 + Zebra ZPL thermal-transfer PP/PET label: `POST /api/sidecars/zpl`

### 3.6 Seamless Orientation & Outdoor Themes
- Rotate your phone/tablet (or resize the desktop WebView window) freely between portrait and landscape: ECharts (`ResizeObserver`), Cytoscape DAG (`TB` ↔ `LR`), and Three.js/MapLibre 3D reflow cleanly without reloading or dropping state.
- Toggle **Daylight** (high-contrast outdoor) vs. **AMOLED Dark** (`#000000` true black) in the top bar.

---

## 4. How to Customize for Your Own Operation

### 4.1 Replace the Demo Farm with Your Own Property & Data
1. **Database & Seed Data:** Edit `backend/app/db/seed.py` (or start with an empty DB by removing the `seed_demo_farm(...)` call in `backend/app/main.py` and inserting your own records via SQL or API).
2. **Import Your Real Farm Map (QGIS / ArcGIS / Google Earth):**
   - Open `gis/property.gpkg` directly in **QGIS** or **ArcGIS Pro**—all 10 layers (`parcels`, `zones`, `beds`, `paddocks`, `waterlines`, `structures`, `trails`, `viewpoints`, `biosecurity_buffers`, `contours`) are standard OGC GeoPackage v1.4.0 tables.
   - Or import an existing KML/KMZ from Google Earth / Google My Maps or GeoJSON survey:
     ```python
     from app.sidecars.gis_bridge import import_kml, import_geojson
     import_kml("gis/property.gpkg", "my_farm.kmz")
     import_geojson("gis/property.gpkg", "my_beds.geojson", default_layer="beds")
     ```
3. **Add Offline Satellite / Contour Basemaps (PMTiles):**
   - Export orthophotos or contours from QGIS using the **MapSplat** plugin (or `tippecanoe` / `pmtiles`) into `gis/basemaps/property.pmtiles` and copy to `frontend/public/basemaps/`.
   - Update `frontend/public/basemaps/style.json` to reference your local PMTiles archive so the Android APK loads high-res terrain completely offline.

### 4.2 Configure Local & Cloud-Burst LLM Providers
1. Copy templates (never commit `.env` or `config/llm_router.yaml`):
   ```bash
   cp .env.example .env
   cp config/llm_router.yaml.example config/llm_router.yaml
   ```
2. **Strict Offline Mode (Default — `offline_private`):**
   - Run `llama-server -m your-model.gguf --port 8080` (or Ollama on `:11434`).
   - Update `providers.local_llama.model` in `config/llm_router.yaml` to match your GGUF alias. Zero external requests are made.
3. **Opt-In Cloud-Burst Mode (`cloud_burst`):**
   - Set `AGRI_OS_LLM_PROFILE=cloud_burst` and populate whichever keys you want in `.env` (`GROQ_API_KEY`, `GEMINI_API_KEY`, `NVIDIA_API_KEY`, `OPENROUTER_API_KEY`).
   - Any provider missing a key, returning HTTP 429/503, or timing out (>15s) automatically cools down and falls back to the next provider -> guaranteed `local_llama` fallback.
   - For multi-GPU / >=24 GB VRAM hosts, raise `concurrency.max_local_streams` from `1` to `2`.

### 4.3 Add Custom Farm SOPs, Vault Memory & Agent Skills
1. **Standing Farm Rules:** Edit `.farm-os/CLAUDE.md` with your farm's organic certification rules, biosecurity buffer distances, or local zoning setbacks.
2. **Dated Decisions (Recency Gate):** Drop dated Markdown files in `.farm-os/memory/{feedback,reference,project,status}/YYYY-MM-DD-topic.md`. When decisions conflict, `SkillLoader.resolve_memory_entries()` automatically prioritizes the newest ISO-dated entry.
3. **Add a New Skill:** Create `.farm-os/skills/<your-skill-name>/SKILL.md` with valid `agentskills.io` frontmatter (`name` matching folder name `^[a-z0-9]+(-[a-z0-9]+)*$`, `description` 1–1024 chars, body `<5,000` tokens):
   ```markdown
   ---
   name: orchard-pruning
   description: Track fruit tree winter pruning schedules, rootstock vigor, and fire-blight tool sanitation logs.
   ---

   # Orchard Pruning Skill
   1. Inspect chill-hour totals before recommending bud-break sprays.
   2. Require HITL approval before logging copper/lime-sulfur applications.
   ```
4. **Add a Custom MCP Tool:** Register a new `MCPToolSpec` inside `backend/app/agent_os/mcp_server.py`. Keep `input_schema` flat (`additionalProperties: false`, no `$ref`, no `anyOf`/`oneOf`) and set `mutating=True` for any write action so LangGraph automatically enforces a HITL `interrupt()` before execution.

### 4.4 Plug In External Hardware & CAD Sidecars
- **Sculta / PestModels / Meistertracker:** Edit `config/mcp_sidecars.json` to enable local sidecars (`"enabled": true`) and point to your local binary or `127.0.0.1` port.
- **Mycodo / InfluxDB Climate Rollup:** Schedule a cron/systemd job calling `write_climate_rollup_log()` in `backend/app/sidecars/mycodo_rollup.py` hourly with your chamber's `ClimateThresholds(temp_min_c, temp_max_c, rh_min_pct, rh_max_pct, co2_max_ppm)`.
- **Zebra Thermal-Transfer Printer:** Pipe the `^XA...^XZ` output of `POST /api/sidecars/zpl` directly to your networked Zebra printer (`nc <printer-ip> 9100`) loaded with synthetic PP/PET labels and resin/wax-resin ribbon.
- **Regional Rainfall, Setbacks & BOM Pricing:** Adjust defaults (`annual_rainfall_mm`, `min_setback_m`, `min_buffer_m`, and BOM formulas) in `backend/app/modules/structures.py`.

### 4.5 Customize PocketBase Checkout & Google Sites Storefront
1. Copy `edge/pocketbase/pb_migrations/` and `edge/pocketbase/pb_hooks/` into your PocketBase instance directory and run `pocketbase serve`.
2. Configure `POCKETBASE_URL` and `POCKETBASE_API_TOKEN` in `.env` so `PocketBaseSyncWorker` pushes local availability and pulls confirmed orders idempotently.
3. Follow `edge/google-sites/SHELL_GUIDE.md` to embed your visitor-safe Agritourism KML map, Google Calendar schedule, and direct button/QR links to PocketBase checkout.

### 4.6 White-Label Branding & Signed Release Android APK
1. **App ID & Name:** Update `appId` and `appName` in `frontend/capacitor.config.ts` and `applicationId` / `namespace` in `frontend/android/app/build.gradle`.
2. **Colors & Typography:** Edit CSS custom properties (`--accent-prod`, `--accent-agri`, `--bg`, `--surface`) at the top of `frontend/src/styles.css`.
3. **App Icons:** Replace the launcher PNGs under `frontend/android/app/src/main/res/mipmap-*/`.
4. **LAN Hub Subnets:** If your farm router uses a custom local subnet or hostname, add it to `frontend/android/app/src/main/res/xml/network_security_config.xml` (keeping `<base-config cleartextTrafficPermitted="false">` so public traffic stays HTTPS-only).
5. **Build a Signed Release APK (Zero Hardcoded Passwords):**
   ```bash
   # Generate a release keystore once (store securely outside git!)
   keytool -genkey -v -keystore ~/agri-release.jks -keyalg RSA -keysize 2048 -validity 10000 -alias agrios

   # Export env vars and compile release APK
   export ANDROID_KEYSTORE_PATH=~/agri-release.jks
   export ANDROID_KEYSTORE_PASS="your-store-pass"
   export ANDROID_KEY_ALIAS="agrios"
   export ANDROID_KEY_PASS="your-key-pass"

   npm --prefix frontend run build
   npx --prefix frontend cap sync android
   cd frontend/android && ./gradlew assembleRelease
   # Output: frontend/android/app/build/outputs/apk/release/agri-os-alpha.apk
   ```

---

## 5. Verification & Troubleshooting

### Full Test & Audit Suite
```bash
# Backend unit, integration, concurrency, CAD/GIS, and Agent OS tests
.venv/Scripts/pytest.exe backend/tests -v

# Backend linter
.venv/Scripts/ruff.exe check backend

# Frontend TypeScript check, Vitest unit tests, and offline production build
npm --prefix frontend run lint
npm --prefix frontend run test
npm --prefix frontend run build

# Playwright orientation-flip & 3D container E2E test (390x844 <-> 844x390 <-> 1280x800)
npm --prefix frontend run test:e2e

# Verify built Android APK assets, manifest orientation flags, and signature
powershell -ExecutionPolicy Bypass -File scripts/verify_apk.ps1   # Windows
./scripts/verify_apk.sh                                           # macOS / Linux
```

### Common Issues & Fixes
- **Playwright port conflict:** `frontend/playwright.config.ts` uses port `4179` (`vite preview`). If occupied, change `port` in `playwright.config.ts`.
- **Android Gradle SDK not found:** Create `frontend/android/local.properties` containing `sdk.dir=/path/to/Android/Sdk` (or set `ANDROID_HOME`).
- **Phone cannot reach farm hub on Wi-Fi:** Ensure the farm PC runs Uvicorn with `--host 0.0.0.0 --port 8000`, allow port `8000` in your local firewall, and verify your LAN domain/IP is listed in `network_security_config.xml`.
- **Offline fallback behavior:** If the FastAPI hub is offline or unreachable, the WebView and Android APK automatically operate against on-device SQLite / offline state without crashing.
