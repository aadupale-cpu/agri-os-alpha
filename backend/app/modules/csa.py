"""CSA shares, Agritourism tour/u-pick atomic reservation engine, and unified single-sheet pack list (SPEC.md Sec 7)."""

from __future__ import annotations

import csv
import html
import io
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any


class CSADomainError(ValueError):
    """Base CSA / Visitor Commerce error."""


class InsufficientStockError(CSADomainError):
    """Raised on HTTP 409 INSUFFICIENT_STOCK atomic decrement failure."""

    status_code = 409
    error_code = "INSUFFICIENT_STOCK"


class CutoffPassedError(CSADomainError):
    """Raised when a reservation, swap, or pause is attempted past the hard fulfillment cutoff."""

    status_code = 409
    error_code = "CUTOFF_PASSED"


def _utc_now(now_iso: str | None = None) -> datetime:
    if now_iso:
        return datetime.fromisoformat(now_iso)
    return datetime.now(UTC)


def upsert_inventory_item(
    conn: sqlite3.Connection,
    *,
    item_id: str,
    item_type: str,
    focus_mode: str,
    sku: str,
    title: str,
    fulfillment_cycle: str,
    qty_total: int,
    unit_price_cents: int,
    cutoff_at: str,
    slot_start_at: str | None = None,
    slot_end_at: str | None = None,
) -> dict[str, Any]:
    conn.execute(
        """
        INSERT INTO csa_inventory (
            id, item_type, focus_mode, sku, title, fulfillment_cycle,
            qty_total, qty_available, unit_price_cents, cutoff_at, slot_start_at, slot_end_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title = excluded.title,
            qty_total = excluded.qty_total,
            qty_available = excluded.qty_available,
            unit_price_cents = excluded.unit_price_cents,
            cutoff_at = excluded.cutoff_at,
            updated_at = datetime('now')
        """,
        (
            item_id,
            item_type,
            focus_mode,
            sku,
            title,
            fulfillment_cycle,
            qty_total,
            qty_total,
            unit_price_cents,
            cutoff_at,
            slot_start_at,
            slot_end_at,
        ),
    )
    conn.commit()
    return {"id": item_id, "qty_available": qty_total, "focus_mode": focus_mode}


