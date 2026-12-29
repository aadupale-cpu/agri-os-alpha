# Phased Alpha Build Missions (M0–M7)

Execute missions in dependency order using Antigravity CLI (`agy`). Every mission references [SPEC.md](./SPEC.md) as the single source of truth and ends with deterministic verification commands suitable for `/goal` or headless `agy -p`. The final deliverable is an offline-capable Android APK (`agri-os-alpha.apk`) supporting Dual Operating Modes (`Production` ↔ `Agritourism`), HTML/SVG/Canvas visuals, an interactive whole-property 3D CAD/GIS planning container, and seamless horizontal (landscape) and vertical (portrait) viewing.

---

## Mission M0 — Repository Scaffold & Tooling Bootstrap

- **Phase:** Phase 0 (Foundation)
- **Depends On:** None
- **Parallelizable:** No (must complete first)
- **Deliverables:**
  - Monorepo folder tree matching `INDEX.md` (including `gis/basemaps/`, `gis/models/`, and `.farm-os/skills/structure-planner/`)
  - `backend/pyproject.toml` (FastAPI, Pydantic v2, SQLite stdlib/aiosqlite, LangGraph, PydanticAI, LiteLLM, httpx, `build123d`, pytest)
  - `frontend/package.json` (Vite, React, TypeScript, `echarts`, `cytoscape`, `maplibre-gl`, `@makina-corpus/maplibre-offline-pmtiles`, `three`, `@capacitor/core`, `@capacitor/android`, `@capacitor-community/sqlite`, Vitest, Playwright)
  - `frontend/capacitor.config.ts` configured for bundled offline HTML assets (`webDir: "dist"`)
  - `.farm-os/CLAUDE.md`, `.farm-os/MEMORY.md`, and starter directories under `.farm-os/skills/`
  - `config/llm_router.yaml.example`, `config/mcp_sidecars.json.example`, and `.env.example` (zero hardcoded keys)
  - `Makefile` with targets `test-backend`, `test-frontend`, `lint`, `build-apk`, and `smoke`
- **Verification Gate:**
  - `pytest backend/tests/test_smoke.py` exits `0`
  - `npm --prefix frontend run build` exits `0`
  - `git status` confirms no plaintext API keys exist in tracked files

---

## Mission M1 — Unified SQLite Core, `lot_edges` M:N DAG & Domain Services

- **Phase:** Phase 1 (Core Data Engine)
- **Depends On:** M0
- **Parallelizable:** No (shared schema contract for M2–M7)
- **Deliverables:**
  - `backend/app/db/schema.sql` implementing the full DDL in `SPEC.md` Section 2 (WAL mode, `PRAGMA foreign_keys = ON`, `assets` with `trail`/`viewpoint`/`hospitality` types and `guest_access` flag, `logs`, `quantities`, `lots`, `lot_edges`, `crop_plans`, `nursery_benches`, `fiber_lots`, `livestock_treatments`, `mycology_specimens`, `structure_designs` with `focus_mode in ('production','agritourism','hybrid')`, `csa_inventory`)
  - `backend/app/db/dag.py` with cycle detection, upstream root-cause traversal, downstream recall traversal, and mass-balance verification
  - Domain service modules in `backend/app/modules/`:
    - `crops.py`: bed-occupancy overlap detector, rotation family check, REI/PHI interval validator (also feeding Agritourism guest-exclusion buffers)
    - `nursery.py`: bench/tray peak-overlap occupancy calculator + cut-flower weekly bloom-to-sales reconciliation
    - `fiber.py`: 5-stage bast-fiber state machine enforcing 12–14% baling moisture and 14–16% decortication moisture warnings + 1-to-N co-product mass balance (bast fiber + tow + hurd + dust)
    - `livestock.py`: Group movement logging, weight-to-ADG calculator, and hard sale/slaughter block when `current_date < withdrawal_end_date`
    - `mycology.py`: WOLS 1.5 JSON payload validator, `BE% = (fresh_harvest_kg / dry_substrate_kg) * 100`, multi-flush yield tracker, and contamination upstream-parent flagger
  - `backend/tests/test_dag_and_domains.py` covering all invariants above
