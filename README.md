# Offline-First Agricultural OS (`agri-os-alpha`)

Dual-mode (**Production** ↔ **Agritourism**) offline-first agricultural operating system built over a single **SQLite WAL** + **OGC GeoPackage (`gis/property.gpkg`)** ledger, with an embedded multi-provider **Founder OS LLM Brain**, headless **CAD/GIS 3D property container**, 100% offline HTML/SVG/Canvas visuals, and a seamless portrait/landscape **Capacitor Android APK**.

See [GUIDE.md](./GUIDE.md) for the **comprehensive build, daily usage, and customization handbook**, and [INDEX.md](./INDEX.md), [MISSIONS.md](./MISSIONS.md), and [SPEC.md](./SPEC.md) for the authoritative control plane and technical specification.

## Key Capabilities
- **Dual Operating Modes (`Production` ↔ `Agritourism`):** Instant, non-destructive mode toggle over one shared SQLite + GeoPackage ledger without losing unsaved field notes or active viewport state.
- **Universal M:N Transformation DAG (`lot_edges`):** Cycle detection, upstream contamination root-cause tracing, downstream recall, and mass-balance verification across mushrooms (WeMush WOLS 1.5 + multi-flush BE%), bast fiber (5-stage moisture gates + 1-to-N decortication), livestock/dairy (ADG, hard veterinary `withdrawal_end_date` lock, FSMA 204 TLC merges), food crops (bed overlap + PHI/REI lockouts), and ornamentals (bench peak occupancy + cut-flower math).
- **Embedded Multi-Provider LLM Router & Agent OS:** Offline-first `local_llama` default (`offline_private`) with opt-in `cloud_burst` failover across NVIDIA NIM, Groq (with parameter sanitization), Google Gemini, and OpenRouter, `agentskills.io` `SKILL.md` progressive disclosure, flat GBNF-safe local MCP server, and mandatory LangGraph `interrupt()` HITL approval gates.
- **OT, Commerce & Headless CAD/GIS Sidecars:** Mycodo/InfluxDB batch-window climate rollups, Zebra ZPL PP/PET WOLS 1.5 QR labels, PocketBase atomic CSA/tour checkout + unified single-sheet pack list, Sculta/build123d/IfcOpenShell/Blender headless CAD dispatcher, OGC GeoPackage ↔ Google Maps KML/GeoJSON bridge, and offline `PropertyContainer3D`.
- **Seamless Portrait ↔ Landscape Android APK:** Capacitor Android project with `android:screenOrientation="sensor"`, full `configChanges` state preservation, `@capacitor-community/sqlite`, scoped LAN `network_security_config.xml`, Daylight & `#000000` AMOLED Dark themes, and zero external CDN requests.

## Quick Start

```bash
# 1. Backend tests & API hub
.venv/Scripts/pytest.exe backend/tests -v
.venv/Scripts/uvicorn.exe app.main:app --app-dir backend --host 127.0.0.1 --port 8000

# 2. Frontend unit tests, E2E orientation/3D suite, and WebView dev server
npm --prefix frontend run test
npm --prefix frontend run test:e2e
npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173

# 3. Android APK build & verification
npm --prefix frontend run build
npx --prefix frontend cap sync android
cd frontend/android && ./gradlew assembleDebug
```

## License
Core backend and frontend code are permissively licensed (MIT). Copyleft external tools (Sculta, Blender, Mycodo, Meistertracker) remain strictly isolated as external CLI/MCP/InfluxDB sidecars.
