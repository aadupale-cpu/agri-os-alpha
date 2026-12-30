"""Idempotent offline SQLite <-> PocketBase edge sync worker (SPEC.md Section 7)."""

from __future__ import annotations

import os
import sqlite3
from typing import Any

import httpx


class PocketBaseSyncWorker:
    """Pushes local harvest/tour availability to PocketBase and pulls confirmed orders back into SQLite."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        base_url: str | None = None,
        api_token: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.conn = conn
        self.base_url = (base_url or os.environ.get("POCKETBASE_URL", "http://127.0.0.1:8090")).rstrip("/")
        self.api_token = api_token or os.environ.get("POCKETBASE_API_TOKEN", "")
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_token:
            headers["Authorization"] = f"Bearer {self.api_token}"
        return headers

    async def push_inventory(self) -> dict[str, Any]:
        """Idempotently push local SQLite csa_inventory rows to PocketBase edge."""
        rows = self.conn.execute("SELECT * FROM csa_inventory").fetchall()
        pushed = 0
        async with httpx.AsyncClient(transport=self._transport, timeout=15.0) as client:
            for row in rows:
                payload = dict(row)
                resp = await client.put(
                    f"{self.base_url}/api/collections/csa_stock/records/{payload['id']}",
                    json=payload,
                    headers=self._headers(),
                )
                resp.raise_for_status()
                pushed += 1
        return {"pushed_count": pushed}

    async def pull_confirmed_orders(self) -> dict[str, Any]:
        """Idempotently pull confirmed reservations from PocketBase into local SQLite."""
        async with httpx.AsyncClient(transport=self._transport, timeout=15.0) as client:
            resp = await client.get(
                f"{self.base_url}/api/collections/csa_holds/records",
                params={"filter": "status='confirmed'"},
                headers=self._headers(),
            )
            resp.raise_for_status()
            items = resp.json().get("items", [])

        imported = 0
        for item in items:
            idem = item.get("idempotency_key") or item["id"]
            exists = self.conn.execute(
                "SELECT id FROM csa_reservations WHERE id = ? OR idempotency_key = ?",
                (item["id"], idem),
            ).fetchone()
            if exists:
                self.conn.execute(
                    "UPDATE csa_reservations SET status = ? WHERE id = ?",
                    (item.get("status", "confirmed"), exists["id"]),
                )
                continue
            self.conn.execute(
                """
                INSERT INTO csa_reservations (
                    id, inventory_id, member_id, member_name, depot, qty,
                    status, idempotency_key, expires_at, swap_from, swap_to
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["id"],
                    item["item_id"],
                    item["member_id"],
                    item["member_name"],
                    item.get("depot", "farm_stand"),
                    int(item["qty"]),
                    item.get("status", "confirmed"),
                    idem,
                    item.get("expires_at", "2099-01-01T00:00:00Z"),
                    item.get("swap_from"),
                    item.get("swap_to"),
                ),
            )
            imported += 1
        self.conn.commit()
        return {"pulled_total": len(items), "newly_imported": imported}
