# Authoritative Technical Specification (`SPEC.md`)

This specification is the authoritative engineering contract for `agy` CLI missions **M0** through **M7**. Do not deviate from these schemas, dual-mode rules, routing rules, HTML visual standards, CAD/GIS/3D container contracts, APK orientation requirements, or safety invariants without updating this document first.

---

## 1. System Principles, Dual Operating Modes & License Boundaries

1. **Offline-first authority**: Local SQLite is the authoritative operational ledger (on-device via `@capacitor-community/sqlite` inside the Android APK and on the farm hub PC/Pi). Every daily farm workflow (field logs, vet withdrawals, mushroom transfers, fiber grading, HTML charts/graphs, 3D property planning, local LLM queries) must function with zero internet connectivity.
2. **Two Focal Operating Modes (`Production` ↔ `Agritourism`)**: The entire application—HTML dashboards, 3D property container, CAD structure stats, GIS exports, and Agent OS framing—operates in two instant-switch focal modes backed by the exact same SQLite + `property.gpkg` ledger:
   - **`production` Mode (Yield, Throughput & Compliance)**: Focuses on crop bed successions, nursery bench density, bast-fiber moisture & mass balance, livestock ADG & vet withdrawal locks, mushroom BE% & contamination root-cause tracing, rainwater harvesting, and CSA harvest fulfillment.
   - **`agritourism` Mode (Guest Experience, Safety & Hospitality)**: Focuses on guest trails, scenic viewpoints, parking, farm-to-table pavilions, glamping/lodging structures, u-pick & tour time-slot bookings, ADA path grades (`<= 8%`), sightlines, and **automatic biosecurity / REI exclusion buffers** keeping guests clear of active pesticide spray zones, quarantine livestock pens, and sterile mushroom cleanrooms.
3. **Permissive core, isolated sidecars**: All code inside `backend/` and `frontend/` uses permissive licenses (MIT / Apache-2.0 / BSD-3-Clause). Copyleft tools (`Sculta` GPL-3.0, `Blender` GPL-3.0, `OpenSCAD` GPL-2.0, `Mycodo` GPL-3.0, `Meistertracker` AGPL-3.0+, `OpenFarmPlanner` AGPL-3.0) are never vendored into core; interact with them strictly as external CLI/MCP/InfluxDB sidecars or clean-room schema inspirations.
4. **Fail closed on safety & math**: Missing cost/weight inputs, invalid moisture gates, non-watertight CAD meshes, setback or guest biosecurity/REI buffer violations, or active veterinary withdrawal windows must raise explicit domain errors—never default silently to `0` or allow unguarded sales or placement.

---

## 2. Core SQLite Data Model (`backend/app/db/schema.sql`)

