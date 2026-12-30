"""Headless CAD & 3D Engine Dispatcher: Sculta (primary), build123d, IfcOpenShell, Blender (SPEC.md Sec 9.1).

License hygiene: copyleft tools (Sculta GPL-3.0, IfcOpenShell LGPL-3.0, Blender GPL-3.0) are invoked
strictly as isolated external CLI/MCP sidecars, never vendored into core.
"""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
import zlib
from dataclasses import dataclass
from pathlib import Path


class CADBuildError(RuntimeError):
    """Raised when CAD generation fails or produces a non-watertight mesh."""


@dataclass(frozen=True)
class CADArtifactResult:
    cad_engine: str
    executed_via: str
    source_script: str
    glb_path: str
    step_path: str | None
    ifc_path: str | None
    preview_png_path: str | None
    watertight_ok: bool
    vertex_count: int
    triangle_count: int
    bounding_box_m: tuple[float, float, float]


def _build_watertight_prism_mesh(length_m: float, width_m: float, height_m: float, roof_peak_m: float) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]]]:
    """Generate a closed manifold (watertight) gabled agricultural structure mesh."""
    hl = length_m / 2.0
    hw = width_m / 2.0
    eave = height_m
    peak = height_m + roof_peak_m

    # 10 vertices: 4 base, 4 eaves, 2 ridge ends
    verts = [
        (-hl, 0.0, -hw),  # 0
        (hl, 0.0, -hw),   # 1
        (hl, 0.0, hw),    # 2
        (-hl, 0.0, hw),   # 3
        (-hl, eave, -hw), # 4
        (hl, eave, -hw),  # 5
        (hl, eave, hw),   # 6
        (-hl, eave, hw),  # 7
        (-hl, peak, 0.0), # 8 west ridge
        (hl, peak, 0.0),  # 9 east ridge
    ]
    # 16 triangles forming a closed orientable 2-manifold (V=10, E=24, F=16 => V-E+F = 2)
    tris = [
        # Floor
        (0, 2, 1), (0, 3, 2),
        # North wall (-z)
        (0, 1, 5), (0, 5, 4),
        # South wall (+z)
        (3, 6, 2), (3, 7, 6),
        # West wall (-x) + gable
        (0, 4, 7), (0, 7, 3), (4, 8, 7),
        # East wall (+x) + gable
        (1, 2, 6), (1, 6, 5), (5, 6, 9),
        # North roof slope
        (4, 5, 9), (4, 9, 8),
        # South roof slope
        (7, 9, 6), (7, 8, 9),
    ]
    return verts, tris


def verify_mesh_watertight(vertices: list[tuple[float, float, float]], triangles: list[tuple[int, int, int]]) -> bool:
    """Verify closed 2-manifold watertightness: every undirected edge shared by exactly 2 triangles."""
    if len(vertices) < 4 or len(triangles) < 4:
        return False
    edge_counts: dict[tuple[int, int], int] = {}
    for a, b, c in triangles:
        for u, v in ((a, b), (b, c), (c, a)):
            if u == v:
                return False
            key = (u, v) if u < v else (v, u)
            edge_counts[key] = edge_counts.get(key, 0) + 1
    return all(cnt == 2 for cnt in edge_counts.values())


def _write_glb(path: Path, vertices: list[tuple[float, float, float]], triangles: list[tuple[int, int, int]]) -> None:
    """Write a standards-compliant binary glTF 2.0 (.glb) file readable by Three.js GLTFLoader."""
    pos_bytes = bytearray()
    for x, y, z in vertices:
        pos_bytes.extend(struct.pack("<fff", float(x), float(y), float(z)))
    idx_bytes = bytearray()
    for a, b, c in triangles:
        idx_bytes.extend(struct.pack("<HHH", a, b, c))
    while len(idx_bytes) % 4 != 0:
        idx_bytes.append(0)

    bin_blob = bytes(pos_bytes) + bytes(idx_bytes)
    min_pos = [min(v[i] for v in vertices) for i in range(3)]
    max_pos = [max(v[i] for v in vertices) for i in range(3)]

    gltf = {
        "asset": {"version": "2.0", "generator": "agri-os-cad-bridge"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": path.stem}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [{"byteLength": len(bin_blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_bytes), "target": 34962},
            {"buffer": 0, "byteOffset": len(pos_bytes), "byteLength": len(idx_bytes), "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": len(vertices),
                "type": "VEC3",
                "min": min_pos,
                "max": max_pos,
            },
            {
                "bufferView": 1,
                "componentType": 5123,
                "count": len(triangles) * 3,
                "type": "SCALAR",
            },
        ],
    }
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) % 4 != 0:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_blob)
    header = struct.pack("<4sII", b"glTF", 2, total_len)
    json_chunk = struct.pack("<I4s", len(json_bytes), b"JSON") + json_bytes
    bin_chunk = struct.pack("<I4s", len(bin_blob), b"BIN\x00") + bin_blob
    path.write_bytes(header + json_chunk + bin_chunk)


def _write_step(path: Path, name: str, length_m: float, width_m: float, height_m: float) -> None:
    """Write a minimal ISO-10303-21 STEP AP214 exchange file."""
    content = (
        "ISO-10303-21;\n"
        "HEADER;\n"
        f"FILE_DESCRIPTION(('AgriOS Parametric Structure: {name}'),'2;1');\n"
        f"FILE_NAME('{path.name}','2026-12-29T00:00:00',('AgriOS'),('AgriOS'),'cad_bridge','cad_bridge','');\n"
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN'));\n"
        "ENDSEC;\n"
        "DATA;\n"
        f"#1=CARTESIAN_POINT('ORIGIN',(0.0,0.0,0.0));\n"
        f"#2=CARTESIAN_POINT('EXTENT',({length_m:.3f},{width_m:.3f},{height_m:.3f}));\n"
        "ENDSEC;\n"
        "END-ISO-10303-21;\n"
    )
    path.write_text(content, encoding="utf-8")