- **Verification Gate:**
  - `pytest backend/tests/test_dag_and_domains.py -v` exits `0` with all 5 cross-domain integration scenarios passing:
    1. 1 LC -> 12 grain jars -> 40 blocks split + contamination root-cause query
    2. 3-coop egg merge into 1 FSMA TLC lot
    3. Livestock withdrawal lock rejecting sale before `withdrawal_end_date`
    4. Fiber decortication 1-to-N mass balance
    5. Ornamental bench peak overlap
  - `sqlite3 :memory: < backend/app/db/schema.sql` exits `0` with zero syntax or FK errors

---

## Mission M2 — Multi-Provider LLM Router & Offline Founder OS Agent Brain

- **Phase:** Phase 2 (Local Agent OS)
- **Depends On:** M1
- **Parallelizable:** Yes (run in parallel with M3 and M4)
- **Deliverables:**
  - `backend/app/agent_os/router.py` + `config/llm_router.yaml`: unified OpenAI-compatible Chat Completions client + LiteLLM Router (with optional `free-llm-proxy-router` passthrough) supporting all 5 providers in `SPEC.md` Section 4:
    1. Local `llama-server` (`http://localhost:8080/v1`) / Ollama (`http://localhost:11434/v1`)
    2. NVIDIA NIM (`https://integrate.api.nvidia.com/v1`)
    3. Groq (`https://api.groq.com/openai/v1`)
    4. Google Gemini (`https://generativelanguage.googleapis.com/v1beta/openai/`)
    5. OpenRouter (`https://openrouter.ai/api/v1`)
  - Request sanitizer stripping provider-unsafe OpenAI parameters (`logprobs`, `logit_bias`, `top_logprobs`, `messages[].name`, `n != 1`) before Groq dispatch, enforcing org-prefixed slugs on OpenRouter, and ignoring SSE comment payloads
  - Two routing profiles: `offline_private` (local only) and `cloud_burst` (ordered cloud failover -> guaranteed local `llama-server` fallback on HTTP 429/503/network timeout)
  - `backend/app/agent_os/skill_loader.py`: `agentskills.io` `SKILL.md` parser with startup metadata-only index (~100 tokens/skill) and lazy body loading (<5,000 tokens)
  - Six starter `.farm-os/skills/*/SKILL.md` files (`crop-planner`, `mushroom-lab`, `livestock-vet`, `fiber-lot-qc`, `csa-packer`, `structure-planner` aware of `production` vs. `agritourism` mode)
  - `backend/app/agent_os/mcp_server.py`: local MCP server exposing read-only vs. mutating farm tools with dynamic routing capped at 3–5 tools/turn and flat `additionalProperties: false` JSON schemas
  - `backend/app/agent_os/graph.py`: LangGraph `StateGraph` with SQLite checkpointer, `interrupt()` HITL approval gate for every mutating tool, concurrency semaphore (`MAX_LOCAL_STREAMS = 1` default, `2` max), and hard loop budgets (`MaxSteps`, `MaxTotalTokens`, `MaxRepeats`, `RunTimeout`)
- **Verification Gate:**
  - `pytest backend/tests/test_agent_os.py -v` exits `0` (including mocked 429/offline failover to local `llama-server`, Groq parameter stripping, OpenRouter SSE comment handling, HITL `interrupt()` blocking writes, and `MaxRepeats` termination)
  - All 6 `.farm-os/skills/*/SKILL.md` files pass frontmatter validation (`name` regex, `description` length 1–1024)

---

## Mission M3 — Offline HTML/SVG/Canvas Visuals, Dual Modes & Seamless Portrait/Landscape UI

