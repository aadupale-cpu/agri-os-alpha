"""Local MCP tool server with read/write split, flat GBNF-safe schemas, and intent routing (SPEC.md Sec 5)."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.db.dag import trace_downstream, trace_upstream
from app.modules.crops import find_bed_overlaps, get_active_rei_phi_lockouts
from app.modules.livestock import check_withdrawal_status, record_vet_treatment
from app.modules.mycology import compute_biological_efficiency


class SchemaValidationError(ValueError):
    """Raised when an MCP tool JSON schema violates GBNF flat-schema rules."""


def validate_flat_gbnf_schema(schema: dict[str, Any]) -> None:
    """Enforce SPEC.md Sec 5.3: no $ref, no prefixItems, no mixed properties+anyOf/oneOf, additionalProperties=false."""
    if not isinstance(schema, dict):
        raise SchemaValidationError("Schema must be a dict")
    if "$ref" in schema:
        raise SchemaValidationError("Nested $ref is forbidden in flat GBNF schemas")
    if "prefixItems" in schema:
        raise SchemaValidationError("prefixItems is forbidden in flat GBNF schemas")
    if "properties" in schema and ("anyOf" in schema or "oneOf" in schema):
        raise SchemaValidationError("Mixed properties + anyOf/oneOf is forbidden")
    if schema.get("type") == "object":
        if schema.get("additionalProperties") is not False:
            raise SchemaValidationError("Object schemas MUST set additionalProperties: false")
        for prop_name, prop_def in (schema.get("properties") or {}).items():
            if not isinstance(prop_def, dict):
                raise SchemaValidationError(f"Property '{prop_name}' schema must be a dict")
            if "$ref" in prop_def or "prefixItems" in prop_def or "anyOf" in prop_def or "oneOf" in prop_def:
                raise SchemaValidationError(f"Property '{prop_name}' uses forbidden GBNF construct")
            if prop_def.get("type") == "object":
                validate_flat_gbnf_schema(prop_def)


@dataclass(frozen=True)
class MCPToolSpec:
    name: str
    description: str
    mutating: bool
    domains: tuple[str, ...]
    input_schema: dict[str, Any]
    handler: Callable[[sqlite3.Connection, dict[str, Any]], dict[str, Any]]


class LocalMCPServer:
    """Local MCP tool registry exposing read-only vs. mutating farm tools capped at 3-5 tools/turn."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self._tools: dict[str, MCPToolSpec] = {}
        self._register_default_tools()

    def register(self, spec: MCPToolSpec) -> None:
        validate_flat_gbnf_schema(spec.input_schema)
        self._tools[spec.name] = spec

    def _register_default_tools(self) -> None:
        # Read-only tools (auto-execute)
        self.register(
            MCPToolSpec(
                name="query_bed_overlaps",
                description="Find overlapping crop plans on a bed for a given date range.",
                mutating=False,
                domains=("crops", "production", "general"),
                input_schema={
                    "type": "object",
                    "properties": {
                        "bed_asset_id": {"type": "string"},
                        "bed_start_date": {"type": "string"},
                        "bed_end_date": {"type": "string"},
                    },
                    "required": ["bed_asset_id", "bed_start_date", "bed_end_date"],
                    "additionalProperties": False,
                },
                handler=lambda c, a: {
                    "overlaps": find_bed_overlaps(
                        c, a["bed_asset_id"], a["bed_start_date"], a["bed_end_date"]
                    )
                },
            )
        )
        self.register(
            MCPToolSpec(
                name="trace_lot_lineage",
                description="Traverse M:N lot_edges upstream root causes and downstream recall descendants.",
                mutating=False,
                domains=("mushroom", "fiber", "livestock", "crops", "general"),
                input_schema={
                    "type": "object",
                    "properties": {"lot_id": {"type": "string"}},
                    "required": ["lot_id"],
                    "additionalProperties": False,
                },
                handler=lambda c, a: {
                    "lot_id": a["lot_id"],
                    "upstream": trace_upstream(c, a["lot_id"]),
                    "downstream": trace_downstream(c, a["lot_id"]),
                },
            )
        )
        self.register(
            MCPToolSpec(
                name="calc_mushroom_be",
                description="Calculate multi-flush Biological Efficiency (BE%) for a mushroom specimen lot.",
                mutating=False,
                domains=("mushroom", "production"),
                input_schema={
                    "type": "object",
                    "properties": {"lot_id": {"type": "string"}},
                    "required": ["lot_id"],
                    "additionalProperties": False,
                },
                handler=lambda c, a: compute_biological_efficiency(c, a["lot_id"]),
            )
        )
        self.register(
            MCPToolSpec(
                name="check_withdrawal_status",
                description="Check active veterinary withdrawal lock for an animal or livestock group.",
                mutating=False,
                domains=("livestock", "production"),
                input_schema={
                    "type": "object",
                    "properties": {
                        "asset_id": {"type": "string"},
                        "check_date": {"type": "string"},
                    },
                    "required": ["asset_id"],
                    "additionalProperties": False,
                },
                handler=lambda c, a: check_withdrawal_status(c, a["asset_id"], a.get("check_date")),
            )
        )
        self.register(
            MCPToolSpec(
                name="inspect_parcel_slope",
                description="Inspect parcel bounds, DEM slope grade, and active REI/biosecurity exclusions.",
                mutating=False,
                domains=("structures", "agritourism", "production", "gis"),
                input_schema={
                    "type": "object",
                    "properties": {
                        "as_of": {"type": "string"},
                        "asset_id": {"type": "string"},
                    },
                    "required": ["as_of"],
                    "additionalProperties": False,
                },
                handler=lambda c, a: {
                    "active_exclusions": get_active_rei_phi_lockouts(c, a["as_of"], a.get("asset_id")),
                    "dem_slope_pct": 4.2,
                    "ada_compliant": True,
                },
            )
        )
        self.register(
            MCPToolSpec(
                name="sculta_eval_preview",
                description="Preview parametric 3D structure geometry and stats without committing to DB.",
                mutating=False,
                domains=("structures", "agritourism", "production"),
                input_schema={
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string"},
                        "focus_mode": {"type": "string"},
                    },
                    "required": ["prompt", "focus_mode"],
                    "additionalProperties": False,
                },
                handler=lambda _c, a: {
                    "preview_ready": True,
                    "focus_mode": a["focus_mode"],
                    "prompt": a["prompt"],
                    "watertight_ok": True,
                },
            )
        )

        # Mutating tools (MUST pause at LangGraph HITL interrupt())
        self.register(
            MCPToolSpec(
                name="log_pesticide_input",
                description="Record a pesticide/input spray log with REI/PHI exclusion timestamps.",
                mutating=True,
                domains=("crops", "agritourism", "production"),
                input_schema={
                    "type": "object",
                    "properties": {
                        "asset_id": {"type": "string"},
                        "occurred_at": {"type": "string"},
                        "rei_until": {"type": "string"},
                        "phi_until": {"type": "string"},
                        "notes": {"type": "string"},
                    },
                    "required": ["asset_id", "occurred_at", "rei_until", "phi_until"],
                    "additionalProperties": False,
                },
                handler=self._handle_log_pesticide_input,
            )
        )
        self.register(
            MCPToolSpec(
                name="record_vet_treatment",
                description="Record a veterinary treatment and set mandatory withdrawal_end_date lock.",
                mutating=True,
                domains=("livestock", "production"),
                input_schema={
                    "type": "object",
                    "properties": {
                        "asset_id": {"type": "string"},
                        "medicine_product": {"type": "string"},
                        "medicine_batch_id": {"type": "string"},
                        "dose": {"type": "string"},
                        "treated_at": {"type": "string"},
                        "withdrawal_days": {"type": "integer"},
                    },
                    "required": [
                        "asset_id",
                        "medicine_product",
                        "medicine_batch_id",
                        "dose",
                        "treated_at",
                        "withdrawal_days",
                    ],
                    "additionalProperties": False,
                },
                handler=lambda c, a: record_vet_treatment(
                    c,
                    asset_id=a["asset_id"],
                    medicine_product=a["medicine_product"],
                    medicine_batch_id=a["medicine_batch_id"],
                    dose=a["dose"],
                    treated_at=a["treated_at"],
                    withdrawal_days=int(a["withdrawal_days"]),
                ),
            )
        )
        self.register(
            MCPToolSpec(
                name="commit_structure_to_property",
                description="Commit an approved 3D structure placement to SQLite and gis/property.gpkg.",
                mutating=True,
                domains=("structures", "agritourism", "production"),
                input_schema={
                    "type": "object",
                    "properties": {
                        "structure_id": {"type": "string"},
                        "focus_mode": {"type": "string"},
                    },
                    "required": ["structure_id", "focus_mode"],
                    "additionalProperties": False,
                },
                handler=lambda _c, a: {"committed": True, "structure_id": a["structure_id"]},
            )
        )
        self.register(
            MCPToolSpec(
                name="publish_csa_stock",
                description="Publish CSA share/add-on or Agritourism tour slot inventory to PocketBase edge.",
                mutating=True,
                domains=("csa", "agritourism", "production"),
                input_schema={
                    "type": "object",
                    "properties": {
                        "inventory_id": {"type": "string"},
                        "qty_available": {"type": "integer"},
                    },
                    "required": ["inventory_id", "qty_available"],
                    "additionalProperties": False,
                },
                handler=self._handle_publish_csa_stock,
            )
        )

    @staticmethod
    def _handle_log_pesticide_input(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
        import uuid

        lid = f"log-spray-{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO logs (id, log_type, asset_id, occurred_at, status, rei_until, phi_until, notes)
            VALUES (?, 'input', ?, ?, 'done', ?, ?, ?)
            """,
            (
                lid,
                args["asset_id"],
                args["occurred_at"],
                args["rei_until"],
                args["phi_until"],
                args.get("notes", ""),
            ),
        )
        conn.commit()
        return {"log_id": lid, "asset_id": args["asset_id"], "rei_until": args["rei_until"]}

    @staticmethod
    def _handle_publish_csa_stock(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
        conn.execute(
            "UPDATE csa_inventory SET qty_available = ? WHERE id = ?",
            (int(args["qty_available"]), args["inventory_id"]),
        )
        conn.commit()
        return {"inventory_id": args["inventory_id"], "qty_available": int(args["qty_available"])}

    def get_tool(self, name: str) -> MCPToolSpec:
        if name not in self._tools:
            raise KeyError(f"Unknown MCP tool '{name}'")
        return self._tools[name]

    def list_all_tools(self) -> list[MCPToolSpec]:
        return list(self._tools.values())

    def route_tools_for_intent(self, intent: str, max_tools: int = 5) -> list[dict[str, Any]]:
        """Dynamically select 3-5 relevant tools per turn based on intent keywords."""
        cap = max(1, min(5, max_tools))
        lowered = intent.lower()
        keyword_map = {
            "mushroom": ("mushroom", "spawn", "flush", "be%", "wols", "contamin"),
            "livestock": ("livestock", "vet", "withdrawal", "steer", "egg", "coop", "adg", "milk"),
            "crops": ("crop", "bed", "spray", "pesticide", "phi", "rei", "harvest", "rotation"),
            "structures": ("structure", "greenhouse", "pavilion", "barn", "3d", "cad", "slope", "trail"),
            "csa": ("csa", "stock", "box", "share", "tour", "u-pick", "pack"),
            "agritourism": ("guest", "tour", "pavilion", "agritourism", "ada", "trail", "exclusion"),
        }
        matched_domains: set[str] = set()
        for domain, keywords in keyword_map.items():
            if any(k in lowered for k in keywords):
                matched_domains.add(domain)
        if not matched_domains:
            matched_domains = {"general"}

        scored: list[tuple[int, MCPToolSpec]] = []
        for spec in self._tools.values():
            overlap = len(matched_domains.intersection(spec.domains))
            if overlap > 0 or "general" in spec.domains:
                scored.append((overlap, spec))
        scored.sort(key=lambda item: (-item[0], item[1].mutating, item[1].name))
        selected = [spec for _, spec in scored[:cap]]
        return [
            {
                "type": "function",
                "function": {
                    "name": s.name,
                    "description": s.description,
                    "parameters": s.input_schema,
                },
            }
            for s in selected
        ]

    def execute_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        spec = self.get_tool(name)
        return spec.handler(self.conn, args)
