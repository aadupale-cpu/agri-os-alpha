"""Food crops domain module: bed occupancy overlap, rotation family check, REI/PHI intervals."""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from typing import Any


class CropDomainError(ValueError):
    """Base error for crop domain invariant violations."""


class BedOverlapError(CropDomainError):
    """Raised when a crop plan overlaps another non-intercrop plan on the same bed."""


class PHIViolationError(CropDomainError):
    """Raised when a harvest log occurs before an active PHI interval expires."""


@dataclass(frozen=True)
class RotationWarning:
    bed_asset_id: str
    crop_family: str
    previous_plan_id: str
    previous_end_date: str
    message: str


def find_bed_overlaps(
    conn: sqlite3.Connection,
    bed_asset_id: str,
    bed_start_date: str,
    bed_end_date: str,
    exclude_plan_id: str | None = None,
) -> list[dict[str, Any]]:
    """Find crop plans occupying the same bed with overlapping date ranges."""
    query = """
        SELECT * FROM crop_plans
        WHERE bed_asset_id = ?
          AND bed_start_date <= ?
          AND bed_end_date >= ?
    """
    params: list[Any] = [bed_asset_id, bed_end_date, bed_start_date]
    if exclude_plan_id:
        query += " AND id != ?"
        params.append(exclude_plan_id)
    rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def check_rotation_family(
    conn: sqlite3.Connection,
    bed_asset_id: str,
    crop_family: str,
    bed_start_date: str,
) -> RotationWarning | None:
    """Flag consecutive plantings of the same botanical family on the same bed."""
    row = conn.execute(
        """
        SELECT id, crop_family, bed_end_date FROM crop_plans
        WHERE bed_asset_id = ? AND bed_end_date < ?
        ORDER BY bed_end_date DESC
        LIMIT 1
        """,
        (bed_asset_id, bed_start_date),
    ).fetchone()
    if row and row["crop_family"].strip().lower() == crop_family.strip().lower():
        return RotationWarning(
            bed_asset_id=bed_asset_id,
            crop_family=crop_family,
            previous_plan_id=row["id"],
            previous_end_date=row["bed_end_date"],
            message=f"Consecutive {crop_family} planting on bed {bed_asset_id} after {row['bed_end_date']}",
        )
    return None


def create_crop_plan(
    conn: sqlite3.Connection,
    bed_asset_id: str,
    crop_family: str,
    variety: str,
    sow_date: str,
    bed_start_date: str,
    bed_end_date: str,
    succession_index: int = 1,
    transplant_date: str | None = None,
    planned_yield_kg: float | None = None,
    is_intercrop: bool = False,
    plan_id: str | None = None,
) -> dict[str, Any]:
    """Create a crop plan, failing closed on bed overlap unless explicitly marked as intercrop."""
    if bed_end_date < bed_start_date:
        raise CropDomainError("bed_end_date must be >= bed_start_date")

    overlaps = find_bed_overlaps(conn, bed_asset_id, bed_start_date, bed_end_date)
    if overlaps and not is_intercrop:
        # Reject unless EVERY overlapping plan is also flagged intercrop or current is flagged intercrop
        blocking = [o for o in overlaps if not o.get("is_intercrop")]
        if blocking:
            raise BedOverlapError(
                f"Bed '{bed_asset_id}' already occupied by plan(s) {[o['id'] for o in blocking]} "
                f"between {bed_start_date} and {bed_end_date}"
            )

    rotation_warning = check_rotation_family(conn, bed_asset_id, crop_family, bed_start_date)
    pid = plan_id or f"cplan-{uuid.uuid4().hex[:10]}"
    conn.execute(
        """
        INSERT INTO crop_plans (
            id, bed_asset_id, crop_family, variety, succession_index,
            sow_date, transplant_date, bed_start_date, bed_end_date,
            planned_yield_kg, is_intercrop
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            pid,
            bed_asset_id,
            crop_family,
            variety,
            succession_index,
            sow_date,
            transplant_date,
            bed_start_date,
            bed_end_date,
            planned_yield_kg,
            1 if is_intercrop else 0,
        ),
    )
    conn.commit()
    return {
        "id": pid,
        "bed_asset_id": bed_asset_id,
        "crop_family": crop_family,
        "variety": variety,
        "is_intercrop": is_intercrop,
        "rotation_warning": rotation_warning.message if rotation_warning else None,
    }


def get_active_rei_phi_lockouts(
    conn: sqlite3.Connection,
    as_of: str,
    asset_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return active REI/PHI intervals as of an ISO timestamp/date (also feeds Agritourism exclusions)."""
    query = """
        SELECT l.id AS log_id, l.asset_id, a.name AS asset_name, a.guest_access, a.geojson,
               l.occurred_at, l.rei_until, l.phi_until, l.notes
        FROM logs l
        LEFT JOIN assets a ON a.id = l.asset_id
        WHERE l.status = 'done'
          AND ((l.rei_until IS NOT NULL AND l.rei_until > ?)
               OR (l.phi_until IS NOT NULL AND l.phi_until > ?))
    """
    params: list[Any] = [as_of, as_of]
    if asset_id:
        query += " AND l.asset_id = ?"
        params.append(asset_id)
    rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def log_harvest(
    conn: sqlite3.Connection,
    asset_id: str,
    occurred_at: str,
    qty_kg: float,
    lot_id: str | None = None,
    notes: str | None = None,
    log_id: str | None = None,
) -> str:
    """Record a crop harvest log, failing closed if occurred_at < active phi_until."""
    if qty_kg is None or qty_kg <= 0:
        raise CropDomainError("Harvest quantity must be strictly positive")

    row = conn.execute(
        """
        SELECT id, phi_until FROM logs
        WHERE asset_id = ?
          AND status = 'done'
          AND phi_until IS NOT NULL
          AND phi_until > ?
        ORDER BY phi_until DESC
        LIMIT 1
        """,
        (asset_id, occurred_at),
    ).fetchone()
    if row:
        raise PHIViolationError(
            f"Harvest blocked for asset '{asset_id}': occurred_at ({occurred_at}) is before "
            f"PHI expiry ({row['phi_until']}) from log '{row['id']}'"
        )

    lid = log_id or f"log-{uuid.uuid4().hex[:10]}"
    conn.execute(
        """
        INSERT INTO logs (id, log_type, asset_id, lot_id, occurred_at, status, notes)
        VALUES (?, 'harvest', ?, ?, ?, 'done', ?)
        """,
        (lid, asset_id, lot_id, occurred_at, notes),
    )
    conn.execute(
        """
        INSERT INTO quantities (id, log_id, measure, value, unit, label)
        VALUES (?, ?, 'weight', ?, 'kg', 'harvest_yield')
        """,
        (f"qty-{uuid.uuid4().hex[:10]}", lid, qty_kg),
    )
    conn.commit()
    return lid