- **Phase:** Phase 2 (HTML Visuals & Adaptive UI)
- **Depends On:** M1
- **Parallelizable:** Yes (run in parallel with M2 and M4)
- **Deliverables:**
  - FastAPI REST + SSE endpoints (`backend/app/main.py`) serving farm modules, DAG lineage graph JSON, chart series payloads, active mode presets (`production | agritourism`), and Agent OS chat/HITL approval events
  - Top-Level Mode Switch (`Production` ↔ `Agritourism`): instant, non-destructive toggle over the same database without reloading or losing unsaved state:
    - **Production mode**: Bed Gantt, Nursery Bench Heatmap, Fiber Mass Balance & Moisture Gauge, Livestock ADG & Vet Withdrawal Bars, Mushroom Lineage DAG & BE% Curve
    - **Agritourism mode**: Guest Tour/Booking Capacity Chart, U-Pick & Farm-Stand Availability, Trail Grade & Accessibility Profile, and Active Biosecurity/REI Guest-Exclusion Alerts
  - Offline-bundled HTML/SVG/Canvas visual components (`frontend/src/visuals/`, zero CDN dependencies, Apache ECharts + Cytoscape.js + inline SVG)
  - Seamless Vertical ↔ Horizontal Layout (`frontend/src/layouts/`):
    - Portrait (`orientation: portrait` / narrow): single-column stack, bottom navigation bar, top-to-bottom (`TB`) DAG flow, touch-scrollable compact charts
    - Landscape (`orientation: landscape` / tablet): persistent left navigation rail, split master-detail pane (list/controls left, full-bleed HTML graph/visual right), left-to-right (`LR`) DAG flow, expanded Gantt window
    - `ResizeObserver` + `orientationchange` hook calling `chart.resize()` and DAG `fit()` without unmounting React state, losing form inputs, or dropping SSE connections
    - `viewport-fit=cover` + `env(safe-area-inset-*)` notch/camera-cutout padding and high-contrast Daylight / true `#000000` AMOLED Dark theme switch
- **Verification Gate:**
  - `npm --prefix frontend run test` and `npm --prefix frontend run build` exit `0`
  - Bundle audit confirms zero external `http://` or `https://` `<script>`, `<link>`, or font URLs in `frontend/dist/`
  - Playwright orientation-flip suite passes across `390x844` ↔ `844x390` ↔ `1280x800` in both `Production` and `Agritourism` modes with zero horizontal overflow and zero state loss

---

## Mission M4 — OT Climate, Thermal QR Label & External MCP Sidecars

- **Phase:** Phase 3 (Hardware & Lab Bridges)
- **Depends On:** M1
- **Parallelizable:** Yes (run in parallel with M2 and M3)
- **Deliverables:**
  - `backend/app/sidecars/mycodo_rollup.py`: scheduled InfluxDB reader pulling only downsampled batch-window aggregates (min/avg/max Temp, RH, CO2, FAE cycles) and threshold-breach alerts into `logs`—never raw per-second telemetry
  - `backend/app/sidecars/zpl_wols.py`: generator producing **WeMush WOLS 1.5** compliant JSON QR payloads + Zebra ZPL thermal-transfer print templates (configured for synthetic PP/PET labels + resin ribbon settings)
  - `config/mcp_sidecars.json`: optional local MCP client config for plugging in `agstack/opensource-pestmodels`, `meisterpilze/meistertracker`, and `wrong-nebula/sculta` (`sculta-mcp`) as isolated sidecars
- **Verification Gate:**
  - `pytest backend/tests/test_sidecars.py -v` exits `0`
  - Generated WOLS 1.5 QR payload validates against required schema fields (`specimen_id`, `stage`, `parents`, `substrate_recipe`, `clonalGeneration`) and emits valid `^XA...^XZ` ZPL

---

## Mission M5 — PocketBase Atomic CSA & Visitor Checkout Edge + Google Sites Shell Kit

