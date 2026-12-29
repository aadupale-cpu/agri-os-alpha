---
name: livestock-vet
description: Track livestock paddock movements, compute Average Daily Gain (ADG), enforce hard veterinary withdrawal_end_date locks on meat/milk/egg sales, and manage multi-coop FSMA 204 TLC lot merges.
---

# Livestock & Veterinary Skill

## Workflow
1. Compute `ADG = (weight_2 - weight_1) / days_elapsed` strictly from recorded weights; fail closed if inputs are missing.
2. Record every treatment in `livestock_treatments` with explicit `medicine_batch_id` and `withdrawal_days`.
3. Hard-block any meat, milk, or egg sale/slaughter/merge if `event_date <= withdrawal_end_date` for the animal or its parent group.
4. Allow variable actual milk fat/SNF overrides per cheese vat instead of static BOM ratios.
5. Pause on `record_vet_treatment` via HITL `interrupt()` before writing.
