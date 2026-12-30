"""FastAPI REST & Dual-Mode API integration tests (M3 + M6 endpoints)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def test_dashboard_dual_modes_and_structure_hitl_flow(tmp_path: Path) -> None:
    app = create_app(
        db_path=tmp_path / "api.sqlite",
        gpkg_path=tmp_path / "property.gpkg",
        models_dir=tmp_path / "models",
    )
    client = TestClient(app)

    assert client.get("/health").status_code == 200

    prod = client.get("/api/dashboard?mode=production").json()
    assert prod["mode"] == "production"
    assert len(prod["production"]["crop_plans"]) >= 3
    assert len(prod["production"]["dag"]["nodes"]) >= 7
    assert len(prod["structures"]) >= 2

    agri = client.get("/api/dashboard?mode=agritourism").json()
    assert agri["mode"] == "agritourism"
    assert len(agri["agritourism"]["tour_slots"]) >= 2
    assert len(agri["agritourism"]["exclusion_alerts"]) >= 1

    # Single-prompt structure proposal -> HITL approval -> committed
    prop = client.post(
        "/api/structures/plan",
        json={
            "prompt_text": "Place a 10m x 5m propagation greenhouse with 3 benches",
            "focus_mode": "production",
            "anchor_lat": 38.5448,
            "anchor_lon": -121.7402,
        },
    )
    assert prop.status_code == 200
    design_id = prop.json()["design_id"]
    dec = client.post("/api/hitl/decision", json={"proposal_id": design_id, "approved": True})
    assert dec.status_code == 200
    assert dec.json()["committed"] is True

    # Mode-filtered KML export excludes biosecurity cleanroom in agritourism mode
    kml_agri = client.get("/api/gis/export?fmt=kml&mode=agritourism")
    assert kml_agri.status_code == 200
    assert "East Pond ADA Loop" in kml_agri.text
    assert "Sterile Mycology Cleanroom" not in kml_agri.text
