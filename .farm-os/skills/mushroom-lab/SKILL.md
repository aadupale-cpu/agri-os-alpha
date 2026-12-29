---
name: mushroom-lab
description: Manage mushroom liquid culture, grain spawn, and fruiting block M:N lot_edges lineage, validate WeMush WOLS 1.5 payloads, compute multi-flush Biological Efficiency (BE%), and trace contamination root causes to sibling batches.
---

# Mushroom Lab Skill

## Workflow
1. Validate every specimen payload against WeMush WOLS 1.5 (`specimen_id`, `stage`, `parents`, `substrate_recipe`, `clonalGeneration`).
2. Record all 1-to-N inoculations and expansions in `lot_edges` with cycle detection.
3. Compute `BE% = (total_fresh_harvest_kg / dry_substrate_kg) * 100` across all flushes.
4. On contamination, traverse `lot_edges` upstream to the parent grain spawn and liquid culture, and flag sibling fruiting blocks as `suspect`.
5. Keep sterile lab rooms marked `biosecurity_restricted` in `agritourism` mode.
