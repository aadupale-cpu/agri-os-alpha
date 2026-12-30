"""WeMush WOLS 1.5 offline QR payload + Zebra ZPL thermal-transfer PP/PET label generator (SPEC.md Sec 6)."""

from __future__ import annotations

import json
from typing import Any

from app.modules.mycology import validate_wols_1_5


def build_wols_1_5_payload(
    specimen_id: str,
    stage: str,
    parents: list[str],
    substrate_recipe: str,
    clonal_generation: int,
    species: str | None = None,
    inoculated_at: str | None = None,
) -> dict[str, Any]:
    """Construct and strictly validate a compact WeMush WOLS 1.5 JSON payload."""
    payload: dict[str, Any] = {
        "schema": "wols-1.5",
        "specimen_id": specimen_id,
        "stage": stage,
        "parents": parents,
        "substrate_recipe": substrate_recipe,
        "clonalGeneration": clonal_generation,
    }
    if species:
        payload["species"] = species
    if inoculated_at:
        payload["inoculated_at"] = inoculated_at
    return validate_wols_1_5(payload)


def generate_zebra_zpl_label(
    wols_payload: dict[str, Any],
    *,
    darkness: int = 24,
    print_speed_ips: int = 3,
    label_width_dots: int = 406,
    label_height_dots: int = 203,
) -> str:
    """Generate ^XA...^XZ Zebra ZPL tuned for synthetic PP/PET labels + resin ribbon (80-95% RH cold/fruiting rooms)."""
    validated = validate_wols_1_5(wols_payload)
    compact_json = json.dumps(validated, separators=(",", ":"), ensure_ascii=True)
    # Escape ZPL control characters if present
    safe_specimen = str(validated["specimen_id"]).replace("^", "").replace("~", "")
    safe_stage = str(validated["stage"]).replace("^", "").replace("~", "")
    safe_species = str(validated.get("species", validated["substrate_recipe"]))[:28].replace("^", "").replace("~", "")

    # ^MTT = Thermal Transfer (resin/wax-resin ribbon on PP/PET synthetic media)
    # ^MD / ~SD = higher darkness for resin transfer durability
    zpl_lines = [
        "^XA",
        "^MTT",
        f"^PW{label_width_dots}",
        f"^LL{label_height_dots}",
        f"^PR{print_speed_ips}",
        f"~SD{darkness}",
        "^FO16,16^BQN,2,4",
        f"^FDQA,{compact_json}^FS",
        f"^FO170,22^A0N,26,26^FD{safe_specimen}^FS",
        f"^FO170,56^A0N,20,20^FD{safe_stage} | G{validated['clonalGeneration']}^FS",
        f"^FO170,86^A0N,18,18^FD{safe_species}^FS",
        "^FO170,118^A0N,16,16^FDWOLS 1.5 | PP/PET RESIN^FS",
        "^XZ",
    ]
    return "\n".join(zpl_lines)
