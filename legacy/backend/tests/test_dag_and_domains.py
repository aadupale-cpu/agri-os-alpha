"""Mission M1 verification suite: SQLite schema, M:N lot_edges DAG, and all 5 domain scenarios."""

from __future__ import annotations

import pytest

from app.db.connection import init_db
from app.db.dag import CycleError, MassBalanceError, add_lot_edge, trace_downstream, trace_upstream
from app.modules.crops import BedOverlapError, PHIViolationError, create_crop_plan, log_harvest
from app.modules.fiber import MoistureGateError, advance_fiber_stage, decorticate_bale
from app.modules.livestock import (
    WithdrawalLockError,
    assert_sale_or_slaughter_allowed,
    compute_adg,
    merge_animal_product_lots,
    record_vet_treatment,
)
from app.modules.mycology import (
    flag_contamination_and_trace,
    log_flush_harvest,
    register_specimen,
)
from app.modules.nursery import (
    BenchCapacityExceededError,
    allocate_bench_space,
    compute_weekly_bench_occupancy,
    reconcile,
)


def test_schema_pragmas_and_dual_mode_constraints() -> None:
    conn = init_db(":memory:")
    fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
    assert fk == 1
    # Verify trail/viewpoint/hospitality assets and guest_access constraint
    conn.execute(
        "INSERT INTO assets (id, asset_type, name, guest_access) VALUES ('trail-1', 'trail', 'Pond Loop', 'public_open')"
    )
    conn.execute(
        "INSERT INTO assets (id, asset_type, name, guest_access) VALUES ('hosp-1', 'hospitality', 'Tasting Pavilion', 'public_open')"
    )
    conn.commit()
    count = conn.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
    assert count == 2


def test_scenario_1_mushroom_lc_to_jars_to_blocks_and_contamination_trace() -> None:
    """Scenario (1): 1 LC -> 12 grain jars -> 40 blocks split + contamination root-cause query + BE%."""
    conn = init_db(":memory:")
    conn.execute(
        "INSERT INTO lots (id, tlc, domain, sku_or_taxon, stage, qty_remaining, unit) "
        "VALUES ('lc-1', 'WOLS-LC-001', 'mushroom', 'Hericium erinaceus', 'LIQUID_CULTURE', 1000, 'mL')"
    )
    # 1 LC -> 12 grain jars
    jar_ids = []
    for i in range(1, 13):
        jid = f"jar-{i:02d}"
        jar_ids.append(jid)
        conn.execute(
            "INSERT INTO lots (id, tlc, domain, sku_or_taxon, stage, qty_remaining, unit) "
            "VALUES (?, ?, 'mushroom', 'Hericium erinaceus', 'GRAIN_SPAWN', 1.5, 'kg')",
            (jid, f"WOLS-JAR-{i:03d}"),
        )
        add_lot_edge(conn, "lc-1", jid, 10.0, "mL", "inoculate")

    # 12 grain jars -> 40 fruiting blocks
    block_ids = []
    for b in range(1, 41):
        bid = f"blk-{b:02d}"
        block_ids.append(bid)
        parent_jar = jar_ids[(b - 1) % 12]
        conn.execute(
            "INSERT INTO lots (id, tlc, domain, sku_or_taxon, stage, qty_remaining, unit) "
            "VALUES (?, ?, 'mushroom', 'Hericium erinaceus', 'FRUITING', 2.5, 'kg')",
            (bid, f"WOLS-BLK-{b:03d}"),
        )
        add_lot_edge(conn, parent_jar, bid, 0.3, "kg", "expand")

    # Verify cycle detection blocks edge back to LC
    with pytest.raises(CycleError):
        add_lot_edge(conn, "blk-01", "lc-1", 1.0, "kg", "clone")

    # Register specimen on blk-01 and compute multi-flush BE%
    register_specimen(
        conn,
        lot_id="blk-01",
        dry_substrate_kg=1.0,
        wols_payload={
            "specimen_id": "WOLS-BLK-001",
            "stage": "FRUITING",
            "parents": ["WOLS-JAR-001"],
            "substrate_recipe": "Masters Mix 50/50",
            "clonalGeneration": 2,
        },
    )
    log_flush_harvest(conn, "blk-01", flush_number=1, fresh_harvest_kg=0.65, occurred_at="2026-05-01T08:00:00Z")
    be = log_flush_harvest(conn, "blk-01", flush_number=2, fresh_harvest_kg=0.35, occurred_at="2026-05-12T08:00:00Z")
    assert be["be_pct"] == 100.0
    assert be["flush_count"] == 2

    # Flag contamination on blk-01 -> trace root cause back to jar-01 and lc-1 + siblings
    report = flag_contamination_and_trace(conn, "blk-01")
    ancestor_ids = {a["lot_id"] for a in report["upstream_root_causes"]}
    assert "jar-01" in ancestor_ids
    assert "lc-1" in ancestor_ids
    # blk-13, blk-25, blk-37 also share jar-01
    sibling_ids = {s["lot_id"] for s in report["sibling_lots_at_risk"]}
    assert {"blk-13", "blk-25", "blk-37"} == sibling_ids
    # Downstream recall from lc-1 finds all 12 jars + 40 blocks = 52 descendants
    assert len(trace_downstream(conn, "lc-1")) == 52