def reserve_stock_atomic(
    db_path_or_conn: str | sqlite3.Connection,
    *,
    inventory_id: str,
    member_id: str,
    member_name: str,
    depot: str,
    qty: int = 1,
    hold_minutes: int = 15,
    now_iso: str | None = None,
    idempotency_key: str | None = None,
    swap_from: str | None = None,
    swap_to: str | None = None,
    auto_confirm: bool = False,
) -> dict[str, Any]:
    """Atomically decrement stock inside BEGIN IMMEDIATE transaction; never oversells under concurrency."""
    if qty <= 0:
        raise CSADomainError("qty must be strictly positive")

    own_conn = isinstance(db_path_or_conn, str)
    if own_conn:
        conn = sqlite3.connect(db_path_or_conn, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 30000;")
    else:
        conn = db_path_or_conn

    now_dt = _utc_now(now_iso)
    now_str = now_dt.isoformat()
    expires_str = (now_dt + timedelta(minutes=hold_minutes)).isoformat()

    try:
        if own_conn:
            conn.execute("BEGIN IMMEDIATE")

        if idempotency_key:
            existing = conn.execute(
                "SELECT * FROM csa_reservations WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing:
                if own_conn:
                    conn.execute("COMMIT")
                return dict(existing)

        inv = conn.execute(
            "SELECT id, cutoff_at, qty_available FROM csa_inventory WHERE id = ?",
            (inventory_id,),
        ).fetchone()
        if not inv:
            raise CSADomainError(f"Inventory item '{inventory_id}' not found")
        if inv["cutoff_at"] and now_str > inv["cutoff_at"]:
            raise CutoffPassedError(
                f"Cutoff {inv['cutoff_at']} passed for inventory '{inventory_id}' (now={now_str})"
            )

        cursor = conn.execute(
            """
            UPDATE csa_inventory
            SET qty_available = qty_available - ?, updated_at = datetime('now')
            WHERE id = ? AND qty_available >= ?
            """,
            (qty, inventory_id, qty),
        )
        if cursor.rowcount == 0:
            raise InsufficientStockError(
                f"INSUFFICIENT_STOCK for '{inventory_id}' (requested {qty})"
            )

        rid = f"res-{uuid.uuid4().hex[:12]}"
        status = "confirmed" if auto_confirm else "held"
        conn.execute(
            """
            INSERT INTO csa_reservations (
                id, inventory_id, member_id, member_name, depot, qty,
                status, idempotency_key, expires_at, swap_from, swap_to
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rid,
                inventory_id,
                member_id,
                member_name,
                depot,
                qty,
                status,
                idempotency_key,
                expires_str,
                swap_from,
                swap_to,
            ),
        )
        if own_conn:
            conn.execute("COMMIT")
        else:
            conn.commit()
        return {
            "id": rid,
            "inventory_id": inventory_id,
            "member_id": member_id,
            "member_name": member_name,
            "depot": depot,
            "qty": qty,
            "status": status,
            "expires_at": expires_str,
        }
    except Exception:
        if own_conn:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
        raise
    finally:
        if own_conn:
            conn.close()


def sweep_expired_holds(conn: sqlite3.Connection, now_iso: str | None = None) -> int:
    """Release expired pre-payment holds back to csa_inventory.qty_available."""
    now_str = _utc_now(now_iso).isoformat()
    expired = conn.execute(
        "SELECT id, inventory_id, qty FROM csa_reservations WHERE status = 'held' AND expires_at <= ?",
        (now_str,),
    ).fetchall()
    for row in expired:
        conn.execute("UPDATE csa_reservations SET status = 'expired' WHERE id = ?", (row["id"],))
        conn.execute(
            "UPDATE csa_inventory SET qty_available = qty_available + ? WHERE id = ?",
            (row["qty"], row["inventory_id"]),
        )
    conn.commit()
    return len(expired)


def apply_member_swap(
    conn: sqlite3.Connection,
    reservation_id: str,
    swap_from: str,
    swap_to: str,
    now_iso: str | None = None,
) -> dict[str, Any]:
    """Apply a member swap if before the hard fulfillment cutoff."""
    row = conn.execute(
        """
        SELECT r.id, i.cutoff_at
        FROM csa_reservations r
        JOIN csa_inventory i ON i.id = r.inventory_id
        WHERE r.id = ?
        """,
        (reservation_id,),
    ).fetchone()
    if not row:
        raise CSADomainError(f"Reservation '{reservation_id}' not found")
    now_str = _utc_now(now_iso).isoformat()
    if row["cutoff_at"] and now_str > row["cutoff_at"]:
        raise CutoffPassedError(f"Member swap rejected: cutoff {row['cutoff_at']} has passed")

    conn.execute(
        "UPDATE csa_reservations SET swap_from = ?, swap_to = ? WHERE id = ?",
        (swap_from, swap_to, reservation_id),
    )
    conn.commit()
    return {"reservation_id": reservation_id, "swap_from": swap_from, "swap_to": swap_to}


def generate_unified_pack_list(
    conn: sqlite3.Connection,
    fulfillment_cycle: str,
    focus_mode: str = "production",
) -> dict[str, Any]:
    """Consolidate base shares, add-ons, swaps, and depot tags into ONE row per member (or visitor manifest)."""
    rows = conn.execute(
        """
        SELECT r.member_id, r.member_name, r.depot, r.qty, r.status, r.swap_from, r.swap_to,
               i.item_type, i.sku, i.title, i.slot_start_at, i.slot_end_at
        FROM csa_reservations r
        JOIN csa_inventory i ON i.id = r.inventory_id
        WHERE i.fulfillment_cycle = ?
          AND i.focus_mode = ?
          AND r.status IN ('held', 'confirmed')
        ORDER BY r.depot, r.member_name, i.item_type
        """,
        (fulfillment_cycle, focus_mode),
    ).fetchall()

    by_member: dict[str, dict[str, Any]] = {}
    for r in rows:
        mid = r["member_id"]
        entry = by_member.setdefault(
            mid,
            {
                "member_id": mid,
                "member_name": r["member_name"],
                "depot": r["depot"],
                "base_shares": [],
                "addons": [],
                "swaps": [],
                "tour_slots": [],
            },
        )
        label = f"{r['title']} x{r['qty']}"
        if r["item_type"] == "csa_share":
            entry["base_shares"].append(label)
        elif r["item_type"] == "addon":
            entry["addons"].append(label)
        else:
            slot_time = f" ({r['slot_start_at'] or 'TBD'})"
            entry["tour_slots"].append(f"{label}{slot_time}")
        if r["swap_from"] and r["swap_to"]:
            entry["swaps"].append(f"{r['swap_from']} -> {r['swap_to']}")

    manifest_rows = list(by_member.values())

    # Render CSV
    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow(["depot", "member_id", "member_name", "base_shares", "addons", "swaps", "tour_slots"])
    for m in manifest_rows:
        writer.writerow(
            [
                m["depot"],
                m["member_id"],
                m["member_name"],
                "; ".join(m["base_shares"]),
                "; ".join(m["addons"]),
                "; ".join(m["swaps"]),
                "; ".join(m["tour_slots"]),
            ]
        )

    # Render single-sheet printable HTML
    html_rows = []
    for m in manifest_rows:
        html_rows.append(
            "<tr>"
            f"<td>{html.escape(m['depot'])}</td>"
            f"<td>{html.escape(m['member_name'])}</td>"
            f"<td>{html.escape(', '.join(m['base_shares']) or '-')}</td>"
            f"<td>{html.escape(', '.join(m['addons']) or '-')}</td>"
            f"<td>{html.escape(', '.join(m['swaps']) or '-')}</td>"
            f"<td>{html.escape(', '.join(m['tour_slots']) or '-')}</td>"
            "</tr>"
        )
    printable_html = (
        f"<!doctype html><html><head><meta charset='utf-8'><title>Unified Pack List — {html.escape(fulfillment_cycle)}</title></head>"
        f"<body><h1>Unified Manifest ({html.escape(focus_mode)}) — {html.escape(fulfillment_cycle)}</h1>"
        "<table border='1' cellspacing='0' cellpadding='6'>"
        "<thead><tr><th>Depot</th><th>Member/Guest</th><th>Base Shares</th><th>Add-ons</th><th>Swaps</th><th>Tour/U-Pick Slots</th></tr></thead>"
        f"<tbody>{''.join(html_rows)}</tbody></table></body></html>"
    )

    return {
        "fulfillment_cycle": fulfillment_cycle,
        "focus_mode": focus_mode,
        "row_count": len(manifest_rows),
        "rows": manifest_rows,
        "csv": csv_buf.getvalue(),
        "html": printable_html,
    }
