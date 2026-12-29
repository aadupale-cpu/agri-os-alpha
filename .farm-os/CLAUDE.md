# Farm OS Standing Rules & SOP Invariants

1. **Offline-First Authority**: Local SQLite (`PRAGMA journal_mode = WAL; PRAGMA foreign_keys = ON;`) and `gis/property.gpkg` are the authoritative records of truth. Never depend on external network calls for core daily operations.
2. **Dual Operating Modes**: Every workflow respects the active focal mode (`production` vs `agritourism`) over the same underlying ledger.
3. **Fail Closed on Safety**:
   - Never allow harvest before `phi_until`.
   - Never allow livestock/egg/milk/meat sale or slaughter while `today <= withdrawal_end_date`.
   - Never place Agritourism guest structures or trails inside active REI spray zones or biosecurity/quarantine exclusion buffers.
   - Never persist non-watertight CAD meshes (`watertight_ok = 0`) or ADA guest paths steeper than `8%` grade.
   - Never bale bast fiber above `14.0%` moisture without explicit override warning; enforce 2% co-product mass-balance tolerance.
4. **HITL Mandatory Approval**: All mutating database, GIS, CAD commit, and CSA/commerce publishing actions MUST pause for explicit human approval (`LangGraph interrupt()`).
5. **License Boundary**: Core application stays MIT / Apache-2.0. Copyleft tools (`Sculta`, `Blender`, `Mycodo`, `Meistertracker`) remain isolated CLI/MCP/InfluxDB sidecars.
