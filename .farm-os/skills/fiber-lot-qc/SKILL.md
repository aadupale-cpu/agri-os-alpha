---
name: fiber-lot-qc
description: Enforce the 5-stage bast-fiber pipeline (harvested stalk, retting, baled storage, decorticated, graded saleable), validate 12-14% baling and 14-16% decortication moisture gates, and verify 1-to-N co-product mass balance within 2% tolerance.
---

# Bast Fiber Lot QC Skill

## Workflow
1. Enforce ordered stage transitions: `HARVESTED_STALK -> RETTING -> BALED_STORAGE -> DECORTICATED -> GRADED_SALEABLE`.
2. Block baling when `moisture_pct > 14.0%` (safe storage 12-14%).
3. Flag decortication efficiency warnings when moisture is outside `14.0-16.0%`.
4. Enforce 1-to-N mass balance (`bast_fiber + tow + hurd + dust_loss` within 2% of `input_bale_weight_kg`) and record every co-product edge in `lot_edges`.