- **Phase:** Phase 4 (Direct-to-Consumer & Visitor Commerce)
- **Depends On:** M1, M3
- **Parallelizable:** Yes (run in parallel with M6)
- **Deliverables:**
  - `edge/pocketbase/`: PocketBase schema & JS/Go hook implementing atomic stock/slot decrement (`UPDATE csa_stock SET qty = qty - $1 WHERE id = $2 AND qty >= $1`) for both **Production** CSA shares/add-ons and **Agritourism** tour/u-pick time-slot tickets, pre-payment reservation holds with expiry sweep, and hard member change cutoffs
  - `backend/app/sidecars/pocketbase_sync.py`: idempotent offline-to-edge sync pushing local harvest & tour slot availability and pulling confirmed orders back into SQLite when online
  - `backend/app/modules/csa.py`: unified single-sheet pack list & visitor check-in manifest generator consolidating base shares, add-ons, swaps, and depot staging into one printable HTML/PDF/CSV per fulfillment cycle
  - `edge/google-sites/SHELL_GUIDE.md`: static Google Sites setup guide (farm story, pickup & visitor parking map exported from `property.gpkg`, Google Calendar schedule, direct QR/link handoff to PocketBase checkout—zero embedded Stripe Payment Links or stock-raced Forms)
- **Verification Gate:**
  - `pytest backend/tests/test_csa_concurrency.py -v` exits `0` with 50 concurrent reservation requests against 10 units yielding exactly 10 confirmed holds and 40 clean rejections
  - Unified pack list test verifies base share + add-on eggs + swap item render on one consolidated manifest row per member

---

## Mission M6 — Headless CAD/Blender, GIS/GMaps Bridge & Dual-Mode Whole-Property 3D Container

- **Phase:** Phase 4 (Spatial Property & Structure Planning)
- **Depends On:** M1, M2, M3
- **Parallelizable:** Yes (run in parallel with M5)
- **Deliverables:**
  - `backend/app/sidecars/cad_bridge.py`: headless CAD dispatcher routing structure generation across:
    - **Sculta** (`sculta-mcp` / `sculta` CLI, GPL-3.0 sidecar): primary AI-agent parametric B-rep builder generating watertight `.glb`, `.step`, `.stl`, and 4-view `.png` previews in milliseconds with automatic defect/volume inspection
    - **build123d** (Apache-2.0 Python core): permissive engineering CAD-as-code generator for exact STEP framing/truss assemblies and cut-lists
    - Optional **Bonsai / IfcOpenShell** (`IfcConvert`, LGPL-3.0) & **Blender headless CLI** (`blender --background --python`): isolated sidecar hooks for IFC4 BIM export, `.blend`/`.fbx` round-tripping, and photorealistic solar/terrain renders
  - `backend/app/sidecars/gis_bridge.py`: **GDAL/`ogr2ogr`** spatial bridge maintaining `gis/property.gpkg` (OGC GeoPackage readable natively by **QGIS** and **ArcGIS Pro**) with one-click import/export for **Google Maps / Google Earth KML/KMZ** (supporting separate Production ops export and Agritourism visitor-map export), **GeoJSON**, **Shapefile** (`.shp` zip), and **GeoTIFF DEM** elevation rasters (plus MapSplat PMTiles export guide)
  - `backend/app/modules/structures.py`: single-prompt structure orchestrator taking one natural-language prompt + active `focus_mode` (`production | agritourism | hybrid`) -> resolving parcel bounds, DEM slope, setbacks, and active REI/biosecurity exclusion zones -> generating CAD script -> running watertight & bounding checks -> computing deterministic **Mode-Aware Structure Stats** (Production: footprint, volume, roof rainwater L/yr, bench/rack/head capacity, material BOM; Agritourism: guest seating/lodging capacity, ADA circulation & path grade <= 8%, shaded area, parking ratio, biosecurity buffer clearance, hospitality BOM) -> emitting a HITL `interrupt()` approval payload before saving to `structure_designs` and updating `property.gpkg`
  - `frontend/src/visuals/PropertyContainer3D.tsx`: offline-capable **MapLibre GL JS + `@makina-corpus/maplibre-offline-pmtiles` + Three.js** whole-property 3D container displaying DEM terrain, parcels, beds, trails, biosecurity buffers, and placed `.glb` structures alongside the single-prompt generator bar and live mode-aware stats drawer (seamless portrait bottom-sheet ↔ landscape split-pane)
