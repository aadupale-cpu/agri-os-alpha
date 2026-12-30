"""OGC GeoPackage (gis/property.gpkg) + GDAL/ogr2ogr + QGIS/ArcGIS/Google Maps KML/KMZ/GeoJSON bridge (SPEC.md Sec 9.2)."""

from __future__ import annotations

import json
import math
import shutil
import sqlite3
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

GPKG_LAYERS = (
    "parcels",
    "zones",
    "beds",
    "paddocks",
    "waterlines",
    "structures",
    "trails",
    "viewpoints",
    "biosecurity_buffers",
    "contours",
)

KML_NS = "http://www.opengis.net/kml/2.2"


def init_property_gpkg(gpkg_path: Path | str) -> Path:
    """Create or open an OGC GeoPackage v1.4.0 SQLite file with all 10 farm vector layers."""
    path = Path(gpkg_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    try:
        # OGC GeoPackage application_id ('GPKG' = 0x47504B47) & user_version (10400 = v1.4.0)
        conn.execute("PRAGMA application_id = 1196444487;")
        conn.execute("PRAGMA user_version = 10400;")
        conn.execute("PRAGMA foreign_keys = ON;")

        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS gpkg_spatial_ref_sys (
                srs_name TEXT NOT NULL,
                srs_id INTEGER NOT NULL PRIMARY KEY,
                organization TEXT NOT NULL,
                organization_coordsys_id INTEGER NOT NULL,
                definition TEXT NOT NULL,
                description TEXT
            );
            INSERT OR IGNORE INTO gpkg_spatial_ref_sys VALUES
                ('WGS 84 geodetic', 4326, 'EPSG', 4326,
                 'GEOGCS["WGS 84",DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]',
                 'WGS 84 EPSG:4326');

            CREATE TABLE IF NOT EXISTS gpkg_contents (
                table_name TEXT NOT NULL PRIMARY KEY,
                data_type TEXT NOT NULL,
                identifier TEXT UNIQUE,
                description TEXT DEFAULT '',
                last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                min_x DOUBLE, min_y DOUBLE, max_x DOUBLE, max_y DOUBLE,
                srs_id INTEGER REFERENCES gpkg_spatial_ref_sys(srs_id)
            );

            CREATE TABLE IF NOT EXISTS gpkg_geometry_columns (
                table_name TEXT NOT NULL,
                column_name TEXT NOT NULL,
                geometry_type_name TEXT NOT NULL,
                srs_id INTEGER NOT NULL REFERENCES gpkg_spatial_ref_sys(srs_id),
                z TINYINT NOT NULL DEFAULT 0,
                m TINYINT NOT NULL DEFAULT 0,
                PRIMARY KEY (table_name, column_name)
            );
            """
        )

        for layer in GPKG_LAYERS:
            conn.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {layer} (
                    fid INTEGER PRIMARY KEY AUTOINCREMENT,
                    feature_id TEXT UNIQUE NOT NULL,
                    name TEXT NOT NULL,
                    guest_access TEXT NOT NULL DEFAULT 'staff_only',
                    properties_json TEXT NOT NULL DEFAULT '{{}}',
                    geom_geojson TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO gpkg_contents (table_name, data_type, identifier, description, srs_id)
                VALUES (?, 'features', ?, ?, 4326)
                """,
                (layer, layer, f"AgriOS {layer} layer"),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO gpkg_geometry_columns (table_name, column_name, geometry_type_name, srs_id, z, m)
                VALUES (?, 'geom_geojson', 'GEOMETRY', 4326, 0, 0)
                """,
                (layer,),
            )
        conn.commit()
    finally:
        conn.close()
    return path


def upsert_gpkg_feature(
    gpkg_path: Path | str,
    layer: str,
    *,
    feature_id: str,
    name: str,
    geometry: dict[str, Any],
    guest_access: str = "staff_only",
    properties: dict[str, Any] | None = None,
) -> None:
    """Insert or update a GeoJSON-geometry feature in a GeoPackage layer."""
    if layer not in GPKG_LAYERS:
        raise ValueError(f"Unknown GeoPackage layer '{layer}'")
    init_property_gpkg(gpkg_path)
    conn = sqlite3.connect(str(gpkg_path))
    try:
        conn.execute(
            f"""
            INSERT INTO {layer} (feature_id, name, guest_access, properties_json, geom_geojson)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(feature_id) DO UPDATE SET
                name = excluded.name,
                guest_access = excluded.guest_access,
                properties_json = excluded.properties_json,
                geom_geojson = excluded.geom_geojson
            """,
            (
                feature_id,
                name,
                guest_access,
                json.dumps(properties or {}, separators=(",", ":")),
                json.dumps(geometry, separators=(",", ":")),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def read_gpkg_features(
    gpkg_path: Path | str,
    layers: list[str] | None = None,
    mode_filter: str | None = None,
) -> list[dict[str, Any]]:
    """Read features from GeoPackage, optionally filtering for visitor-safe Agritourism exports."""
    init_property_gpkg(gpkg_path)
    target_layers = layers or list(GPKG_LAYERS)
    conn = sqlite3.connect(str(gpkg_path))
    conn.row_factory = sqlite3.Row
    features: list[dict[str, Any]] = []
    try:
        for layer in target_layers:
            if layer not in GPKG_LAYERS:
                continue
            rows = conn.execute(f"SELECT * FROM {layer} ORDER BY fid").fetchall()
            for r in rows:
                if mode_filter == "agritourism" and r["guest_access"] not in ("public_open", "guided_tour"):
                    continue
                props = json.loads(r["properties_json"] or "{}")
                props.update(
                    {
                        "id": r["feature_id"],
                        "name": r["name"],
                        "layer": layer,
                        "guest_access": r["guest_access"],
                    }
                )
                features.append(
                    {
                        "type": "Feature",
                        "id": r["feature_id"],
                        "properties": props,
                        "geometry": json.loads(r["geom_geojson"]),
                    }
                )
    finally:
        conn.close()
    return features


def export_geojson(
    gpkg_path: Path | str,
    out_path: Path | str,
    *,
    mode_filter: str | None = None,
) -> Path:
    """Export property.gpkg layers to standard RFC 7946 GeoJSON (WGS 84 EPSG:4326)."""
    features = read_gpkg_features(gpkg_path, mode_filter=mode_filter)
    fc = {"type": "FeatureCollection", "features": features}
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(fc, indent=2), encoding="utf-8")
    return dest


def import_geojson(gpkg_path: Path | str, geojson_path: Path | str, default_layer: str = "structures") -> int:
    """Import GeoJSON FeatureCollection into property.gpkg with zero coordinate drift."""
    data = json.loads(Path(geojson_path).read_text(encoding="utf-8"))
    count = 0
    for idx, feat in enumerate(data.get("features", [])):
        props = dict(feat.get("properties") or {})
        layer = props.get("layer", default_layer)
        if layer not in GPKG_LAYERS:
            layer = default_layer
        fid = str(feat.get("id") or props.get("id") or f"import-{idx}")
        name = str(props.get("name") or fid)
        guest_access = str(props.get("guest_access") or "staff_only")
        upsert_gpkg_feature(
            gpkg_path,
            layer,
            feature_id=fid,
            name=name,
            geometry=feat["geometry"],
            guest_access=guest_access,
            properties=props,
        )
        count += 1
    return count


def _coords_to_kml_str(coords: list[list[float]]) -> str:
    return " ".join(f"{c[0]:.8f},{c[1]:.8f},0" for c in coords)


def export_kml(
    gpkg_path: Path | str,
    out_path: Path | str,
    *,
    mode_filter: str | None = None,
    as_kmz: bool = False,
) -> Path:
    """Export property.gpkg to Google Maps / Google Earth KML or KMZ (WGS 84 EPSG:4326)."""
    features = read_gpkg_features(gpkg_path, mode_filter=mode_filter)
    ET.register_namespace("", KML_NS)
    kml = ET.Element(f"{{{KML_NS}}}kml")
    doc = ET.SubElement(kml, f"{{{KML_NS}}}Document")
    ET.SubElement(doc, f"{{{KML_NS}}}name").text = f"AgriOS Property ({mode_filter or 'all'})"

    for feat in features:
        props = feat["properties"]
        geom = feat["geometry"]
        pm = ET.SubElement(doc, f"{{{KML_NS}}}Placemark", id=str(props["id"]))
        ET.SubElement(pm, f"{{{KML_NS}}}name").text = str(props["name"])
        ext = ET.SubElement(pm, f"{{{KML_NS}}}ExtendedData")
        for key in ("layer", "guest_access"):
            d = ET.SubElement(ext, f"{{{KML_NS}}}Data", name=key)
            ET.SubElement(d, f"{{{KML_NS}}}value").text = str(props.get(key, ""))

        gtype = geom["type"]
        if gtype == "Point":
            lon, lat = geom["coordinates"][:2]
            pt = ET.SubElement(pm, f"{{{KML_NS}}}Point")
            ET.SubElement(pt, f"{{{KML_NS}}}coordinates").text = f"{lon:.8f},{lat:.8f},0"
        elif gtype == "LineString":
            ls = ET.SubElement(pm, f"{{{KML_NS}}}LineString")
            ET.SubElement(ls, f"{{{KML_NS}}}coordinates").text = _coords_to_kml_str(geom["coordinates"])
        elif gtype == "Polygon":
            poly = ET.SubElement(pm, f"{{{KML_NS}}}Polygon")
            outer = ET.SubElement(poly, f"{{{KML_NS}}}outerBoundaryIs")
            ring = ET.SubElement(outer, f"{{{KML_NS}}}LinearRing")
            ET.SubElement(ring, f"{{{KML_NS}}}coordinates").text = _coords_to_kml_str(geom["coordinates"][0])

    xml_bytes = ET.tostring(kml, encoding="utf-8", xml_declaration=True)
    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if as_kmz or dest.suffix.lower() == ".kmz":
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("doc.kml", xml_bytes)
    else:
        dest.write_bytes(xml_bytes)
    return dest


def _parse_kml_coords(text: str) -> list[list[float]]:
    pts: list[list[float]] = []
    for tok in (text or "").strip().split():
        parts = tok.split(",")
        if len(parts) >= 2:
            pts.append([float(parts[0]), float(parts[1])])
    return pts


def import_kml(gpkg_path: Path | str, kml_or_kmz_path: Path | str, default_layer: str = "structures") -> int:
    """Import Google Maps/Earth KML or KMZ back into property.gpkg with zero coordinate drift."""
    src = Path(kml_or_kmz_path)
    if src.suffix.lower() == ".kmz":
        with zipfile.ZipFile(src, "r") as zf:
            xml_bytes = zf.read("doc.kml")
    else:
        xml_bytes = src.read_bytes()

    root = ET.fromstring(xml_bytes)
    count = 0
    for idx, pm in enumerate(root.iter(f"{{{KML_NS}}}Placemark")):
        fid = pm.attrib.get("id") or f"kml-{idx}"
        name_el = pm.find(f"{{{KML_NS}}}name")
        name = name_el.text if name_el is not None and name_el.text else fid
        layer = default_layer
        guest_access = "staff_only"
        for data_el in pm.findall(f".//{{{KML_NS}}}Data"):
            val_el = data_el.find(f"{{{KML_NS}}}value")
            if data_el.attrib.get("name") == "layer" and val_el is not None and val_el.text in GPKG_LAYERS:
                layer = val_el.text
            elif data_el.attrib.get("name") == "guest_access" and val_el is not None and val_el.text:
                guest_access = val_el.text

        geom: dict[str, Any] | None = None
        pt_el = pm.find(f".//{{{KML_NS}}}Point/{{{KML_NS}}}coordinates")
        ls_el = pm.find(f".//{{{KML_NS}}}LineString/{{{KML_NS}}}coordinates")
        poly_el = pm.find(f".//{{{KML_NS}}}Polygon//{{{KML_NS}}}coordinates")
        if pt_el is not None and pt_el.text:
            pts = _parse_kml_coords(pt_el.text)
            if pts:
                geom = {"type": "Point", "coordinates": pts[0]}
        elif ls_el is not None and ls_el.text:
            geom = {"type": "LineString", "coordinates": _parse_kml_coords(ls_el.text)}
        elif poly_el is not None and poly_el.text:
            geom = {"type": "Polygon", "coordinates": [_parse_kml_coords(poly_el.text)]}

        if geom:
            upsert_gpkg_feature(
                gpkg_path,
                layer,
                feature_id=fid,
                name=name,
                geometry=geom,
                guest_access=guest_access,
            )
            count += 1
    return count


def run_ogr2ogr_if_available(src: Path | str, dst: Path | str, driver: str) -> bool:
    """Delegate format conversions (Shapefile/GeoTIFF/CRS reprojection) to GDAL ogr2ogr when installed."""
    if not shutil.which("ogr2ogr"):
        return False
    proc = subprocess.run(
        ["ogr2ogr", "-f", driver, "-t_srs", "EPSG:4326", str(dst), str(src)],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return proc.returncode == 0


def compute_slope_pct(elev_start_m: float, elev_end_m: float, horizontal_dist_m: float) -> float:
    """Compute terrain / ADA path slope grade percentage."""
    if horizontal_dist_m <= 0:
        raise ValueError("horizontal_dist_m must be strictly positive")
    return round(abs(elev_end_m - elev_start_m) / horizontal_dist_m * 100.0, 2)


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in meters between two WGS 84 points."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
