"""Mission M6 verification suite: Headless CAD, OGC GeoPackage <-> KML/GeoJSON roundtrip, Dual-Mode structures."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.db.connection import init_db
from app.modules.structures import (
    ADAGradeViolationError,
    BiosecurityExclusionError,
    SetbackViolationError,
    commit_approved_structure,
    plan_structure_from_prompt,
)
from app.sidecars.gis_bridge import (
    export_geojson,
    export_kml,
    import_geojson,
    import_kml,
    init_property_gpkg,
    read_gpkg_features,
    upsert_gpkg_feature,
)


def test_production_single_prompt_greenhouse_stats_and_artifacts(tmp_path: Path) -> None:
    conn = init_db(":memory:")
    gpkg = tmp_path / "property.gpkg"
    models_dir = tmp_path / "models"

    proposal = plan_structure_from_prompt(
        conn,
        prompt_text="Place a 12m x 6m gothic-arch greenhouse with 3m eaves on Zone B south slope, oriented E-W, with rainwater catchment gutters and 4 nursery benches.",
        focus_mode="production",
        anchor_lat=38.5449,
        anchor_lon=-121.7405,
        models_dir=models_dir,
        gpkg_path=gpkg,
        annual_rainfall_mm=1000.0,
        force_defect_once=True,  # Verifies automatic repair retry recovers watertight mesh
    )
    assert proposal["status"] == "pending_hitl_approval"
    assert proposal["watertight_ok"] is True
    assert Path(proposal["glb_path"]).is_file()
    assert Path(proposal["glb_path"]).read_bytes()[:4] == b"glTF"
    assert Path(proposal["step_path"]).is_file()
    assert Path(proposal["preview_png_path"]).is_file()

    stats = proposal["stats"]
    assert stats["shared"]["footprint_m2"] == 72.0
    assert stats["shared"]["rainwater_L_yr"] > 50000.0
    assert stats["production"]["nursery_bench_count"] == 4
    assert len(stats["bom"]) >= 4

    # Not persisted until HITL approval
    assert conn.execute("SELECT COUNT(*) FROM structure_designs").fetchone()[0] == 0
    committed = commit_approved_structure(conn, proposal, approved=True)
    assert committed["committed"] is True
    assert conn.execute("SELECT COUNT(*) FROM structure_designs").fetchone()[0] == 1


def test_agritourism_pavilion_stats_and_rei_biosecurity_blocking(tmp_path: Path) -> None:
    conn = init_db(":memory:")
    gpkg = tmp_path / "property.gpkg"
    models_dir = tmp_path / "models"

    # Create a biosecurity_restricted mushroom cleanroom + an active REI spray zone nearby
    conn.execute(
        "INSERT INTO assets (id, asset_type, name, guest_access, geojson) VALUES (?, ?, ?, ?, ?)",
        (
            "bed-sprayed",
            "bed",
            "South Orchard Block",
            "staff_only",
            json.dumps({"type": "Point", "coordinates": [-121.7400, 38.5450]}),
        ),
    )
    conn.execute(
        "INSERT INTO logs (id, log_type, asset_id, occurred_at, status, rei_until, phi_until) "
        "VALUES ('spray-rei-1', 'input', 'bed-sprayed', '2026-06-01T08:00:00Z', 'done', '2026-06-03T08:00:00Z', '2026-06-10T08:00:00Z')"
    )
    conn.commit()

    prompt = "Place an 8m x 6m open timber tasting pavilion with wraparound shade deck overlooking the east pond, ADA access path from the parking lot, seating 32 guests."

    # Placement inside active REI buffer (< 30m away) MUST fail closed
    with pytest.raises(BiosecurityExclusionError):
        plan_structure_from_prompt(
            conn,
            prompt_text=prompt,
            focus_mode="agritourism",
            anchor_lat=38.54505,
            anchor_lon=-121.74005,
            models_dir=models_dir,
            gpkg_path=gpkg,
            as_of="2026-06-01T12:00:00Z",
        )

    # Steep ADA path > 8% MUST fail closed
    with pytest.raises(ADAGradeViolationError):
        plan_structure_from_prompt(
            conn,
            prompt_text=prompt,
            focus_mode="agritourism",
            anchor_lat=38.5470,
            anchor_lon=-121.7380,
            models_dir=models_dir,
            gpkg_path=gpkg,
            ada_path_grade_pct=11.5,
        )

    # Setback violation MUST fail closed
    with pytest.raises(SetbackViolationError):
        plan_structure_from_prompt(
            conn,
            prompt_text=prompt,
            focus_mode="agritourism",
            anchor_lat=38.5470,
            anchor_lon=-121.7380,
            models_dir=models_dir,
            gpkg_path=gpkg,
            setback_clearance_m=1.2,
        )

    # Safe placement well outside buffer succeeds with Agritourism stats
    proposal = plan_structure_from_prompt(
        conn,
        prompt_text=prompt,
        focus_mode="agritourism",
        anchor_lat=38.5470,
        anchor_lon=-121.7380,
        models_dir=models_dir,
        gpkg_path=gpkg,
        as_of="2026-06-01T12:00:00Z",
        ada_path_grade_pct=5.2,
    )
    agri = proposal["stats"]["agritourism"]
    assert agri["guest_capacity"] == 32
    assert agri["ada_compliant"] is True
    assert agri["shaded_area_m2"] > 48.0
    assert agri["biosecurity_buffer_clearance_m"] >= 30.0


def test_geopackage_kml_and_geojson_roundtrip_zero_coordinate_drift(tmp_path: Path) -> None:
    gpkg1 = init_property_gpkg(tmp_path / "source.gpkg")
    trail_coords = [[-121.74123456, 38.54412345], [-121.74011111, 38.54522222]]
    upsert_gpkg_feature(
        gpkg1,
        "trails",
        feature_id="trail-pond",
        name="East Pond ADA Trail",
        geometry={"type": "LineString", "coordinates": trail_coords},
        guest_access="public_open",
    )
    upsert_gpkg_feature(
        gpkg1,
        "biosecurity_buffers",
        feature_id="cleanroom-1",
        name="Mushroom Lab Cleanroom",
        geometry={"type": "Point", "coordinates": [-121.742, 38.544]},
        guest_access="biosecurity_restricted",
    )

    # Agritourism KML export excludes biosecurity_restricted features
    visitor_kml = export_kml(gpkg1, tmp_path / "visitor.kml", mode_filter="agritourism")
    assert "East Pond ADA Trail" in visitor_kml.read_text(encoding="utf-8")
    assert "Mushroom Lab Cleanroom" not in visitor_kml.read_text(encoding="utf-8")

    # Full KML round-trip has zero coordinate drift
    full_kml = export_kml(gpkg1, tmp_path / "full.kml")
    gpkg2 = init_property_gpkg(tmp_path / "reimported_kml.gpkg")
    imported_count = import_kml(gpkg2, full_kml)
    assert imported_count == 2
    re_trails = read_gpkg_features(gpkg2, layers=["trails"])
    assert len(re_trails) == 1
    assert re_trails[0]["geometry"]["coordinates"] == trail_coords

    # GeoJSON round-trip has zero coordinate drift
    gj = export_geojson(gpkg1, tmp_path / "full.geojson")
    gpkg3 = init_property_gpkg(tmp_path / "reimported_gj.gpkg")
    assert import_geojson(gpkg3, gj) == 2
    re_gj_trails = read_gpkg_features(gpkg3, layers=["trails"])
    assert re_gj_trails[0]["geometry"]["coordinates"] == trail_coords
