-- Offline-First Agricultural OS — Authoritative SQLite Schema (SPEC.md Section 2)
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS assets (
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

CREATE TABLE IF NOT EXISTS lots (
    id TEXT PRIMARY KEY,
    tlc TEXT UNIQUE, -- Traceability Lot Code (FSMA 204 / WOLS specimen ID)
    domain TEXT NOT NULL CHECK (domain IN (
        'food_crop','ornamental','fiber','livestock_product','mushroom'
    )),
    sku_or_taxon TEXT NOT NULL,
    stage TEXT NOT NULL, -- e.g. INOCULATION, COLONIZATION, RETTING, AGING, SALEABLE
    qty_remaining REAL NOT NULL CHECK (qty_remaining >= 0),
    unit TEXT NOT NULL,
    location_asset_id TEXT REFERENCES assets(id),
    health_status TEXT NOT NULL DEFAULT 'clean' CHECK (health_status IN (
        'clean','suspect','contaminated','quarantined','discarded'
    )),
    ready_from TEXT,
    saleable_until TEXT,
    metadata_json TEXT DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS logs (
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

CREATE TABLE IF NOT EXISTS quantities (
    id TEXT PRIMARY KEY,
    log_id TEXT NOT NULL REFERENCES logs(id) ON DELETE CASCADE,
    measure TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT NOT NULL,
    label TEXT
);

CREATE TABLE IF NOT EXISTS lot_edges (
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

CREATE INDEX IF NOT EXISTS idx_lot_edges_parent ON lot_edges(parent_lot_id);
CREATE INDEX IF NOT EXISTS idx_lot_edges_child ON lot_edges(child_lot_id);

CREATE TABLE IF NOT EXISTS crop_plans (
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
    is_intercrop INTEGER NOT NULL DEFAULT 0,
    CHECK (bed_end_date >= bed_start_date)
);

CREATE TABLE IF NOT EXISTS nursery_benches (
    asset_id TEXT PRIMARY KEY REFERENCES assets(id),
    usable_length_cm REAL NOT NULL CHECK (usable_length_cm > 0),
    usable_width_cm REAL NOT NULL CHECK (usable_width_cm > 0)
);

CREATE TABLE IF NOT EXISTS nursery_allocations (
    id TEXT PRIMARY KEY,
    bench_asset_id TEXT NOT NULL REFERENCES nursery_benches(asset_id),
    lot_id TEXT REFERENCES lots(id),
    container_type TEXT NOT NULL, -- e.g. 72-cell-tray, 10cm-pot
    unit_footprint_cm2 REAL NOT NULL CHECK (unit_footprint_cm2 > 0),
    container_count INTEGER NOT NULL CHECK (container_count > 0),
    start_week TEXT NOT NULL, -- ISO week YYYY-Www
    end_week TEXT NOT NULL,
    CHECK (end_week >= start_week)
);

CREATE TABLE IF NOT EXISTS livestock_treatments (
    id TEXT PRIMARY KEY,
    asset_id TEXT NOT NULL REFERENCES assets(id), -- individual animal or group
    medicine_product TEXT NOT NULL,
    medicine_batch_id TEXT NOT NULL,
    dose TEXT NOT NULL,
    treated_at TEXT NOT NULL,
    withdrawal_days INTEGER NOT NULL CHECK (withdrawal_days >= 0),
    withdrawal_end_date TEXT NOT NULL -- hard block for meat/milk/egg sale
);

CREATE TABLE IF NOT EXISTS mycology_specimens (
    lot_id TEXT PRIMARY KEY REFERENCES lots(id),
    clonal_generation INTEGER NOT NULL DEFAULT 0,
    dry_substrate_kg REAL CHECK (dry_substrate_kg > 0),
    field_capacity_pct REAL,
    spawn_ratio_pct REAL,
    wols_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fiber_lots (
    lot_id TEXT PRIMARY KEY REFERENCES lots(id),
    retting_method TEXT CHECK (retting_method IN (
        'dew','water','enzymatic','chemical','steam','green'
    )),
    moisture_pct REAL,
    shive_impurity_pct REAL,
    fiber_length_mm REAL,
    end_use TEXT CHECK (end_use IN (
        'textile','nonwoven','paper','building_bedding'
    ))
);

CREATE TABLE IF NOT EXISTS structure_designs (
    id TEXT PRIMARY KEY,
    asset_id TEXT NOT NULL REFERENCES assets(id), -- references assets(asset_type IN ('structure','hospitality'))
    focus_mode TEXT NOT NULL CHECK (focus_mode IN ('production','agritourism','hybrid')),
    prompt_text TEXT NOT NULL, -- single coherent user prompt
    cad_engine TEXT NOT NULL CHECK (cad_engine IN (
        'sculta','build123d','ifcopenshell','blender','openscad'
    )),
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

CREATE TABLE IF NOT EXISTS csa_inventory (
    id TEXT PRIMARY KEY,
    item_type TEXT NOT NULL CHECK (item_type IN ('csa_share','addon','tour_slot','upick_slot')),
    focus_mode TEXT NOT NULL DEFAULT 'production' CHECK (focus_mode IN ('production','agritourism')),
    sku TEXT NOT NULL,
    title TEXT NOT NULL,
    fulfillment_cycle TEXT NOT NULL,
    qty_total INTEGER NOT NULL CHECK (qty_total >= 0),
    qty_available INTEGER NOT NULL CHECK (qty_available >= 0),
    unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
    cutoff_at TEXT NOT NULL,
    slot_start_at TEXT,
    slot_end_at TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS csa_reservations (
    id TEXT PRIMARY KEY,
    inventory_id TEXT NOT NULL REFERENCES csa_inventory(id),
    member_id TEXT NOT NULL,
    member_name TEXT NOT NULL,
    depot TEXT NOT NULL,
    qty INTEGER NOT NULL CHECK (qty > 0),
    status TEXT NOT NULL DEFAULT 'held' CHECK (status IN ('held','confirmed','expired','cancelled')),
    idempotency_key TEXT UNIQUE,
    expires_at TEXT NOT NULL,
    swap_from TEXT,
    swap_to TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_csa_res_inv ON csa_reservations(inventory_id, status);
