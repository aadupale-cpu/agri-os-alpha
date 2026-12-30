"""Bast fiber domain module: 5-stage state machine, moisture gates, and 1-to-N mass balance."""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from app.db.dag import add_lot_edge, verify_mass_balance

FIBER_STAGES = (
    "HARVESTED_STALK",
    "RETTING",
    "BALED_STORAGE",
    "DECORTICATED",
    "GRADED_SALEABLE",
)


class FiberDomainError(ValueError):
    """Base error for fiber processing invariant violations."""


class MoistureGateError(FiberDomainError):
    """Raised when baling moisture exceeds safe storage ceiling (> 14.0%)."""


class InvalidStageTransitionError(FiberDomainError):
    """Raised when attempting an out-of-order bast-fiber stage transition."""


def validate_baling_moisture(moisture_pct: float | None, allow_override: bool = False) -> dict[str, Any]:
    """Enforce safe storage moisture gate: 12-14% optimal; block > 14.0% unless overridden."""
    if moisture_pct is None or moisture_pct <= 0 or moisture_pct > 100:
        raise FiberDomainError(f"Invalid moisture_pct: {moisture_pct}")
    if moisture_pct > 14.0 and not allow_override:
        raise MoistureGateError(
            f"Baling blocked: moisture {moisture_pct:.1f}% exceeds 14.0% safe storage ceiling (target 12-14%)"
        )
    warning = None
    if moisture_pct < 12.0:
        warning = f"Low moisture ({moisture_pct:.1f}% < 12.0%): brittle stalk breakage risk"
    elif moisture_pct > 14.0:
        warning = f"High moisture override ({moisture_pct:.1f}% > 14.0%): mold/spoilage risk"
    return {"moisture_pct": moisture_pct, "safe_baling": 12.0 <= moisture_pct <= 14.0, "warning": warning}


def validate_decortication_moisture(moisture_pct: float | None) -> dict[str, Any]:
    """Check decortication moisture band (optimal 14-16%); flag efficiency warning outside band."""
    if moisture_pct is None or moisture_pct <= 0 or moisture_pct > 100:
        raise FiberDomainError(f"Invalid moisture_pct: {moisture_pct}")
    optimal = 14.0 <= moisture_pct <= 16.0
    warning = None
    if not optimal:
        warning = (
            f"Decortication efficiency warning: moisture {moisture_pct:.1f}% outside optimal 14.0-16.0% band"
        )
    return {"moisture_pct": moisture_pct, "optimal_decortication": optimal, "warning": warning}


def advance_fiber_stage(
    conn: sqlite3.Connection,
    lot_id: str,
    target_stage: str,
    moisture_pct: float | None = None,
    retting_method: str | None = None,
    allow_moisture_override: bool = False,
) -> dict[str, Any]:
    """Advance a bast-fiber lot through the 5-stage state machine with moisture gates."""
    if target_stage not in FIBER_STAGES:
        raise InvalidStageTransitionError(f"Unknown fiber stage '{target_stage}'")

    lot = conn.execute("SELECT id, domain, stage FROM lots WHERE id = ?", (lot_id,)).fetchone()
    if not lot or lot["domain"] != "fiber":
        raise FiberDomainError(f"Fiber lot '{lot_id}' not found")

    current_idx = FIBER_STAGES.index(lot["stage"]) if lot["stage"] in FIBER_STAGES else -1
    target_idx = FIBER_STAGES.index(target_stage)
    if target_idx != current_idx + 1:
        raise InvalidStageTransitionError(
            f"Invalid fiber transition {lot['stage']} -> {target_stage}; expected {FIBER_STAGES[current_idx + 1] if current_idx + 1 < len(FIBER_STAGES) else 'NONE'}"
        )

    warnings: list[str] = []
    if target_stage == "BALED_STORAGE":
        res = validate_baling_moisture(moisture_pct, allow_override=allow_moisture_override)
        if res["warning"]:
            warnings.append(res["warning"])
    elif target_stage == "DECORTICATED" and moisture_pct is not None:
        res = validate_decortication_moisture(moisture_pct)
        if res["warning"]:
            warnings.append(res["warning"])

    conn.execute("UPDATE lots SET stage = ? WHERE id = ?", (target_stage, lot_id))
    existing_fiber = conn.execute("SELECT lot_id FROM fiber_lots WHERE lot_id = ?", (lot_id,)).fetchone()
    if existing_fiber:
        if moisture_pct is not None:
            conn.execute("UPDATE fiber_lots SET moisture_pct = ? WHERE lot_id = ?", (moisture_pct, lot_id))
        if retting_method is not None:
            conn.execute("UPDATE fiber_lots SET retting_method = ? WHERE lot_id = ?", (retting_method, lot_id))
    else:
        conn.execute(
            "INSERT INTO fiber_lots (lot_id, retting_method, moisture_pct) VALUES (?, ?, ?)",
            (lot_id, retting_method, moisture_pct),
        )
    conn.commit()
    return {"lot_id": lot_id, "stage": target_stage, "warnings": warnings}


