"""Ornamentals & nursery domain module: bench/tray peak occupancy and cut-flower reconciliation."""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from typing import Any


class NurseryDomainError(ValueError):
    """Raised when bench capacity or cut-flower reconciliation inputs are invalid."""


class BenchCapacityExceededError(NurseryDomainError):
    """Raised when peak tray/pot footprint exceeds bench usable area."""


@dataclass(frozen=True)
class BenchWeekOccupancy:
    week: str
    used_cm2: float
    capacity_cm2: float
    occupancy_pct: float
    exceeded: bool


def _iter_iso_weeks(start_week: str, end_week: str) -> list[str]:
    """Expand inclusive ISO week range 'YYYY-Www' (supports year wrap cleanly)."""
    sy, sw = map(int, start_week.split("-W"))
    ey, ew = map(int, end_week.split("-W"))
    if (ey, ew) < (sy, sw):
        raise NurseryDomainError(f"end_week {end_week} < start_week {start_week}")
    weeks: list[str] = []
    y, w = sy, sw
    while (y, w) <= (ey, ew):
        weeks.append(f"{y:04d}-W{w:02d}")
        w += 1
        if w > 52:
            w = 1
            y += 1
    return weeks


def compute_weekly_bench_occupancy(
    conn: sqlite3.Connection,
    bench_asset_id: str,
) -> list[BenchWeekOccupancy]:
    """Compute weekly bench occupancy including potting-on overlap weeks."""
    bench = conn.execute(
        "SELECT usable_length_cm, usable_width_cm FROM nursery_benches WHERE asset_id = ?",
        (bench_asset_id,),
    ).fetchone()
    if not bench:
        raise NurseryDomainError(f"Nursery bench '{bench_asset_id}' not found")
    capacity_cm2 = float(bench["usable_length_cm"]) * float(bench["usable_width_cm"])
    if capacity_cm2 <= 0:
        raise NurseryDomainError("Bench usable area must be positive")

    allocs = conn.execute(
        "SELECT unit_footprint_cm2, container_count, start_week, end_week "
        "FROM nursery_allocations WHERE bench_asset_id = ?",
        (bench_asset_id,),
    ).fetchall()

    week_totals: dict[str, float] = {}
    for a in allocs:
        footprint = float(a["unit_footprint_cm2"]) * int(a["container_count"])
        for wk in _iter_iso_weeks(a["start_week"], a["end_week"]):
            week_totals[wk] = week_totals.get(wk, 0.0) + footprint

    results: list[BenchWeekOccupancy] = []
    for wk in sorted(week_totals.keys()):
        used = week_totals[wk]
        pct = round((used / capacity_cm2) * 100.0, 2)
        results.append(
            BenchWeekOccupancy(
                week=wk,
                used_cm2=round(used, 2),
                capacity_cm2=round(capacity_cm2, 2),
                occupancy_pct=pct,
                exceeded=used > capacity_cm2,
            )
        )
    return results


def allocate_bench_space(
    conn: sqlite3.Connection,
    bench_asset_id: str,
    container_type: str,
    unit_footprint_cm2: float,
    container_count: int,
    start_week: str,
    end_week: str,
    lot_id: str | None = None,
    enforce_capacity: bool = True,
    allocation_id: str | None = None,
) -> dict[str, Any]:
    """Allocate trays/pots to a bench and verify peak weekly occupancy (including potting-on overlap)."""
    if unit_footprint_cm2 <= 0 or container_count <= 0:
        raise NurseryDomainError("unit_footprint_cm2 and container_count must be positive")
    _iter_iso_weeks(start_week, end_week)

    bench = conn.execute(
        "SELECT usable_length_cm, usable_width_cm FROM nursery_benches WHERE asset_id = ?",
        (bench_asset_id,),
    ).fetchone()
    if not bench:
        raise NurseryDomainError(f"Nursery bench '{bench_asset_id}' not found")
    capacity_cm2 = float(bench["usable_length_cm"]) * float(bench["usable_width_cm"])

    existing = {o.week: o.used_cm2 for o in compute_weekly_bench_occupancy(conn, bench_asset_id)}
    added_cm2 = unit_footprint_cm2 * container_count
    peak_week = start_week
    peak_used = 0.0
    for wk in _iter_iso_weeks(start_week, end_week):
        total = existing.get(wk, 0.0) + added_cm2
        if total > peak_used:
            peak_used = total
            peak_week = wk
        if enforce_capacity and total > capacity_cm2:
            raise BenchCapacityExceededError(
                f"Bench '{bench_asset_id}' capacity exceeded in {wk}: "
                f"{total:.1f} cm2 > {capacity_cm2:.1f} cm2"
            )

    aid = allocation_id or f"nalloc-{uuid.uuid4().hex[:10]}"
    conn.execute(
        """
        INSERT INTO nursery_allocations (
            id, bench_asset_id, lot_id, container_type,
            unit_footprint_cm2, container_count, start_week, end_week
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (aid, bench_asset_id, lot_id, container_type, unit_footprint_cm2, container_count, start_week, end_week),
    )
    conn.commit()
    return {
        "id": aid,
        "bench_asset_id": bench_asset_id,
        "peak_week": peak_week,
        "peak_used_cm2": round(peak_used, 2),
        "capacity_cm2": round(capacity_cm2, 2),
        "peak_occupancy_pct": round((peak_used / capacity_cm2) * 100.0, 2),
    }


def reconcile(cut_stems: dict[str, int], promised_stems: dict[str, int]) -> dict[str, dict[str, int]]:
    """Cut-flower weekly bloom-to-sales reconciliation returning shortfall buy-in and surplus pool."""
    all_skus = sorted(set(cut_stems.keys()) | set(promised_stems.keys()))
    shortfall_buy_in: dict[str, int] = {}
    surplus_pool: dict[str, int] = {}
    fulfilled: dict[str, int] = {}

    for sku in all_skus:
        cut = cut_stems.get(sku, 0)
        promised = promised_stems.get(sku, 0)
        if cut < 0 or promised < 0:
            raise NurseryDomainError(f"Negative stem count for SKU '{sku}'")
        fulfilled[sku] = min(cut, promised)
        if cut < promised:
            shortfall_buy_in[sku] = promised - cut
        elif cut > promised:
            surplus_pool[sku] = cut - promised

    return {
        "fulfilled": fulfilled,
        "shortfall_buy_in": shortfall_buy_in,
        "surplus_pool": surplus_pool,
    }
