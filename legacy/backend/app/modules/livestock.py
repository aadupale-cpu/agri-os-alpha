"""Livestock & dairy domain module: movements, ADG, vet withdrawal lock, egg/dairy merges."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import date, timedelta
from typing import Any

from app.db.dag import add_lot_edge


class LivestockDomainError(ValueError):
    """Base error for livestock and dairy domain violations."""


class WithdrawalLockError(LivestockDomainError):
    """Hard block raised when sale/slaughter/harvest occurs during an active veterinary withdrawal window."""


def compute_adg(weight_1_kg: float, weight_2_kg: float, days_elapsed: float) -> float:
    """Compute Average Daily Gain: ADG = (weight_2 - weight_1) / days_elapsed."""
    if weight_1_kg is None or weight_2_kg is None or days_elapsed is None:
        raise LivestockDomainError("Weight and days_elapsed inputs are required for ADG")
    if days_elapsed <= 0:
        raise LivestockDomainError("days_elapsed must be strictly positive")
    if weight_1_kg < 0 or weight_2_kg < 0:
        raise LivestockDomainError("Weights cannot be negative")
    return round((weight_2_kg - weight_1_kg) / days_elapsed, 4)


def log_group_movement(
    conn: sqlite3.Connection,
    group_asset_id: str,
    target_paddock_id: str,
    occurred_at: str,
    head_count: int | None = None,
    notes: str | None = None,
) -> str:
    """Log paddock/pasture movement for an animal or group."""
    lid = f"log-move-{uuid.uuid4().hex[:10]}"
    payload = {"target_paddock_id": target_paddock_id, "head_count": head_count}
    conn.execute(
        """
        INSERT INTO logs (id, log_type, asset_id, occurred_at, status, notes, payload_json)
        VALUES (?, 'movement', ?, ?, 'done', ?, ?)
        """,
        (lid, group_asset_id, occurred_at, notes, json.dumps(payload)),
    )
    conn.execute(
        "UPDATE assets SET parent_asset_id = ? WHERE id = ?",
        (target_paddock_id, group_asset_id),
    )
    conn.commit()
    return lid


def record_vet_treatment(
    conn: sqlite3.Connection,
    asset_id: str,
    medicine_product: str,
    medicine_batch_id: str,
    dose: str,
    treated_at: str,
    withdrawal_days: int,
    treatment_id: str | None = None,
) -> dict[str, Any]:
    """Record a veterinary treatment and compute mandatory withdrawal_end_date."""
    if withdrawal_days < 0:
        raise LivestockDomainError("withdrawal_days must be >= 0")
    treated_date = date.fromisoformat(treated_at[:10])
    withdrawal_end = (treated_date + timedelta(days=withdrawal_days)).isoformat()
    tid = treatment_id or f"vet-{uuid.uuid4().hex[:10]}"

    conn.execute(
        """
        INSERT INTO livestock_treatments (
            id, asset_id, medicine_product, medicine_batch_id,
            dose, treated_at, withdrawal_days, withdrawal_end_date
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (tid, asset_id, medicine_product, medicine_batch_id, dose, treated_at, withdrawal_days, withdrawal_end),
    )
    conn.execute(
        """
        INSERT INTO logs (id, log_type, asset_id, occurred_at, status, notes, payload_json)
        VALUES (?, 'medical', ?, ?, 'done', ?, ?)
        """,
        (
            f"log-med-{uuid.uuid4().hex[:10]}",
            asset_id,
            treated_at,
            f"Treatment: {medicine_product} ({dose})",
            json.dumps({"treatment_id": tid, "withdrawal_end_date": withdrawal_end}),
        ),
    )
    conn.commit()
    return {
        "id": tid,
        "asset_id": asset_id,
        "medicine_product": medicine_product,
        "withdrawal_days": withdrawal_days,
        "withdrawal_end_date": withdrawal_end,
    }