All connections MUST execute:

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;
```

### 2.1 Core Entities (Borrowed from `farmOS` Asset/Log/Quantity + `InvenTree` Part Flags)

```sql
CREATE TABLE assets (
    id TEXT PRIMARY KEY,
    asset_type TEXT NOT NULL CHECK (asset_type IN (
        'site','zone','bed','paddock','bench','structure','animal','group',
        'mother_plant','equipment','trail','viewpoint','parking','hospitality'
    )),
    name TEXT NOT NULL,
    parent_asset_id TEXT REFERENCES assets(id),
    guest_access TEXT NOT NULL DEFAULT 'staff_only' CHECK (guest_access IN (
        'staff_only','guided_tour','public_open','biosecurity_restricted'
    )),
    geojson TEXT,
    metadata_json TEXT DEFAULT '{}',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE logs (
    id TEXT PRIMARY KEY,
    log_type TEXT NOT NULL CHECK (log_type IN (
        'activity','observation','input','harvest','movement','birth','medical','climate_rollup','grading'
    )),
    asset_id TEXT REFERENCES assets(id),
    lot_id TEXT REFERENCES lots(id),
    occurred_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'done' CHECK (status IN ('pending','done','abandoned')),
    rei_until TEXT,
    phi_until TEXT,
    notes TEXT,
    payload_json TEXT DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE quantities (
    id TEXT PRIMARY KEY,
    log_id TEXT NOT NULL REFERENCES logs(id) ON DELETE CASCADE,
    measure TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT NOT NULL,
    label TEXT
);
```

### 2.2 Universal M:N Transformation DAG (`lot_edges`)

Replaces naive single `parent_id` foreign keys across mushrooms, animal products, ornamentals, and bast fiber (aligned with GS1 EPCIS 2.0 `TransformationEvent` and WeMush WOLS 1.5).

```sql
CREATE TABLE lots (
    id TEXT PRIMARY KEY,
    tlc TEXT UNIQUE, -- Traceability Lot Code (FSMA 204 / WOLS specimen ID)
    domain TEXT NOT NULL CHECK (domain IN ('food_crop','ornamental','fiber','livestock_product','mushroom')),
    sku_or_taxon TEXT NOT NULL,
    stage TEXT NOT NULL, -- e.g. INOCULATION, COLONIZATION, RETTING, AGING, SALEABLE
    qty_remaining REAL NOT NULL CHECK (qty_remaining >= 0),
    unit TEXT NOT NULL,
    location_asset_id TEXT REFERENCES assets(id),
    health_status TEXT NOT NULL DEFAULT 'clean' CHECK (health_status IN ('clean','suspect','contaminated','quarantined','discarded')),
    ready_from TEXT,
    saleable_until TEXT,
    metadata_json TEXT DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE lot_edges (
    id TEXT PRIMARY KEY,
    parent_lot_id TEXT NOT NULL REFERENCES lots(id),
    child_lot_id TEXT NOT NULL REFERENCES lots(id),
    qty_used REAL NOT NULL CHECK (qty_used > 0),
    unit TEXT NOT NULL,
    edge_type TEXT NOT NULL CHECK (edge_type IN (
        'inoculate','expand','clone','split','merge','pot_on','rett','decorticate','standardize','disassemble','pack'
    )),
    occurred_at TEXT NOT NULL DEFAULT (datetime('now')),
    CHECK (parent_lot_id != child_lot_id)
);

CREATE INDEX idx_lot_edges_parent ON lot_edges(parent_lot_id);
CREATE INDEX idx_lot_edges_child ON lot_edges(child_lot_id);
```

### 2.3 Specialized Domain Tables

```sql
CREATE TABLE crop_plans (
    id TEXT PRIMARY KEY,
    bed_asset_id TEXT NOT NULL REFERENCES assets(id),
    crop_family TEXT NOT NULL,
    variety TEXT NOT NULL,
    succession_index INTEGER NOT NULL DEFAULT 1,
    sow_date TEXT NOT NULL,
    transplant_date TEXT,
    bed_start_date TEXT NOT NULL,
    bed_end_date TEXT NOT NULL,
    planned_yield_kg REAL,
    CHECK (bed_end_date >= bed_start_date)
);

CREATE TABLE nursery_benches (
    asset_id TEXT PRIMARY KEY REFERENCES assets(id),
    usable_length_cm REAL NOT NULL,
    usable_width_cm REAL NOT NULL
);

CREATE TABLE livestock_treatments (
    id TEXT PRIMARY KEY,
    asset_id TEXT NOT NULL REFERENCES assets(id), -- individual animal or group
    medicine_product TEXT NOT NULL,
    medicine_batch_id TEXT NOT NULL,
    dose TEXT NOT NULL,
    treated_at TEXT NOT NULL,
    withdrawal_days INTEGER NOT NULL CHECK (withdrawal_days >= 0),
    withdrawal_end_date TEXT NOT NULL -- hard block for meat/milk/egg sale
);

CREATE TABLE mycology_specimens (
    lot_id TEXT PRIMARY KEY REFERENCES lots(id),
    clonal_generation INTEGER NOT NULL DEFAULT 0,
    dry_substrate_kg REAL CHECK (dry_substrate_kg > 0),
    field_capacity_pct REAL,
    spawn_ratio_pct REAL,
    wols_json TEXT NOT NULL
);

CREATE TABLE fiber_lots (
    lot_id TEXT PRIMARY KEY REFERENCES lots(id),
    retting_method TEXT CHECK (retting_method IN ('dew','water','enzymatic','chemical','steam','green')),
    moisture_pct REAL,
    shive_impurity_pct REAL,
    fiber_length_mm REAL,
    end_use TEXT CHECK (end_use IN ('textile','nonwoven','paper','building_bedding'))
);

CREATE TABLE structure_designs (
    id TEXT PRIMARY KEY,
    asset_id TEXT NOT NULL REFERENCES assets(id), -- references assets(asset_type IN ('structure','hospitality'))
    focus_mode TEXT NOT NULL CHECK (focus_mode IN ('production','agritourism','hybrid')),
    prompt_text TEXT NOT NULL, -- single coherent user prompt
    cad_engine TEXT NOT NULL CHECK (cad_engine IN ('sculta','build123d','ifcopenshell','blender','openscad')),
    source_script TEXT NOT NULL, -- parametric .pipe / .py script for revision
    glb_path TEXT NOT NULL, -- georeferenced 3D mesh for PropertyContainer3D
    step_path TEXT, -- engineering CAD exchange file
    ifc_path TEXT, -- optional BIM IFC4 file
    preview_png_path TEXT, -- 4-view headless preview
    anchor_lat REAL NOT NULL,
    anchor_lon REAL NOT NULL,
    anchor_elev_m REAL DEFAULT 0.0,
    azimuth_deg REAL NOT NULL DEFAULT 0.0,
    footprint_m2 REAL NOT NULL CHECK (footprint_m2 > 0),
    usable_area_m2 REAL NOT NULL CHECK (usable_area_m2 > 0),
    volume_m3 REAL NOT NULL CHECK (volume_m3 > 0),
    roof_catchment_m2 REAL DEFAULT 0.0,
    guest_capacity INTEGER DEFAULT 0,
    watertight_ok INTEGER NOT NULL DEFAULT 1,
    stats_json TEXT NOT NULL DEFAULT '{}', -- mode-specific BOM, rainwater L/yr, bench/guest capacity, slope/ADA
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
```

*(Note: `csa_inventory` and reservation/order tables are also included in `schema.sql` per Mission M1/M5 to support atomic CSA shares and Agritourism tour/u-pick slots.)*

---

## 3. Domain Invariants & Required Formulas

| Module | Mandatory Rule / Formula |
| :--- | :--- |
| **Food crops** | Reject overlapping `crop_plans` on the same `bed_asset_id` unless explicitly flagged as intercrop/companion; block harvest logs if `occurred_at < phi_until`. |
| **Ornamentals** | Compute weekly peak bench occupancy (`SUM(tray_or_pot_footprint_cm2) <= usable_length_cm * usable_width_cm`), including potting-on overlap weeks; implement `reconcile(cut_stems, promised_stems)` returning shortfall buy-in and surplus pool. |
| **Fiber crops** | Warn/block baling if `moisture_pct > 14.0` (safe storage 12–14%) and flag decortication efficiency if outside 14–16%; enforce mass balance `bast_fiber + tow + hurd + dust_loss ≈ input_bale_weight` within 2% tolerance. |
| **Livestock & Dairy** | Compute `ADG = (weight_2 - weight_1) / days_elapsed`; hard-block any harvest/sale/slaughter lot referencing an `asset_id` with `withdrawal_end_date >= today`; allow variable actual-input milk fat/SNF overrides per cheese vat rather than fixed BOM ratios. |
| **Mushroom Lab** | Compute `BE% = (total_fresh_harvest_kg / dry_substrate_kg) * 100` across Flushes 1–N; when any lot is marked `contaminated`, traverse `lot_edges` upstream to surface sibling child lots sharing the same parent LC or grain spawn. |
| **Structures & GIS** | Reject non-watertight CAD meshes (`watertight_ok = 0`), parcel setback violations, or agritourism placements intersecting active REI / biosecurity quarantine zones; compute `rainwater_L_yr = roof_catchment_m2 * annual_rainfall_mm * 0.85` and verify slope/ADA trail grade (`<= 8%` for accessible guest paths). |

---

## 4. Multi-Provider Offline-First LLM Router Contract

All five inference providers are accessed through one normalized OpenAI-compatible Chat Completions adapter fronted by **LiteLLM Router** (or optional `free-llm-proxy-router` Go sidecar).

| Provider ID | Base URL | Auth Env Var | Model Slug Format | Adapter Normalization Rules |
| :--- | :--- | :--- | :--- | :--- |
| `local_llama` | `http://localhost:8080/v1` (Ollama: `:11434/v1`) | None | Local GGUF alias (e.g., `qwen3-8b-q4km`) | Default offline tier; supports GBNF / `json_schema`; cap concurrency to 1–2 streams |
| `nvidia_nim` | `https://integrate.api.nvidia.com/v1` | `NVIDIA_API_KEY` | `org/model` (e.g., `meta/llama-3.3-70b-instruct`) | Per-model tool/schema capability flag; cooldown on HTTP 429/503; identical config swaps to local Docker NIM |
| `groq` | `https://api.groq.com/openai/v1` | `GROQ_API_KEY` | Provider slug (e.g., `llama-3.3-70b-versatile`) | MUST strip `logprobs`, `logit_bias`, `top_logprobs`, `messages[].name`; enforce `n=1`; prefer `strict: true` JSON schema on supported models |
| `google_gemini` | `https://generativelanguage.googleapis.com/v1beta/openai/` | `GEMINI_API_KEY` | Gemini model ID | Map `reasoning_effort` carefully (never send `"minimal"` on unsupported Gemini 4 models); default missing streaming `tool_calls[].index` to `0`; optional native SDK branch for heavy multimodal photos |
| `openrouter` | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` | `author/model[:free]` | Always org-prefixed; optional `HTTP-Referer` / `X-Title` headers; ignore SSE comment frames; never mix `:free` with paid models in `extra_body.models[]` when zero-dollar budget is set |

### Routing Profiles (`config/llm_router.yaml`)

1. **`offline_private` (Default)**: Routes exclusively to `local_llama`. Zero external network calls.
2. **`cloud_burst` (Opt-in when online)**:
   - Fast tool-calling tier: `groq` (`order=1`) -> `openrouter` (`order=2`) -> `local_llama` (fallback)
   - Deep planning / multimodal tier: `google_gemini` (`order=1`) -> `nvidia_nim` (`order=2`) -> `openrouter` (`order=3`) -> `local_llama` (fallback)
   - Any HTTP 429, 503, DNS error, or timeout (>15s connect) places the cloud deployment on cooldown and falls back automatically to `local_llama`.

---

## 5. Embedded Founder OS Agent Runtime & Safety Guardrails

1. **`agentskills.io` Skill Format**: Every skill lives at `.farm-os/skills/<skill-name>/SKILL.md` with YAML frontmatter `name` (`^[a-z0-9]+(-[a-z0-9]+)*$`, 1–64 chars matching directory name) and `description` (1–1024 chars). Load only `name + description` at startup (~100 tokens/skill); lazy-load the body (<5,000 tokens) on activation.
2. **Dated Vault Memory**: `.farm-os/MEMORY.md` indexes dated Markdown notes under `.farm-os/memory/{feedback,reference,project,status}/`. On conflicting decisions, the newest dated entry wins (recency gate).
3. **Local MCP Tool Surface & Routing**: Keep tool JSON schemas flat (no nested `$ref`, no `prefixItems`, no mixed `properties` + `anyOf`/`oneOf`, always `additionalProperties: false`) so `llama.cpp` GBNF grammar conversion never silently drops constraints. Expose at most 3–5 relevant tools per turn via intent routing.
4. **Loop & Concurrency Caps**:
   - `MAX_LOCAL_STREAMS = 1` (configurable up to `2` on >=24 GB VRAM GPUs) to prevent KV-cache thrashing
   - `MAX_STEPS = 8`, `MAX_REPEATS = 2` (identical tool + args hash), `MAX_TOTAL_TOKENS = 24000`, `RUN_TIMEOUT_SEC = 120`
   - Truncate any single tool output above 4,000 characters with a summary pointer
5. **Mandatory HITL Approval Gate**:

| Tool Category | Execution Policy | Examples |
| :--- | :--- | :--- |
| Read-only queries & previews | Auto-execute | `query_bed_overlaps`, `trace_lot_lineage`, `calc_mushroom_be`, `check_withdrawal_status`, `sculta_eval_preview`, `inspect_parcel_slope` |
| Mutating farm, GIS, or commerce writes | Pause via LangGraph `interrupt()`; require explicit user approval | `log_pesticide_input`, `record_vet_treatment`, `commit_structure_to_property`, `publish_csa_stock`, `update_box_prices` |

---

## 6. OT Hardware & Sidecar Contracts

- **Mycodo + InfluxDB Rollup**: Never ingest raw per-second sensor points into SQLite. Poll InfluxDB hourly or per batch stage and write one `logs` row (`log_type = 'climate_rollup'`) containing min/avg/max Temp, RH, CO2, and breach count.
- **Thermal Transfer QR Labels (WOLS 1.5)**: Generate Zebra ZPL (`^XA...^XZ`) encoding compact WOLS 1.5 JSON inside QR codes for offline scanning. Hardware target: thermal-transfer printer with synthetic PP/PET labels and resin/wax-resin ribbon for 80–95% RH fruiting rooms and cold storage.
- **Optional External MCP Sidecars**: Connect `agstack/opensource-pestmodels` (Apache-2.0), `meisterpilze/meistertracker` (AGPL-3.0+), and `wrong-nebula/sculta` (`sculta-mcp`, GPL-3.0) strictly over localhost MCP/stdio/HTTP without importing copyleft source trees into core.

---

## 7. CSA, Visitor Commerce Edge & Google Sites Contract

- **Google Sites Role**: Static marketing and visitor-guide shell only (farm story, pickup & visitor parking map exported from `property.gpkg`, Google Calendar schedule, FAQ, and direct button/QR link to PocketBase checkout). Never embed Stripe Payment Links or stock-raced Google Forms for scarce perishable items or capped tour slots.
- **PocketBase Atomic Reservation**: Every checkout decrements CSA stock or Agritourism tour/u-pick slots inside a single database transaction:

```sql
UPDATE csa_stock
SET qty_available = qty_available - :qty
WHERE id = :item_id AND qty_available >= :qty;
```

If affected rows = `0`, reject cleanly with HTTP 409 (`INSUFFICIENT_STOCK`). Attach a 15-minute reservation expiry sweep to release abandoned carts.

- **Fulfillment Cutoff & Unified Pack List**: Lock member swaps/pauses at a hard cutoff timestamp before harvest. Generate **one unified pack list** merging base shares, add-ons (eggs, flowers, mushrooms), swaps, and pickup-depot tags per member (plus visitor check-in manifests for Agritourism slots).

---

## 8. HTML Visuals Engine & Seamless Portrait/Landscape Android APK Contract

### 8.1 Offline-Bundled HTML/SVG/Canvas Visuals (Dual-Mode Aware)

All analytical graphs, lineage trees, timelines, 3D property views, and operational gauges MUST render inside the bundled HTML/JS/CSS WebView with zero external network or CDN requests (all JS, CSS, SVG icons, PMTiles, and fonts packaged inside `frontend/dist/`).

| Module / Mode | Required HTML Visual | Bundled Library (Permissive) | Portrait Mode Behavior | Landscape Mode Behavior |
| :--- | :--- | :--- | :--- | :--- |
| Food Crops (`Production`) | Bed-occupancy & succession Gantt timeline + PHI/REI lockout markers | Apache ECharts (Apache-2.0) | 4-week scrollable window, sticky bed column | 12-week full-width timeline beside bed filter rail |
| Ornamentals (`Production`) | Bench peak-occupancy heatmap + cut-flower bloom vs. promised reconciliation bars | Apache ECharts | Stacked vertical cards, swipeable week selector | Side-by-side heatmap + reconciliation chart |
| Fiber Crops (`Production`) | 5-stage pipeline tracker + moisture band gauge (12–14% / 14–16%) + 1-to-N mass-balance Sankey/stacked bar | Apache ECharts / Inline SVG | Compact vertical gauge + collapsible stage cards | Split left-stage pipeline, right mass-balance visual |
| Livestock & Lab (`Production`) | ADG curve, active vet withdrawal bars, interactive `lot_edges` M:N DAG + multi-flush BE% chart | Cytoscape.js (MIT) + ECharts | Top-to-bottom (`TB`) DAG flow + stacked alert cards | Left-to-right (`LR`) DAG flow + docked BE% / ADG panel |
| Guest Ops (`Agritourism`) | Tour/u-pick slot capacity heatmap, trail elevation/grade profile (`<= 8%` ADA), and live REI/biosecurity exclusion map | Apache ECharts + MapLibre GL JS | Swipeable tour timeline + bottom safety banner | Split booking capacity left, trail/safety map right |
| Whole-Property 3D & CAD (Both Modes) | Interactive 3D DEM terrain + GIS layers + placed `.glb` structures + single-prompt mode-aware stats panel | MapLibre GL JS (BSD-3) + Offline PMTiles (MIT) + Three.js (MIT) | Full-bleed 3D canvas with swipe-up stats/prompt bottom sheet | Split 65% 3D property canvas left, 35% stats & prompt inspector right |
| CSA & Agent OS (Both Modes) | Fulfillment pack-rate progress bar + HITL approval diff cards | Inline SVG + HTML | Bottom-sheet approval cards | Docked right-hand Agent Console drawer |

### 8.2 Seamless Vertical (Portrait) ↔ Horizontal (Landscape) Rules

1. **Zero Reload on Rotation (`AndroidManifest.xml`)**:
   - `MainActivity` MUST set `android:screenOrientation="sensor"` (supporting portrait, landscape, and reverse landscape seamlessly—never hard-locked).
   - `MainActivity` MUST declare:
     ```xml
     android:configChanges="orientation|keyboardHidden|keyboard|screenSize|smallestScreenSize|locale|layoutDirection|fontScale|screenLayout|density|uiMode"
     ```
2. **Adaptive CSS & Safe-Area Geometry**:
   - Root viewport: `<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />`.
   - Use dynamic viewport units (`100dvh`, `100dvw`) and `env(safe-area-inset-top|right|bottom|left)` so camera cutouts and gesture bars never obscure navigation rails, map controls, or chart axes in either orientation.
   - Navigation shell switches automatically via CSS media queries (`@media (orientation: portrait)` -> bottom tab bar; `@media (orientation: landscape) and (min-width: 640px)` -> 72px left icon rail + split master-detail workspace).
   - Minimum `48px x 48px` touch targets for gloved/field operation, with an outdoor high-contrast Daylight theme and true `#000000` AMOLED Dark theme.
3. **Automatic Visual Reflow**:
   - Every ECharts instance wraps its container in a `ResizeObserver` (debounced at 50ms via `requestAnimationFrame`) calling `chart.resize()` on any orientation or split-screen resize.
   - Every Cytoscape.js `lot_edges` DAG listens to orientation changes, switches layout direction between `TB` (portrait) and `LR` (landscape), and calls `cy.resize(); cy.fit(undefined, 24)`.
   - `PropertyContainer3D` calls `map.resize()` and updates Three.js camera aspect ratio without resetting the user's current zoom, bearing, or pitch.

### 8.3 Android APK Build & Offline Storage Contract

- **Wrapper**: Capacitor (MIT) (`@capacitor/core` + `@capacitor/android`) serving `frontend/dist/` from local APK assets (`assets/public/`).
- **On-Device Persistence**: `@capacitor-community/sqlite` (MIT) initialized with the exact `backend/app/db/schema.sql` DDL so the APK operates standalone in the field with zero network, syncing over local LAN (`http://192.168.x.x` / `10.x.x.x` explicitly permitted via `res/xml/network_security_config.xml`) to the farm hub's FastAPI/LLM/CAD server and PowerSync/PocketBase when back in Wi-Fi range.
- **APK Outputs**:
  - Debug build (no keystore required): `frontend/android/app/build/outputs/apk/debug/agri-os-alpha-debug.apk`
  - Release build (signed via `ANDROID_KEYSTORE_PATH`, `ANDROID_KEYSTORE_PASS`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASS` env vars): `frontend/android/app/build/outputs/apk/release/agri-os-alpha.apk`

---

## 9. Headless CAD/Blender, GIS/Google Maps & Whole-Property 3D Planning Container Contract

### 9.1 Headless CAD & 3D Engine Routing

| Engine | License & Boundary | Role in Alpha | Native Outputs | When Selected |
| :--- | :--- | :--- | :--- | :--- |
| **Sculta** (`wrong-nebula/sculta`) | GPL-3.0 (isolated CLI / `sculta-mcp` stdio / WASM sidecar) | Primary AI-agent structure & part generator (~1.7 MB pure-Rust, ~15 ms cold start, 6–14 MB RAM, watertight B-rep checks, 900-token 4-tool MCP schema: `eval`, `inspect`, `tx`, `export`, plus local-model grammar & `SKILL.md`) | `.glb`, `.step`, `.stl`, `.obj`, `.svg`, `.3mf`, 4-view `.png` | Default for single-prompt greenhouses, hoop houses, barns, tasting pavilions, cabins, cold rooms, racks, and cisterns |
| **build123d** (`build123d/build123d`) | Apache-2.0 (in-process Python library) | Permissive Python B-rep CAD-as-code engine (OpenCascade) for exact structural framing, bolt-hole assemblies, and manufacturing cut-lists | `.step`, `.stl`, `.glb`, `.dxf`, `.svg` | Precision mechanical/structural steel/timber engineering or when permissive-only execution is required |
| **Bonsai / IfcOpenShell** (`IfcConvert`) | LGPL-3.0 (external CLI sidecar) | OpenBIM schema generator for multi-room agricultural & hospitality buildings (processing rooms, dairy parlors, visitor centers) | `.ifc` (IFC4), `.glb`, quantity takeoffs | When permit-ready BIM/IFC4 interoperability is requested |
| **Blender Headless CLI** | GPL-3.0 (external `--background --python` sidecar) | Heavy creative/terrain/solar-render fallback (~953 MB, >1,300 ms cold start) | `.blend`, `.fbx`, `.glb`, Cycles/Eevee `.png` | Only on explicit `.blend`/`.fbx` round-trip or photorealistic Agritourism/solar visualization—never on hot agent paths |

### 9.2 GIS, QGIS, ArcGIS & Google Maps Interoperability

- **Master Spatial Store (`gis/property.gpkg`)**: Single OGC GeoPackage (`.gpkg`, v1.4.0) SQLite file holding all vector layers (`parcels`, `zones`, `beds`, `paddocks`, `waterlines`, `structures`, `trails`, `viewpoints`, `biosecurity_buffers`, `contours`) plus optional raster DEM pyramids. Opens directly with zero conversion in **QGIS** and **ArcGIS Pro**.
- **Format Bridge (`backend/app/sidecars/gis_bridge.py` via GDAL/`ogr2ogr`)**:
  - **Google Maps / Google Earth**: Bidirectional export/import of **KML / KMZ** (WGS 84 EPSG:4326) with mode-filtered exports (full operations KML for staff vs. visitor-safe trails, parking, and pavilion KML for Agritourism guests).
  - **QGIS / ArcGIS / Survey**: Native `.gpkg`, **Shapefile** (`.shp` zip), **GeoJSON**, and **GeoTIFF DEM** (`.tif`) import with automatic CRS reprojection and slope/aspect extraction (`gdaldem`).
  - **Offline Basemaps**: Package orthophotos, contours, and vector layers into single-file **PMTiles** (e.g., via QGIS **MapSplat** plugin or `tippecanoe`/`pmtiles`) stored in `gis/basemaps/` and loaded offline via `@makina-corpus/maplibre-offline-pmtiles` (MIT).

### 9.3 Single-Prompt Structure + Mode-Aware Stats Pipeline

1. **Coherent Single Prompt**: User enters one natural-language prompt inside `PropertyContainer3D` (or Agent Console) with the active mode selected:
   - Production example: *"Place a 12m x 6m gothic-arch greenhouse with 3m eaves on Zone B south slope, oriented E-W, with rainwater catchment gutters and 4 nursery benches."*
   - Agritourism example: *"Place an 8m x 6m open timber tasting pavilion with wraparound shade deck overlooking the east pond, ADA access path from the parking lot, seating 32 guests."*
2. **Spatial & Safety Context Lookup**: Agent loads `.farm-os/skills/structure-planner/SKILL.md` and queries `property.gpkg` / SQLite `assets` for parcel boundaries, setbacks, DEM slope grade, existing structures, annual rainfall, and active REI/biosecurity exclusion polygons.
3. **Parametric Build & Verification**: Agent calls `sculta-mcp` (`eval -> inspect -> export`) or `build123d` to synthesize the watertight 3D structure (`.glb` + `.step` + 4-view `.png`). Non-watertight meshes or bounding-box violations fail closed and trigger up to 2 automatic script-repair retries (`MAX_REPEATS = 2`).
4. **Deterministic Mode-Aware Stats (`structures.py`)**: Computes and attaches `stats_json` directly from the verified B-rep/mesh geometry and site DEM:
   - **Shared Geometry & Site**: Footprint (`m^2`), usable interior (`m^2`), enclosed volume (`m^3`), roof catchment (`m^2`) & annual rainwater harvest (`L/yr`), slope (`%`), setback clearance (`m`), solar azimuth, and preliminary material BOM.
   - **Production Mode Stats**: Nursery bench count, crop bed linear meters, mushroom rack count, or livestock head capacity + projected seasonal output.
   - **Agritourism Mode Stats**: Guest seating/lodging capacity, ADA path grade verification (`<= 8%`), shaded deck ratio, parking-space requirement, biosecurity/REI buffer clearance (`m`), and daily hospitality throughput.
5. **3D Preview & Mandatory HITL Commit**: The generated `.glb` renders live on the 3D terrain inside `PropertyContainer3D` with its attached Stats Card. Persisting the new structure asset to SQLite and `gis/property.gpkg` pauses at LangGraph `interrupt()` until the user taps **Approve Placement**.

---

## 10. Verified Open-Source & Technical References

- Sculta (Headless Pure-Rust 3D CAD & MCP): `https://github.com/wrong-nebula/sculta` & `https://sculta.net/agents`
- build123d (Apache-2.0 Python B-rep CAD): `https://github.com/build123d/build123d`
- MapLibre GL JS 3D Models & Offline PMTiles: `https://maplibre.org/maplibre-gl-js/docs/examples/add-3d-tiles-3d-objects-and-models-using-threejs/` & `https://github.com/makinacorpus/maplibre-offline-pmtiles`
- QGIS MapSplat & GDAL `ogr2ogr`: `https://plugins.qgis.org/plugins/mapsplat/` & `https://gdal.org/en/stable/programs/ogr2ogr.html`
- Core Farm, Lab, Sync & Agent Foundations: PowerSync, farmOS, WeMush WOLS 1.5, PocketBase, Agent Skills Spec
- Multi-Provider LLM APIs: NVIDIA NIM, Groq, Google Gemini, OpenRouter, LiteLLM Router
