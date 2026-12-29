# Offline-First Agricultural OS — Phased Alpha Build Index & Control Plane

This index is the entry point and control plane for building the **Offline-First Agricultural OS** with **Dual Operating Modes (`Production` ↔ `Agritourism`)**, an embedded **Founder OS Local LLM Brain**, headless CAD/Blender + GIS whole-property 3D planning container, offline HTML/SVG/Canvas visuals, and a standalone Android APK supporting seamless horizontal (landscape) and vertical (portrait) viewing, built via Google Antigravity CLI (`agy`). Read [SPEC.md](./SPEC.md) for all authoritative data models, API contracts, CAD/GIS/UI/APK rules, and guardrails, and execute work via [MISSIONS.md](./MISSIONS.md).

## 1. Architecture Summary & Non-Negotiable Constraints

| Dimension | Locked Alpha Decision |
| :--- | :--- |
| Operating modes | Two unified focal modes over one shared SQLite + GeoPackage ledger: `production` (yield, bed/bench/rack throughput, vet withdrawals, mass balance, logistics) and `agritourism` (guest trails, pavilions/lodging, u-pick/tours, ADA path grades, sightlines, and automatic REI/biosecurity guest-exclusion buffers) |
| Core database | Local **SQLite** (WAL mode, foreign keys enforced; `@capacitor-community/sqlite` on Android APK + Python SQLite on local hub) with **PowerSync** (Apache-2.0) bidirectional field sync |
| Transformation model | Single M:N Directed Acyclic Graph table (`lot_edges`) shared by mushrooms, animal products, ornamentals, and fiber crops |
| Plant modules | Food crops (`Asset` / `Log` / `Quantity` + bed-occupancy overlap), ornamentals (`MotherPlant → Tray → Pot` + `flower-farm-math`), bast fiber (5-stage retting/moisture 12–16%/decortication mass balance) |
| Livestock & lab modules | Individual + Group duality, ADG, hard veterinary `withdrawal_end_date` lock, FSMA 204 TLC, **WeMush WOLS 1.5** offline QR schema, BE% & contamination root-cause tracing |
| Headless CAD & 3D structures | **Sculta** (GPL-3.0, ~1.7 MB pure-Rust CLI/WASM/MCP sidecar; ~15 ms cold start, GLB/STEP/STL/PNG) + **build123d** (Apache-2.0 Python B-rep CAD) + optional **Bonsai/IfcOpenShell** (LGPL-3.0 IFC4 BIM) and **Blender headless CLI** (`--background --python`) for heavy renders/terrain |
| GIS & Whole-Property Container | **GeoPackage** (`.gpkg`) spatial ledger + **GDAL/`ogr2ogr`** bridge (QGIS, ArcGIS Pro, GeoTIFF DEM, Google Maps/Earth KML/KMZ) rendered in an offline **MapLibre GL JS + PMTiles + Three.js** 3D property container with single-prompt structure placement & mode-aware stats (`production` vs. `agritourism`) |
| HTML graphs & visuals | 100% offline-bundled HTML/SVG/Canvas visual layer using **Apache ECharts** (Apache-2.0) for charts/Gantt/heatmaps/gauges and **Cytoscape.js** (MIT) / inline SVG for interactive `lot_edges` DAG lineage graphs (zero external CDN requests) |
| Packaging & APK target | **Capacitor** (MIT) Android WebView wrapper compiling the Vite HTML/React/TypeScript bundle into an installable `agri-os-alpha.apk` (`assembleDebug` / `assembleRelease`) |
| Seamless orientation | Unrestricted sensor rotation (`android:screenOrientation="sensor"`) with `android:configChanges` preserving WebView state across portrait ↔ landscape flips; adaptive bottom-bar (portrait) ↔ left-rail split-pane (landscape) layout and `ResizeObserver` chart/DAG/3D reflow |
| OT & hardware sidecars | **Mycodo + InfluxDB** on Raspberry Pi (rollup sync only), Zebra ZPL thermal-transfer PP/PET labels, optional `meistertracker` + `agstack/opensource-pestmodels` MCP |
| CSA & visitor storefront | **Google Sites** static marketing & visitor-guide shell + **PocketBase** (MIT) atomic checkout edge (`UPDATE stock ... WHERE qty >= $1`) for CSA shares, farm-stand add-ons, and tour/u-pick slots + unified single-sheet pack list |
| Embedded LLM brain | OpenAI-compatible Chat Completions adapter + local router (**LiteLLM Router** or `free-llm-proxy-router`) supporting Local `llama-server`/Ollama, **NVIDIA NIM**, **Groq**, **Google Gemini**, and **OpenRouter** |
| Agent OS & guardrails | `agentskills.io` `SKILL.md` progressive disclosure, local MCP (3–5 routed tools/turn), **LangGraph `interrupt()`** HITL approval for all writes, max 1–2 concurrent local GPU streams |
| License hygiene | Core codebase stays permissive (MIT / Apache-2.0); copyleft tools (`Sculta`, `Blender`, `OpenSCAD`, `Mycodo`, `Meistertracker`, `OpenFarmPlanner`) stay isolated as external CLI/MCP sidecars or schema-only references |