- **Verification Gate:**
  - `pytest backend/tests/test_cad_gis_structures.py -v` exits `0`, verifying:
    - Single coherent prompt in `production` mode produces validated greenhouse/barn stats (footprint, volume, rainwater L/yr, bench capacity, BOM) and `.glb`/`.step` artifacts
    - Single coherent prompt in `agritourism` mode produces validated pavilion/cabin stats (guest capacity, ADA grade check, shaded area, REI/biosecurity buffer clearance, BOM) and blocks placement inside an active REI or quarantine zone
    - `property.gpkg` exports cleanly to `.kml` (Google Maps/Earth) and `.geojson` and re-imports with zero coordinate drift
  - Playwright test confirms `PropertyContainer3D` renders the whole property + placed `.glb` structure and mode-switched stats drawer cleanly in both `390x844` (portrait) and `844x390` (landscape)

---

## Mission M7 — Seamless Portrait/Landscape Android APK Packaging & Verification

- **Phase:** Phase 5 (Android Release Artifact)
- **Depends On:** M3, M5, M6
- **Parallelizable:** No (final packaged APK output)
- **Deliverables:**
  - `frontend/android/` Capacitor Android project synced with `frontend/dist/` (`npx cap add android && npx cap sync android`), bundling offline ECharts, Cytoscape.js, MapLibre GL JS, Three.js, local PMTiles basemaps, and `.glb` property models inside APK assets
  - `AndroidManifest.xml` configured per `SPEC.md` Section 8:
    - `android:screenOrientation="sensor"` (unrestricted portrait + landscape + reverse landscape)
    - `android:configChanges="orientation|keyboardHidden|keyboard|screenSize|smallestScreenSize|locale|layoutDirection|fontScale|screenLayout|density|uiMode"` on `MainActivity`
    - `android:windowLayoutInDisplayCutoutMode="shortEdges"` + edge-to-edge safe-area support
    - `android:usesCleartextTraffic="true"` scoped via `network_security_config.xml` strictly to local LAN subnets (`localhost`, `127.0.0.1`, `192.168.x.x`, `10.x.x.x`) while keeping public traffic HTTPS-only
  - Native offline SQLite bridge (`@capacitor-community/sqlite`) initialized with `backend/app/db/schema.sql` + one-tap `.sqlite` and `.gpkg` backup export to Android Documents/Downloads
  - Local Gradle build script & `Makefile` target `build-apk` compiling both debug and release-signed APKs:
    - `frontend/android/app/build/outputs/apk/debug/agri-os-alpha-debug.apk`
    - `frontend/android/app/build/outputs/apk/release/agri-os-alpha.apk` (signed via env-supplied keystore, zero hardcoded passwords)
  - `scripts/verify_apk.sh`: inspects the built APK with `aapt2 dump badging` / `apksigner verify` to confirm manifest orientation flags, bundled offline HTML/3D assets (`assets/public/`), and valid APK signature
- **Verification Gate:**
  - `make build-apk` exits `0` and produces `frontend/android/app/build/outputs/apk/debug/agri-os-alpha-debug.apk` (and `release/agri-os-alpha.apk` when keystore env vars are set)
  - `scripts/verify_apk.sh` exits `0`, confirming:
    - `assets/public/index.html` and offline ECharts, Cytoscape, MapLibre, and Three.js bundles are packaged inside the APK
    - `MainActivity` declares unrestricted orientation + `configChanges` covering `orientation|screenSize|screenLayout|smallestScreenSize`
    - `apksigner verify` passes cleanly
