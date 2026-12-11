# -*- coding: utf-8 -*-
# Copied from gmd_processing_tools/_coprocessing/db/gpkg_manager.py (commit a7f18b3) for EARF Post-Processing
# (v2), keeping only what _earf_v2 uses. Changed since: name and metadata lookups read the loaded POPCEN /
# GeoPackage rows (db/lookups.py) instead of a SQLite copy; plain relative imports. _coprocessing is not imported.
"""
CO Processing — Consolidated EA GeoPackage Database Manager
------------------------------------------------------------
Manages a persistent, updatable master GeoPackage (`consolidated_ea.gpkg`)
that merges and deduplicates spatial Enumeration Area (EA) polygon layers
across multiple municipal or provincial uploads.

Features:
  - Normalizes all input geometries to EPSG:4326 (WGS 84).
  - Enforces MultiPolygon geometry.
  - Automatically calculates 11-digit PSGC geocodes.
  - Spatial upsert: updates existing geocodes or appends new EAs.
  - Tracks source file name and update timestamp for provenance.
  - Ultra-fast indexed queries via SQLite/OGR.
"""

import os
import datetime
from typing import Dict, List, Optional, Set, Tuple, Any, Union

from qgis.core import (
    Qgis,
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsCoordinateTransformContext,
    QgsFeature,
    QgsField,
    QgsFields,
    QgsGeometry,
    QgsProject,
    QgsVectorFileWriter,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QVariant

import uuid
import re

from .database import compute_recoded_enumeration_areas
from .lookups import at_level, text

from ..core.algorithm import build_geocode, ea_code_of, GPKG_EARF_FIELDS, to_whole_number_str


GPKG_FILENAME = "consolidated_ea.gpkg"
MASTER_LAYER_NAME = "consolidated_ea"
TARGET_CRS_AUTHID = "EPSG:4326"


# ---------------------------------------------------------------------------
# Reconciled Geocode Matching GPKG Exporter
# Schema strictly matches the standard 2026 EARF attribute specifications:
#   fid, map_uuid, ea_geocode, bgy_geocode, province_code, city_mun_code,
#   barangay_code, ean, region_code, region, province, city_mun, barangay,
#   name, code, correspondence_geocode, remarks, hhcount, bldgcount, ea_type, sy
# ---------------------------------------------------------------------------

MATCHED_GPKG_FIELD_DEFINITIONS = [
    ("map_uuid", QVariant.String),
    ("ea_geocode", QVariant.String),
    ("bgy_geocode", QVariant.String),
    ("province_code", QVariant.String),
    ("city_mun_code", QVariant.String),
    ("barangay_code", QVariant.String),
    ("ean", QVariant.String),
    ("region_code", QVariant.String),
    ("region", QVariant.String),
    ("province", QVariant.String),
    ("city_mun", QVariant.String),
    ("barangay", QVariant.String),
    ("name", QVariant.String),
    ("code", QVariant.String),
    ("correspondence_geocode", QVariant.String),
    ("remarks", QVariant.String),
    ("hhcount", QVariant.Int),
    ("bldgcount", QVariant.Int),
    ("ea_type", QVariant.String),
    ("sy", QVariant.String),
]

# Step D rules (docs/reviews/earf_post_processing_refactor_plan.md). Each problem is written to the `issues` list
# that export_matched_records_to_gpkg is given; nothing is renumbered, invented or dropped without an entry.
REGION_CODE_FIELDS = ("region_code", "reg_code", "regcode")  # source field names, any letter case
REPAIR_MAX_AREA_CHANGE = 0.01  # a repair that changes the area by more than 1 % is not used: original kept, flagged
_MAP_UUID_NAMESPACE = uuid.UUID("6f1d4a52-3c2b-5e8a-9b0e-0d2a7c1e5f43")  # fixed: same inputs, same map_uuid


def source_region_code(attrs: Dict[str, Any]) -> str:
    """region_code from the source polygon's own fields (region_code / reg_code / regcode, any case)."""
    by_lower = {str(k).lower(): v for k, v in attrs.items()}
    for k in REGION_CODE_FIELDS:
        v = to_whole_number_str(by_lower.get(k) or "").strip()
        if v and v.lower() not in ("null", "nan", "none"):
            return v
    return ""


def derived_map_uuid(base_uuid: str, ea_geocode: str, n: int) -> str:
    """Deterministic map_uuid for an EA whose source uuid is missing or already written (was a random uuid4)."""
    return str(uuid.uuid5(_MAP_UUID_NAMESPACE, f"{base_uuid}|{ea_geocode}|{n}"))


def repaired_polygon(geom: QgsGeometry) -> Tuple[QgsGeometry, str, str]:
    """(geometry to write, issue kind, detail). Valid polygons pass unchanged (kind "")."""
    if geom.isGeosValid():
        return geom, "", ""
    errors = geom.validateGeometry(Qgis.GeometryValidationEngine.Geos)
    why = errors[0].what() if errors else "invalid geometry"
    if errors and errors[0].hasWhere():
        why += f" at {errors[0].where().toString(6)}"
    fixed = geom.makeValid(Qgis.MakeValidMethod.Structure)
    if fixed.isMultipart() or QgsWkbTypes.flatType(fixed.wkbType()) == QgsWkbTypes.GeometryCollection:
        fixed = QgsGeometry.collectGeometry([p for p in fixed.asGeometryCollection()
                                             if p.type() == QgsWkbTypes.PolygonGeometry])
    before, after = geom.area(), fixed.area()
    change = abs(after - before) / before if before else 1.0
    if fixed.isEmpty() or not fixed.isGeosValid() or change > REPAIR_MAX_AREA_CHANGE:
        return geom, "INVALID_GEOMETRY_NOT_REPAIRED", (
            f"{why}; repair would change the area by {change:.3%} (limit {REPAIR_MAX_AREA_CHANGE:.0%}) "
            f"or not give a valid polygon, so the original is written: fix it in the source")
    return fixed, "GEOMETRY_REPAIRED", f"{why}; repaired (makeValid Structure), area change {change:.3%}"


def export_matched_records_to_gpkg(
    records: List[Dict[str, Any]],
    out_gpkg_path: str,
    layer_name: str = "ea2026",
    crs_auth_id: str = "EPSG:4326",
    geometry_sources: Optional[List[Union[str, QgsVectorLayer]]] = None,
    popcen_rows: Optional[List[Dict[str, Any]]] = None,
    gpkg_rows: Optional[List[Dict[str, Any]]] = None,
    progress_callback=None,
    city_mun: Optional[str] = None,
    issues: Optional[List[Dict[str, str]]] = None,
) -> Tuple[int, int]:
    """
    Exports reconciled matched records to a GeoPackage vector layer matching
    the exact attribute schema specified:
      fid, map_uuid, ea_geocode, bgy_geocode, province_code, city_mun_code,
      barangay_code, ean, region_code, region, province, city_mun, barangay,
      name, code, correspondence_geocode, remarks, hhcount, bldgcount, ea_type, sy

    Returns:
      (total_features_written, features_with_geometry_count)
    """
    if not records:
        return 0, 0

    target_pppmm = str(city_mun).strip()[:5] if (city_mun and len(str(city_mun).strip()) >= 5 and str(city_mun).strip()[:5].isdigit()) else ""
    target_crs = QgsCoordinateReferenceSystem(crs_auth_id)

    def report(kind: str, ea_geocode: str, m_uuid: str, detail: str) -> None:
        if issues is not None:
            issues.append({"issue": kind, "ea_geocode": ea_geocode or "", "map_uuid": m_uuid or "", "detail": detail})

    # 1. Geographic name lookups from the loaded POPCEN rows
    reg_lookup: Dict[str, str] = {}
    prov_lookup: Dict[str, Tuple[str, str]] = {}
    mun_lookup: Dict[str, str] = {}
    brgy_lookup: Dict[str, str] = {}

    for r in at_level(popcen_rows, "1 - Region"):
        k, v = text(r, "region_code"), text(r, "geographic_name")
        if k and v:
            reg_lookup[k.strip()] = v.strip()
    for r in at_level(popcen_rows, "2 - Province"):
        k, v = text(r, "province_code"), text(r, "geographic_name")
        if k and v:
            prov_lookup[k.strip()] = (v.strip(), text(r, "region_code").strip())
    for r in at_level(popcen_rows, "3 - City"):
        k, v = text(r, "province_code") + text(r, "city_mun_code"), text(r, "geographic_name")
        if k and v:
            mun_lookup[k.strip()] = v.strip()
    for r in at_level(popcen_rows, "4 - Barangay"):
        k = text(r, "province_code") + text(r, "city_mun_code") + text(r, "barangay_code")
        v = text(r, "geographic_name")
        if k and v:
            brgy_lookup[k.strip()] = v.strip()

    # 2. Metadata cache from the loaded GeoPackage rows
    gpkg_meta: Dict[str, Dict[str, Any]] = {}
    gpkg_meta_by_uuid: Dict[str, Dict[str, Any]] = {}
    gpkg_meta_by_bgy_ean: Dict[Tuple[str, str], Dict[str, Any]] = {}
    target_source_files: Set[str] = set()
    g_cols = {k for r in gpkg_rows or () for k in r}
    fean_col = "final_ean" if "final_ean" in g_cols else ("recoded_ean" if "recoded_ean" in g_cols else "")
    for r in gpkg_rows or ():
        if target_pppmm and text(r, "geocode")[:5] != target_pppmm:
            continue
        gc = text(r, "geocode").strip()
        m_uuid = text(r, "map_uuid").strip()
        ean_val = text(r, "ean").strip()
        fean_val = text(r, fean_col).strip() if fean_col else ""
        sf_val = text(r, "source_file").strip()
        if sf_val:
            target_source_files.add(os.path.basename(sf_val).lower())
        meta_item = {
            "map_uuid": m_uuid,
            "region": text(r, "region"),
            "province": text(r, "province"),
            "city_mun": text(r, "city_mun"),
            "barangay": text(r, "barangay"),
            "name": text(r, "name"),
            "code": text(r, "code"),
            "remarks": text(r, "remarks"),
            "hh_count": text(r, "hh_count") or text(r, "hhcount"),
            "bldg_count": text(r, "bldg_count") or text(r, "bldgcount"),
            "sy": text(r, "sy"),
            "ea_type": text(r, "ea_type"),
            "ean": ean_val,
            "final_ean": fean_val,
        }
        if gc:
            gpkg_meta[gc] = meta_item
        if m_uuid:
            gpkg_meta_by_uuid[m_uuid] = meta_item
        if len(gc) >= 8 and ean_val:
            gpkg_meta_by_bgy_ean[(gc[:8], ean_val.zfill(6))] = meta_item

    # 3. Geometry and attribute collection from provided sources
    raw_polygons: List[Dict[str, Any]] = []
    geom_by_uuid: Dict[str, QgsGeometry] = {}
    geom_by_gc: Dict[str, QgsGeometry] = {}
    geom_by_bgy_ean: Dict[Tuple[str, str], QgsGeometry] = {}
    orig_attrs_by_uuid: Dict[str, Dict[str, Any]] = {}
    orig_attrs_by_gc: Dict[str, Dict[str, Any]] = {}
    orig_attrs_by_bgy_ean: Dict[Tuple[str, str], Dict[str, Any]] = {}
    gpkg_counts_by_uuid: Dict[str, Tuple[Any, Any]] = {}
    gpkg_counts_by_gc: Dict[str, Tuple[Any, Any]] = {}
    gpkg_counts_by_bgy_ean: Dict[Tuple[str, str], Tuple[Any, Any]] = {}

    if geometry_sources:
        seen_src_keys: Set[str] = set()
        num_loaded_sources = 0
        for s_idx, src in enumerate(geometry_sources):
            if progress_callback:
                progress_callback(int((s_idx / max(len(geometry_sources), 1)) * 30), "Reading input geometry sources...")

            src_layers: List[QgsVectorLayer] = []
            if isinstance(src, QgsVectorLayer):
                if src.isValid() and src.geometryType() == QgsWkbTypes.PolygonGeometry:
                    s_key = f"lyr:{src.id()}"
                    if s_key not in seen_src_keys:
                        seen_src_keys.add(s_key)
                        src_layers.append(src)
            elif isinstance(src, str) and src.strip():
                raw_path = src.strip()
                base_fpath = raw_path.split("|")[0]
                s_key = f"path:{os.path.normcase(os.path.abspath(base_fpath))}|{raw_path}"
                if s_key in seen_src_keys:
                    continue
                seen_src_keys.add(s_key)
                if target_pppmm and target_source_files:
                    bname_low = os.path.basename(base_fpath).lower()
                    if bname_low not in target_source_files and target_pppmm not in bname_low:
                        continue
                if os.path.exists(base_fpath):
                    if "|layername=" in raw_path:
                        tbl = raw_path.split("|layername=")[1].split("|")[0]
                        lyr = QgsVectorLayer(raw_path, tbl, "ogr")
                        if lyr.isValid() and lyr.geometryType() == QgsWkbTypes.PolygonGeometry:
                            src_layers.append(lyr)
                    else:
                        try:
                            from .database import get_gpkg_polygon_layer_info
                            has_poly, tables, _ = get_gpkg_polygon_layer_info(base_fpath)
                        except Exception:
                            has_poly, tables = True, []

                        if tables:
                            for tbl in tables:
                                lyr = QgsVectorLayer(f"{base_fpath}|layername={tbl}", tbl, "ogr")
                                if lyr.isValid() and lyr.geometryType() == QgsWkbTypes.PolygonGeometry:
                                    src_layers.append(lyr)
                        else:
                            lyr = QgsVectorLayer(base_fpath, os.path.basename(base_fpath), "ogr")
                            if lyr.isValid() and lyr.geometryType() == QgsWkbTypes.PolygonGeometry:
                                src_layers.append(lyr)

            # Output CRS is always crs_auth_id (EPSG:4326, decided 2026-12-10; Output QA SPA-01 requires it).
            # The original kept the first source layer's CRS instead.
            for lyr in src_layers:
                num_loaded_sources += 1
                reproject = lyr.crs().isValid() and lyr.crs() != target_crs
                transform = None
                if reproject:
                    t_ctx = QgsProject.instance().transformContext() or QgsCoordinateTransformContext()
                    transform = QgsCoordinateTransform(lyr.crs(), target_crs, t_ctx)

                field_names = [f.name() for f in lyr.fields()]
                fnames_lower = {f.lower(): f for f in field_names}

                for feat in lyr.getFeatures():
                    if not feat.hasGeometry() or feat.geometry().isEmpty():
                        continue
                    geom = feat.geometry()
                    if reproject and transform:
                        try:
                            geom.transform(transform)
                        except Exception as err:
                            # an untransformed polygon would be written in the wrong CRS
                            raise RuntimeError(f"could not reproject a polygon of {lyr.name()} from "
                                               f"{lyr.crs().authid()} to {target_crs.authid()}: {err}") from err

                    attrs = {f: feat[f] for f in field_names}
                    gc = build_geocode(attrs, GPKG_EARF_FIELDS)
                    if target_pppmm and gc and len(gc) >= 5 and gc[:5] != target_pppmm:
                        continue

                    m_uuid = ""
                    for u_k in ("map_uuid", "uuid"):
                        if u_k in fnames_lower:
                            val = feat[fnames_lower[u_k]]
                            if val is not None and str(val).strip().lower() not in ("null", "nan", ""):
                                m_uuid = str(val).strip()
                                break

                    ean = ""
                    for e_k in ("new_ean", "ean", "ea"):
                        if e_k in fnames_lower:
                            val = feat[fnames_lower[e_k]]
                            if val is not None and str(val).strip().lower() not in ("null", "nan", ""):
                                ean = to_whole_number_str(val).strip()
                                break
                    if not ean:  # as the reader: a real 6-digit code, else the geocode's EA
                        ean = ea_code_of(feat[fnames_lower["code"]]) if "code" in fnames_lower else ""
                        ean = ean or (gc[8:] if len(gc) == 14 and gc.isdigit() else "")

                    bgy = gc[:8] if len(gc) >= 8 else ""

                    f_hh = None
                    for h_k in ("hh_count", "hhcount", "hh"):
                        if h_k in fnames_lower:
                            val = feat[fnames_lower[h_k]]
                            if val is not None and str(val).strip().lower() not in ("null", "nan", ""):
                                f_hh = val
                                break

                    f_bldg = None
                    for b_k in ("bldg_count",):
                        if b_k in fnames_lower:
                            val = feat[fnames_lower[b_k]]
                            if val is not None and str(val).strip().lower() not in ("null", "nan", ""):
                                f_bldg = val
                                break

                    ean_norm = ean.zfill(6) if ean.isdigit() and len(ean) < 6 else ean

                    raw_polygons.append({
                        "geom": QgsGeometry(geom),
                        "attrs": attrs,
                        "gc": gc,
                        "m_uuid": m_uuid,
                        "ean": ean,
                        "ean_norm": ean_norm,
                        "bgy_gc": bgy,
                        "hh": f_hh,
                        "bldg": f_bldg,
                    })

                    if m_uuid and m_uuid not in geom_by_uuid:
                        geom_by_uuid[m_uuid] = QgsGeometry(geom)
                        orig_attrs_by_uuid[m_uuid] = attrs
                    if m_uuid and m_uuid not in gpkg_counts_by_uuid and (f_hh is not None or f_bldg is not None):
                        gpkg_counts_by_uuid[m_uuid] = (f_hh, f_bldg)

                    if gc and gc not in geom_by_gc:
                        geom_by_gc[gc] = QgsGeometry(geom)
                        orig_attrs_by_gc[gc] = attrs
                    if gc and gc not in gpkg_counts_by_gc and (f_hh is not None or f_bldg is not None):
                        gpkg_counts_by_gc[gc] = (f_hh, f_bldg)

                    if bgy and ean:
                        k = (bgy, ean_norm)
                        if k not in geom_by_bgy_ean:
                            geom_by_bgy_ean[k] = QgsGeometry(geom)
                            orig_attrs_by_bgy_ean[k] = attrs
                        if k not in gpkg_counts_by_bgy_ean and (f_hh is not None or f_bldg is not None):
                            gpkg_counts_by_bgy_ean[k] = (f_hh, f_bldg)

    # 4. Construct output fields
    fields = QgsFields()
    for fname, ftype in MATCHED_GPKG_FIELD_DEFINITIONS:
        fields.append(QgsField(fname, ftype))

    # 5. Initialize GeoPackage Writer
    out_dir = os.path.dirname(os.path.abspath(out_gpkg_path))
    os.makedirs(out_dir, exist_ok=True)

    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.layerName = layer_name
    options.actionOnExistingFile = QgsVectorFileWriter.CreateOrOverwriteFile
    transform_context = QgsProject.instance().transformContext() or QgsCoordinateTransformContext()

    writer = QgsVectorFileWriter.create(
        out_gpkg_path,
        fields,
        QgsWkbTypes.MultiPolygon,
        target_crs,
        transform_context,
        options,
    )

    if writer.hasError() != QgsVectorFileWriter.NoError:
        err_msg = writer.errorMessage()
        del writer
        raise RuntimeError(f"Could not create GeoPackage at {out_gpkg_path}: {err_msg}")

    # 6. Populate features
    features_with_geom = 0

    if raw_polygons:
        # PRIMARY GEOMETRY PRESERVATION PATH:
        # Export every single polygon directly from the input GeoPackage!
        # Guaranteed: ZERO geometry changes, ZERO polygon deletions.

        # Ensure Final EAN / Recoded EAN is computed across reconciled records
        if records:
            compute_recoded_enumeration_areas(records)

        # Prepare fallback Final EAN for all input polygons adhering to Sub-tab 3 GeoPackage recoding rules
        poly_proxies = []
        for poly in raw_polygons:
            a = poly["attrs"]
            poly_proxies.append({
                "map_uuid": poly["m_uuid"],
                "geocode": poly["gc"],
                "ean": poly["ean"],
                "new_ean": to_whole_number_str(a.get("new_ean") or ea_code_of(a.get("code"))).replace(".0", "").strip(),
                "ea_type": a.get("ea_type") or "",
                "remarks": a.get("remarks") or "",
                "province_code": poly["bgy_gc"][:3] if len(poly["bgy_gc"]) >= 3 else "",
                "city_mun_code": poly["bgy_gc"][3:5] if len(poly["bgy_gc"]) >= 5 else "",
                "barangay_code": poly["bgy_gc"][5:8] if len(poly["bgy_gc"]) >= 8 else "",
            })
        compute_recoded_enumeration_areas(poly_proxies)
        for poly, px in zip(raw_polygons, poly_proxies):
            poly["computed_final_ean"] = px.get("final_ean") or px.get("recoded_ean") or ""

        records_by_uuid: Dict[str, Dict[str, Any]] = {}
        records_by_bgy_ean: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        records_by_gc: Dict[str, List[Dict[str, Any]]] = {}
        records_by_ean: Dict[str, List[Dict[str, Any]]] = {}

        for r in records:
            u = str(r.get("map_uuid") or "").strip()
            if u:
                records_by_uuid[u] = r
            gc_r = str(r.get("geocode") or "").strip()
            if gc_r:
                if gc_r not in records_by_gc:
                    records_by_gc[gc_r] = []
                records_by_gc[gc_r].append(r)

            bgy_r = to_whole_number_str(r.get("barangay_code") or "").replace(".0", "").strip()
            prov_r = to_whole_number_str(r.get("province_code") or "").replace(".0", "").strip()
            mun_r = to_whole_number_str(r.get("city_mun_code") or "").replace(".0", "").strip()
            bgy_key = f"{prov_r.zfill(3)}{mun_r.zfill(2)}{bgy_r.zfill(3)}" if (prov_r and mun_r and bgy_r) else (gc_r[:8] if len(gc_r) >= 8 else "")

            cand_eans = set()
            for k_ean in ("ean", "new_ean", "new_enumeration_area_code", "final_ean", "recoded_ean"):
                v_ean = to_whole_number_str(r.get(k_ean) or "").replace(".0", "").strip()
                if v_ean:
                    cand_eans.add(v_ean)
                    cand_eans.add(v_ean.zfill(6))

            for e_cand in cand_eans:
                if e_cand not in records_by_ean:
                    records_by_ean[e_cand] = []
                if r not in records_by_ean[e_cand]:
                    records_by_ean[e_cand].append(r)
                if bgy_key:
                    bk = (bgy_key, e_cand)
                    if bk not in records_by_bgy_ean:
                        records_by_bgy_ean[bk] = []
                    if r not in records_by_bgy_ean[bk]:
                        records_by_bgy_ean[bk].append(r)

        total_polygons = len(raw_polygons)
        seen_output_uuids: Set[str] = set()
        seen_ea_geocodes: Set[str] = set()
        first_uuid_by_gc: Dict[str, str] = {}
        used_record_ids: Set[int] = set()
        for idx, poly in enumerate(raw_polygons):
            if progress_callback and idx % 50 == 0:
                pct = 30 + int((idx / max(total_polygons, 1)) * 65)
                progress_callback(pct, f"Exporting input polygon feature {idx + 1:,} of {total_polygons:,}...")

            geom = poly["geom"]
            attrs = poly["attrs"]
            p_uuid = poly["m_uuid"]
            p_gc = poly["gc"]
            p_ean = poly["ean_norm"]
            p_bgy = poly["bgy_gc"]

            # Match reconciled record (preferring unused records so split/delineated parts each get their own recoded EA)
            def _pick_unused(cand_list):
                if not cand_list:
                    return None
                for cand in cand_list:
                    if id(cand) not in used_record_ids:
                        return cand
                return None

            r = None
            if p_uuid and p_uuid in records_by_uuid:
                r = records_by_uuid[p_uuid]
            elif p_bgy and p_ean and (p_bgy, p_ean) in records_by_bgy_ean:
                r = _pick_unused(records_by_bgy_ean[(p_bgy, p_ean)])
            if r is None and p_gc and p_gc in records_by_gc:
                r = _pick_unused(records_by_gc[p_gc])
            if r is None and not p_bgy and p_ean and p_ean in records_by_ean:
                r = _pick_unused(records_by_ean[p_ean])

            if r is not None:
                used_record_ids.add(id(r))
            else:
                r = {}

            meta = gpkg_meta_by_uuid.get(p_uuid) or gpkg_meta.get(p_gc) or (gpkg_meta_by_bgy_ean.get((p_bgy, p_ean)) if p_bgy and p_ean else None) or {}

            # Final EAN: strictly reflects the Final EAN from subtab 3 GeoPackage
            final_ean = to_whole_number_str(
                r.get("final_ean")
                or r.get("recoded_ean")
                or attrs.get("final_ean")
                or attrs.get("recoded_ean")
                or meta.get("final_ean")
                or meta.get("recoded_ean")
                or poly.get("computed_final_ean")
                or ""
            ).replace(".0", "").strip()
            if final_ean:
                final_ean = final_ean.zfill(6) if final_ean.isdigit() and len(final_ean) < 6 else final_ean

            gpkg_ean = final_ean or p_ean or to_whole_number_str(r.get("ean") or attrs.get("ean") or "").replace(".0", "").strip()
            if gpkg_ean.isdigit() and len(gpkg_ean) < 6:
                gpkg_ean = gpkg_ean.zfill(6)

            p_code = to_whole_number_str(r.get("province_code") or attrs.get("province_code") or "").replace(".0", "").strip()
            m_code = to_whole_number_str(r.get("city_mun_code") or attrs.get("city_mun_code") or "").replace(".0", "").strip()
            b_code = to_whole_number_str(r.get("barangay_code") or attrs.get("barangay_code") or "").replace(".0", "").strip()

            if not (p_code and m_code and b_code):
                gc_clean = to_whole_number_str(p_gc or r.get("geocode") or "").replace(".0", "").strip()
                if len(gc_clean) == 14:
                    p_code = gc_clean[:3]
                    m_code = gc_clean[3:5]
                    b_code = gc_clean[5:8]
                elif len(gc_clean) == 16:
                    p_code = gc_clean[2:5]
                    m_code = gc_clean[5:7]
                    b_code = gc_clean[7:10]

            bgy_gc = f"{p_code.zfill(3)}{m_code.zfill(2)}{b_code.zfill(3)}" if p_code else p_bgy
            if target_pppmm and bgy_gc and bgy_gc[:5] != target_pppmm:
                report("OTHER_CITY_MUN", p_gc, p_uuid,
                       f"its barangay code {bgy_gc} is not in City/Mun {target_pppmm}; not written to this GeoPackage")
                continue
            ea_gc = f"{bgy_gc}{gpkg_ean}" if (bgy_gc and gpkg_ean) else p_gc

            if ea_gc and ea_gc in seen_ea_geocodes:
                alt_ean = to_whole_number_str(poly.get("computed_final_ean") or "").replace(".0", "").strip()
                if alt_ean.isdigit() and len(alt_ean) < 6:
                    alt_ean = alt_ean.zfill(6)
                if alt_ean and bgy_gc:
                    alt_gc = f"{bgy_gc}{alt_ean}"
                    if alt_gc not in seen_ea_geocodes:
                        gpkg_ean = alt_ean
                        ea_gc = alt_gc

            # map_uuid: the source's; a missing or already-written one gets a derived id that is the same on every
            # run (the original drew a random uuid4, so split pieces changed id on each export).
            base_uuid = p_uuid or str(meta.get("map_uuid") or r.get("map_uuid") or "").strip()
            if base_uuid.lower() in ("nan", "none", "null"):
                base_uuid = ""
            m_uuid, n_try = base_uuid, 1
            while not m_uuid or m_uuid in seen_output_uuids:
                m_uuid = derived_map_uuid(base_uuid, ea_gc, n_try)
                n_try += 1
            seen_output_uuids.add(m_uuid)

            # Still a clash: written with its own code and reported. The original invented the next free NNN000
            # code (the Malita twins) or, with several sources, dropped the polygon.
            if ea_gc and ea_gc in seen_ea_geocodes:
                report("DUPLICATE_EA_GEOCODE", ea_gc, m_uuid,
                       f"same EA geocode as map_uuid {first_uuid_by_gc.get(ea_gc, '')}; both written, fix the codes "
                       f"in the EARF or the EA GeoPackage")
            if ea_gc:
                seen_ea_geocodes.add(ea_gc)
                first_uuid_by_gc.setdefault(ea_gc, m_uuid)

            # region_code: source field (any of REGION_CODE_FIELDS) -> matched record -> 16-digit geocode -> POPCEN
            r_code = source_region_code(attrs) or to_whole_number_str(r.get("region_code") or "").replace(".0", "").strip()
            if not r_code:
                gc16 = next((g for g in (p_gc, str(r.get("geocode") or "").strip()) if len(g) == 16 and g.isdigit()), "")
                r_code = gc16[:2]
            if not r_code:
                r_code = to_whole_number_str(prov_lookup.get(p_code, ("", ""))[1]).replace(".0", "").strip()
            if not r_code:
                report("NO_REGION_CODE", ea_gc, m_uuid,
                       "no region_code in the source fields, the geocode or the loaded POPCEN (load the province's "
                       "POPCEN file); written with an empty region_code")

            reg_name = attrs.get("region") or r.get("region") or meta.get("region") or reg_lookup.get(r_code, "")
            prov_name = attrs.get("province") or r.get("province") or meta.get("province") or prov_lookup.get(p_code, ("", ""))[0]
            mun_name = attrs.get("city_mun") or r.get("city_mun") or meta.get("city_mun") or mun_lookup.get(p_code + m_code, "")
            brgy_name = attrs.get("barangay") or r.get("barangay") or meta.get("barangay") or r.get("geographic_name") or brgy_lookup.get(p_code + m_code + b_code, "")

            feat = QgsFeature(fields)
            feat.setAttribute("map_uuid", m_uuid)
            feat.setAttribute("ea_geocode", ea_gc)
            feat.setAttribute("bgy_geocode", bgy_gc)
            feat.setAttribute("province_code", p_code.zfill(3) if p_code else "")
            feat.setAttribute("city_mun_code", m_code.zfill(2) if m_code else "")
            feat.setAttribute("barangay_code", b_code.zfill(3) if b_code else "")
            feat.setAttribute("ean", gpkg_ean)
            feat.setAttribute("region_code", r_code.zfill(2) if r_code else "")
            feat.setAttribute("region", reg_name)
            feat.setAttribute("province", prov_name)
            feat.setAttribute("city_mun", mun_name)
            feat.setAttribute("barangay", brgy_name)

            # Name: strictly EA + " " + ean matching the Final EAN
            ea_name = f"EA {gpkg_ean}" if gpkg_ean else "EA"
            feat.setAttribute("name", ea_name)

            code_val = to_whole_number_str(attrs.get("code") or meta.get("code") or r.get("code") or "1004").replace(".0", "").strip()
            feat.setAttribute("code", code_val)

            # EA Type & Source Year:
            raw_ea_type = str(
                attrs.get("ea_type")
                or r.get("ea_type")
                or meta.get("ea_type")
                or r.get("ea_lifecycle")
                or ""
            ).strip().upper()

            if "DELIN" in raw_ea_type or "SPLIT" in raw_ea_type:
                ea_type_val = "DELINEATED"
                sy_val = "2026"
            elif "MERG" in raw_ea_type:
                ea_type_val = "MERGED"
                sy_val = "2026"
            else:
                ea_type_val = "RETAINED"
                sy_val = "2024"
            # the PSO's own Source Year (EARF, else this polygon's sy) wins over the type rule
            sy_in = to_whole_number_str(r.get("input_source_year") or attrs.get("sy") or meta.get("sy") or "").replace(".0", "").strip()
            if len(sy_in) == 4 and sy_in.isdigit():
                sy_val = sy_in

            corr_code = f"{ea_gc}:{m_uuid}:{sy_val}".replace(".0", "")
            feat.setAttribute("correspondence_geocode", corr_code)

            feat.setAttribute("remarks", str(attrs.get("remarks") or meta.get("remarks") or r.get("remarks") or r.get("earf_remarks") or ""))

            hh = 0
            try:
                hh_src = poly.get("hh") or attrs.get("hhcount") or meta.get("hh_count") or r.get("household_count") or 0
                hh = int(round(float(hh_src)))
            except Exception:
                hh = 0
            feat.setAttribute("hhcount", hh)

            bldg = 0
            try:
                bldg_src = poly.get("bldg") or attrs.get("bldgcount") or meta.get("bldg_count") or r.get("building_count") or 0
                bldg = int(round(float(bldg_src)))
            except Exception:
                bldg = 0
            feat.setAttribute("bldgcount", bldg)

            feat.setAttribute("ea_type", ea_type_val)
            feat.setAttribute("sy", sy_val)

            out_geom, g_issue, g_detail = repaired_polygon(QgsGeometry(geom))
            if g_issue:
                report(g_issue, ea_gc, m_uuid, g_detail)
            feat.setGeometry(out_geom)
            features_with_geom += 1
            writer.addFeature(feat)

    else:
        # Fallback path if no raw_polygons available from geometry_sources (database-only mode)
        total_records = len(records)
        seen_map_uuids = set()

        for idx, r in enumerate(records):
            if progress_callback and idx % 200 == 0:
                pct = 30 + int((idx / max(total_records, 1)) * 65)
                progress_callback(pct, f"Exporting feature {idx + 1:,} of {total_records:,}...")

            # Strict requirement: Do not create EAs in the GeoPackage that do not belong to GPKG
            # or do not have valid geometry. Retain only physical GeoPackage EAs as they are.
            if r.get("in_gpkg") == 0 or r.get("has_geometry") == 0:
                continue

            gc = str(r.get("geocode") or "").strip()
            meta = gpkg_meta.get(gc, {})

            p_code = to_whole_number_str(r.get("province_code") or "").replace(".0", "").strip()
            m_code = to_whole_number_str(r.get("city_mun_code") or "").replace(".0", "").strip()
            b_code = to_whole_number_str(r.get("barangay_code") or "").replace(".0", "").strip()
            if not (p_code and m_code and b_code):
                gc_clean = to_whole_number_str(gc).replace(".0", "").strip()
                if len(gc_clean) == 14:
                    p_code = gc_clean[:3]
                    m_code = gc_clean[3:5]
                    b_code = gc_clean[5:8]
                elif len(gc_clean) == 16:
                    p_code = gc_clean[2:5]
                    m_code = gc_clean[5:7]
                    b_code = gc_clean[7:10]

            bgy_gc = f"{p_code.zfill(3)}{m_code.zfill(2)}{b_code.zfill(3)}" if p_code else (gc[:8] if len(gc) >= 8 else "")
            bgy_gc = to_whole_number_str(bgy_gc).replace(".0", "").strip()

            # Determine Final EAN (from subtab 3 GeoPackage / recoded_ean / final_ean)
            final_ean = to_whole_number_str(
                r.get("final_ean") or r.get("recoded_ean") or meta.get("final_ean") or meta.get("recoded_ean") or ""
            ).replace(".0", "").strip()
            if final_ean:
                final_ean = final_ean.zfill(6) if final_ean.isdigit() and len(final_ean) < 6 else final_ean

            orig_ean = to_whole_number_str(r.get("ean") or r.get("new_ean") or r.get("new_enumeration_area_code") or "").replace(".0", "").strip()
            if orig_ean.isdigit() and len(orig_ean) < 6:
                orig_ean = f"{int(orig_ean):03d}000" if len(orig_ean) <= 3 else f"{int(orig_ean):06d}"

            fallback_ean = to_whole_number_str(r.get("new_enumeration_area_code") or r.get("new_ean") or r.get("ean") or "").replace(".0", "").strip()
            if fallback_ean.isdigit() and len(fallback_ean) < 6:
                fallback_ean = f"{int(fallback_ean):03d}000" if len(fallback_ean) <= 3 else f"{int(fallback_ean):06d}"

            # ean takes the Final EAN if available; otherwise falls back to orig_ean or fallback_ean
            gpkg_ean = final_ean or orig_ean or fallback_ean
            gpkg_ean = to_whole_number_str(gpkg_ean).replace(".0", "").strip()
            ea_gc = f"{bgy_gc}{gpkg_ean}" if (bgy_gc and gpkg_ean) else gc
            ea_gc = to_whole_number_str(ea_gc).replace(".0", "").strip()
            corr_gc = gc or ea_gc

            m_uuid = str(meta.get("map_uuid") or r.get("map_uuid") or "").strip()

            # Geometry resolution & original GPKG attribute lookup
            matched_geom = None
            orig_attrs: Dict[str, Any] = {}

            if m_uuid and m_uuid in geom_by_uuid:
                matched_geom = geom_by_uuid[m_uuid]
                orig_attrs = orig_attrs_by_uuid.get(m_uuid, {})
            elif gc and gc in geom_by_gc:
                matched_geom = geom_by_gc[gc]
                orig_attrs = orig_attrs_by_gc.get(gc, {})
            elif ea_gc and ea_gc in geom_by_gc:
                matched_geom = geom_by_gc[ea_gc]
                orig_attrs = orig_attrs_by_gc.get(ea_gc, {})
            elif (bgy_gc, orig_ean) in geom_by_bgy_ean:
                matched_geom = geom_by_bgy_ean[(bgy_gc, orig_ean)]
                orig_attrs = orig_attrs_by_bgy_ean.get((bgy_gc, orig_ean), {})
            elif (bgy_gc, fallback_ean) in geom_by_bgy_ean:
                matched_geom = geom_by_bgy_ean[(bgy_gc, fallback_ean)]
                orig_attrs = orig_attrs_by_bgy_ean.get((bgy_gc, fallback_ean), {})
            elif final_ean and (bgy_gc, final_ean) in geom_by_bgy_ean:
                matched_geom = geom_by_bgy_ean[(bgy_gc, final_ean)]
                orig_attrs = orig_attrs_by_bgy_ean.get((bgy_gc, final_ean), {})

            # Do NOT create EAs in the GPKG if no geometry exists
            if matched_geom is None or matched_geom.isEmpty():
                continue

            # Retain original values from input GPKG feature if available
            if orig_attrs:
                orig_u = str(orig_attrs.get("map_uuid") or orig_attrs.get("uuid") or "").strip()
                if orig_u:
                    m_uuid = orig_u

                # If final_ean was not in r, check if orig_attrs has final_ean
                if not final_ean and orig_attrs.get("final_ean"):
                    fean_attr = to_whole_number_str(orig_attrs.get("final_ean")).replace(".0", "").strip()
                    if fean_attr:
                        if fean_attr.isdigit() and len(fean_attr) < 6:
                            fean_attr = f"{int(fean_attr):03d}000" if len(fean_attr) <= 3 else f"{int(fean_attr):06d}"
                        final_ean = fean_attr
                        gpkg_ean = final_ean
                        ea_gc = f"{bgy_gc}{gpkg_ean}" if (bgy_gc and gpkg_ean) else gc
                        ea_gc = to_whole_number_str(ea_gc).replace(".0", "").strip()

                # Only fallback to input GPKG original ean if Final EAN was not provided
                if not final_ean:
                    orig_g_ean = to_whole_number_str(orig_attrs.get("ean") or orig_attrs.get("new_ean") or orig_attrs.get("code") or "").replace(".0", "").strip()
                    if orig_g_ean:
                        if orig_g_ean.isdigit() and len(orig_g_ean) < 6:
                            orig_g_ean = f"{int(orig_g_ean):03d}000" if len(orig_g_ean) <= 3 else f"{int(orig_g_ean):06d}"
                        gpkg_ean = orig_g_ean
                    orig_ea_gc = to_whole_number_str(orig_attrs.get("ea_geocode") or orig_attrs.get("geocode") or "").replace(".0", "").strip()
                    if orig_ea_gc:
                        ea_gc = orig_ea_gc

            # If map_uuid is empty or a duplicate: preserve 1st occurrence, change 2nd+ duplicates with unique QGIS UUID
            if not m_uuid or m_uuid.lower() in ("nan", "none", "null") or m_uuid in seen_map_uuids:
                while True:
                    new_u = str(uuid.uuid4())
                    if new_u not in seen_map_uuids:
                        m_uuid = new_u
                        break

            seen_map_uuids.add(m_uuid)

            r_code = to_whole_number_str(orig_attrs.get("region_code") or r.get("region_code") or "").replace(".0", "").strip()
            if not r_code:
                r_code = to_whole_number_str(prov_lookup.get(p_code, ("", ""))[1]).replace(".0", "").strip()

            reg_name = orig_attrs.get("region") or r.get("region") or meta.get("region") or reg_lookup.get(r_code, "")
            prov_name = orig_attrs.get("province") or r.get("province") or meta.get("province") or prov_lookup.get(p_code, ("", ""))[0]
            mun_name = orig_attrs.get("city_mun") or r.get("city_mun") or meta.get("city_mun") or mun_lookup.get(p_code + m_code, "")
            brgy_name = orig_attrs.get("barangay") or r.get("barangay") or meta.get("barangay") or r.get("geographic_name") or brgy_lookup.get(p_code + m_code + b_code, "")

            feat = QgsFeature(fields)
            feat.setAttribute("map_uuid", m_uuid)
            feat.setAttribute("ea_geocode", ea_gc)
            bgy_gc_val = to_whole_number_str(orig_attrs.get("bgy_geocode") or bgy_gc).replace(".0", "").strip()
            feat.setAttribute("bgy_geocode", bgy_gc_val)
            feat.setAttribute("province_code", p_code.zfill(3) if p_code else "")
            feat.setAttribute("city_mun_code", m_code.zfill(2) if m_code else "")
            feat.setAttribute("barangay_code", b_code.zfill(3) if b_code else "")
            feat.setAttribute("ean", gpkg_ean)
            feat.setAttribute("region_code", r_code.zfill(2) if r_code else "")
            feat.setAttribute("region", reg_name)
            feat.setAttribute("province", prov_name)
            feat.setAttribute("city_mun", mun_name)
            feat.setAttribute("barangay", brgy_name)

            # Name: strictly EA + " " + ean matching the Final EAN
            ea_name = f"EA {gpkg_ean}" if gpkg_ean else "EA"
            feat.setAttribute("name", ea_name)

            # Code: Retain original from GPKG strictly as whole number string
            code_val = to_whole_number_str(orig_attrs.get("code") or meta.get("code") or r.get("code") or "1004").replace(".0", "").strip()
            feat.setAttribute("code", code_val)

            # EA Type resolution & Source Year alignment:
            # Rule: If EA Type is not DELINEATED or MERGED, it defaults to RETAINED.
            #       If RETAINED -> sy = 2024; if DELINEATED or MERGED -> sy = 2026.
            raw_ea_type = str(
                orig_attrs.get("ea_type")
                or r.get("ea_type")
                or meta.get("ea_type")
                or r.get("ea_lifecycle")
                or ""
            ).strip().upper()

            if "DELIN" in raw_ea_type or "SPLIT" in raw_ea_type:
                ea_type_val = "DELINEATED"
                sy_val = "2026"
            elif "MERG" in raw_ea_type:
                ea_type_val = "MERGED"
                sy_val = "2026"
            else:
                ea_type_val = "RETAINED"
                sy_val = "2024"
            # the PSO's own Source Year (EARF, else this polygon's sy) wins over the type rule
            sy_in = to_whole_number_str(r.get("input_source_year") or orig_attrs.get("sy") or meta.get("sy") or "").replace(".0", "").strip()
            if len(sy_in) == 4 and sy_in.isdigit():
                sy_val = sy_in

            # Correspondence code: ea_geocode + ":" + map_uuid + ":" + sy (strictly no decimals)
            corr_code = f"{ea_gc}:{m_uuid}:{sy_val}".replace(".0", "")
            feat.setAttribute("correspondence_geocode", corr_code)

            # Remarks: Retain original GPKG remarks
            feat.setAttribute("remarks", str(orig_attrs.get("remarks") or meta.get("remarks") or r.get("remarks") or r.get("earf_remarks") or ""))

            # Household and building counts: Integer counts without decimals
            f_hh = orig_attrs.get("hhcount") or orig_attrs.get("hh_count")
            f_bldg = orig_attrs.get("bldgcount") or orig_attrs.get("bldg_count")

            hh = 0
            try:
                hh_src = f_hh if (f_hh is not None and str(f_hh).strip() != "") else (meta.get("hh_count") or meta.get("hhcount") or r.get("gpkg_hh_count") or r.get("hhcount") or 0)
                hh = int(round(float(hh_src)))
            except Exception:
                hh = 0
            feat.setAttribute("hhcount", hh)

            bldg = 0
            try:
                bldg_src = f_bldg if (f_bldg is not None and str(f_bldg).strip() != "") else (meta.get("bldg_count") or r.get("gpkg_bldg_count") or r.get("bldgcount") or 0)
                bldg = int(round(float(bldg_src)))
            except Exception:
                bldg = 0
            feat.setAttribute("bldgcount", bldg)

            feat.setAttribute("ea_type", ea_type_val)
            feat.setAttribute("sy", sy_val)

            feat.setGeometry(QgsGeometry(matched_geom))
            features_with_geom += 1
            writer.addFeature(feat)

    del writer

    if progress_callback:
        progress_callback(100, f"Export complete: {features_with_geom:,} GeoPackage features retained.")

    return features_with_geom, features_with_geom