def decorticate_bale(
    conn: sqlite3.Connection,
    bale_lot_id: str,
    input_bale_weight_kg: float,
    bast_fiber_kg: float,
    tow_kg: float,
    hurd_kg: float,
    dust_loss_kg: float,
    moisture_pct: float,
    tolerance_pct: float = 2.0,
) -> dict[str, Any]:
    """Perform 1-to-N decortication with mass-balance enforcement (<=2% tolerance) and lot_edges creation."""
    bale = conn.execute("SELECT * FROM lots WHERE id = ? AND domain = 'fiber'", (bale_lot_id,)).fetchone()
    if not bale:
        raise FiberDomainError(f"Input bale lot '{bale_lot_id}' not found")

    moisture_check = validate_decortication_moisture(moisture_pct)
    outputs = {
        "bast_fiber": bast_fiber_kg,
        "tow": tow_kg,
        "hurd": hurd_kg,
        "dust_loss": dust_loss_kg,
    }
    balance = verify_mass_balance(input_bale_weight_kg, outputs, tolerance_pct=tolerance_pct)

    child_lots: dict[str, str] = {}
    for product_key, weight in outputs.items():
        if weight <= 0:
            continue
        cid = f"lot-fiber-{product_key}-{uuid.uuid4().hex[:8]}"
        tlc = f"FIB-{product_key[:3].upper()}-{uuid.uuid4().hex[:6].upper()}"
        stage = "GRADED_SALEABLE" if product_key != "dust_loss" else "DISCARDED"
        health = "clean" if product_key != "dust_loss" else "discarded"
        end_use = {
            "bast_fiber": "textile",
            "tow": "nonwoven",
            "hurd": "building_bedding",
        }.get(product_key)

        conn.execute(
            """
            INSERT INTO lots (id, tlc, domain, sku_or_taxon, stage, qty_remaining, unit, location_asset_id, health_status)
            VALUES (?, ?, 'fiber', ?, ?, ?, 'kg', ?, ?)
            """,
            (cid, tlc, f"{bale['sku_or_taxon']}:{product_key}", stage, weight, bale["location_asset_id"], health),
        )
        conn.execute(
            "INSERT INTO fiber_lots (lot_id, moisture_pct, end_use) VALUES (?, ?, ?)",
            (cid, moisture_pct, end_use),
        )
        add_lot_edge(conn, bale_lot_id, cid, weight, "kg", "decorticate")
        child_lots[product_key] = cid

    conn.execute(
        "UPDATE lots SET stage = 'DECORTICATED', qty_remaining = MAX(0, qty_remaining - ?) WHERE id = ?",
        (input_bale_weight_kg, bale_lot_id),
    )
    conn.commit()
    return {
        "bale_lot_id": bale_lot_id,
        "child_lots": child_lots,
        "mass_balance": {
            "input_total_kg": balance.input_total,
            "output_total_kg": balance.output_total,
            "delta_pct": balance.delta_pct,
            "within_tolerance": balance.within_tolerance,
        },
        "moisture_warning": moisture_check["warning"],
    }
