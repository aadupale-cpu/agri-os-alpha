"""Seed realistic dual-mode (Production + Agritourism) operational ledger & gis/property.gpkg."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from app.db.dag import add_lot_edge
from app.modules.crops import create_crop_plan
from app.modules.csa import apply_member_swap, reserve_stock_atomic, upsert_inventory_item
from app.modules.fiber import advance_fiber_stage, decorticate_bale
from app.modules.livestock import record_vet_treatment
from app.modules.mycology import log_flush_harvest, register_specimen
from app.modules.nursery import allocate_bench_space
from app.modules.structures import commit_approved_structure, plan_structure_from_prompt
from app.sidecars.gis_bridge import init_property_gpkg, upsert_gpkg_feature


def seed_demo_farm(conn: sqlite3.Connection, gpkg_path: Path, models_dir: Path) -> None:
    """Idempotently seed a full dual-mode farm dataset if the database is empty."""
    existing = conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
    if existing > 0:
        return

    init_property_gpkg(gpkg_path)

    # Core spatial assets covering both Production & Agritourism
    assets = [
        ("site-1", "site", "Sunridge Regenerative Farm", None, "public_open", {"type": "Point", "coordinates": [-121.7405, 38.5449]}),
        ("zone-a", "zone", "Zone A — Market Beds", "site-1", "guided_tour", {"type": "Point", "coordinates": [-121.7412, 38.5452]}),
        ("zone-b", "zone", "Zone B — South Slope Greenhouse", "site-1", "staff_only", {"type": "Point", "coordinates": [-121.7405, 38.5446]}),
        ("bed-1", "bed", "Bed A1 (Tomatoes/Basil)", "zone-a", "guided_tour", {"type": "Point", "coordinates": [-121.7411, 38.5453]}),
        ("bed-2", "bed", "Bed A2 (Brassicas)", "zone-a", "staff_only", {"type": "Point", "coordinates": [-121.7414, 38.5451]}),
        ("bed-3", "bed", "Bed A3 (Cut Flowers)", "zone-a", "public_open", {"type": "Point", "coordinates": [-121.7409, 38.5454]}),
        ("bench-1", "bench", "Propagation Bench 1", "zone-b", "staff_only", None),
        ("bench-2", "bench", "Hardening Bench 2", "zone-b", "staff_only", None),
        ("paddock-1", "paddock", "West Meadow Paddock", "site-1", "guided_tour", {"type": "Point", "coordinates": [-121.7422, 38.5445]}),
        ("steer-104", "animal", "Steer #104", "paddock-1", "staff_only", None),
        ("flock-1", "group", "Pasture Layer Flock A", "paddock-1", "guided_tour", None),
        ("lab-1", "structure", "Sterile Mycology Cleanroom", "site-1", "biosecurity_restricted", {"type": "Point", "coordinates": [-121.7420, 38.5458]}),
        ("trail-1", "trail", "East Pond ADA Loop (4.8% grade)", "site-1", "public_open", {"type": "LineString", "coordinates": [[-121.7395, 38.5442], [-121.7385, 38.5451], [-121.7378, 38.5462]]}),
        ("view-1", "viewpoint", "Pond Overlook Deck", "site-1", "public_open", {"type": "Point", "coordinates": [-121.7380, 38.5460]}),
        ("park-1", "parking", "Visitor Parking & Farm Stand", "site-1", "public_open", {"type": "Point", "coordinates": [-121.7398, 38.5440]}),
    ]
    for aid, atype, name, parent, access, geom in assets:
        conn.execute(
            "INSERT INTO assets (id, asset_type, name, parent_asset_id, guest_access, geojson) VALUES (?, ?, ?, ?, ?, ?)",
            (aid, atype, name, parent, access, json.dumps(geom) if geom else None),
        )
        if geom:
            layer_map = {
                "site": "parcels",
                "zone": "zones",
                "bed": "beds",
                "paddock": "paddocks",
                "structure": "biosecurity_buffers" if access == "biosecurity_restricted" else "structures",
                "trail": "trails",
                "viewpoint": "viewpoints",
                "parking": "structures",
            }
            upsert_gpkg_feature(
                gpkg_path,
                layer_map.get(atype, "structures"),
                feature_id=aid,
                name=name,
                geometry=geom,
                guest_access=access,
            )
    conn.commit()

    # Food crop plans + an active REI/PHI lockout on Bed A2
    create_crop_plan(conn, "bed-1", "Solanaceae", "Sungold Tomato", "2026-03-10", "2026-04-20", "2026-08-25", planned_yield_kg=180.0)
    create_crop_plan(conn, "bed-1", "Lamiaceae", "Genovese Basil", "2026-04-01", "2026-05-01", "2026-08-10", is_intercrop=True, planned_yield_kg=35.0)
    create_crop_plan(conn, "bed-2", "Brassicaceae", "Lacinato Kale", "2026-04-05", "2026-05-01", "2026-07-20", planned_yield_kg=110.0)
    create_crop_plan(conn, "bed-3", "Asteraceae", "Cafe au Lait Dahlia", "2026-04-12", "2026-05-10", "2026-09-15", planned_yield_kg=45.0)
    conn.execute(
        "INSERT INTO logs (id, log_type, asset_id, occurred_at, status, rei_until, phi_until, notes) "
        "VALUES ('log-rei-bed2', 'input', 'bed-2', '2026-06-01T07:00:00Z', 'done', '2026-06-03T07:00:00Z', '2026-06-08T07:00:00Z', 'Organic Spinosad foliar application')"
    )
    conn.commit()

    # Nursery benches + weekly allocations
    conn.execute("INSERT INTO nursery_benches VALUES ('bench-1', 240, 120)")
    conn.execute("INSERT INTO nursery_benches VALUES ('bench-2', 240, 120)")
    conn.commit()
    allocate_bench_space(conn, "bench-1", "72-cell-tray", 1400.0, 12, "2026-W18", "2026-W22")
    allocate_bench_space(conn, "bench-1", "10cm-pot", 900.0, 10, "2026-W21", "2026-W24")
    allocate_bench_space(conn, "bench-2", "50-cell-tray", 1400.0, 16, "2026-W19", "2026-W23")

    # Fiber 5-stage + 1-to-N decortication
    conn.execute(
        "INSERT INTO lots (id, tlc, domain, sku_or_taxon, stage, qty_remaining, unit, location_asset_id) "
        "VALUES ('lot-hemp-bale-1', 'FIB-HEMP-2026-01', 'fiber', 'Industrial Hemp Bast', 'HARVESTED_STALK', 120.0, 'kg', 'zone-b')"
    )
    conn.commit()
    advance_fiber_stage(conn, "lot-hemp-bale-1", "RETTING", retting_method="dew")
    advance_fiber_stage(conn, "lot-hemp-bale-1", "BALED_STORAGE", moisture_pct=13.4)
    decorticate_bale(
        conn,
        bale_lot_id="lot-hemp-bale-1",
        input_bale_weight_kg=120.0,
        bast_fiber_kg=33.6,
        tow_kg=14.4,
        hurd_kg=67.2,
        dust_loss_kg=4.2,
        moisture_pct=14.8,
    )

    # Livestock veterinary withdrawal + ADG history
    record_vet_treatment(
        conn,
        asset_id="steer-104",
        medicine_product="Flunixin Meglumine",
        medicine_batch_id="VET-2026-88",
        dose="12 mL IV",
        treated_at="2026-05-25",
        withdrawal_days=14,
    )

    # Mushroom M:N DAG + multi-flush BE%
    conn.execute(
        "INSERT INTO lots (id, tlc, domain, sku_or_taxon, stage, qty_remaining, unit, location_asset_id) "
        "VALUES ('lc-lionsmane', 'WOLS-LC-LM01', 'mushroom', 'Hericium erinaceus', 'LIQUID_CULTURE', 500, 'mL', 'lab-1')"
    )
    for j in range(1, 4):
        jid = f"jar-lm-{j}"
        conn.execute(
            "INSERT INTO lots (id, tlc, domain, sku_or_taxon, stage, qty_remaining, unit, location_asset_id) "
            "VALUES (?, ?, 'mushroom', 'Hericium erinaceus', 'GRAIN_SPAWN', 1.5, 'kg', 'lab-1')",
            (jid, f"WOLS-JAR-LM0{j}"),
        )
        add_lot_edge(conn, "lc-lionsmane", jid, 12.0, "mL", "inoculate")
        for b in range(1, 3):
            bid = f"blk-lm-{j}-{b}"
            conn.execute(
                "INSERT INTO lots (id, tlc, domain, sku_or_taxon, stage, qty_remaining, unit, location_asset_id) "
                "VALUES (?, ?, 'mushroom', 'Hericium erinaceus', 'FRUITING', 2.5, 'kg', 'lab-1')",
                (bid, f"WOLS-BLK-LM{j}{b}"),
            )
            add_lot_edge(conn, jid, bid, 0.35, "kg", "expand")
    conn.commit()
    register_specimen(
        conn,
        lot_id="blk-lm-1-1",
        dry_substrate_kg=1.0,
        wols_payload={
            "specimen_id": "WOLS-BLK-LM11",
            "stage": "FRUITING",
            "parents": ["WOLS-JAR-LM01"],
            "substrate_recipe": "Oak + Soy Hull 50/50",
            "clonalGeneration": 2,
        },
    )
    log_flush_harvest(conn, "blk-lm-1-1", 1, 0.62, "2026-05-18T08:00:00Z")
    log_flush_harvest(conn, "blk-lm-1-1", 2, 0.34, "2026-05-29T08:00:00Z")

    # CSA Shares + Agritourism Tour/U-Pick Inventory
    upsert_inventory_item(
        conn,
        item_id="csa-veg-w22",
        item_type="csa_share",
        focus_mode="production",
        sku="CSA-FULL-W22",
        title="Full Harvest Share",
        fulfillment_cycle="2026-W22",
        qty_total=25,
        unit_price_cents=4200,
        cutoff_at="2026-06-05T18:00:00+00:00",
    )
    upsert_inventory_item(
        conn,
        item_id="addon-eggs-w22",
        item_type="addon",
        focus_mode="production",
        sku="EGG-PASTURE-DZ",
        title="Pasture Eggs (Dozen)",
        fulfillment_cycle="2026-W22",
        qty_total=15,
        unit_price_cents=850,
        cutoff_at="2026-06-05T18:00:00+00:00",
    )
    upsert_inventory_item(
        conn,
        item_id="tour-sat-10am",
        item_type="tour_slot",
        focus_mode="agritourism",
        sku="TOUR-ORCHARD-SAT",
        title="Saturday Orchard & Tasting Tour",
        fulfillment_cycle="2026-W22",
        qty_total=24,
        unit_price_cents=2500,
        cutoff_at="2026-06-05T18:00:00+00:00",
        slot_start_at="2026-06-06T10:00:00Z",
        slot_end_at="2026-06-06T11:30:00Z",
    )
    upsert_inventory_item(
        conn,
        item_id="upick-sun-09am",
        item_type="upick_slot",
        focus_mode="agritourism",
        sku="UPICK-FLOWERS-SUN",
        title="Sunday Cut-Flower U-Pick",
        fulfillment_cycle="2026-W22",
        qty_total=20,
        unit_price_cents=1800,
        cutoff_at="2026-06-05T18:00:00+00:00",
        slot_start_at="2026-06-07T09:00:00Z",
        slot_end_at="2026-06-07T11:00:00Z",
    )
    r_demo = reserve_stock_atomic(
        conn,
        inventory_id="csa-veg-w22",
        member_id="mem-01",
        member_name="Elena Morales",
        depot="Farm Stand",
        qty=1,
        now_iso="2026-06-01T09:00:00+00:00",
        auto_confirm=True,
    )
    reserve_stock_atomic(
        conn,
        inventory_id="addon-eggs-w22",
        member_id="mem-01",
        member_name="Elena Morales",
        depot="Farm Stand",
        qty=1,
        now_iso="2026-06-01T09:01:00+00:00",
        auto_confirm=True,
    )
    apply_member_swap(conn, r_demo["id"], "Radishes", "Lion's Mane Mushrooms", now_iso="2026-06-01T09:05:00+00:00")
    reserve_stock_atomic(
        conn,
        inventory_id="tour-sat-10am",
        member_id="guest-01",
        member_name="Marcus Chen",
        depot="Visitor Parking",
        qty=4,
        now_iso="2026-06-01T10:00:00+00:00",
        auto_confirm=True,
    )

    # Seed one Production greenhouse & one Agritourism tasting pavilion into 3D property container
    gh_prop = plan_structure_from_prompt(
        conn,
        prompt_text="Place a 12m x 6m gothic-arch greenhouse with 3m eaves on Zone B south slope, oriented E-W, with rainwater catchment gutters and 4 nursery benches.",
        focus_mode="production",
        anchor_lat=38.5446,
        anchor_lon=-121.7405,
        models_dir=models_dir,
        gpkg_path=gpkg_path,
    )
    commit_approved_structure(conn, gh_prop, approved=True)

    pav_prop = plan_structure_from_prompt(
        conn,
        prompt_text="Place an 8m x 6m open timber tasting pavilion with wraparound shade deck overlooking the east pond, ADA access path from the parking lot, seating 32 guests.",
        focus_mode="agritourism",
        anchor_lat=38.5460,
        anchor_lon=-121.7380,
        models_dir=models_dir,
        gpkg_path=gpkg_path,
        ada_path_grade_pct=4.8,
    )
    commit_approved_structure(conn, pav_prop, approved=True)