def test_scenario_2_three_coop_egg_merge_into_fsma_tlc_lot() -> None:
    """Scenario (2): 3-coop egg merge into 1 FSMA TLC lot."""
    conn = init_db(":memory:")
    source_lots = []
    for i in range(1, 4):
        conn.execute(
            "INSERT INTO assets (id, asset_type, name) VALUES (?, 'group', ?)",
            (f"coop-{i}", f"Layer Coop {i}"),
        )
        lid = f"egg-coop-{i}"
        source_lots.append(lid)
        conn.execute(
            "INSERT INTO lots (id, tlc, domain, sku_or_taxon, stage, qty_remaining, unit, location_asset_id) "
            "VALUES (?, ?, 'livestock_product', 'Pasture Eggs', 'COLLECTED', ?, 'dozen', ?)",
            (lid, f"COOP-{i}-20260501", 10.0 * i, f"coop-{i}"),
        )
    conn.commit()

    merged = merge_animal_product_lots(
        conn,
        source_lot_ids=source_lots,
        tlc="FSMA-EGG-20260501-A",
        sku_or_taxon="Pasture Eggs Grade A",
        unit="dozen",
        event_date="2026-05-01",
    )
    assert merged["qty_total"] == 60.0
    ancestors = trace_upstream(conn, merged["lot_id"])
    assert {a["lot_id"] for a in ancestors} == set(source_lots)


def test_scenario_3_livestock_withdrawal_lock_and_adg() -> None:
    """Scenario (3): Livestock withdrawal lock rejecting sale before withdrawal_end_date + ADG."""
    conn = init_db(":memory:")
    conn.execute("INSERT INTO assets (id, asset_type, name) VALUES ('steer-42', 'animal', 'Steer #42')")
    conn.commit()

    assert compute_adg(250.0, 295.0, 30.0) == 1.5

    trt = record_vet_treatment(
        conn,
        asset_id="steer-42",
        medicine_product="Oxytetracycline",
        medicine_batch_id="BATCH-991",
        dose="10 mL IM",
        treated_at="2026-05-01",
        withdrawal_days=28,
    )
    assert trt["withdrawal_end_date"] == "2026-05-29"

    # Hard block before and on withdrawal_end_date
    with pytest.raises(WithdrawalLockError):
        assert_sale_or_slaughter_allowed(conn, "steer-42", "2026-05-15")
    with pytest.raises(WithdrawalLockError):
        assert_sale_or_slaughter_allowed(conn, "steer-42", "2026-05-29")

    # Allowed strictly after withdrawal_end_date
    assert_sale_or_slaughter_allowed(conn, "steer-42", "2026-05-30")


