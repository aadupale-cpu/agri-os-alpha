"""Mushroom lab domain module: WOLS 1.5 validator, BE%, multi-flush tracker, contamination tracing."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from app.db.dag import find_siblings_via_parents, trace_upstream

REQUIRED_WOLS_FIELDS = ("specimen_id", "stage", "parents", "substrate_recipe", "clonalGeneration")


class MycologyDomainError(ValueError):
    """Raised when WOLS 1.5 payload or biological efficiency inputs violate constraints."""


def validate_wols_1_5(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate required WeMush WOLS 1.5 JSON fields."""
    if not isinstance(payload, dict):
        raise MycologyDomainError("WOLS payload must be a JSON object")
    missing = [f for f in REQUIRED_WOLS_FIELDS if f not in payload]
    if missing:
        raise MycologyDomainError(f"WOLS 1.5 missing required field(s): {', '.join(missing)}")
    if not isinstance(payload["specimen_id"], str) or not payload["specimen_id"].strip():
        raise MycologyDomainError("WOLS 1.5 specimen_id must be a non-empty string")
    if not isinstance(payload["parents"], list):
        raise MycologyDomainError("WOLS 1.5 parents must be a list of parent specimen IDs")
    if not isinstance(payload["clonalGeneration"], int) or payload["clonalGeneration"] < 0:
        raise MycologyDomainError("WOLS 1.5 clonalGeneration must be a non-negative integer")
    return payload


def register_specimen(
    conn: sqlite3.Connection,
    lot_id: str,
    dry_substrate_kg: float,
    wols_payload: dict[str, Any],
    field_capacity_pct: float | None = None,
    spawn_ratio_pct: float | None = None,
) -> dict[str, Any]:
    """Register a mycology_specimens record after strict WOLS 1.5 validation."""
    if dry_substrate_kg is None or dry_substrate_kg <= 0:
        raise MycologyDomainError("dry_substrate_kg must be strictly positive")
    validated = validate_wols_1_5(wols_payload)
    conn.execute(
        """
        INSERT INTO mycology_specimens (
            lot_id, clonal_generation, dry_substrate_kg,
            field_capacity_pct, spawn_ratio_pct, wols_json
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            lot_id,
            int(validated["clonalGeneration"]),
            dry_substrate_kg,
            field_capacity_pct,
            spawn_ratio_pct,
            json.dumps(validated, separators=(",", ":")),
        ),
    )
    conn.commit()
    return {"lot_id": lot_id, "dry_substrate_kg": dry_substrate_kg, "wols": validated}


def log_flush_harvest(
    conn: sqlite3.Connection,
    lot_id: str,
    flush_number: int,
    fresh_harvest_kg: float,
    occurred_at: str,
) -> dict[str, Any]:
    """Record a mushroom flush harvest and return updated cumulative BE%."""
    if flush_number < 1:
        raise MycologyDomainError("flush_number must be >= 1")
    if fresh_harvest_kg is None or fresh_harvest_kg <= 0:
        raise MycologyDomainError("fresh_harvest_kg must be strictly positive")

    lid = f"log-flush-{uuid.uuid4().hex[:10]}"
    conn.execute(
        """
        INSERT INTO logs (id, log_type, lot_id, occurred_at, status, notes, payload_json)
        VALUES (?, 'harvest', ?, ?, 'done', ?, ?)
        """,
        (lid, lot_id, occurred_at, f"Flush #{flush_number}", json.dumps({"flush_number": flush_number})),
    )
    conn.execute(
        """
        INSERT INTO quantities (id, log_id, measure, value, unit, label)
        VALUES (?, ?, 'fresh_weight', ?, 'kg', ?)
        """,
        (f"qty-{uuid.uuid4().hex[:10]}", lid, fresh_harvest_kg, f"flush_{flush_number}"),
    )
    conn.commit()
    return compute_biological_efficiency(conn, lot_id)


def compute_biological_efficiency(conn: sqlite3.Connection, lot_id: str) -> dict[str, Any]:
    """Compute BE% = (total_fresh_harvest_kg / dry_substrate_kg) * 100 across Flushes 1-N."""
    spec = conn.execute(
        "SELECT dry_substrate_kg FROM mycology_specimens WHERE lot_id = ?",
        (lot_id,),
    ).fetchone()
    if not spec or not spec["dry_substrate_kg"] or spec["dry_substrate_kg"] <= 0:
        raise MycologyDomainError(f"Missing positive dry_substrate_kg for specimen lot '{lot_id}'")

    rows = conn.execute(
        """
        SELECT q.value, q.label, l.occurred_at
        FROM logs l
        JOIN quantities q ON q.log_id = l.id
        WHERE l.lot_id = ? AND l.log_type = 'harvest' AND l.status = 'done'
        ORDER BY l.occurred_at ASC
        """,
        (lot_id,),
    ).fetchall()
    flushes = [{"label": r["label"], "fresh_kg": float(r["value"]), "occurred_at": r["occurred_at"]} for r in rows]
    total_fresh = sum(f["fresh_kg"] for f in flushes)
    dry_kg = float(spec["dry_substrate_kg"])
    be_pct = round((total_fresh / dry_kg) * 100.0, 2)
    return {
        "lot_id": lot_id,
        "dry_substrate_kg": dry_kg,
        "total_fresh_harvest_kg": round(total_fresh, 4),
        "be_pct": be_pct,
        "flush_count": len(flushes),
        "flushes": flushes,
    }


def flag_contamination_and_trace(
    conn: sqlite3.Connection,
    lot_id: str,
    mark_siblings_suspect: bool = True,
) -> dict[str, Any]:
    """Mark lot contaminated, trace upstream root-cause parents, and surface sibling lots sharing parents."""
    lot = conn.execute("SELECT id FROM lots WHERE id = ?", (lot_id,)).fetchone()
    if not lot:
        raise MycologyDomainError(f"Lot '{lot_id}' not found")

    conn.execute("UPDATE lots SET health_status = 'contaminated' WHERE id = ?", (lot_id,))
    ancestors = trace_upstream(conn, lot_id)
    siblings = find_siblings_via_parents(conn, lot_id)
    if mark_siblings_suspect and siblings:
        for sib in siblings:
            if sib["health_status"] == "clean":
                conn.execute(
                    "UPDATE lots SET health_status = 'suspect' WHERE id = ?",
                    (sib["lot_id"],),
                )
    conn.commit()
    return {
        "contaminated_lot_id": lot_id,
        "upstream_root_causes": ancestors,
        "sibling_lots_at_risk": siblings,
    }
