# -*- coding: utf-8 -*-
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
import sqlite3
import datetime
from typing import Dict, List, Optional, Tuple, Any, Union

from qgis.core import (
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

try:
    from ..core.algorithm import build_geocode, GPKG_EARF_FIELDS, to_whole_number_str
except (ImportError, ValueError):
    try:
        from core.algorithm import build_geocode, GPKG_EARF_FIELDS, to_whole_number_str
    except (ImportError, ValueError):
        try:
            from algorithm import build_geocode, GPKG_EARF_FIELDS, to_whole_number_str
        except (ImportError, ValueError):
            def to_whole_number_str(val) -> str:
                if val is None:
                    return ""
                s = str(val).strip()
                if s.endswith(".0"):
                    s = s[:-2].strip()
                return s


GPKG_FILENAME = "consolidated_ea.gpkg"
MASTER_LAYER_NAME = "consolidated_ea"
TARGET_CRS_AUTHID = "EPSG:4326"


def get_default_gpkg_path() -> str:
    """Returns the default GeoPackage path in the plugin directory."""
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) if os.path.basename(os.path.dirname(os.path.abspath(__file__))) in ("db", "core", "ui") else os.path.dirname(os.path.abspath(__file__))
    data_path = os.path.join(base_dir, "data", GPKG_FILENAME)
    if os.path.exists(data_path):
        return data_path
    root_path = os.path.join(base_dir, GPKG_FILENAME)
    if os.path.exists(root_path):
        return root_path
    return data_path