def test_scenario_4_fiber_decortication_mass_balance_and_moisture_gates() -> None:
    """Scenario (4): Bast fiber 5-stage state machine, moisture gates, and 1-to-N mass balance."""
    conn = init_db(":memory:")
    conn.execute(
        "INSERT INTO lots (id, tlc, domain, sku_or_taxon, stage, qty_remaining, unit) "
        "VALUES ('bale-1', 'FIB-BALE-001', 'fiber', 'Hemp Bast', 'HARVESTED_STALK', 100.0, 'kg')"
    )
    conn.commit()

    advance_fiber_stage(conn, "bale-1", "RETTING", retting_method="dew")
    # Block baling at 16.5% (> 14.0%)
    with pytest.raises(MoistureGateError):
        advance_fiber_stage(conn, "bale-1", "BALED_STORAGE", moisture_pct=16.5)

    # Succeed at 13.2% (within 12-14% safe storage)
    advance_fiber_stage(conn, "bale-1", "BALED_STORAGE", moisture_pct=13.2)

    # Reject out-of-tolerance mass balance (>2% error)
    with pytest.raises(MassBalanceError):
        decorticate_bale(
            conn,
            bale_lot_id="bale-1",
            input_bale_weight_kg=100.0,
            bast_fiber_kg=25.0,
            tow_kg=10.0,
            hurd_kg=50.0,
            dust_loss_kg=5.0,  # sums to 90.0 -> 10% error
            moisture_pct=15.0,
        )

    # Valid 1-to-N mass balance within 2% tolerance (sums to 99.5 kg -> 0.5% error)
    res = decorticate_bale(
        conn,
        bale_lot_id="bale-1",
        input_bale_weight_kg=100.0,
        bast_fiber_kg=28.0,
        tow_kg=12.0,
        hurd_kg=55.5,
        dust_loss_kg=4.0,
        moisture_pct=15.0,
    )
    assert res["mass_balance"]["within_tolerance"] is True
    assert res["moisture_warning"] is None
    assert set(res["child_lots"].keys()) == {"bast_fiber", "tow", "hurd", "dust_loss"}


def test_scenario_5_ornamental_bench_peak_overlap_and_crops_phi() -> None:
    """Scenario (5): Ornamental bench peak overlap + cut-flower reconciliation + crop bed overlap & PHI."""
    conn = init_db(":memory:")
    conn.execute("INSERT INTO assets (id, asset_type, name) VALUES ('bench-1', 'bench', 'Prop Bench A')")
    conn.execute(
        "INSERT INTO nursery_benches (asset_id, usable_length_cm, usable_width_cm) VALUES ('bench-1', 200, 100)"
    )  # 20,000 cm2
    conn.execute("INSERT INTO assets (id, asset_type, name) VALUES ('bed-1', 'bed', 'Market Bed 1')")
    conn.commit()

    # 12 trays * 1000 cm2 = 12,000 cm2 in W10..W14
    allocate_bench_space(conn, "bench-1", "72-cell-tray", 1000.0, 12, "2026-W10", "2026-W14")
    # Potting-on overlap in W13..W16 with 10 pots * 900 cm2 = 9,000 cm2 -> W13/W14 = 21,000 > 20,000 -> BLOCKED
    with pytest.raises(BenchCapacityExceededError):
        allocate_bench_space(conn, "bench-1", "10cm-pot", 900.0, 10, "2026-W13", "2026-W16")

    # 8 pots * 900 = 7,200 cm2 -> W13/W14 = 19,200 cm2 (96%) -> OK
    res = allocate_bench_space(conn, "bench-1", "10cm-pot", 900.0, 8, "2026-W13", "2026-W16")
    assert res["peak_occupancy_pct"] == 96.0
    weekly = compute_weekly_bench_occupancy(conn, "bench-1")
    assert max(w.occupancy_pct for w in weekly) == 96.0

    rec = reconcile({"dahlia": 120, "zinnia": 80}, {"dahlia": 100, "zinnia": 110})
    assert rec["surplus_pool"] == {"dahlia": 20}
    assert rec["shortfall_buy_in"] == {"zinnia": 30}

    # Crop bed overlap & PHI check
    create_crop_plan(conn, "bed-1", "Solanaceae", "Sungold", "2026-03-01", "2026-04-15", "2026-08-30")
    with pytest.raises(BedOverlapError):
        create_crop_plan(conn, "bed-1", "Brassicaceae", "Kale", "2026-05-01", "2026-06-01", "2026-07-15")
    # Companion/intercrop explicitly allowed
    intercrop = create_crop_plan(
        conn, "bed-1", "Lamiaceae", "Basil", "2026-04-01", "2026-05-01", "2026-08-01", is_intercrop=True
    )
    assert intercrop["is_intercrop"] is True

    # Spray log with PHI until 2026-06-10 -> blocks harvest on 2026-06-08
    conn.execute(
        "INSERT INTO logs (id, log_type, asset_id, occurred_at, status, rei_until, phi_until) "
        "VALUES ('spray-1', 'input', 'bed-1', '2026-06-03', 'done', '2026-06-05', '2026-06-10')"
    )
    conn.commit()
    with pytest.raises(PHIViolationError):
        log_harvest(conn, "bed-1", "2026-06-08", 12.5)
    assert log_harvest(conn, "bed-1", "2026-06-11", 12.5).startswith("log-")
