"""Universal M:N transformation DAG engine over lot_edges (SPEC.md Section 2.2)."""

from __future__ import annotations

import sqlite3
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any


class DAGError(ValueError):
    """Raised when a lot_edges operation violates DAG invariants or mass balance."""


class CycleError(DAGError):
    """Raised when adding an edge would introduce a cycle."""


class MassBalanceError(DAGError):
    """Raised when output weights deviate beyond allowed tolerance from input weights."""


@dataclass(frozen=True)
class MassBalanceResult:
    input_total: float
    output_total: float
    delta: float
    delta_pct: float
    within_tolerance: bool


def _reachable(conn: sqlite3.Connection, start_lot_id: str, target_lot_id: str) -> bool:
    """Return True if target_lot_id is reachable downstream from start_lot_id."""
    visited: set[str] = set()
    queue: deque[str] = deque([start_lot_id])
    while queue:
        node = queue.popleft()
        if node == target_lot_id:
            return True
        if node in visited:
            continue
        visited.add(node)
        rows = conn.execute(
            "SELECT child_lot_id FROM lot_edges WHERE parent_lot_id = ?",
            (node,),
        ).fetchall()
        for row in rows:
            nxt = row["child_lot_id"]
            if nxt not in visited:
                queue.append(nxt)
    return False


def add_lot_edge(
    conn: sqlite3.Connection,
    parent_lot_id: str,
    child_lot_id: str,
    qty_used: float,
    unit: str,
    edge_type: str,
    edge_id: str | None = None,
    occurred_at: str | None = None,
) -> str:
    """Insert a directed edge parent -> child after cycle and positive-quantity validation."""
    if parent_lot_id == child_lot_id:
        raise CycleError(f"Self-loop forbidden for lot '{parent_lot_id}'")
    if qty_used is None or qty_used <= 0:
        raise DAGError("qty_used must be strictly positive")
    # Adding parent -> child creates a cycle iff parent is already reachable from child
    if _reachable(conn, child_lot_id, parent_lot_id):
        raise CycleError(
            f"Adding edge {parent_lot_id} -> {child_lot_id} would create a cycle in lot_edges"
        )

    eid = edge_id or f"edge-{uuid.uuid4().hex[:12]}"
    if occurred_at:
        conn.execute(
            """
            INSERT INTO lot_edges (id, parent_lot_id, child_lot_id, qty_used, unit, edge_type, occurred_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (eid, parent_lot_id, child_lot_id, qty_used, unit, edge_type, occurred_at),
        )
    else:
        conn.execute(
            """
            INSERT INTO lot_edges (id, parent_lot_id, child_lot_id, qty_used, unit, edge_type)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (eid, parent_lot_id, child_lot_id, qty_used, unit, edge_type),
        )
    conn.commit()
    return eid


def trace_upstream(conn: sqlite3.Connection, lot_id: str) -> list[dict[str, Any]]:
    """Breadth-first upstream root-cause traversal returning ancestor lots with depth."""
    visited: set[str] = {lot_id}
    queue: deque[tuple[str, int]] = deque([(lot_id, 0)])
    ancestors: list[dict[str, Any]] = []
    while queue:
        current, depth = queue.popleft()
        rows = conn.execute(
            """
            SELECT e.parent_lot_id, e.edge_type, e.qty_used, e.unit,
                   l.tlc, l.domain, l.sku_or_taxon, l.stage, l.health_status
            FROM lot_edges e
            JOIN lots l ON l.id = e.parent_lot_id
            WHERE e.child_lot_id = ?
            """,
            (current,),
        ).fetchall()
        for row in rows:
            pid = row["parent_lot_id"]
            if pid not in visited:
                visited.add(pid)
                ancestors.append(
                    {
                        "lot_id": pid,
                        "depth": depth + 1,
                        "edge_type": row["edge_type"],
                        "qty_used": row["qty_used"],
                        "unit": row["unit"],
                        "tlc": row["tlc"],
                        "domain": row["domain"],
                        "sku_or_taxon": row["sku_or_taxon"],
                        "stage": row["stage"],
                        "health_status": row["health_status"],
                    }
                )
                queue.append((pid, depth + 1))
    return ancestors


