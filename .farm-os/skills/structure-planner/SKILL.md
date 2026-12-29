---
name: structure-planner
description: Orchestrate single-prompt whole-property 3D structure placement via Sculta or build123d across Production (greenhouses, barns, cisterns) and Agritourism (tasting pavilions, cabins, ADA trails) modes with deterministic stats, watertight verification, and REI/biosecurity exclusion checks.
---

# Dual-Mode Structure Planner Skill

## Workflow
1. Read active `focus_mode` (`production`, `agritourism`, or `hybrid`) and resolve parcel boundaries, setbacks, DEM slope grade, annual rainfall, and active REI/biosecurity exclusion polygons from `gis/property.gpkg` and SQLite.
2. In `agritourism` mode, reject any placement intersecting an active REI spray zone or `biosecurity_restricted` / quarantine buffer, and verify ADA guest access paths have grade `<= 8%`.
3. Synthesize watertight 3D geometry via `sculta` (default) or `build123d` (precision framing) outputting `.glb`, `.step`, and 4-view `.png`. Fail closed on non-watertight meshes (`watertight_ok = 0`) with up to `MAX_REPEATS = 2` script repairs.
4. Compute deterministic mode-aware stats (`rainwater_L_yr = roof_catchment_m2 * annual_rainfall_mm * 0.85`, bench/rack/head capacity in Production, guest seating/parking/shade/ADA clearance in Agritourism, plus material BOM).
5. Always pause at HITL `interrupt()` (`commit_structure_to_property`) until the user approves placement.
