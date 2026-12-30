"""Mission M5 verification suite: 50-way concurrency atomic CSA/tour stock, unified pack list, sync."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from app.db.connection import init_db
from app.modules.csa import (
    CutoffPassedError,
    InsufficientStockError,
    apply_member_swap,
    generate_unified_pack_list,
    reserve_stock_atomic,
    sweep_expired_holds,
    upsert_inventory_item,
)
from app.sidecars.pocketbase_sync import PocketBaseSyncWorker


def test_50_concurrent_reservations_against_10_units_never_oversell(tmp_path: Path) -> None:
    db_file = tmp_path / "csa_concurrency.sqlite"
    conn = init_db(db_file)
    upsert_inventory_item(
        conn,
        item_id="eggs-rare-10",
        item_type="addon",
        focus_mode="production",
        sku="EGG-PASTURE-DZ",
        title="Pasture Eggs (Dozen)",
        fulfillment_cycle="2026-W22",
        qty_total=10,
        unit_price_cents=850,
        cutoff_at="2026-06-05T18:00:00+00:00",
    )
    conn.close()

    def attempt(idx: int) -> str:
        try:
            reserve_stock_atomic(
                str(db_file),
                inventory_id="eggs-rare-10",
                member_id=f"mem-{idx:02d}",
                member_name=f"Member {idx:02d}",
                depot="Downtown Depot",
                qty=1,
                now_iso="2026-06-01T12:00:00+00:00",
                idempotency_key=f"idem-{idx:02d}",
            )
            return "CONFIRMED"
        except InsufficientStockError:
            return "REJECTED_409"

    with ThreadPoolExecutor(max_workers=50) as pool:
        outcomes = list(pool.map(attempt, range(50)))

    assert outcomes.count("CONFIRMED") == 10
    assert outcomes.count("REJECTED_409") == 40

    verify_conn = init_db(db_file)
    remaining = verify_conn.execute(
        "SELECT qty_available FROM csa_inventory WHERE id = 'eggs-rare-10'"
    ).fetchone()[0]
    assert remaining == 0

    # Verify expiry sweep releases expired holds cleanly
    released = sweep_expired_holds(verify_conn, now_iso="2026-06-01T12:20:00+00:00")
    assert released == 10
    remaining_after = verify_conn.execute(
        "SELECT qty_available FROM csa_inventory WHERE id = 'eggs-rare-10'"
    ).fetchone()[0]
    assert remaining_after == 10


def test_unified_single_sheet_pack_list_consolidates_base_addon_and_swap() -> None:
    conn = init_db(":memory:")
    upsert_inventory_item(
        conn,
        item_id="share-veg",
        item_type="csa_share",
        focus_mode="production",
        sku="CSA-FULL",
        title="Full Veggie Share",
        fulfillment_cycle="2026-W22",
        qty_total=20,
        unit_price_cents=4000,
        cutoff_at="2026-06-05T18:00:00+00:00",
    )
    upsert_inventory_item(
        conn,
        item_id="addon-eggs",
        item_type="addon",
        focus_mode="production",
        sku="EGG-DZ",
        title="Pasture Eggs Add-on",
        fulfillment_cycle="2026-W22",
        qty_total=20,
        unit_price_cents=850,
        cutoff_at="2026-06-05T18:00:00+00:00",
    )

    r1 = reserve_stock_atomic(
        conn,
        inventory_id="share-veg",
        member_id="mem-alice",
        member_name="Alice Rivera",
        depot="North Barn",
        qty=1,
        now_iso="2026-06-01T10:00:00+00:00",
        auto_confirm=True,
    )
    reserve_stock_atomic(
        conn,
        inventory_id="addon-eggs",
        member_id="mem-alice",
        member_name="Alice Rivera",
        depot="North Barn",
        qty=2,
        now_iso="2026-06-01T10:01:00+00:00",
        auto_confirm=True,
    )
    apply_member_swap(
        conn,
        r1["id"],
        swap_from="Turnips",
        swap_to="Lions Mane Mushrooms",
        now_iso="2026-06-02T09:00:00+00:00",
    )

    # Swap after cutoff is rejected
    with pytest.raises(CutoffPassedError):
        apply_member_swap(
            conn,
            r1["id"],
            swap_from="Kale",
            swap_to="Basil",
            now_iso="2026-06-06T09:00:00+00:00",
        )

    pack = generate_unified_pack_list(conn, "2026-W22", focus_mode="production")
    assert pack["row_count"] == 1
    row = pack["rows"][0]
    assert row["member_name"] == "Alice Rivera"
    assert "Full Veggie Share x1" in row["base_shares"]
    assert "Pasture Eggs Add-on x2" in row["addons"]
    assert "Turnips -> Lions Mane Mushrooms" in row["swaps"]
    assert "Alice Rivera" in pack["html"]
    assert "Turnips -&gt; Lions Mane Mushrooms" in pack["html"]


@pytest.mark.asyncio
async def test_pocketbase_sync_worker_idempotent_roundtrip() -> None:
    conn = init_db(":memory:")
    upsert_inventory_item(
        conn,
        item_id="tour-sat-10am",
        item_type="tour_slot",
        focus_mode="agritourism",
        sku="TOUR-PAVILION",
        title="Saturday Orchard & Tasting Tour",
        fulfillment_cycle="2026-W22",
        qty_total=16,
        unit_price_cents=2500,
        cutoff_at="2026-06-05T18:00:00+00:00",
        slot_start_at="2026-06-06T10:00:00Z",
        slot_end_at="2026-06-06T11:30:00Z",
    )

    pushed_ids: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            pushed_ids.append(request.url.path.rsplit("/", 1)[-1])
            return httpx.Response(200, json={"ok": True}, request=request)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "hold-pb-001",
                            "item_id": "tour-sat-10am",
                            "member_id": "guest-7",
                            "member_name": "Samira Patel",
                            "depot": "Visitor Parking",
                            "qty": 2,
                            "status": "confirmed",
                            "idempotency_key": "idem-pb-001",
                        }
                    ]
                },
                request=request,
            )
        raise AssertionError(f"Unexpected {request.method} {request.url}")

    worker = PocketBaseSyncWorker(conn, transport=httpx.MockTransport(handler))
    push_res = await worker.push_inventory()
    assert push_res["pushed_count"] == 1
    assert pushed_ids == ["tour-sat-10am"]

    pull_1 = await worker.pull_confirmed_orders()
    assert pull_1["newly_imported"] == 1
    # Second pull is idempotent -> 0 duplicates
    pull_2 = await worker.pull_confirmed_orders()
    assert pull_2["newly_imported"] == 0
