# -*- coding: utf-8 -*-
"""
CO Processing — Local Database Manager (SQLite)
-----------------------------------------------
Provides fast, indexed local database storage for:
  1. 2024 POPCEN Estimated Number of Households dataset (`popcen_records`)
  2. Consolidated Preliminary EARF datasets (`earf_records`)
  3. Consistency validation flags and outer-join match statuses.

Enables instant querying, searching, filtering, and paging across 200,000+
records without loading massive Excel files repeatedly into RAM.
"""

import os
import glob
import re
import sqlite3
import collections
from datetime import datetime
import pandas as pd
from typing import Dict, List, Optional, Tuple, Any, Union, Callable, Set

try:
    from ..core.algorithm import build_geocode, read_earf_table, POPCEN_FIELDS, GPKG_EARF_FIELDS, to_whole_number_str
except (ImportError, ValueError):
    try:
        from core.algorithm import build_geocode, read_earf_table, POPCEN_FIELDS, GPKG_EARF_FIELDS, to_whole_number_str
    except (ImportError, ValueError):
        try:
            from algorithm import build_geocode, read_earf_table, POPCEN_FIELDS, GPKG_EARF_FIELDS, to_whole_number_str
        except (ImportError, ValueError):
            def to_whole_number_str(val) -> str:
                if val is None:
                    return ""
                if isinstance(val, float) and (pd.isna(val) or val != val):
                    return ""
                s = str(val).strip()
                if not s or s.lower() in ("nan", "none", "null", "<na>"):
                    return ""
                if s.endswith(".0"):
                    s = s[:-2].strip()
                elif s.endswith(".00"):
                    s = s[:-3].strip()
                try:
                    f = float(s)
                    if f.is_integer():
                        if "." not in s:
                            return s
                        return str(int(round(f)))
                except (ValueError, TypeError):
                    pass
                return s

try:
    from ..core.prelim_earf_validator import (
        VALIDATION_SPECS,
        VALIDATION_MAP,
        run_prelim_earf_validations,
        generate_validation_excel_report,
    )
except (ImportError, ValueError):
    try:
        from core.prelim_earf_validator import (
            VALIDATION_SPECS,
            VALIDATION_MAP,
            run_prelim_earf_validations,
            generate_validation_excel_report,
        )
    except (ImportError, ValueError):
        try:
            from prelim_earf_validator import (
                VALIDATION_SPECS,
                VALIDATION_MAP,
                run_prelim_earf_validations,
                generate_validation_excel_report,
            )
        except (ImportError, ValueError):
            VALIDATION_SPECS = []
            VALIDATION_MAP = {}
            def run_prelim_earf_validations(*args, **kwargs): return {}
            def generate_validation_excel_report(*args, **kwargs): return ""

try:
    from ..core.gpkg_validator import (
        GPKG_VALIDATION_SPECS,
        GPKG_VALIDATION_MAP,
        run_gpkg_validations,
        generate_gpkg_validation_excel_report,
    )
except (ImportError, ValueError):
    try:
        from core.gpkg_validator import (
            GPKG_VALIDATION_SPECS,
            GPKG_VALIDATION_MAP,
            run_gpkg_validations,
            generate_gpkg_validation_excel_report,
        )
    except (ImportError, ValueError):
        try:
            from gpkg_validator import (
                GPKG_VALIDATION_SPECS,
                GPKG_VALIDATION_MAP,
                run_gpkg_validations,
                generate_gpkg_validation_excel_report,
            )
        except (ImportError, ValueError):
            GPKG_VALIDATION_SPECS = []
            GPKG_VALIDATION_MAP = {}
            def run_gpkg_validations(*args, **kwargs): return {}
            def generate_gpkg_validation_excel_report(*args, **kwargs): return ""


POPCEN_DB_FILENAME = "popcen_database.db"
EARF_DB_FILENAME = "earf_database.db"
GPKG_DB_FILENAME = "gpkg_database.db"

# Legacy alias
DB_FILENAME = POPCEN_DB_FILENAME


def _resolve_db_file(filename: str) -> str:
    """Resolves database file path by checking secured/ directory, then data/, then root directory, and existing COProcessing plugin path."""
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__))) if os.path.basename(os.path.dirname(os.path.abspath(__file__))) in ("db", "core", "ui") else os.path.dirname(os.path.abspath(__file__))
    secured_path = os.path.join(base_dir, "secured", filename)
    if os.path.exists(secured_path):
        return secured_path
    data_path = os.path.join(base_dir, "data", filename)
    if os.path.exists(data_path):
        return data_path
    root_path = os.path.join(base_dir, filename)
    if os.path.exists(root_path):
        return root_path

    # Check GMD_COProcessing plugin secured folder
    plugin_dir = os.path.dirname(os.path.dirname(base_dir))
    gmd_secured = os.path.join(plugin_dir, "secured", filename)
    if os.path.exists(gmd_secured):
        return gmd_secured

    # Check original COProcessing plugin secured folder (where user databases already reside)
    plugins_dir = os.path.dirname(plugin_dir)
    coproc_secured = os.path.join(plugins_dir, "COProcessing", "secured", filename)
    if os.path.exists(coproc_secured):
        return coproc_secured

    # Fallback to standard AppData COProcessing path
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        std_coproc = os.path.join(appdata, "QGIS", "QGIS3", "profiles", "default", "python", "plugins", "COProcessing", "secured", filename)
        if os.path.exists(std_coproc):
            return std_coproc

    os.makedirs(os.path.join(base_dir, "secured"), exist_ok=True)
    return secured_path


def get_default_db_path() -> str:
    """Returns the default SQLite database path for 2024 POPCEN records & master match results."""
    return _resolve_db_file(POPCEN_DB_FILENAME)


def get_default_earf_db_path() -> str:
    """Returns the default SQLite database path for Preliminary EARF records."""
    return _resolve_db_file(EARF_DB_FILENAME)


def get_default_gpkg_db_path() -> str:
    """Returns the default SQLite database path for EA GeoPackage records."""
    return _resolve_db_file(GPKG_DB_FILENAME)


DEFAULT_FINAL_EXPORT_ROOT = r"Y:\2026\1Map\Final EARF and geopackages"
DEFAULT_GPKG_ROOT = r"Y:\geotags-uploads\ea-delineation"
DEFAULT_EARF_ROOT = r"D:\PSA-GIS\Camarines Sur\Project 1MAP\3_EA Delineation and Merging\1_Downloaded Files\Output\2_output_files"
DEFAULT_POPCEN_ROOT = r"Y:\geotags-uploads\ea-delineation"



def _clean_hier_name(s: str) -> str:
    return re.sub(r'[^a-zA-Z0-9]', '', str(s or '').lower())


def is_valid_mun_name(name: Optional[str]) -> bool:
    """
    Validates whether a candidate string is an actual municipality or city name,
    rather than an Enumeration Area (EA) label, numeric code, or empty placeholder.
    """
    if not name:
        return False
    s = str(name).strip()
    if not s or s.lower() in ("nan", "none", "null", "undefined", ""):
        return False
    if s.isdigit():
        return False
    # Reject strings that look like EA indicators (e.g. "EA 000000", "EA 157000", "EA_001", "EA-001", "EA 01")
    if re.match(r"^ea[\s_-]*\d+$", s, re.IGNORECASE) or re.match(r"^ea\s+", s, re.IGNORECASE):
        return False
    return True


def _match_hier_names(d_name: str, target_name: str) -> bool:
    cd = _clean_hier_name(d_name)
    ct = _clean_hier_name(target_name)
    if not cd or not ct:
        return False
    if cd == ct:
        return True
    if len(cd) >= 4 and len(ct) >= 4 and (cd in ct or ct in cd):
        return True
    cd_strip = cd.replace("cityof", "").replace("city", "").replace("municipalityof", "").replace("provinceof", "")
    ct_strip = ct.replace("cityof", "").replace("city", "").replace("municipalityof", "").replace("provinceof", "")
    if cd_strip and ct_strip:
        if cd_strip == ct_strip:
            return True
        if len(cd_strip) >= 4 and len(ct_strip) >= 4 and (cd_strip in ct_strip or ct_strip in cd_strip):
            return True
    return False


def is_version_dir(dir_name: str) -> bool:
    """
    Returns True if a directory name matches version/archive folder naming conventions.
    Matches folder names like 'versions', 'version', 'version_1', 'version 1', 'v1', 'v2', etc.
    """
    name = str(dir_name).strip().lower()
    if not name:
        return False
    if "version" in name:
        return True
    if re.match(r"^(?:v|ver)[-_ ]?\d+(?:\.\d+)*$", name):
        return True
    return False


def deduplicate_gpkg_files_by_pppmm(file_paths: List[str]) -> List[str]:
    """
    When multiple GeoPackage files share the same 5-digit <pppmm> filename prefix,
    prioritizes files matching '*ea2026_CO.gpkg' (case-insensitive), then keeps
    the file with the latest modification timestamp (os.path.getmtime), breaking
    exact timestamp ties in favor of '*_latest*' filenames.
    Files without a 5-digit <pppmm> prefix are preserved as-is.
    """
    if not file_paths:
        return []

    best_by_pppmm: Dict[str, Tuple[int, float, int, str]] = {}
    no_prefix_files: List[str] = []
    seen_paths = set()

    for fpath in file_paths:
        if not fpath:
            continue
        norm_p = os.path.normcase(os.path.abspath(fpath))
        if norm_p in seen_paths:
            continue
        seen_paths.add(norm_p)

        bname = os.path.basename(fpath)
        m = re.match(r"^(?:v\d+[-_])?(\d{5})(?:[_.\-\s]|$)", bname, re.IGNORECASE)
        if not m:
            no_prefix_files.append(fpath)
            continue

        pppmm = m.group(1)
        bname_low = bname.lower()
        is_co_tag = 1 if (bname_low.endswith("ea2026_co.gpkg") or "ea2026_co" in bname_low) else 0
        try:
            mtime = os.path.getmtime(fpath)
        except Exception:
            mtime = 0.0
        is_latest_tag = 1 if "_latest" in bname_low else 0

        score = (is_co_tag, mtime, is_latest_tag)
        prev = best_by_pppmm.get(pppmm)
        if prev is None or score > prev[:3]:
            best_by_pppmm[pppmm] = (is_co_tag, mtime, is_latest_tag, fpath)

    # Preserve deterministic sorted order
    result = [v[3] for v in best_by_pppmm.values()] + no_prefix_files
    result.sort(key=lambda p: os.path.basename(p).lower())
    return result


def find_gpkg_files_in_folder(folder_path: str, recursive: bool = False, pattern: str = "") -> List[str]:
    """
    Scans folder_path for all GeoPackage files (.gpkg / .sqlite),
    optionally filtering by filename pattern (e.g. '_latest' for '*_latest.gpkg'),
    excluding temporary files ('~$') and 'versions' directories.
    If pattern is provided but yields 0 matching files, it falls back
    to returning all valid GeoPackage files found.
    """
    if not folder_path or not os.path.exists(folder_path):
        return []

    target_pattern = pattern.lower().strip() if pattern else ""
    candidate_files = []

    if recursive:
        for root, dirs, files in os.walk(folder_path):
            dirs[:] = [d for d in dirs if not is_version_dir(d)]
            rel_path = os.path.relpath(root, folder_path)
            if rel_path != "." and any(is_version_dir(part) for part in rel_path.replace(os.sep, "/").split("/")):
                continue
            for f in sorted(files):
                if f.lower().endswith((".gpkg", ".sqlite")) and not f.startswith("~$"):
                    candidate_files.append(os.path.normpath(os.path.join(root, f)))
    else:
        for f in sorted(os.listdir(folder_path)):
            fpath = os.path.join(folder_path, f)
            if os.path.isfile(fpath) and f.lower().endswith((".gpkg", ".sqlite")) and not f.startswith("~$"):
                candidate_files.append(os.path.normpath(fpath))

    if target_pattern:
        pattern_matches = [f for f in candidate_files if target_pattern in os.path.basename(f).lower()]
        if pattern_matches:
            return deduplicate_gpkg_files_by_pppmm(pattern_matches)

    return deduplicate_gpkg_files_by_pppmm(candidate_files)


REQUIRED_GPKG_COLUMNS = [
    "map_uuid",
    "geocode",
    "region",
    "province",
    "city_mun",
    "barangay",
    "ean",
    "name",
    "code",
    "hhcount",
    "bldgcount",
    "sy",
    "new_ean",
    "hh_count",
    "bldg_count",
    "ea_type",
    "remarks",
]


def get_gpkg_layer_columns(source: Union[str, Any], table_name: Optional[str] = None) -> List[str]:
    """Extracts column/attribute names from a GeoPackage file or QgsVectorLayer."""
    if hasattr(source, "fields"):
        try:
            return [f.name() for f in source.fields()]
        except Exception:
            pass

    fpath = str(source).strip()
    if not fpath or not os.path.exists(fpath):
        return []

    try:
        conn = sqlite3.connect(fpath)
        cur = conn.cursor()
        target_table = table_name
        if not target_table:
            cur.execute("""
                SELECT g.table_name 
                FROM gpkg_geometry_columns g
                JOIN gpkg_contents c ON g.table_name = c.table_name
                WHERE UPPER(g.geometry_type_name) IN ('POLYGON', 'MULTIPOLYGON')
            """)
            poly_rows = cur.fetchall()
            if poly_rows:
                target_table = poly_rows[0][0]
            else:
                cur.execute("SELECT table_name FROM gpkg_contents LIMIT 1")
                row = cur.fetchone()
                if row:
                    target_table = row[0]

        if target_table:
            cur.execute(f'PRAGMA table_info("{target_table}")')
            cols = [r[1] for r in cur.fetchall()]
            conn.close()
            return cols
        conn.close()
    except Exception:
        pass
    return []


def validate_gpkg_columns(source: Union[str, Any], table_name: Optional[str] = None) -> Tuple[bool, List[str], List[str]]:
    """
    Validates that a GeoPackage layer or file has all required column headers before upload.
    Returns (is_valid, missing_columns, existing_columns).
    Matching is case-insensitive.
    """
    cols = get_gpkg_layer_columns(source, table_name=table_name)
    existing_lower = {str(c).strip().lower(): str(c) for c in cols if c}
    
    missing = []
    for req in REQUIRED_GPKG_COLUMNS:
        if req.lower() not in existing_lower:
            missing.append(req)

    return (len(missing) == 0), missing, cols


def get_gpkg_polygon_layer_info(fpath: str) -> Tuple[bool, List[str], str]:
    """
    Inspects a GeoPackage (.gpkg or .sqlite) file and returns:
    (has_polygon, polygon_table_names, summary_str)
    """
    if not fpath or not os.path.exists(fpath):
        return False, [], "File not found"
    try:
        conn = sqlite3.connect(fpath)
        cur = conn.cursor()
        cur.execute("""
            SELECT g.table_name, UPPER(g.geometry_type_name) 
            FROM gpkg_geometry_columns g
            JOIN gpkg_contents c ON g.table_name = c.table_name
        """)
        rows = cur.fetchall()
        conn.close()

        if not rows:
            return False, [], "Non-Spatial Table"

        poly_tables = [r[0] for r in rows if "POLYGON" in r[1]]
        all_types = sorted(list(set(r[1] for r in rows)))
        type_str = ", ".join(all_types)

        if poly_tables:
            return True, poly_tables, f"Polygon ({', '.join(poly_tables)})"
        else:
            return False, [], f"Non-Polygon ({type_str})"
    except Exception:
        return True, [], "GeoPackage"


def find_earf_files_in_folder(folder_path: str, recursive: bool = False, pattern: str = "_earf") -> List[str]:
    """
    Scans folder_path for all Preliminary EARF Excel files (.xlsx / .xls)
    that contain '_earf' in their filename (case-insensitive),
    excluding temporary files ('~$') and 'versions' directories.
    """
    if not folder_path or not os.path.exists(folder_path):
        return []

    earf_files = []
    target_pattern = pattern.lower().strip() if pattern else "_earf"

    if recursive:
        for root, dirs, files in os.walk(folder_path):
            dirs[:] = [d for d in dirs if not is_version_dir(d)]
            rel_path = os.path.relpath(root, folder_path)
            if rel_path != "." and any(is_version_dir(part) for part in rel_path.replace(os.sep, "/").split("/")):
                continue
            for f in sorted(files):
                f_low = f.lower()
                if f_low.endswith((".xlsx", ".xls")) and not f.startswith("~$"):
                    if target_pattern in f_low:
                        earf_files.append(os.path.normpath(os.path.join(root, f)))
    else:
        for f in sorted(os.listdir(folder_path)):
            fpath = os.path.join(folder_path, f)
            f_low = f.lower()
            if os.path.isfile(fpath) and f_low.endswith((".xlsx", ".xls")) and not f.startswith("~$"):
                if target_pattern in f_low:
                    earf_files.append(os.path.normpath(fpath))

    return earf_files


def find_popcen_files_in_folder(folder_path: str, recursive: bool = False, pattern: Optional[str] = None) -> List[str]:
    """
    Scans folder_path for all 2024 POPCEN Excel/CSV files (.xlsx / .xls / .csv),
    excluding temporary files ('~$') and 'versions' directories.
    If pattern is given and matching files exist, returns those;
    otherwise returns all valid Excel/CSV files in the directory.
    """
    if not folder_path or not os.path.exists(folder_path):
        return []

    target_pattern = pattern.lower().strip() if pattern else "popcen"

    candidate_files = []
    if recursive:
        for root, dirs, files in os.walk(folder_path):
            dirs[:] = [d for d in dirs if not is_version_dir(d)]
            rel_path = os.path.relpath(root, folder_path)
            if rel_path != "." and any(is_version_dir(part) for part in rel_path.replace(os.sep, "/").split("/")):
                continue
            for f in sorted(files):
                f_low = f.lower()
                if f_low.endswith((".xlsx", ".xls", ".csv")) and not f.startswith("~$"):
                    candidate_files.append(os.path.normpath(os.path.join(root, f)))
    else:
        for f in sorted(os.listdir(folder_path)):
            fpath = os.path.join(folder_path, f)
            f_low = f.lower()
            if os.path.isfile(fpath) and f_low.endswith((".xlsx", ".xls", ".csv")) and not f.startswith("~$"):
                candidate_files.append(os.path.normpath(fpath))

    matched = [f for f in candidate_files if target_pattern in os.path.basename(f).lower()]
    if matched:
        return matched
    return candidate_files




def is_summary_header_record(r: Dict[str, Any]) -> bool:
    """
    Option A: Checks whether a record is an administrative summary header row
    (Province summary, Municipality summary, or empty Barangay header with no counts/geometry).
    Genuine single-EA barangays (with POPCEN 5-EA, geometry, or counts) return False (kept).
    """
    gc = str(r.get("geocode", "") or "").strip()
    if not gc:
        return True
    if gc.endswith("00000000"):
        return True
    if gc.endswith("000000"):
        # Check if record has explicit geometry indicators from GPKG or matching
        in_p = r.get("in_popcen") in (1, "1", True)
        in_g = (
            r.get("in_gpkg") in (1, "1", True)
            or bool(r.get("has_geometry"))
            or bool(r.get("map_uuid"))
            or bool(r.get("geom_status"))
            or bool(r.get("layer_source"))
        )
        ne = str(r.get("new_enumeration_area_code") or r.get("new_ean") or "").strip()
        hh = str(
            r.get("household_count")
            or r.get("earf_household_count")
            or r.get("no_of_households")
            or r.get("hh_count")
            or r.get("hhcount")
            or ""
        ).strip()
        bldg = str(
            r.get("building_count")
            or r.get("earf_building_count")
            or r.get("bldg_count")
            or r.get("bldgcount")
            or ""
        ).strip()
        if not in_p and not in_g and (not ne or ne == "000000") and not hh and not bldg:
            return True
    return False


def cluster_merged_records(b_records: List[Dict[str, Any]]) -> List[Tuple[Dict[str, Any], List[Dict[str, Any]]]]:
    """
    Finds connected components of merged records within a barangay.
    Returns a list of tuples: (prevailing_record, [absorbed_records]) for each merge group.
    Prevailing record is determined under official PSA census cartography guidelines:
      1. Higher 2024 Household Count (no_of_households / popcen_households)
      2. Active geometry in GeoPackage (in_gpkg / has_geometry)
      3. Remarks not containing 'merged to' or 'merged into' (survivor remarks say 'merged with')
      4. Lowest baseline EAN
    """
    merged_records = []
    for r in b_records:
        if is_summary_header_record(r):
            continue
        ea_t = str(r.get("ea_type") or r.get("ea_lifecycle") or "").strip().upper()
        rem = str(r.get("remarks") or r.get("earf_remarks") or r.get("popcen_remarks") or "").strip()
        if ("MERG" in ea_t) or ("MERG" in rem.upper()):
            merged_records.append(r)

    if not merged_records:
        return []

    n_m = len(merged_records)
    adj = collections.defaultdict(list)

    for i in range(n_m):
        ri = merged_records[i]
        rem_i = str(ri.get("remarks") or ri.get("earf_remarks") or ri.get("popcen_remarks") or "").strip()
        rec_i = str(ri.get("recoded_ean") or "").strip()
        new_i = str(ri.get("new_enumeration_area_code") or ri.get("new_ean") or "").strip()
        ean_i = str(ri.get("ean") or "").strip()

        targets_i = set()
        for m in re.finditer(r"merge[d\s]+(?:to|with|into)\s+(?:EA\s*)?(\d+)", rem_i, re.IGNORECASE):
            targets_i.add(m.group(1).zfill(6))
            targets_i.add(str(int(m.group(1))))

        for j in range(i + 1, n_m):
            rj = merged_records[j]
            rem_j = str(rj.get("remarks") or rj.get("earf_remarks") or rj.get("popcen_remarks") or "").strip()
            rec_j = str(rj.get("recoded_ean") or "").strip()
            new_j = str(rj.get("new_enumeration_area_code") or rj.get("new_ean") or "").strip()
            ean_j = str(rj.get("ean") or "").strip()

            targets_j = set()
            for m in re.finditer(r"merge[d\s]+(?:to|with|into)\s+(?:EA\s*)?(\d+)", rem_j, re.IGNORECASE):
                targets_j.add(m.group(1).zfill(6))
                targets_j.add(str(int(m.group(1))))

            is_connected = False
            # 1. Share non-empty recoded_ean (if valid)
            if rec_i and rec_j and rec_i == rec_j:
                is_connected = True
            # 2. Share non-empty new_ean
            elif new_i and new_j and new_i == new_j:
                is_connected = True
            # 3. ri targets rj's ean or new_ean
            elif ean_j and (ean_j in targets_i or ean_j.zfill(6) in targets_i or (ean_j.isdigit() and str(int(ean_j)) in targets_i)):
                is_connected = True
            elif new_j and (new_j in targets_i or new_j.zfill(6) in targets_i or (new_j.isdigit() and str(int(new_j)) in targets_i)):
                is_connected = True
            # 4. rj targets ri's ean or new_ean
            elif ean_i and (ean_i in targets_j or ean_i.zfill(6) in targets_j or (ean_i.isdigit() and str(int(ean_i)) in targets_j)):
                is_connected = True
            elif new_i and (new_i in targets_j or new_i.zfill(6) in targets_j or (new_i.isdigit() and str(int(new_i)) in targets_j)):
                is_connected = True
            # 5. Share common target in remarks
            elif targets_i and targets_j and (targets_i & targets_j):
                is_connected = True

            if is_connected:
                adj[i].append(j)
                adj[j].append(i)

    visited = [False] * n_m
    groups = []
    for i in range(n_m):
        if visited[i]:
            continue
        comp = []
        queue = [i]
        visited[i] = True
        while queue:
            curr = queue.pop(0)
            comp.append(curr)
            for neighbor in adj[curr]:
                if not visited[neighbor]:
                    visited[neighbor] = True
                    queue.append(neighbor)

        comp_records = [merged_records[idx] for idx in comp]
        if len(comp_records) <= 1:
            r = comp_records[0]
            rem = str(r.get("remarks") or r.get("earf_remarks") or r.get("popcen_remarks") or "").lower()
            if any(k in rem for k in ("merged to", "merged into")) and not (r.get("in_gpkg") or r.get("has_geometry")):
                groups.append((r, [r]))
            else:
                groups.append((r, []))
            continue

        def prevailing_score(rec):
            hh_2024 = 0
            try:
                hh_raw = rec.get("no_of_households")
                if hh_raw is None or str(hh_raw).strip() == "":
                    hh_raw = rec.get("popcen_households")
                if hh_raw is None or str(hh_raw).strip() == "":
                    hh_raw = rec.get("household_count")
                if hh_raw is None or str(hh_raw).strip() == "":
                    hh_raw = rec.get("earf_household_count")
                if str(hh_raw).isdigit():
                    hh_2024 = int(hh_raw)
            except Exception:
                pass

            has_geom = 1 if (rec.get("in_gpkg") or rec.get("has_geometry")) else 0
            rem_low = str(rec.get("remarks") or rec.get("earf_remarks") or rec.get("popcen_remarks") or "").lower()
            not_merged_to = 0 if any(k in rem_low for k in ("merged to", "merged into")) else 1
            orig_ean = str(rec.get("ean") or "").strip()
            ean_int = int(orig_ean) if orig_ean.isdigit() else 999999

            return (hh_2024, has_geom, not_merged_to, -ean_int)

        sorted_m = sorted(comp_records, key=prevailing_score, reverse=True)
        prevailing = sorted_m[0]
        absorbed = sorted_m[1:]
        groups.append((prevailing, absorbed))

    return groups


def compute_recoded_enumeration_areas(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Computes and populates 'recoded_ean' across records using PSA rules:
      - Scope: Per Barangay (PSGC prefix: prov_code + city_mun_code + barangay_code).
      - Option B: Keeps Column 16 ('new_enumeration_area_code' / 'new_ean') as the raw preliminary input code (e.g. '004003').
      - Rule A (Single EA Barangay): If only 1 resulting EA in barangay (or merged to 1 EA), code is strictly '000000'.
      - Rule B (Multi-EA Barangay - Retained / Base EAs): Sequentially numbered ending in '000' (e.g. '001000', '002000').
      - Rule C (Merged EA): Merged parts share the recoded code of their target merged EA.
      - Rule D (Delineated / Split EA - Appended to the last): Appended incrementally after the last base EA
        (e.g. if base EAs are 001000, 002000, 003000, the new split '004003' becomes '004000').
    """
    if not records:
        return records

    def is_base_code(code: str) -> bool:
        c = str(code or "").replace(".0", "").strip()
        if c.isdigit() and len(c) == 6 and c.endswith("000") and c != "000000":
            return True
        return False

    by_brgy = collections.defaultdict(list)
    for r in records:
        if is_summary_header_record(r):
            r["recoded_ean"] = ""
            r["final_ean"] = ""
            continue
        gc = str(r.get("geocode", "") or "").strip()
        brgy_code = str(r.get("barangay_code", "") or "").strip()
        prov = str(r.get("province_code", "") or "").strip()
        mun = str(r.get("city_mun_code", "") or "").strip()

        if prov and mun and brgy_code:
            brgy_key = f"{prov.zfill(3)}{mun.zfill(2)}{brgy_code.zfill(3)}"
        elif len(gc) >= 8:
            if len(gc) == 16:
                brgy_key = gc[2:10]
            else:
                brgy_key = gc[:8]
        else:
            brgy_key = str(r.get("areaname", "") or r.get("geographic_name") or "UNKNOWN")
        by_brgy[brgy_key].append(r)

    for brgy_key, b_records in by_brgy.items():
        # Cluster merged records so all records in a merge group share the prevailing EA's entity key
        merged_groups = cluster_merged_records(b_records)
        merged_entity_keys = {}
        for prevailing, absorbed_list in merged_groups:
            prev_ean = str(prevailing.get("ean") or "").strip().replace(".0", "")
            if prev_ean.isdigit() and len(prev_ean) < 6:
                prev_ean = f"{int(prev_ean):03d}000" if len(prev_ean) <= 3 else f"{int(prev_ean):06d}"
            comp_key = f"MERGED_{prev_ean or id(prevailing)}"
            merged_entity_keys[id(prevailing)] = comp_key
            for abs_rec in absorbed_list:
                merged_entity_keys[id(abs_rec)] = comp_key

        record_entities = []
        seen_base_keys = collections.defaultdict(int)
        seen_split_keys = collections.defaultdict(int)

        for r in b_records:
            # Preserve raw preliminary new_ean/new_enumeration_area_code in Column 16 (Option B)
            orig_nean = str(r.get("new_enumeration_area_code") or r.get("new_ean") or "").strip().replace(".0", "")
            if orig_nean == "1004":
                orig_nean = ""

            # Normalize raw preliminary code format if numeric without changing its identity
            if orig_nean:
                if orig_nean.isdigit():
                    if len(orig_nean) <= 3:
                        norm_nean = f"{int(orig_nean):03d}000"
                    elif len(orig_nean) == 4:
                        norm_nean = f"{int(orig_nean[:3]):03d}00{orig_nean[3:]}"
                    else:
                        norm_nean = f"{int(orig_nean):06d}"
                else:
                    norm_nean = orig_nean
                r["new_enumeration_area_code"] = norm_nean
                r["new_ean"] = norm_nean
            else:
                norm_nean = ""
                r["new_enumeration_area_code"] = ""
                r["new_ean"] = ""

            old_ean = str(r.get("ean", "") or "").strip().replace(".0", "")
            if old_ean.isdigit() and len(old_ean) < 6:
                old_ean = f"{int(old_ean):03d}000" if len(old_ean) <= 3 else f"{int(old_ean):06d}"

            ea_t = str(r.get("ea_type") or r.get("ea_lifecycle") or "").upper().strip()
            rem = str(r.get("remarks") or r.get("earf_remarks") or r.get("popcen_remarks") or "").strip()

            is_merged = "MERG" in ea_t or "MERG" in rem.upper()
            target_merged = ""
            if is_merged:
                m = re.search(r"merge[d\s]+(?:to|with|into)\s+(?:EA\s*)?(\d+)", rem, re.IGNORECASE)
                if m:
                    target_merged = m.group(1).zfill(6)
                elif orig_nean and is_base_code(orig_nean):
                    target_merged = orig_nean.zfill(6)
                elif old_ean and is_base_code(old_ean):
                    target_merged = old_ean.zfill(6)

            has_sub_code = bool(norm_nean.isdigit() and len(norm_nean) == 6 and not norm_nean.endswith("000") and norm_nean != "000000")
            is_explicit_split = bool("SPLIT" in ea_t or "DELIN" in ea_t or "delineat" in rem.lower())

            cand_base = old_ean if is_base_code(old_ean) else (norm_nean if is_base_code(norm_nean) else "")

            if is_merged:
                entity_key = merged_entity_keys.get(id(r)) or target_merged or (cand_base or "MERGED_TARGET")
                record_entities.append((r, entity_key, "MERGED", norm_nean, old_ean))
            elif has_sub_code:
                # Sub-code e.g. 004003, 003002 -> Appended Delineated entity
                entity_key = norm_nean
                record_entities.append((r, entity_key, "DELINEATED", norm_nean, old_ean))
            elif cand_base:
                if seen_base_keys[cand_base] == 0:
                    seen_base_keys[cand_base] += 1
                    entity_key = cand_base
                    record_entities.append((r, entity_key, "BASE", norm_nean, old_ean))
                else:
                    # Duplicate row for same base code -> Appended split part
                    seen_split_keys[cand_base] += 1
                    entity_key = f"{cand_base}_split_{seen_split_keys[cand_base]}"
                    record_entities.append((r, entity_key, "DELINEATED", norm_nean, old_ean))
            elif is_explicit_split:
                entity_key = norm_nean or f"SPLIT_{id(r)}"
                record_entities.append((r, entity_key, "DELINEATED", norm_nean, old_ean))
            else:
                entity_key = norm_nean or old_ean or f"BASE_{id(r)}"
                record_entities.append((r, entity_key, "BASE", norm_nean, old_ean))

        unique_entities = {ent[1] for ent in record_entities}

        # Rule A: Single-EA Barangay (or all merged into 1 EA)
        if len(unique_entities) <= 1:
            for r, ent_key, kind, norm_nean, old_ean in record_entities:
                r["recoded_ean"] = "000000"
                r["final_ean"] = "000000"
            continue

        # Rule B & D: Multi-EA Barangay
        base_merged_entities = []
        delineated_entities = []

        for r, ent_key, kind, norm_nean, old_ean in record_entities:
            if kind == "DELINEATED":
                if ent_key not in delineated_entities:
                    delineated_entities.append(ent_key)
            else:
                if ent_key not in base_merged_entities:
                    base_merged_entities.append(ent_key)

        def sort_key(k: str):
            digits = "".join(c for c in k if c.isdigit())
            return (int(digits) if digits else 999999, k)

        sorted_base = sorted(base_merged_entities, key=sort_key)
        sorted_delineated = sorted(delineated_entities, key=sort_key)

        ordered_all_entities = sorted_base + sorted_delineated

        # Incremental alignment (k = 1, 2, ...): k -> f"{k:03d}000"
        recoding_map = {}
        for k, ent_key in enumerate(ordered_all_entities, start=1):
            recoding_map[ent_key] = f"{k:03d}000"

        for r, ent_key, kind, norm_nean, old_ean in record_entities:
            code_res = recoding_map.get(ent_key, f"{len(ordered_all_entities):03d}000")
            r["recoded_ean"] = code_res
            r["final_ean"] = code_res

    return records


def identify_absorbed_records(records: List[Dict[str, Any]]) -> Set[int]:
    """
    Identifies absorbed merged EAs within each barangay.
    Under official PSA census cartography guidelines:
      - The EA in a merge group with the HIGHER 2024 Household Count is the PREVAILING EA (The Survivor).
      - The EA with the LOWER 2024 Household Count is the ABSORBED EA.
      - In case of a tie in 2024 household count:
          1. Active geometry in GeoPackage
          2. Remarks not containing 'merged to' or 'merged into' (survivor typically has 'merged with')
          3. Base EAN matches target recoded EAN
          4. Lowest baseline EAN
      - The absorbed EA should NOT have values in columns J, K, L, and M in the Final EARF Excel.
    Returns a set of id(record) for all absorbed records.
    """
    absorbed_set: Set[int] = set()
    if not records:
        return absorbed_set

    by_brgy = collections.defaultdict(list)
    for r in records:
        if is_summary_header_record(r):
            continue
        gc = str(r.get("geocode", "") or "").strip()
        brgy_code = str(r.get("barangay_code", "") or "").strip()
        prov = str(r.get("province_code", "") or "").strip()
        mun = str(r.get("city_mun_code", "") or "").strip()

        if prov and mun and brgy_code:
            brgy_key = f"{prov.zfill(3)}{mun.zfill(2)}{brgy_code.zfill(3)}"
        elif len(gc) >= 8:
            brgy_key = gc[2:10] if len(gc) == 16 else gc[:8]
        else:
            brgy_key = str(r.get("areaname", "") or r.get("geographic_name") or "UNKNOWN")
        by_brgy[brgy_key].append(r)

    for brgy_key, b_records in by_brgy.items():
        groups = cluster_merged_records(b_records)
        for prevailing, absorbed_list in groups:
            for abs_rec in absorbed_list:
                absorbed_set.add(id(abs_rec))

    return absorbed_set


def filter_pcd_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Filters records for the PCD deliverable (<pppmm>_earf2026_PCD.xlsx):
      - RETAINED: 100% kept.
      - DELINEATED / SPLIT (treated as equivalent): 100% kept (all subdivided parts).
      - MERGED: Absorbed merged partner rows are filtered out so that only the surviving
        prevailing EA record is kept.
    """
    if not records:
        return []

    # First ensure recoded_ean is populated across records
    records = compute_recoded_enumeration_areas(records)
    absorbed_set = identify_absorbed_records(records)

    filtered_records: List[Dict[str, Any]] = []
    for r in records:
        if is_summary_header_record(r):
            continue
        if id(r) in absorbed_set:
            continue
        if not (r.get("in_gpkg") or r.get("has_geometry")):
            continue
        filtered_records.append(r)

    return filtered_records


def audit_matched_flags(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Evaluates 5 critical PSA cartography validation flags across reconciled records:
      - FLAG-01: Duplicate rows based on new enumeration area code within each Barangay.
      - FLAG-02: EA subject for delineation/merging not processed without remarks.
      - FLAG-03: Source year consistency against GPKG ea_type (Retained -> 2024, Others -> 2026).
      - FLAG-04: EA count should not be null, empty, or zero for pure EA records.
      - FLAG-05: No duplicate final 14-digit geocode across physical features.
    Populates 'validation_flags' and 'flag_notes' in each record dict.
    """
    if not records:
        return records

    brgy_groups = collections.defaultdict(list)
    geocode_counts = collections.defaultdict(int)

    for r in records:
        if is_summary_header_record(r):
            r["validation_flags"] = ""
            r["flag_notes"] = ""
            continue
        gc = str(r.get("geocode") or "").strip()
        final_gc = str(r.get("ea_geocode") or gc).strip()
        if final_gc:
            geocode_counts[final_gc] += 1

        b_code = str(r.get("barangay_code") or "").strip().zfill(3)
        p_code = str(r.get("province_code") or "").strip()
        m_code = str(r.get("city_mun_code") or "").strip()
        if not p_code and len(gc) >= 3:
            p_code = gc[:3]
        if not m_code and len(gc) >= 5:
            m_code = gc[3:5]
        if (not b_code or b_code == "000") and len(gc) >= 8:
            b_code = gc[5:8]
        brgy_key = f"{p_code.zfill(3)}{m_code.zfill(2)}{b_code.zfill(3)}"
        brgy_groups[brgy_key].append(r)

    for brgy_key, b_recs in brgy_groups.items():
        nean_counts = collections.defaultdict(int)
        for r in b_recs:
            nean = str(r.get("new_enumeration_area_code") or r.get("new_ean") or "").strip().replace(".0", "")
            if nean and nean not in ("0", "000000", "-", "NONE", "NAN", "NULL"):
                nean_counts[nean] += 1

        for r in b_recs:
            flags = []
            notes = []

            # FLAG-01: Duplicate rows based on new enumeration area in barangay
            nean = str(r.get("new_enumeration_area_code") or r.get("new_ean") or "").strip().replace(".0", "")
            if nean and nean not in ("0", "000000", "-", "NONE", "NAN", "NULL"):
                if nean_counts[nean] > 1:
                    flags.append("FLAG-01")
                    notes.append(f"FLAG-01: Duplicate new EA code '{nean}' in Barangay ({nean_counts[nean]} rows)")

            # FLAG-02: EA subject for delineation/merging not processed without remarks
            delin_val = str(r.get("ea_subject_for_delineation") or r.get("popcen_delineation") or "").strip().upper()
            merg_val = str(r.get("ea_subject_for_merging") or r.get("popcen_merging") or "").strip().upper()
            is_subject = bool(delin_val in ("1", "YES", "TRUE", "Y") or merg_val in ("1", "YES", "TRUE", "Y"))
            ea_life = str(r.get("ea_lifecycle") or "").strip().upper()
            ea_t = str(r.get("ea_type") or "").strip().upper()
            is_retained = ("RETAIN" in ea_life or "RETAIN" in ea_t or not (is_subject and any(k in ea_life for k in ("SPLIT", "MERG", "DELIN"))))
            rem = str(r.get("remarks") or r.get("earf_remarks") or r.get("popcen_remarks") or "").strip()

            if is_subject and is_retained and not rem:
                reason = "delineation" if delin_val in ("1", "YES", "TRUE", "Y") else "merging"
                flags.append("FLAG-02")
                notes.append(f"FLAG-02: EA subject for {reason} not processed without explanatory remarks")

            # FLAG-03: if ea_type is retained then sy is 2024, else 2026
            sy = str(r.get("source_year") or r.get("sy") or "").strip().replace(".0", "")
            check_ea_type = ea_t or ea_life
            if "RETAIN" in check_ea_type:
                if sy and sy != "2024":
                    flags.append("FLAG-03")
                    notes.append(f"FLAG-03: Inconsistent SY '{sy}' for Retained EA (expected 2024)")
            elif any(k in check_ea_type for k in ("SPLIT", "MERG", "DELIN", "RESET")):
                if sy and sy != "2026":
                    flags.append("FLAG-03")
                    notes.append(f"FLAG-03: Inconsistent SY '{sy}' for {check_ea_type} EA (expected 2026)")

            # FLAG-04: ea count should not be null
            eacnt = str(r.get("no_of_eas") or r.get("eacount") or r.get("number_of_eas") or "").strip().replace(".0", "")
            if not eacnt or eacnt.upper() in ("NONE", "NAN", "NULL"):
                eacnt = str(r.get("household_count") or r.get("earf_household_count") or r.get("no_of_households") or "").strip().replace(".0", "")
            if not eacnt or eacnt in ("0", "NONE", "NAN", "NULL"):
                flags.append("FLAG-04")
                notes.append("FLAG-04: EA count is null, blank, or zero")

            # FLAG-05: no duplicate geocode
            gc = str(r.get("geocode") or "").strip()
            final_gc = str(r.get("ea_geocode") or gc).strip()
            if final_gc and geocode_counts[final_gc] > 1:
                flags.append("FLAG-05")
                notes.append(f"FLAG-05: Duplicate geocode detected ({geocode_counts[final_gc]} occurrences)")

            r["validation_flags"] = "; ".join(flags)
            r["flag_notes"] = "; ".join(notes)

    return records


def extract_sort_geocode(r_item: Dict[str, Any]) -> str:
    """Extracts or computes the 14-digit geocode for sorting records."""
    p = str(r_item.get("province_code") or "").strip()
    m = str(r_item.get("city_mun_code") or "").strip()
    b = str(r_item.get("barangay_code") or "").strip()
    gc = str(r_item.get("geocode") or "").strip()
    if not (p and m and b) and len(gc) >= 8:
        if not p: p = gc[:3]
        if not m: m = gc[3:5]
        if not b: b = gc[5:8]
    p = p.zfill(3)
    m = m.zfill(2)
    b = b.zfill(3)

    final_ea = str(r_item.get("recoded_ean") or r_item.get("final_ean") or "").strip()
    if final_ea.isdigit() and len(final_ea) < 6:
        final_ea = f"{int(final_ea):03d}000" if len(final_ea) <= 3 else f"{int(final_ea):06d}"
    if not final_ea:
        prelim_ea = str(r_item.get("new_enumeration_area_code") or r_item.get("new_ean") or "").strip()
        if prelim_ea.isdigit() and len(prelim_ea) < 6:
            prelim_ea = f"{int(prelim_ea):03d}000" if len(prelim_ea) <= 3 else f"{int(prelim_ea):06d}"
        ean_raw = str(r_item.get("ean") or "000000").strip()
        if ean_raw.isdigit() and len(ean_raw) < 6:
            ean_raw = f"{int(ean_raw):03d}000" if len(ean_raw) <= 3 else f"{int(ean_raw):06d}"
        final_ea = prelim_ea or ean_raw

    ea_gc = str(r_item.get("ea_geocode") or "").strip()
    if not ea_gc or len(ea_gc) != 14:
        ea_gc = f"{p}{m}{b}{final_ea}"
    return ea_gc


def export_matched_to_excel(
    records: List[Dict[str, Any]], 
    out_path: str,
    metadata: Optional[Dict[str, str]] = None,
    is_pcd: bool = False
):
    """
    Exports matched records to the official PSA Final EARF Excel workbook (.xlsx)
    matching the exact 15-column template structure:
      - Sheet 1: '2026 Final EARF' (15-column PSA official hierarchical format, or 12-column for PCD)
        - Row 1: '2026 Final Enumeration Area Reference File'
        - Row 2: 'As of Oct 2026'
        - Row 3: Group Headers ('2024 EARF' [B3:I3] | '2026 Preliminary EA' [J3:P3] or [I3:L3] for PCD)
        - Row 4: Column Headers (Prov, Mun, Brgy, EA, Number of EAs, Province/City/Barangay/EA name,
                 Number of Households, Number of Buildings, Prelim EA Code, Final EA Code,
                 Household Count, Building Count, EA Type, Source Year, Remarks)
                 (For PCD: includes 2026 Preliminary EA Household Count & Building Count; columns H, I, J, N, O are removed and remarks values are cleared)
        - Row 5: Numbered tags (2) to (14)
        - Row 6+: Hierarchical rows (Province summary, Municipality summary, Barangay summary,
                 and pure EA rows with recoded_ean in Final EA Code, peach highlight for MERGED EAs)
      - Sheet 2: 'Reconciliation Log' (22-column comprehensive side-by-side reconciliation, omitted for PCD)
    """
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter

    # Filter out administrative summary headers so only pure EAs are in records
    pure_records = []
    for r in records:
        if not is_summary_header_record(r):
            pure_records.append(r)
    records = pure_records

    # Reconcile duplicate / unmerged partner rows (e.g. UNMATCHED_EARF and UNMATCHED_GPKG
    # representing the same physical split EA within the same barangay).
    # Group by (Barangay, Prelim EA / New EAN / Code):
    deduped_records = []
    seen_brgy_entries = {}
    for r in records:
        if r.get("from_exported_gpkg"):
            deduped_records.append(r)
            continue

        gc = str(r.get("geocode", "") or "").strip()
        brgy_c = str(r.get("barangay_code", "") or (gc[5:8] if len(gc) >= 8 else "")).strip().zfill(3)
        prov_c = str(r.get("province_code", "") or (gc[:3] if len(gc) >= 3 else "")).strip().zfill(3)
        mun_c = str(r.get("city_mun_code", "") or (gc[3:5] if len(gc) >= 5 else "")).strip().zfill(2)
        nean = str(r.get("new_enumeration_area_code") or r.get("new_ean") or r.get("code") or "").strip().replace(".0", "")
        if nean.isdigit() and len(nean) < 6:
            nean = f"{int(nean):03d}000" if len(nean) <= 3 else f"{int(nean):06d}"
        
        # If this row is unmatched and has a prelim/new_ean, check if we already have an entry for this EA in the barangay
        b_key = (prov_c, mun_c, brgy_c, nean) if (brgy_c != "000" and nean) else None
        
        if b_key and b_key in seen_brgy_entries:
            prev_r = seen_brgy_entries[b_key]
            # Merge information into the previous record
            for k in ("household_count", "earf_household_count", "building_count", "earf_building_count", "ea_type", "source_year", "remarks", "earf_remarks"):
                if not prev_r.get(k) and r.get(k):
                    prev_r[k] = r.get(k)
            # If current record has GPKG or geometry, ensure flags and counts are reflected
            if r.get("in_gpkg") or r.get("has_geometry"):
                prev_r["in_gpkg"] = 1
                prev_r["has_geometry"] = r.get("has_geometry")
                if r.get("household_count"):
                    prev_r["household_count"] = r.get("household_count")
                if r.get("building_count"):
                    prev_r["building_count"] = r.get("building_count")
            if r.get("in_earf"):
                prev_r["in_earf"] = 1
            if prev_r.get("in_earf") and prev_r.get("in_gpkg"):
                prev_r["match_status"] = "MATCHED_ALL" if prev_r.get("in_popcen") else "UNMATCHED_GPKG_EARF"
            continue
        
        if b_key:
            seen_brgy_entries[b_key] = r
        deduped_records.append(r)
    records = deduped_records

    # Strictly sort records by geocode
    _extract_sort_geocode = extract_sort_geocode
    records = sorted(records, key=_extract_sort_geocode)

    # Ensure recoded_ean is populated across records
    if any(not r.get("recoded_ean") for r in records):
        records = compute_recoded_enumeration_areas(records)

    absorbed_set = identify_absorbed_records(records)

    wb = openpyxl.Workbook()
    
    # ----------------------------------------------------
    # SHEET 1: Official 15-Column PSA Final EARF Template
    # ----------------------------------------------------
    ws1 = wb.active
    ws1.title = "Final EARF"

    # Styling Palette
    fill_green_grp = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
    fill_blue_grp = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    fill_peach_merged = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")
    fill_neutral_gray = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")

    font_title = Font(name="Calibri", size=14, bold=True, color="000000")
    font_subtitle = Font(name="Calibri", size=10, bold=False, color="000000")
    font_group_header = Font(name="Calibri", size=11, bold=True, color="000000")
    font_col_header = Font(name="Calibri", size=10, bold=True, color="000000")
    font_col_num = Font(name="Calibri", size=9, bold=False, color="000000")
    font_bold = Font(name="Calibri", size=10, bold=True, color="000000")
    font_data = Font(name="Calibri", size=10, color="000000")
    font_final_ea = Font(name="Calibri", size=10, bold=True, color="000000")

    thin_border = Border(
        left=Side(style='thin', color='D9D9D9'),
        right=Side(style='thin', color='D9D9D9'),
        top=Side(style='thin', color='D9D9D9'),
        bottom=Side(style='thin', color='D9D9D9')
    )
    header_border = Border(
        left=Side(style='thin', color='D9D9D9'),
        right=Side(style='thin', color='D9D9D9'),
        top=Side(style='thin', color='D9D9D9'),
        bottom=Side(style='medium', color='000000')
    )

    center_align = Alignment(horizontal="center", vertical="center")
    wrap_center_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left_align = Alignment(horizontal="left", vertical="center")
    right_align = Alignment(horizontal="right", vertical="center")

    # Row 1: Title
    ws1["A1"] = "2026 Final Enumeration Area Reference File"
    ws1["A1"].font = font_title

    # Row 2: Subtitle (Reflects the month and year the file was created)
    as_of_val = ""
    if metadata and isinstance(metadata, dict):
        as_of_val = metadata.get("as_of") or metadata.get("created_at")
    if not as_of_val:
        as_of_val = datetime.now().strftime("%b %Y")
    as_of_text = str(as_of_val).strip()
    if not as_of_text.lower().startswith("as of"):
        as_of_text = f"As of {as_of_text}"
    ws1["A2"] = as_of_text
    ws1["A2"].font = font_subtitle

    # Row 3: Major Group Headers
    # Column A (Geocode) is standalone / unmerged from 2024 EARF with neutral fill
    cell_a3 = ws1.cell(row=3, column=1, value="")
    cell_a3.fill = fill_neutral_gray
    cell_a3.border = thin_border

    if is_pcd:
        # PCD: 2024 EARF covers Old Geocode to Number of EAs (Cols B to G, cols 2 to 7)
        ws1.merge_cells("B3:G3")
        ws1["B3"] = "2024 EARF"
        ws1["B3"].font = font_group_header
        ws1["B3"].alignment = center_align

        for c in range(2, 8):
            cell = ws1.cell(row=3, column=c)
            cell.fill = fill_green_grp
            cell.border = thin_border

        # PCD: 2026 Final EA covers Name, Final EA Code, Household Count, Building Count, Remarks (Cols H to L, cols 8 to 12)
        ws1.merge_cells("H3:L3")
        ws1["H3"] = "2026 Final EA"
        ws1["H3"].font = font_group_header
        ws1["H3"].alignment = center_align

        for c in range(8, 13):
            cell = ws1.cell(row=3, column=c)
            cell.fill = fill_blue_grp
            cell.border = thin_border
    else:
        # 2024 EARF covers Prov to Number of Buildings (Cols B to I)
        ws1.merge_cells("B3:I3")
        ws1["B3"] = "2024 EARF"
        ws1["B3"].font = font_group_header
        ws1["B3"].alignment = center_align

        for c in range(2, 10):
            cell = ws1.cell(row=3, column=c)
            cell.fill = fill_green_grp
            cell.border = thin_border

        # 2026 Preliminary EA covers Prelim EA Code to Remarks (Cols J to P, cols 10 to 16)
        ws1.merge_cells("J3:P3")
        ws1["J3"] = "2026 Preliminary EA"
        ws1["J3"].font = font_group_header
        ws1["J3"].alignment = center_align

        for c in range(10, 17):
            cell = ws1.cell(row=3, column=c)
            cell.fill = fill_blue_grp
            cell.border = thin_border

    # Row 4: Column Headers (16 Columns for Final EARF, 12 Columns for PCD)
    if is_pcd:
        # Removed columns H (2024 HH Count), I (2024 Bldg Count), J (Prelim EA), N (EA Type), O (Source Year)
        # Added Old Geocode at left side of Prov column; kept 2026 Preliminary EA Household Count & Building Count
        col_names = [
            "Geocode",
            "Old Geocode",
            "Prov", "Mun", "Brgy", "EA", "Number of\nEAs",
            "Province, City, Municipality,\nBarangay, and EA",
            "Final Enumeration\nArea Code",
            "Household\nCount", "Building\nCount",
            "Remarks"
        ]
    else:
        col_names = [
            "Geocode",
            "Prov", "Mun", "Brgy", "EA", "Number of\nEAs",
            "Province, City, Municipality,\nBarangay, and EA",
            "Number of\nHouseholds", "Number of\nBuildings",
            "Prelim Enumeration\nArea Code", "Final Enumeration\nArea Code",
            "Household\nCount", "Building\nCount", "EA Type",
            "Source\nYear", "Remarks"
        ]

    for idx, name in enumerate(col_names, start=1):
        cell = ws1.cell(row=4, column=idx, value=name)
        cell.font = font_col_header
        cell.alignment = wrap_center_align
        if idx == 1:
            cell.fill = fill_neutral_gray
        elif (is_pcd and idx <= 7) or (not is_pcd and idx <= 9):
            cell.fill = fill_green_grp
        else:
            cell.fill = fill_blue_grp
        cell.border = thin_border

    # Row 5: Column Numbers
    if is_pcd:
        col_nums = [
            "(1)",
            "",
            "(2)", "(3)", "(4)", "(5)", "(6)",
            "(7)",
            "(8)", "(9)", "(10)", ""
        ]
    else:
        col_nums = [
            "(1)",
            "(2)", "(3)", "(4)", "(5)", "(6)",
            "(7)", "(8)", "(9)",
            "(10)", "",
            "(11)", "(12)", "(13)", "(14)", ""
        ]

    for idx, num in enumerate(col_nums, start=1):
        cell = ws1.cell(row=5, column=idx, value=num)
        cell.font = font_col_num
        cell.alignment = center_align
        if idx == 1:
            cell.fill = fill_neutral_gray
        elif (is_pcd and idx <= 7) or (not is_pcd and idx <= 9):
            cell.fill = fill_green_grp
        else:
            cell.fill = fill_blue_grp
        cell.border = header_border

    ws1.row_dimensions[1].height = 26
    ws1.row_dimensions[2].height = 18
    ws1.row_dimensions[3].height = 22
    ws1.row_dimensions[4].height = 32
    ws1.row_dimensions[5].height = 18

    # Hierarchy Resolution
    resolved_prov_code = ""
    resolved_mun_code = ""
    resolved_prov_name = ""
    resolved_mun_name = ""

    if metadata:
        p_meta = str(metadata.get("province_code") or "").strip()
        m_meta = str(metadata.get("city_mun_code") or "").strip()
        if p_meta:
            resolved_prov_code = p_meta.zfill(3)
        if m_meta:
            resolved_mun_code = m_meta.zfill(2)
        resolved_prov_name = str(metadata.get("province") or "").strip().upper()
        resolved_mun_name = str(metadata.get("city_mun") or "").strip().upper()

    if records and (not resolved_prov_name or not resolved_mun_name or not resolved_prov_code or not resolved_mun_code):
        f_rec = records[0]
        f_gc = str(f_rec.get("geocode") or "")
        if not resolved_prov_code:
            p_val = str(f_rec.get("province_code") or (f_gc[:3] if len(f_gc) >= 3 else "")).strip()
            if p_val:
                resolved_prov_code = p_val.zfill(3)
        if not resolved_mun_code:
            m_val = str(f_rec.get("city_mun_code") or (f_gc[3:5] if len(f_gc) >= 5 else "")).strip()
            if m_val:
                resolved_mun_code = m_val.zfill(2)
        if not resolved_prov_name or not resolved_mun_name:
            if f_rec.get("province"):
                resolved_prov_name = resolved_prov_name or str(f_rec.get("province")).strip().upper()
            if f_rec.get("city_mun"):
                resolved_mun_name = resolved_mun_name or str(f_rec.get("city_mun")).strip().upper()
            try:
                db_inst = POPCENDatabase()
                h_info = db_inst.get_citymun_hierarchy(f_gc[:5])
                resolved_prov_name = resolved_prov_name or str(h_info.get("province") or "PROVINCE").strip().upper()
                resolved_mun_name = resolved_mun_name or str(h_info.get("city_mun") or "MUNICIPALITY").strip().upper()
            except Exception:
                pass

    if not resolved_prov_code:
        resolved_prov_code = "000"
    if not resolved_mun_code:
        resolved_mun_code = "00"
    if not resolved_prov_name:
        resolved_prov_name = "PROVINCE"
    if not resolved_mun_name:
        resolved_mun_name = "MUNICIPALITY"

    # Group records by (prov_code, mun_code)
    muns_dict = collections.defaultdict(lambda: collections.defaultdict(list))
    for r in records:
        p_c = str(r.get("province_code") or "").strip()
        if p_c:
            p_c = p_c.zfill(3)
        elif len(str(r.get("geocode") or "")) >= 3:
            p_c = str(r.get("geocode"))[:3]
        else:
            p_c = resolved_prov_code

        m_c = str(r.get("city_mun_code") or "").strip()
        if m_c:
            m_c = m_c.zfill(2)
        elif len(str(r.get("geocode") or "")) >= 5:
            m_c = str(r.get("geocode"))[3:5]
        else:
            m_c = resolved_mun_code
        b_c = str(r.get("barangay_code") or "").strip().zfill(3)
        if not b_c or b_c == "000":
            gc = str(r.get("geocode") or "")
            if len(gc) >= 8:
                b_c = gc[5:8]
        muns_dict[(p_c, m_c)][b_c].append(r)

    current_row = 6

    # Calculate overall totals for Province row
    tot_eas = len(records)
    tot_hh = 0
    tot_bldg = 0
    for r in records:
        try:
            p_hh = r.get("household_count") or r.get("earf_household_count") or r.get("no_of_households") or r.get("popcen_households") or 0
            tot_hh += int(p_hh)
        except Exception:
            pass
        try:
            p_bldg = r.get("building_count") or r.get("earf_building_count") or r.get("number_of_buildings") or 0
            tot_bldg += int(p_bldg)
        except Exception:
            pass

    # 1. Province Header Row (Row 6)
    prov_gc = f"{resolved_prov_code}00000000000"
    if is_pcd:
        prov_row_vals = [
            prov_gc, prov_gc, resolved_prov_code, "00", "000", "000000", tot_eas,
            resolved_prov_name,
            "", "", "", ""
        ]
    else:
        prov_row_vals = [
            prov_gc, resolved_prov_code, "00", "000", "000000", tot_eas,
            resolved_prov_name, tot_hh, tot_bldg,
            "", "", "", "", "", "", ""
        ]
    for c_idx, val in enumerate(prov_row_vals, start=1):
        cell = ws1.cell(row=current_row, column=c_idx, value=val)
        cell.font = font_bold
        cell.fill = fill_neutral_gray if c_idx == 1 else fill_green_grp
        cell.border = thin_border
        if is_pcd:
            if c_idx in (1, 2, 3, 4, 5, 6):
                cell.alignment = center_align
                cell.number_format = "@"
            elif c_idx == 7:
                cell.alignment = right_align
                if isinstance(val, int):
                    cell.number_format = "#,##0"
            elif c_idx == 8:
                cell.alignment = left_align
        else:
            if c_idx in (1, 2, 3, 4, 5):
                cell.alignment = center_align
                cell.number_format = "@"
            elif c_idx == 6:
                cell.alignment = right_align
                if isinstance(val, int):
                    cell.number_format = "#,##0"
            elif c_idx == 7:
                cell.alignment = left_align
            elif c_idx in (8, 9):
                cell.alignment = right_align
                if isinstance(val, int):
                    cell.number_format = "#,##0"
    ws1.row_dimensions[current_row].height = 20
    current_row += 1

    # 2. Iterate Municipalities
    for (p_c, m_c), brgys_map in sorted(muns_dict.items()):
        # Municipality Header Row
        m_name_disp = resolved_mun_name
        mun_gc = f"{p_c}{m_c}000000000"
        if is_pcd:
            mun_row_vals = [
                mun_gc, mun_gc, p_c, m_c, "000", "000000", "",
                m_name_disp,
                "", "", "", ""
            ]
        else:
            mun_row_vals = [
                mun_gc, p_c, m_c, "000", "000000", "",
                m_name_disp, "", "",
                "", "", "", "", "", "", ""
            ]
        for c_idx, val in enumerate(mun_row_vals, start=1):
            cell = ws1.cell(row=current_row, column=c_idx, value=val)
            cell.font = font_bold
            cell.border = thin_border
            if is_pcd:
                if c_idx in (1, 2, 3, 4, 5, 6):
                    cell.alignment = center_align
                    cell.number_format = "@"
                elif c_idx == 8:
                    cell.alignment = left_align
            else:
                if c_idx in (1, 2, 3, 4, 5):
                    cell.alignment = center_align
                    cell.number_format = "@"
                elif c_idx == 7:
                    cell.alignment = left_align
        ws1.row_dimensions[current_row].height = 20
        current_row += 1

        # Iterate Barangays
        for b_code in sorted(brgys_map.keys()):
            b_recs = sorted(brgys_map[b_code], key=_extract_sort_geocode)
            b_name = str(b_recs[0].get("geographic_name") or b_recs[0].get("areaname") or b_recs[0].get("barangay") or "").strip().upper()
            if " - EA" in b_name:
                b_name = b_name.split(" - EA")[0].strip()

            # Barangay Header Row
            brgy_gc = f"{p_c}{m_c}{b_code}000000"
            if is_pcd:
                brgy_row_vals = [
                    brgy_gc, brgy_gc, p_c, m_c, b_code, "000000", "",
                    b_name,
                    "", "", "", ""
                ]
            else:
                brgy_row_vals = [
                    brgy_gc, p_c, m_c, b_code, "000000", "",
                    b_name, "", "",
                    "", "", "", "", "", "", ""
                ]
            for c_idx, val in enumerate(brgy_row_vals, start=1):
                cell = ws1.cell(row=current_row, column=c_idx, value=val)
                cell.font = font_bold
                cell.border = thin_border
                if is_pcd:
                    if c_idx in (1, 2, 3, 4, 5, 6):
                        cell.alignment = center_align
                        cell.number_format = "@"
                    elif c_idx == 8:
                        cell.alignment = left_align
                else:
                    if c_idx in (1, 2, 3, 4, 5):
                        cell.alignment = center_align
                        cell.number_format = "@"
                    elif c_idx == 7:
                        cell.alignment = left_align
            ws1.row_dimensions[current_row].height = 20
            current_row += 1

            # EA Data Rows
            for r in b_recs:
                ean_raw = str(r.get("ean") or "000000").strip()
                if ean_raw.isdigit() and len(ean_raw) < 6:
                    ean_raw = f"{int(ean_raw):03d}000" if len(ean_raw) <= 3 else f"{int(ean_raw):06d}"

                prelim_ea = str(r.get("new_enumeration_area_code") or r.get("new_ean") or "").strip()
                if prelim_ea.isdigit() and len(prelim_ea) < 6:
                    prelim_ea = f"{int(prelim_ea):03d}000" if len(prelim_ea) <= 3 else f"{int(prelim_ea):06d}"

                final_ea = str(r.get("recoded_ean") or "").strip()
                if final_ea.isdigit() and len(final_ea) < 6:
                    final_ea = f"{int(final_ea):03d}000" if len(final_ea) <= 3 else f"{int(final_ea):06d}"
                if not final_ea:
                    final_ea = prelim_ea or ean_raw

                # Exact ea_geocode matching the exported GPKG (bgy_gc + final_ea / gpkg_ean)
                bgy_gc = f"{p_c.zfill(3)}{m_c.zfill(2)}{b_code.zfill(3)}"
                gpkg_ean = final_ea or prelim_ea or ean_raw
                ea_gc = str(r.get("ea_geocode") or "").strip()
                if not ea_gc or len(ea_gc) != 14:
                    ea_gc = f"{bgy_gc}{gpkg_ean}"

                p_hh_val = r.get("no_of_households") or r.get("popcen_households") or ""
                p_bldg_val = r.get("building_count") or r.get("number_of_buildings") or ""

                e_hh_val = r.get("household_count") or r.get("earf_household_count") or p_hh_val or ""
                e_bldg_val = r.get("building_count") or r.get("earf_building_count") or p_bldg_val or ""

                ea_t = str(r.get("ea_type") or r.get("ea_lifecycle") or "RETAINED").strip().upper()
                if "MERG" in ea_t:
                    ea_t = "MERGED"
                elif "SPLIT" in ea_t or "DELIN" in ea_t or "RESET" in ea_t:
                    ea_t = "DELINEATED"
                elif "RETAIN" in ea_t:
                    ea_t = "RETAINED"

                src_y = str(r.get("source_year") or ("2024" if ea_t == "RETAINED" else "2026")).strip()
                rem_str = "" if is_pcd else str(r.get("remarks") or r.get("earf_remarks") or "").strip()

                is_merged = (ea_t == "MERGED")
                is_absorbed = (bool(r.get("is_absorbed_partner")) or (id(r) in absorbed_set)) and not r.get("from_exported_gpkg")

                if is_pcd:
                    if is_absorbed:
                        continue
                    effective_name_ean = final_ea or prelim_ea or ean_raw
                    pcd_col_f = ean_raw or prelim_ea
                    old_ea_gc = f"{p_c.zfill(3)}{m_c.zfill(2)}{b_code.zfill(3)}{pcd_col_f.zfill(6)}"
                    # PCD: 2024 EARF group follows Geocode Matching 2024 EARF (ean_raw); Col B concatenates Cols C, D, E, F.
                    ea_row_vals = [
                        ea_gc, old_ea_gc, p_c, m_c, b_code, pcd_col_f, 1,
                        f"EA {effective_name_ean}",
                        final_ea,
                        int(e_hh_val) if str(e_hh_val).isdigit() else e_hh_val,
                        int(e_bldg_val) if str(e_bldg_val).isdigit() else e_bldg_val,
                        ""
                    ]
                elif is_absorbed:
                    # Absorbed EA in Final EARF: columns J, K, L, and M have NO values
                    effective_name_ean = ean_raw or final_ea
                    ea_row_vals = [
                        ea_gc, p_c, m_c, b_code, ean_raw or final_ea, 1,
                        f"EA {effective_name_ean}",
                        int(p_hh_val) if str(p_hh_val).isdigit() else p_hh_val,
                        int(p_bldg_val) if str(p_bldg_val).isdigit() else p_bldg_val,
                        "", "", "", "",  # J (prelim_ea), K (final_ea), L (household_count), M (building_count) are empty
                        ea_t, src_y, rem_str
                    ]
                else:
                    effective_name_ean = ean_raw or final_ea
                    ea_row_vals = [
                        ea_gc, p_c, m_c, b_code, ean_raw or final_ea, 1,
                        f"EA {effective_name_ean}",
                        int(p_hh_val) if str(p_hh_val).isdigit() else p_hh_val,
                        int(p_bldg_val) if str(p_bldg_val).isdigit() else p_bldg_val,
                        prelim_ea, final_ea,
                        int(e_hh_val) if str(e_hh_val).isdigit() else e_hh_val,
                        int(e_bldg_val) if str(e_bldg_val).isdigit() else e_bldg_val,
                        ea_t, src_y, rem_str
                    ]

                for c_idx, val in enumerate(ea_row_vals, start=1):
                    cell = ws1.cell(row=current_row, column=c_idx, value=val)
                    cell.border = thin_border
                    if is_merged:
                        cell.fill = fill_peach_merged

                    if is_pcd:
                        if c_idx == 9:  # Final EA Code (from recoded_ean)
                            cell.font = font_final_ea
                            cell.alignment = center_align
                            cell.number_format = "@"
                        elif c_idx in (1, 2, 3, 4, 5, 6):  # Geocode, Old Geocode, Prov, Mun, Brgy, EA
                            cell.font = font_data
                            cell.alignment = center_align
                            cell.number_format = "@"
                        elif c_idx in (7, 10, 11):  # Number of EAs, Household Count, Building Count
                            cell.font = font_data
                            cell.alignment = right_align
                            if isinstance(val, int):
                                cell.number_format = "#,##0"
                        else:  # c_idx 8 (Name) and c_idx 12 (Remarks)
                            cell.font = font_data
                            cell.alignment = left_align
                    else:
                        if c_idx == 11:  # Final EA Code (from recoded_ean)
                            cell.font = font_final_ea if val else font_data
                            cell.alignment = center_align
                            cell.number_format = "@"
                        elif c_idx in (1, 2, 3, 4, 5, 10, 14, 15):
                            cell.font = font_data
                            cell.alignment = center_align
                            if c_idx in (1, 2, 3, 4, 5, 10):
                                cell.number_format = "@"
                        elif c_idx in (6, 8, 9, 12, 13):
                            cell.font = font_data
                            cell.alignment = right_align
                            if isinstance(val, int):
                                cell.number_format = "#,##0"
                        else:
                            cell.font = font_data
                            cell.alignment = left_align

                ws1.row_dimensions[current_row].height = 20
                current_row += 1

    # Format Column Widths for Sheet 1
    if is_pcd:
        col_w_map = {
            "A": 18, "B": 18, "C": 8, "D": 8, "E": 8,
            "F": 10, "G": 14, "H": 36, "I": 16, "J": 14,
            "K": 14, "L": 30
        }
    else:
        col_w_map = {
            "A": 18, "B": 8, "C": 8, "D": 8, "E": 10,
            "F": 14, "G": 36, "H": 14, "I": 14, "J": 16,
            "K": 16, "L": 14, "M": 14, "N": 14, "O": 12, "P": 30
        }
    for col_letter, width in col_w_map.items():
        ws1.column_dimensions[col_letter].width = width

    ws1.freeze_panes = "G6" 
    ws1.views.sheetView[0].showGridLines = True

    # ----------------------------------------------------
    # SHEET 2: Full 22-Column Reconciliation Log (Omitted for PCD)
    # ----------------------------------------------------
    if not is_pcd:
        ws2 = wb.create_sheet(title="Reconciliation Log")

        fill_popcen_s2 = PatternFill(start_color="FDE8E8", end_color="FDE8E8", fill_type="solid")
        fill_prelim_s2 = PatternFill(start_color="DEF7EC", end_color="DEF7EC", fill_type="solid")
        fill_final_s2 = PatternFill(start_color="E1EFFE", end_color="E1EFFE", fill_type="solid")
        fill_rec_cell_s2 = PatternFill(start_color="EFF6FF", end_color="EFF6FF", fill_type="solid")
        font_rec_s2 = Font(name="Calibri", size=10, bold=True, color="1E40AF")

        ws2.merge_cells("A1:O1")
        ws2["A1"] = "2024 POPCEN-CBMS Worksheet"
        ws2["A1"].font = font_group_header
        ws2["A1"].alignment = center_align

        ws2.merge_cells("P1:V1")
        ws2["P1"] = "2026 EARF Worksheet"
        ws2["P1"].font = font_group_header
        ws2["P1"].alignment = center_align

        for col in range(1, 16):
            c = ws2.cell(row=1, column=col)
            c.fill = fill_popcen_s2
            c.border = thin_border
        for col in range(16, 23):
            c = ws2.cell(row=1, column=col)
            c.fill = fill_prelim_s2 if col <= 21 else fill_final_s2
            c.border = thin_border

        headers_s2 = [
            "Geocode", "Geographic Name", "Geographic Level", "region_code", "province_code",
            "city_mun_code", "barangay_code", "ean", "No. of EAs", "Areaname",
            "Household Population", "No. of Households", "EA Subject for Delineation", "EA Subject for Merging", "Remarks",
            "New Enumeration Area Code", "Household Count", "Building Count", "EA Type", "Source Year", "Remarks",
            "Recoded Enumeration Area"
        ]

        for col_idx, h_text in enumerate(headers_s2, start=1):
            cell = ws2.cell(row=2, column=col_idx, value=h_text)
            cell.font = font_col_header
            cell.alignment = wrap_center_align
            cell.fill = fill_popcen_s2 if col_idx <= 15 else (fill_prelim_s2 if col_idx <= 21 else fill_final_s2)
            cell.border = thin_border

        field_keys_s2 = [
            "geocode", "geographic_name", "geographic_level", "region_code", "province_code",
            "city_mun_code", "barangay_code", "ean", "no_of_eas", "areaname",
            "household_population", "no_of_households", "ea_subject_for_delineation", "ea_subject_for_merging", "popcen_remarks",
            "new_enumeration_area_code", "household_count", "building_count", "ea_type", "source_year", "earf_remarks",
            "recoded_ean"
        ]

        for row_idx, r in enumerate(records, start=3):
            is_pop = r.get("in_popcen") in (1, "1", True) and bool(r.get("geographic_name"))
            for col_idx, k in enumerate(field_keys_s2, start=1):
                if not is_pop and k in (
                    "geographic_name", "geographic_level", "region_code", "province_code",
                    "city_mun_code", "barangay_code", "ean", "no_of_eas", "areaname",
                    "household_population", "no_of_households", "ea_subject_for_delineation",
                    "ea_subject_for_merging", "popcen_remarks"
                ):
                    val = ""
                else:
                    val = r.get(k, "")
                    if (val is None or val == "") and k == "new_enumeration_area_code":
                        val = r.get("new_ean", "")
                    elif (val is None or val == "") and k == "household_count":
                        val = r.get("earf_household_count") or r.get("earf_households", "")
                    elif (val is None or val == "") and k == "building_count":
                        val = r.get("earf_building_count", "")
                    elif (val is None or val == "") and k == "earf_remarks":
                        val = r.get("remarks", "")
                    elif (val is None or val == "") and k == "popcen_remarks" and is_pop:
                        val = r.get("remarks", "")
                    elif (val is None or val == "") and k == "no_of_households" and is_pop:
                        val = r.get("popcen_households", "")
                    elif (val is None or val == "") and k == "ea_subject_for_delineation" and is_pop:
                        val = r.get("popcen_delineation", "")
                    elif (val is None or val == "") and k == "ea_subject_for_merging" and is_pop:
                        val = r.get("popcen_merging", "")

                cell_val = str(val).strip() if val is not None else ""
                if cell_val.endswith(".0"):
                    cell_val = cell_val[:-2]

                cell = ws2.cell(row=row_idx, column=col_idx)
                cell.border = thin_border

                if k == "recoded_ean":
                    cell.value = cell_val
                    cell.font = font_rec_s2
                    cell.fill = fill_rec_cell_s2
                    cell.alignment = center_align
                elif k in ("geocode", "region_code", "province_code", "city_mun_code", "barangay_code", "ean", "new_enumeration_area_code", "source_year"):
                    cell.value = cell_val
                    cell.font = font_data
                    cell.alignment = center_align
                elif k in ("no_of_eas", "household_population", "no_of_households", "household_count", "building_count"):
                    if cell_val.isdigit():
                        cell.value = int(cell_val)
                        cell.number_format = "#,##0"
                    else:
                        cell.value = cell_val
                    cell.font = font_data
                    cell.alignment = right_align
                else:
                    cell.value = cell_val
                    cell.font = font_data
                    cell.alignment = left_align

            ws2.row_dimensions[row_idx].height = 20

        for col in ws2.columns:
            col_letter = get_column_letter(col[0].column)
            lengths = [len(str(cell.value or '')) for cell in col[1:]]
            max_len = max(lengths) if lengths else 10
            ws2.column_dimensions[col_letter].width = max(max_len + 3, 12)

        ws2.row_dimensions[1].height = 24
        ws2.row_dimensions[2].height = 28
        ws2.freeze_panes = "B3"
        ws2.views.sheetView[0].showGridLines = True

    # Make Sheet 1 the default active sheet
    wb.active = ws1
    wb.save(out_path)


def export_matched_to_mis_excel(
    records: List[Dict[str, Any]], 
    out_path: str,
    metadata: Optional[Dict[str, str]] = None
):
    """
    Exports matched records to the official PSA MIS Excel workbook (.xlsx)
    with the exact 18-column schema:
      fid, reg, prv, mun, bgy, ea, eaindicator, areaname, implementation,
      Remarks, survey_indicator, RSSO, PSO, bgy_geocode, ea_geocode,
      total_population, households, total_workload
    """
    import openpyxl
    from openpyxl.styles import Font, Alignment, Border, Side

    pure_records = [r for r in records if not is_summary_header_record(r)]
    records = pure_records
    if not records:
        return

    if any(not r.get("recoded_ean") for r in records):
        records = compute_recoded_enumeration_areas(records)

    reg_lookup = {}
    prov_lookup = {}
    mun_lookup = {}
    brgy_lookup = {}

    pop_path = get_default_db_path()
    if pop_path and os.path.exists(pop_path):
        try:
            with sqlite3.connect(pop_path) as conn:
                cur = conn.cursor()
                cur.execute("SELECT region_code, areaname, geographic_name FROM popcen_records WHERE geographic_level LIKE '%1 - Region%'")
                for r in cur.fetchall():
                    rc = str(r[0] or "").strip().zfill(2)
                    if rc:
                        reg_lookup[rc] = (str(r[1] or "").strip(), str(r[2] or "").strip())

                cur.execute("SELECT province_code, areaname, geographic_name, region_code FROM popcen_records WHERE geographic_level LIKE '%2 - Province%'")
                for r in cur.fetchall():
                    pc = str(r[0] or "").strip().zfill(3)
                    if pc:
                        prov_lookup[pc] = (str(r[1] or "").strip(), str(r[2] or "").strip(), str(r[3] or "").strip().zfill(2))

                cur.execute("SELECT province_code, city_mun_code, areaname, geographic_name FROM popcen_records WHERE geographic_level LIKE '%3 - City%'")
                for r in cur.fetchall():
                    pc = str(r[0] or "").strip().zfill(3)
                    mc = str(r[1] or "").strip().zfill(2)
                    if pc and mc:
                        mun_lookup[(pc, mc)] = (str(r[2] or "").strip(), str(r[3] or "").strip())

                cur.execute("SELECT province_code, city_mun_code, barangay_code, areaname, geographic_name FROM popcen_records WHERE geographic_level LIKE '%4 - Barangay%'")
                for r in cur.fetchall():
                    pc = str(r[0] or "").strip().zfill(3)
                    mc = str(r[1] or "").strip().zfill(2)
                    bc = str(r[2] or "").strip().zfill(3)
                    if pc and mc and bc:
                        brgy_lookup[(pc, mc, bc)] = (str(r[3] or "").strip(), str(r[4] or "").strip())
        except Exception:
            pass

    def _parse_count(val: Any) -> int:
        if val is None or val == "":
            return 0
        s = str(val).replace(",", "").strip()
        try:
            return int(round(float(s)))
        except Exception:
            return 0

    hierarchy = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(list)))
    prov_reg_map = {}

    for r in records:
        gc = str(r.get("geocode") or "").strip()
        p_c = str(r.get("province_code") or "").strip()
        if p_c:
            p_c = p_c.zfill(3)
        elif len(gc) >= 3:
            p_c = gc[:3].zfill(3)
        elif metadata and metadata.get("province_code"):
            p_c = str(metadata.get("province_code")).strip().zfill(3)
        else:
            p_c = "000"

        m_c = str(r.get("city_mun_code") or "").strip()
        if m_c:
            m_c = m_c.zfill(2)
        elif len(gc) >= 5:
            m_c = gc[3:5].zfill(2)
        elif metadata and metadata.get("city_mun_code"):
            m_c = str(metadata.get("city_mun_code")).strip().zfill(2)
        else:
            m_c = "00"

        b_c = str(r.get("barangay_code") or "").strip().zfill(3)
        if not b_c or b_c == "000":
            if len(gc) >= 8:
                b_c = gc[5:8].zfill(3)
            else:
                b_c = "001"

        r_c = str(r.get("region_code") or "").strip()
        if r_c:
            r_c = r_c.zfill(2)
        elif p_c in prov_lookup and prov_lookup[p_c][2]:
            r_c = prov_lookup[p_c][2]
        elif metadata and metadata.get("region_code"):
            r_c = str(metadata.get("region_code")).strip().zfill(2)
        else:
            r_c = "00"

        prov_reg_map[p_c] = r_c
        hierarchy[p_c][m_c][b_c].append(r)

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "MIS"

    font_header = Font(name="Calibri", size=11, bold=True, color="000000")
    font_data = Font(name="Calibri", size=11, color="000000")

    thin_border = Border(
        left=Side(style='thin', color='D9D9D9'),
        right=Side(style='thin', color='D9D9D9'),
        top=Side(style='thin', color='D9D9D9'),
        bottom=Side(style='thin', color='D9D9D9')
    )

    left_align = Alignment(horizontal="left", vertical="center")
    right_align = Alignment(horizontal="right", vertical="center")

    mis_headers = [
        "fid", "reg", "prv", "mun", "bgy", "ea", "eaindicator", "areaname",
        "implementation", "Remarks", "survey_indicator", "RSSO", "PSO",
        "bgy_geocode", "ea_geocode", "total_population", "households", "total_workload"
    ]

    for col_idx, h_text in enumerate(mis_headers, start=1):
        c = ws.cell(row=1, column=col_idx, value=h_text)
        c.font = font_header
        c.border = thin_border
        c.alignment = left_align

    ws.row_dimensions[1].height = 24

    current_fid = 1
    current_row = 2
    default_impl = "PSA-funded and facilitate 1st to 6th income class cities and municipalities"

    for p_c in sorted(hierarchy.keys()):
        r_c = prov_reg_map.get(p_c, "00")
        p_info = prov_lookup.get(p_c, ("", "", ""))
        r_info = reg_lookup.get(r_c, ("", ""))

        rsso = ""
        if metadata and metadata.get("region"):
            rsso = str(metadata.get("region")).strip()
        if not rsso:
            rsso = r_info[1] or r_info[0] or f"Region {r_c}"

        pso = ""
        if metadata and metadata.get("province"):
            pso = str(metadata.get("province")).strip()
        if not pso:
            pso = p_info[1] or p_info[0] or f"Province {p_c}"

        prov_areaname = (p_info[0] or pso).upper()

        prov_eas_count = 0
        prov_pop_total = 0
        prov_hh_total = 0
        prov_wl_total = 0

        for m_c, brgys_map in hierarchy[p_c].items():
            for b_c, b_recs in brgys_map.items():
                prov_eas_count += len(b_recs)
                for r in b_recs:
                    ea_pop = _parse_count(r.get("household_population"))
                    ea_hh = _parse_count(r.get("no_of_households") or r.get("popcen_households") or r.get("household_count"))
                    ea_wl = _parse_count(r.get("household_count") or r.get("earf_household_count") or r.get("estimated_number_of_households") or ea_hh)
                    prov_pop_total += ea_pop
                    prov_hh_total += ea_hh
                    prov_wl_total += ea_wl

        prov_bgy_gc = f"{p_c.zfill(3)}00000"
        prov_ea_gc = f"{prov_bgy_gc}000000"
        p_row_data = [
            (current_fid, right_align, "0"),
            (r_c, left_align, "@"),
            (p_c, left_align, "@"),
            ("00", left_align, "@"),
            ("000", left_align, "@"),
            ("000000", left_align, "@"),
            (prov_eas_count, right_align, "0"),
            (prov_areaname, left_align, None),
            ("", left_align, None),
            ("", left_align, None),
            (2, right_align, "0"),
            (rsso, left_align, None),
            (pso, left_align, None),
            (prov_bgy_gc, left_align, "@"),
            (prov_ea_gc, left_align, "@"),
            ("", right_align, None),
            ("", right_align, None),
            ("", right_align, None),
        ]
        for c_idx, (val, align, num_fmt) in enumerate(p_row_data, start=1):
            cell = ws.cell(row=current_row, column=c_idx, value=val)
            cell.font = font_data
            cell.border = thin_border
            cell.alignment = align
            if num_fmt:
                cell.number_format = num_fmt

        ws.row_dimensions[current_row].height = 20
        current_fid += 1
        current_row += 1

        for m_c in sorted(hierarchy[p_c].keys()):
            brgys_map = hierarchy[p_c][m_c]
            m_info = mun_lookup.get((p_c, m_c), ("", ""))
            mun_name = ""
            if metadata and metadata.get("city_mun"):
                mun_name = str(metadata.get("city_mun")).strip()
            if not mun_name:
                mun_name = m_info[0] or m_info[1] or f"MUNICIPALITY {m_c}"
            mun_areaname = mun_name.upper()

            mun_bgy_gc = f"{p_c.zfill(3)}{m_c.zfill(2)}000"
            mun_ea_gc = f"{mun_bgy_gc}000000"
            m_row_data = [
                (current_fid, right_align, "0"),
                (r_c, left_align, "@"),
                (p_c, left_align, "@"),
                (m_c, left_align, "@"),
                ("000", left_align, "@"),
                ("000000", left_align, "@"),
                ("", right_align, None),
                (mun_areaname, left_align, None),
                ("", left_align, None),
                ("", left_align, None),
                (2, right_align, "0"),
                (rsso, left_align, None),
                (pso, left_align, None),
                (mun_bgy_gc, left_align, "@"),
                (mun_ea_gc, left_align, "@"),
                ("", right_align, None),
                ("", right_align, None),
                ("", right_align, None),
            ]
            for c_idx, (val, align, num_fmt) in enumerate(m_row_data, start=1):
                cell = ws.cell(row=current_row, column=c_idx, value=val)
                cell.font = font_data
                cell.border = thin_border
                cell.alignment = align
                if num_fmt:
                    cell.number_format = num_fmt

            ws.row_dimensions[current_row].height = 20
            current_fid += 1
            current_row += 1

            for b_code in sorted(brgys_map.keys()):
                b_recs = brgys_map[b_code]
                b_info = brgy_lookup.get((p_c, m_c, b_code), ("", ""))
                b_name_raw = b_info[0] or b_info[1] or b_recs[0].get("geographic_name") or b_recs[0].get("barangay") or b_recs[0].get("areaname") or f"BARANGAY {b_code}"
                if " - EA" in b_name_raw:
                    b_name_raw = b_name_raw.split(" - EA")[0].strip()
                brgy_areaname = b_name_raw.upper()

                brgy_bgy_gc = f"{p_c.zfill(3)}{m_c.zfill(2)}{b_code.zfill(3)}"
                brgy_ea_gc = f"{brgy_bgy_gc}000000"
                b_row_data = [
                    (current_fid, right_align, "0"),
                    (r_c, left_align, "@"),
                    (p_c, left_align, "@"),
                    (m_c, left_align, "@"),
                    (b_code.zfill(3), left_align, "@"),
                    ("000000", left_align, "@"),
                    ("", right_align, None),
                    (brgy_areaname, left_align, None),
                    ("", left_align, None),
                    ("", left_align, None),
                    (2, right_align, "0"),
                    (rsso, left_align, None),
                    (pso, left_align, None),
                    (brgy_bgy_gc, left_align, "@"),
                    (brgy_ea_gc, left_align, "@"),
                    ("", right_align, None),
                    ("", right_align, None),
                    ("", right_align, None),
                ]
                for c_idx, (val, align, num_fmt) in enumerate(b_row_data, start=1):
                    cell = ws.cell(row=current_row, column=c_idx, value=val)
                    cell.font = font_data
                    cell.border = thin_border
                    cell.alignment = align
                    if num_fmt:
                        cell.number_format = num_fmt

                ws.row_dimensions[current_row].height = 20
                current_fid += 1
                current_row += 1

                for r in b_recs:
                    # Sync exact ean, bgy_geocode, and ea_geocode with output GPKG
                    bgy_gc = str(r.get("bgy_geocode") or "").strip()
                    if not bgy_gc or len(bgy_gc) != 8:
                        bgy_gc = f"{p_c.zfill(3)}{m_c.zfill(2)}{b_code.zfill(3)}"

                    recoded_ean = to_whole_number_str(r.get("recoded_ean") or "").strip()
                    if recoded_ean.isdigit() and len(recoded_ean) < 6:
                        recoded_ean = f"{int(recoded_ean):03d}000" if len(recoded_ean) <= 3 else f"{int(recoded_ean):06d}"

                    fallback_ean = to_whole_number_str(r.get("new_enumeration_area_code") or r.get("new_ean") or r.get("ean") or "000000").strip()
                    if fallback_ean.isdigit() and len(fallback_ean) < 6:
                        fallback_ean = f"{int(fallback_ean):03d}000" if len(fallback_ean) <= 3 else f"{int(fallback_ean):06d}"

                    gpkg_ean = recoded_ean or fallback_ean

                    ea_gc = str(r.get("ea_geocode") or "").strip()
                    if not ea_gc or len(ea_gc) != 14:
                        ea_gc = f"{bgy_gc}{gpkg_ean}" if (bgy_gc and gpkg_ean) else str(r.get("geocode") or "")

                    ea_areaname = f"{brgy_areaname} - EA {gpkg_ean}"
                    ea_remarks = str(r.get("remarks") or r.get("earf_remarks") or r.get("popcen_remarks") or "").strip()

                    ea_row_data = [
                        (current_fid, right_align, "0"),
                        (r_c, left_align, "@"),
                        (p_c, left_align, "@"),
                        (m_c, left_align, "@"),
                        (b_code.zfill(3), left_align, "@"),
                        (gpkg_ean, left_align, "@"),
                        (1, right_align, "0"),
                        (ea_areaname, left_align, None),
                        ("", left_align, None),
                        ("", left_align, None),
                        (2, right_align, "0"),
                        (rsso, left_align, None),
                        (pso, left_align, None),
                        (bgy_gc, left_align, "@"),
                        (ea_gc, left_align, "@"),
                        ("", right_align, None),
                        ("", right_align, None),
                        ("", right_align, None),
                    ]
                    for c_idx, (val, align, num_fmt) in enumerate(ea_row_data, start=1):
                        cell = ws.cell(row=current_row, column=c_idx, value=val)
                        cell.font = font_data
                        cell.border = thin_border
                        cell.alignment = align
                        if num_fmt:
                            cell.number_format = num_fmt

                    ws.row_dimensions[current_row].height = 20
                    current_fid += 1
                    current_row += 1

    col_w_map = {
        "A": 8, "B": 8, "C": 8, "D": 8, "E": 8, "F": 10,
        "G": 14, "H": 36, "I": 55, "J": 28, "K": 18, "L": 45,
        "M": 20, "N": 16, "O": 20, "P": 18, "Q": 14, "R": 16
    }
    for col_letter, width in col_w_map.items():
        ws.column_dimensions[col_letter].width = width

    ws.freeze_panes = "A2"
    ws.views.sheetView[0].showGridLines = True
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    wb.save(out_path)


def export_output_summary_to_excel(
    records: List[Dict[str, Any]],
    out_path: str,
    metadata: Optional[Dict[str, Any]] = None,
):
    """
    Generates the official Output Summary Table workbook (.xlsx) with:
      - Sheet 1: 'Output Summary'
        Hierarchical rollups by Barangay and Municipality comparing 2024 Base EAs vs.
        2026 Final EAs, breakdowns by classification (Retained, Split, Merged, Delineated),
        Household / Building workloads, and total flagged validation discrepancies.
      - Sheet 2: 'Validation Flags & Exceptions'
        Complete itemized audit register of all flagged records across the 5 rules
        (FLAG-01 to FLAG-05) with details and recommended corrective actions.
    """
    import openpyxl
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter

    pure_records = [r for r in records if not is_summary_header_record(r)]
    if not pure_records:
        pure_records = records

    # Ensure recoded_ean and validation flags are computed
    if any(not r.get("recoded_ean") for r in pure_records):
        pure_records = compute_recoded_enumeration_areas(pure_records)
    if any(r.get("validation_flags") is None for r in pure_records):
        pure_records = audit_matched_flags(pure_records)

    wb = openpyxl.Workbook()

    # Styling Palette
    fill_title = PatternFill(start_color="1E3A8A", end_color="1E3A8A", fill_type="solid")
    fill_admin_grp = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    fill_ea_grp = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
    fill_workload_grp = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    fill_flags_grp = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    fill_mun_total = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
    fill_flag_cell = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")

    font_title = Font(name="Calibri", size=13, bold=True, color="FFFFFF")
    font_sub = Font(name="Calibri", size=10, bold=False, color="475569")
    font_grp = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_hdr = Font(name="Calibri", size=9, bold=True, color="000000")
    font_bold = Font(name="Calibri", size=10, bold=True, color="000000")
    font_data = Font(name="Calibri", size=10, color="000000")
    font_flag_bold = Font(name="Calibri", size=10, bold=True, color="991B1B")

    thin_border = Border(
        left=Side(style='thin', color='D9D9D9'),
        right=Side(style='thin', color='D9D9D9'),
        top=Side(style='thin', color='D9D9D9'),
        bottom=Side(style='thin', color='D9D9D9')
    )
    total_border = Border(
        left=Side(style='thin', color='94A3B8'),
        right=Side(style='thin', color='94A3B8'),
        top=Side(style='thin', color='000000'),
        bottom=Side(style='double', color='000000')
    )

    center_align = Alignment(horizontal="center", vertical="center")
    wrap_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left_align = Alignment(horizontal="left", vertical="center")
    right_align = Alignment(horizontal="right", vertical="center")

    # ----------------------------------------------------
    # SHEET 1: Output Summary Table
    # ----------------------------------------------------
    ws1 = wb.active
    ws1.title = "Output Summary"

    # Hierarchy Metadata Resolution
    resolved_prov_code = ""
    resolved_mun_code = ""
    resolved_prov_name = ""
    resolved_mun_name = ""
    if metadata and isinstance(metadata, dict):
        resolved_prov_code = str(metadata.get("province_code") or "").strip().zfill(3)
        resolved_mun_code = str(metadata.get("city_mun_code") or "").strip().zfill(2)
        resolved_prov_name = str(metadata.get("province") or "").strip().upper()
        resolved_mun_name = str(metadata.get("city_mun") or "").strip().upper()

    if pure_records and (not resolved_prov_name or not resolved_mun_name):
        f_gc = str(pure_records[0].get("geocode") or "")
        if not resolved_prov_code and len(f_gc) >= 3:
            resolved_prov_code = f_gc[:3]
        if not resolved_mun_code and len(f_gc) >= 5:
            resolved_mun_code = f_gc[3:5]
        if not resolved_prov_name or not resolved_mun_name:
            if f_rec.get("province"):
                resolved_prov_name = resolved_prov_name or str(f_rec.get("province")).strip().upper()
            if f_rec.get("city_mun"):
                resolved_mun_name = resolved_mun_name or str(f_rec.get("city_mun")).strip().upper()
            try:
                db_inst = POPCENDatabase()
                h_info = db_inst.get_citymun_hierarchy(f_gc[:5])
                resolved_prov_name = resolved_prov_name or str(h_info.get("province") or "PROVINCE").strip().upper()
                resolved_mun_name = resolved_mun_name or str(h_info.get("city_mun") or "MUNICIPALITY").strip().upper()
            except Exception:
                pass

    if not resolved_prov_name:
        resolved_prov_name = "PROVINCE"
    if not resolved_mun_name:
        resolved_mun_name = "MUNICIPALITY"

    # Row 1: Title Banner
    ws1.merge_cells("A1:T1")
    ws1["A1"] = "2026 CENSUS CARTOGRAPHY & DELINEATION — MUNICIPAL OUTPUT SUMMARY TABLE"
    ws1["A1"].font = font_title
    ws1["A1"].fill = fill_title
    ws1["A1"].alignment = center_align
    ws1.row_dimensions[1].height = 26

    # Row 2: Subtitle Metadata
    ws1.merge_cells("A2:T2")
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    ws1["A2"] = f"Province: {resolved_prov_name} ({resolved_prov_code}) | Municipality: {resolved_mun_name} ({resolved_mun_code}) | Generated: {now_str}"
    ws1["A2"].font = font_sub
    ws1["A2"].alignment = left_align
    ws1.row_dimensions[2].height = 18

    # Row 3: Group Headers
    ws1.merge_cells("A3:C3")
    ws1["A3"] = "Administrative Hierarchy"
    ws1["A3"].font = font_grp
    ws1["A3"].alignment = center_align
    for c in range(1, 4):
        ws1.cell(3, c).fill = fill_admin_grp
        ws1.cell(3, c).border = thin_border

    ws1.merge_cells("D3:I3")
    ws1["D3"] = "Enumeration Area Counts & Classifications"
    ws1["D3"].font = font_grp
    ws1["D3"].alignment = center_align
    for c in range(4, 10):
        ws1.cell(3, c).fill = fill_ea_grp
        ws1.cell(3, c).border = thin_border

    ws1.merge_cells("J3:N3")
    ws1["J3"] = "Demographic & Structural Workload"
    ws1["J3"].font = font_grp
    ws1["J3"].alignment = center_align
    for c in range(10, 15):
        ws1.cell(3, c).fill = fill_workload_grp
        ws1.cell(3, c).border = thin_border

    ws1.merge_cells("O3:T3")
    ws1["O3"] = "Validation Flags & Quality Audit"
    ws1["O3"].font = font_grp
    ws1["O3"].alignment = center_align
    for c in range(15, 21):
        ws1.cell(3, c).fill = fill_flags_grp
        ws1.cell(3, c).border = thin_border
    ws1.row_dimensions[3].height = 22

    # Row 4: Column Headers
    headers_s1 = [
        ("PSGC Code", center_align, fill_admin_grp),
        ("Brgy Code", center_align, fill_admin_grp),
        ("Barangay Name", left_align, fill_admin_grp),
        ("2024 Base EAs", wrap_center, fill_ea_grp),
        ("Retained EAs", wrap_center, fill_ea_grp),
        ("Split EAs", wrap_center, fill_ea_grp),
        ("Merged EAs", wrap_center, fill_ea_grp),
        ("Delineated EAs", wrap_center, fill_ea_grp),
        ("2026 Final EAs", wrap_center, fill_ea_grp),
        ("2024 Households", wrap_center, fill_workload_grp),
        ("2026 Households", wrap_center, fill_workload_grp),
        ("Household Diff", wrap_center, fill_workload_grp),
        ("2024 Buildings", wrap_center, fill_workload_grp),
        ("2026 Buildings", wrap_center, fill_workload_grp),
        ("Duplicate New EA (FLAG-01)", wrap_center, fill_flags_grp),
        ("Unprocessed Delin/Merg (FLAG-02)", wrap_center, fill_flags_grp),
        ("SY Mismatch (FLAG-03)", wrap_center, fill_flags_grp),
        ("Null EA Count (FLAG-04)", wrap_center, fill_flags_grp),
        ("Duplicate Geocode (FLAG-05)", wrap_center, fill_flags_grp),
        ("Total Flags", wrap_center, fill_flags_grp),
    ]

    for col_idx, (name, align, fill_bg) in enumerate(headers_s1, start=1):
        cell = ws1.cell(row=4, column=col_idx, value=name)
        cell.font = font_hdr
        cell.alignment = align
        cell.fill = fill_bg
        cell.border = thin_border
    ws1.row_dimensions[4].height = 34

    # Group Records by Barangay
    brgys_map = collections.defaultdict(list)
    for r in pure_records:
        gc = str(r.get("geocode") or "")
        b_code = str(r.get("barangay_code") or "").strip().zfill(3)
        if not b_code or b_code == "000":
            if len(gc) >= 8:
                b_code = gc[5:8]
            else:
                b_code = "001"
        brgys_map[b_code].append(r)

    # Compute Statistics per Barangay
    brgy_stats = []
    tot_base_eas = 0
    tot_retained = 0
    tot_split = 0
    tot_merged = 0
    tot_delin = 0
    tot_final_eas = 0
    tot_hh_2024 = 0
    tot_hh_2026 = 0
    tot_bldg_2024 = 0
    tot_bldg_2026 = 0
    tot_f1 = 0
    tot_f2 = 0
    tot_f3 = 0
    tot_f4 = 0
    tot_f5 = 0
    tot_flags = 0

    flagged_records_for_s2 = []

    for b_code in sorted(brgys_map.keys()):
        b_recs = brgys_map[b_code]
        first_r = b_recs[0]
        b_name = str(first_r.get("geographic_name") or first_r.get("areaname") or f"Barangay {b_code}").strip().upper()
        if " - EA" in b_name:
            b_name = b_name.split(" - EA")[0].strip()

        psgc_brgy = f"{resolved_prov_code}{resolved_mun_code}{b_code}000000"

        b_base_eas = 0
        b_retained = 0
        b_split = 0
        b_merged = 0
        b_delin = 0
        b_final_eas = 0
        b_hh_2024 = 0
        b_hh_2026 = 0
        b_bldg_2024 = 0
        b_bldg_2026 = 0
        b_f1 = 0
        b_f2 = 0
        b_f3 = 0
        b_f4 = 0
        b_f5 = 0
        b_flags = 0

        for r in b_recs:
            ea_t = str(r.get("ea_type") or r.get("ea_lifecycle") or "").strip().upper()
            ea_life = str(r.get("ea_lifecycle") or "").strip().upper()
            in_pop = r.get("in_popcen") in (1, "1", True)
            if in_pop:
                b_base_eas += 1

            if "RETAIN" in ea_t or (not ea_t and "RETAIN" in ea_life):
                b_retained += 1
                b_final_eas += 1
            elif "MERG" in ea_t or "MERG" in ea_life:
                b_merged += 1
            elif "DELIN" in ea_t or "SPLIT" in ea_t or "RESET" in ea_t or "DELIN" in ea_life or "SPLIT" in ea_life or "RESET" in ea_life:
                b_delin += 1
                b_final_eas += 1
            else:
                b_retained += 1
                b_final_eas += 1

            # Workload
            try:
                p_hh = r.get("no_of_households") or r.get("popcen_households") or 0
                b_hh_2024 += int(p_hh)
            except Exception:
                pass
            try:
                e_hh = r.get("household_count") or r.get("earf_household_count") or r.get("hhcount") or 0
                b_hh_2026 += int(e_hh)
            except Exception:
                pass
            try:
                p_bldg = r.get("number_of_buildings") or r.get("building_count") or 0
                b_bldg_2024 += int(p_bldg)
            except Exception:
                pass
            try:
                e_bldg = r.get("building_count") or r.get("earf_building_count") or r.get("bldgcount") or 0
                b_bldg_2026 += int(e_bldg)
            except Exception:
                pass

            # Flags
            v_flags = str(r.get("validation_flags") or "").strip()
            if v_flags:
                b_flags += 1
                flagged_records_for_s2.append((r, b_name, b_code))
                if "FLAG-01" in v_flags:
                    b_f1 += 1
                if "FLAG-02" in v_flags:
                    b_f2 += 1
                if "FLAG-03" in v_flags:
                    b_f3 += 1
                if "FLAG-04" in v_flags:
                    b_f4 += 1
                if "FLAG-05" in v_flags:
                    b_f5 += 1

        b_hh_diff = b_hh_2026 - b_hh_2024
        brgy_stats.append({
            "psgc": psgc_brgy,
            "b_code": b_code,
            "b_name": b_name,
            "base_eas": b_base_eas or len(b_recs),
            "retained": b_retained,
            "split": b_split,
            "merged": b_merged,
            "delin": b_delin,
            "final_eas": b_final_eas or len(b_recs),
            "hh_2024": b_hh_2024,
            "hh_2026": b_hh_2026,
            "hh_diff": b_hh_diff,
            "bldg_2024": b_bldg_2024,
            "bldg_2026": b_bldg_2026,
            "f1": b_f1,
            "f2": b_f2,
            "f3": b_f3,
            "f4": b_f4,
            "f5": b_f5,
            "flags": b_flags,
        })

        tot_base_eas += (b_base_eas or len(b_recs))
        tot_retained += b_retained
        tot_split += b_split
        tot_merged += b_merged
        tot_delin += b_delin
        tot_final_eas += (b_final_eas or len(b_recs))
        tot_hh_2024 += b_hh_2024
        tot_hh_2026 += b_hh_2026
        tot_bldg_2024 += b_bldg_2024
        tot_bldg_2026 += b_bldg_2026
        tot_f1 += b_f1
        tot_f2 += b_f2
        tot_f3 += b_f3
        tot_f4 += b_f4
        tot_f5 += b_f5
        tot_flags += b_flags

    # Row 5: Municipality Summary Total Row
    mun_psgc = f"{resolved_prov_code}{resolved_mun_code}000000000"
    tot_diff = tot_hh_2026 - tot_hh_2024
    row_5_vals = [
        (mun_psgc, center_align, "@"),
        ("000", center_align, "@"),
        (f"MUNICIPAL TOTAL: {resolved_mun_name}", left_align, None),
        (tot_base_eas, right_align, "#,##0"),
        (tot_retained, right_align, "#,##0"),
        (tot_split, right_align, "#,##0"),
        (tot_merged, right_align, "#,##0"),
        (tot_delin, right_align, "#,##0"),
        (tot_final_eas, right_align, "#,##0"),
        (tot_hh_2024, right_align, "#,##0"),
        (tot_hh_2026, right_align, "#,##0"),
        (tot_diff, right_align, "#,##0"),
        (tot_bldg_2024, right_align, "#,##0"),
        (tot_bldg_2026, right_align, "#,##0"),
        (tot_f1, right_align, "#,##0"),
        (tot_f2, right_align, "#,##0"),
        (tot_f3, right_align, "#,##0"),
        (tot_f4, right_align, "#,##0"),
        (tot_f5, right_align, "#,##0"),
        (tot_flags, right_align, "#,##0"),
    ]

    for col_idx, (val, align, num_fmt) in enumerate(row_5_vals, start=1):
        cell = ws1.cell(row=5, column=col_idx, value=val)
        cell.font = font_bold
        cell.fill = fill_mun_total
        cell.border = total_border
        cell.alignment = align
        if num_fmt:
            cell.number_format = num_fmt
    ws1.row_dimensions[5].height = 24

    # Rows 6+: Barangay Data Rows
    current_row = 6
    for st in brgy_stats:
        b_vals = [
            (st["psgc"], center_align, "@"),
            (st["b_code"], center_align, "@"),
            (st["b_name"], left_align, None),
            (st["base_eas"], right_align, "#,##0"),
            (st["retained"], right_align, "#,##0"),
            (st["split"], right_align, "#,##0"),
            (st["merged"], right_align, "#,##0"),
            (st["delin"], right_align, "#,##0"),
            (st["final_eas"], right_align, "#,##0"),
            (st["hh_2024"], right_align, "#,##0"),
            (st["hh_2026"], right_align, "#,##0"),
            (st["hh_diff"], right_align, "#,##0"),
            (st["bldg_2024"], right_align, "#,##0"),
            (st["bldg_2026"], right_align, "#,##0"),
            (st["f1"], right_align, "#,##0"),
            (st["f2"], right_align, "#,##0"),
            (st["f3"], right_align, "#,##0"),
            (st["f4"], right_align, "#,##0"),
            (st["f5"], right_align, "#,##0"),
            (st["flags"], right_align, "#,##0"),
        ]
        has_brgy_flags = st["flags"] > 0
        for col_idx, (val, align, num_fmt) in enumerate(b_vals, start=1):
            cell = ws1.cell(row=current_row, column=col_idx, value=val)
            cell.font = font_data
            cell.border = thin_border
            cell.alignment = align
            if num_fmt:
                cell.number_format = num_fmt
            if col_idx in (15, 16, 17, 18, 19, 20) and isinstance(val, int) and val > 0:
                cell.fill = fill_flag_cell
                cell.font = font_flag_bold
        ws1.row_dimensions[current_row].height = 20
        current_row += 1

    # Sheet 1 Column Widths
    col_w_s1 = {
        "A": 16, "B": 10, "C": 28, "D": 13, "E": 13, "F": 11,
        "G": 11, "H": 13, "I": 13, "J": 14, "K": 14, "L": 14,
        "M": 14, "N": 14, "O": 16, "P": 18, "Q": 16, "R": 14,
        "S": 16, "T": 14
    }
    for col_letter, width in col_w_s1.items():
        ws1.column_dimensions[col_letter].width = width
    ws1.freeze_panes = "D6"
    ws1.views.sheetView[0].showGridLines = True

    # ----------------------------------------------------
    # SHEET 2: Validation Flags & Exceptions Log
    # ----------------------------------------------------
    ws2 = wb.create_sheet(title="Validation Flags & Exceptions")

    # Title Banner
    ws2.merge_cells("A1:M1")
    ws2["A1"] = f"VALIDATION FLAGS & EXCEPTIONS AUDIT REGISTER — {resolved_mun_name} ({len(flagged_records_for_s2):,} Flags Detected)"
    ws2["A1"].font = font_title
    ws2["A1"].fill = fill_title
    ws2["A1"].alignment = center_align
    ws2.row_dimensions[1].height = 26

    # Column Headers
    headers_s2 = [
        ("#", center_align),
        ("Geocode", center_align),
        ("Brgy Code", center_align),
        ("Barangay Name", left_align),
        ("EA Name", left_align),
        ("GPKG EA Type", center_align),
        ("Source Year", center_align),
        ("New EA Code", center_align),
        ("EA Count", right_align),
        ("Flag Codes", center_align),
        ("Flag Details & Notes", left_align),
        ("Remarks", left_align),
        ("Recommended Action", left_align),
    ]

    for col_idx, (name, align) in enumerate(headers_s2, start=1):
        cell = ws2.cell(row=2, column=col_idx, value=name)
        cell.font = font_hdr
        cell.alignment = align
        cell.fill = fill_flags_grp
        cell.border = thin_border
    ws2.row_dimensions[2].height = 28

    if not flagged_records_for_s2:
        ws2.merge_cells("A3:M3")
        cell = ws2.cell(row=3, column=1, value="Clean Quality Audit: Zero validation flags or discrepancies detected. 100% of records conform to PSA standards.")
        cell.font = font_bold
        cell.alignment = center_align
        ws2.row_dimensions[3].height = 24
    else:
        s2_row = 3
        for idx, (r, b_name, b_code) in enumerate(flagged_records_for_s2, start=1):
            gc = str(r.get("geocode") or "")
            ean = str(r.get("ean") or "").strip()
            ea_name = str(r.get("name") or (f"EA {ean}" if ean else "")).strip()
            ea_t = str(r.get("ea_type") or r.get("ea_lifecycle") or "").strip().upper()
            sy = str(r.get("source_year") or r.get("sy") or "").strip().replace(".0", "")
            nean = str(r.get("new_enumeration_area_code") or r.get("new_ean") or "").strip().replace(".0", "")
            eacnt = str(r.get("no_of_eas") or r.get("eacount") or "").strip().replace(".0", "")
            flags_str = str(r.get("validation_flags") or "").strip()
            notes_str = str(r.get("flag_notes") or "").strip()
            rem = str(r.get("remarks") or r.get("earf_remarks") or r.get("popcen_remarks") or "").strip()

            actions = []
            if "FLAG-01" in flags_str:
                actions.append("Renumber conflicting new EA codes in Preliminary EARF to ensure uniqueness.")
            if "FLAG-02" in flags_str:
                actions.append("Provide formal justification in Remarks explaining why the candidate EA was retained.")
            if "FLAG-03" in flags_str:
                actions.append("Correct Source Year: Set SY to 2024 for Retained EAs, or 2026 for Split/Merged/Delineated EAs.")
            if "FLAG-04" in flags_str:
                actions.append("Populate EA Count (must be non-zero integer >= 1).")
            if "FLAG-05" in flags_str:
                actions.append("Deduplicate geocode features or adjust 6-digit EAN suffix.")
            rec_action = "; ".join(actions) if actions else "Review record attributes."

            row_data = [
                (idx, center_align, None),
                (gc, center_align, "@"),
                (b_code, center_align, "@"),
                (b_name, left_align, None),
                (ea_name, left_align, None),
                (ea_t, center_align, None),
                (sy, center_align, "@"),
                (nean, center_align, "@"),
                (int(eacnt) if eacnt.isdigit() else eacnt, right_align, "#,##0" if eacnt.isdigit() else None),
                (flags_str, center_align, None),
                (notes_str, left_align, None),
                (rem, left_align, None),
                (rec_action, left_align, None),
            ]

            for col_idx, (val, align, num_fmt) in enumerate(row_data, start=1):
                cell = ws2.cell(row=s2_row, column=col_idx, value=val)
                cell.font = font_data
                cell.border = thin_border
                cell.alignment = align
                if num_fmt:
                    cell.number_format = num_fmt
                if col_idx == 10:
                    cell.fill = fill_flag_cell
                    cell.font = font_flag_bold
            ws2.row_dimensions[s2_row].height = 20
            s2_row += 1

    col_w_s2 = {
        "A": 6, "B": 18, "C": 10, "D": 24, "E": 14, "F": 14,
        "G": 12, "H": 14, "I": 10, "J": 16, "K": 40, "L": 26, "M": 45
    }
    for col_letter, width in col_w_s2.items():
        ws2.column_dimensions[col_letter].width = width
    ws2.freeze_panes = "C3"
    ws2.views.sheetView[0].showGridLines = True

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    wb.save(out_path)

    return {
        "status": "success",
        "output_path": out_path,
        "total_rows": len(records),
        "total_flagged": len(flagged_records_for_s2),
        "total_barangays": len(brgys_map),
    }



class POPCENDatabase:
    """
    Manages dedicated SQLite databases for:
      - 2024 POPCEN records & master match results (popcen_database.db)
      - Preliminary EARF consolidated records (earf_database.db)
      - EA GeoPackage consolidated records (gpkg_database.db)
    """

    def __init__(
        self,
        db_path: Optional[str] = None,
        popcen_db_path: Optional[str] = None,
        earf_db_path: Optional[str] = None,
        gpkg_db_path: Optional[str] = None,
    ):
        base_popcen = db_path or popcen_db_path
        self.popcen_db_path = base_popcen or get_default_db_path()
        self.db_path = self.popcen_db_path  # legacy alias
        self.earf_db_path = earf_db_path or get_default_earf_db_path()
        self.gpkg_db_path = gpkg_db_path or get_default_gpkg_db_path()
        self.init_db()

    @staticmethod
    def _configure_fast_pragmas(conn: sqlite3.Connection):
        """Applies high-performance SQLite PRAGMAs (WAL mode, cache size, temp_store memory)."""
        try:
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode = WAL;")
            cur.execute("PRAGMA synchronous = NORMAL;")
            cur.execute("PRAGMA cache_size = -64000;")
            cur.execute("PRAGMA temp_store = MEMORY;")
            cur.execute("PRAGMA mmap_size = 268435456;")
        except Exception:
            pass

    def _get_connection(self) -> sqlite3.Connection:
        """Returns connection to 2024 POPCEN & master match database (popcen_database.db)."""
        conn = sqlite3.connect(self.popcen_db_path)
        conn.row_factory = sqlite3.Row
        self._configure_fast_pragmas(conn)
        return conn

    def _get_earf_connection(self) -> sqlite3.Connection:
        """Returns connection to Preliminary EARF database (earf_database.db)."""
        conn = sqlite3.connect(self.earf_db_path)
        conn.row_factory = sqlite3.Row
        self._configure_fast_pragmas(conn)
        return conn

    def _get_gpkg_connection(self) -> sqlite3.Connection:
        """Returns connection to EA GeoPackage database (gpkg_database.db)."""
        conn = sqlite3.connect(self.gpkg_db_path)
        conn.row_factory = sqlite3.Row
        self._configure_fast_pragmas(conn)
        return conn

    def init_db(self):
        """Initializes tables and indexes across all dedicated databases."""
        self.init_popcen_db()
        self.init_earf_db()
        self.init_gpkg_db()
        self._migrate_legacy_tables_if_needed()

    def init_popcen_db(self):
        """Initializes popcen_records and matched_records in popcen_database.db."""
        with self._get_connection() as conn:
            cur = conn.cursor()

            # 1. POPCEN Table
            cur.execute("""
            CREATE TABLE IF NOT EXISTS popcen_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                geocode TEXT,
                geographic_name TEXT,
                geographic_level TEXT,
                region_code TEXT,
                province_code TEXT,
                city_mun_code TEXT,
                barangay_code TEXT,
                ean TEXT,
                no_of_eas TEXT,
                areaname TEXT,
                household_population TEXT,
                no_of_households TEXT,
                ea_subject_for_delineation TEXT,
                ea_subject_for_merging TEXT,
                ea_with_gap_overlap TEXT,
                estimated_number_of_households TEXT,
                remarks TEXT,
                match_status TEXT DEFAULT 'Pending Match',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """)

            cur.execute("CREATE INDEX IF NOT EXISTS idx_popcen_gc ON popcen_records(geocode);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_popcen_lvl ON popcen_records(geographic_level);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_popcen_prov ON popcen_records(province_code);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_popcen_mun ON popcen_records(province_code, city_mun_code);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_popcen_brgy ON popcen_records(province_code, city_mun_code, barangay_code);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_popcen_delin ON popcen_records(ea_subject_for_delineation);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_popcen_merge ON popcen_records(ea_subject_for_merging);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_popcen_gap ON popcen_records(ea_with_gap_overlap);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_popcen_match ON popcen_records(match_status);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_popcen_name ON popcen_records(geographic_name);")

            # 2. Reconciled Matched Records Table (Cross-matching of 3 sources)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS matched_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                geocode TEXT,
                geographic_name TEXT DEFAULT '',
                geographic_level TEXT DEFAULT '',
                region_code TEXT DEFAULT '',
                province_code TEXT DEFAULT '',
                city_mun_code TEXT DEFAULT '',
                barangay_code TEXT DEFAULT '',
                ean TEXT DEFAULT '',
                no_of_eas TEXT DEFAULT '',
                areaname TEXT DEFAULT '',
                household_population TEXT DEFAULT '',
                no_of_households TEXT DEFAULT '',
                ea_subject_for_delineation TEXT DEFAULT '',
                ea_subject_for_merging TEXT DEFAULT '',
                popcen_remarks TEXT DEFAULT '',
                new_enumeration_area_code TEXT DEFAULT '',
                household_count TEXT DEFAULT '',
                building_count TEXT DEFAULT '',
                ea_type TEXT DEFAULT '',
                source_year TEXT DEFAULT '',
                earf_remarks TEXT DEFAULT '',
                recoded_ean TEXT DEFAULT '',
                match_status TEXT DEFAULT 'Pending Match',
                in_popcen INTEGER DEFAULT 0,
                in_earf INTEGER DEFAULT 0,
                in_gpkg INTEGER DEFAULT 0,
                popcen_households TEXT DEFAULT '',
                earf_households TEXT DEFAULT '',
                household_diff TEXT DEFAULT '',
                earf_household_count TEXT DEFAULT '',
                earf_building_count TEXT DEFAULT '',
                popcen_delineation TEXT DEFAULT '',
                popcen_merging TEXT DEFAULT '',
                popcen_gap_overlap TEXT DEFAULT '',
                new_ean TEXT DEFAULT '',
                is_reset INTEGER DEFAULT 0,
                ea_lifecycle TEXT DEFAULT 'RETAINED',
                remarks TEXT DEFAULT '',
                gpkg_layers TEXT DEFAULT '',
                has_geometry INTEGER DEFAULT 0,
                geom_type TEXT DEFAULT '',
                gpkg_hh_count TEXT DEFAULT '',
                gpkg_bldg_count TEXT DEFAULT '',
                validation_flags TEXT DEFAULT '',
                flag_notes TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """)

            # Check if existing matched_records table has a UNIQUE constraint on geocode and migrate it
            cur.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='matched_records'")
            tbl_sql_row = cur.fetchone()
            if tbl_sql_row and tbl_sql_row[0] and ("geocode text unique" in tbl_sql_row[0].lower() or "unique(geocode)" in tbl_sql_row[0].lower().replace(" ", "")):
                cur.execute("ALTER TABLE matched_records RENAME TO matched_records_legacy;")
                cur.execute("""
                CREATE TABLE matched_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    geocode TEXT,
                    geographic_name TEXT DEFAULT '',
                    geographic_level TEXT DEFAULT '',
                    region_code TEXT DEFAULT '',
                    province_code TEXT DEFAULT '',
                    city_mun_code TEXT DEFAULT '',
                    barangay_code TEXT DEFAULT '',
                    ean TEXT DEFAULT '',
                    no_of_eas TEXT DEFAULT '',
                    areaname TEXT DEFAULT '',
                    household_population TEXT DEFAULT '',
                    no_of_households TEXT DEFAULT '',
                    ea_subject_for_delineation TEXT DEFAULT '',
                    ea_subject_for_merging TEXT DEFAULT '',
                    popcen_remarks TEXT DEFAULT '',
                    new_enumeration_area_code TEXT DEFAULT '',
                    household_count TEXT DEFAULT '',
                    building_count TEXT DEFAULT '',
                    ea_type TEXT DEFAULT '',
                    source_year TEXT DEFAULT '',
                    earf_remarks TEXT DEFAULT '',
                    recoded_ean TEXT DEFAULT '',
                    match_status TEXT DEFAULT 'Pending Match',
                    in_popcen INTEGER DEFAULT 0,
                    in_earf INTEGER DEFAULT 0,
                    in_gpkg INTEGER DEFAULT 0,
                    popcen_households TEXT DEFAULT '',
                    earf_households TEXT DEFAULT '',
                    household_diff TEXT DEFAULT '',
                    earf_household_count TEXT DEFAULT '',
                    earf_building_count TEXT DEFAULT '',
                    popcen_delineation TEXT DEFAULT '',
                    popcen_merging TEXT DEFAULT '',
                    popcen_gap_overlap TEXT DEFAULT '',
                    new_ean TEXT DEFAULT '',
                    is_reset INTEGER DEFAULT 0,
                    ea_lifecycle TEXT DEFAULT 'RETAINED',
                    remarks TEXT DEFAULT '',
                    gpkg_layers TEXT DEFAULT '',
                    has_geometry INTEGER DEFAULT 0,
                    geom_type TEXT DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """)
                cur.execute("PRAGMA table_info(matched_records_legacy)")
                old_cols = [r[1] for r in cur.fetchall() if r[1] != 'id']
                cur.execute("PRAGMA table_info(matched_records)")
                new_table_cols = [r[1] for r in cur.fetchall() if r[1] != 'id']
                common_cols = [c for c in old_cols if c in new_table_cols]
                if common_cols:
                    cols_str = ", ".join(common_cols)
                    cur.execute(f"INSERT INTO matched_records ({cols_str}) SELECT {cols_str} FROM matched_records_legacy;")
                cur.execute("DROP TABLE matched_records_legacy;")
                conn.commit()

            cur.execute("PRAGMA table_info(matched_records)")
            existing_match_cols = {row[1] for row in cur.fetchall()}
            match_cols_to_add = [
                ("geographic_name", "TEXT DEFAULT ''"),
                ("geographic_level", "TEXT DEFAULT ''"),
                ("region_code", "TEXT DEFAULT ''"),
                ("province_code", "TEXT DEFAULT ''"),
                ("city_mun_code", "TEXT DEFAULT ''"),
                ("barangay_code", "TEXT DEFAULT ''"),
                ("no_of_eas", "TEXT DEFAULT ''"),
                ("household_population", "TEXT DEFAULT ''"),
                ("no_of_households", "TEXT DEFAULT ''"),
                ("ea_subject_for_delineation", "TEXT DEFAULT ''"),
                ("ea_subject_for_merging", "TEXT DEFAULT ''"),
                ("popcen_remarks", "TEXT DEFAULT ''"),
                ("new_enumeration_area_code", "TEXT DEFAULT ''"),
                ("household_count", "TEXT DEFAULT ''"),
                ("building_count", "TEXT DEFAULT ''"),
                ("source_year", "TEXT DEFAULT ''"),
                ("earf_remarks", "TEXT DEFAULT ''"),
                ("recoded_ean", "TEXT DEFAULT ''"),
                ("earf_household_count", "TEXT DEFAULT ''"),
                ("earf_building_count", "TEXT DEFAULT ''"),
                ("gpkg_hh_count", "TEXT DEFAULT ''"),
                ("gpkg_bldg_count", "TEXT DEFAULT ''"),
                ("validation_flags", "TEXT DEFAULT ''"),
                ("flag_notes", "TEXT DEFAULT ''"),
            ]
            for col_name, col_def in match_cols_to_add:
                if col_name not in existing_match_cols:
                    cur.execute(f"ALTER TABLE matched_records ADD COLUMN {col_name} {col_def}")

            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_gc ON matched_records(geocode);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_status ON matched_records(match_status);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_lifecycle ON matched_records(ea_lifecycle);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_recoded ON matched_records(recoded_ean);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_brgy ON matched_records(province_code, city_mun_code, barangay_code);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_flags ON matched_records(validation_flags);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_new_ean ON matched_records(new_enumeration_area_code);")

            # 3. Dashboard Monitoring Records Table (Persistent Deliverables Cache)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS dashboard_monitoring_records (
                city_mun_code TEXT PRIMARY KEY,
                region TEXT DEFAULT '',
                province TEXT DEFAULT '',
                city_mun TEXT DEFAULT '',
                pppmm TEXT DEFAULT '',
                status TEXT DEFAULT 'MISSING',
                gpkg_exists INTEGER DEFAULT 0,
                gpkg_filename TEXT DEFAULT '',
                gpkg_path TEXT DEFAULT '',
                gpkg_size INTEGER DEFAULT 0,
                gpkg_size_str TEXT DEFAULT '',
                gpkg_mtime REAL DEFAULT 0,
                gpkg_mtime_str TEXT DEFAULT '',
                gpkg_feature_count INTEGER DEFAULT 0,
                final_earf_exists INTEGER DEFAULT 0,
                final_earf_filename TEXT DEFAULT '',
                final_earf_path TEXT DEFAULT '',
                final_earf_size INTEGER DEFAULT 0,
                final_earf_size_str TEXT DEFAULT '',
                final_earf_mtime REAL DEFAULT 0,
                final_earf_mtime_str TEXT DEFAULT '',
                mis_earf_exists INTEGER DEFAULT 0,
                mis_earf_filename TEXT DEFAULT '',
                mis_earf_path TEXT DEFAULT '',
                mis_earf_size INTEGER DEFAULT 0,
                mis_earf_size_str TEXT DEFAULT '',
                mis_earf_mtime REAL DEFAULT 0,
                mis_earf_mtime_str TEXT DEFAULT '',
                pcd_earf_exists INTEGER DEFAULT 0,
                pcd_earf_filename TEXT DEFAULT '',
                pcd_earf_path TEXT DEFAULT '',
                pcd_earf_size INTEGER DEFAULT 0,
                pcd_earf_size_str TEXT DEFAULT '',
                pcd_earf_mtime REAL DEFAULT 0,
                pcd_earf_mtime_str TEXT DEFAULT '',
                gpkg_ea_count INTEGER DEFAULT -1,
                gpkg_ea_mtime REAL DEFAULT 0,
                final_earf_ea_count INTEGER DEFAULT -1,
                final_earf_ea_mtime REAL DEFAULT 0,
                mis_earf_ea_count INTEGER DEFAULT -1,
                mis_earf_ea_mtime REAL DEFAULT 0,
                pcd_earf_ea_count INTEGER DEFAULT -1,
                pcd_earf_ea_mtime REAL DEFAULT 0,
                ea_parity TEXT DEFAULT 'UNCHECKED',
                subfolder_path TEXT DEFAULT '',
                subfolder_exists INTEGER DEFAULT 0,
                last_modified REAL DEFAULT 0,
                last_modified_str TEXT DEFAULT '',
                last_scanned TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)

            cur.execute("PRAGMA table_info(dashboard_monitoring_records);")
            dmr_cols = {row[1] for row in cur.fetchall()}
            if "pcd_earf_exists" not in dmr_cols:
                cur.execute("ALTER TABLE dashboard_monitoring_records ADD COLUMN pcd_earf_exists INTEGER DEFAULT 0;")
                cur.execute("ALTER TABLE dashboard_monitoring_records ADD COLUMN pcd_earf_filename TEXT DEFAULT '';")
                cur.execute("ALTER TABLE dashboard_monitoring_records ADD COLUMN pcd_earf_path TEXT DEFAULT '';")
                cur.execute("ALTER TABLE dashboard_monitoring_records ADD COLUMN pcd_earf_size INTEGER DEFAULT 0;")
                cur.execute("ALTER TABLE dashboard_monitoring_records ADD COLUMN pcd_earf_size_str TEXT DEFAULT '';")
                cur.execute("ALTER TABLE dashboard_monitoring_records ADD COLUMN pcd_earf_mtime REAL DEFAULT 0;")
                cur.execute("ALTER TABLE dashboard_monitoring_records ADD COLUMN pcd_earf_mtime_str TEXT DEFAULT '';")

            for ea_col, ea_def in (
                ("gpkg_ea_count", "INTEGER DEFAULT -1"),
                ("gpkg_ea_mtime", "REAL DEFAULT 0"),
                ("final_earf_ea_count", "INTEGER DEFAULT -1"),
                ("final_earf_ea_mtime", "REAL DEFAULT 0"),
                ("mis_earf_ea_count", "INTEGER DEFAULT -1"),
                ("mis_earf_ea_mtime", "REAL DEFAULT 0"),
                ("pcd_earf_ea_count", "INTEGER DEFAULT -1"),
                ("pcd_earf_ea_mtime", "REAL DEFAULT 0"),
                ("ea_parity", "TEXT DEFAULT 'UNCHECKED'"),
            ):
                if ea_col not in dmr_cols:
                    cur.execute(f"ALTER TABLE dashboard_monitoring_records ADD COLUMN {ea_col} {ea_def};")

            cur.execute("CREATE INDEX IF NOT EXISTS idx_dash_reg ON dashboard_monitoring_records(region);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_dash_prv ON dashboard_monitoring_records(province);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_dash_stat ON dashboard_monitoring_records(status);")

            # 4. Dashboard Settings Table (Saved root directory, etc.)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS dashboard_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """)

            # 5. Deliverables QA Results Table (Persistent QA Review Cache)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS deliverables_qa_results (
                city_mun_code TEXT PRIMARY KEY,
                overall_status TEXT,
                compliance_score REAL,
                total_rules INTEGER,
                passed_count INTEGER,
                warning_count INTEGER,
                failure_count INTEGER,
                feature_count INTEGER,
                discrepancies_count INTEGER,
                summary_json TEXT,
                evaluated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_qa_stat ON deliverables_qa_results(overall_status);")
            conn.commit()

    def init_earf_db(self):
        """Initializes earf_records in dedicated earf_database.db."""
        with self._get_earf_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
            CREATE TABLE IF NOT EXISTS earf_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                geocode TEXT,
                new_geocode TEXT,
                prov TEXT,
                mun TEXT,
                brgy TEXT,
                ea TEXT,
                number_of_eas TEXT,
                areaname TEXT,
                number_of_households TEXT,
                number_of_buildings TEXT,
                new_enumeration_area_code TEXT,
                household_count TEXT,
                building_count TEXT,
                ea_type TEXT,
                source_year TEXT,
                remarks TEXT,
                source_file TEXT,
                match_status TEXT DEFAULT 'Pending Match',
                consistency_status TEXT DEFAULT 'NOT_CHECKED',
                consistency_notes TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """)

            cur.execute("PRAGMA table_info(earf_records);")
            existing_cols = {row[1] for row in cur.fetchall()}
            if "new_geocode" not in existing_cols:
                cur.execute("ALTER TABLE earf_records ADD COLUMN new_geocode TEXT;")
                cur.execute("""
                UPDATE earf_records
                SET new_geocode = CASE
                    WHEN new_enumeration_area_code IS NOT NULL AND TRIM(new_enumeration_area_code) != '' AND LOWER(TRIM(new_enumeration_area_code)) NOT IN ('nan', 'none', 'null', '-')
                    THEN printf('%03d%02d%03d%06d', CAST(prov AS INT), CAST(mun AS INT), CAST(brgy AS INT), CAST(new_enumeration_area_code AS INT))
                    ELSE ''
                END
                """)
                conn.commit()

            cur.execute("CREATE INDEX IF NOT EXISTS idx_earf_gc ON earf_records(geocode);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_earf_new_gc ON earf_records(new_geocode);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_earf_prov ON earf_records(prov);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_earf_mun ON earf_records(prov, mun);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_earf_brgy ON earf_records(prov, mun, brgy);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_earf_type ON earf_records(ea_type);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_earf_file ON earf_records(source_file);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_earf_name ON earf_records(areaname);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_earf_consistency ON earf_records(consistency_status);")
            cur.execute("UPDATE earf_records SET ea_type = 'RETAINED' WHERE UPPER(TRIM(COALESCE(ea_type, ''))) = 'RESTORED PREVIOUS EA';")
            cur.execute("""
            UPDATE earf_records 
            SET source_year = CASE 
                WHEN UPPER(TRIM(COALESCE(ea_type, ''))) LIKE '%RETAIN%' THEN '2024' 
                ELSE '2026' 
            END 
            WHERE source_year IS NULL 
               OR (UPPER(TRIM(COALESCE(ea_type, ''))) LIKE '%RETAIN%' AND source_year != '2024') 
               OR (UPPER(TRIM(COALESCE(ea_type, ''))) NOT LIKE '%RETAIN%' AND source_year != '2026');
            """)
            conn.commit()

    def update_earf_source_years(self) -> int:
        """Updates all earf_records: source_year = '2024' if Retained, else '2026'."""
        try:
            with self._get_earf_connection() as conn:
                cur = conn.cursor()
                cur.execute("""
                    UPDATE earf_records 
                    SET source_year = CASE 
                        WHEN UPPER(TRIM(COALESCE(ea_type, ''))) LIKE '%RETAIN%' THEN '2024' 
                        ELSE '2026' 
                    END 
                    WHERE source_year IS NULL 
                       OR (UPPER(TRIM(COALESCE(ea_type, ''))) LIKE '%RETAIN%' AND source_year != '2024') 
                       OR (UPPER(TRIM(COALESCE(ea_type, ''))) NOT LIKE '%RETAIN%' AND source_year != '2026')
                """)
                count = cur.rowcount
                conn.commit()
                return count
        except Exception:
            return 0

    def update_earf_retained_source_year(self) -> int:
        """Compatibility alias for update_earf_source_years."""
        return self.update_earf_source_years()

    def init_gpkg_db(self):
        """Initializes gpkg_records in dedicated gpkg_database.db."""
        with self._get_gpkg_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
            CREATE TABLE IF NOT EXISTS gpkg_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fid INTEGER,
                map_uuid TEXT,
                geocode TEXT,
                region TEXT,
                province TEXT,
                city_mun TEXT,
                barangay TEXT,
                ean TEXT,
                name TEXT,
                code TEXT,
                hhcount TEXT,
                bldgcount TEXT,
                sy TEXT,
                new_ean TEXT,
                hh_count TEXT,
                bldg_count TEXT,
                ea_type TEXT,
                eacount TEXT,
                remarks TEXT,
                layer_source TEXT,
                source_file TEXT,
                geom_status TEXT,
                match_status TEXT DEFAULT 'Pending Match',
                consistency_status TEXT DEFAULT 'UNIQUE',
                consistency_detail TEXT DEFAULT '',
                dup_count INTEGER DEFAULT 1,
                file_count INTEGER DEFAULT 1,
                source_files TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """)

            cur.execute("PRAGMA table_info(gpkg_records)")
            existing_gpkg_cols = {row[1] for row in cur.fetchall()}
            if "match_status" not in existing_gpkg_cols:
                cur.execute("ALTER TABLE gpkg_records ADD COLUMN match_status TEXT DEFAULT 'Pending Match'")
            if "fid" not in existing_gpkg_cols:
                cur.execute("ALTER TABLE gpkg_records ADD COLUMN fid INTEGER")
            if "map_uuid" not in existing_gpkg_cols:
                cur.execute("ALTER TABLE gpkg_records ADD COLUMN map_uuid TEXT")

            cur.execute("CREATE INDEX IF NOT EXISTS idx_gpkg_gc ON gpkg_records(geocode);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_gpkg_match_status ON gpkg_records(match_status);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_gpkg_prov ON gpkg_records(province);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_gpkg_mun ON gpkg_records(province, city_mun);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_gpkg_brgy ON gpkg_records(province, city_mun, barangay);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_gpkg_type ON gpkg_records(ea_type);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_gpkg_source ON gpkg_records(source_file);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_gpkg_layer ON gpkg_records(layer_source);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_gpkg_consistency ON gpkg_records(consistency_status);")

            # Sanitize float strings (e.g. '1004.0' -> '1004') for whole-number columns in existing database
            for col in ("code", "hhcount", "sy", "hh_count", "bldgcount", "bldg_count", "eacount"):
                if col in existing_gpkg_cols:
                    cur.execute(f"UPDATE gpkg_records SET {col} = SUBSTR({col}, 1, LENGTH({col}) - 2) WHERE {col} LIKE '%.0'")
                    cur.execute(f"UPDATE gpkg_records SET {col} = SUBSTR({col}, 1, LENGTH({col}) - 3) WHERE {col} LIKE '%.00'")
            cur.execute("UPDATE gpkg_records SET ea_type = 'RETAINED' WHERE UPPER(TRIM(COALESCE(ea_type, ''))) = 'RESTORED PREVIOUS EA'")
            conn.commit()

    def _migrate_legacy_tables_if_needed(self):
        """
        Migrates any legacy earf_records or gpkg_records tables from popcen_database.db
        into their dedicated databases (earf_database.db and gpkg_database.db).
        """
        if not os.path.exists(self.popcen_db_path):
            return

        try:
            with self._get_connection() as pop_conn:
                pop_cur = pop_conn.cursor()

                # 1. Migrate earf_records if present in popcen_database.db
                pop_cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='earf_records'")
                if pop_cur.fetchone():
                    pop_cur.execute("SELECT COUNT(*) FROM earf_records")
                    count = pop_cur.fetchone()[0]
                    if count > 0 and self.earf_record_count() == 0:
                        pop_cur.execute("SELECT * FROM earf_records")
                        rows = [dict(r) for r in pop_cur.fetchall()]
                        if rows:
                            cols = [k for k in rows[0].keys() if k != "id"]
                            placeholders = ", ".join(["?"] * len(cols))
                            col_str = ", ".join(cols)
                            with self._get_earf_connection() as earf_conn:
                                earf_cur = earf_conn.cursor()
                                for i in range(0, len(rows), 1000):
                                    chunk = [[r[c] for c in cols] for r in rows[i : i + 1000]]
                                    earf_cur.executemany(f"INSERT INTO earf_records ({col_str}) VALUES ({placeholders})", chunk)
                                earf_conn.commit()
                    pop_cur.execute("DROP TABLE IF EXISTS earf_records")
                    pop_conn.commit()

                # 2. Migrate gpkg_records if present in popcen_database.db
                pop_cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='gpkg_records'")
                if pop_cur.fetchone():
                    pop_cur.execute("SELECT COUNT(*) FROM gpkg_records")
                    count = pop_cur.fetchone()[0]
                    if count > 0 and self.gpkg_record_count() == 0:
                        pop_cur.execute("SELECT * FROM gpkg_records")
                        rows = [dict(r) for r in pop_cur.fetchall()]
                        if rows:
                            cols = [k for k in rows[0].keys() if k != "id"]
                            placeholders = ", ".join(["?"] * len(cols))
                            col_str = ", ".join(cols)
                            with self._get_gpkg_connection() as gpkg_conn:
                                gpkg_cur = gpkg_conn.cursor()
                                for i in range(0, len(rows), 1000):
                                    chunk = [[r[c] for c in cols] for r in rows[i : i + 1000]]
                                    gpkg_cur.executemany(f"INSERT INTO gpkg_records ({col_str}) VALUES ({placeholders})", chunk)
                                gpkg_conn.commit()
                    pop_cur.execute("DROP TABLE IF EXISTS gpkg_records")
                    pop_conn.commit()
        except Exception:
            pass
            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_reset ON matched_records(is_reset);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_in_pop ON matched_records(in_popcen);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_in_earf ON matched_records(in_earf);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_in_gpkg ON matched_records(in_gpkg);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_matched_name ON matched_records(areaname);")

            conn.commit()

    # ----------------------------------------------------------------------
    # POPCEN Methods
    # ----------------------------------------------------------------------
    def record_count(self) -> int:
        """Returns the total number of records currently in popcen_records."""
        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM popcen_records")
                return cur.fetchone()[0]
        except Exception:
            return 0

    def is_populated(self) -> bool:
        """Returns True if popcen_records contains data."""
        return self.record_count() > 0

    def clear(self):
        """Clears all records from popcen_records."""
        conn = self._get_connection()
        try:
            conn.execute("DELETE FROM popcen_records")
            conn.commit()
            old_iso = conn.isolation_level
            conn.isolation_level = None
            conn.execute("VACUUM")
            conn.isolation_level = old_iso
        finally:
            conn.close()

    def delete_popcen_records_by_ids(self, ids: List[int]) -> int:
        """Deletes specific records from popcen_records by their primary key IDs."""
        if not ids:
            return 0
        total_deleted = 0
        with self._get_connection() as conn:
            cur = conn.cursor()
            for i in range(0, len(ids), 900):
                chunk = ids[i : i + 900]
                placeholders = ",".join(["?"] * len(chunk))
                cur.execute(f"DELETE FROM popcen_records WHERE id IN ({placeholders})", chunk)
                total_deleted += cur.rowcount
            conn.commit()
        return total_deleted

    def delete_records_by_geocodes(self, geocodes: List[str]) -> Dict[str, int]:
        """
        Synchronously removes records matching the given 14-digit geocodes across:
          - popcen_records (popcen_database.db)
          - earf_records (earf_database.db)
          - gpkg_records (gpkg_database.db)
          - matched_records (popcen_database.db)
        Ensures deleted records are permanently removed from all databases.
        """
        clean_geocodes = list({str(gc).strip() for gc in geocodes if gc and str(gc).strip()})
        if not clean_geocodes:
            return {"popcen": 0, "earf": 0, "gpkg": 0, "matched": 0}

        counts = {"popcen": 0, "earf": 0, "gpkg": 0, "matched": 0}

        # 1. Delete from popcen_records & matched_records (popcen_database.db)
        with self._get_connection() as conn:
            cur = conn.cursor()
            for i in range(0, len(clean_geocodes), 900):
                chunk = clean_geocodes[i : i + 900]
                placeholders = ",".join(["?"] * len(chunk))
                cur.execute(f"DELETE FROM popcen_records WHERE geocode IN ({placeholders})", chunk)
                counts["popcen"] += cur.rowcount
                cur.execute(f"DELETE FROM matched_records WHERE geocode IN ({placeholders})", chunk)
                counts["matched"] += cur.rowcount
            conn.commit()

        # 2. Delete from earf_records (earf_database.db)
        with self._get_earf_connection() as conn:
            cur = conn.cursor()
            for i in range(0, len(clean_geocodes), 900):
                chunk = clean_geocodes[i : i + 900]
                placeholders = ",".join(["?"] * len(chunk))
                cur.execute(f"DELETE FROM earf_records WHERE geocode IN ({placeholders})", chunk)
                counts["earf"] += cur.rowcount
            conn.commit()

        # 3. Delete from gpkg_records (gpkg_database.db)
        with self._get_gpkg_connection() as conn:
            cur = conn.cursor()
            for i in range(0, len(clean_geocodes), 900):
                chunk = clean_geocodes[i : i + 900]
                placeholders = ",".join(["?"] * len(chunk))
                cur.execute(f"DELETE FROM gpkg_records WHERE geocode IN ({placeholders})", chunk)
                counts["gpkg"] += cur.rowcount
            conn.commit()

        return counts

    def import_dataframe(self, df: pd.DataFrame, replace: bool = True, progress_callback=None) -> int:
        """Bulk inserts a POPCEN DataFrame into the local database with column mapping."""
        if df.empty:
            return 0

        field_map = {
            "geocode": "geocode",
            "geographic_name": "geographic_name",
            "geographic_level": "geographic_level",
            "region_code": "region_code",
            "province_code": "province_code",
            "city_mun_code": "city_mun_code",
            "barangay_code": "barangay_code",
            "ean": "ean",
            "no_of_eas": "no_of_eas",
            "areaname": "areaname",
            "household_population": "household_population",
            "no_of_households": "no_of_households",
            "ea_subject_for_delineation": "ea_subject_for_delineation",
            "ea_subject_for_merging": "ea_subject_for_merging",
            "ea_with_gap_overlap": "ea_with_gap_overlap",
            "estimated_number_of_households": "estimated_number_of_households",
            "remarks": "remarks",
        }

        col_lookup = {}
        for c in df.columns:
            clean = str(c).strip().lower().replace(" ", "_").replace("/", "_").replace(".", "")
            col_lookup[clean] = c

        records_to_insert = []
        for _, row in df.iterrows():
            rec = {}
            for target_col in field_map.keys():
                src_col = col_lookup.get(target_col)
                if src_col is not None:
                    v = row[src_col]
                    rec[target_col] = str(v).strip() if pd.notna(v) and str(v).lower() != "nan" else ""
                else:
                    rec[target_col] = ""

            if not rec.get("geocode") and rec.get("province_code") and rec.get("barangay_code"):
                rec["geocode"] = build_geocode(rec, POPCEN_FIELDS)

            records_to_insert.append(rec)

        cols = list(field_map.keys())
        placeholders = ", ".join(["?"] * len(cols))
        insert_sql = f"INSERT INTO popcen_records ({', '.join(cols)}) VALUES ({placeholders})"

        with self._get_connection() as conn:
            cur = conn.cursor()
            if replace:
                cur.execute("DELETE FROM popcen_records")
                conn.commit()

            batch_size = 5000
            total = len(records_to_insert)
            for i in range(0, total, batch_size):
                batch = records_to_insert[i : i + batch_size]
                rows_data = [[r[c] for c in cols] for r in batch]
                cur.executemany(insert_sql, rows_data)
                conn.commit()
                if progress_callback:
                    pct = int(((i + len(batch)) / total) * 100)
                    if progress_callback(pct, f"Importing POPCEN records ({i + len(batch):,} / {total:,})...") is False:
                        break

        return len(records_to_insert)

    def import_from_file(self, file_path: str, sheet_name=0, replace: bool = True, progress_callback=None) -> int:
        """Reads a POPCEN Excel/CSV file and imports it into the local database."""
        try:
            from ..ui.dialog import load_popcen_data
        except (ImportError, ValueError):
            try:
                from ui.dialog import load_popcen_data
            except (ImportError, ValueError):
                from dialog import load_popcen_data
        df = load_popcen_data(file_path, sheet_name=sheet_name)
        return self.import_dataframe(df, replace=replace, progress_callback=progress_callback)

    def import_popcen_from_files(
        self, file_list: List[str], sheet_name=0, replace: bool = True, progress_callback=None
    ) -> Tuple[int, int]:
        """
        Parses multiple 2024 POPCEN Excel/CSV files and bulk-inserts them into popcen_records.
        Returns (total_imported_records, files_count).
        """
        raw_valid = [f for f in file_list if f and os.path.exists(f)]
        if not raw_valid:
            return 0, 0

        valid_files = [
            f for f in raw_valid
            if f.lower().endswith(('.xlsx', '.xls', '.csv')) and not os.path.basename(f).startswith('~$')
        ]
        if not valid_files:
            return 0, 0

        total_files = len(valid_files)
        total_records = 0
        successful_files = 0

        try:
            from ..ui.dialog import load_popcen_data
        except (ImportError, ValueError):
            try:
                from ui.dialog import load_popcen_data
            except (ImportError, ValueError):
                from dialog import load_popcen_data

        if replace:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("DELETE FROM popcen_records")
                conn.commit()

        for f_idx, fpath in enumerate(valid_files):
            fname = os.path.basename(fpath)
            m_prefix = re.match(r"^(\d{3})(\d{2})_", fname)
            file_prov = m_prefix.group(1) if m_prefix else ""
            file_mun = m_prefix.group(2) if m_prefix else ""
            if progress_callback:
                pct = int((f_idx / total_files) * 85)
                if progress_callback(pct, f"Parsing POPCEN ({f_idx + 1}/{total_files}): {fname}...") is False:
                    break

            try:
                df = load_popcen_data(fpath, sheet_name=sheet_name)
                if df.empty:
                    continue
                cnt = self.import_dataframe(df, replace=False)
                total_records += cnt
                successful_files += 1
            except Exception:
                continue

        if progress_callback:
            progress_callback(100, f"Completed consolidating {total_records:,} records from {successful_files:,} POPCEN file(s).")

        return total_records, successful_files

    def import_popcen_from_folder(
        self, folder_path: str, recursive: bool = False, sheet_name=0, replace: bool = True, progress_callback=None
    ) -> Tuple[int, int]:
        """
        Scans folder_path for all 2024 POPCEN Excel/CSV files and imports them into popcen_records.
        """
        if not folder_path or not os.path.exists(folder_path):
            return 0, 0
        files = find_popcen_files_in_folder(folder_path, recursive=recursive)
        return self.import_popcen_from_files(files, sheet_name=sheet_name, replace=replace, progress_callback=progress_callback)

    def _build_popcen_where_clause(
        self,
        search: Optional[str] = None,
        level: Optional[str] = "5 - EA",
        issue: Optional[str] = None,
        only_ea_level: bool = True,
    ) -> Tuple[str, List[Any]]:
        """Constructs WHERE clause and parameters for popcen_records queries."""
        conditions = []
        params = []

        if only_ea_level:
            conditions.append("geographic_level LIKE '%5 - EA%'")
        elif level and level != "All Levels":
            lvl_code = level[:6].strip()
            conditions.append("geographic_level LIKE ?")
            params.append(f"%{lvl_code}%")

        if search and search.strip():
            s = f"%{search.strip().lower()}%"
            conditions.append("""(
                LOWER(geographic_name) LIKE ? OR
                LOWER(areaname) LIKE ? OR
                geocode LIKE ? OR
                ean LIKE ? OR
                province_code LIKE ?
            )""")
            params.extend([s, s, s, s, s])

        if issue and issue != "All Rows":
            if issue == "EA Rows Only":
                if not only_ea_level:
                    conditions.append("geographic_level LIKE '%5 - EA%'")
            elif issue == "Subject for Delineation":
                conditions.append("TRIM(COALESCE(ea_subject_for_delineation, '')) NOT IN ('', '0', '-')")
            elif issue == "Subject for Merging":
                conditions.append("TRIM(COALESCE(ea_subject_for_merging, '')) NOT IN ('', '0', '-')")
            elif issue == "Gap / Overlap Issues":
                conditions.append("LOWER(TRIM(COALESCE(ea_with_gap_overlap, ''))) IN ('gap & overlap', 'overlap', 'gap')")
            elif issue == "No Issues Only":
                conditions.append("""
                    (TRIM(COALESCE(ea_subject_for_delineation, '')) IN ('', '0', '-')) AND
                    (TRIM(COALESCE(ea_subject_for_merging, '')) IN ('', '0', '-')) AND
                    (LOWER(TRIM(COALESCE(ea_with_gap_overlap, ''))) NOT IN ('gap & overlap', 'overlap', 'gap'))
                """)

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        return where_clause, params

    def query_all_popcen_ids_and_geocodes(
        self,
        search: Optional[str] = None,
        level: Optional[str] = "5 - EA",
        issue: Optional[str] = None,
        only_ea_level: bool = True,
    ) -> List[Tuple[int, str]]:
        """Returns all (id, geocode) tuples matching current filters across the entire popcen_records table."""
        where_clause, params = self._build_popcen_where_clause(
            search=search,
            level=level,
            issue=issue,
            only_ea_level=only_ea_level,
        )
        sql = f"SELECT id, COALESCE(geocode, '') FROM popcen_records {where_clause} ORDER BY id ASC"
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(sql, params)
            return [(r[0], str(r[1]).strip()) for r in cur.fetchall()]

    def get_popcen_geocodes_by_ids(self, ids: List[int]) -> List[str]:
        """Fetches distinct geocodes for specific popcen_record IDs."""
        if not ids:
            return []
        geocodes = set()
        with self._get_connection() as conn:
            cur = conn.cursor()
            for i in range(0, len(ids), 900):
                chunk = ids[i : i + 900]
                placeholders = ",".join(["?"] * len(chunk))
                cur.execute(f"SELECT DISTINCT geocode FROM popcen_records WHERE id IN ({placeholders}) AND geocode IS NOT NULL", chunk)
                for r in cur.fetchall():
                    if r[0] and str(r[0]).strip():
                        geocodes.add(str(r[0]).strip())
        return list(geocodes)

    def query_records(
        self,
        search: Optional[str] = None,
        level: Optional[str] = "5 - EA",
        issue: Optional[str] = None,
        only_ea_level: bool = True,
        limit: int = 1000,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Queries POPCEN records with search, filters, pagination, and total count."""
        where_clause, params = self._build_popcen_where_clause(
            search=search,
            level=level,
            issue=issue,
            only_ea_level=only_ea_level,
        )

        count_sql = f"SELECT COUNT(*) FROM popcen_records {where_clause}"
        select_sql = f"""
            SELECT * FROM popcen_records
            {where_clause}
            ORDER BY id ASC
            LIMIT ? OFFSET ?
        """

        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(count_sql, params)
            total_count = cur.fetchone()[0]

            cur.execute(select_sql, params + [limit, offset])
            rows = [dict(r) for r in cur.fetchall()]

        return rows, total_count

    def get_kpis(self) -> Dict[str, Any]:
        """Calculates KPI summary values from popcen_records."""
        kpis = {
            "total_records": 0,
            "total_eas": 0,
            "total_households": 0,
            "delineation": 0,
            "merging": 0,
            "gap_overlap": 0,
            "matched_all": 0,
            "unmatched": 0,
        }

        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM popcen_records")
                kpis["total_records"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM popcen_records WHERE geographic_level LIKE '%5 - EA%'")
                kpis["total_eas"] = cur.fetchone()[0]

                cur.execute("""
                SELECT COUNT(*) FROM popcen_records
                WHERE TRIM(COALESCE(ea_subject_for_delineation, '')) NOT IN ('', '0', '-')
                """)
                kpis["delineation"] = cur.fetchone()[0]

                cur.execute("""
                SELECT COUNT(*) FROM popcen_records
                WHERE TRIM(COALESCE(ea_subject_for_merging, '')) NOT IN ('', '0', '-')
                """)
                kpis["merging"] = cur.fetchone()[0]

                cur.execute("""
                SELECT COUNT(*) FROM popcen_records
                WHERE LOWER(TRIM(ea_with_gap_overlap)) IN ('gap & overlap', 'overlap', 'gap')
                """)
                kpis["gap_overlap"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM popcen_records WHERE match_status = 'MATCHED_ALL'")
                kpis["matched_all"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM popcen_records WHERE match_status LIKE 'UNMATCHED%'")
                kpis["unmatched"] = cur.fetchone()[0]

                cur.execute("""
                SELECT no_of_households FROM popcen_records
                WHERE geographic_level LIKE '%5 - EA%' AND no_of_households IS NOT NULL
                """)
                hh_total = 0
                for r in cur.fetchall():
                    val = str(r[0]).replace(",", "").strip()
                    try:
                        hh_total += int(val)
                    except ValueError:
                        pass
                kpis["total_households"] = hh_total
        except Exception:
            pass

        return kpis

    def update_match_status(self, geocode_status_map: Dict[str, str], progress_callback=None):
        """Bulk updates the match_status column from a dictionary of {geocode: status} across all databases."""
        if not geocode_status_map:
            return

        items = list(geocode_status_map.items())
        batch_size = 5000
        total_batches = (len(items) + batch_size - 1) // batch_size

        # 1. Update popcen_records in popcen_database.db
        with self._get_connection() as conn:
            cur = conn.cursor()
            for b_idx in range(total_batches):
                chunk = [(status, gc) for gc, status in items[b_idx * batch_size : (b_idx + 1) * batch_size]]
                cur.executemany("UPDATE popcen_records SET match_status = ? WHERE geocode = ?", chunk)
            conn.commit()

        # 2. Update earf_records in earf_database.db
        if self.is_earf_populated():
            with self._get_earf_connection() as conn:
                cur = conn.cursor()
                for b_idx in range(total_batches):
                    chunk = [(status, gc) for gc, status in items[b_idx * batch_size : (b_idx + 1) * batch_size]]
                    cur.executemany("UPDATE earf_records SET match_status = ? WHERE geocode = ?", chunk)
                conn.commit()

        # 3. Update gpkg_records in gpkg_database.db
        if self.is_gpkg_populated():
            with self._get_gpkg_connection() as conn:
                cur = conn.cursor()
                for b_idx in range(total_batches):
                    chunk = [(status, gc) for gc, status in items[b_idx * batch_size : (b_idx + 1) * batch_size]]
                    cur.executemany("UPDATE gpkg_records SET match_status = ? WHERE geocode = ?", chunk)
                conn.commit()

        if progress_callback:
            progress_callback(100, f"Updated {len(items):,} match statuses across databases...")

    def export_filtered_to_csv(
        self,
        out_csv: str,
        search: Optional[str] = None,
        level: Optional[str] = "5 - EA",
        issue: Optional[str] = None,
        only_ea_level: bool = True,
    ):
        """Streams filtered query results to CSV."""
        rows, _ = self.query_records(
            search=search,
            level=level,
            issue=issue,
            only_ea_level=only_ea_level,
            limit=1000000,
            offset=0,
        )
        if rows:
            df = pd.DataFrame(rows)
            for c in ("code", "hhcount", "sy", "hh_count", "bldgcount", "bldg_count", "eacount"):
                if c in df.columns:
                    df[c] = df[c].apply(to_whole_number_str)
            drop_cols = [c for c in ["id", "fid", "created_at", "geom", "source_files"] if c in df.columns]
            if drop_cols:
                df = df.drop(columns=drop_cols)
            df.to_csv(out_csv, index=False, encoding="utf-8")




    # ----------------------------------------------------------------------
    # Preliminary EARF Consolidation & Database Management
    # ----------------------------------------------------------------------
    def earf_record_count(self) -> int:
        """Returns total records in earf_records."""
        try:
            with self._get_earf_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM earf_records")
                return cur.fetchone()[0]
        except Exception:
            return 0

    def is_earf_populated(self) -> bool:
        """Returns True if earf_records contains data."""
        return self.earf_record_count() > 0

    def clear_earf_records(self):
        """Clears all records from earf_records."""
        conn = self._get_earf_connection()
        try:
            conn.execute("DELETE FROM earf_records")
            conn.commit()
            old_iso = conn.isolation_level
            conn.isolation_level = None
            conn.execute("VACUUM")
            conn.isolation_level = old_iso
        finally:
            conn.close()

    def delete_earf_records_by_ids(self, ids: List[int]) -> int:
        """Deletes specific records from earf_records by their primary key IDs."""
        if not ids:
            return 0
        total_deleted = 0
        with self._get_earf_connection() as conn:
            cur = conn.cursor()
            for i in range(0, len(ids), 900):
                chunk = ids[i : i + 900]
                placeholders = ",".join(["?"] * len(chunk))
                cur.execute(f"DELETE FROM earf_records WHERE id IN ({placeholders})", chunk)
                total_deleted += cur.rowcount
            conn.commit()
        return total_deleted

    def import_earf_from_folder(
        self, folder_path: str, recursive: bool = False, sheet_name=0, replace: bool = True, progress_callback=None
    ) -> Tuple[int, int]:
        """
        Scans folder_path for all Preliminary EARF Excel files (.xlsx / .xls)
        and imports them into earf_records.
        """
        if not folder_path or not os.path.exists(folder_path):
            return 0, 0

        excel_files = find_earf_files_in_folder(folder_path, recursive=recursive, pattern="_earf")





        return self.import_earf_from_files(excel_files, sheet_name=sheet_name, replace=replace, progress_callback=progress_callback)

    def import_earf_from_files(
        self, file_list: List[str], sheet_name=0, replace: bool = True, progress_callback=None
    ) -> Tuple[int, int]:
        """
        Parses multiple Preliminary EARF Excel files and bulk-inserts them into earf_records.
        Returns (total_imported_records, files_count).
        """
        raw_valid = [f for f in file_list if f and os.path.exists(f)]
        if not raw_valid:
            return 0, 0

        # Filter to only include valid Excel files excluding temporary files
        valid_files = [
            f for f in raw_valid
            if f.lower().endswith(('.xlsx', '.xls')) and not os.path.basename(f).startswith('~$')
        ]

        if not valid_files:
            return 0, 0

        all_records = []
        total_files = len(valid_files)

        for f_idx, fpath in enumerate(valid_files):
            fname = os.path.basename(fpath)
            m_prefix = re.match(r"^(\d{3})(\d{2})_", fname)
            file_prov = m_prefix.group(1) if m_prefix else ""
            file_mun = m_prefix.group(2) if m_prefix else ""
            if progress_callback:
                pct = int((f_idx / total_files) * 60)
                if progress_callback(pct, f"Parsing file ({f_idx + 1}/{total_files}): {fname}...") is False:
                    break

            try:
                df = read_earf_table(fpath, sheet_name=sheet_name)
                if df.empty:
                    continue

                col_lookup = {str(c).strip().lower(): c for c in df.columns}

                for _, row in df.iterrows():
                    def _get_val(target_keys):
                        for k in target_keys:
                            found = col_lookup.get(k.lower())
                            if found is not None:
                                val = row[found]
                                if pd.notna(val) and str(val).strip().lower() not in ("nan", "none", "null"):
                                    return str(val).strip()
                        return ""

                    prov = _get_val(["prov", "province", "prov_code", "p_code"])
                    mun = _get_val(["mun", "city_mun", "mun_code", "m_code"])
                    brgy = _get_val(["brgy", "barangay", "brgy_code"])
                    ea = _get_val(["ea", "ean", "ea_code"])
                    if ea:
                        ea = re.sub(r"^ea\s+", "", ea, flags=re.IGNORECASE).strip()

                    if (not prov or prov == "000") and file_prov and file_prov != "000":
                        prov = file_prov
                    if not mun and file_mun:
                        mun = file_mun

                    gc = _get_val(["geocode", "psgc_ea"])
                    if gc and gc.startswith("000") and file_prov and file_prov != "000" and len(gc) >= 8:
                        m_part = file_mun if (gc[3:5] == "00" and file_mun and file_mun != "00") else gc[3:5]
                        gc = f"{file_prov}{m_part}{gc[5:]}"
                    if not gc and (prov or mun or brgy or ea):
                        gc = build_geocode({"prov": prov, "mun": mun, "brgy": brgy, "ea": ea}, GPKG_EARF_FIELDS)

                    ne_code = _get_val(["new enumeration area code (2026)", "new enumeration area code", "new ea code (2026)", "new ea code", "new_ean", "new_ea_code", "code"])
                    ne_str = str(ne_code or "").strip().replace(".0", "")
                    if ne_str.lower() in ("nan", "none", "null", "-", ""):
                        ne_str = ""
                    new_gc = ""
                    if ne_str:
                        if ne_str.isdigit() and len(ne_str) < 6:
                            ne_str = ne_str.zfill(6)
                        p_s = str(prov or "").strip()
                        m_s = str(mun or "").strip()
                        b_s = str(brgy or "").strip()
                        if not (p_s and m_s and b_s) and gc and len(gc) >= 8:
                            if not p_s: p_s = gc[:3]
                            if not m_s: m_s = gc[3:5]
                            if not b_s: b_s = gc[5:8]
                        if p_s and m_s and b_s:
                            p_s = p_s.zfill(3) if p_s.isdigit() else p_s
                            m_s = m_s.zfill(2) if m_s.isdigit() else m_s
                            b_s = b_s.zfill(3) if b_s.isdigit() else b_s
                            new_gc = f"{p_s}{m_s}{b_s}{ne_str}"

                    rec = {
                        "geocode": gc,
                        "new_geocode": new_gc,
                        "prov": prov,
                        "mun": mun,
                        "brgy": brgy,
                        "ea": ea,
                        "number_of_eas": _get_val(["number of eas", "number_of_eas", "eas"]),
                        "areaname": _get_val([
                            "province, city, municipality, barangay, and ea",
                            "areaname",
                            "geographic_name",
                            "name",
                        ]),
                        "number_of_households": _get_val(["number of households", "number_of_households", "2024 estimated"]),
                        "number_of_buildings": _get_val(["number of buildings", "number_of_buildings"]),
                        "new_enumeration_area_code": ne_str,
                        "household_count": _get_val(["household count (2026)", "household count", "household_count", "hh_count", "hhcount"]),
                        "building_count": _get_val(["building count (2026)", "building count", "building_count", "bldg_count", "bldgcount"]),
                        "ea_type": (lambda v: "RETAINED" if v.strip().lower() == "restored previous ea" else v)(_get_val(["ea type", "ea_type", "type"])),
                        "source_year": _get_val(["source year", "source_year", "sy", "source yr", "year"]),
                        "remarks": _get_val(["remarks", "remark", "notes"]),
                        "source_file": fname,
                        "match_status": "Pending Match",
                        "consistency_status": "NOT_CHECKED",
                        "consistency_notes": "",
                    }
                    all_records.append(rec)

            except Exception as e:
                pass

        if not all_records:
            return 0, len(valid_files)

        cols = [
            "geocode", "new_geocode", "prov", "mun", "brgy", "ea", "number_of_eas", "areaname",
            "number_of_households", "number_of_buildings", "new_enumeration_area_code",
            "household_count", "building_count", "ea_type", "source_year", "remarks",
            "source_file", "match_status", "consistency_status", "consistency_notes",
        ]
        placeholders = ", ".join(["?"] * len(cols))
        insert_sql = f"INSERT INTO earf_records ({', '.join(cols)}) VALUES ({placeholders})"

        with self._get_earf_connection() as conn:
            cur = conn.cursor()
            if replace:
                cur.execute("DELETE FROM earf_records")
                conn.commit()

            batch_size = 5000
            total_recs = len(all_records)
            for i in range(0, total_recs, batch_size):
                batch = all_records[i : i + batch_size]
                rows_data = [[r[c] for c in cols] for r in batch]
                cur.executemany(insert_sql, rows_data)
                conn.commit()
                if progress_callback:
                    pct = 60 + int(((i + len(batch)) / total_recs) * 40)
                    if progress_callback(pct, f"Saving consolidated EARF records ({i + len(batch):,} / {total_recs:,})...") is False:
                        break

        return len(all_records), len(valid_files)

    def import_earf_dataframe(self, df: pd.DataFrame, replace: bool = True, progress_callback=None) -> int:
        """Inserts records from a pandas DataFrame into earf_records."""
        if df.empty:
            return 0

        cols = [
            "geocode", "prov", "mun", "brgy", "ea", "number_of_eas", "areaname",
            "number_of_households", "number_of_buildings", "new_enumeration_area_code",
            "household_count", "building_count", "ea_type", "source_year", "remarks",
            "source_file", "match_status", "consistency_status", "consistency_notes",
        ]
        placeholders = ", ".join(["?"] * len(cols))
        insert_sql = f"INSERT INTO earf_records ({', '.join(cols)}) VALUES ({placeholders})"

        all_records = []
        for _, row in df.iterrows():
            r = row.to_dict()
            rec = {
                c: (str(r.get(c, "") or "").strip() if pd.notna(r.get(c)) else "")
                for c in cols
            }
            if not rec.get("match_status"):
                rec["match_status"] = "Pending Match"
            if not rec.get("consistency_status"):
                rec["consistency_status"] = "PASS"
            all_records.append(rec)

        with self._get_earf_connection() as conn:
            cur = conn.cursor()
            if replace:
                cur.execute("DELETE FROM earf_records")
                conn.commit()

            batch_size = 5000
            total_recs = len(all_records)
            for i in range(0, total_recs, batch_size):
                batch = all_records[i : i + batch_size]
                rows_data = [[r[c] for c in cols] for r in batch]
                cur.executemany(insert_sql, rows_data)
                conn.commit()

        return len(all_records)

    # ----------------------------------------------------------------------
    # Preliminary EARF Completeness & Consistency Check Engine
    # ----------------------------------------------------------------------
    def run_earf_consistency_checks(
        self,
        check_popcen: bool = True,
        city_mun_code: Optional[str] = None,
        progress_callback=None
    ) -> Dict[str, Any]:
        """
        Executes full Completeness & Consistency validation across earf_records
        evaluating the 13 official validation rules (Sheets 1–14).
        If city_mun_code is provided (5-digit pppmm), only records belonging to that
        city/municipality are validated.
        """
        results = {
            "total_checked": 0,
            "passed": 0,
            "warnings": 0,
            "errors": 0,
            "missing_popcen": 0,
            "invalid_geocodes": 0,
            "pass_rate": 0.0,
            "summary": [],
            "issues_by_rule": {},
        }

        # 1. Fetch POPCEN records if available from popcen_database.db
        popcen_rows = []
        if check_popcen and self.is_populated():
            try:
                with self._get_connection() as pop_conn:
                    pop_cur = pop_conn.cursor()
                    if city_mun_code:
                        pop_cur.execute(
                            "SELECT * FROM popcen_records WHERE SUBSTR(geocode, 1, 5) = ?",
                            (city_mun_code,)
                        )
                    else:
                        pop_cur.execute("SELECT * FROM popcen_records")
                    cols = [d[0] for d in pop_cur.description]
                    popcen_rows = [dict(zip(cols, r)) for r in pop_cur.fetchall()]
            except Exception:
                popcen_rows = []

        with self._get_earf_connection() as conn:
            cur = conn.cursor()
            if city_mun_code:
                p_code = city_mun_code[:3] if len(city_mun_code) >= 3 else city_mun_code
                m_code = city_mun_code[3:5] if len(city_mun_code) >= 5 else ""
                cur.execute(
                    "SELECT COUNT(*) FROM earf_records WHERE SUBSTR(geocode, 1, 5) = ? OR (prov = ? AND mun = ?)",
                    (city_mun_code, p_code, m_code)
                )
                total = cur.fetchone()[0]
                if total == 0:
                    return results


                cur.execute(
                    "SELECT * FROM earf_records WHERE SUBSTR(geocode, 1, 5) = ? OR (prov = ? AND mun = ?)",
                    (city_mun_code, p_code, m_code)
                )
            else:
                cur.execute("SELECT COUNT(*) FROM earf_records")
                total = cur.fetchone()[0]
                if total == 0:
                    return results

                cur.execute("SELECT * FROM earf_records")

            earf_rows_raw = cur.fetchall()
            cols = [d[0] for d in cur.description]
            earf_records = [dict(zip(cols, r)) for r in earf_rows_raw]
            results["total_checked"] = total

            # Run validator engine
            val_out = run_prelim_earf_validations(
                earf_records=earf_records,
                popcen_records=popcen_rows,
                progress_callback=progress_callback,
            )

            stats = val_out.get("stats", {})
            results["passed"] = stats.get("passed", 0)
            results["warnings"] = stats.get("warnings", 0)
            results["errors"] = stats.get("errors", 0)
            results["pass_rate"] = stats.get("pass_rate", 0.0)
            results["summary"] = val_out.get("summary", [])
            results["issues_by_rule"] = val_out.get("issues_by_rule", {})
            results["missing_popcen"] = len(val_out.get("issues_by_rule", {}).get("earf_missing_geo", []))
            results["invalid_geocodes"] = len(val_out.get("issues_by_rule", {}).get("inv_new_ean", []))

            # Bulk update earf_records
            row_status = val_out.get("row_status", {})
            row_notes = val_out.get("row_notes", {})

            updates = []
            for r in earf_records:
                rec_id = r["id"]
                st = row_status.get(rec_id, "PASS")
                nt = row_notes.get(rec_id, "")
                updates.append((st, nt, rec_id))

            cur.executemany("UPDATE earf_records SET consistency_status = ?, consistency_notes = ? WHERE id = ?", updates)
            conn.commit()

        return results


    def export_prelim_earf_validation_excel(
        self,
        output_path: str,
        city_mun_code: Optional[str] = None,
        progress_callback=None
    ) -> str:
        """
        Runs validations and exports the official multi-sheet Excel report
        (Summary + Sheets 2-14 per validation_id) matching the Google Spreadsheet specifications.
        If city_mun_code is provided, filters records and validation strictly to that city/municipality.
        """
        val_results = self.run_earf_consistency_checks(
            check_popcen=True,
            city_mun_code=city_mun_code,
            progress_callback=progress_callback
        )
        return generate_validation_excel_report(output_path, val_results)

    def get_earf_uploaded_citymuns(self) -> List[Dict[str, str]]:
        """
        Retrieves the list of uploaded city/municipalities in earf_records.
        Returns list of dicts with:
          - 'code': 5-digit pppmm code (e.g. '80601')
          - 'pppmm': 5-digit code
          - 'prov': 3-digit province code (e.g. '806')
          - 'mun': 2-digit municipality code (e.g. '01')
          - 'name': city/municipality name (e.g. 'Tondo I and II')
          - 'clean_name': sanitized for filename (e.g. 'Tondo_I_and_II')
          - 'filename': e.g. '80601_prelimEARF_val_Tondo_I_and_II.xlsx'
          - 'display': '80601 - Tondo I and II'
        """
        if not self.is_earf_populated():
            return []

        with self._get_earf_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT DISTINCT prov, mun 
                FROM earf_records 
                WHERE prov IS NOT NULL AND mun IS NOT NULL 
                  AND TRIM(mun) != '' AND TRIM(mun) != '00'
                ORDER BY prov, mun
            """)
            pairs = cur.fetchall()

        if not pairs:
            return []

        citymuns_list = []
        for p_val, m_val in pairs:
            p_str = str(p_val).strip()
            if p_str.endswith(".0"):
                p_str = p_str[:-2]
            p_str = p_str.zfill(3)

            m_str = str(m_val).strip()
            if m_str.endswith(".0"):
                m_str = m_str[:-2]
            m_str = m_str.zfill(2)

            pppmm = f"{p_str}{m_str}"

            # 1. Check POPCEN database first (official PSGC standard naming & casing)
            mun_name = ""
            if self.is_populated():
                try:
                    with self._get_connection() as pop_conn:
                        pop_cur = pop_conn.cursor()
                        pop_cur.execute("""
                            SELECT areaname 
                            FROM popcen_records 
                            WHERE SUBSTR(geocode, 1, 5) = ? 
                              AND geographic_level LIKE '%3 - City%'
                            LIMIT 1
                        """, (pppmm,))
                        row_pop = pop_cur.fetchone()
                        if row_pop and row_pop[0]:
                            mun_name = str(row_pop[0]).strip()
                except Exception:
                    pass

            # 2. Check earf_records for municipality row (brgy = '000')
            if not mun_name:
                with self._get_earf_connection() as conn:
                    cur = conn.cursor()
                    cur.execute("""
                        SELECT areaname 
                        FROM earf_records 
                        WHERE prov = ? AND mun = ? 
                          AND (brgy = '000' OR SUBSTR(geocode, 6, 3) = '000')
                          AND areaname IS NOT NULL AND TRIM(areaname) != ''
                        LIMIT 1
                    """, (p_str, m_str))
                    row = cur.fetchone()
                    if row and row[0]:
                        raw_name = str(row[0]).strip()
                        mun_name = raw_name.title() if raw_name.isupper() else raw_name

            # 3. Check GeoPackage database
            if not mun_name and self.is_gpkg_populated():
                try:
                    with self._get_gpkg_connection() as g_conn:
                        g_cur = g_conn.cursor()
                        g_cur.execute("""
                            SELECT city_mun 
                            FROM gpkg_records 
                            WHERE SUBSTR(geocode, 1, 5) = ? 
                              AND city_mun IS NOT NULL AND TRIM(city_mun) != ''
                            LIMIT 1
                        """, (pppmm,))
                        row_g = g_cur.fetchone()
                        if row_g and row_g[0]:
                            mun_name = str(row_g[0]).strip()
                except Exception:
                    pass

            if not mun_name:
                mun_name = f"CityMun_{pppmm}"

            clean_cm = re.sub(r'\s*\([^)]*\)', '', mun_name)
            clean_cm = re.sub(r'[^a-zA-Z0-9]+', '_', clean_cm).strip('_')
            if not clean_cm:
                clean_cm = f"CityMun_{pppmm}"

            filename = f"{pppmm}_prelimEARF_val_{clean_cm}.xlsx"

            citymuns_list.append({
                "code": pppmm,
                "pppmm": pppmm,
                "prov": p_str,
                "mun": m_str,
                "name": mun_name,
                "clean_name": clean_cm,
                "filename": filename,
                "display": f"{pppmm} - {mun_name}",
            })

        return citymuns_list

    def _build_earf_where_clause(
        self,
        search: Optional[str] = None,
        ea_type: Optional[str] = None,
        consistency_filter: Optional[str] = "All Records",
        only_with_new_ea: bool = True,
    ) -> Tuple[str, List[Any]]:
        """Constructs WHERE clause and parameters for earf_records queries."""
        conditions = []
        params = []

        if only_with_new_ea:
            conditions.append(
                "(new_enumeration_area_code IS NOT NULL AND TRIM(new_enumeration_area_code) != '' AND LOWER(TRIM(new_enumeration_area_code)) NOT IN ('nan', 'none', 'null', '-'))"
            )

        if search and search.strip():
            s = f"%{search.strip().lower()}%"
            conditions.append("""(
                LOWER(geocode) LIKE ? OR
                LOWER(new_geocode) LIKE ? OR
                LOWER(areaname) LIKE ? OR
                LOWER(prov) LIKE ? OR
                LOWER(mun) LIKE ? OR
                LOWER(brgy) LIKE ? OR
                LOWER(ea) LIKE ? OR
                LOWER(new_enumeration_area_code) LIKE ? OR
                LOWER(remarks) LIKE ? OR
                LOWER(source_file) LIKE ?
            )""")
            params.extend([s, s, s, s, s, s, s, s, s, s])

        if ea_type and ea_type != "All EA Types":
            if ea_type == "Other":
                conditions.append("UPPER(COALESCE(ea_type, '')) NOT LIKE '%RETAIN%' AND UPPER(COALESCE(ea_type, '')) NOT LIKE '%SPLIT%' AND UPPER(COALESCE(ea_type, '')) NOT LIKE '%DELIN%' AND UPPER(COALESCE(ea_type, '')) NOT LIKE '%MERG%'")
            elif ea_type == "DELINEATED":
                conditions.append("(UPPER(ea_type) LIKE '%DELIN%' OR UPPER(ea_type) LIKE '%SPLIT%')")
            else:
                conditions.append("UPPER(ea_type) LIKE ?")
                params.append(f"%{ea_type.upper()}%")

        if consistency_filter and consistency_filter != "All Records":
            # Check for specific validation rule ID
            matched_rule = next((spec["id"] for spec in VALIDATION_SPECS if f"[{spec['id']}]" in consistency_filter or consistency_filter.strip().startswith(spec["id"])), None)
            if matched_rule:
                conditions.append(f"consistency_notes LIKE '%[{matched_rule}]%'")
            elif "PASS" in consistency_filter:
                conditions.append("consistency_status = 'PASS'")
            elif "All Issues" in consistency_filter:
                conditions.append("consistency_status IN ('WARNING', 'ERROR')")
            elif "POPCEN" in consistency_filter or "Missing" in consistency_filter:
                conditions.append("(consistency_status = 'WARNING' OR consistency_notes LIKE '%POPCEN%')")
            elif "Invalid" in consistency_filter or "R1" in consistency_filter:
                conditions.append("(consistency_status = 'ERROR' OR consistency_notes LIKE '%Invalid geocode%' OR consistency_notes LIKE '%R1%')")
            elif consistency_filter == "Multi-Record / Split EAs (Info)":
                conditions.append("consistency_status = 'MULTI_RECORD'")

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        return where_clause, params

    def query_earf_records(
        self,
        search: Optional[str] = None,
        ea_type: Optional[str] = None,
        consistency_filter: Optional[str] = "All Records",
        only_with_new_ea: bool = True,
        limit: int = 1000,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Queries earf_records with search, EA type, consistency filter, New EA Code requirement, and pagination."""
        where_clause, params = self._build_earf_where_clause(
            search=search,
            ea_type=ea_type,
            consistency_filter=consistency_filter,
            only_with_new_ea=only_with_new_ea,
        )

        count_sql = f"SELECT COUNT(*) FROM earf_records {where_clause}"
        select_sql = f"""
            SELECT * FROM earf_records
            {where_clause}
            ORDER BY id ASC
            LIMIT ? OFFSET ?
        """

        with self._get_earf_connection() as conn:
            cur = conn.cursor()
            cur.execute(count_sql, params)
            total_count = cur.fetchone()[0]

            cur.execute(select_sql, params + [limit, offset])
            rows = [dict(r) for r in cur.fetchall()]

        return rows, total_count

    def query_all_earf_ids_and_geocodes(
        self,
        search: Optional[str] = None,
        ea_type: Optional[str] = None,
        consistency_filter: Optional[str] = "All Records",
        only_with_new_ea: bool = True,
    ) -> List[Tuple[int, str]]:
        """Returns all (id, geocode) tuples matching current filters across the entire earf_records table."""
        where_clause, params = self._build_earf_where_clause(
            search=search,
            ea_type=ea_type,
            consistency_filter=consistency_filter,
            only_with_new_ea=only_with_new_ea,
        )
        sql = f"SELECT id, COALESCE(geocode, '') FROM earf_records {where_clause} ORDER BY id ASC"
        with self._get_earf_connection() as conn:
            cur = conn.cursor()
            cur.execute(sql, params)
            return [(r[0], str(r[1]).strip()) for r in cur.fetchall()]

    def get_earf_geocodes_by_ids(self, ids: List[int]) -> List[str]:
        """Fetches distinct geocodes for specific earf_record IDs."""
        if not ids:
            return []
        geocodes = set()
        with self._get_earf_connection() as conn:
            cur = conn.cursor()
            for i in range(0, len(ids), 900):
                chunk = ids[i : i + 900]
                placeholders = ",".join(["?"] * len(chunk))
                cur.execute(f"SELECT DISTINCT geocode FROM earf_records WHERE id IN ({placeholders}) AND geocode IS NOT NULL", chunk)
                for r in cur.fetchall():
                    if r[0] and str(r[0]).strip():
                        geocodes.add(str(r[0]).strip())
        return list(geocodes)

    def get_earf_kpis(self, only_with_new_ea: bool = True) -> Dict[str, Any]:
        """Calculates KPI summary values from earf_records."""
        kpis = {
            "total_files": 0,
            "total_records": 0,
            "unique_geocodes": 0,
            "retained": 0,
            "split": 0,
            "merged": 0,
            "passed": 0,
            "warnings": 0,
            "errors": 0,
            "pass_rate": 0.0,
        }

        where_clause = "WHERE (new_enumeration_area_code IS NOT NULL AND TRIM(new_enumeration_area_code) != '' AND LOWER(TRIM(new_enumeration_area_code)) NOT IN ('nan', 'none', 'null', '-'))" if only_with_new_ea else ""
        and_clause = " AND (new_enumeration_area_code IS NOT NULL AND TRIM(new_enumeration_area_code) != '' AND LOWER(TRIM(new_enumeration_area_code)) NOT IN ('nan', 'none', 'null', '-'))" if only_with_new_ea else ""

        try:
            with self._get_earf_connection() as conn:
                cur = conn.cursor()
                cur.execute(f"SELECT COUNT(*) FROM earf_records {where_clause}")
                kpis["total_records"] = cur.fetchone()[0]
                if kpis["total_records"] == 0:
                    return kpis

                cur.execute(f"SELECT COUNT(DISTINCT source_file) FROM earf_records WHERE source_file IS NOT NULL{and_clause}")
                kpis["total_files"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(DISTINCT geocode) FROM earf_records WHERE geocode IS NOT NULL AND geocode != ''{and_clause}")
                kpis["unique_geocodes"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(*) FROM earf_records WHERE UPPER(ea_type) LIKE '%RETAIN%'{and_clause}")
                kpis["retained"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(*) FROM earf_records WHERE (UPPER(ea_type) LIKE '%SPLIT%' OR UPPER(ea_type) LIKE '%DELIN%'){and_clause}")
                kpis["split"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(*) FROM earf_records WHERE UPPER(ea_type) LIKE '%MERG%'{and_clause}")
                kpis["merged"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(*) FROM earf_records WHERE consistency_status = 'PASS'{and_clause}")
                kpis["passed"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(*) FROM earf_records WHERE consistency_status = 'WARNING'{and_clause}")
                kpis["warnings"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(*) FROM earf_records WHERE consistency_status = 'ERROR'{and_clause}")
                kpis["errors"] = cur.fetchone()[0]

                total_checked = kpis["passed"] + kpis["warnings"] + kpis["errors"]
                if total_checked > 0:
                    kpis["pass_rate"] = round((kpis["passed"] / total_checked) * 100, 1)

        except Exception:
            pass

        return kpis

    def export_filtered_earf_to_csv(
        self,
        out_csv: str,
        search: Optional[str] = None,
        ea_type: Optional[str] = None,
        consistency_filter: Optional[str] = "All Records",
        only_with_new_ea: bool = True,
    ):
        """Streams filtered EARF records to CSV."""
        rows, _ = self.query_earf_records(
            search=search,
            ea_type=ea_type,
            consistency_filter=consistency_filter,
            only_with_new_ea=only_with_new_ea,
            limit=1000000,
            offset=0,
        )
        if rows:
            df = pd.DataFrame(rows)
            drop_cols = [c for c in ["id", "fid", "created_at", "geom", "source_files"] if c in df.columns]
            if drop_cols:
                df = df.drop(columns=drop_cols)
            df.to_csv(out_csv, index=False, encoding="utf-8")




    # ----------------------------------------------------------------------
    # EA GeoPackage Consolidation & Database Management
    # ----------------------------------------------------------------------
    def gpkg_record_count(self) -> int:
        """Returns total records in gpkg_records."""
        try:
            with self._get_gpkg_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM gpkg_records")
                return cur.fetchone()[0]
        except Exception:
            return 0

    def is_gpkg_populated(self) -> bool:
        """Returns True if gpkg_records contains data."""
        return self.gpkg_record_count() > 0

    def clear_gpkg_records(self):
        """Clears all records from gpkg_records."""
        conn = self._get_gpkg_connection()
        try:
            conn.execute("DELETE FROM gpkg_records")
            conn.commit()
            old_iso = conn.isolation_level
            conn.isolation_level = None
            conn.execute("VACUUM")
            conn.isolation_level = old_iso
        finally:
            conn.close()

    def delete_gpkg_records_by_ids(self, ids: List[int]) -> int:
        """Deletes specific records from gpkg_records by their primary key IDs."""
        if not ids:
            return 0
        total_deleted = 0
        with self._get_gpkg_connection() as conn:
            cur = conn.cursor()
            for i in range(0, len(ids), 900):
                chunk = ids[i : i + 900]
                placeholders = ",".join(["?"] * len(chunk))
                cur.execute(f"DELETE FROM gpkg_records WHERE id IN ({placeholders})", chunk)
                total_deleted += cur.rowcount
            conn.commit()
        return total_deleted

    def import_gpkg_from_folder(
        self, folder_path: str, recursive: bool = False, replace: bool = True, progress_callback=None
    ) -> Tuple[int, int]:
        """
        Scans folder_path for all GeoPackage files (.gpkg / .sqlite)
        excluding 'versions' directories, and imports them into gpkg_records.
        """
        gpkg_files = find_gpkg_files_in_folder(folder_path, recursive=recursive)
        return self.import_gpkg_from_files(gpkg_files, replace=replace, progress_callback=progress_callback)

    def import_gpkg_from_files(
        self, file_list: List[str], replace: bool = True, progress_callback=None
    ) -> Tuple[int, int]:
        """
        Loads multiple GeoPackage files, evaluates multi-file consistency, and bulk-inserts them into gpkg_records.
        Returns (total_imported_records, files_count).
        """
        valid_files = [f for f in file_list if f and os.path.exists(f)]
        valid_files = deduplicate_gpkg_files_by_pppmm(valid_files)
        if not valid_files:
            return 0, 0

        try:
            from ..ui.dialog import load_gpkg_data, analyze_gpkg_consistency
        except (ImportError, ValueError):
            try:
                from ui.dialog import load_gpkg_data, analyze_gpkg_consistency
            except (ImportError, ValueError):
                try:
                    from .dialog import load_gpkg_data, analyze_gpkg_consistency
                except (ImportError, ValueError):
                    from dialog import load_gpkg_data, analyze_gpkg_consistency

        all_dfs = []
        total_files = len(valid_files)

        for f_idx, fpath in enumerate(valid_files):
            fname = os.path.basename(fpath)
            m_prefix = re.match(r"^(\d{3})(\d{2})_", fname)
            file_prov = m_prefix.group(1) if m_prefix else ""
            file_mun = m_prefix.group(2) if m_prefix else ""
            if progress_callback:
                pct = int((f_idx / total_files) * 60)
                if progress_callback(pct, f"Reading GPKG ({f_idx + 1}/{total_files}): {fname}...") is False:
                    break
            try:
                df_single = load_gpkg_data(fpath)
                if not df_single.empty:
                    all_dfs.append(df_single)
            except Exception:
                pass

        if not all_dfs:
            return 0, len(valid_files)

        if progress_callback:
            progress_callback(65, "Analyzing multi-file consistency, duplicates, and overlaps...")

        combined_df = pd.concat(all_dfs, ignore_index=True)
        combined_df, _ = analyze_gpkg_consistency(combined_df)

        return self.import_gpkg_dataframe(combined_df, replace=replace, progress_callback=progress_callback), len(valid_files)

    def import_gpkg_dataframe(self, df: pd.DataFrame, replace: bool = True, progress_callback=None) -> int:
        """Bulk inserts a GeoPackage DataFrame into the local gpkg_records table."""
        if df.empty:
            return 0

        cols = [
            "fid", "map_uuid", "geocode", "region", "province", "city_mun", "barangay", "ean", "name",
            "code", "hhcount", "bldgcount", "sy", "new_ean", "hh_count", "bldg_count",
            "ea_type", "eacount", "remarks", "layer_source", "source_file",
            "geom_status", "consistency_status", "consistency_detail", "dup_count",
            "file_count", "source_files"
        ]

        # Generate a new system base fid to prevent duplicate key errors and conflicts
        next_fid = 1
        if not replace:
            try:
                with self._get_gpkg_connection() as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT MAX(COALESCE(fid, id, 0)) FROM gpkg_records")
                    row = cur.fetchone()
                    if row and row[0] is not None:
                        next_fid = int(row[0]) + 1
            except Exception:
                next_fid = 1

        col_lower_map = {str(c).strip().lower(): c for c in df.columns if c is not None}

        def _resolve_col(candidates):
            for c in candidates:
                matched = col_lower_map.get(c.strip().lower())
                if matched is not None:
                    return matched
            return None

        col_uuid = _resolve_col(["map_uuid", "uuid"])
        col_reg = _resolve_col(["region", "reg", "region_code", "reg_code", "r_code"])
        col_prov = _resolve_col(["province", "prov", "prov_code", "p_code", "province_code"])
        col_mun = _resolve_col(["city_mun", "mun", "city", "city_municipality", "mun_code", "m_code"])
        col_brgy = _resolve_col(["barangay", "brgy", "brgy_code", "b_code"])
        col_ean = _resolve_col(["ean", "ea", "ea_code"])
        col_name = _resolve_col(["name", "areaname", "geographic_name", "barangay_name"])
        col_nean = _resolve_col(["new_ean", "code", "new_ea_code", "new enumeration area code", "new_enumeration_area_code"])
        col_hh = _resolve_col(["hh_count", "hhcount", "household_count", "household count", "number_of_households", "number of households"])
        col_bldg = _resolve_col(["bldg_count", "bldgcount", "building_count", "building count", "number_of_buildings", "number of buildings"])
        col_eat = _resolve_col(["ea_type", "type", "ea type"])
        col_eacnt = _resolve_col(["eacount", "ea_count", "number_of_eas", "number of eas"])
        col_hh2 = _resolve_col(["hhcount", "hh_count"])
        col_bldg2 = _resolve_col(["bldgcount", "bldg_count"])
        col_sy = _resolve_col(["sy", "source_year", "year"])
        col_code = _resolve_col(["code", "new_ean"])
        col_rem = _resolve_col(["remarks", "remark", "notes", "description"])
        col_lyr = _resolve_col(["layer_source", "layer", "source"])
        col_sf = _resolve_col(["source_file", "filename", "file"])
        col_geom = _resolve_col(["geom_status", "geometry_status", "geometry", "geom"])

        def _clean_cell(v):
            if v is None or (isinstance(v, float) and pd.isna(v)):
                return ""
            s = str(v).strip()
            return "" if s.lower() in ("nan", "none", "null") else s

        import uuid as _uuid_mod
        all_records = []
        for r_dict in df.to_dict(orient="records"):
            gc = str(r_dict.get("geocode", "") or "").strip()
            if not gc:
                gc = build_geocode(r_dict, GPKG_EARF_FIELDS)

            rec_fid = next_fid
            next_fid += 1

            m_uuid = _clean_cell(r_dict.get(col_uuid)) if col_uuid else ""
            if not m_uuid:
                m_uuid = str(_uuid_mod.uuid4())

            raw_ea_t = _clean_cell(r_dict.get(col_eat)) if col_eat else ""
            if raw_ea_t.lower() == "restored previous ea":
                raw_ea_t = "RETAINED"

            rec = {
                "fid": rec_fid,
                "map_uuid": m_uuid,
                "geocode": gc,
                "region": _clean_cell(r_dict.get(col_reg)) if col_reg else "",
                "province": _clean_cell(r_dict.get(col_prov)) if col_prov else "",
                "city_mun": _clean_cell(r_dict.get(col_mun)) if col_mun else "",
                "barangay": _clean_cell(r_dict.get(col_brgy)) if col_brgy else "",
                "ean": _clean_cell(r_dict.get(col_ean)) if col_ean else "",
                "name": _clean_cell(r_dict.get(col_name)) if col_name else "",
                "new_ean": _clean_cell(r_dict.get(col_nean)) if col_nean else "",
                "hh_count": to_whole_number_str(_clean_cell(r_dict.get(col_hh)) if col_hh else ""),
                "bldg_count": to_whole_number_str(_clean_cell(r_dict.get(col_bldg)) if col_bldg else ""),
                "ea_type": raw_ea_t,
                "eacount": to_whole_number_str(_clean_cell(r_dict.get(col_eacnt)) if col_eacnt else ""),
                "hhcount": to_whole_number_str(_clean_cell(r_dict.get(col_hh2)) if col_hh2 else ""),
                "bldgcount": to_whole_number_str(_clean_cell(r_dict.get(col_bldg2)) if col_bldg2 else ""),
                "sy": to_whole_number_str(_clean_cell(r_dict.get(col_sy)) if col_sy else ""),
                "code": to_whole_number_str(_clean_cell(r_dict.get(col_code)) if col_code else ""),
                "remarks": _clean_cell(r_dict.get(col_rem)) if col_rem else "",
                "layer_source": _clean_cell(r_dict.get(col_lyr)) if col_lyr else "",
                "source_file": _clean_cell(r_dict.get(col_sf)) if col_sf else "",
                "geom_status": (_clean_cell(r_dict.get(col_geom)) if col_geom else "") or "Polygon",
                "consistency_status": str(r_dict.get("consistency_status") or "UNIQUE"),
                "consistency_detail": str(r_dict.get("consistency_detail") or ""),
                "dup_count": int(r_dict.get("dup_count", 1) or 1),
                "file_count": int(r_dict.get("file_count", 1) or 1),
                "source_files": str(r_dict.get("source_files") or ""),
            }
            all_records.append(rec)

        # Deduplicate map_uuid: 1st occurrence keeps its map_uuid.
        # The 2nd (and subsequent) duplicate value is changed using a unique UUID for QGIS.
        import uuid
        seen_uuids = set()
        with self._get_gpkg_connection() as conn:
            cur = conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            if replace:
                cur.execute("DELETE FROM gpkg_records")
                conn.commit()
            else:
                # Replace any existing records for the same <pppmm> being imported so appending updates doesn't duplicate
                incoming_pppmms = set()
                for rec in all_records:
                    gc_v = str(rec.get("geocode") or "").strip()
                    sf_v = os.path.basename(str(rec.get("source_file") or "").strip())
                    m_sf = re.match(r"^(?:v\d+[-_])?(\d{5})(?:[_.\-\s]|$)", sf_v, re.IGNORECASE)
                    if m_sf:
                        incoming_pppmms.add(m_sf.group(1))
                    elif len(gc_v) >= 5 and gc_v[:5].isdigit() and gc_v[:5] != "00000":
                        incoming_pppmms.add(gc_v[:5])
                if incoming_pppmms:
                    p_list = sorted(incoming_pppmms)
                    for i in range(0, len(p_list), 400):
                        chunk = p_list[i : i + 400]
                        placeholders_p = ",".join(["?"] * len(chunk))
                        cur.execute(
                            f"DELETE FROM gpkg_records WHERE SUBSTR(geocode, 1, 5) IN ({placeholders_p})",
                            chunk,
                        )
                    conn.commit()

                cur.execute("SELECT DISTINCT map_uuid FROM gpkg_records WHERE map_uuid IS NOT NULL AND map_uuid != ''")
                for row in cur.fetchall():
                    u_db = str(row[0]).strip()
                    if u_db:
                        seen_uuids.add(u_db)

        for rec in all_records:
            u = str(rec.get("map_uuid") or "").strip()
            if not u or u.lower() in ("nan", "none", "null"):
                while True:
                    new_u = str(uuid.uuid4())
                    if new_u not in seen_uuids:
                        rec["map_uuid"] = new_u
                        seen_uuids.add(new_u)
                        break
            elif u in seen_uuids:
                # 2nd or subsequent duplicate value: change using unique UUID for QGIS
                while True:
                    new_u = str(uuid.uuid4())
                    if new_u not in seen_uuids:
                        rec["map_uuid"] = new_u
                        seen_uuids.add(new_u)
                        break
            else:
                seen_uuids.add(u)

        placeholders = ", ".join(["?"] * len(cols))
        insert_sql = f"INSERT INTO gpkg_records ({', '.join(cols)}) VALUES ({placeholders})"

        with self._get_gpkg_connection() as conn:
            cur = conn.cursor()
            batch_size = 5000
            total_recs = len(all_records)
            for i in range(0, total_recs, batch_size):
                batch = all_records[i : i + batch_size]
                rows_data = [[r[c] for c in cols] for r in batch]
                cur.executemany(insert_sql, rows_data)
                conn.commit()
                if progress_callback:
                    pct = 70 + int(((i + len(batch)) / total_recs) * 30)
                    if progress_callback(pct, f"Saving consolidated GPKG records ({i + len(batch):,} / {total_recs:,})...") is False:
                        break

        return len(all_records)

    def deduplicate_gpkg_map_uuids(self) -> int:
        """
        Scans gpkg_records for duplicate map_uuid values.
        The 1st occurrence keeps its original map_uuid.
        The 2nd (and subsequent) duplicate occurrences are updated with a new unique uuid.uuid4() for QGIS.
        Returns the number of records updated.
        """
        import uuid
        with self._get_gpkg_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT map_uuid, COUNT(*) as cnt
                FROM gpkg_records
                WHERE map_uuid IS NOT NULL AND map_uuid != '' AND LOWER(map_uuid) NOT IN ('nan', 'none', 'null')
                GROUP BY map_uuid
                HAVING cnt > 1
            """)
            dup_uuids = [r[0] for r in cur.fetchall()]
            if not dup_uuids:
                return 0

            # Gather all existing map_uuid values to guarantee newly generated UUIDs are 100% unique
            cur.execute("SELECT DISTINCT map_uuid FROM gpkg_records WHERE map_uuid IS NOT NULL AND map_uuid != ''")
            all_existing_uuids = {str(r[0]).strip() for r in cur.fetchall()}

            updates = []
            for u in dup_uuids:
                cur.execute("SELECT id FROM gpkg_records WHERE map_uuid = ? ORDER BY id ASC", (u,))
                rows = cur.fetchall()
                # rows[0] is the 1st occurrence -> keep original
                # rows[1:] are the 2nd and subsequent duplicates -> change to new unique UUID
                for r in rows[1:]:
                    while True:
                        new_uuid = str(uuid.uuid4())
                        if new_uuid not in all_existing_uuids:
                            all_existing_uuids.add(new_uuid)
                            updates.append((new_uuid, r[0]))
                            break

            if updates:
                cur.executemany("UPDATE gpkg_records SET map_uuid = ? WHERE id = ?", updates)
                conn.commit()

            return len(updates)

    def run_gpkg_consistency_checks(
        self,
        check_popcen: bool = True,
        city_mun_code: Optional[str] = None,
        progress_callback=None
    ) -> Dict[str, Any]:
        """
        Executes multi-file consistency, overlap, multipart, and attribute duplication analysis,
        and evaluates the 13 official GeoPackage Completeness & Consistency validation rules.
        If city_mun_code is provided (5-digit pppmm), only records belonging to that
        city/municipality are validated.
        """
        results = {
            "total_checked": 0,
            "unique_geocodes": 0,
            "cross_file_overlaps": 0,
            "multipart_geocodes": 0,
            "attribute_conflicts": 0,
            "missing_geometry": 0,
            "invalid_geocodes": 0,
            "status_level": "CLEAN",
            "passed": 0,
            "warnings": 0,
            "errors": 0,
            "pass_rate": 0.0,
            "summary": [],
            "issues_by_rule": {},
        }

        # 1. Fetch Prelim EARF records for cross-validation rule: missing_geo
        earf_rows = []
        try:
            with self._get_earf_connection() as earf_conn:
                earf_cur = earf_conn.cursor()
                if city_mun_code:
                    p_code = city_mun_code[:3] if len(city_mun_code) >= 3 else city_mun_code
                    m_code = city_mun_code[3:5] if len(city_mun_code) >= 5 else ""
                    earf_cur.execute(
                        "SELECT * FROM earf_records WHERE SUBSTR(geocode, 1, 5) = ? OR (prov = ? AND mun = ?)",
                        (city_mun_code, p_code, m_code)
                    )
                else:
                    earf_cur.execute("SELECT * FROM earf_records")
                cols = [d[0] for d in earf_cur.description]
                earf_rows = [dict(zip(cols, r)) for r in earf_cur.fetchall()]
        except Exception:
            earf_rows = []

        # 2. Fetch POPCEN records if available
        popcen_rows = []
        if check_popcen and self.is_populated():
            try:
                with self._get_connection() as pop_conn:
                    pop_cur = pop_conn.cursor()
                    if city_mun_code:
                        pop_cur.execute(
                            "SELECT * FROM popcen_records WHERE SUBSTR(geocode, 1, 5) = ?",
                            (city_mun_code,)
                        )
                    else:
                        pop_cur.execute("SELECT * FROM popcen_records")
                    cols = [d[0] for d in pop_cur.description]
                    popcen_rows = [dict(zip(cols, r)) for r in pop_cur.fetchall()]
            except Exception:
                popcen_rows = []

        with self._get_gpkg_connection() as conn:
            cur = conn.cursor()
            if city_mun_code:
                cur.execute("SELECT COUNT(*) FROM gpkg_records WHERE SUBSTR(geocode, 1, 5) = ?", (city_mun_code,))
                total = cur.fetchone()[0]
                if total == 0:
                    return results


                results["total_checked"] = total
                if progress_callback:
                    progress_callback(10, f"Evaluating consistency across {total:,} GPKG records...")

                cur.execute("SELECT * FROM gpkg_records WHERE SUBSTR(geocode, 1, 5) = ?", (city_mun_code,))
            else:
                cur.execute("SELECT COUNT(*) FROM gpkg_records")
                total = cur.fetchone()[0]
                if total == 0:
                    return results


                results["total_checked"] = total
                if progress_callback:
                    progress_callback(10, f"Evaluating consistency across {total:,} GPKG records...")

                cur.execute("SELECT * FROM gpkg_records")

            cols = [d[0] for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]

            # Run 13-rule GeoPackage validator
            val_out = run_gpkg_validations(
                gpkg_records=rows,
                earf_records=earf_rows,
                popcen_records=popcen_rows,
                progress_callback=lambda p, m: progress_callback(10 + int(p * 0.4), m) if progress_callback else None,
            )

            stats = val_out.get("stats", {})
            results["passed"] = stats.get("passed", 0)
            results["warnings"] = stats.get("warnings", 0)
            results["errors"] = stats.get("errors", 0)
            results["pass_rate"] = stats.get("pass_rate", 0.0)
            results["summary"] = val_out.get("summary", [])
            results["issues_by_rule"] = val_out.get("issues_by_rule", {})

            # 2. Count geocodes, map_uuids, and files
            import collections
            gc_map = collections.defaultdict(list)
            uuid_map = collections.defaultdict(list)
            for r in rows:
                gc = str(r.get("geocode") or "").strip()
                gc_map[gc].append(r)
                u = str(r.get("map_uuid") or r.get("uuid") or "").strip()
                if u and u.lower() not in ("nan", "none", "null"):
                    uuid_map[u].append(r)

            results["unique_geocodes"] = len([gc for gc in gc_map if gc])
            dup_uuid_count = len([u for u, rlist in uuid_map.items() if len(rlist) > 1])
            results["duplicate_map_uuids"] = dup_uuid_count

            # Attribute conflict detection
            conflict_geocodes = set()
            conflict_notes = {}
            for gc, r_list in gc_map.items():
                if len(r_list) > 1 and gc:
                    mismatches = []
                    for check_key in ["ea_type", "province", "city_mun", "barangay", "ean", "hh_count", "bldg_count"]:
                        vals = {str(r.get(check_key, "")).strip() for r in r_list if str(r.get(check_key, "")).strip() not in ("", "nan", "None")}
                        if len(vals) > 1:
                            mismatches.append(f"{check_key}: {list(vals)}")
                    if mismatches:
                        conflict_geocodes.add(gc)
                        conflict_notes[gc] = "; ".join(mismatches)

            results["attribute_conflicts"] = len(conflict_geocodes)

            # Compute updates
            updates = []
            cross_file_set = set()
            multipart_set = set()
            missing_geom_cnt = 0
            invalid_gc_cnt = 0

            row_status = val_out.get("row_status", {})
            row_notes = val_out.get("row_notes", {})

            for idx, r in enumerate(rows):
                if progress_callback and idx % 1000 == 0:
                    pct = 50 + int((idx / total) * 40)
                    if progress_callback(pct, f"Saving GPKG consistency ({idx:,} / {total:,})...") is False:
                        break
                rid = r["id"]
                gc = str(r.get("geocode") or "").strip()
                geom = str(r.get("geom_status") or "")
                matching_rows = gc_map.get(gc, [])
                dup_count = len(matching_rows)
                files = list({str(m.get("source_file") or m.get("layer_source") or "").strip() for m in matching_rows if m.get("source_file") or m.get("layer_source")})
                file_count = len(files)
                source_files_str = ", ".join(files)

                is_missing_geom = (not geom or "No Geometry" in geom or "none" in geom.lower())
                is_invalid_gc = (not gc or len(gc) < 9 or not gc.isalnum())

                details = []
                r_st = row_status.get(rid, "PASS")
                r_nt = row_notes.get(rid, "")
                if r_nt:
                    details.append(r_nt)

                m_uuid = str(r.get("map_uuid") or r.get("uuid") or "").strip()
                is_dup_uuid = bool(m_uuid and m_uuid.lower() not in ("nan", "none", "null") and len(uuid_map.get(m_uuid, [])) > 1)

                if is_invalid_gc:
                    st = "INVALID_GEOCODE"
                    details.append("Geocode is empty or malformed (<9 chars)")
                    invalid_gc_cnt += 1
                elif is_missing_geom:
                    st = "NO_GEOMETRY"
                    details.append("Feature lacks valid geometry or has empty polygon")
                    missing_geom_cnt += 1
                elif is_dup_uuid:
                    st = "DUPLICATE_MAP_UUID"
                    u_cnt = len(uuid_map[m_uuid])
                    if "dup_map_uuid" not in r_nt:
                        details.append(f"[dup_map_uuid] map_uuid '{m_uuid}' duplicated across {u_cnt} features")
                elif gc in conflict_geocodes:
                    st = "CONFLICTING_DATA"
                    details.append(f"Attribute mismatch across duplicates ({conflict_notes.get(gc, '')})")
                    if file_count > 1:
                        cross_file_set.add(gc)
                elif file_count > 1:
                    st = "CROSS_FILE_DUP"
                    details.append(f"Geocode appears in {file_count} separate files: {source_files_str}")
                    cross_file_set.add(gc)
                elif dup_count > 1:
                    st = "MULTIPART_PARTS"
                    details.append(f"Appears {dup_count} times in same file (multipart EA polygon parts)")
                    multipart_set.add(gc)
                else:
                    st = "UNIQUE" if r_st == "PASS" else r_st
                    if not details:
                        details.append("Unique single-part EA record")

                final_dt = "; ".join(details)
                updates.append((st, final_dt, dup_count, file_count, source_files_str, rid))

            results["cross_file_overlaps"] = len(cross_file_set)
            results["multipart_geocodes"] = len(multipart_set)
            results["missing_geometry"] = missing_geom_cnt
            results["invalid_geocodes"] = invalid_gc_cnt

            if results["cross_file_overlaps"] > 0 or results["attribute_conflicts"] > 0 or dup_uuid_count > 0:
                results["status_level"] = "OVERLAPS_FOUND"
            elif results["multipart_geocodes"] > 0 or missing_geom_cnt > 0 or invalid_gc_cnt > 0 or results["errors"] > 0 or results["warnings"] > 0:
                results["status_level"] = "WARNING"
            else:
                results["status_level"] = "CLEAN"

            if progress_callback:
                progress_callback(90, "Writing consistency updates to database...")

            batch_size = 5000
            for i in range(0, len(updates), batch_size):
                chunk = updates[i : i + batch_size]
                cur.executemany("""
                    UPDATE gpkg_records
                    SET consistency_status = ?,
                        consistency_detail = ?,
                        dup_count = ?,
                        file_count = ?,
                        source_files = ?
                    WHERE id = ?
                """, chunk)
                conn.commit()

        return results


    def export_gpkg_validation_excel(
        self,
        output_path: str,
        city_mun_code: Optional[str] = None,
        progress_callback=None
    ) -> str:
        """
        Runs GeoPackage validation checks and exports the official multi-sheet Excel report
        (Summary + Sheets 2–14 per validation_id) matching the Google Spreadsheet specifications.
        If city_mun_code is provided, filters records strictly to that city/municipality.
        """
        val_results = self.run_gpkg_consistency_checks(
            check_popcen=True,
            city_mun_code=city_mun_code,
            progress_callback=progress_callback
        )
        return generate_gpkg_validation_excel_report(output_path, val_results)

    def get_gpkg_uploaded_citymuns(self) -> List[Dict[str, str]]:
        """
        Retrieves the list of uploaded city/municipalities in gpkg_records.
        Returns list of dicts with:
          - 'code': 5-digit pppmm code (e.g. '80601')
          - 'pppmm': 5-digit code
          - 'prov': 3-digit province code (e.g. '806')
          - 'mun': 2-digit municipality code (e.g. '01')
          - 'name': city/municipality name (e.g. 'Tondo I and II')
          - 'clean_name': sanitized for filename (e.g. 'Tondo_I_and_II')
          - 'filename': e.g. '80601_prelimEARF_val_Tondo_I_and_II.xlsx'
          - 'display': '80601 - Tondo I and II'
        """
        if not self.is_gpkg_populated():
            return []

        with self._get_gpkg_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT DISTINCT SUBSTR(geocode, 1, 5) 
                FROM gpkg_records 
                WHERE geocode IS NOT NULL 
                  AND LENGTH(geocode) >= 8 
                  AND SUBSTR(geocode, 1, 5) != '00000'
                  AND NOT (SUBSTR(geocode, 4, 2) = '00' AND SUBSTR(geocode, 6, 3) = '000')
                ORDER BY SUBSTR(geocode, 1, 5)
            """)
            codes = [str(r[0]).strip() for r in cur.fetchall() if r[0]]

        if not codes:
            return []

        citymuns_list = []
        for pppmm in codes:
            p_str = pppmm[:3]
            m_str = pppmm[3:5]

            # 1. Check POPCEN database first (official PSGC standard naming & casing)
            mun_name = ""
            if self.is_populated():
                try:
                    with self._get_connection() as pop_conn:
                        pop_cur = pop_conn.cursor()
                        pop_cur.execute("""
                            SELECT areaname 
                            FROM popcen_records 
                            WHERE SUBSTR(geocode, 1, 5) = ? 
                              AND geographic_level LIKE '%3 - City%'
                            LIMIT 1
                        """, (pppmm,))
                        row_pop = pop_cur.fetchone()
                        if row_pop and row_pop[0]:
                            mun_name = str(row_pop[0]).strip()
                except Exception:
                    pass

            # 2. Check gpkg_records
            if not mun_name:
                with self._get_gpkg_connection() as g_conn:
                    g_cur = g_conn.cursor()
                    g_cur.execute("""
                        SELECT city_mun 
                        FROM gpkg_records 
                        WHERE SUBSTR(geocode, 1, 5) = ? 
                          AND city_mun IS NOT NULL AND TRIM(city_mun) != ''
                        LIMIT 1
                    """, (pppmm,))
                    row_g = g_cur.fetchone()
                    if row_g and row_g[0]:
                        mun_name = str(row_g[0]).strip()

            # 3. Check earf_records
            if not mun_name and self.is_earf_populated():
                try:
                    with self._get_earf_connection() as earf_conn:
                        earf_cur = earf_conn.cursor()
                        earf_cur.execute("""
                            SELECT areaname 
                            FROM earf_records 
                            WHERE prov = ? AND mun = ? 
                              AND (brgy = '000' OR SUBSTR(geocode, 6, 3) = '000')
                              AND areaname IS NOT NULL AND TRIM(areaname) != ''
                            LIMIT 1
                        """, (p_str, m_str))
                        row_earf = earf_cur.fetchone()
                        if row_earf and row_earf[0]:
                            raw_name = str(row_earf[0]).strip()
                            mun_name = raw_name.title() if raw_name.isupper() else raw_name
                except Exception:
                    pass

            if not mun_name:
                mun_name = f"CityMun_{pppmm}"

            clean_cm = re.sub(r'\s*\([^)]*\)', '', mun_name)
            clean_cm = re.sub(r'[^a-zA-Z0-9]+', '_', clean_cm).strip('_')
            if not clean_cm:
                clean_cm = f"CityMun_{pppmm}"

            filename = f"{pppmm}_prelimEARF_val_{clean_cm}.xlsx"

            citymuns_list.append({
                "code": pppmm,
                "pppmm": pppmm,
                "prov": p_str,
                "mun": m_str,
                "name": mun_name,
                "clean_name": clean_cm,
                "filename": filename,
                "display": f"{pppmm} - {mun_name}",
            })

        return citymuns_list

    def _build_gpkg_where_clause(
        self,
        search: Optional[str] = None,
        ea_type: Optional[str] = None,
        issue_filter: Optional[str] = "All Records",
    ) -> Tuple[str, List[Any]]:
        """Constructs WHERE clause and parameters for gpkg_records queries."""
        conditions = []
        params = []

        if search and search.strip():
            s = f"%{search.strip().lower()}%"
            conditions.append("""(
                LOWER(geocode) LIKE ? OR
                LOWER(name) LIKE ? OR
                LOWER(province) LIKE ? OR
                LOWER(city_mun) LIKE ? OR
                LOWER(barangay) LIKE ? OR
                LOWER(ean) LIKE ? OR
                LOWER(new_ean) LIKE ? OR
                LOWER(remarks) LIKE ? OR
                LOWER(source_file) LIKE ? OR
                LOWER(layer_source) LIKE ?
            )""")
            params.extend([s, s, s, s, s, s, s, s, s, s])

        if ea_type and ea_type != "All EA Types":
            if ea_type == "Other":
                conditions.append("UPPER(COALESCE(ea_type, '')) NOT LIKE '%RETAIN%' AND UPPER(COALESCE(ea_type, '')) NOT LIKE '%SPLIT%' AND UPPER(COALESCE(ea_type, '')) NOT LIKE '%DELIN%' AND UPPER(COALESCE(ea_type, '')) NOT LIKE '%MERG%'")
            elif ea_type == "DELINEATED":
                conditions.append("(UPPER(ea_type) LIKE '%DELIN%' OR UPPER(ea_type) LIKE '%SPLIT%')")
            else:
                conditions.append("UPPER(ea_type) LIKE ?")
                params.append(f"%{ea_type.upper()}%")

        if issue_filter and issue_filter != "All Records":
            matched_rule = next((spec["id"] for spec in GPKG_VALIDATION_SPECS if f"[{spec['id']}]" in issue_filter or issue_filter.strip().startswith(spec["id"])), None)
            if matched_rule:
                conditions.append(f"consistency_detail LIKE '%[{matched_rule}]%'")
            elif issue_filter in ("Passed (PASS)", "Unique & Clean Only"):
                conditions.append("consistency_status IN ('UNIQUE', 'PASS') AND (consistency_detail IS NULL OR consistency_detail NOT LIKE '%[%]%')")
            elif issue_filter in ("All Issues (Warnings & Errors)", "Any Issue / Duplicate"):
                conditions.append("(consistency_status NOT IN ('UNIQUE', 'PASS') OR consistency_detail LIKE '%[%]%')")
            elif issue_filter == "Cross-File Overlaps Only":
                conditions.append("consistency_status IN ('CROSS_FILE_DUP', 'CONFLICTING_DATA') AND file_count > 1")
            elif "duplicate map_uuid" in issue_filter.lower() or "dup_map_uuid" in issue_filter.lower() or issue_filter == "Duplicate map_uuid Only":
                conditions.append("(consistency_status = 'DUPLICATE_MAP_UUID' OR consistency_detail LIKE '%dup_map_uuid%' OR consistency_detail LIKE '%map_uuid%')")
            elif issue_filter == "Intra-File Multipart Only":
                conditions.append("consistency_status = 'MULTIPART_PARTS'")
            elif issue_filter == "Conflicting Data Only":
                conditions.append("consistency_status = 'CONFLICTING_DATA'")
            elif issue_filter == "Missing Geometry Only":
                conditions.append("consistency_status = 'NO_GEOMETRY'")
            elif issue_filter == "Unique & Clean Only":
                conditions.append("consistency_status = 'UNIQUE'")

        where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        return where_clause, params

    def query_gpkg_records(
        self,
        search: Optional[str] = None,
        ea_type: Optional[str] = None,
        issue_filter: Optional[str] = "All Records",
        limit: int = 1000,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """Queries gpkg_records with search, EA type, issue filter, and pagination."""
        where_clause, params = self._build_gpkg_where_clause(
            search=search,
            ea_type=ea_type,
            issue_filter=issue_filter,
        )

        count_sql = f"SELECT COUNT(*) FROM gpkg_records {where_clause}"
        select_sql = f"""
            SELECT * FROM gpkg_records
            {where_clause}
            ORDER BY id ASC
            LIMIT ? OFFSET ?
        """

        with self._get_gpkg_connection() as conn:
            cur = conn.cursor()
            cur.execute(count_sql, params)
            total_count = cur.fetchone()[0]

            cur.execute(select_sql, params + [limit, offset])
            rows = [dict(r) for r in cur.fetchall()]

        return rows, total_count

    def query_all_gpkg_ids_and_geocodes(
        self,
        search: Optional[str] = None,
        ea_type: Optional[str] = None,
        issue_filter: Optional[str] = "All Records",
    ) -> List[Tuple[int, str]]:
        """Returns all (id, geocode) tuples matching current filters across the entire gpkg_records table."""
        where_clause, params = self._build_gpkg_where_clause(
            search=search,
            ea_type=ea_type,
            issue_filter=issue_filter,
        )
        sql = f"SELECT id, COALESCE(geocode, '') FROM gpkg_records {where_clause} ORDER BY id ASC"
        with self._get_gpkg_connection() as conn:
            cur = conn.cursor()
            cur.execute(sql, params)
            return [(r[0], str(r[1]).strip()) for r in cur.fetchall()]

    def get_gpkg_geocodes_by_ids(self, ids: List[int]) -> List[str]:
        """Fetches distinct geocodes for specific gpkg_record IDs."""
        if not ids:
            return []
        geocodes = set()
        with self._get_gpkg_connection() as conn:
            cur = conn.cursor()
            for i in range(0, len(ids), 900):
                chunk = ids[i : i + 900]
                placeholders = ",".join(["?"] * len(chunk))
                cur.execute(f"SELECT DISTINCT geocode FROM gpkg_records WHERE id IN ({placeholders}) AND geocode IS NOT NULL", chunk)
                for r in cur.fetchall():
                    if r[0] and str(r[0]).strip():
                        geocodes.add(str(r[0]).strip())
        return list(geocodes)

    def get_gpkg_kpis(self) -> Dict[str, Any]:
        """Calculates KPI summary values from gpkg_records."""
        kpis = {
            "total_files": 0,
            "total_features": 0,
            "polygons": 0,
            "unique_geocodes": 0,
            "duplicate_geocodes": 0,
            "cross_file_overlaps": 0,
            "retained": 0,
            "split": 0,
            "merged": 0,
            "consistency_label": "Pending Check",
            "consistency_color": "#64748b",
            "attribute_conflicts": 0,
            "multipart_geocodes": 0,
            "missing_geometry": 0,
            "invalid_geocodes": 0,
        }

        try:
            with self._get_gpkg_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM gpkg_records")
                kpis["total_features"] = cur.fetchone()[0]
                if kpis["total_features"] == 0:
                    return kpis

                cur.execute("SELECT COUNT(DISTINCT source_file) FROM gpkg_records WHERE source_file IS NOT NULL AND source_file != ''")
                kpis["total_files"] = cur.fetchone()[0]
                if kpis["total_files"] == 0:
                    cur.execute("SELECT COUNT(DISTINCT layer_source) FROM gpkg_records WHERE layer_source IS NOT NULL AND layer_source != ''")
                    kpis["total_files"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM gpkg_records WHERE geom_status LIKE '%Polygon%'")
                kpis["polygons"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(DISTINCT geocode) FROM gpkg_records WHERE geocode IS NOT NULL AND geocode != ''")
                kpis["unique_geocodes"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(DISTINCT geocode) FROM gpkg_records WHERE dup_count > 1 AND geocode IS NOT NULL AND geocode != ''")
                kpis["duplicate_geocodes"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(DISTINCT geocode) FROM gpkg_records WHERE consistency_status IN ('CROSS_FILE_DUP', 'CONFLICTING_DATA') AND file_count > 1")
                kpis["cross_file_overlaps"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM gpkg_records WHERE UPPER(ea_type) LIKE '%RETAIN%'")
                kpis["retained"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM gpkg_records WHERE (UPPER(ea_type) LIKE '%SPLIT%' OR UPPER(ea_type) LIKE '%DELIN%')")
                kpis["split"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM gpkg_records WHERE UPPER(ea_type) LIKE '%MERG%'")
                kpis["merged"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(DISTINCT geocode) FROM gpkg_records WHERE consistency_status = 'CONFLICTING_DATA'")
                kpis["attribute_conflicts"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(DISTINCT geocode) FROM gpkg_records WHERE consistency_status = 'MULTIPART_PARTS'")
                kpis["multipart_geocodes"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM gpkg_records WHERE consistency_status = 'NO_GEOMETRY'")
                kpis["missing_geometry"] = cur.fetchone()[0]

                cur.execute("SELECT COUNT(*) FROM gpkg_records WHERE consistency_status = 'INVALID_GEOCODE'")
                kpis["invalid_geocodes"] = cur.fetchone()[0]

                if kpis["cross_file_overlaps"] > 0:
                    kpis["consistency_label"] = f"{kpis['cross_file_overlaps']} Overlaps"
                    kpis["consistency_color"] = "#dc2626"
                elif kpis["attribute_conflicts"] > 0:
                    kpis["consistency_label"] = f"{kpis['attribute_conflicts']} Conflicts"
                    kpis["consistency_color"] = "#ea580c"
                elif kpis["multipart_geocodes"] > 0:
                    kpis["consistency_label"] = f"{kpis['multipart_geocodes']} Multiparts"
                    kpis["consistency_color"] = "#0284c7"
                elif kpis["missing_geometry"] > 0 or kpis["invalid_geocodes"] > 0:
                    kpis["consistency_label"] = "Geom/Code Err"
                    kpis["consistency_color"] = "#dc2626"
                else:
                    kpis["consistency_label"] = "100% Clean"
                    kpis["consistency_color"] = "#15803d"

        except Exception:
            pass

        return kpis

    def export_filtered_gpkg_to_csv(
        self,
        out_csv: str,
        search: Optional[str] = None,
        ea_type: Optional[str] = None,
        issue_filter: Optional[str] = "All Records",
    ):
        """Streams filtered GPKG records to CSV."""
        rows, _ = self.query_gpkg_records(
            search=search,
            ea_type=ea_type,
            issue_filter=issue_filter,
            limit=1000000,
            offset=0,
        )
        if rows:
            df = pd.DataFrame(rows)
            drop_cols = [c for c in ["id", "fid", "created_at", "geom", "source_files"] if c in df.columns]
            if drop_cols:
                df = df.drop(columns=drop_cols)
            df.to_csv(out_csv, index=False, encoding="utf-8")




    # ----------------------------------------------------------------------
    # Reconciled Matched Records Methods
    # ----------------------------------------------------------------------
    def matched_record_count(self) -> int:
        """Returns the total number of records currently in matched_records."""
        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM matched_records")
                return cur.fetchone()[0]
        except Exception:
            return 0

    def is_matched_populated(self) -> bool:
        return self.matched_record_count() > 0

    def clear_matched_records(self):
        """Clears all records from matched_records."""
        conn = self._get_connection()
        try:
            conn.execute("DELETE FROM matched_records")
            conn.commit()
            old_iso = conn.isolation_level
            conn.isolation_level = None
            conn.execute("VACUUM")
            conn.isolation_level = old_iso
        finally:
            conn.close()



    def store_matched_records(self, df_or_records, replace: bool = True, progress_callback=None) -> int:
        """
        Stores matched outer-join reconciliation records into SQLite.
        Supports either a pandas DataFrame or list of dicts.
        Computes 'recoded_ean' per Barangay adhering to PSA EARF rules.
        """
        if isinstance(df_or_records, pd.DataFrame):
            records = df_or_records.to_dict(orient="records")
        elif isinstance(df_or_records, list):
            records = df_or_records
        else:
            return 0

        if not records:
            return 0

        # Option A: Exclude non-EA summary header rows
        records = [r for r in records if not is_summary_header_record(r)]
        if not records:
            return 0

        # Compute Recoded Enumeration Area (Column 22) per Barangay
        compute_recoded_enumeration_areas(records)

        # Audit consistency flags (FLAG-01 to FLAG-05)
        audit_matched_flags(records)

        cols = [
            "geocode", "geographic_name", "geographic_level", "region_code", "province_code",
            "city_mun_code", "barangay_code", "ean", "no_of_eas", "areaname",
            "household_population", "no_of_households", "ea_subject_for_delineation",
            "ea_subject_for_merging", "popcen_remarks",
            "new_enumeration_area_code", "household_count", "building_count",
            "ea_type", "source_year", "earf_remarks", "recoded_ean",
            "match_status", "in_popcen", "in_earf", "in_gpkg",
            "popcen_households", "earf_households", "household_diff",
            "earf_household_count", "earf_building_count",
            "popcen_delineation", "popcen_merging", "popcen_gap_overlap",
            "new_ean", "is_reset", "ea_lifecycle", "remarks",
            "gpkg_layers", "has_geometry", "geom_type",
            "gpkg_hh_count", "gpkg_bldg_count",
            "validation_flags", "flag_notes"
        ]

        insert_sql = f"""
        INSERT INTO matched_records ({', '.join(cols)})
        VALUES ({', '.join(['?'] * len(cols))})
        """

        with self._get_connection() as conn:
            cur = conn.cursor()
            if replace:
                cur.execute("DELETE FROM matched_records")
                conn.commit()

            batch_size = 5000
            total = len(records)
            for i in range(0, total, batch_size):
                batch = records[i : i + batch_size]
                rows_data = []
                for r in batch:
                    row_vals = []
                    for c in cols:
                        v = r.get(c, "")
                        if (v is None or v == "") and c == "new_enumeration_area_code":
                            v = r.get("new_ean", "")
                        elif (v is None or v == "") and c == "new_ean":
                            v = r.get("new_enumeration_area_code", "")
                        elif (v is None or v == "") and c == "household_count":
                            v = r.get("earf_household_count") or r.get("earf_households", "")
                        elif (v is None or v == "") and c == "earf_household_count":
                            v = r.get("household_count", "")
                        elif (v is None or v == "") and c == "building_count":
                            v = r.get("earf_building_count", "")
                        elif (v is None or v == "") and c == "earf_building_count":
                            v = r.get("building_count", "")
                        elif (v is None or v == "") and c == "popcen_remarks":
                            v = r.get("remarks", "")
                        elif (v is None or v == "") and c == "earf_remarks":
                            v = r.get("remarks", "")
                        elif (v is None or v == "") and c == "no_of_households":
                            v = r.get("popcen_households", "")
                        elif (v is None or v == "") and c == "ea_subject_for_delineation":
                            v = r.get("popcen_delineation", "")
                        elif (v is None or v == "") and c == "ea_subject_for_merging":
                            v = r.get("popcen_merging", "")

                        if v is None or (isinstance(v, float) and pd.isna(v)):
                            v = ""
                        elif isinstance(v, (int, float)):
                            v = str(v)
                            if v.endswith(".0"):
                                v = v[:-2]
                        row_vals.append(v)
                    rows_data.append(row_vals)

                cur.executemany(insert_sql, rows_data)
                conn.commit()
                if progress_callback:
                    pct = int(((i + len(batch)) / total) * 100)
                    progress_callback(pct, f"Saving matched records ({i + len(batch):,} / {total:,})...")

        return len(records)

    def get_uploaded_citymuns(self) -> List[Dict[str, str]]:
        """
        Returns a sorted list of unique city/municipalities uploaded in the database
        (from earf_records and gpkg_records).
        Each entry has 'code' (5-digit code), 'name' (e.g. 'Bugasong'), and 'display' ('00604 - Bugasong').
        """
        codes = set()
        if self.is_earf_populated():
            with self._get_earf_connection() as conn:
                cur = conn.cursor()
                cur.execute("""
                    SELECT DISTINCT SUBSTR(geocode, 1, 5) 
                    FROM earf_records 
                    WHERE geocode IS NOT NULL 
                      AND LENGTH(geocode) = 14 
                      AND SUBSTR(geocode, 1, 5) != '00000'
                      AND NOT (SUBSTR(geocode, 4, 2) = '00' AND SUBSTR(geocode, 6, 3) = '000')
                """)
                for r in cur.fetchall():
                    c = str(r[0]).strip()
                    if len(c) == 5 and c.isdigit() and c != "00000":
                        codes.add(c)

        if self.is_gpkg_populated():
            with self._get_gpkg_connection() as conn:
                cur = conn.cursor()
                cur.execute("""
                    SELECT DISTINCT SUBSTR(geocode, 1, 5) 
                    FROM gpkg_records 
                    WHERE geocode IS NOT NULL 
                      AND LENGTH(geocode) = 14 
                      AND SUBSTR(geocode, 1, 5) != '00000'
                      AND NOT (SUBSTR(geocode, 4, 2) = '00' AND SUBSTR(geocode, 6, 3) = '000')
                """)
                for r in cur.fetchall():
                    c = str(r[0]).strip()
                    if len(c) == 5 and c.isdigit() and c != "00000":
                        codes.add(c)

        if not codes:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("""
                    SELECT DISTINCT SUBSTR(geocode, 1, 5) 
                    FROM matched_records 
                    WHERE geocode IS NOT NULL 
                      AND LENGTH(geocode) >= 8 
                      AND SUBSTR(geocode, 1, 5) != '00000'
                      AND NOT (SUBSTR(geocode, 4, 2) = '00' AND SUBSTR(geocode, 6, 3) = '000')
                """)
                for r in cur.fetchall():
                    c = str(r[0]).strip()
                    if len(c) == 5 and c.isdigit() and c != "00000":
                        codes.add(c)

        if not codes:
            return []

        names_map = {}
        with self._get_connection() as conn:
            cur = conn.cursor()
            placeholders = ','.join('?' for _ in codes)
            cur.execute(f"""
                SELECT DISTINCT SUBSTR(geocode, 1, 5), areaname 
                FROM popcen_records 
                WHERE geographic_level LIKE '%3 - City%' 
                  AND SUBSTR(geocode, 1, 5) IN ({placeholders})
            """, list(codes))
            for c_code, c_name in cur.fetchall():
                names_map[str(c_code).strip()] = str(c_name).strip()

        missing_codes = [c for c in codes if c not in names_map]
        if missing_codes and self.is_gpkg_populated():
            with self._get_gpkg_connection() as conn:
                cur = conn.cursor()
                for c in missing_codes:
                    cur.execute("""
                        SELECT city_mun, province 
                        FROM gpkg_records 
                        WHERE SUBSTR(geocode, 1, 5) = ? 
                          AND city_mun IS NOT NULL AND city_mun != '' 
                        LIMIT 1
                    """, (c,))
                    row = cur.fetchone()
                    if row and row[0]:
                        names_map[c] = str(row[0]).strip()

        missing_codes = [c for c in codes if c not in names_map]
        if missing_codes and self.is_earf_populated():
            with self._get_earf_connection() as conn:
                cur = conn.cursor()
                for c in missing_codes:
                    cur.execute("""
                        SELECT areaname 
                        FROM earf_records 
                        WHERE (SUBSTR(geocode, 1, 5) = ? OR (prov = ? AND mun = ?))
                          AND (brgy = '000' OR SUBSTR(geocode, 6, 3) = '000')
                          AND areaname IS NOT NULL AND TRIM(areaname) != '' 
                        LIMIT 1
                    """, (c, c[:3], c[3:5]))
                    row = cur.fetchone()
                    if row and row[0]:
                        names_map[c] = str(row[0]).strip()

        result = []
        for c in sorted(list(codes)):
            c_name = names_map.get(c, f"City/Mun {c}")
            result.append({
                "code": c,
                "name": c_name,
                "display": f"{c} - {c_name}"
            })
        return result

    def get_processed_citymuns(self) -> List[Dict[str, str]]:
        """
        Returns a sorted list of unique city/municipalities that have already been
        processed/matched in matched_records.
        Each entry has 'code' (5-digit code), 'name' (e.g. 'Bugasong'), and 'display' ('00604 - Bugasong').
        """
        codes = set()
        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT DISTINCT SUBSTR(geocode, 1, 5) 
                FROM matched_records 
                WHERE geocode IS NOT NULL 
                  AND LENGTH(geocode) >= 8 
                  AND SUBSTR(geocode, 1, 5) != '00000'
                  AND NOT (SUBSTR(geocode, 4, 2) = '00' AND SUBSTR(geocode, 6, 3) = '000')
            """)
            for r in cur.fetchall():
                c = str(r[0]).strip()
                if len(c) == 5 and c.isdigit() and c != "00000":
                    codes.add(c)

        if not codes:
            return []

        names_map = {}
        with self._get_connection() as conn:
            cur = conn.cursor()
            placeholders = ','.join('?' for _ in codes)
            cur.execute(f"""
                SELECT DISTINCT SUBSTR(geocode, 1, 5), areaname 
                FROM popcen_records 
                WHERE (geographic_level LIKE '%3%' OR geographic_level LIKE '%City%' OR geographic_level LIKE '%Mun%') 
                  AND SUBSTR(geocode, 1, 5) IN ({placeholders})
            """, list(codes))
            for c_code, c_name in cur.fetchall():
                if is_valid_mun_name(c_name):
                    names_map[str(c_code).strip()] = str(c_name).strip()

        result = []
        for c in sorted(list(codes)):
            c_name = names_map.get(c)
            if not is_valid_mun_name(c_name):
                h = self.get_citymun_hierarchy(c)
                c_name = h.get("city_mun")
            if not is_valid_mun_name(c_name):
                c_name = f"City/Mun {c}"
            result.append({
                "code": c,
                "name": c_name,
                "display": f"{c} - {c_name}"
            })
        return result

    def get_citymun_hierarchy(self, city_mun_code: str) -> Dict[str, str]:
        """
        Resolves the geographic hierarchy (Region, Province, City/Municipality names and codes)
        for a 5-digit city/municipality code across gpkg_records, popcen_records, and earf_records.
        Guarantees that city_mun is never an EA label (e.g. 'EA 000000').
        """
        cm_code = str(city_mun_code or "").strip()
        cm_5 = cm_code[:5] if len(cm_code) >= 5 else cm_code
        reg_name, prov_name, mun_name = "", "", ""
        reg_code, prov_code = "", ""

        # 1. Check gpkg_records
        if self.is_gpkg_populated():
            try:
                with self._get_gpkg_connection() as conn:
                    cur = conn.cursor()
                    cur.execute("""
                        SELECT region, province, city_mun 
                        FROM gpkg_records 
                        WHERE (SUBSTR(geocode, 1, 5) = ? OR SUBSTR(geocode, 1, 6) = ?)
                          AND region IS NOT NULL AND region != '' 
                          AND province IS NOT NULL AND province != '' 
                          AND city_mun IS NOT NULL AND city_mun != '' 
                        LIMIT 1
                    """, (cm_5, cm_code))
                    row = cur.fetchone()
                    if row:
                        if not reg_name and str(row[0] or "").strip(): reg_name = str(row[0]).strip()
                        if not prov_name and str(row[1] or "").strip(): prov_name = str(row[1]).strip()
                        cand = str(row[2] or "").strip()
                        if is_valid_mun_name(cand): mun_name = cand
            except Exception:
                pass

        # 2. Check popcen_records (Level 3 City/Municipality)
        if (not reg_name or not prov_name or not mun_name) and self.is_populated():
            try:
                with self._get_connection() as conn:
                    cur = conn.cursor()
                    cur.execute("""
                        SELECT region_code, province_code, city_mun_code, areaname, geographic_name 
                        FROM popcen_records 
                        WHERE (SUBSTR(geocode, 1, 5) = ? OR (province_code = ? AND city_mun_code = ?))
                          AND (geographic_level LIKE '%3%' OR geographic_level LIKE '%City%' OR geographic_level LIKE '%Mun%')
                        LIMIT 1
                    """, (cm_5, cm_5[:3], cm_5[3:5]))
                    p_row = cur.fetchone()
                    if p_row:
                        cand = str(p_row[4] or p_row[3] or "").strip()
                        if is_valid_mun_name(cand):
                            mun_name = cand
                        reg_code = str(p_row[0] or "").strip()
                        prov_code = str(p_row[1] or "").strip()
            except Exception:
                pass

        # 3. Check earf_records for source_file naming pattern (e.g. 05418_earf_San_Simon.xlsx)
        if (not mun_name or not is_valid_mun_name(mun_name)) and self.is_earf_populated():
            try:
                with self._get_earf_connection() as conn:
                    cur = conn.cursor()
                    cur.execute("""
                        SELECT source_file 
                        FROM earf_records 
                        WHERE (SUBSTR(geocode, 1, 5) = ? OR (prov = ? AND mun = ?))
                          AND source_file IS NOT NULL AND source_file != '' 
                        LIMIT 1
                    """, (cm_5, cm_5[:3], cm_5[3:5]))
                    sf_row = cur.fetchone()
                    if sf_row and sf_row[0]:
                        sf_base = os.path.basename(sf_row[0])
                        m_sf = re.search(r"^\d{3}(\d{2})_earf_(.+?)(?:\.[^.]+)?$", sf_base, re.IGNORECASE)
                        if m_sf:
                            f_mun = m_sf.group(2).replace("_", " ").strip()
                            if is_valid_mun_name(f_mun):
                                mun_name = f_mun
                            real_p = sf_base[:5]
                            if real_p.isdigit() and self.is_populated():
                                with self._get_connection() as pconn:
                                    pcur = pconn.cursor()
                                    pcur.execute("""
                                        SELECT region_code, province_code, areaname 
                                        FROM popcen_records 
                                        WHERE SUBSTR(geocode, 1, 5) = ? 
                                          AND (geographic_level LIKE '%3%' OR geographic_level LIKE '%City%' OR geographic_level LIKE '%Mun%')
                                        LIMIT 1
                                    """, (real_p,))
                                    pr = pcur.fetchone()
                                    if pr:
                                        if is_valid_mun_name(pr[2]):
                                            mun_name = str(pr[2]).strip()
                                        if not prov_code: prov_code = str(pr[1] or "").strip()
                                        if not reg_code: reg_code = str(pr[0] or "").strip()
            except Exception:
                pass

        # 4. Check earf_records (Level 3 or Barangay 000 summary record)
        if (not reg_name or not prov_name or not mun_name) and self.is_earf_populated():
            try:
                with self._get_earf_connection() as conn:
                    cur = conn.cursor()
                    cur.execute("""
                        SELECT areaname 
                        FROM earf_records 
                        WHERE (SUBSTR(geocode, 1, 5) = ? OR (prov = ? AND mun = ?))
                          AND (brgy = '000' OR SUBSTR(geocode, 6, 3) = '000')
                          AND areaname IS NOT NULL AND TRIM(areaname) != '' 
                        LIMIT 1
                    """, (cm_5, cm_5[:3], cm_5[3:5]))
                    e_row = cur.fetchone()
                    if e_row and is_valid_mun_name(e_row[0]):
                        mun_name = str(e_row[0]).strip()
            except Exception:
                pass

        # 5. Check region and province names from popcen_records if codes are known
        if self.is_populated():
            try:
                with self._get_connection() as conn:
                    cur = conn.cursor()
                    if reg_code and not reg_name:
                        cur.execute("SELECT areaname FROM popcen_records WHERE geographic_level LIKE '%1 - Region%' AND region_code = ? LIMIT 1", (reg_code,))
                        r_res = cur.fetchone()
                        if r_res:
                            reg_name = str(r_res[0] or "").strip()
                    if prov_code and not prov_name:
                        cur.execute("SELECT areaname FROM popcen_records WHERE geographic_level LIKE '%2 - Prov%' AND province_code = ? LIMIT 1", (prov_code,))
                        pr_res = cur.fetchone()
                        if pr_res:
                            prov_name = str(pr_res[0] or "").strip()
            except Exception:
                pass

        # 6. Fallback ensuring no EA string ever leaks as municipality name
        if not is_valid_mun_name(mun_name):
            mun_name = f"City/Mun {cm_5}"

        return {
            "region": reg_name,
            "province": prov_name,
            "city_mun": mun_name,
            "region_code": reg_code,
            "province_code": prov_code,
            "city_mun_code": cm_5,
        }

    def _get_root_subfolders_tree(self, root_dir: str) -> List[Tuple[str, str, str, str, List[str], bool]]:
        """
        Indexes all subfolders under root_dir to allow rapid searching across all municipalities
        without repeatedly walking the file system. Cached in memory.
        Returns list of tuples: (dirpath, folder_name, parent_name, grandparent_name, filenames, is_leaf).
        """
        if not root_dir or not os.path.exists(root_dir) or not os.path.isdir(root_dir):
            return []

        norm_root = os.path.normcase(os.path.abspath(root_dir))
        try:
            mtime = os.path.getmtime(root_dir)
        except Exception:
            mtime = 0

        cached = getattr(self, "_root_subfolders_tree_cache", None)
        if cached and cached.get("root") == norm_root and cached.get("mtime") == mtime:
            return cached.get("tree", [])

        tree = []
        for dirpath, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = [d for d in dirnames if not d.startswith('.') and not d.startswith('_') and not is_version_dir(d)]
            if os.path.abspath(dirpath) == os.path.abspath(root_dir):
                continue
            folder_name = os.path.basename(dirpath)
            parent_dir = os.path.dirname(dirpath)
            parent_name = os.path.basename(parent_dir) if parent_dir != root_dir else ""
            gp_dir = os.path.dirname(parent_dir) if parent_dir != root_dir else ""
            gp_name = os.path.basename(gp_dir) if gp_dir != root_dir else ""
            is_leaf = len(dirnames) == 0
            tree.append((dirpath, folder_name, parent_name, gp_name, filenames, is_leaf))

        self._root_subfolders_tree_cache = {
            "root": norm_root,
            "mtime": mtime,
            "tree": tree,
        }
        return tree

    def find_subfolder_for_citymun(self, root_dir: str, city_mun_code: str, hier: Optional[Dict[str, str]] = None) -> Optional[str]:
        """
        Searches root_dir recursively for an existing subfolder matching the given city/municipality
        by name or 5-digit code. Does NOT create any new directories.
        Returns the absolute path to the matching existing subfolder, or None if not found.
        """
        if not root_dir or not os.path.exists(root_dir) or not os.path.isdir(root_dir):
            return None

        if not hier:
            hier = self.get_citymun_hierarchy(city_mun_code)
        mun_name = hier.get("city_mun", "")
        prov_name = hier.get("province", "")
        reg_name = hier.get("region", "")
        reg_code = str(hier.get("region_code", "") or "").strip().zfill(2) if hier.get("region_code") else ""
        pppmm = str(city_mun_code)[:5] if len(str(city_mun_code)) >= 5 else str(city_mun_code)
        if not reg_name and reg_code:
            _REG_CODE_MAP = {
                "01": "Region I (Ilocos Region)",
                "02": "Region II (Cagayan Valley)",
                "03": "Region III (Central Luzon)",
                "04": "Region IV-A (CALABARZON)",
                "05": "Region V (Bicol Region)",
                "06": "Region VI (Western Visayas)",
                "07": "Region VII (Central Visayas)",
                "08": "Region VIII (Eastern Visayas)",
                "09": "Region IX (Zamboanga Peninsula)",
                "10": "Region X (Northern Mindanao)",
                "11": "Region XI (Davao Region)",
                "12": "Region XII (SOCCSKSARGEN)",
                "13": "National Capital Region (NCR)",
                "14": "Cordillera Administrative Region (CAR)",
                "16": "Region XIII (Caraga)",
                "17": "MIMAROPA Region",
                "18": "Negros Islands Region (NIR)",
                "19": "Bangsamoro Autonomous Region in Muslim Mindanao (BARMM)",
            }
            reg_name = _REG_CODE_MAP.get(reg_code, "")
        is_ncr = (reg_code == "13") or ("ncr" in reg_name.lower()) or ("national capital" in reg_name.lower()) or ("manila" in prov_name.lower())

        def _norm_mun_exact(s: str) -> str:
            txt = str(s or "").strip().lower()
            txt = re.sub(r"^\d{5}\s*[-_.\s]*", "", txt)
            txt = re.sub(r"\s*\([^)]*\)", "", txt)
            txt = re.sub(r"^(?:city\s+of|municipality\s+of)\s+", "", txt)
            txt = re.sub(r"\s+(?:city|municipality)$", "", txt)
            return _clean_hier_name(txt)

        target_mun_clean = _clean_hier_name(mun_name)
        target_mun_norm = _norm_mun_exact(mun_name)

        # Fast-path: check cached subfolder_path in dashboard_monitoring_records before walking root_dir
        try:
            norm_root = os.path.normcase(os.path.abspath(root_dir))
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT subfolder_path FROM dashboard_monitoring_records WHERE (city_mun_code = ? OR pppmm = ?) AND subfolder_path IS NOT NULL AND subfolder_path != '' LIMIT 1",
                    (pppmm, pppmm),
                )
                row = cur.fetchone()
                if row and row[0]:
                    cached_path = str(row[0]).strip()
                    if os.path.normcase(os.path.abspath(cached_path)).startswith(norm_root) and os.path.isdir(cached_path):
                        c_base = os.path.basename(cached_path)
                        c_parent = os.path.basename(os.path.dirname(cached_path))
                        c_norm = _norm_mun_exact(c_base)
                        name_ok = (pppmm and re.search(rf"(?<!\d){re.escape(pppmm)}(?!\d)", c_base)) or (
                            target_mun_norm and c_norm == target_mun_norm
                        )
                        prov_ok = (not prov_name) or _match_hier_names(c_parent, prov_name) or (reg_name and _match_hier_names(c_parent, reg_name))
                        reg_ok = (not reg_name) or _match_hier_names(cached_path, reg_name)
                        if name_ok and prov_ok and reg_ok:
                            return cached_path
        except Exception:
            pass

        tree = self._get_root_subfolders_tree(root_dir)
        exact_clean_count = (
            sum(1 for _, fn, _, _, _, is_l in tree if is_l and _clean_hier_name(fn) == target_mun_clean)
            if target_mun_clean
            else 0
        )
        best_match = None
        best_score = 0

        for dirpath, folder_name, parent_name, gp_name, filenames, is_leaf in tree:
            score = 0
            is_unique_exact = False

            # 1. 5-digit code match in folder name (e.g. '01915 - San Pedro', '01915_san_pedro', '01915')
            if pppmm and re.search(rf"(?<!\d){re.escape(pppmm)}(?!\d)", folder_name):
                score += 100
                if folder_name.startswith(pppmm):
                    score += 20

            # 2. Exact / normalized City or Municipality name match (no loose substring matching)
            if mun_name:
                fn_clean = _clean_hier_name(folder_name)
                fn_norm = _norm_mun_exact(folder_name)
                if fn_clean and fn_clean == target_mun_clean:
                    score += 140
                    if is_leaf and exact_clean_count == 1:
                        is_unique_exact = True
                elif fn_norm and target_mun_norm and fn_norm == target_mun_norm:
                    score += 120

            # 3. Tie-breaker only when folder already matched by code or exact name
            if score > 0 and pppmm and any(f.startswith(f"{pppmm}_") or f.startswith(f"{pppmm}.") for f in filenames):
                score += 10

            if score > 0:
                if prov_name and parent_name:
                    parent_is_ncr_district = is_ncr and bool(re.match(r"^ncr(\s+[ivx\d]+)?$", parent_name.strip().lower()))
                    if _match_hier_names(parent_name, prov_name) or parent_is_ncr_district:
                        score += 40
                    elif not is_unique_exact and not (reg_name and _match_hier_names(parent_name, reg_name)):
                        score -= 80
                if reg_name:
                    top_dir = os.path.relpath(dirpath, root_dir).split(os.sep)[0]
                    if _match_hier_names(gp_name, reg_name) or _match_hier_names(top_dir, reg_name):
                        score += 40
                    elif not is_unique_exact and any(kw in top_dir.lower() for kw in ("region", "ncr", "car", "barmm")):
                        score -= 40
                if is_leaf:
                    score += 15

                if score > best_score:
                    best_score = score
                    best_match = dirpath

        if best_score >= 80:
            return best_match

        return None

    def resolve_final_export_subfolder(self, root_dir: str, city_mun_code: str) -> Tuple[Optional[str], Dict[str, str]]:
        """
        Locates the specific City/Municipality subfolder under root_dir by searching
        for the city/mun name or 5-digit code dynamically across existing subfolders.
        Does NOT create any new directories.
        """
        hier = self.get_citymun_hierarchy(city_mun_code)
        if not root_dir or not os.path.exists(root_dir):
            return None, hier

        matched = self.find_subfolder_for_citymun(root_dir, city_mun_code, hier)
        return matched, hier

    @staticmethod
    def get_canonical_folder_structure() -> Dict[str, Dict[str, List[str]]]:
        """Loads the canonical PSA Region / Province / City-Municipality folder structure JSON."""
        import json
        json_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data",
            "final_export_folder_structure.json",
        )
        if not os.path.isfile(json_path):
            raise FileNotFoundError(f"Canonical folder structure template not found: {json_path}")
        with open(json_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def create_canonical_folder_structure(self, target_root: str) -> Dict[str, int]:
        """
        Creates the complete canonical PSA Region / Province / City-Municipality
        folder structure inside `target_root`, preserving any existing folders/files.
        Returns summary counts of regions, provinces, city/muns, newly created, and already existing folders.
        """
        if not target_root:
            raise ValueError("Target root directory is empty.")

        structure = self.get_canonical_folder_structure()
        os.makedirs(target_root, exist_ok=True)

        regions_total = 0
        provinces_total = 0
        citymuns_total = 0
        created_count = 0
        existing_count = 0

        for reg_name, prov_map in structure.items():
            regions_total += 1
            reg_path = os.path.join(target_root, reg_name)
            if not os.path.isdir(reg_path):
                os.makedirs(reg_path, exist_ok=True)
                created_count += 1
            else:
                existing_count += 1

            for prov_name, mun_list in prov_map.items():
                provinces_total += 1
                prov_path = os.path.join(reg_path, prov_name)
                if not os.path.isdir(prov_path):
                    os.makedirs(prov_path, exist_ok=True)
                    created_count += 1
                else:
                    existing_count += 1

                for mun_name in mun_list:
                    citymuns_total += 1
                    mun_path = os.path.join(prov_path, mun_name)
                    if not os.path.isdir(mun_path):
                        os.makedirs(mun_path, exist_ok=True)
                        created_count += 1
                    else:
                        existing_count += 1

        self._root_subfolders_tree_cache = None
        return {
            "regions": regions_total,
            "provinces": provinces_total,
            "citymuns": citymuns_total,
            "created": created_count,
            "existing": existing_count,
        }

    def query_matched_records(
        self,
        search: Optional[str] = None,
        status: Optional[str] = None,
        ea_lifecycle: Optional[str] = None,
        flag_filter: Optional[str] = None,
        discrepancy_only: bool = False,
        city_mun: Optional[str] = None,
        limit: int = 1000,
        offset: int = 0,
    ) -> Tuple[List[Dict[str, Any]], int]:
        """
        Queries matched reconciliation records with search, filters, pagination, and total count.
        """
        conditions = []
        params = []

        if search and search.strip():
            s = f"%{search.strip().lower()}%"
            conditions.append("""(
                LOWER(areaname) LIKE ? OR
                LOWER(geographic_name) LIKE ? OR
                geocode LIKE ? OR
                ean LIKE ? OR
                new_ean LIKE ? OR
                new_enumeration_area_code LIKE ? OR
                recoded_ean LIKE ? OR
                LOWER(ea_type) LIKE ? OR
                LOWER(remarks) LIKE ? OR
                LOWER(popcen_remarks) LIKE ? OR
                LOWER(earf_remarks) LIKE ?
            )""")
            params.extend([s] * 11)

        if status and status != "All Records":
            if status == "Discrepancies Only":
                conditions.append("match_status != 'MATCHED_ALL'")
            else:
                conditions.append("match_status = ?")
                params.append(status)

        # Option A: Exclude non-EA summary header rows
        conditions.append("NOT (geocode LIKE '%00000000' OR (geocode LIKE '%000000' AND in_popcen = 0 AND has_geometry = 0 AND (new_enumeration_area_code = '' OR new_enumeration_area_code = '000000' OR new_enumeration_area_code IS NULL) AND (household_count = '' OR household_count IS NULL) AND (building_count = '' OR building_count IS NULL)))")

        if ea_lifecycle and ea_lifecycle != "All EA Types":
            if ea_lifecycle == "Retained Only":
                conditions.append("(UPPER(ea_lifecycle) = 'RETAINED' OR UPPER(ea_type) LIKE '%RETAIN%')")
            elif ea_lifecycle in ("Delineated / Split Only", "Reset / Delineated Only", "Split EAs Only"):
                conditions.append("(is_reset = 1 OR UPPER(ea_lifecycle) IN ('RESET', 'DELINEATED', 'SPLIT') OR UPPER(ea_type) LIKE '%DELIN%' OR UPPER(ea_type) LIKE '%SPLIT%')")
            elif ea_lifecycle == "Merged EAs Only":
                conditions.append("(UPPER(ea_lifecycle) LIKE '%MERG%' OR UPPER(ea_type) LIKE '%MERG%')")
            else:
                conditions.append("(UPPER(ea_lifecycle) LIKE ? OR UPPER(ea_type) LIKE ?)")
                params.extend([f"%{ea_lifecycle.upper()}%", f"%{ea_lifecycle.upper()}%"])

        if discrepancy_only:
            conditions.append("""(
                match_status != 'MATCHED_ALL' OR
                is_reset = 1 OR
                (household_diff != '' AND household_diff != '0' AND household_diff IS NOT NULL)
            )""")

        if city_mun and city_mun not in ("All Records", "All City/Mun", "All Uploaded City/Mun", ""):
            cm_val = str(city_mun).strip()[:5]
            conditions.append("SUBSTR(geocode, 1, 5) = ?")
            params.append(cm_val)

        if flag_filter and flag_filter != "All Records":
            if flag_filter in ("Any Flag / Issue", "Any Flag", "Has Flag"):
                conditions.append("(validation_flags IS NOT NULL AND validation_flags != '')")
            elif "FLAG-01" in flag_filter:
                conditions.append("validation_flags LIKE '%FLAG-01%'")
            elif "FLAG-02" in flag_filter:
                conditions.append("validation_flags LIKE '%FLAG-02%'")
            elif "FLAG-03" in flag_filter:
                conditions.append("validation_flags LIKE '%FLAG-03%'")
            elif "FLAG-04" in flag_filter:
                conditions.append("validation_flags LIKE '%FLAG-04%'")
            elif "FLAG-05" in flag_filter:
                conditions.append("validation_flags LIKE '%FLAG-05%'")
            else:
                conditions.append("validation_flags LIKE ?")
                params.append(f"%{flag_filter.strip()}%")

        where_clause = ""
        if conditions:
            where_clause = "WHERE " + " AND ".join(conditions)

        count_sql = f"SELECT COUNT(*) FROM matched_records {where_clause}"
        query_sql = f"""
        SELECT * FROM matched_records
        {where_clause}
        ORDER BY geocode ASC, id ASC
        LIMIT ? OFFSET ?
        """

        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute(count_sql, params)
            total_filtered = cur.fetchone()[0]

            query_params = list(params) + [limit, offset]
            cur.execute(query_sql, query_params)
            rows = [dict(r) for r in cur.fetchall()]

        return rows, total_filtered

    def get_matched_kpis(self, city_mun: Optional[str] = None) -> Dict[str, Any]:
        """Calculates KPI summary metrics for the Geocode Matching workspace."""
        kpis = {
            "total_geocodes": 0,
            "matched_all": 0,
            "popcen_gpkg": 0,
            "popcen_earf": 0,
            "gpkg_earf": 0,
            "single_source": 0,
            "reset_eas": 0,
            "hh_diffs": 0,
            "with_geom": 0,
        }

        summary_filter = "NOT (geocode LIKE '%00000000' OR (geocode LIKE '%000000' AND in_popcen = 0 AND has_geometry = 0 AND (new_enumeration_area_code = '' OR new_enumeration_area_code = '000000' OR new_enumeration_area_code IS NULL) AND (household_count = '' OR household_count IS NULL) AND (building_count = '' OR building_count IS NULL)))"
        where_cm = f"WHERE {summary_filter}"
        params_cm = []
        if city_mun and city_mun not in ("All Records", "All City/Mun", "All Uploaded City/Mun", ""):
            cm_val = str(city_mun).strip()[:5]
            where_cm = f"WHERE SUBSTR(geocode, 1, 5) = ? AND {summary_filter}"
            params_cm = [cm_val]

        def _and(expr):
            if where_cm:
                return f"{where_cm} AND ({expr})"
            return f"WHERE {expr}"

        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute(f"SELECT COUNT(*) FROM matched_records {where_cm}", params_cm)
                kpis["total_geocodes"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(*) FROM matched_records {_and("match_status = 'MATCHED_ALL'")}", params_cm)
                kpis["matched_all"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(*) FROM matched_records {_and("match_status = 'UNMATCHED_POPCEN_GPKG'")}", params_cm)
                kpis["popcen_gpkg"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(*) FROM matched_records {_and("match_status = 'UNMATCHED_POPCEN_EARF'")}", params_cm)
                kpis["popcen_earf"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(*) FROM matched_records {_and("match_status = 'UNMATCHED_GPKG_EARF'")}", params_cm)
                kpis["gpkg_earf"] = cur.fetchone()[0]

                cur.execute(f"""
                SELECT COUNT(*) FROM matched_records
                {_and("match_status IN ('UNMATCHED_POPCEN', 'UNMATCHED_GPKG', 'UNMATCHED_EARF')")}
                """, params_cm)
                kpis["single_source"] = cur.fetchone()[0]

                cur.execute(f"""
                SELECT COUNT(*) FROM matched_records
                {_and("is_reset = 1 OR UPPER(ea_lifecycle) IN ('RESET', 'DELINEATED') OR (ean != new_ean AND new_ean != '')")}
                """, params_cm)
                kpis["reset_eas"] = cur.fetchone()[0]

                cur.execute(f"""
                SELECT COUNT(*) FROM matched_records
                {_and("household_diff != '' AND household_diff != '0' AND household_diff IS NOT NULL")}
                """, params_cm)
                kpis["hh_diffs"] = cur.fetchone()[0]

                cur.execute(f"SELECT COUNT(*) FROM matched_records {_and("has_geometry = 1")}", params_cm)
                kpis["with_geom"] = cur.fetchone()[0]
        except Exception:
            pass

        return kpis


    def _resolve_gpkg_for_excel_export(self, out_excel: str, out_gpkg_path: Optional[str] = None) -> Optional[str]:
        """Finds the exported final GeoPackage path matching out_excel if available."""
        if out_gpkg_path and os.path.exists(out_gpkg_path):
            return out_gpkg_path
        if out_excel:
            parent_dir = os.path.dirname(out_excel)
            if parent_dir and os.path.exists(parent_dir):
                base_excel = os.path.basename(out_excel)
                pppmm = base_excel.split("_")[0] if "_" in base_excel else ""
                candidates = []
                if pppmm:
                    candidates.extend([
                        os.path.join(parent_dir, f"{pppmm}_ea2026.gpkg"),
                        os.path.join(parent_dir, f"{pppmm}_earf2026.gpkg"),
                        os.path.join(parent_dir, f"{pppmm}_final_data.gpkg"),
                    ])
                for cand in candidates:
                    if os.path.exists(cand):
                        return cand
        return None

    def export_filtered_matched_to_mis_excel(
        self,
        out_excel: str,
        search: Optional[str] = None,
        status: Optional[str] = None,
        ea_lifecycle: Optional[str] = None,
        discrepancy_only: bool = False,
        city_mun: Optional[str] = None,
        out_gpkg_path: Optional[str] = None,
    ):
        """Exports filtered matched records to official PSA MIS format Excel (.xlsx)."""
        target_gpkg = self._resolve_gpkg_for_excel_export(out_excel, out_gpkg_path)
        rows = []
        if target_gpkg:
            try:
                rows = self.load_records_from_exported_gpkg(target_gpkg, city_mun=city_mun)
            except Exception:
                rows = []

        if not rows:
            rows, _ = self.query_matched_records(
                search=search,
                status=status,
                ea_lifecycle=ea_lifecycle,
                discrepancy_only=discrepancy_only,
                city_mun=city_mun,
                limit=1000000,
                offset=0,
            )
        if not rows:
            return

        meta = None
        if city_mun and city_mun not in ("All Records", "All City/Mun", "All Uploaded City/Mun", ""):
            meta = self.get_citymun_hierarchy(city_mun)
        export_matched_to_mis_excel(rows, out_excel, metadata=meta)

    def export_filtered_matched_to_csv(
        self,
        out_csv: str,
        search: Optional[str] = None,
        status: Optional[str] = None,
        ea_lifecycle: Optional[str] = None,
        discrepancy_only: bool = False,
        city_mun: Optional[str] = None,
        out_gpkg_path: Optional[str] = None,
    ):
        """Streams filtered matched records to CSV or formatted Excel (.xlsx)."""
        is_xlsx = str(out_csv).lower().endswith(".xlsx")
        rows = []
        if is_xlsx:
            target_gpkg = self._resolve_gpkg_for_excel_export(out_csv, out_gpkg_path)
            if target_gpkg:
                try:
                    rows = self.load_records_from_exported_gpkg(target_gpkg, city_mun=city_mun)
                except Exception:
                    rows = []
                if rows:
                    # Final EARF only: re-attach absorbed merged partner rows from matched_records
                    # (which have no physical polygon in the exported GPKG) so they appear with blank Cols J-M.
                    try:
                        db_rows, _ = self.query_matched_records(
                            search=search,
                            status=status,
                            ea_lifecycle=ea_lifecycle,
                            discrepancy_only=discrepancy_only,
                            city_mun=city_mun,
                            limit=1000000,
                            offset=0,
                        )
                        if db_rows:
                            absorbed_ids = identify_absorbed_records(db_rows)
                            existing_keys = set()
                            for g_r in rows:
                                b_k = str(g_r.get("bgy_geocode") or "").strip()
                                if not b_k:
                                    p_s = str(g_r.get("province_code") or "").strip().zfill(3)
                                    m_s = str(g_r.get("city_mun_code") or "").strip().zfill(2)
                                    bg_s = str(g_r.get("barangay_code") or "").strip().zfill(3)
                                    b_k = f"{p_s}{m_s}{bg_s}"
                                ev = to_whole_number_str(g_r.get("ean") or "").replace(".0", "").strip()
                                if ev:
                                    existing_keys.add((b_k, ev.zfill(6) if ev.isdigit() and len(ev) < 6 else ev))

                            for d_r in db_rows:
                                if is_summary_header_record(d_r):
                                    continue
                                ea_t_d = str(d_r.get("ea_type") or d_r.get("ea_lifecycle") or "").strip().upper()
                                rem_d = str(d_r.get("earf_remarks") or d_r.get("remarks") or d_r.get("popcen_remarks") or "").strip().lower()
                                is_abs_cand = (id(d_r) in absorbed_ids) or (
                                    ("MERG" in ea_t_d or "merged to" in rem_d or "merged into" in rem_d)
                                    and not (d_r.get("in_gpkg") or d_r.get("has_geometry"))
                                )
                                if not is_abs_cand:
                                    continue
                                gc_d = str(d_r.get("geocode") or "").strip()
                                p_d = str(d_r.get("province_code") or (gc_d[:3] if len(gc_d) >= 3 else "")).strip().zfill(3)
                                m_d = str(d_r.get("city_mun_code") or (gc_d[3:5] if len(gc_d) >= 5 else "")).strip().zfill(2)
                                b_d = str(d_r.get("barangay_code") or (gc_d[5:8] if len(gc_d) >= 8 else "")).strip().zfill(3)
                                bgy_d = f"{p_d}{m_d}{b_d}"
                                ean_d = to_whole_number_str(d_r.get("ean") or (gc_d[-6:] if len(gc_d) >= 14 else "")).replace(".0", "").strip()
                                if ean_d.isdigit() and len(ean_d) < 6:
                                    ean_d = ean_d.zfill(6)
                                if (bgy_d, ean_d) in existing_keys:
                                    continue
                                existing_keys.add((bgy_d, ean_d))
                                partner_rec = dict(d_r)
                                partner_rec["province_code"] = p_d
                                partner_rec["city_mun_code"] = m_d
                                partner_rec["barangay_code"] = b_d
                                partner_rec["bgy_geocode"] = bgy_d
                                partner_rec["ean"] = ean_d
                                partner_rec["ea_geocode"] = f"{bgy_d}{ean_d}" if ean_d else gc_d
                                partner_rec["ea_type"] = "MERGED"
                                partner_rec["from_exported_gpkg"] = False
                                partner_rec["is_absorbed_partner"] = True
                                rows.append(partner_rec)
                    except Exception:
                        pass

        if not rows:
            rows, _ = self.query_matched_records(
                search=search,
                status=status,
                ea_lifecycle=ea_lifecycle,
                discrepancy_only=discrepancy_only,
                city_mun=city_mun,
                limit=1000000,
                offset=0,
            )
        if not rows:
            return

        if is_xlsx:
            meta = None
            if city_mun and city_mun not in ("All Records", "All City/Mun", "All Uploaded City/Mun", ""):
                meta = self.get_citymun_hierarchy(city_mun)
            export_matched_to_excel(rows, out_csv, metadata=meta)
            return

        # CSV Export with exact 22 columns
        export_cols = [
            ("geocode", "Geocode"),
            ("geographic_name", "Geographic Name"),
            ("geographic_level", "Geographic Level"),
            ("region_code", "region_code"),
            ("province_code", "province_code"),
            ("city_mun_code", "city_mun_code"),
            ("barangay_code", "barangay_code"),
            ("ean", "ean"),
            ("no_of_eas", "No. of EAs"),
            ("areaname", "Areaname"),
            ("household_population", "Household Population"),
            ("no_of_households", "No. of Households"),
            ("ea_subject_for_delineation", "EA Subject for Delineation"),
            ("ea_subject_for_merging", "EA Subject for Merging"),
            ("popcen_remarks", "Remarks"),
            ("new_enumeration_area_code", "New Enumeration Area Code"),
            ("household_count", "Household Count"),
            ("building_count", "Building Count"),
            ("ea_type", "EA Type"),
            ("source_year", "Source Year"),
            ("earf_remarks", "Remarks"),
            ("recoded_ean", "Recoded Enumeration Area"),
        ]

        headers = [label for _, label in export_cols]
        data = []
        for r in rows:
            is_pop = r.get("in_popcen") in (1, "1", True) and bool(r.get("geographic_name"))
            row_vals = []
            for k, label in export_cols:
                if not is_pop and k in (
                    "geographic_name", "geographic_level", "region_code", "province_code",
                    "city_mun_code", "barangay_code", "ean", "no_of_eas", "areaname",
                    "household_population", "no_of_households", "ea_subject_for_delineation",
                    "ea_subject_for_merging", "popcen_remarks"
                ):
                    v = ""
                else:
                    v = r.get(k, "")
                    if (v is None or v == "") and k == "new_enumeration_area_code":
                        v = r.get("new_ean", "")
                    elif (v is None or v == "") and k == "household_count":
                        v = r.get("earf_household_count") or r.get("earf_households", "")
                    elif (v is None or v == "") and k == "building_count":
                        v = r.get("earf_building_count", "")
                    elif (v is None or v == "") and k == "popcen_remarks" and is_pop:
                        v = r.get("remarks", "")
                    elif (v is None or v == "") and k == "earf_remarks":
                        v = r.get("remarks", "")
                    elif (v is None or v == "") and k == "no_of_households" and is_pop:
                        v = r.get("popcen_households", "")
                    elif (v is None or v == "") and k == "ea_subject_for_delineation" and is_pop:
                        v = r.get("popcen_delineation", "")
                    elif (v is None or v == "") and k == "ea_subject_for_merging" and is_pop:
                        v = r.get("popcen_merging", "")
                if v is None:
                    v = ""
                row_vals.append(v)
            data.append(row_vals)

        df = pd.DataFrame(data, columns=headers)
        df.to_csv(out_csv, index=False, encoding="utf-8")

    def load_records_from_exported_gpkg(
        self,
        gpkg_path: str,
        city_mun: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Reads features directly from the exported final data GeoPackage.
        Enriches each feature with baseline 2024 EARF/POPCEN data from the database
        (matching by map_uuid, ea_geocode, or (bgy_geocode, ean)) while strictly
        preserving 100% of the exported GeoPackage's polygon features and attributes.
        """
        if not gpkg_path or not os.path.exists(gpkg_path):
            return []

        import sqlite3

        raw_rows = []
        try:
            with sqlite3.connect(gpkg_path) as conn:
                cur = conn.cursor()
                cur.execute("SELECT table_name FROM gpkg_contents WHERE LOWER(data_type) IN ('features', 'vector')")
                tbl_rows = cur.fetchall()
                if not tbl_rows:
                    cur.execute("SELECT table_name FROM gpkg_geometry_columns")
                    tbl_rows = cur.fetchall()

                if not tbl_rows:
                    return []

                table_name = tbl_rows[0][0]
                cur.execute(f'PRAGMA table_info("{table_name}")')
                cols = [r[1] for r in cur.fetchall()]

                # Exclude binary geometry column from selection to maximize performance
                geom_cols = {"geom", "geometry", "the_geom", "shape"}
                select_cols = [c for c in cols if c.lower() not in geom_cols]
                cols_str = ', '.join([f'"{c}"' for c in select_cols])

                cur.execute(f'SELECT {cols_str} FROM "{table_name}"')
                for r in cur.fetchall():
                    raw_rows.append(dict(zip(select_cols, r)))
        except Exception:
            return []

        if not raw_rows:
            return []

        # Load database records for 2024 baseline enrichment
        db_rows = []
        try:
            db_rows, _ = self.query_matched_records(
                city_mun=city_mun,
                limit=1000000,
                offset=0,
            )
        except Exception:
            db_rows = []

        db_by_uuid = {}
        db_by_ea_gc = {}
        db_by_bgy_final_ean = {}
        db_by_bgy_orig_ean = {}
        db_by_bgy_prelim_ean = {}

        for r in db_rows:
            u = str(r.get("map_uuid") or "").strip()
            if u:
                db_by_uuid[u] = r
            egc = str(r.get("ea_geocode") or r.get("geocode") or "").strip()
            if egc:
                db_by_ea_gc[egc] = r

            gc = str(r.get("geocode") or "").strip()
            p = str(r.get("province_code") or (gc[:3] if len(gc) >= 3 else "")).zfill(3)
            m = str(r.get("city_mun_code") or (gc[3:5] if len(gc) >= 5 else "")).zfill(2)
            b = str(r.get("barangay_code") or (gc[5:8] if len(gc) >= 8 else "")).zfill(3)
            bgy = f"{p}{m}{b}"

            fean = str(r.get("recoded_ean") or r.get("final_ean") or "").strip()
            if fean:
                fean = fean.zfill(6) if fean.isdigit() and len(fean) < 6 else fean
                db_by_bgy_final_ean[(bgy, fean)] = r

            oean = str(r.get("ean") or "").strip()
            if oean:
                oean = oean.zfill(6) if oean.isdigit() and len(oean) < 6 else oean
                db_by_bgy_orig_ean[(bgy, oean)] = r

            pean = str(r.get("new_enumeration_area_code") or r.get("new_ean") or r.get("code") or "").strip()
            if pean:
                pean = pean.zfill(6) if pean.isdigit() and len(pean) < 6 else pean
                db_by_bgy_prelim_ean[(bgy, pean)] = r

        output_records = []
        seen_ea_gcs = set()
        for d in raw_rows:
            m_uuid = str(d.get("map_uuid") or "").strip()
            ea_gc = str(d.get("ea_geocode") or "").strip()
            bgy_gc = str(d.get("bgy_geocode") or "").strip()
            p_code = str(d.get("province_code") or "").strip().zfill(3) if str(d.get("province_code") or "").strip() else ""
            m_code = str(d.get("city_mun_code") or "").strip().zfill(2) if str(d.get("city_mun_code") or "").strip() else ""
            b_code = str(d.get("barangay_code") or "").strip().zfill(3) if str(d.get("barangay_code") or "").strip() else ""

            final_ean = to_whole_number_str(d.get("ean") or "").replace(".0", "").strip()
            if final_ean.isdigit() and len(final_ean) < 6:
                final_ean = final_ean.zfill(6)

            code_val = to_whole_number_str(d.get("code") or "").replace(".0", "").strip()
            if code_val.isdigit() and len(code_val) < 6:
                code_val = code_val.zfill(6)

            ea_type = str(d.get("ea_type") or "RETAINED").strip().upper()
            if "MERG" in ea_type:
                ea_type = "MERGED"
            elif "SPLIT" in ea_type or "DELIN" in ea_type or "RESET" in ea_type:
                ea_type = "DELINEATED"
            elif "RETAIN" in ea_type:
                ea_type = "RETAINED"

            hhcount = to_whole_number_str(d.get("hhcount") or "").replace(".0", "").strip()
            bldgcount = to_whole_number_str(d.get("bldgcount") or "").replace(".0", "").strip()
            sy = str(d.get("sy") or ("2024" if ea_type == "RETAINED" else "2026")).replace(".0", "").strip()
            remarks = str(d.get("remarks") or "").strip()
            name_val = str(d.get("name") or (f"EA {final_ean}" if final_ean else "EA")).strip()

            reg_code = to_whole_number_str(d.get("region_code") or "").replace(".0", "").strip()
            reg_name = str(d.get("region") or "").strip()
            prov_name = str(d.get("province") or "").strip()
            mun_name = str(d.get("city_mun") or "").strip()
            brgy_name = str(d.get("barangay") or "").strip()

            if not bgy_gc and (p_code and m_code and b_code):
                bgy_gc = f"{p_code}{m_code}{b_code}"
            if not ea_gc and bgy_gc and final_ean:
                ea_gc = f"{bgy_gc}{final_ean}"

            # Match with DB for 2024 EARF baseline info (prioritize exact Barangay+Final EAN / EA Geocode
            # over map_uuid because split/delineated polygons often share the same parent map_uuid)
            matched_db = None
            if (bgy_gc, final_ean) in db_by_bgy_final_ean:
                matched_db = db_by_bgy_final_ean[(bgy_gc, final_ean)]
            elif ea_gc and ea_gc in db_by_ea_gc:
                matched_db = db_by_ea_gc[ea_gc]
            elif m_uuid and m_uuid in db_by_uuid:
                cand = db_by_uuid[m_uuid]
                cand_fean = str(cand.get("recoded_ean") or cand.get("final_ean") or "").strip().zfill(6) if str(cand.get("recoded_ean") or cand.get("final_ean") or "").strip() else ""
                if not final_ean or not cand_fean or cand_fean == final_ean:
                    matched_db = cand
            if matched_db is None and (bgy_gc, code_val) in db_by_bgy_prelim_ean:
                matched_db = db_by_bgy_prelim_ean[(bgy_gc, code_val)]
            elif matched_db is None and (bgy_gc, final_ean) in db_by_bgy_orig_ean:
                matched_db = db_by_bgy_orig_ean[(bgy_gc, final_ean)]

            orig_2024_ea = ""
            if matched_db:
                orig_2024_ea = to_whole_number_str(matched_db.get("ean") or "").replace(".0", "").strip()
            if not orig_2024_ea:
                if ea_type == "RETAINED":
                    orig_2024_ea = final_ean
                elif code_val and code_val.isdigit() and len(code_val) >= 3:
                    orig_2024_ea = f"{int(code_val[:3]):03d}000"
                elif final_ean and final_ean.isdigit() and len(final_ean) >= 3:
                    orig_2024_ea = f"{int(final_ean[:3]):03d}000"
                else:
                    orig_2024_ea = code_val or final_ean

            if orig_2024_ea.isdigit() and len(orig_2024_ea) < 6:
                orig_2024_ea = f"{int(orig_2024_ea):03d}000" if len(orig_2024_ea) <= 3 else f"{int(orig_2024_ea):06d}"

            base_hh = ""
            base_bldg = ""
            if matched_db:
                base_hh = to_whole_number_str(matched_db.get("no_of_households") or matched_db.get("popcen_households") or matched_db.get("household_count") or "").replace(".0", "").strip()
                base_bldg = to_whole_number_str(matched_db.get("number_of_buildings") or matched_db.get("building_count") or "").replace(".0", "").strip()
            elif ea_type == "RETAINED":
                base_hh = hhcount
                base_bldg = bldgcount

            eff_hh = hhcount if hhcount != "" else (to_whole_number_str(matched_db.get("household_count") or matched_db.get("earf_household_count") or "").replace(".0", "").strip() if matched_db else "")
            eff_bldg = bldgcount if bldgcount != "" else (to_whole_number_str(matched_db.get("building_count") or matched_db.get("earf_building_count") or "").replace(".0", "").strip() if matched_db else "")

            matched_new_ean = to_whole_number_str(
                (matched_db.get("new_enumeration_area_code") or matched_db.get("new_ean") or "") if matched_db else ""
            ).replace(".0", "").strip()
            if matched_new_ean.isdigit() and len(matched_new_ean) < 6:
                matched_new_ean = matched_new_ean.zfill(6)

            rec = {
                "map_uuid": m_uuid,
                "geocode": ea_gc or f"{bgy_gc}{final_ean}",
                "ea_geocode": ea_gc or f"{bgy_gc}{final_ean}",
                "bgy_geocode": bgy_gc,
                "province_code": p_code,
                "city_mun_code": m_code,
                "barangay_code": b_code,
                "ean": orig_2024_ea or final_ean,
                "final_ean": final_ean,
                "recoded_ean": final_ean,
                "new_enumeration_area_code": matched_new_ean or code_val or final_ean,
                "new_ean": matched_new_ean or code_val or final_ean,
                "name": name_val,
                "geographic_name": brgy_name or (matched_db.get("geographic_name") if matched_db else ""),
                "areaname": brgy_name or (matched_db.get("areaname") if matched_db else ""),
                "province": prov_name or (matched_db.get("province") if matched_db else ""),
                "city_mun": mun_name or (matched_db.get("city_mun") if matched_db else ""),
                "barangay": brgy_name or (matched_db.get("barangay") if matched_db else ""),
                "region_code": reg_code or (matched_db.get("region_code") if matched_db else ""),
                "region": reg_name or (matched_db.get("region") if matched_db else ""),
                "no_of_households": base_hh,
                "number_of_buildings": base_bldg,
                "popcen_households": base_hh,
                "household_count": eff_hh,
                "building_count": eff_bldg,
                "earf_household_count": eff_hh,
                "earf_building_count": eff_bldg,
                "ea_type": ea_type,
                "ea_lifecycle": ea_type,
                "source_year": sy,
                "remarks": remarks,
                "earf_remarks": remarks,
                "in_popcen": matched_db.get("in_popcen", 1) if matched_db else 1,
                "in_earf": 1,
                "in_gpkg": 1,
                "has_geometry": 1,
                "from_exported_gpkg": True,
            }
            eff_ea_gc = str(rec.get("ea_geocode") or "").strip()
            if eff_ea_gc:
                if eff_ea_gc in seen_ea_gcs:
                    continue
                seen_ea_gcs.add(eff_ea_gc)
            output_records.append(rec)

        output_records.sort(key=lambda r: str(r.get("ea_geocode") or r.get("geocode") or "").strip())
        return output_records

    def export_filtered_matched_to_pcd_excel(
        self,
        out_excel: str,
        search: Optional[str] = None,
        status: Optional[str] = None,
        ea_lifecycle: Optional[str] = None,
        discrepancy_only: bool = False,
        city_mun: Optional[str] = None,
        out_gpkg_path: Optional[str] = None,
    ):
        """
        Exports filtered matched records to the PCD deliverable (<pppmm>_earf2026_PCD.xlsx).
        Strictly based on the exported final data GeoPackage when available.
        - RETAINED: 100% kept.
        - DELINEATED / SPLIT: 100% kept (all subdivided parts).
        - MERGED: Surviving consolidated polygon EA record is kept.
        """
        target_gpkg = None
        if out_gpkg_path and os.path.exists(out_gpkg_path):
            target_gpkg = out_gpkg_path
        elif out_excel:
            parent_dir = os.path.dirname(out_excel)
            if parent_dir and os.path.exists(parent_dir):
                base_excel = os.path.basename(out_excel)
                pppmm = base_excel.split("_")[0] if "_" in base_excel else ""
                candidates = []
                if pppmm:
                    candidates.extend([
                        os.path.join(parent_dir, f"{pppmm}_ea2026.gpkg"),
                        os.path.join(parent_dir, f"{pppmm}_earf2026.gpkg"),
                        os.path.join(parent_dir, f"{pppmm}_final_data.gpkg"),
                    ])
                try:
                    for f in os.listdir(parent_dir):
                        if f.endswith(".gpkg") and not f.startswith("consolidated_"):
                            if pppmm and pppmm in f:
                                candidates.append(os.path.join(parent_dir, f))
                except Exception:
                    pass
                for cand in candidates:
                    if os.path.exists(cand):
                        target_gpkg = cand
                        break

        pcd_rows = []
        if target_gpkg and os.path.exists(target_gpkg):
            try:
                pcd_rows = self.load_records_from_exported_gpkg(target_gpkg, city_mun=city_mun)
            except Exception:
                pcd_rows = []

        if not pcd_rows:
            rows, _ = self.query_matched_records(
                search=search,
                status=status,
                ea_lifecycle=ea_lifecycle,
                discrepancy_only=discrepancy_only,
                city_mun=city_mun,
                limit=1000000,
                offset=0,
            )
            if not rows:
                return

            pcd_rows = filter_pcd_records(rows)

        if not pcd_rows:
            return

        meta = None
        if city_mun and city_mun not in ("All Records", "All City/Mun", "All Uploaded City/Mun", ""):
            meta = self.get_citymun_hierarchy(city_mun)
        elif pcd_rows:
            p_c = pcd_rows[0].get("province_code")
            m_c = pcd_rows[0].get("city_mun_code")
            if p_c and m_c:
                meta = self.get_citymun_hierarchy(f"{p_c}{m_c}")

        # Strictly sort by geocode before generating PCD Excel
        pcd_rows.sort(key=extract_sort_geocode)

        export_matched_to_excel(pcd_rows, out_excel, metadata=meta, is_pcd=True)

    @staticmethod
    def is_summary_header_record(r: Dict[str, Any]) -> bool:
        return is_summary_header_record(r)

    @staticmethod
    def compute_recoded_enumeration_areas(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return compute_recoded_enumeration_areas(records)

    @staticmethod
    def identify_absorbed_records(records: List[Dict[str, Any]]) -> Set[int]:
        return identify_absorbed_records(records)

    @staticmethod
    def filter_pcd_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return filter_pcd_records(records)

    @staticmethod
    def audit_matched_flags(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return audit_matched_flags(records)

    def export_output_summary_to_excel(
        self,
        out_excel: str,
        search: Optional[str] = None,
        status: Optional[str] = None,
        ea_lifecycle: Optional[str] = None,
        flag_filter: Optional[str] = None,
        discrepancy_only: bool = False,
        city_mun: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Exports formal 2-sheet Output Summary workbook (.xlsx):
          Sheet 1: Output Summary (Hierarchical breakdown & flag tallies)
          Sheet 2: Validation Flags & Exceptions (Itemized audit register)
        """
        rows, _ = self.query_matched_records(
            search=search,
            status=status,
            ea_lifecycle=ea_lifecycle,
            flag_filter=flag_filter,
            discrepancy_only=discrepancy_only,
            city_mun=city_mun,
            limit=2000000,
            offset=0,
        )
        meta = dict(metadata or {})
        if city_mun and not meta.get("city_mun"):
            meta["city_mun"] = city_mun
        return export_output_summary_to_excel(rows, out_excel, metadata=meta)

    def export_matched_to_gpkg(
        self,
        out_gpkg_path: str,
        search: Optional[str] = None,
        status: Optional[str] = None,
        ea_lifecycle: Optional[str] = None,
        discrepancy_only: bool = False,
        city_mun: Optional[str] = None,
        geometry_sources: Optional[List[Any]] = None,
        layer_name: Optional[str] = None,
        progress_callback=None,
    ) -> Tuple[int, int]:
        """
        Exports filtered matched_records to a GeoPackage vector layer matching
        the exact attribute schema specified in the 2026 EARF specifications:
          fid, map_uuid, ea_geocode, bgy_geocode, province_code, city_mun_code,
          barangay_code, ean, region_code, region, province, city_mun, barangay,
          name, code, correspondence_geocode, remarks, hhcount, bldgcount, ea_type, sy
        Returns (total_exported_count, features_with_geometry_count).
        """
        rows, _ = self.query_matched_records(
            search=search,
            status=status,
            ea_lifecycle=ea_lifecycle,
            discrepancy_only=discrepancy_only,
            city_mun=city_mun,
            limit=1000000,
            offset=0,
        )
        if not rows:
            return 0, 0

        # Ensure Recoded Enumeration Area (Final EAN) is computed across all records
        try:
            compute_recoded_enumeration_areas(rows)
        except Exception:
            pass

        # Strict constraint: Do not create EAs in the GPKG that only exist in EARF or POPCEN.
        # Retain only physical records that actually belong to the GeoPackage.
        gpkg_rows = [r for r in rows if r.get("in_gpkg") or r.get("has_geometry")]
        if gpkg_rows:
            rows = gpkg_rows

        # Layer name matches filename without extension (e.g. "00604_ea2026"), never "reconciled"
        target_layer_name = layer_name
        if not target_layer_name or target_layer_name in ("reconciled_ea2026", "ea2026"):
            clean_cm = ""
            if city_mun:
                try:
                    _, hier = self.resolve_final_export_subfolder("", city_mun)
                    m_name = hier.get("city_mun")
                    if m_name:
                        c_clean = re.sub(r'\s*\([^)]*\)', '', m_name)
                        clean_cm = re.sub(r'[^a-zA-Z0-9]+', '_', c_clean).strip('_').lower()
                except Exception:
                    pass
            if clean_cm:
                target_layer_name = clean_cm
            else:
                base_f = os.path.splitext(os.path.basename(out_gpkg_path))[0]
                target_layer_name = base_f if base_f else "ea2026" 

        try:
            from .gpkg_manager import export_matched_records_to_gpkg
        except (ImportError, ValueError):
            try:
                from COProcessing.db.gpkg_manager import export_matched_records_to_gpkg
            except (ImportError, ValueError):
                try:
                    from gpkg_manager import export_matched_records_to_gpkg
                except (ImportError, ValueError):
                    from db.gpkg_manager import export_matched_records_to_gpkg

        return export_matched_records_to_gpkg(
            records=rows,
            out_gpkg_path=out_gpkg_path,
            layer_name=target_layer_name,
            crs_auth_id="EPSG:4326",
            geometry_sources=geometry_sources,
            popcen_db_path=self.db_path,
            gpkg_db_path=self.gpkg_db_path,
            progress_callback=progress_callback,
            city_mun=city_mun,
        )

    # ----------------------------------------------------------------------
    # Output Deliverables Monitoring & Verification Engine
    # ----------------------------------------------------------------------
    def get_distinct_regions(self) -> List[Dict[str, str]]:
        """Returns a sorted list of distinct administrative regions with code and name."""
        regions = []
        seen = set()
        if self.is_populated():
            try:
                with self._get_connection() as conn:
                    cur = conn.cursor()
                    cur.execute("""
                        SELECT DISTINCT region_code, areaname 
                        FROM popcen_records 
                        WHERE geographic_level LIKE '%1 - Region%' 
                          AND region_code IS NOT NULL AND region_code != ''
                        ORDER BY region_code
                    """)
                    for r in cur.fetchall():
                        c = str(r[0]).strip().zfill(2)
                        name = str(r[1] or "").strip()
                        if c and c not in seen:
                            seen.add(c)
                            regions.append({
                                "code": c,
                                "name": name,
                                "display": f"{c} - {name}" if name else c
                            })
            except Exception:
                pass
        return regions

    def get_distinct_provinces(self, region_code_or_name: Optional[str] = None) -> List[Dict[str, str]]:
        """Returns a sorted list of provinces, optionally filtered by region code or name."""
        provinces = []
        seen = set()
        if self.is_populated():
            try:
                with self._get_connection() as conn:
                    cur = conn.cursor()
                    query = """
                        SELECT DISTINCT province_code, areaname, region_code 
                        FROM popcen_records 
                        WHERE geographic_level LIKE '%2 - Province%' 
                          AND province_code IS NOT NULL AND province_code != ''
                    """
                    params = []
                    if region_code_or_name:
                        rc = str(region_code_or_name).strip()
                        if len(rc) <= 2 and rc.isdigit():
                            query += " AND region_code = ?"
                            params.append(rc.zfill(2))
                        else:
                            cur.execute("SELECT region_code FROM popcen_records WHERE geographic_level LIKE '%1 - Region%' AND areaname = ? LIMIT 1", (rc,))
                            r_row = cur.fetchone()
                            if r_row and r_row[0]:
                                query += " AND region_code = ?"
                                params.append(str(r_row[0]).strip().zfill(2))
                            else:
                                query += " AND areaname LIKE ?"
                                params.append(f"%{rc}%")

                    query += " ORDER BY areaname"
                    cur.execute(query, params)
                    for r in cur.fetchall():
                        c = str(r[0]).strip().zfill(3)
                        name = str(r[1] or "").strip()
                        reg_c = str(r[2] or "").strip().zfill(2)
                        if c and c not in seen:
                            seen.add(c)
                            provinces.append({
                                "code": c,
                                "name": name,
                                "region_code": reg_c,
                                "display": f"{c} - {name}" if name else c
                            })
            except Exception:
                pass
        return provinces

    def detect_deliverables_for_citymun(
        self,
        root_dir: str,
        city_mun_code: str,
        hier_info: Optional[Dict[str, str]] = None,
        target_folder: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Inspects the file system under root_dir for the three final deliverables of a given municipality:
          1. Output GeoPackage (.gpkg, <pppmm>_ea2026.gpkg)
          2. Final EARF Excel (.xlsx, <pppmm>_final_earf_<citymun>.xlsx)
          3. MIS EARF Excel (.xlsx, <pppmm>_MIS_<citymun>.xlsx)
        """
        import datetime
        if not hier_info:
            hier_info = self.get_citymun_hierarchy(city_mun_code)

        reg_name = hier_info.get("region", "")
        prov_name = hier_info.get("province", "")
        mun_name = hier_info.get("city_mun", "") or city_mun_code
        pppmm = city_mun_code[:5] if len(city_mun_code) >= 5 else city_mun_code
        clean_cm = re.sub(r'\s*\([^)]*\)', '', mun_name)
        clean_cm = re.sub(r'[^a-zA-Z0-9]+', '_', clean_cm).strip('_').lower()
        if not clean_cm:
            clean_cm = "ea2026"

        subfolder = target_folder
        if not subfolder and root_dir and os.path.exists(root_dir):
            subfolder, _ = self.resolve_final_export_subfolder(root_dir, city_mun_code)

        folder_exists = os.path.exists(subfolder) if (subfolder and os.path.isdir(subfolder)) else False

        search_dirs = []
        if folder_exists and subfolder:
            search_dirs.append(subfolder)
        if root_dir and os.path.exists(root_dir) and root_dir not in search_dirs:
            search_dirs.append(root_dir)

        def _fmt_size(b: int) -> str:
            if b <= 0: return "0 B"
            if b < 1024: return f"{b} B"
            if b < 1024 * 1024: return f"{b / 1024:.1f} KB"
            return f"{b / (1024 * 1024):.2f} MB"

        gpkg_data = {"exists": False, "filename": "", "path": "", "size": 0, "size_str": "-", "mtime": 0, "mtime_str": "-", "layer_name": "", "feature_count": 0}
        earf_data = {"exists": False, "filename": "", "path": "", "size": 0, "size_str": "-", "mtime": 0, "mtime_str": "-"}
        mis_data = {"exists": False, "filename": "", "path": "", "size": 0, "size_str": "-", "mtime": 0, "mtime_str": "-"}
        pcd_data = {"exists": False, "filename": "", "path": "", "size": 0, "size_str": "-", "mtime": 0, "mtime_str": "-"}

        for sdir in search_dirs:
            try:
                entries = os.listdir(sdir)
            except Exception:
                continue

            is_specific = (sdir == subfolder)

            # 1. Output GeoPackage
            if not gpkg_data["exists"]:
                gpkg_cands = [f for f in entries if f.lower().endswith(".gpkg") and not f.startswith("._")]
                best_gpkg = None
                if gpkg_cands:
                    for f in gpkg_cands:
                        if f.startswith(pppmm) and "ea2026" in f.lower():
                            best_gpkg = f; break
                    if not best_gpkg:
                        for f in gpkg_cands:
                            if f.startswith(pppmm) or clean_cm in f.lower():
                                best_gpkg = f; break
                    if not best_gpkg and is_specific:
                        for f in gpkg_cands:
                            if "ea2026" in f.lower() or "reconciled" in f.lower():
                                best_gpkg = f; break
                        if not best_gpkg:
                            best_gpkg = gpkg_cands[0]

                if best_gpkg:
                    p = os.path.join(sdir, best_gpkg)
                    try:
                        st = os.stat(p)
                        dt_str = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                        l_name, feat_cnt = "", 0
                        try:
                            c_gpkg = sqlite3.connect(p)
                            cur_g = c_gpkg.cursor()
                            cur_g.execute("SELECT table_name FROM gpkg_contents WHERE data_type = 'features' LIMIT 1")
                            row_g = cur_g.fetchone()
                            if row_g and row_g[0]:
                                l_name = str(row_g[0])
                                cur_g.execute(f'SELECT COUNT(*) FROM "{l_name}"')
                                cnt_r = cur_g.fetchone()
                                if cnt_r: feat_cnt = int(cnt_r[0])
                            c_gpkg.close()
                        except Exception:
                            pass
                        gpkg_data = {
                            "exists": True,
                            "filename": best_gpkg,
                            "path": p,
                            "size": st.st_size,
                            "size_str": _fmt_size(st.st_size),
                            "mtime": st.st_mtime,
                            "mtime_str": dt_str,
                            "layer_name": l_name,
                            "feature_count": feat_cnt,
                        }
                    except Exception:
                        pass

            def _is_mis_file(fname: str) -> bool:
                fl = fname.lower()
                return "final_earf" not in fl and bool(re.search(r"(?:^|[_\-\s])mis(?:[_\-\s.]|$)", fl))

            def _is_pcd_file(fname: str) -> bool:
                fl = fname.lower()
                return "final_earf" not in fl and bool(re.search(r"(?:^|[_\-\s])pcd(?:[_\-\s.]|$)", fl))

            # 2. Final EARF Excel
            if not earf_data["exists"]:
                excel_cands = [f for f in entries if f.lower().endswith((".xlsx", ".xls")) and not f.startswith("~$") and not f.startswith("._")]
                earf_cands = [f for f in excel_cands if not _is_mis_file(f) and not _is_pcd_file(f)]
                best_earf = None
                if earf_cands:
                    for f in earf_cands:
                        if f.startswith(pppmm) and "final_earf" in f.lower():
                            best_earf = f; break
                    if not best_earf:
                        for f in earf_cands:
                            if f.startswith(pppmm) and "ea2026" in f.lower():
                                best_earf = f; break
                    if not best_earf:
                        for f in earf_cands:
                            if "final_earf" in f.lower() and (clean_cm in f.lower() or is_specific):
                                best_earf = f; break
                    if not best_earf and is_specific:
                        for f in earf_cands:
                            if "final" in f.lower():
                                best_earf = f; break
                        if not best_earf:
                            best_earf = earf_cands[0]

                if best_earf:
                    p = os.path.join(sdir, best_earf)
                    try:
                        st = os.stat(p)
                        dt_str = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                        earf_data = {
                            "exists": True,
                            "filename": best_earf,
                            "path": p,
                            "size": st.st_size,
                            "size_str": _fmt_size(st.st_size),
                            "mtime": st.st_mtime,
                            "mtime_str": dt_str,
                        }
                    except Exception:
                        pass

            # 3. MIS EARF Excel
            if not mis_data["exists"]:
                excel_cands = [f for f in entries if f.lower().endswith((".xlsx", ".xls")) and not f.startswith("~$") and not f.startswith("._")]
                mis_cands = [f for f in excel_cands if _is_mis_file(f)]
                best_mis = None
                if mis_cands:
                    for f in mis_cands:
                        if f.startswith(pppmm) and _is_mis_file(f):
                            best_mis = f; break
                    if not best_mis:
                        for f in mis_cands:
                            if _is_mis_file(f) and (clean_cm in f.lower() or is_specific):
                                best_mis = f; break
                    if not best_mis and is_specific:
                        best_mis = mis_cands[0]

                if best_mis:
                    p = os.path.join(sdir, best_mis)
                    try:
                        st = os.stat(p)
                        dt_str = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                        mis_data = {
                            "exists": True,
                            "filename": best_mis,
                            "path": p,
                            "size": st.st_size,
                            "size_str": _fmt_size(st.st_size),
                            "mtime": st.st_mtime,
                            "mtime_str": dt_str,
                        }
                    except Exception:
                        pass

            # 4. PCD EARF Excel
            if not pcd_data["exists"]:
                excel_cands = [f for f in entries if f.lower().endswith((".xlsx", ".xls")) and not f.startswith("~$") and not f.startswith("._")]
                pcd_cands = [f for f in excel_cands if _is_pcd_file(f)]
                best_pcd = None
                if pcd_cands:
                    for f in pcd_cands:
                        if f.startswith(pppmm) and _is_pcd_file(f):
                            best_pcd = f; break
                    if not best_pcd:
                        for f in pcd_cands:
                            if _is_pcd_file(f) and (clean_cm in f.lower() or is_specific):
                                best_pcd = f; break
                    if not best_pcd and is_specific:
                        best_pcd = pcd_cands[0]

                if best_pcd:
                    p = os.path.join(sdir, best_pcd)
                    try:
                        st = os.stat(p)
                        dt_str = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                        pcd_data = {
                            "exists": True,
                            "filename": best_pcd,
                            "path": p,
                            "size": st.st_size,
                            "size_str": _fmt_size(st.st_size),
                            "mtime": st.st_mtime,
                            "mtime_str": dt_str,
                        }
                    except Exception:
                        pass

        files_present = sum([gpkg_data["exists"], earf_data["exists"], mis_data["exists"], pcd_data["exists"]])
        if files_present == 4:
            status = "COMPLETE"
        elif files_present > 0:
            status = "PARTIAL"
        else:
            status = "MISSING"

        latest_mtime = max([gpkg_data["mtime"], earf_data["mtime"], mis_data["mtime"], pcd_data["mtime"]])
        latest_mtime_str = datetime.datetime.fromtimestamp(latest_mtime).strftime("%Y-%m-%d %H:%M") if latest_mtime > 0 else "-"

        # Check if matched records exist for this municipality
        has_matching = False
        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT 1 FROM matched_records WHERE SUBSTR(geocode, 1, 5) = ? LIMIT 1", (pppmm,))
                if cur.fetchone():
                    has_matching = True
        except Exception:
            pass

        return {
            "code": pppmm,
            "pppmm": pppmm,
            "name": mun_name,
            "clean_name": clean_cm,
            "province": prov_name,
            "region": reg_name,
            "folder_path": subfolder or "",
            "folder_exists": folder_exists,
            "status": status,
            "completion_count": files_present,
            "completion_ratio": f"{files_present}/4",
            "last_modified": latest_mtime_str,
            "last_modified_ts": latest_mtime,
            "has_matching_data": has_matching,
            "gpkg": gpkg_data,
            "final_earf": earf_data,
            "mis_earf": mis_data,
            "pcd_earf": pcd_data,
        }

    def find_last_subfolders_in_root(self, root_dir: str) -> List[Tuple[str, List[str]]]:
        """
        Finds all 'last subfolders' (leaf directories) in the root directory.
        Each last subfolder corresponds to one municipality folder.
        Returns a list of tuples: (subfolder_path, list_of_filenames).
        """
        if not root_dir or not os.path.exists(root_dir) or not os.path.isdir(root_dir):
            return []

        leaf_dirs = []
        for dirpath, dirnames, filenames in os.walk(root_dir):
            if os.path.abspath(dirpath) == os.path.abspath(root_dir):
                continue

            valid_subdirs = [d for d in dirnames if not d.startswith('.') and not d.startswith('_')]
            has_deliverables = any(
                f.lower().endswith((".gpkg", ".xlsx", ".xls")) and not f.startswith("~$") and not f.startswith("._")
                for f in filenames
            )

            # Last subfolder condition: no subdirectories or contains deliverables
            if not valid_subdirs or has_deliverables:
                leaf_dirs.append((dirpath, filenames))

        # Keep only the deepest leaf directories (no ancestor directories)
        clean_leafs = []
        abs_paths = [os.path.abspath(p[0]) for p in leaf_dirs]
        for idx, (path, files) in enumerate(leaf_dirs):
            p_abs = abs_paths[idx]
            is_ancestor = any(
                other_p != p_abs and other_p.startswith(p_abs + os.sep)
                for other_p in abs_paths
            )
            if not is_ancestor:
                clean_leafs.append((path, files))

        return clean_leafs

    def scan_output_deliverables(
        self,
        root_dir: str,
        scope: str = "subfolders",
        region_filter: Optional[str] = None,
        province_filter: Optional[str] = None,
        search: Optional[str] = None,
        status_filter: Optional[str] = None,
        progress_callback: Optional[Callable[[int, str], None]] = None
    ) -> Dict[str, Any]:
        """
        Scans all output deliverables (GPKG, Final EARF, MIS EARF) under root_dir.
        Checks the last subfolder in the root directory for the count of total municipalities.
        Supports scopes:
          - 'subfolders' / 'disk': counts and inspects the last subfolders (leaf municipal folders) in root_dir.
          - 'uploaded': batch uploaded municipalities in current session.
          - 'processed': matched municipalities.
          - 'all': nationwide POPCEN municipalities.
        """
        # If root_dir is unreachable (e.g. disconnected network drive), return cached records to preserve deliverables state
        if root_dir and not os.path.exists(root_dir):
            saved = self.get_saved_monitoring_records()
            if saved:
                comp = sum(1 for r in saved if r.get("status") == "COMPLETE")
                part = sum(1 for r in saved if r.get("status") == "PARTIAL")
                miss = sum(1 for r in saved if r.get("status") == "MISSING")
                gpkg_cnt = sum(1 for r in saved if r.get("gpkg", {}).get("exists"))
                earf_cnt = sum(1 for r in saved if r.get("final_earf", {}).get("exists"))
                mis_cnt = sum(1 for r in saved if r.get("mis_earf", {}).get("exists"))
                pcd_cnt = sum(1 for r in saved if r.get("pcd_earf", {}).get("exists"))
                pct_comp = round((comp / 1655 * 100), 1)
                return {
                    "root_dir": root_dir,
                    "total": 1655,
                    "total_municipalities": 1655,
                    "complete": comp,
                    "complete_count": comp,
                    "partial": part,
                    "partial_count": part,
                    "missing": miss,
                    "missing_count": miss,
                    "gpkg_ready": gpkg_cnt,
                    "final_earf_ready": earf_cnt,
                    "mis_earf_ready": mis_cnt,
                    "pcd_earf_ready": pcd_cnt,
                    "completion_percentage": pct_comp,
                    "records": saved,
                }

        candidates = []  # list of (c_code, mun_name, target_folder)
        seen_folders = set()
        seen_codes = set()

        # Pre-fetch lookup from popcen_records for matching and hierarchy cache
        lookup_list = []
        hier_map = {}
        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("""
                    SELECT DISTINCT SUBSTR(geocode, 1, 5), areaname, province_code, region_code 
                    FROM popcen_records 
                    WHERE geographic_level LIKE '%3 - City%' AND geocode IS NOT NULL
                    ORDER BY areaname
                """)
                for r in cur.fetchall():
                    lookup_list.append((str(r[0]).strip(), str(r[1]).strip(), str(r[2]).strip(), str(r[3]).strip()))

                cur.execute("SELECT DISTINCT province_code, areaname FROM popcen_records WHERE geographic_level LIKE '%2 - Prov%'")
                prov_map = {str(r[0]).strip(): str(r[1]).strip() for r in cur.fetchall()}

                cur.execute("SELECT DISTINCT region_code, areaname FROM popcen_records WHERE geographic_level LIKE '%1 - Reg%'")
                reg_map = {str(r[0]).strip(): str(r[1]).strip() for r in cur.fetchall()}

            for code, name, pcode, rcode in lookup_list:
                hier_map[code] = {
                    "city_mun": name,
                    "province": prov_map.get(pcode, ""),
                    "region": reg_map.get(rcode, ""),
                    "pppmm": code[:5] if len(code) >= 5 else code,
                }
        except Exception:
            pass

        # Check last subfolders in root_dir
        leafs = self.find_last_subfolders_in_root(root_dir) if (root_dir and os.path.exists(root_dir)) else []

        if scope in ("subfolders", "disk", "root") or (scope == "uploaded" and leafs):
            for folder_path, files in leafs:
                norm_folder = os.path.normpath(folder_path)
                if norm_folder in seen_folders:
                    continue
                seen_folders.add(norm_folder)

                mun_folder = os.path.basename(folder_path)
                parent_dir = os.path.dirname(folder_path)
                prov_folder = os.path.basename(parent_dir) if parent_dir != root_dir else ""
                grandparent_dir = os.path.dirname(parent_dir) if parent_dir != root_dir else ""
                reg_folder = os.path.basename(grandparent_dir) if grandparent_dir != root_dir else ""

                c_code = ""
                pppmm = ""
                # 1. Check for 5-digit code in file names
                for f in files:
                    m = re.match(r'^(\d{5})_', f)
                    if m:
                        pppmm = m.group(1)
                        c_code = pppmm
                        break

                # 2. Match folder name + province against database
                if not c_code and lookup_list:
                    for code, aname, pcode, rcode in lookup_list:
                        if _match_hier_names(mun_folder, aname):
                            if prov_folder:
                                hier_chk = hier_map.get(code) or self.get_citymun_hierarchy(code)
                                if _match_hier_names(prov_folder, hier_chk.get("province", "")):
                                    c_code = code[:5]
                                    pppmm = c_code
                                    break
                            else:
                                c_code = code[:5]
                                pppmm = c_code
                                break
                    if not c_code:
                        for code, aname, pcode, rcode in lookup_list:
                            if _match_hier_names(mun_folder, aname):
                                c_code = code[:5]
                                pppmm = c_code
                                break

                if c_code:
                    seen_codes.add(c_code)

                candidates.append((c_code or mun_folder, mun_folder, folder_path))

            # Ensure the full nationwide universe of 1,655 cities/municipalities is included
            # so the Total Cities/Municipalities count is fixed at 1,655 as required.
            if lookup_list:
                for code, aname, pcode, rcode in lookup_list:
                    c5 = code[:5]
                    if c5 not in seen_codes:
                        seen_codes.add(c5)
                        candidates.append((c5, aname, None))

        elif scope == "processed":
            raw_list = self.get_processed_citymuns()
            for item in raw_list:
                c = item["code"][:5]
                if c not in seen_codes:
                    seen_codes.add(c)
                    candidates.append((c, item.get("name", ""), None))
        elif scope == "all":
            if lookup_list:
                for code, aname, pcode, rcode in lookup_list:
                    c5 = code[:5]
                    if c5 not in seen_codes:
                        seen_codes.add(c5)
                        candidates.append((c5, aname, None))
            else:
                try:
                    with self._get_connection() as conn:
                        cur = conn.cursor()
                        cur.execute("""
                            SELECT DISTINCT SUBSTR(geocode, 1, 5), areaname 
                            FROM popcen_records 
                            WHERE geographic_level LIKE '%3 - City%' AND geocode IS NOT NULL
                            ORDER BY areaname
                        """)
                        for r in cur.fetchall():
                            c = str(r[0]).strip()[:5]
                            if c and c not in seen_codes:
                                seen_codes.add(c)
                                candidates.append((c, str(r[1]).strip(), None))
                except Exception:
                    pass
        else: # uploaded and no subfolders found on disk
            raw_list = self.get_uploaded_citymuns()
            for item in raw_list:
                c = item["code"][:5]
                if c not in seen_codes:
                    seen_codes.add(c)
                    candidates.append((c, item.get("name", ""), None))

        total_candidates = len(candidates)
        all_records = []

        for idx, (c_code, mun_name, target_folder) in enumerate(candidates, start=1):
            if progress_callback and total_candidates > 0 and (idx % 25 == 0 or idx == total_candidates):
                pct = int((idx / total_candidates) * 100)
                if progress_callback(pct, f"Checking municipality {idx}/{total_candidates} ({mun_name or c_code})...") is False:
                    break

            hier = hier_map.get(c_code, {})
            if not hier:
                hier = self.get_citymun_hierarchy(c_code) if (c_code and len(c_code) in (5, 6) and c_code.isdigit()) else {}
            if mun_name and not hier.get("city_mun"):
                hier["city_mun"] = mun_name
            if target_folder:
                p_dir = os.path.dirname(target_folder)
                gp_dir = os.path.dirname(p_dir)
                if not hier.get("province") and p_dir != root_dir:
                    hier["province"] = os.path.basename(p_dir)
                if not hier.get("region") and gp_dir != root_dir:
                    hier["region"] = os.path.basename(gp_dir)

            if target_folder:
                rec = self.detect_deliverables_for_citymun(root_dir, c_code, hier, target_folder=target_folder)
                rec["folder_path"] = target_folder
                rec["folder_exists"] = True
            else:
                # Fast construction for municipalities not present on disk
                clean_cm = re.sub(r'\s*\([^)]*\)', '', hier.get("city_mun") or mun_name or c_code)
                clean_cm = re.sub(r'[^a-zA-Z0-9]+', '_', clean_cm).strip('_').lower() or "ea2026"
                pppmm = c_code[:5] if len(c_code) >= 5 else c_code
                rec = {
                    "code": pppmm,
                    "pppmm": pppmm,
                    "name": hier.get("city_mun") or mun_name or c_code,
                    "clean_name": clean_cm,
                    "province": hier.get("province", ""),
                    "region": hier.get("region", ""),
                    "folder_path": "",
                    "folder_exists": False,
                    "gpkg": {"exists": False, "filename": "", "path": "", "size": 0, "size_str": "-", "mtime": 0, "mtime_str": "-", "layer_name": "", "feature_count": 0},
                    "final_earf": {"exists": False, "filename": "", "path": "", "size": 0, "size_str": "-", "mtime": 0, "mtime_str": "-"},
                    "mis_earf": {"exists": False, "filename": "", "path": "", "size": 0, "size_str": "-", "mtime": 0, "mtime_str": "-"},
                    "pcd_earf": {"exists": False, "filename": "", "path": "", "size": 0, "size_str": "-", "mtime": 0, "mtime_str": "-"},
                    "status": "MISSING",
                    "completion_ratio": "0/4",
                    "last_modified": 0,
                    "last_modified_str": "-",
                    "has_matching_data": False,
                }

            # Apply region filter if specified
            if region_filter and region_filter != "All Regions":
                rf_clean = region_filter.strip().lower()
                r_code = rf_clean[:2] if len(rf_clean) >= 2 and rf_clean[:2].isdigit() else ""
                rec_r = (rec["region"] or "").lower()
                if r_code and r_code not in rec_r and rf_clean not in rec_r:
                    continue
                elif not r_code and rf_clean not in rec_r:
                    continue

            # Apply province filter if specified
            if province_filter and province_filter != "All Provinces":
                pf_clean = province_filter.strip().lower()
                p_code = pf_clean[:3] if len(pf_clean) >= 3 and pf_clean[:3].isdigit() else ""
                rec_p = (rec["province"] or "").lower()
                if p_code and p_code not in rec_p and pf_clean not in rec_p:
                    continue
                elif not p_code and pf_clean not in rec_p:
                    continue

            # Apply search filter if specified
            if search:
                s_lower = search.strip().lower()
                pcd_fname = rec.get("pcd_earf", {}).get("filename", "")
                searchable = f"{rec['code']} {rec['pppmm']} {rec['name']} {rec['province']} {rec['region']} {rec['gpkg']['filename']} {rec['final_earf']['filename']} {rec['mis_earf']['filename']} {pcd_fname}".lower()
                if s_lower not in searchable:
                    continue

            # Apply status filter if specified
            if status_filter and status_filter != "All Statuses":
                sf = status_filter.strip()
                if sf in ("Complete (4/4)", "Complete (3/3)") and rec["status"] != "COMPLETE":
                    continue
                elif sf in ("Partial (1-3/4)", "Partial (1-2/3)") and rec["status"] != "PARTIAL":
                    continue
                elif sf in ("Missing All (0/4)", "Missing All (0/3)") and rec["status"] != "MISSING":
                    continue
                elif sf == "Missing GPKG" and rec["gpkg"]["exists"]:
                    continue
                elif sf == "Missing Final EARF" and rec["final_earf"]["exists"]:
                    continue
                elif sf == "Missing MIS EARF" and rec["mis_earf"]["exists"]:
                    continue
                elif sf == "Missing PCD EARF" and rec.get("pcd_earf", {}).get("exists"):
                    continue

            all_records.append(rec)

        # Deduplicate by city_mun_code (e.g. municipalities present in two province/region folders)
        dedup_by_code = {}
        for r in all_records:
            c_key = str(r.get("code") or r.get("folder_path") or "").strip()
            if not c_key:
                continue
            prev = dedup_by_code.get(c_key)
            if prev is None:
                dedup_by_code[c_key] = r
            else:
                def _rec_rank(item):
                    fp = str(item.get("folder_path") or "")
                    r_name = str(item.get("region") or "")
                    p_name = str(item.get("province") or "")
                    reg_match = 1 if (r_name and _match_hier_names(fp, r_name)) else 0
                    prov_match = 1 if (p_name and _match_hier_names(fp, p_name)) else 0
                    files_cnt = sum([
                        1 if item.get("gpkg", {}).get("exists") else 0,
                        1 if item.get("final_earf", {}).get("exists") else 0,
                        1 if item.get("mis_earf", {}).get("exists") else 0,
                        1 if item.get("pcd_earf", {}).get("exists") else 0,
                    ])
                    g_sz = int(item.get("gpkg", {}).get("size") or 0)
                    has_nonempty_gpkg = 1 if g_sz > 102400 else 0
                    max_mt = max(
                        float(item.get("gpkg", {}).get("mtime") or 0.0),
                        float(item.get("final_earf", {}).get("mtime") or 0.0),
                        float(item.get("mis_earf", {}).get("mtime") or 0.0),
                        float(item.get("pcd_earf", {}).get("mtime") or 0.0),
                    )
                    return (reg_match, prov_match, files_cnt, has_nonempty_gpkg, g_sz, max_mt)
                if _rec_rank(r) > _rec_rank(prev):
                    dedup_by_code[c_key] = r
        all_records = list(dedup_by_code.values())

        all_records.sort(key=lambda r: (r["region"] or "", r["province"] or "", r["name"] or ""))

        FIXED_TOTAL_CITIES_MUN = 1655
        tot = len(all_records)
        comp = sum(1 for r in all_records if r["status"] == "COMPLETE")
        part = sum(1 for r in all_records if r["status"] == "PARTIAL")
        miss = sum(1 for r in all_records if r["status"] == "MISSING")
        gpkg_cnt = sum(1 for r in all_records if r["gpkg"]["exists"])
        earf_cnt = sum(1 for r in all_records if r["final_earf"]["exists"])
        mis_cnt = sum(1 for r in all_records if r["mis_earf"]["exists"])
        pcd_cnt = sum(1 for r in all_records if r.get("pcd_earf", {}).get("exists"))
        pct_comp = round((comp / FIXED_TOTAL_CITIES_MUN * 100), 1)

        # Preserve cached EA parity counts when file mtimes have not changed
        try:
            cached_ea = {}
            with self._get_connection() as conn:
                for row in conn.execute(
                    "SELECT city_mun_code, gpkg_ea_count, gpkg_ea_mtime, "
                    "final_earf_ea_count, final_earf_ea_mtime, "
                    "mis_earf_ea_count, mis_earf_ea_mtime, "
                    "pcd_earf_ea_count, pcd_earf_ea_mtime "
                    "FROM dashboard_monitoring_records"
                ).fetchall():
                    cached_ea[str(row[0])] = row[1:]
            for r in all_records:
                c_row = cached_ea.get(str(r.get("code") or ""))
                if not c_row:
                    continue
                g_c, g_mt, fe_c, fe_mt, me_c, me_mt, pe_c, pe_mt = c_row
                if r["gpkg"]["exists"] and g_c is not None and g_c >= 0 and abs((r["gpkg"].get("mtime") or 0.0) - (g_mt or 0.0)) < 0.01:
                    r["gpkg"]["ea_count"] = int(g_c)
                    r["gpkg"]["ea_mtime"] = float(g_mt or 0.0)
                if r["final_earf"]["exists"] and fe_c is not None and fe_c >= 0 and abs((r["final_earf"].get("mtime") or 0.0) - (fe_mt or 0.0)) < 0.01:
                    r["final_earf"]["ea_count"] = int(fe_c)
                    r["final_earf"]["ea_mtime"] = float(fe_mt or 0.0)
                if r["mis_earf"]["exists"] and me_c is not None and me_c >= 0 and abs((r["mis_earf"].get("mtime") or 0.0) - (me_mt or 0.0)) < 0.01:
                    r["mis_earf"]["ea_count"] = int(me_c)
                    r["mis_earf"]["ea_mtime"] = float(me_mt or 0.0)
                if r.get("pcd_earf", {}).get("exists") and pe_c is not None and pe_c >= 0 and abs((r["pcd_earf"].get("mtime") or 0.0) - (pe_mt or 0.0)) < 0.01:
                    r["pcd_earf"]["ea_count"] = int(pe_c)
                    r["pcd_earf"]["ea_mtime"] = float(pe_mt or 0.0)
                r["ea_parity"] = self.compute_ea_parity(r)
        except Exception:
            pass

        # Persist scan results in SQLite so the dashboard keeps the records across sessions
        try:
            self.save_monitoring_records(all_records, root_dir)
        except Exception as e_save:
            print(f"Warning: Failed to persist dashboard monitoring records: {e_save}")

        return {
            "root_dir": root_dir,
            "total": FIXED_TOTAL_CITIES_MUN,
            "total_municipalities": FIXED_TOTAL_CITIES_MUN,
            "complete": comp,
            "complete_count": comp,
            "partial": part,
            "partial_count": part,
            "missing": miss,
            "missing_count": miss,
            "gpkg_ready": gpkg_cnt,
            "final_earf_ready": earf_cnt,
            "mis_earf_ready": mis_cnt,
            "pcd_earf_ready": pcd_cnt,
            "completion_percentage": pct_comp,
            "records": all_records,
        }

    def export_monitoring_report_csv(self, out_csv: str, records: List[Dict[str, Any]]) -> int:
        """Exports the monitoring status of all given records to a CSV report."""
        import csv
        os.makedirs(os.path.dirname(os.path.abspath(out_csv)), exist_ok=True)
        with open(out_csv, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow([
                "Region", "Province", "City / Municipality", "PSGC Code", "5-Digit Code",
                "Deliverables Status", "Completion",
                "Output GPKG Status", "Output GPKG File", "Output GPKG Size",
                "Final EARF Status", "Final EARF File", "Final EARF Size",
                "MIS EARF Status", "MIS EARF File", "MIS EARF Size",
                "PCD EARF Status", "PCD EARF File", "PCD EARF Size",
                "Subfolder Path", "Folder Exists", "Last Modified"
            ])
            for r in records:
                c5 = str(r.get("pppmm") or r.get("code") or "")[:5]
                pcd = r.get("pcd_earf", {})
                writer.writerow([
                    r.get("region", ""),
                    r.get("province", ""),
                    r.get("name", ""),
                    c5,
                    c5,
                    r.get("status", ""),
                    r.get("completion_ratio", ""),
                    "READY" if r["gpkg"]["exists"] else "MISSING",
                    r["gpkg"]["filename"],
                    r["gpkg"]["size_str"],
                    "READY" if r["final_earf"]["exists"] else "MISSING",
                    r["final_earf"]["filename"],
                    r["final_earf"]["size_str"],
                    "READY" if r["mis_earf"]["exists"] else "MISSING",
                    r["mis_earf"]["filename"],
                    r["mis_earf"]["size_str"],
                    "READY" if pcd.get("exists") else "MISSING",
                    pcd.get("filename", ""),
                    pcd.get("size_str", ""),
                    r.get("folder_path", ""),
                    "YES" if r.get("folder_exists") else "NO",
                    r.get("last_modified", ""),
                ])
        return len(records)

    def save_monitoring_records(self, records: List[Dict[str, Any]], root_dir: str = "") -> int:
        """Persists monitoring records into SQLite so the dashboard keeps the records across sessions."""
        if not records:
            return 0
        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                if root_dir:
                    cur.execute(
                        "INSERT OR REPLACE INTO dashboard_settings (key, value) VALUES ('monitoring_root_dir', ?)",
                        (root_dir,)
                    )
                sql = """
                INSERT OR REPLACE INTO dashboard_monitoring_records (
                    city_mun_code, region, province, city_mun, pppmm, status,
                    gpkg_exists, gpkg_filename, gpkg_path, gpkg_size, gpkg_size_str, gpkg_mtime, gpkg_mtime_str, gpkg_feature_count,
                    final_earf_exists, final_earf_filename, final_earf_path, final_earf_size, final_earf_size_str, final_earf_mtime, final_earf_mtime_str,
                    mis_earf_exists, mis_earf_filename, mis_earf_path, mis_earf_size, mis_earf_size_str, mis_earf_mtime, mis_earf_mtime_str,
                    pcd_earf_exists, pcd_earf_filename, pcd_earf_path, pcd_earf_size, pcd_earf_size_str, pcd_earf_mtime, pcd_earf_mtime_str,
                    gpkg_ea_count, gpkg_ea_mtime,
                    final_earf_ea_count, final_earf_ea_mtime,
                    mis_earf_ea_count, mis_earf_ea_mtime,
                    pcd_earf_ea_count, pcd_earf_ea_mtime,
                    ea_parity,
                    subfolder_path, subfolder_exists, last_modified, last_modified_str, last_scanned
                ) VALUES (
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?,
                    ?, ?,
                    ?, ?,
                    ?, ?,
                    ?, ?,
                    ?,
                    ?, ?, ?, ?, CURRENT_TIMESTAMP
                );
                """
                params = []
                for r in records:
                    g = r.get("gpkg", {})
                    fe = r.get("final_earf", {})
                    me = r.get("mis_earf", {})
                    pe = r.get("pcd_earf", {})
                    c_code = r.get("code") or r.get("city_mun_code") or ""
                    if not c_code:
                        continue
                    params.append((
                        c_code,
                        r.get("region") or "",
                        r.get("province") or "",
                        r.get("name") or r.get("city_mun") or "",
                        r.get("pppmm") or "",
                        r.get("status") or "MISSING",
                        1 if g.get("exists") else 0,
                        g.get("filename") or "",
                        g.get("path") or "",
                        g.get("size") or 0,
                        g.get("size_str") or "",
                        g.get("mtime") or 0.0,
                        g.get("mtime_str") or "",
                        g.get("feature_count") or 0,
                        1 if fe.get("exists") else 0,
                        fe.get("filename") or "",
                        fe.get("path") or "",
                        fe.get("size") or 0,
                        fe.get("size_str") or "",
                        fe.get("mtime") or 0.0,
                        fe.get("mtime_str") or "",
                        1 if me.get("exists") else 0,
                        me.get("filename") or "",
                        me.get("path") or "",
                        me.get("size") or 0,
                        me.get("size_str") or "",
                        me.get("mtime") or 0.0,
                        me.get("mtime_str") or "",
                        1 if pe.get("exists") else 0,
                        pe.get("filename") or "",
                        pe.get("path") or "",
                        pe.get("size") or 0,
                        pe.get("size_str") or "",
                        pe.get("mtime") or 0.0,
                        pe.get("mtime_str") or "",
                        g.get("ea_count") if g.get("ea_count") is not None else -1,
                        g.get("ea_mtime") or 0.0,
                        fe.get("ea_count") if fe.get("ea_count") is not None else -1,
                        fe.get("ea_mtime") or 0.0,
                        me.get("ea_count") if me.get("ea_count") is not None else -1,
                        me.get("ea_mtime") or 0.0,
                        pe.get("ea_count") if pe.get("ea_count") is not None else -1,
                        pe.get("ea_mtime") or 0.0,
                        r.get("ea_parity") or self.compute_ea_parity(r),
                        r.get("folder_path") or r.get("subfolder_path") or "",
                        1 if r.get("folder_exists") or r.get("subfolder_exists") else 0,
                        r.get("last_modified") or 0.0,
                        r.get("last_modified_str") or "",
                    ))
                if params:
                    cur.executemany(sql, params)
                    conn.commit()
                return len(params)
        except Exception as e:
            print(f"Error saving monitoring records: {e}")
            return 0

    def get_saved_monitoring_records(self) -> List[Dict[str, Any]]:
        """Loads cached monitoring records from SQLite so dashboard displays instantly without re-scanning."""
        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT * FROM dashboard_monitoring_records ORDER BY region, province, city_mun;")
                rows = cur.fetchall()
                records = []
                for row in rows:
                    r_dict = dict(row)
                    c_code = r_dict.get("city_mun_code", "")
                    m_name = r_dict.get("city_mun", "")
                    clean_cm = re.sub(r'\s*\([^)]*\)', '', m_name)
                    clean_cm = re.sub(r'[^a-zA-Z0-9]+', '_', clean_cm).strip('_').lower()
                    
                    g_exists = bool(r_dict.get("gpkg_exists"))
                    fe_exists = bool(r_dict.get("final_earf_exists"))
                    me_exists = bool(r_dict.get("mis_earf_exists"))
                    pe_exists = bool(r_dict.get("pcd_earf_exists"))
                    
                    ready_cnt = sum([1 if g_exists else 0, 1 if fe_exists else 0, 1 if me_exists else 0, 1 if pe_exists else 0])
                    comp_ratio = f"{ready_cnt}/4"

                    reg_v = r_dict.get("region", "") or ""
                    prov_v = r_dict.get("province", "") or ""
                    sf_p = r_dict.get("subfolder_path", "") or ""
                    if (not reg_v or not prov_v) and sf_p:
                        norm_sf = sf_p.replace("/", os.sep).rstrip(os.sep)
                        p_dir = os.path.dirname(norm_sf)
                        gp_dir = os.path.dirname(p_dir)
                        if not prov_v and p_dir and os.path.basename(p_dir):
                            prov_v = os.path.basename(p_dir)
                        if not reg_v and gp_dir and os.path.basename(gp_dir):
                            reg_v = os.path.basename(gp_dir)

                    records.append({
                        "code": c_code,
                        "name": m_name,
                        "clean_name": clean_cm,
                        "region": reg_v,
                        "province": prov_v,
                        "pppmm": r_dict.get("pppmm", ""),
                        "status": r_dict.get("status", "MISSING"),
                        "completion_ratio": comp_ratio,
                        "has_matching_data": True,
                        "gpkg": {
                            "exists": g_exists,
                            "filename": r_dict.get("gpkg_filename", ""),
                            "path": r_dict.get("gpkg_path", ""),
                            "size": r_dict.get("gpkg_size", 0),
                            "size_str": r_dict.get("gpkg_size_str", ""),
                            "mtime": r_dict.get("gpkg_mtime", 0.0),
                            "mtime_str": r_dict.get("gpkg_mtime_str", ""),
                            "feature_count": r_dict.get("gpkg_feature_count", 0),
                            "ea_count": r_dict.get("gpkg_ea_count") if r_dict.get("gpkg_ea_count") is not None else -1,
                            "ea_mtime": r_dict.get("gpkg_ea_mtime") or 0.0,
                        },
                        "final_earf": {
                            "exists": fe_exists,
                            "filename": r_dict.get("final_earf_filename", ""),
                            "path": r_dict.get("final_earf_path", ""),
                            "size": r_dict.get("final_earf_size", 0),
                            "size_str": r_dict.get("final_earf_size_str", ""),
                            "mtime": r_dict.get("final_earf_mtime", 0.0),
                            "mtime_str": r_dict.get("final_earf_mtime_str", ""),
                            "ea_count": r_dict.get("final_earf_ea_count") if r_dict.get("final_earf_ea_count") is not None else -1,
                            "ea_mtime": r_dict.get("final_earf_ea_mtime") or 0.0,
                        },
                        "mis_earf": {
                            "exists": me_exists,
                            "filename": r_dict.get("mis_earf_filename", ""),
                            "path": r_dict.get("mis_earf_path", ""),
                            "size": r_dict.get("mis_earf_size", 0),
                            "size_str": r_dict.get("mis_earf_size_str", ""),
                            "mtime": r_dict.get("mis_earf_mtime", 0.0),
                            "mtime_str": r_dict.get("mis_earf_mtime_str", ""),
                            "ea_count": r_dict.get("mis_earf_ea_count") if r_dict.get("mis_earf_ea_count") is not None else -1,
                            "ea_mtime": r_dict.get("mis_earf_ea_mtime") or 0.0,
                        },
                        "pcd_earf": {
                            "exists": pe_exists,
                            "filename": r_dict.get("pcd_earf_filename", ""),
                            "path": r_dict.get("pcd_earf_path", ""),
                            "size": r_dict.get("pcd_earf_size", 0),
                            "size_str": r_dict.get("pcd_earf_size_str", ""),
                            "mtime": r_dict.get("pcd_earf_mtime", 0.0),
                            "mtime_str": r_dict.get("pcd_earf_mtime_str", ""),
                            "ea_count": r_dict.get("pcd_earf_ea_count") if r_dict.get("pcd_earf_ea_count") is not None else -1,
                            "ea_mtime": r_dict.get("pcd_earf_ea_mtime") or 0.0,
                        },
                        "ea_parity": r_dict.get("ea_parity") or "UNCHECKED",
                        "folder_path": r_dict.get("subfolder_path", ""),
                        "subfolder_path": r_dict.get("subfolder_path", ""),
                        "folder_exists": bool(r_dict.get("subfolder_exists")),
                        "subfolder_exists": bool(r_dict.get("subfolder_exists")),
                        "last_modified": r_dict.get("last_modified", 0.0),
                        "last_modified_str": r_dict.get("last_modified_str", ""),
                        "last_scanned": r_dict.get("last_scanned", ""),
                    })
                return records
        except Exception as e:
            print(f"Error loading saved monitoring records: {e}")
            return []

    @staticmethod
    def count_gpkg_eas(gpkg_path: str) -> int:
        """Returns polygon feature count in a GeoPackage file, or -1 on error."""
        if not gpkg_path or not os.path.exists(gpkg_path):
            return -1
        try:
            with sqlite3.connect(f"file:{gpkg_path}?mode=ro", uri=True) as gconn:
                cur = gconn.cursor()
                tbl_row = cur.execute(
                    "SELECT table_name FROM gpkg_contents WHERE data_type = 'features' LIMIT 1"
                ).fetchone()
                if not tbl_row:
                    return -1
                tbl_name = str(tbl_row[0]).replace('"', '""')
                cnt_row = cur.execute(f'SELECT COUNT(*) FROM "{tbl_name}"').fetchone()
                return int(cnt_row[0]) if cnt_row else 0
        except Exception:
            return -1

    @staticmethod
    def count_excel_eas(xlsx_path: str, kind: str) -> int:
        """
        Counts 2026 EA rows in a deliverable Excel file:
          - final_earf: rows >= 6 where Col K (idx 10, Final Enumeration Area Code) is non-empty
          - pcd_earf:   rows >= 6 where Col I (idx 8, Final Enumeration Area Code) is non-empty
          - mis_earf:   highest numeric value in Col G (col 7) from rows >= 2
        Returns -1 if file does not exist or cannot be read.
        """
        if not xlsx_path or not os.path.exists(xlsx_path):
            return -1
        wb = None
        try:
            import openpyxl
            wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
            ws = wb.active
            count = 0
            if kind == "final_earf":
                for row in ws.iter_rows(min_row=6, min_col=11, max_col=11, values_only=True):
                    v = row[0]
                    if v is not None and str(v).strip().lower() not in ("", "nan", "none", "null"):
                        count += 1
            elif kind == "pcd_earf":
                for row in ws.iter_rows(min_row=6, min_col=9, max_col=9, values_only=True):
                    v = row[0]
                    if v is not None and str(v).strip().lower() not in ("", "nan", "none", "null"):
                        count += 1
            elif kind == "mis_earf":
                max_g = 0
                for row in ws.iter_rows(min_row=2, min_col=7, max_col=7, values_only=True):
                    v = row[0]
                    if v is None:
                        continue
                    try:
                        num = int(round(float(str(v).replace(",", "").strip())))
                        if num > max_g:
                            max_g = num
                    except Exception:
                        continue
                count = max_g
            return count
        except Exception:
            return -1
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass

    @staticmethod
    def compute_ea_parity(rec: Dict[str, Any]) -> str:
        """Computes EA parity across existing deliverables: MATCH, MISMATCH, PARTIAL, or UNCHECKED."""
        present_counts = []
        for key in ("gpkg", "final_earf", "mis_earf", "pcd_earf"):
            d = rec.get(key) or {}
            if d.get("exists"):
                cnt = d.get("ea_count", -1)
                if cnt is None or int(cnt) < 0:
                    return "UNCHECKED"
                present_counts.append(int(cnt))
        if not present_counts:
            return "UNCHECKED"
        if len(set(present_counts)) > 1:
            return "MISMATCH"
        return "MATCH" if len(present_counts) == 4 else "PARTIAL"

    def verify_record_ea_counts(self, rec: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
        """Counts EAs for a single monitoring record (using mtime cache unless force=True)."""
        g = rec.get("gpkg", {})
        if g.get("exists") and g.get("path"):
            mt = float(g.get("mtime") or 0.0)
            if force or int(g.get("ea_count", -1)) < 0 or abs(mt - float(g.get("ea_mtime") or 0.0)) >= 0.01:
                fc = g.get("feature_count")
                cnt = int(fc) if (not force and fc is not None and int(fc) > 0) else self.count_gpkg_eas(g["path"])
                if cnt < 0:
                    cnt = self.count_gpkg_eas(g["path"])
                g["ea_count"] = cnt
                g["ea_mtime"] = mt

        for key in ("final_earf", "mis_earf", "pcd_earf"):
            d = rec.get(key, {})
            if d.get("exists") and d.get("path"):
                mt = float(d.get("mtime") or 0.0)
                if force or int(d.get("ea_count", -1)) < 0 or abs(mt - float(d.get("ea_mtime") or 0.0)) >= 0.01:
                    d["ea_count"] = self.count_excel_eas(d["path"], key)
                    d["ea_mtime"] = mt

        rec["ea_parity"] = self.compute_ea_parity(rec)
        return rec

    def get_saved_monitoring_root_dir(self) -> str:
        """Retrieves the previously saved monitoring root directory."""
        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT value FROM dashboard_settings WHERE key = 'monitoring_root_dir';")
                row = cur.fetchone()
                return row[0] if row and row[0] else ""
        except Exception:
            return ""

    def update_single_municipality_deliverables(self, root_dir: str, city_mun_code: str) -> Optional[Dict[str, Any]]:
        """Re-checks deliverables for a single municipality on disk and updates the SQLite cache."""
        if not city_mun_code:
            return None
        hier = self.get_citymun_hierarchy(city_mun_code)
        rec = self.detect_deliverables_for_citymun(
            root_dir=root_dir,
            city_mun_code=city_mun_code,
            hier_info=hier
        )
        if rec:
            fp = rec.get("folder_path") or rec.get("subfolder_path") or ""
            if (not rec.get("region") or not rec.get("province")) and fp:
                norm_fp = fp.replace("/", os.sep).rstrip(os.sep)
                if root_dir and os.path.normcase(os.path.abspath(norm_fp)).startswith(os.path.normcase(os.path.abspath(root_dir))):
                    rel_parts = os.path.relpath(norm_fp, root_dir).split(os.sep)
                    if len(rel_parts) >= 3:
                        if not rec.get("region"):
                            rec["region"] = rel_parts[0]
                        if not rec.get("province"):
                            rec["province"] = rel_parts[1]
                    elif len(rel_parts) == 2 and not rec.get("region"):
                        rec["region"] = rel_parts[0]
                else:
                    p_dir = os.path.dirname(norm_fp)
                    gp_dir = os.path.dirname(p_dir)
                    if not rec.get("province") and p_dir:
                        rec["province"] = os.path.basename(p_dir)
                    if not rec.get("region") and gp_dir:
                        rec["region"] = os.path.basename(gp_dir)
            self.save_monitoring_records([rec], root_dir)
        return rec

    def store_qa_result(self, city_mun_code: str, summary: Dict[str, Any]):
        """Persists the QA audit summary for a municipality into SQLite."""
        if not city_mun_code or not summary:
            return
        import json
        raw_code = str(city_mun_code).strip()
        c_code = raw_code[:5] if len(raw_code) >= 5 else raw_code
        overall_status = str(summary.get("overall_status", "UNCHECKED"))
        score = float(summary.get("compliance_score", 0.0))
        tot_rules = int(summary.get("total_rules", 0))
        passed = int(summary.get("passed_count", 0))
        warnings = int(summary.get("warning_count", 0))
        failures = int(summary.get("failure_count", 0))
        feat_cnt = int(summary.get("feature_count", 0))
        disc_cnt = len(summary.get("discrepancies", []))
        summary_json = json.dumps(summary)

        with self._get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
            INSERT OR REPLACE INTO deliverables_qa_results (
                city_mun_code, overall_status, compliance_score, total_rules,
                passed_count, warning_count, failure_count, feature_count,
                discrepancies_count, summary_json, evaluated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """, (c_code, overall_status, score, tot_rules, passed, warnings, failures, feat_cnt, disc_cnt, summary_json))
            conn.commit()

    def get_qa_result(self, city_mun_code: str) -> Optional[Dict[str, Any]]:
        """Retrieves the cached QA audit summary for a municipality."""
        if not city_mun_code:
            return None
        import json
        raw_code = str(city_mun_code).strip()
        c_code = raw_code[:5] if len(raw_code) >= 5 else raw_code
        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT summary_json FROM deliverables_qa_results WHERE city_mun_code = ?", (c_code,))
                row = cur.fetchone()
                if row and row[0]:
                    return json.loads(row[0])
        except Exception:
            pass
        return None

    def get_all_qa_results(self) -> Dict[str, Dict[str, Any]]:
        """Retrieves high-level QA results for all municipalities mapped by city_mun_code."""
        results = {}
        try:
            with self._get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT city_mun_code, overall_status, compliance_score, passed_count, warning_count, failure_count, discrepancies_count, evaluated_at FROM deliverables_qa_results")
                for r in cur.fetchall():
                    results[str(r[0])] = {
                        "overall_status": r[1],
                        "compliance_score": r[2],
                        "passed_count": r[3],
                        "warning_count": r[4],
                        "failure_count": r[5],
                        "discrepancies_count": r[6],
                        "evaluated_at": r[7],
                    }
        except Exception:
            pass
        return results


def _mp_init_worker(sys_paths: List[str], env_path: str = ""):
    """Initializes sys.path and PATH for spawned multi-core Excel export worker processes."""
    import sys
    if env_path:
        cur_p = os.environ.get("PATH", "")
        if env_path not in cur_p:
            os.environ["PATH"] = f"{env_path};{cur_p}" if cur_p else env_path
    for p in reversed(sys_paths or []):
        if p and p not in sys.path:
            sys.path.insert(0, p)


def mp_run_excel_export_job(job: Dict[str, Any]) -> Dict[str, Any]:
    """Top-level picklable worker function to export Final EARF, MIS, and PCD Excels on a dedicated CPU core."""
    db = POPCENDatabase(
        db_path=job["db_path"],
        earf_db_path=job["earf_db_path"],
        gpkg_db_path=job["gpkg_db_path"],
    )
    out_gpkg = job.get("out_gpkg") or ""
    gpkg_ref = out_gpkg if (job.get("exp_gpkg") and out_gpkg and os.path.exists(out_gpkg)) else None
    c_code = job["city_mun"]
    search = job.get("search", "")
    status = job.get("status", "All")
    ea_lifecycle = job.get("ea_lifecycle", "All")

    if job.get("do_earf"):
        db.export_filtered_matched_to_csv(
            out_csv=job["out_excel"],
            search=search,
            status=status,
            ea_lifecycle=ea_lifecycle,
            city_mun=c_code,
            out_gpkg_path=gpkg_ref,
        )
    if job.get("do_mis"):
        db.export_filtered_matched_to_mis_excel(
            out_excel=job["out_mis"],
            search=search,
            status=status,
            ea_lifecycle=ea_lifecycle,
            city_mun=c_code,
            out_gpkg_path=gpkg_ref,
        )
    if job.get("do_pcd"):
        db.export_filtered_matched_to_pcd_excel(
            out_excel=job["out_pcd"],
            search=search,
            status=status,
            ea_lifecycle=ea_lifecycle,
            city_mun=c_code,
            out_gpkg_path=gpkg_ref,
        )
    return {"city_mun": c_code, "pid": os.getpid(), "success": True}





