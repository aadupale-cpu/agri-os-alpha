"""Mycodo + InfluxDB batch-window rollup sidecar (SPEC.md Section 6).

Never ingests raw per-second telemetry into SQLite; computes hourly/batch-window aggregates
(min/avg/max Temp, RH, CO2, FAE cycles, threshold-breach count) and writes one climate_rollup log row.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ClimateThresholds:
    temp_min_c: float = 12.0
    temp_max_c: float = 24.0
    rh_min_pct: float = 80.0
    rh_max_pct: float = 95.0
    co2_max_ppm: float = 1200.0


def aggregate_influx_window(
    readings: list[dict[str, Any]],
    thresholds: ClimateThresholds | None = None,
) -> dict[str, Any]:
    """Downsample raw InfluxDB readings into batch-window min/avg/max stats + breach counts."""
    if not readings:
        raise ValueError("Cannot compute climate rollup from empty readings list")
    th = thresholds or ClimateThresholds()

    temps = [float(r["temp_c"]) for r in readings if r.get("temp_c") is not None]
    rhs = [float(r["rh_pct"]) for r in readings if r.get("rh_pct") is not None]
    co2s = [float(r["co2_ppm"]) for r in readings if r.get("co2_ppm") is not None]
    fae_cycles = sum(int(r.get("fae_cycle", 0)) for r in readings)

    if not temps or not rhs or not co2s:
        raise ValueError("Readings must include temp_c, rh_pct, and co2_ppm measurements")

    breaches: list[str] = []
    for r in readings:
        t = float(r["temp_c"])
        h = float(r["rh_pct"])
        c = float(r["co2_ppm"])
        ts = str(r.get("timestamp", ""))
        if t < th.temp_min_c or t > th.temp_max_c:
            breaches.append(f"temp_breach@{ts}:{t}C")
        if h < th.rh_min_pct or h > th.rh_max_pct:
            breaches.append(f"rh_breach@{ts}:{h}%")
        if c > th.co2_max_ppm:
            breaches.append(f"co2_breach@{ts}:{c}ppm")

    return {
        "sample_count": len(readings),
        "temp_c": {"min": round(min(temps), 2), "avg": round(sum(temps) / len(temps), 2), "max": round(max(temps), 2)},
        "rh_pct": {"min": round(min(rhs), 2), "avg": round(sum(rhs) / len(rhs), 2), "max": round(max(rhs), 2)},
        "co2_ppm": {"min": round(min(co2s), 1), "avg": round(sum(co2s) / len(co2s), 1), "max": round(max(co2s), 1)},
        "fae_cycles": fae_cycles,
        "breach_count": len(breaches),
        "breaches": breaches[:25],
    }


def write_climate_rollup_log(
    conn: sqlite3.Connection,
    asset_id: str,
    window_end_iso: str,
    readings: list[dict[str, Any]],
    lot_id: str | None = None,
    thresholds: ClimateThresholds | None = None,
) -> dict[str, Any]:
    """Aggregate readings and write exactly one climate_rollup row to logs + summary quantities."""
    summary = aggregate_influx_window(readings, thresholds=thresholds)
    log_id = f"log-clim-{uuid.uuid4().hex[:10]}"
    conn.execute(
        """
        INSERT INTO logs (id, log_type, asset_id, lot_id, occurred_at, status, notes, payload_json)
        VALUES (?, 'climate_rollup', ?, ?, ?, 'done', ?, ?)
        """,
        (
            log_id,
            asset_id,
            lot_id,
            window_end_iso,
            f"Rollup ({summary['sample_count']} pts, {summary['breach_count']} breaches)",
            json.dumps(summary),
        ),
    )
    for measure, val, unit, label in (
        ("temperature", summary["temp_c"]["avg"], "C", "temp_avg"),
        ("relative_humidity", summary["rh_pct"]["avg"], "%", "rh_avg"),
        ("co2", summary["co2_ppm"]["avg"], "ppm", "co2_avg"),
        ("fae_cycles", float(summary["fae_cycles"]), "count", "fae_cycles"),
    ):
        conn.execute(
            "INSERT INTO quantities (id, log_id, measure, value, unit, label) VALUES (?, ?, ?, ?, ?, ?)",
            (f"qty-{uuid.uuid4().hex[:10]}", log_id, measure, val, unit, label),
        )
    conn.commit()
    return {"log_id": log_id, "summary": summary}
