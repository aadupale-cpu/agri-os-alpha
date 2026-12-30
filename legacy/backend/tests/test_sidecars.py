"""Mission M4 verification suite: Mycodo/InfluxDB rollup, WOLS 1.5 QR + Zebra ZPL, MCP sidecar config."""

from __future__ import annotations

import json
from pathlib import Path

from app.db.connection import init_db
from app.sidecars.mycodo_rollup import ClimateThresholds, write_climate_rollup_log
from app.sidecars.zpl_wols import build_wols_1_5_payload, generate_zebra_zpl_label

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_mycodo_rollup_writes_single_aggregate_log() -> None:
    conn = init_db(":memory:")
    conn.execute("INSERT INTO assets (id, asset_type, name) VALUES ('fc-1', 'structure', 'Fruiting Tent 1')")
    conn.commit()

    # Simulate 60 readings from InfluxDB with 2 CO2 breaches
    readings = [
        {"timestamp": f"2026-06-01T10:{i:02d}:00Z", "temp_c": 18.0 + (i % 3) * 0.5, "rh_pct": 88.0, "co2_ppm": 900.0, "fae_cycle": 1 if i % 15 == 0 else 0}
        for i in range(58)
    ]
    readings.append({"timestamp": "2026-06-01T10:58:00Z", "temp_c": 19.0, "rh_pct": 89.0, "co2_ppm": 1450.0, "fae_cycle": 1})
    readings.append({"timestamp": "2026-06-01T10:59:00Z", "temp_c": 19.2, "rh_pct": 89.5, "co2_ppm": 1520.0, "fae_cycle": 1})

    res = write_climate_rollup_log(
        conn,
        asset_id="fc-1",
        window_end_iso="2026-06-01T11:00:00Z",
        readings=readings,
        thresholds=ClimateThresholds(co2_max_ppm=1200.0),
    )
    assert res["summary"]["sample_count"] == 60
    assert res["summary"]["breach_count"] == 2
    assert res["summary"]["fae_cycles"] == 6
    # Verify only ONE log row was written (never 60 raw points)
    log_count = conn.execute("SELECT COUNT(*) FROM logs WHERE log_type = 'climate_rollup'").fetchone()[0]
    assert log_count == 1


def test_wols_1_5_qr_and_zebra_zpl_generation() -> None:
    wols = build_wols_1_5_payload(
        specimen_id="WOLS-BLK-042",
        stage="FRUITING",
        parents=["WOLS-JAR-007"],
        substrate_recipe="Masters Mix 50/50",
        clonal_generation=2,
        species="Hericium erinaceus",
    )
    for req in ("specimen_id", "stage", "parents", "substrate_recipe", "clonalGeneration"):
        assert req in wols

    zpl = generate_zebra_zpl_label(wols)
    assert zpl.startswith("^XA")
    assert zpl.endswith("^XZ")
    assert "^MTT" in zpl  # thermal transfer mode for PP/PET + resin
    assert "^BQN,2,4" in zpl  # QR barcode command
    assert '"specimen_id":"WOLS-BLK-042"' in zpl


def test_external_mcp_sidecars_config_valid_and_isolated() -> None:
    cfg_path = REPO_ROOT / "config" / "mcp_sidecars.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    sidecars = cfg["sidecars"]
    assert set(sidecars.keys()) >= {"sculta", "pestmodels", "meistertracker"}
    assert sidecars["sculta"]["license"] == "GPL-3.0"
    assert "isolated" in sidecars["sculta"]["boundary"]
    assert "127.0.0.1" in sidecars["meistertracker"]["url"]