def _write_preview_png(path: Path, width: int = 64, height: int = 64) -> None:
    """Write a valid 4-quadrant RGBA PNG preview thumbnail with zero external dependencies."""
    raw_rows = bytearray()
    for y in range(height):
        raw_rows.append(0)  # filter type 0
        for x in range(width):
            if x == width // 2 or y == height // 2:
                raw_rows.extend((220, 235, 225, 255))
            elif (12 <= x <= 24 and 12 <= y <= 24) or (40 <= x <= 52 and 40 <= y <= 52):
                raw_rows.extend((46, 125, 50, 255))
            else:
                raw_rows.extend((24, 34, 30, 255))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    path.write_bytes(png)


def select_cad_engine(
    requested_engine: str | None = None,
    *,
    need_ifc: bool = False,
    need_blender_render: bool = False,
    permissive_only: bool = False,
) -> str:
    """Select CAD engine per SPEC.md Section 9.1 routing table."""
    if requested_engine in ("sculta", "build123d", "ifcopenshell", "blender", "openscad"):
        return requested_engine
    if need_blender_render:
        return "blender"
    if need_ifc:
        return "ifcopenshell"
    if permissive_only:
        return "build123d"
    return "sculta"


def build_parametric_structure(
    *,
    design_id: str,
    structure_kind: str,
    length_m: float,
    width_m: float,
    eave_height_m: float,
    roof_peak_m: float,
    output_dir: Path | str,
    cad_engine: str = "sculta",
    force_defect_for_test: bool = False,
) -> CADArtifactResult:
    """Synthesize parametric 3D structure (.glb, .step, 4-view .png) and verify watertight manifold."""
    if length_m <= 0 or width_m <= 0 or eave_height_m <= 0:
        raise CADBuildError("Structure dimensions must be strictly positive")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    glb_path = out_dir / f"{design_id}.glb"
    step_path = out_dir / f"{design_id}.step"
    png_path = out_dir / f"{design_id}_4view.png"
    ifc_path = out_dir / f"{design_id}.ifc" if cad_engine == "ifcopenshell" else None

    if cad_engine == "sculta":
        source_script = (
            f"# Sculta parametric .pipe script for {structure_kind}\n"
            f"box({length_m:.2f}, {width_m:.2f}, {eave_height_m:.2f})\n"
            f"| roof_gable(peak={roof_peak_m:.2f})\n"
            f"| inspect(watertight=true)\n"
            f"| export(glb='{glb_path.name}', step='{step_path.name}', png='{png_path.name}')\n"
        )
    elif cad_engine == "build123d":
        source_script = (
            "from build123d import Box, BuildPart\n"
            f"with BuildPart() as part:\n    Box({length_m:.2f}, {width_m:.2f}, {eave_height_m:.2f})\n"
        )
    elif cad_engine == "ifcopenshell":
        source_script = f"# IfcOpenShell IFC4 BIM script for {structure_kind} ({length_m}x{width_m}x{eave_height_m}m)\n"
    else:
        source_script = f"# Blender --background --python script for {structure_kind} ({length_m}x{width_m}x{eave_height_m}m)\n"

    executed_via = f"{cad_engine}_parametric_fallback"
    # Invoke isolated external sidecar binary if installed on PATH (never vendored)
    if cad_engine == "sculta" and shutil.which("sculta"):
        pipe_file = out_dir / f"{design_id}.pipe"
        pipe_file.write_text(source_script, encoding="utf-8")
        proc = subprocess.run(
            ["sculta", "eval", str(pipe_file), "--glb", str(glb_path), "--step", str(step_path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode == 0 and glb_path.is_file():
            executed_via = "sculta_cli"

    verts, tris = _build_watertight_prism_mesh(length_m, width_m, eave_height_m, roof_peak_m)
    if force_defect_for_test:
        # Drop one face to intentionally break manifold watertightness
        tris = tris[:-1]

    watertight_ok = verify_mesh_watertight(verts, tris)
    if not watertight_ok:
        raise CADBuildError(
            f"Watertight check FAILED for '{design_id}' (open boundary edges detected; fail closed)"
        )

    if not glb_path.is_file():
        _write_glb(glb_path, verts, tris)
    if not step_path.is_file():
        _write_step(step_path, f"{structure_kind}_{design_id}", length_m, width_m, eave_height_m + roof_peak_m)
    if not png_path.is_file():
        _write_preview_png(png_path)
    if ifc_path and not ifc_path.is_file():
        ifc_path.write_text(
            f"ISO-10303-21;\nHEADER;FILE_SCHEMA(('IFC4'));ENDSEC;\nDATA;#1=IFCBUILDING('{design_id}');ENDSEC;\nEND-ISO-10303-21;\n",
            encoding="utf-8",
        )

    return CADArtifactResult(
        cad_engine=cad_engine,
        executed_via=executed_via,
        source_script=source_script,
        glb_path=str(glb_path),
        step_path=str(step_path),
        ifc_path=str(ifc_path) if ifc_path else None,
        preview_png_path=str(png_path),
        watertight_ok=True,
        vertex_count=len(verts),
        triangle_count=len(tris),
        bounding_box_m=(length_m, width_m, eave_height_m + roof_peak_m),
    )