## 2. Target Repository Layout

```text
agri-os/
├── INDEX.md                        # This control plane
├── MISSIONS.md                     # Phased alpha build missions (M0-M7) for agy CLI
├── SPEC.md                         # Authoritative DDL, API, CAD/GIS, Dual-Mode, HTML visuals & APK contract
├── backend/
│   ├── app/
│   │   ├── main.py                 # FastAPI local hub server + SSE event stream
│   │   ├── db/
│   │   │   ├── schema.sql          # Core SQLite DDL (Assets, Logs, lot_edges, structure_designs)
│   │   │   ├── dag.py              # M:N lot_edges DAG engine
│   │   │   └── migrations/
│   │   ├── modules/                # crops.py, nursery.py, fiber.py, livestock.py, mycology.py, csa.py, structures.py
│   │   ├── agent_os/
│   │   │   ├── router.py           # Multi-provider LLM router (Local, NVIDIA, Groq, Gemini, OpenRouter)
│   │   │   ├── skill_loader.py     # agentskills.io SKILL.md metadata + lazy body loader
│   │   │   ├── mcp_server.py       # Local MCP tool server (read/write split)
│   │   │   └── graph.py            # LangGraph StateGraph + HITL interrupt() + loop caps
│   │   └── sidecars/
│   │       ├── mycodo_rollup.py    # InfluxDB batch-window aggregate poller
│   │       ├── zpl_wols.py         # WOLS 1.5 QR + Zebra ZPL thermal-transfer generator
│   │       ├── cad_bridge.py       # Sculta CLI/MCP + build123d + optional IfcOpenShell/Blender runner
│   │       ├── gis_bridge.py       # GDAL/ogr2ogr GeoPackage <-> QGIS/ArcGIS/KML/KMZ/PMTiles bridge
│   │       └── pocketbase_sync.py  # Offline SQLite -> PocketBase edge sync worker
│   └── tests/
├── frontend/                       # Vite + React + TypeScript offline HTML UI & Capacitor APK host
│   ├── capacitor.config.ts         # Capacitor Android WebView + local assets config
│   ├── src/
│   │   ├── visuals/                # Offline HTML/SVG/Canvas charts (ECharts, Cytoscape DAG, PropertyContainer3D)
│   │   ├── layouts/                # Dual-mode (Production <-> Agritourism) + portrait <-> landscape shell
│   │   └── db/                     # Native Capacitor SQLite adapter + local-LAN hub sync
│   └── android/                    # Generated Gradle Android project -> builds agri-os-alpha.apk
├── gis/
│   ├── property.gpkg               # Master OGC GeoPackage (parcels, beds, trails, structures, contours)
│   ├── basemaps/                   # Offline PMTiles + local style.json / glyphs
│   └── models/                     # Generated GLB / STEP / IFC / 4-view PNG structure assets
├── .farm-os/
│   ├── CLAUDE.md                   # Standing farm rules & SOP invariants
│   ├── MEMORY.md                   # Dated recency-gated decision index
│   └── skills/                     # Standard agentskills.io SKILL.md modules
│       ├── crop-planner/SKILL.md
│       ├── mushroom-lab/SKILL.md
│       ├── livestock-vet/SKILL.md
│       ├── fiber-lot-qc/SKILL.md
│       ├── csa-packer/SKILL.md
│       └── structure-planner/SKILL.md
├── edge/
│   ├── pocketbase/                 # PocketBase migrations + atomic reservation hooks (CSA + tours/u-pick)
│   └── google-sites/               # Static Google Sites shell guide
├── config/
│   ├── llm_router.yaml             # Offline-first + Cloud-Burst provider routing config
│   └── mcp_sidecars.json           # Local MCP sidecars (Sculta, PestModels, Meistertracker)
└── scripts/
    └── verify_apk.sh               # APK manifest, bundled asset, and signature verifier
```