def trace_downstream(conn: sqlite3.Connection, lot_id: str) -> list[dict[str, Any]]:
    """Breadth-first downstream recall traversal returning descendant lots with depth."""
    visited: set[str] = {lot_id}
    queue: deque[tuple[str, int]] = deque([(lot_id, 0)])
    descendants: list[dict[str, Any]] = []
    while queue:
        current, depth = queue.popleft()
        rows = conn.execute(
            """
            SELECT e.child_lot_id, e.edge_type, e.qty_used, e.unit,
                   l.tlc, l.domain, l.sku_or_taxon, l.stage, l.health_status
            FROM lot_edges e
            JOIN lots l ON l.id = e.child_lot_id
            WHERE e.parent_lot_id = ?
            """,
            (current,),
        ).fetchall()
        for row in rows:
            cid = row["child_lot_id"]
            if cid not in visited:
                visited.add(cid)
                descendants.append(
                    {
                        "lot_id": cid,
                        "depth": depth + 1,
                        "edge_type": row["edge_type"],
                        "qty_used": row["qty_used"],
                        "unit": row["unit"],
                        "tlc": row["tlc"],
                        "domain": row["domain"],
                        "sku_or_taxon": row["sku_or_taxon"],
                        "stage": row["stage"],
                        "health_status": row["health_status"],
                    }
                )
                queue.append((cid, depth + 1))
    return descendants


def find_siblings_via_parents(conn: sqlite3.Connection, lot_id: str) -> list[dict[str, Any]]:
    """Return sibling lots sharing any immediate parent with lot_id (contamination tracing)."""
    rows = conn.execute(
        """
        SELECT DISTINCT l.id AS lot_id, l.tlc, l.sku_or_taxon, l.stage, l.health_status,
               e1.parent_lot_id AS shared_parent_id
        FROM lot_edges e1
        JOIN lot_edges e2 ON e1.parent_lot_id = e2.parent_lot_id
        JOIN lots l ON l.id = e2.child_lot_id
        WHERE e1.child_lot_id = ? AND e2.child_lot_id != ?
        ORDER BY l.id
        """,
        (lot_id, lot_id),
    ).fetchall()
    return [dict(r) for r in rows]


def verify_mass_balance(
    input_weight: float,
    outputs: dict[str, float],
    tolerance_pct: float = 2.0,
) -> MassBalanceResult:
    """Verify sum(outputs) matches input_weight within tolerance_pct (fail closed on missing/negative)."""
    if input_weight is None or input_weight <= 0:
        raise MassBalanceError("input_weight must be a positive number")
    if not outputs:
        raise MassBalanceError("outputs must contain at least one co-product weight")
    for k, v in outputs.items():
        if v is None or v < 0:
            raise MassBalanceError(f"Output '{k}' has invalid negative or missing weight: {v}")

    output_total = sum(outputs.values())
    delta = output_total - input_weight
    delta_pct = abs(delta) / input_weight * 100.0
    ok = delta_pct <= tolerance_pct
    if not ok:
        raise MassBalanceError(
            f"Mass balance failed: input={input_weight:.3f}, output={output_total:.3f}, "
            f"delta={delta_pct:.2f}% > {tolerance_pct:.2f}% tolerance"
        )
    return MassBalanceResult(
        input_total=input_weight,
        output_total=output_total,
        delta=delta,
        delta_pct=round(delta_pct, 4),
        within_tolerance=True,
    )


def export_dag_graph(conn: sqlite3.Connection, domain: str | None = None) -> dict[str, Any]:
    """Export Cytoscape-ready nodes and edges JSON from lots and lot_edges."""
    if domain:
        lot_rows = conn.execute(
            "SELECT * FROM lots WHERE domain = ? ORDER BY created_at, id",
            (domain,),
        ).fetchall()
    else:
        lot_rows = conn.execute("SELECT * FROM lots ORDER BY created_at, id").fetchall()
    lot_ids = {r["id"] for r in lot_rows}
    edge_rows = conn.execute("SELECT * FROM lot_edges ORDER BY occurred_at, id").fetchall()

    nodes = [
        {
            "id": r["id"],
            "tlc": r["tlc"],
            "domain": r["domain"],
            "label": f"{r['sku_or_taxon']} ({r['stage']})",
            "sku_or_taxon": r["sku_or_taxon"],
            "stage": r["stage"],
            "qty_remaining": r["qty_remaining"],
            "unit": r["unit"],
            "health_status": r["health_status"],
        }
        for r in lot_rows
    ]
    edges = [
        {
            "id": e["id"],
            "source": e["parent_lot_id"],
            "target": e["child_lot_id"],
            "edge_type": e["edge_type"],
            "qty_used": e["qty_used"],
            "unit": e["unit"],
        }
        for e in edge_rows
        if e["parent_lot_id"] in lot_ids and e["child_lot_id"] in lot_ids
    ]
    return {"nodes": nodes, "edges": edges}