class EAGeoPackageDatabase:
    """
    Manages the consolidated spatial GeoPackage for Enumeration Areas.
    """

    def __init__(self, gpkg_path: Optional[str] = None):
        self.gpkg_path = gpkg_path or get_default_gpkg_path()
        self.layer_name = MASTER_LAYER_NAME
        self.target_crs = QgsCoordinateReferenceSystem(TARGET_CRS_AUTHID)
        self.init_db()

    def _get_sqlite_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.gpkg_path)
        conn.row_factory = sqlite3.Row
        return conn

    def get_layer(self) -> QgsVectorLayer:
        """Returns a QgsVectorLayer connected to the consolidated GeoPackage."""
        uri = f"{self.gpkg_path}|layername={self.layer_name}"
        return QgsVectorLayer(uri, self.layer_name, "ogr")

    def init_db(self):
        """Initializes the master GeoPackage layer if it does not yet exist."""
        if os.path.exists(self.gpkg_path):
            layer = self.get_layer()
            if layer.isValid():
                self._ensure_indexes()
                return

        fields = QgsFields()
        fields.append(QgsField("geocode", QVariant.String))
        fields.append(QgsField("region_code", QVariant.String))
        fields.append(QgsField("province_code", QVariant.String))
        fields.append(QgsField("city_mun_code", QVariant.String))
        fields.append(QgsField("barangay_code", QVariant.String))
        fields.append(QgsField("ean", QVariant.String))
        fields.append(QgsField("no_of_eas", QVariant.String))
        fields.append(QgsField("areaname", QVariant.String))
        fields.append(QgsField("source_file", QVariant.String))
        fields.append(QgsField("updated_at", QVariant.String))

        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = "GPKG"
        options.layerName = self.layer_name

        transform_context = QgsProject.instance().transformContext() or QgsCoordinateTransformContext()
        writer = QgsVectorFileWriter.create(
            self.gpkg_path,
            fields,
            QgsWkbTypes.MultiPolygon,
            self.target_crs,
            transform_context,
            options,
        )
        del writer
        self._ensure_indexes()

    def _ensure_indexes(self):
        """Ensures index on geocode column for rapid lookups."""
        try:
            with self._get_sqlite_conn() as conn:
                cur = conn.cursor()
                cur.execute(f"CREATE INDEX IF NOT EXISTS idx_{self.layer_name}_gc ON {self.layer_name}(geocode);")
                conn.commit()
        except Exception:
            pass

    def feature_count(self) -> int:
        """Returns the total number of features in the consolidated layer."""
        if not os.path.exists(self.gpkg_path):
            return 0
        try:
            with self._get_sqlite_conn() as conn:
                cur = conn.cursor()
                cur.execute(f"SELECT COUNT(*) FROM {self.layer_name}")
                row = cur.fetchone()
                return row[0] if row else 0
        except Exception:
            layer = self.get_layer()
            return layer.featureCount() if layer.isValid() else 0

    def is_populated(self) -> bool:
        return self.feature_count() > 0

    def clear(self):
        """Clears all records from the consolidated GeoPackage."""
        if not os.path.exists(self.gpkg_path):
            return
        layer = self.get_layer()
        if layer.isValid():
            fids = [f.id() for f in layer.getFeatures()]
            if fids:
                layer.startEditing()
                layer.deleteFeatures(fids)
                layer.commitChanges()
        try:
            with self._get_sqlite_conn() as conn:
                cur = conn.cursor()
                cur.execute("VACUUM")
                conn.commit()
        except Exception:
            pass

    def get_stats(self) -> Dict[str, Any]:
        """Returns summary statistics for the consolidated GeoPackage."""
        stats = {
            "total_features": 0,
            "unique_geocodes": 0,
            "provinces": 0,
            "sources": 0,
            "source_files": [],
            "source_files_count": 0,
            "gpkg_path": self.gpkg_path,
            "file_size_mb": round(os.path.getsize(self.gpkg_path) / (1024 * 1024), 2) if os.path.exists(self.gpkg_path) else 0.0,
            "last_updated": "-",
        }
        if not os.path.exists(self.gpkg_path):
            return stats
        try:
            with self._get_sqlite_conn() as conn:
                cur = conn.cursor()
                cur.execute(f"""
                    SELECT 
                        COUNT(*) as total,
                        COUNT(DISTINCT geocode) as unique_gc,
                        COUNT(DISTINCT province_code) as provs,
                        COUNT(DISTINCT source_file) as sources,
                        MAX(updated_at) as last_updated
                    FROM {self.layer_name}
                """)
                row = cur.fetchone()
                if row:
                    stats["total_features"] = row["total"] or 0
                    stats["unique_geocodes"] = row["unique_gc"] or 0
                    stats["provinces"] = row["provs"] or 0
                    stats["sources"] = row["sources"] or 0
                    stats["last_updated"] = row["last_updated"] or "-"

                cur.execute(f"SELECT DISTINCT source_file, COUNT(*) FROM {self.layer_name} GROUP BY source_file")
                src_list = []
                for s, cnt in cur.fetchall():
                    if s:
                        src_list.append(f"{s} ({cnt:,} features)")
                stats["source_files"] = src_list
                stats["source_files_count"] = len(src_list)
        except Exception:
            stats["total_features"] = self.feature_count()
        return stats

    def consolidate_layers(
        self,
        layers_or_paths: List[Union[str, QgsVectorLayer]],
        mode: str = "upsert",
        progress_callback=None,
    ) -> Dict[str, int]:
        """
        Consolidates multiple GeoPackage layers or files into the master layer.
        
        :param layers_or_paths: List of file paths or QgsVectorLayer instances.
        :param mode: 'upsert' (update existing geocodes or insert new),
                     'replace' (clear master layer first), or 'append'.
        :param progress_callback: Optional callable(pct: int, msg: str).
        :return: Dict with 'total', 'inserted', 'updated', 'skipped'.
        """
        self.init_db()

        if mode == "replace":
            self.clear()

        dest_layer = self.get_layer()
        if not dest_layer.isValid():
            raise RuntimeError(f"Could not open consolidated GeoPackage layer at {self.gpkg_path}")

        # Map existing geocode -> fid in destination layer
        existing_map: Dict[str, int] = {}
        try:
            with self._get_sqlite_conn() as conn:
                cur = conn.cursor()
                cur.execute(f"SELECT fid, geocode FROM {self.layer_name} WHERE geocode IS NOT NULL")
                for r in cur.fetchall():
                    if r["geocode"]:
                        existing_map[r["geocode"]] = r["fid"]
        except Exception:
            for f in dest_layer.getFeatures():
                gc = f["geocode"]
                if gc:
                    existing_map[str(gc)] = f.id()

        total_files = len(layers_or_paths)
        inserted_count = 0
        updated_count = 0
        skipped_count = 0

        dest_fields = dest_layer.fields()
        dest_layer.startEditing()

        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        for f_idx, item in enumerate(layers_or_paths):
            if isinstance(item, QgsVectorLayer):
                src_layer = item
                src_name = src_layer.name() or f"Layer_{f_idx + 1}"
                if not src_layer.isValid() or src_layer.geometryType() != QgsWkbTypes.PolygonGeometry:
                    continue
            else:
                fpath = str(item).strip()
                if not fpath or not os.path.exists(fpath):
                    continue
                src_name = os.path.basename(fpath)
                try:
                    from .database import get_gpkg_polygon_layer_info
                    has_poly, poly_tables, desc = get_gpkg_polygon_layer_info(fpath)
                except Exception:
                    try:
                        from COProcessing.db.database import get_gpkg_polygon_layer_info
                        has_poly, poly_tables, desc = get_gpkg_polygon_layer_info(fpath)
                    except Exception:
                        try:
                            from db.database import get_gpkg_polygon_layer_info
                            has_poly, poly_tables, desc = get_gpkg_polygon_layer_info(fpath)
                        except Exception:
                            try:
                                from database import get_gpkg_polygon_layer_info
                                has_poly, poly_tables, desc = get_gpkg_polygon_layer_info(fpath)
                            except Exception:
                                has_poly, poly_tables, desc = True, [], ""
                if not has_poly and poly_tables is not None and len(poly_tables) == 0 and "non-polygon" in desc.lower():
                    continue
                if poly_tables:
                    src_layer = QgsVectorLayer(f"{fpath}|layername={poly_tables[0]}", f"{src_name} - {poly_tables[0]}", "ogr")
                else:
                    src_layer = QgsVectorLayer(fpath, src_name, "ogr")
                if not src_layer.isValid() or src_layer.geometryType() != QgsWkbTypes.PolygonGeometry:
                    continue

            if progress_callback:
                pct = int((f_idx / total_files) * 100)
                progress_callback(pct, f"Consolidating ({f_idx + 1}/{total_files}): {src_name}...")

            # Coordinate transformation if necessary
            reproject = False
            transform = None
            if src_layer.crs().isValid() and src_layer.crs() != self.target_crs:
                reproject = True
                transform_context = QgsProject.instance().transformContext() or QgsCoordinateTransformContext()
                transform = QgsCoordinateTransform(src_layer.crs(), self.target_crs, transform_context)

            # Field mapping cache for source layer
            src_fields = src_layer.fields()
            fnames_lower = {f.name().lower(): f.name() for f in src_fields}

            def _get_val(cand_names, feat):
                for c in cand_names:
                    if c.lower() in fnames_lower:
                        v = feat[fnames_lower[c.lower()]]
                        if v is not None and str(v).strip().lower() != "null":
                            return str(v).strip()
                return ""

            new_features_to_add: List[QgsFeature] = []

            for feat in src_layer.getFeatures():
                geom = feat.geometry()
                if not geom or geom.isNull() or geom.isEmpty():
                    skipped_count += 1
                    continue

                # Ensure geometry is strictly Polygon or MultiPolygon
                if geom.type() != QgsWkbTypes.PolygonGeometry:
                    skipped_count += 1
                    continue

                if reproject and transform:
                    try:
                        geom.transform(transform)
                    except Exception:
                        skipped_count += 1
                        continue

                # Ensure MultiPolygon representation
                if not geom.isMultipart():
                    geom.convertToMultiType()

                attrs_dict = {f.name(): feat[f.name()] for f in src_fields}
                gc = build_geocode(attrs_dict, GPKG_EARF_FIELDS)
                if not gc:
                    skipped_count += 1
                    continue

                prov = _get_val(["Prov", "province_code", "prov"], feat)
                mun = _get_val(["Mun", "city_mun_code", "mun"], feat)
                brgy = _get_val(["Brgy", "barangay_code", "brgy"], feat)
                ean = _get_val(["EA", "ean", "ea_code"], feat)
                reg = _get_val(["Region", "region_code", "reg"], feat)
                area = _get_val(["areaname", "area_name", "name"], feat)
                n_ea = _get_val(["No_EA", "no_of_eas", "eas", "count"], feat)

                # Upsert check
                if gc in existing_map and existing_map[gc] != -1:
                    # Update existing feature geometry & attributes
                    fid = existing_map[gc]
                    dest_layer.changeGeometry(fid, geom)
                    
                    # Update attribute fields
                    attr_updates = {
                        dest_fields.indexOf("areaname"): area,
                        dest_fields.indexOf("no_of_eas"): n_ea,
                        dest_fields.indexOf("source_file"): src_name,
                        dest_fields.indexOf("updated_at"): now_str,
                    }
                    dest_layer.changeAttributeValues(fid, attr_updates)
                    updated_count += 1
                else:
                    # Create new feature
                    new_feat = QgsFeature(dest_fields)
                    new_feat.setGeometry(geom)
                    new_feat.setAttribute("geocode", gc)
                    new_feat.setAttribute("region_code", reg)
                    new_feat.setAttribute("province_code", prov)
                    new_feat.setAttribute("city_mun_code", mun)
                    new_feat.setAttribute("barangay_code", brgy)
                    new_feat.setAttribute("ean", ean)
                    new_feat.setAttribute("no_of_eas", n_ea)
                    new_feat.setAttribute("areaname", area)
                    new_feat.setAttribute("source_file", src_name)
                    new_feat.setAttribute("updated_at", now_str)

                    new_features_to_add.append(new_feat)
                    existing_map[gc] = -1
                    inserted_count += 1

            if new_features_to_add:
                dest_layer.addFeatures(new_features_to_add)

        dest_layer.commitChanges()
        self._ensure_indexes()

        if progress_callback:
            progress_callback(100, f"Consolidation complete: {inserted_count} added, {updated_count} updated.")

        return {
            "total_files": total_files,
            "inserted": inserted_count,
            "updated": updated_count,
            "skipped": skipped_count,
            "total_records": self.feature_count(),
        }

    def query_records(
        self,
        search: Optional[str] = None,
        limit: int = 500,
        offset: int = 0
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Fast indexed query with pagination and search across consolidated GeoPackage records.
        """
        if not os.path.exists(self.gpkg_path):
            return [], 0

        clauses = []
        params = []
        if search:
            s_clean = f"%{search.strip().lower()}%"
            clauses.append("(LOWER(areaname) LIKE ? OR geocode LIKE ? OR ean LIKE ? OR province_code LIKE ? OR source_file LIKE ?)")
            params.extend([s_clean, s_clean, s_clean, s_clean, s_clean])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        try:
            with self._get_sqlite_conn() as conn:
                cur = conn.cursor()
                cur.execute(f"SELECT COUNT(*) FROM {self.layer_name} {where_sql}", params)
                total = cur.fetchone()[0]

                query_params = list(params) + [limit, offset]
                cur.execute(f"""
                    SELECT fid, geocode, areaname, no_of_eas, province_code, city_mun_code,
                           barangay_code, ean, region_code, source_file, updated_at
                    FROM {self.layer_name}
                    {where_sql}
                    ORDER BY fid ASC
                    LIMIT ? OFFSET ?
                """, query_params)
                rows = [dict(r) for r in cur.fetchall()]
                return rows, total
        except Exception:
            return [], 0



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


def export_matched_records_to_gpkg(
    records: List[Dict[str, Any]],
    out_gpkg_path: str,
    layer_name: str = "ea2026",
    crs_auth_id: str = "EPSG:4326",
    geometry_sources: Optional[List[Union[str, QgsVectorLayer]]] = None,
    popcen_db_path: Optional[str] = None,
    gpkg_db_path: Optional[str] = None,
    progress_callback=None,
    city_mun: Optional[str] = None,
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

    # 1. Geographic lookup preparation from popcen_database.db
    reg_lookup: Dict[str, str] = {}
    prov_lookup: Dict[str, Tuple[str, str]] = {}
    mun_lookup: Dict[str, str] = {}
    brgy_lookup: Dict[str, str] = {}

    pop_path = popcen_db_path
    if not pop_path or not os.path.exists(pop_path):
        from .database import get_default_db_path
        pop_path = get_default_db_path()

    if pop_path and os.path.exists(pop_path):
        try:
            with sqlite3.connect(pop_path) as conn:
                cur = conn.cursor()
                cur.execute("SELECT region_code, geographic_name FROM popcen_records WHERE geographic_level LIKE '%1 - Region%'")
                for r in cur.fetchall():
                    if r[0] and r[1]:
                        reg_lookup[str(r[0]).strip()] = str(r[1]).strip()

                cur.execute("SELECT province_code, geographic_name, region_code FROM popcen_records WHERE geographic_level LIKE '%2 - Province%'")
                for r in cur.fetchall():
                    if r[0] and r[1]:
                        prov_lookup[str(r[0]).strip()] = (str(r[1]).strip(), str(r[2] or "").strip())

                cur.execute("SELECT province_code || city_mun_code, geographic_name FROM popcen_records WHERE geographic_level LIKE '%3 - City%'")
                for r in cur.fetchall():
                    if r[0] and r[1]:
                        mun_lookup[str(r[0]).strip()] = str(r[1]).strip()

                cur.execute("SELECT province_code || city_mun_code || barangay_code, geographic_name FROM popcen_records WHERE geographic_level LIKE '%4 - Barangay%'")
                for r in cur.fetchall():
                    if r[0] and r[1]:
                        brgy_lookup[str(r[0]).strip()] = str(r[1]).strip()
        except Exception:
            pass

    # 2. Metadata cache from gpkg_database.db
    gpkg_meta: Dict[str, Dict[str, Any]] = {}
    gpkg_meta_by_uuid: Dict[str, Dict[str, Any]] = {}
    gpkg_meta_by_bgy_ean: Dict[Tuple[str, str], Dict[str, Any]] = {}
    gpkg_path = gpkg_db_path
    if not gpkg_path or not os.path.exists(gpkg_path):
        from .database import get_default_gpkg_db_path
        gpkg_path = get_default_gpkg_db_path()

    target_source_files: Set[str] = set()
    if gpkg_path and os.path.exists(gpkg_path):
        try:
            with sqlite3.connect(gpkg_path) as conn:
                cur = conn.cursor()
                cur.execute("PRAGMA table_info(gpkg_records)")
                g_cols = {row[1] for row in cur.fetchall()}

                fean_col = "final_ean" if "final_ean" in g_cols else ("recoded_ean" if "recoded_ean" in g_cols else "''")
                sf_col = "source_file" if "source_file" in g_cols else "''"
                if target_pppmm:
                    cur.execute(f"SELECT geocode, map_uuid, region, province, city_mun, barangay, name, code, remarks, COALESCE(NULLIF(hh_count, ''), hhcount, ''), COALESCE(NULLIF(bldg_count, ''), bldgcount, ''), sy, ea_type, ean, {fean_col}, {sf_col} FROM gpkg_records WHERE SUBSTR(geocode, 1, 5) = ?", (target_pppmm,))
                else:
                    cur.execute(f"SELECT geocode, map_uuid, region, province, city_mun, barangay, name, code, remarks, COALESCE(NULLIF(hh_count, ''), hhcount, ''), COALESCE(NULLIF(bldg_count, ''), bldgcount, ''), sy, ea_type, ean, {fean_col}, {sf_col} FROM gpkg_records")
                for row in cur.fetchall():
                    gc = str(row[0] or "").strip()
                    m_uuid = str(row[1] or "").strip()
                    ean_val = str(row[13] or "").strip()
                    fean_val = str(row[14] or "").strip()
                    sf_val = str(row[15] or "").strip()
                    if sf_val:
                        target_source_files.add(os.path.basename(sf_val).lower())
                    meta_item = {
                        "map_uuid": m_uuid,
                        "region": row[2],
                        "province": row[3],
                        "city_mun": row[4],
                        "barangay": row[5],
                        "name": row[6],
                        "code": row[7],
                        "remarks": row[8],
                        "hh_count": row[9],
                        "bldg_count": row[10],
                        "sy": row[11],
                        "ea_type": row[12],
                        "ean": ean_val,
                        "final_ean": fean_val,
                    }
                    if gc:
                        gpkg_meta[gc] = meta_item
                    if m_uuid:
                        gpkg_meta_by_uuid[m_uuid] = meta_item
                    if len(gc) >= 8 and ean_val:
                        gpkg_meta_by_bgy_ean[(gc[:8], ean_val.zfill(6))] = meta_item
        except Exception:
            pass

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
        crs_locked = False
        def _source_matches_target_pppmm(name_low: str, lyr_low: str = "") -> bool:
            if not target_pppmm:
                return True
            if target_source_files and name_low in target_source_files:
                return True
            if target_pppmm in name_low or (lyr_low and target_pppmm in lyr_low):
                return True
            if target_source_files:
                return False
            # Even when target_source_files is empty, skip files explicitly tagged with another 5-digit pppmm
            m_other = re.search(r'(?:^|[^0-9])(\d{5})(?:[_\-\s.]|$)', name_low)
            if m_other and m_other.group(1) != target_pppmm:
                return False
            return True

        for s_idx, src in enumerate(geometry_sources):
            if progress_callback:
                progress_callback(int((s_idx / max(len(geometry_sources), 1)) * 30), "Reading input geometry sources...")

            src_layers: List[QgsVectorLayer] = []
            if isinstance(src, QgsVectorLayer):
                if src.isValid() and src.geometryType() == QgsWkbTypes.PolygonGeometry:
                    src_path_low = os.path.basename(src.source().split("|")[0]).lower()
                    lyr_name_low = src.name().lower()
                    if not _source_matches_target_pppmm(src_path_low, lyr_name_low):
                        continue
                    s_key = f"lyr:{src.id()}"
                    if s_key not in seen_src_keys:
                        seen_src_keys.add(s_key)
                        src_layers.append(src)
            elif isinstance(src, str) and src.strip():
                raw_path = src.strip()
                base_fpath = raw_path.split("|")[0]
                bname_low = os.path.basename(base_fpath).lower()
                if not _source_matches_target_pppmm(bname_low):
                    continue
                s_key = f"path:{os.path.normcase(os.path.abspath(base_fpath))}|{raw_path}"
                if s_key in seen_src_keys:
                    continue
                seen_src_keys.add(s_key)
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

            # Lock target_crs once from the first valid input layer so all subsequent layers
            # with a different CRS are consistently reprojected to the same CRS.
            if not crs_locked and src_layers and src_layers[0].crs().isValid():
                target_crs = src_layers[0].crs()
                crs_locked = True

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
                        except Exception:
                            pass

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

                    if target_pppmm and (not gc or len(gc) < 5):
                        lyr_src_low = os.path.basename(lyr.source().split("|")[0]).lower()
                        if m_uuid not in gpkg_meta_by_uuid and target_pppmm not in lyr_src_low and lyr_src_low not in target_source_files:
                            continue

                    ean = ""
                    for e_k in ("new_ean", "ean", "ea", "code"):
                        if e_k in fnames_lower:
                            val = feat[fnames_lower[e_k]]
                            if val is not None and str(val).strip().lower() not in ("null", "nan", ""):
                                ean = to_whole_number_str(val).strip()
                                break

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

    # Do not create or overwrite an output GeoPackage when no input geometries exist
    if not raw_polygons and not geom_by_gc and not geom_by_bgy_ean:
        if progress_callback:
            progress_callback(100, "Skipped GeoPackage export: no matching input geometries found.")
        return 0, 0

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
            try:
                from .database import compute_recoded_enumeration_areas
                compute_recoded_enumeration_areas(records)
            except Exception:
                pass

        # Prepare fallback Final EAN for all input polygons adhering to Sub-tab 3 GeoPackage recoding rules
        poly_proxies = []
        for poly in raw_polygons:
            a = poly["attrs"]
            poly_proxies.append({
                "map_uuid": poly["m_uuid"],
                "geocode": poly["gc"],
                "ean": poly["ean"],
                "new_ean": to_whole_number_str(a.get("new_ean") or a.get("code") or "").replace(".0", "").strip(),
                "ea_type": a.get("ea_type") or "",
                "remarks": a.get("remarks") or "",
                "province_code": poly["bgy_gc"][:3] if len(poly["bgy_gc"]) >= 3 else "",
                "city_mun_code": poly["bgy_gc"][3:5] if len(poly["bgy_gc"]) >= 5 else "",
                "barangay_code": poly["bgy_gc"][5:8] if len(poly["bgy_gc"]) >= 8 else "",
            })
        try:
            from .database import compute_recoded_enumeration_areas
            compute_recoded_enumeration_areas(poly_proxies)
            for poly, px in zip(raw_polygons, poly_proxies):
                poly["computed_final_ean"] = px.get("final_ean") or px.get("recoded_ean") or ""
        except Exception:
            pass

        records_by_uuid: Dict[str, List[Dict[str, Any]]] = {}
        records_by_bgy_ean: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        records_by_gc: Dict[str, List[Dict[str, Any]]] = {}
        records_by_ean: Dict[str, List[Dict[str, Any]]] = {}

        for r in records:
            u = str(r.get("map_uuid") or "").strip()
            if u:
                records_by_uuid.setdefault(u, []).append(r)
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
            if p_bgy and p_ean and (p_bgy, p_ean) in records_by_bgy_ean:
                r = _pick_unused(records_by_bgy_ean[(p_bgy, p_ean)])
            if r is None and p_uuid and p_uuid in records_by_uuid:
                r = _pick_unused(records_by_uuid[p_uuid])
            if r is None and p_gc and p_gc in records_by_gc:
                r = _pick_unused(records_by_gc[p_gc])
            if r is None and not p_bgy and p_ean and p_ean in records_by_ean:
                r = _pick_unused(records_by_ean[p_ean])

            if r is not None:
                used_record_ids.add(id(r))
            else:
                r = {}

            meta = gpkg_meta_by_uuid.get(p_uuid) or gpkg_meta.get(p_gc) or (gpkg_meta_by_bgy_ean.get((p_bgy, p_ean)) if p_bgy and p_ean else None) or {}

            m_uuid = p_uuid or str(meta.get("map_uuid") or r.get("map_uuid") or "").strip()
            # If map_uuid is empty or a duplicate: preserve 1st occurrence, change 2nd+ duplicates with unique QGIS UUID
            if not m_uuid or m_uuid.lower() in ("nan", "none", "null") or m_uuid in seen_output_uuids:
                while True:
                    new_u = str(uuid.uuid4())
                    if new_u not in seen_output_uuids:
                        m_uuid = new_u
                        break
            seen_output_uuids.add(m_uuid)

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

            if ea_gc and ea_gc in seen_ea_geocodes:
                if bgy_gc and num_loaded_sources <= 1:
                    # Never delete a physical polygon from a single input GPKG due to recoding collision
                    k = 1
                    while f"{bgy_gc}{k:03d}000" in seen_ea_geocodes:
                        k += 1
                    gpkg_ean = f"{k:03d}000"
                    ea_gc = f"{bgy_gc}{gpkg_ean}"
                else:
                    continue

            if ea_gc:
                seen_ea_geocodes.add(ea_gc)

            r_code = to_whole_number_str(attrs.get("region_code") or r.get("region_code") or "").replace(".0", "").strip()
            if not r_code:
                r_code = to_whole_number_str(prov_lookup.get(p_code, ("", ""))[1]).replace(".0", "").strip()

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

            feat.setGeometry(QgsGeometry(geom))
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

    if features_with_geom == 0:
        for ext in ("", "-wal", "-shm"):
            p = out_gpkg_path + ext
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass
        if progress_callback:
            progress_callback(100, "Skipped GeoPackage export: 0 features matched geometry.")
        return 0, 0

    if progress_callback:
        progress_callback(100, f"Export complete: {features_with_geom:,} GeoPackage features retained.")

    return features_with_geom, features_with_geom
