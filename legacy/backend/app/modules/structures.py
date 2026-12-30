"""Single-prompt Dual-Mode Structure Planner & Deterministic Mode-Aware Stats Engine (SPEC.md Sec 9.3)."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from app.modules.crops import get_active_rei_phi_lockouts
from app.sidecars.cad_bridge import CADBuildError, build_parametric_structure, select_cad_engine
from app.sidecars.gis_bridge import haversine_meters, upsert_gpkg_feature

DIM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*m?\s*[x×]\s*(\d+(?:\.\d+)?)\s*m?", re.IGNORECASE)
EAVES_RE = re.compile(r"(\d+(?:\.\d+)?)\s*m\s*(?:eaves?|tall|high)", re.IGNORECASE)
BENCH_RE = re.compile(r"(\d+)\s*(?:nursery\s+)?bench(?:es)?", re.IGNORECASE)
GUEST_RE = re.compile(r"(?:seating|seats|for|capacity)\s*(\d+)\s*guests?", re.IGNORECASE)


class StructurePlacementError(ValueError):
    """Base error for structure design and placement invariant violations."""


class BiosecurityExclusionError(StructurePlacementError):
    """Raised when an Agritourism placement intersects an active REI or biosecurity/quarantine buffer."""


class SetbackViolationError(StructurePlacementError):
    """Raised when a structure violates parcel boundary setback requirements."""


class ADAGradeViolationError(StructurePlacementError):
    """Raised when an Agritourism accessible path exceeds the 8.0% ADA grade limit."""


def parse_structure_prompt(prompt_text: str, focus_mode: str) -> dict[str, Any]:
    """Deterministically extract structure dimensions, kind, orientation, and mode hints from a prompt."""
    low = prompt_text.lower()
    dim_m = DIM_RE.search(prompt_text)
    length_m = float(dim_m.group(1)) if dim_m else (12.0 if focus_mode == "production" else 8.0)
    width_m = float(dim_m.group(2)) if dim_m else 6.0

    eaves_m = EAVES_RE.search(prompt_text)
    eave_height_m = float(eaves_m.group(1)) if eaves_m else 3.0

    if "pavilion" in low:
        kind = "tasting_pavilion"
    elif "cabin" in low or "glamping" in low:
        kind = "guest_cabin"
    elif "greenhouse" in low or "hoop" in low:
        kind = "greenhouse"
    elif "barn" in low:
        kind = "barn"
    else:
        kind = "hospitality_structure" if focus_mode == "agritourism" else "production_structure"

    azimuth_deg = 90.0 if ("e-w" in low or "e–w" in low or "east-west" in low) else 0.0
    bench_m = BENCH_RE.search(prompt_text)
    bench_count = int(bench_m.group(1)) if bench_m else max(1, int((length_m * width_m) // 16))

    guest_m = GUEST_RE.search(prompt_text)
    guest_capacity = int(guest_m.group(1)) if guest_m else (max(8, int((length_m * width_m) // 1.5)) if focus_mode != "production" else 0)

    has_shade_deck = "shade" in low or "deck" in low or "wraparound" in low or kind == "tasting_pavilion"
    has_ada_path = "ada" in low or focus_mode == "agritourism"

    return {
        "structure_kind": kind,
        "length_m": length_m,
        "width_m": width_m,
        "eave_height_m": eave_height_m,
        "roof_peak_m": round(width_m * 0.25, 2),
        "azimuth_deg": azimuth_deg,
        "requested_benches": bench_count,
        "requested_guest_capacity": guest_capacity,
        "has_shade_deck": has_shade_deck,
        "has_ada_path": has_ada_path,
    }


def _check_agritourism_exclusions(
    conn: sqlite3.Connection,
    anchor_lat: float,
    anchor_lon: float,
    as_of: str,
    min_buffer_m: float = 30.0,
) -> float:
    """Verify Agritourism placement clears all active REI spray zones and biosecurity_restricted assets."""
    nearest_m = 999.0

    # 1. Check biosecurity_restricted assets with GeoJSON Point coordinates
    restricted_assets = conn.execute(
        "SELECT id, name, geojson FROM assets WHERE guest_access = 'biosecurity_restricted' AND is_active = 1"
    ).fetchall()
    for a in restricted_assets:
        if not a["geojson"]:
            continue
        geom = json.loads(a["geojson"])
        if geom.get("type") == "Point" and len(geom.get("coordinates", [])) >= 2:
            lon, lat = float(geom["coordinates"][0]), float(geom["coordinates"][1])
            dist = haversine_meters(anchor_lat, anchor_lon, lat, lon)
            nearest_m = min(nearest_m, dist)
            if dist < min_buffer_m:
                raise BiosecurityExclusionError(
                    f"Agritourism placement blocked: {dist:.1f}m from biosecurity_restricted asset "
                    f"'{a['name']}' (minimum buffer {min_buffer_m:.1f}m)"
                )

    # 2. Check active REI spray lockouts
    active_reis = get_active_rei_phi_lockouts(conn, as_of=as_of)
    for lockout in active_reis:
        if not lockout.get("rei_until") or lockout["rei_until"] <= as_of:
            continue
        if not lockout.get("geojson"):
            continue
        geom = json.loads(lockout["geojson"])
        if geom.get("type") == "Point" and len(geom.get("coordinates", [])) >= 2:
            lon, lat = float(geom["coordinates"][0]), float(geom["coordinates"][1])
            dist = haversine_meters(anchor_lat, anchor_lon, lat, lon)
            nearest_m = min(nearest_m, dist)
            if dist < min_buffer_m:
                raise BiosecurityExclusionError(
                    f"Agritourism placement blocked: {dist:.1f}m from active REI spray zone "
                    f"'{lockout['asset_name']}' (active until {lockout['rei_until']})"
                )

    return round(nearest_m, 2)


def compute_mode_aware_stats(
    *,
    parsed: dict[str, Any],
    focus_mode: str,
    annual_rainfall_mm: float,
    slope_pct: float,
    setback_clearance_m: float,
    ada_path_grade_pct: float,
    biosecurity_buffer_clearance_m: float,
) -> dict[str, Any]:
    """Deterministically compute shared + Production / Agritourism structure stats & BOM (SPEC.md Sec 9.3)."""
    length = parsed["length_m"]
    width = parsed["width_m"]
    eave = parsed["eave_height_m"]
    peak = parsed["roof_peak_m"]

    footprint_m2 = round(length * width, 2)
    usable_area_m2 = round(footprint_m2 * 0.88, 2)
    volume_m3 = round(footprint_m2 * (eave + 0.5 * peak), 2)
    rafter_slope_len = math.hypot(width / 2.0, peak)
    roof_catchment_m2 = round(length * (2.0 * rafter_slope_len), 2)
    # Authoritative formula from SPEC.md Section 3:
    rainwater_l_yr = round(roof_catchment_m2 * annual_rainfall_mm * 0.85, 2)

    shared = {
        "footprint_m2": footprint_m2,
        "usable_area_m2": usable_area_m2,
        "volume_m3": volume_m3,
        "roof_catchment_m2": roof_catchment_m2,
        "rainwater_L_yr": rainwater_l_yr,
        "slope_pct": slope_pct,
        "setback_clearance_m": setback_clearance_m,
        "azimuth_deg": parsed["azimuth_deg"],
    }

    bom = [
        {"item": "Primary Structural Frame (Galvanized Steel / Timber)", "qty": math.ceil(length / 2.0) + 1, "unit": "bents"},
        {"item": "Roof Glazing / Cladding Panels", "qty": math.ceil(roof_catchment_m2), "unit": "m2"},
        {"item": "Rainwater Gutters & First-Flush Diverter", "qty": round(length * 2.0, 1), "unit": "linear_m"},
        {"item": "Foundation Piers / Footings", "qty": (math.ceil(length / 2.0) + 1) * 2, "unit": "piers"},
    ]

    mode_stats: dict[str, Any] = {}
    if focus_mode in ("production", "hybrid"):
        benches = parsed["requested_benches"]
        mode_stats["production"] = {
            "nursery_bench_count": benches,
            "crop_bed_linear_m": round(length * max(1, int(width // 1.5)), 1),
            "mushroom_rack_count": max(2, int(usable_area_m2 // 6.0)),
            "livestock_head_capacity": max(0, int(usable_area_m2 // 4.5)) if parsed["structure_kind"] == "barn" else 0,
            "projected_seasonal_output_kg": round(usable_area_m2 * 14.5, 1),
        }
        bom.append({"item": "Rolling Nursery Benches (2.0m x 1.0m)", "qty": benches, "unit": "units"})

    if focus_mode in ("agritourism", "hybrid"):
        guests = parsed["requested_guest_capacity"]
        shaded_area_m2 = round(footprint_m2 * (1.25 if parsed["has_shade_deck"] else 1.0), 2)
        shaded_deck_ratio = round(shaded_area_m2 / footprint_m2, 2)
        parking_spaces = max(2, math.ceil(guests / 2.5))
        mode_stats["agritourism"] = {
            "guest_capacity": guests,
            "ada_path_grade_pct": ada_path_grade_pct,
            "ada_compliant": ada_path_grade_pct <= 8.0,
            "shaded_area_m2": shaded_area_m2,
            "shaded_deck_ratio": shaded_deck_ratio,
            "parking_spaces_required": parking_spaces,
            "biosecurity_buffer_clearance_m": biosecurity_buffer_clearance_m,
            "daily_hospitality_throughput": guests * 3,
        }
        bom.append({"item": "Hospitality Seating & Timber Decking", "qty": guests, "unit": "seats"})
        bom.append({"item": "ADA Compacted Aggregate Access Path", "qty": round(max(12.0, length * 1.5), 1), "unit": "linear_m"})

    return {
        "focus_mode": focus_mode,
        "structure_kind": parsed["structure_kind"],
        "shared": shared,
        **mode_stats,
        "bom": bom,
    }


def plan_structure_from_prompt(
    conn: sqlite3.Connection,
    *,
    prompt_text: str,
    focus_mode: str,
    anchor_lat: float,
    anchor_lon: float,
    models_dir: Path | str,
    gpkg_path: Path | str,
    as_of: str = "2026-06-01T12:00:00Z",
    annual_rainfall_mm: float = 950.0,
    slope_pct: float = 4.0,
    setback_clearance_m: float = 6.0,
    min_setback_m: float = 3.0,
    ada_path_grade_pct: float = 5.0,
    cad_engine: str | None = None,
    force_defect_once: bool = False,
) -> dict[str, Any]:
    """Run single-prompt spatial checks -> CAD build (w/ <=2 repair retries) -> stats -> HITL payload."""
    if focus_mode not in ("production", "agritourism", "hybrid"):
        raise StructurePlacementError(f"Invalid focus_mode '{focus_mode}'")
    if setback_clearance_m < min_setback_m:
        raise SetbackViolationError(
            f"Parcel setback violation: {setback_clearance_m:.1f}m < minimum {min_setback_m:.1f}m"
        )

    biosecurity_clearance = 999.0
    if focus_mode in ("agritourism", "hybrid"):
        if ada_path_grade_pct > 8.0:
            raise ADAGradeViolationError(
                f"ADA guest path grade {ada_path_grade_pct:.1f}% exceeds mandatory 8.0% maximum"
            )
        biosecurity_clearance = _check_agritourism_exclusions(conn, anchor_lat, anchor_lon, as_of=as_of)

    parsed = parse_structure_prompt(prompt_text, focus_mode)
    engine = select_cad_engine(cad_engine)
    design_id = f"struct-{uuid.uuid4().hex[:10]}"

    # Parametric build & watertight verification with up to MAX_REPEATS = 2 automatic script repairs
    artifact = None
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            artifact = build_parametric_structure(
                design_id=design_id,
                structure_kind=parsed["structure_kind"],
                length_m=parsed["length_m"],
                width_m=parsed["width_m"],
                eave_height_m=parsed["eave_height_m"],
                roof_peak_m=parsed["roof_peak_m"],
                output_dir=models_dir,
                cad_engine=engine,
                force_defect_for_test=(force_defect_once and attempt == 0),
            )
            break
        except CADBuildError as exc:
            last_err = exc
    if artifact is None:
        raise CADBuildError(f"CAD synthesis failed after repairs: {last_err}")

    stats = compute_mode_aware_stats(
        parsed=parsed,
        focus_mode=focus_mode,
        annual_rainfall_mm=annual_rainfall_mm,
        slope_pct=slope_pct,
        setback_clearance_m=setback_clearance_m,
        ada_path_grade_pct=ada_path_grade_pct,
        biosecurity_buffer_clearance_m=biosecurity_clearance,
    )

    proposal = {
        "design_id": design_id,
        "status": "pending_hitl_approval",
        "hitl_interrupt": {
            "type": "hitl_approval_required",
            "tool_name": "commit_structure_to_property",
            "design_id": design_id,
            "focus_mode": focus_mode,
            "message": f"Approve placing {parsed['structure_kind']} ({parsed['length_m']}m x {parsed['width_m']}m) at ({anchor_lat:.5f}, {anchor_lon:.5f})?",
        },
        "focus_mode": focus_mode,
        "prompt_text": prompt_text,
        "cad_engine": artifact.cad_engine,
        "source_script": artifact.source_script,
        "glb_path": artifact.glb_path,
        "step_path": artifact.step_path,
        "ifc_path": artifact.ifc_path,
        "preview_png_path": artifact.preview_png_path,
        "anchor_lat": anchor_lat,
        "anchor_lon": anchor_lon,
        "azimuth_deg": parsed["azimuth_deg"],
        "watertight_ok": artifact.watertight_ok,
        "stats": stats,
        "gpkg_path": str(gpkg_path),
    }
    return proposal


def commit_approved_structure(
    conn: sqlite3.Connection,
    proposal: dict[str, Any],
    *,
    approved: bool,
) -> dict[str, Any]:
    """Persist approved structure to SQLite (assets + structure_designs) and gis/property.gpkg."""
    if not approved:
        return {"committed": False, "design_id": proposal["design_id"], "reason": "rejected_by_operator"}
    if not proposal.get("watertight_ok"):
        raise CADBuildError("Cannot commit non-watertight CAD structure")

    stats = proposal["stats"]
    shared = stats["shared"]
    focus_mode = proposal["focus_mode"]
    asset_type = "hospitality" if focus_mode == "agritourism" else "structure"
    guest_access = "public_open" if focus_mode in ("agritourism", "hybrid") else "staff_only"
    asset_id = f"asset-{proposal['design_id']}"
    geom = {"type": "Point", "coordinates": [proposal["anchor_lon"], proposal["anchor_lat"]]}

    conn.execute(
        """
        INSERT INTO assets (id, asset_type, name, guest_access, geojson, metadata_json)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            asset_id,
            asset_type,
            f"{stats['structure_kind'].replace('_', ' ').title()} ({proposal['design_id']})",
            guest_access,
            json.dumps(geom),
            json.dumps({"focus_mode": focus_mode, "design_id": proposal["design_id"]}),
        ),
    )
    guest_cap = int((stats.get("agritourism") or {}).get("guest_capacity", 0))
    conn.execute(
        """
        INSERT INTO structure_designs (
            id, asset_id, focus_mode, prompt_text, cad_engine, source_script,
            glb_path, step_path, ifc_path, preview_png_path,
            anchor_lat, anchor_lon, azimuth_deg,
            footprint_m2, usable_area_m2, volume_m3,
            roof_catchment_m2, guest_capacity, watertight_ok, stats_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
        """,
        (
            proposal["design_id"],
            asset_id,
            focus_mode,
            proposal["prompt_text"],
            proposal["cad_engine"],
            proposal["source_script"],
            proposal["glb_path"],
            proposal["step_path"],
            proposal["ifc_path"],
            proposal["preview_png_path"],
            proposal["anchor_lat"],
            proposal["anchor_lon"],
            proposal["azimuth_deg"],
            shared["footprint_m2"],
            shared["usable_area_m2"],
            shared["volume_m3"],
            shared["roof_catchment_m2"],
            guest_cap,
            json.dumps(stats),
        ),
    )
    conn.commit()

    upsert_gpkg_feature(
        proposal["gpkg_path"],
        "structures",
        feature_id=asset_id,
        name=stats["structure_kind"],
        geometry=geom,
        guest_access=guest_access,
        properties={"design_id": proposal["design_id"], "focus_mode": focus_mode, "footprint_m2": shared["footprint_m2"]},
    )
    return {"committed": True, "asset_id": asset_id, "design_id": proposal["design_id"]}
