"""FastAPI local hub server + REST endpoints + SSE stream for Dual-Mode AgriOS (SPEC.md Sec 1-9)."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.agent_os.mcp_server import LocalMCPServer
from app.agent_os.skill_loader import SkillLoader
from app.db.connection import init_db
from app.db.dag import export_dag_graph
from app.db.seed import seed_demo_farm
from app.modules.crops import get_active_rei_phi_lockouts
from app.modules.csa import (
    CutoffPassedError,
    InsufficientStockError,
    generate_unified_pack_list,
    reserve_stock_atomic,
)
from app.modules.livestock import check_withdrawal_status, compute_adg
from app.modules.mycology import compute_biological_efficiency
from app.modules.nursery import compute_weekly_bench_occupancy, reconcile
from app.modules.structures import (
    StructurePlacementError,
    commit_approved_structure,
    plan_structure_from_prompt,
)
from app.sidecars.gis_bridge import export_geojson, export_kml, read_gpkg_features
from app.sidecars.zpl_wols import build_wols_1_5_payload, generate_zebra_zpl_label

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = Path(os.environ.get("AGRI_OS_DB_PATH", str(REPO_ROOT / "backend" / "agri_os.sqlite")))
DEFAULT_GPKG_PATH = Path(os.environ.get("AGRI_OS_GPKG_PATH", str(REPO_ROOT / "gis" / "property.gpkg")))
DEFAULT_MODELS_DIR = REPO_ROOT / "gis" / "models"


class StructurePromptRequest(BaseModel):
    prompt_text: str = Field(min_length=4)
    focus_mode: Literal["production", "agritourism", "hybrid"] = "production"
    anchor_lat: float = 38.5458
    anchor_lon: float = -121.7385
    annual_rainfall_mm: float = 950.0
    slope_pct: float = 4.2
    setback_clearance_m: float = 6.0
    ada_path_grade_pct: float = 4.8
    as_of: str = "2026-06-01T12:00:00Z"


class HITLDecisionRequest(BaseModel):
    proposal_id: str
    approved: bool
    reason: str = ""


class ReserveRequest(BaseModel):
    inventory_id: str
    member_id: str
    member_name: str
    depot: str = "Farm Stand"
    qty: int = Field(default=1, ge=1)
    idempotency_key: str | None = None
    now_iso: str | None = None


class WolsZplRequest(BaseModel):
    specimen_id: str
    stage: str = "FRUITING"
    parents: list[str] = Field(default_factory=list)
    substrate_recipe: str = "Oak + Soy Hull 50/50"
    clonal_generation: int = 1
    species: str | None = "Hericium erinaceus"


def create_app(
    db_path: Path | str | None = None,
    gpkg_path: Path | str | None = None,
    models_dir: Path | str | None = None,
) -> FastAPI:
    app = FastAPI(title="Offline-First Agricultural OS", version="0.1.0-alpha")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    resolved_db = Path(db_path) if db_path else DEFAULT_DB_PATH
    resolved_gpkg = Path(gpkg_path) if gpkg_path else DEFAULT_GPKG_PATH
    resolved_models = Path(models_dir) if models_dir else DEFAULT_MODELS_DIR

    conn: sqlite3.Connection = init_db(resolved_db)
    seed_demo_farm(conn, resolved_gpkg, resolved_models)

    pending_proposals: dict[str, dict[str, Any]] = {}
    sse_subscribers: list[asyncio.Queue[dict[str, Any]]] = []
    skill_loader = SkillLoader(REPO_ROOT / ".farm-os")
    mcp_server = LocalMCPServer(conn)

    async def broadcast_event(event_type: str, payload: dict[str, Any]) -> None:
        msg = {"event": event_type, "data": payload}
        for q in sse_subscribers:
            await q.put(msg)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "mode_support": ["production", "agritourism"],
            "skills_indexed": len(skill_loader.get_index()),
            "mcp_tools": len(mcp_server.list_all_tools()),
        }

    @app.get("/api/dashboard")
    def get_dashboard(
        mode: Literal["production", "agritourism"] = Query(default="production"),
        as_of: str = Query(default="2026-06-01T12:00:00Z"),
    ) -> dict[str, Any]:
        crop_plans = [
            dict(r)
            for r in conn.execute(
                """
                SELECT cp.*, a.name AS bed_name
                FROM crop_plans cp JOIN assets a ON a.id = cp.bed_asset_id
                ORDER BY cp.bed_asset_id, cp.bed_start_date
                """
            ).fetchall()
        ]
        lockouts = get_active_rei_phi_lockouts(conn, as_of=as_of)
        benches = [r["asset_id"] for r in conn.execute("SELECT asset_id FROM nursery_benches").fetchall()]
        bench_heatmap = {
            b: [o.__dict__ for o in compute_weekly_bench_occupancy(conn, b)]
            for b in benches
        }
        flower_reconciliation = reconcile(
            {"Dahlia": 145, "Zinnia": 92, "Ranunculus": 78, "Lisianthus": 110},
            {"Dahlia": 120, "Zinnia": 110, "Ranunculus": 80, "Lisianthus": 95},
        )
        fiber_lots = [
            dict(r)
            for r in conn.execute(
                """
                SELECT l.id, l.tlc, l.sku_or_taxon, l.stage, l.qty_remaining, l.unit,
                       f.retting_method, f.moisture_pct, f.end_use
                FROM lots l LEFT JOIN fiber_lots f ON f.lot_id = l.id
                WHERE l.domain = 'fiber'
                """
            ).fetchall()
        ]
        withdrawals = [
            dict(r)
            for r in conn.execute(
                """
                SELECT t.*, a.name AS asset_name
                FROM livestock_treatments t JOIN assets a ON a.id = t.asset_id
                ORDER BY t.withdrawal_end_date DESC
                """
            ).fetchall()
        ]
        be_stats = []
        for s in conn.execute("SELECT lot_id FROM mycology_specimens").fetchall():
            be_stats.append(compute_biological_efficiency(conn, s["lot_id"]))

        inventory = [dict(r) for r in conn.execute("SELECT * FROM csa_inventory ORDER BY focus_mode, id").fetchall()]
        structures = [
            {
                **dict(r),
                "stats": json.loads(r["stats_json"] or "{}"),
            }
            for r in conn.execute("SELECT * FROM structure_designs ORDER BY created_at DESC").fetchall()
        ]
        gis_features = read_gpkg_features(resolved_gpkg, mode_filter="agritourism" if mode == "agritourism" else None)
        pack_list = generate_unified_pack_list(conn, "2026-W22", focus_mode=mode)

        return {
            "mode": mode,
            "as_of": as_of,
            "production": {
                "crop_plans": crop_plans,
                "lockouts": lockouts,
                "bench_heatmap": bench_heatmap,
                "flower_reconciliation": flower_reconciliation,
                "fiber_lots": fiber_lots,
                "livestock_adg": [
                    {"label": "W18", "adg_kg_day": compute_adg(240, 250.5, 7)},
                    {"label": "W19", "adg_kg_day": compute_adg(250.5, 261.7, 7)},
                    {"label": "W20", "adg_kg_day": compute_adg(261.7, 273.6, 7)},
                    {"label": "W21", "adg_kg_day": compute_adg(273.6, 284.8, 7)},
                ],
                "withdrawals": withdrawals,
                "steer_104_status": check_withdrawal_status(conn, "steer-104", check_date=as_of[:10]),
                "mushroom_be": be_stats,
                "dag": export_dag_graph(conn, domain="mushroom"),
            },
            "agritourism": {
                "tour_slots": [i for i in inventory if i["focus_mode"] == "agritourism"],
                "trail_profile": [
                    {"dist_m": 0, "elev_m": 102.0, "grade_pct": 2.1, "ada_ok": True},
                    {"dist_m": 120, "elev_m": 105.4, "grade_pct": 2.8, "ada_ok": True},
                    {"dist_m": 250, "elev_m": 111.6, "grade_pct": 4.8, "ada_ok": True},
                    {"dist_m": 400, "elev_m": 116.2, "grade_pct": 3.1, "ada_ok": True},
                    {"dist_m": 550, "elev_m": 112.0, "grade_pct": 2.8, "ada_ok": True},
                ],
                "exclusion_alerts": lockouts,
                "biosecurity_zones": [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, name, asset_type, guest_access, geojson FROM assets WHERE guest_access = 'biosecurity_restricted'"
                    ).fetchall()
                ],
            },
            "csa_inventory": inventory,
            "pack_list": pack_list,
            "structures": structures,
            "gis_features": gis_features,
            "pending_hitl": list(pending_proposals.values()),
            "skills": [
                {"name": m.name, "description": m.description, "approx_tokens": m.approx_meta_tokens}
                for m in skill_loader.get_index().values()
            ],
        }

    @app.get("/api/dag")
    def get_dag(domain: str | None = None) -> dict[str, Any]:
        return export_dag_graph(conn, domain=domain)

    @app.post("/api/structures/plan")
    async def api_plan_structure(req: StructurePromptRequest) -> dict[str, Any]:
        try:
            proposal = plan_structure_from_prompt(
                conn,
                prompt_text=req.prompt_text,
                focus_mode=req.focus_mode,
                anchor_lat=req.anchor_lat,
                anchor_lon=req.anchor_lon,
                models_dir=resolved_models,
                gpkg_path=resolved_gpkg,
                as_of=req.as_of,
                annual_rainfall_mm=req.annual_rainfall_mm,
                slope_pct=req.slope_pct,
                setback_clearance_m=req.setback_clearance_m,
                ada_path_grade_pct=req.ada_path_grade_pct,
            )
        except StructurePlacementError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        pending_proposals[proposal["design_id"]] = proposal
        await broadcast_event("hitl_approval_required", proposal["hitl_interrupt"])
        return proposal

    @app.post("/api/hitl/decision")
    async def api_hitl_decision(req: HITLDecisionRequest) -> dict[str, Any]:
        proposal = pending_proposals.pop(req.proposal_id, None)
        if not proposal:
            raise HTTPException(status_code=404, detail=f"Pending proposal '{req.proposal_id}' not found")
        res = commit_approved_structure(conn, proposal, approved=req.approved)
        await broadcast_event("hitl_resolved", {**res, "approved": req.approved, "reason": req.reason})
        return res

    @app.post("/api/csa/reserve")
    def api_reserve_csa(req: ReserveRequest) -> dict[str, Any]:
        try:
            return reserve_stock_atomic(
                conn,
                inventory_id=req.inventory_id,
                member_id=req.member_id,
                member_name=req.member_name,
                depot=req.depot,
                qty=req.qty,
                idempotency_key=req.idempotency_key,
                now_iso=req.now_iso or "2026-06-01T12:00:00+00:00",
            )
        except (InsufficientStockError, CutoffPassedError) as exc:
            raise HTTPException(status_code=409, detail={"error": exc.error_code, "message": str(exc)}) from exc

    @app.get("/api/csa/pack-list")
    def api_pack_list(
        cycle: str = "2026-W22",
        mode: Literal["production", "agritourism"] = "production",
    ) -> dict[str, Any]:
        return generate_unified_pack_list(conn, cycle, focus_mode=mode)

    @app.post("/api/sidecars/zpl")
    def api_generate_zpl(req: WolsZplRequest) -> dict[str, Any]:
        wols = build_wols_1_5_payload(
            specimen_id=req.specimen_id,
            stage=req.stage,
            parents=req.parents,
            substrate_recipe=req.substrate_recipe,
            clonal_generation=req.clonal_generation,
            species=req.species,
        )
        return {"wols": wols, "zpl": generate_zebra_zpl_label(wols)}

    @app.get("/api/gis/export")
    def api_gis_export(
        fmt: Literal["kml", "geojson"] = "kml",
        mode: Literal["production", "agritourism"] = "production",
    ) -> PlainTextResponse:
        mode_filter = "agritourism" if mode == "agritourism" else None
        with tempfile.TemporaryDirectory() as td:
            if fmt == "kml":
                out = export_kml(resolved_gpkg, Path(td) / f"property_{mode}.kml", mode_filter=mode_filter)
                return PlainTextResponse(out.read_text(encoding="utf-8"), media_type="application/vnd.google-earth.kml+xml")
            out = export_geojson(resolved_gpkg, Path(td) / f"property_{mode}.geojson", mode_filter=mode_filter)
            return PlainTextResponse(out.read_text(encoding="utf-8"), media_type="application/geo+json")

    @app.get("/api/models/{filename}")
    def api_get_model(filename: str) -> FileResponse:
        safe_name = Path(filename).name
        target = resolved_models / safe_name
        if not target.is_file():
            raise HTTPException(status_code=404, detail="Model asset not found")
        return FileResponse(target)

    @app.get("/api/events/stream")
    async def api_events_stream() -> StreamingResponse:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        sse_subscribers.append(queue)

        async def event_gen():
            try:
                yield f"event: connected\ndata: {json.dumps({'status': 'connected', 'offline_first': True})}\n\n"
                while True:
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n"
                    except TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                if queue in sse_subscribers:
                    sse_subscribers.remove(queue)

        return StreamingResponse(event_gen(), media_type="text/event-stream")

    return app


app = create_app()
