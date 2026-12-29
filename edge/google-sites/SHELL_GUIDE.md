# Google Sites Static Marketing & Visitor Shell Guide

## Architectural Role (SPEC.md Section 7)
Google Sites serves **strictly** as a zero-maintenance static storefront and visitor-guide shell. It MUST NEVER embed raw Stripe Payment Links or stock-raced Google Forms for scarce perishable items (pasture eggs, mushrooms, CSA boxes) or capped Agritourism tour/u-pick time slots.

## Required Pages & Embeds
1. **Home & Farm Story**: Mission, seasonal calendar, regenerative practices, and operating hours.
2. **Pickup & Visitor Map (Agritourism-Safe Export)**:
   - Export visitor-safe KML/KMZ from `gis/property.gpkg` using `gis_bridge.export_kml(..., mode="agritourism")` (automatically excludes `staff_only` and `biosecurity_restricted` / active REI spray zones).
   - Import the Agritourism KML into a Google My Maps layer showing **Parking**, **Farm Stand Pickup Depot**, **Public Trails**, **Tasting Pavilion**, and **ADA Paths**, and embed that read-only map.
3. **Events & Tour Schedule**: Embed read-only Google Calendar showing CSA pickup windows and U-Pick/Tour sessions.
4. **Checkout Handoff (Button + QR Code)**:
   - Every "Reserve CSA Share", "Add Farm-Stand Eggs", and "Book U-Pick / Tour Slot" button links directly (or via printed QR code) to the **PocketBase Atomic Checkout Edge** (`https://<edge-host>/checkout?item=<id>`), where `POST /api/agri/reserve` enforces atomic stock decrement (`UPDATE csa_stock SET qty_available = qty_available - :qty WHERE id = :item_id AND qty_available >= :qty`) with 15-minute cart holds and HTTP 409 `INSUFFICIENT_STOCK` protection.

## Checklist Before Publishing
- [ ] Zero Stripe Payment Links on limited-inventory SKUs.
- [ ] Zero Google Forms collecting stock-constrained orders.
- [ ] Embedded map uses `agritourism`-filtered KML (no spray/quarantine zones exposed as guest paths).
- [ ] Fulfillment cutoff times match `csa_stock.cutoff_at` in PocketBase.
