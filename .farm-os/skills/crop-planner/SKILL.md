---
name: crop-planner
description: Plan crop bed successions, detect bed-occupancy overlaps, enforce botanical family rotation rules, and validate REI/PHI intervals feeding both Production harvest schedules and Agritourism guest-exclusion buffers.
---

# Crop Planner Skill

## Workflow
1. Always query existing `crop_plans` on the target `bed_asset_id` before proposing dates.
2. Reject overlapping non-intercrop successions; require explicit `is_intercrop: true` for companion crops.
3. Check consecutive botanical families and surface a rotation warning if the previous planting shares `crop_family`.
4. Before logging any harvest, verify `occurred_at >= phi_until`.
5. For any pesticide/input log with `rei_until`, publish an active exclusion alert visible in `agritourism` mode.
6. All writes (`log_pesticide_input`, `create_crop_plan`) require HITL approval.