## 3. Phased Alpha Mission Map

| Mission | Phase | Scope | Depends On | Parallelizable via `/agents`? |
| :--- | :--- | :--- | :--- | :--- |
| **M0** | Phase 0 | Repo scaffold, Python/Vite/Capacitor/MapLibre toolchains, SQLite WAL init, `.farm-os/` skeleton | None | Sequential (run first) |
| **M1** | Phase 1 | Core SQLite DDL (`operation_mode` + `structure_designs`), `lot_edges` M:N DAG, domain services & unit tests | M0 | Sequential (core contract) |
| **M2** | Phase 2 | Multi-provider LLM router (Local + NVIDIA + Groq + Gemini + OpenRouter) + Founder OS Agent Brain + HITL | M1 | Parallel with M3 & M4 |
| **M3** | Phase 2 | Offline HTML/SVG/Canvas Visuals UI + Dual Mode (`Production` ↔ `Agritourism`) + seamless portrait/landscape layout | M1 | Parallel with M2 & M4 |
| **M4** | Phase 3 | OT & hardware sidecars (Mycodo/InfluxDB rollup, WOLS 1.5 ZPL QR labels, Pest/Lab/Sculta MCP bridges) | M1 | Parallel with M2 & M3 |
| **M5** | Phase 4 | PocketBase atomic CSA & tour/u-pick checkout, offline-to-edge sync worker, unified pack list, Google Sites shell kit | M1, M3 | Parallel with M6 |
| **M6** | Phase 4 | Headless CAD/Blender (`Sculta` + `build123d` + optional `IfcOpenShell`/`Blender`), GIS (`GeoPackage`/QGIS/ArcGIS/GMaps KML), Dual-Mode Whole-Property 3D Container & single-prompt structure + stats pipeline | M1, M2, M3 | Parallel with M5 |
| **M7** | Phase 5 | Android APK packaging (Capacitor + native SQLite + offline PMTiles/GLB + orientation state preservation + signed `agri-os-alpha.apk`) | M3, M5, M6 | Sequential (final release artifact) |

## 4. `agy` CLI Operating Protocol

1. **Workspace trust & sandbox**: Start `agy` inside `agri-os/`. Enable `enableTerminalSandbox: true` with `toolPermission: "request-review"` (or `"proceed-in-sandbox"`) in `/config` during alpha builds so shell tests, CAD builds, and Gradle runs execute safely while writes outside the repo stay blocked.
2. **Plan before executing each mission**: Run `/plan` referencing `SPEC.md` and the target mission ID in `MISSIONS.md`, inspect the plan via `/artifact`, then run `/goal` with the mission's acceptance command so `agy` iterates until all tests pass.
3. **Parallel fan-out (Phases 2–4)**: Once **M1** passes, launch **M2**, **M3**, and **M4** in parallel via `/agents`. Once **M2** and **M3** pass, run **M5** and **M6** in parallel before converging on **M7**.
4. **Headless CI / smoke checks**: Use `agy -p "Run pytest backend/tests and verify zero schema drift against SPEC.md"` for repeatable single-shot verification between missions.
5. **Standing handoff rule**: Never mark a mission complete until its exact verification commands exit 0 and its output files exist on disk (ending with a verified, installable `.apk` in **M7**). Do not invent unverified provider model IDs—read them from `config/llm_router.yaml` and environment variables.
