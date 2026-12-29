# Alpha Architecture Lock (2026-12-29)

- **Date:** 2026-12-29
- **Status:** Active
- **Decisions:**
  - Single SQLite WAL ledger (`backend/app/db/schema.sql`) shared by Production and Agritourism modes.
  - Universal M:N `lot_edges` transformation DAG across food crops, ornamentals, bast fiber, livestock products, and mushrooms.
  - Multi-provider OpenAI-compatible LLM router defaulting to `offline_private` (`local_llama`).
  - Zero external CDN assets in `frontend/dist/` for full offline Android APK operation.
