---
name: csa-packer
description: Manage Production CSA share/add-on inventory and Agritourism tour/u-pick time-slot capacity, enforce atomic stock reservations and member swap cutoffs, and generate unified single-sheet fulfillment pack lists and guest manifests.
---

# CSA & Visitor Fulfillment Skill

## Workflow
1. All stock/slot decrements must execute atomically (`WHERE id = :item_id AND qty_available >= :qty`), rejecting oversells cleanly with HTTP 409 (`INSUFFICIENT_STOCK`).
2. Enforce member change cutoffs strictly before harvest generation.
3. Merge base shares, add-ons (eggs, flowers, mushrooms), swaps, and depot tags into one consolidated row per member on the unified pack list.
4. Pause via HITL `interrupt()` before publishing stock (`publish_csa_stock`) or changing prices (`update_box_prices`).