def check_withdrawal_status(
    conn: sqlite3.Connection,
    asset_id: str,
    check_date: str | None = None,
) -> dict[str, Any]:
    """Check whether asset_id (or its parent group) has an active veterinary withdrawal lock."""
    today = (check_date or date.today().isoformat())[:10]
    asset = conn.execute("SELECT id, parent_asset_id FROM assets WHERE id = ?", (asset_id,)).fetchone()
    check_ids = [asset_id]
    if asset and asset["parent_asset_id"]:
        check_ids.append(asset["parent_asset_id"])

    placeholders = ",".join("?" for _ in check_ids)
    rows = conn.execute(
        f"""
        SELECT id, asset_id, medicine_product, withdrawal_end_date
        FROM livestock_treatments
        WHERE asset_id IN ({placeholders})
          AND withdrawal_end_date >= ?
        ORDER BY withdrawal_end_date DESC
        """,
        [*check_ids, today],
    ).fetchall()
    active = [dict(r) for r in rows]
    return {
        "asset_id": asset_id,
        "check_date": today,
        "blocked": len(active) > 0,
        "active_withdrawals": active,
    }


def assert_sale_or_slaughter_allowed(
    conn: sqlite3.Connection,
    asset_id: str,
    event_date: str,
) -> None:
    """Hard-block any harvest/sale/slaughter lot when event_date <= withdrawal_end_date (SPEC.md Sec 3)."""
    status = check_withdrawal_status(conn, asset_id, check_date=event_date)
    if status["blocked"]:
        first = status["active_withdrawals"][0]
        raise WithdrawalLockError(
            f"Hard withdrawal lock for asset '{asset_id}': product '{first['medicine_product']}' "
            f"withdrawal active until {first['withdrawal_end_date']} (attempted {status['check_date']})"
        )


def merge_animal_product_lots(
    conn: sqlite3.Connection,
    source_lot_ids: list[str],
    tlc: str,
    sku_or_taxon: str,
    unit: str,
    event_date: str,
    location_asset_id: str | None = None,
    dairy_overrides: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Merge N coop/milking lots into 1 FSMA 204 TLC lot, blocking if any source asset is under withdrawal."""
    if not source_lot_ids:
        raise LivestockDomainError("At least one source lot is required for merge")

    total_qty = 0.0
    source_rows = []
    for sid in source_lot_ids:
        row = conn.execute("SELECT * FROM lots WHERE id = ?", (sid,)).fetchone()
        if not row:
            raise LivestockDomainError(f"Source lot '{sid}' not found")
        if row["location_asset_id"]:
            assert_sale_or_slaughter_allowed(conn, row["location_asset_id"], event_date)
        source_rows.append(row)
        total_qty += float(row["qty_remaining"])

    if total_qty <= 0:
        raise LivestockDomainError("Total merged quantity must be positive")

    merged_id = f"lot-tlc-{uuid.uuid4().hex[:10]}"
    meta: dict[str, Any] = {"fsma_204_tlc": tlc, "merged_from": source_lot_ids}
    if dairy_overrides:
        meta["dairy_vat_actuals"] = dairy_overrides

    conn.execute(
        """
        INSERT INTO lots (
            id, tlc, domain, sku_or_taxon, stage, qty_remaining,
            unit, location_asset_id, health_status, metadata_json
        ) VALUES (?, ?, 'livestock_product', ?, 'SALEABLE', ?, ?, ?, 'clean', ?)
        """,
        (merged_id, tlc, sku_or_taxon, total_qty, unit, location_asset_id, json.dumps(meta)),
    )
    for row in source_rows:
        qty = float(row["qty_remaining"])
        add_lot_edge(conn, row["id"], merged_id, qty, unit, "merge")
        conn.execute("UPDATE lots SET qty_remaining = 0, stage = 'MERGED' WHERE id = ?", (row["id"],))
    conn.commit()
    return {"lot_id": merged_id, "tlc": tlc, "qty_total": total_qty, "unit": unit, "sources": source_lot_ids}
