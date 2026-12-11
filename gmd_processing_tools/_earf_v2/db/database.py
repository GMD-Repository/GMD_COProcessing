# -*- coding: utf-8 -*-
# Copied from gmd_processing_tools/_coprocessing/db/database.py (commit a7f18b3) for EARF Post-Processing
# (v2), keeping only what _earf_v2 uses. Changed since: the POPCEN lookups of the MIS writer read the loaded rows
# (db/lookups.py); the database set-up / migration / query code V2 never reached and the old database-file name
# fallbacks are removed (MemoryStore supplies get_citymun_hierarchy and query_matched_records); plain relative
# imports; f_rec defined in the Output Summary. _coprocessing is not imported.
"""
Deliverable writers (EARF, MIS, PCD, Output Summary) and the shared EA recode / flag rules.

POPCENDatabase is the base of MemoryStore (store.py): its export methods call the store's
query_matched_records and get_citymun_hierarchy and read its loaded popcen / gpkg rows.
"""

import os
import re
import sqlite3
import collections
from datetime import datetime
import pandas as pd
from typing import Dict, List, Optional, Tuple, Any, Set

from .lookups import at_level, text

from ..core.algorithm import ea_code_of, to_whole_number_str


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


def find_gpkg_files_in_folder(folder_path: str, recursive: bool = False, pattern: str = "_latest") -> List[str]:
    """
    Scans folder_path for all GeoPackage files (.gpkg / .sqlite)
    matching pattern (default: '_latest', e.g. '*_latest.gpkg'),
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
            return pattern_matches

    return candidate_files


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
        (e.g. if base EAs are 001000, 002000, 003000, the new split '004003' becomes '004000'), in the order of
        the 2024 EAs they came from (Atok: 005002 from EA 002000 -> 004000, 004003 from EA 003000 -> 005000).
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
        # new pieces in the order of the 2024 EA each came from, then by their own code (user decision 2026-12-11)
        source_ea = {}
        for r, ent_key, kind, norm_nean, old_ean in record_entities:
            if kind == "DELINEATED":
                source_ea.setdefault(ent_key, old_ean)
        sorted_delineated = sorted(delineated_entities, key=lambda k: (sort_key(source_ea.get(k) or k), sort_key(k)))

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


def _dup_geocode_key(r: Dict[str, Any]) -> str:
    """FLAG-05's key: the final geocode, else the 2024 geocode with the new EA code (split pieces share the
    2024 geocode but not the code, so they are not duplicates)."""
    gc = str(r.get("geocode") or "").strip()
    final_gc = str(r.get("ea_geocode") or "").strip()
    if final_gc or not gc:
        return final_gc
    return f"{gc}|{str(r.get('new_enumeration_area_code') or r.get('new_ean') or '').strip()}"


def audit_matched_flags(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Evaluates 5 critical PSA cartography validation flags across reconciled records:
      - FLAG-01: Duplicate rows based on new enumeration area code within each Barangay.
      - FLAG-02: EA subject for delineation/merging not processed without remarks.
      - FLAG-03: Source year consistency against GPKG ea_type (Retained -> 2024, Others -> 2026).
      - FLAG-04: EA count should not be null, empty, or zero for pure EA records.
      - FLAG-05: No duplicate final 14-digit geocode across physical features.
      - FLAG-06: The Preliminary EARF and the EA GeoPackage disagree on the new EA code or the 2026 counts.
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
        final_gc = _dup_geocode_key(r)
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
            final_gc = _dup_geocode_key(r)
            if final_gc and geocode_counts[final_gc] > 1:
                flags.append("FLAG-05")
                notes.append(f"FLAG-05: Duplicate geocode detected ({geocode_counts[final_gc]} occurrences)")

            # FLAG-06: EARF vs GeoPackage on the same piece (the match uses the GeoPackage's values)
            diffs = []
            e_code, g_code = str(r.get("earf_new_ean") or ""), str(r.get("gpkg_new_ean") or "")
            if e_code and g_code and e_code != g_code:
                diffs.append(f"New EA Code EARF {e_code} vs GPKG {g_code}")
            for label, e_key, g_key in (("HH", "earf_hh_count", "gpkg_hh_count"),
                                        ("Bldg", "earf_bldg_count", "gpkg_bldg_count")):
                e_val, g_val = to_whole_number_str(r.get(e_key)), to_whole_number_str(r.get(g_key))
                if e_val and g_val and e_val != g_val:
                    diffs.append(f"{label} EARF {e_val} vs GPKG {g_val}")
            if diffs:
                flags.append("FLAG-06")
                notes.append(f"FLAG-06: {'; '.join(diffs)} (GeoPackage used)")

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


def _ean6_str(value: Any) -> str:
    s = str(value or "").strip().replace(".0", "")
    if s.isdigit() and len(s) < 6:
        s = f"{int(s):03d}000" if len(s) <= 3 else f"{int(s):06d}"
    return s


def split_families(b_recs: List[Dict[str, Any]]) -> Dict[int, Tuple[str, int, str]]:
    """The delineated 2024 EAs of one barangay and their pieces: {id(piece): (sort key, place, remark)}.

    The mother is the piece that keeps the 2024 code (else the lowest final code); its daughters sort right
    after it, and the remarks name the link (user decision 2026-12-11)."""
    groups = collections.defaultdict(list)
    for r in b_recs:
        if "MERG" not in str(r.get("ea_type") or r.get("ea_lifecycle") or "").upper():
            groups[_ean6_str(r.get("ean"))].append(r)
    out = {}
    for ean, pieces in groups.items():
        types = " ".join(str(p.get("ea_type") or p.get("ea_lifecycle") or "").upper() for p in pieces)
        if not ean or len(pieces) < 2 or not ("DELIN" in types or "SPLIT" in types):
            continue
        final = {id(p): _ean6_str(p.get("recoded_ean") or p.get("final_ean")) for p in pieces}
        pieces = sorted(pieces, key=lambda p: (final[id(p)] != ean, extract_sort_geocode(p)))
        key = extract_sort_geocode(pieces[0])
        for place, p in enumerate(pieces):
            prelim = _ean6_str(p.get("new_enumeration_area_code") or p.get("new_ean"))
            rem = (f"Delineated from EA {ean} into {', '.join(final[id(q)] for q in pieces)}" if place == 0
                   else f"Delineated from EA {ean} (Prelim {prelim})")
            out[id(p)] = (key, place, rem)
    return out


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

        # PCD: 2026 Preliminary EA covers Name (the final EA), Final EA Code, Household Count, Building Count,
        # Remarks (Cols H to L, cols 8 to 12; user decision 2026-12-11)
        ws1.merge_cells("H3:L3")
        ws1["H3"] = "2026 Preliminary EA"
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
    # Number of EAs sits under 2024 EARF: each 2024 EA counts once (a split one on its first row only)
    seen_2024, prov_row = set(), current_row
    tot_hh = 0
    tot_bldg = 0
    for r in records:
        try:
            # this total sits in the 2024 EARF columns: the same 2024 values as the EA rows below
            p_hh = r.get("no_of_households") or r.get("popcen_households") or r.get("number_of_households") or 0
            tot_hh += int(p_hh)
        except Exception:
            pass
        try:
            p_bldg = r.get("number_of_buildings") or 0
            tot_bldg += int(p_bldg)
        except Exception:
            pass

    # 1. Province Header Row (Row 6)
    prov_gc = f"{resolved_prov_code}00000000000"
    if is_pcd:
        prov_row_vals = [
            prov_gc, prov_gc, resolved_prov_code, "00", "000", "000000", "",
            resolved_prov_name,
            "", "", "", ""
        ]
    else:
        prov_row_vals = [
            prov_gc, resolved_prov_code, "00", "000", "000000", "",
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

    final_remarks = {}  # id(record) -> Sheet 1 Remarks, repeated in the Reconciliation Log (user decision 2026-12-11)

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
            families = split_families(b_recs)
            if is_pcd:  # the PCD lists the EAs by Final EA Code (user decision 2026-12-11)
                b_recs.sort(key=lambda r: (_ean6_str(r.get("recoded_ean") or r.get("new_enumeration_area_code")
                                                     or r.get("new_ean") or r.get("ean")), _extract_sort_geocode(r)))
            else:  # the Final EARF puts each daughter right under the EA it came from
                b_recs.sort(key=lambda r: families[id(r)][:2] if id(r) in families else (_extract_sort_geocode(r), 0))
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

                p_hh_val = r.get("no_of_households") or r.get("popcen_households") or r.get("number_of_households") or ""
                p_bldg_val = r.get("number_of_buildings") or ""  # 2024 estimate, not the 2026 building_count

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
                if not is_pcd and id(r) in families:  # name the link; keep any other PSO remark after it
                    rem_str = families[id(r)][2] + ("" if not rem_str or rem_str.lower().startswith("delineated from")
                                                    else f"; {rem_str}")
                final_remarks[id(r)] = rem_str

                is_merged = (ea_t == "MERGED")
                is_absorbed = (id(r) in absorbed_set) and not r.get("from_exported_gpkg")
                key_2024 = f"{bgy_gc}{ean_raw}"
                n_eas = "" if key_2024 in seen_2024 or (is_pcd and is_absorbed) else 1  # the PCD drops absorbed EAs
                if n_eas:
                    seen_2024.add(key_2024)

                if is_pcd:
                    if is_absorbed:
                        continue
                    # PCD column (7) sits under 2026 Preliminary EA: name the final EA (user decision 2026-12-11)
                    effective_name_ean = final_ea or prelim_ea or ean_raw
                    old_ea_gc = f"{p_c.zfill(3)}{m_c.zfill(2)}{b_code.zfill(3)}{ean_raw.zfill(6)}"
                    # PCD: Kept Household Count and Building Count from 2026 Preliminary EA (Cols J & K).
                    # Columns H (2024 HH Count), I (2024 Bldg Count), J (Prelim EA), N (EA Type), O (Source Year) removed.
                    # Column Remarks has values cleared. Added Old Geocode at left side of Prov column.
                    ea_row_vals = [
                        ea_gc, old_ea_gc, p_c, m_c, b_code, ean_raw, n_eas,
                        f"EA {effective_name_ean}",
                        final_ea,
                        int(e_hh_val) if str(e_hh_val).isdigit() else e_hh_val,
                        int(e_bldg_val) if str(e_bldg_val).isdigit() else e_bldg_val,
                        ""
                    ]
                elif is_absorbed:
                    # Absorbed EA in Final EARF: columns J, K, L, and M have NO values
                    effective_name_ean = ean_raw
                    ea_row_vals = [
                        ea_gc, p_c, m_c, b_code, ean_raw, n_eas,
                        f"EA {effective_name_ean}",
                        int(p_hh_val) if str(p_hh_val).isdigit() else p_hh_val,
                        int(p_bldg_val) if str(p_bldg_val).isdigit() else p_bldg_val,
                        "", "", "", "",  # J (prelim_ea), K (final_ea), L (household_count), M (building_count) are empty
                        ea_t, src_y, rem_str
                    ]
                else:
                    # Column (7) sits under 2024 EARF: name the 2024 (POPCEN) EA; an EA with none keeps its final code
                    effective_name_ean = ean_raw if ean_raw.strip("0") else (final_ea or prelim_ea or ean_raw)
                    ea_row_vals = [
                        ea_gc, p_c, m_c, b_code, ean_raw, n_eas,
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

    ws1.cell(row=prov_row, column=7 if is_pcd else 6, value=len(seen_2024))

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
                elif k == "earf_remarks" and id(r) in final_remarks:
                    val = final_remarks[id(r)]  # the same remark as Sheet 1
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
    metadata: Optional[Dict[str, str]] = None,
    popcen_rows: Optional[List[Dict[str, Any]]] = None,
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

    for r in at_level(popcen_rows, "1 - Region"):
        rc = text(r, "region_code").strip().zfill(2)
        reg_lookup[rc] = (text(r, "areaname").strip(), text(r, "geographic_name").strip())
    for r in at_level(popcen_rows, "2 - Province"):
        pc = text(r, "province_code").strip().zfill(3)
        prov_lookup[pc] = (text(r, "areaname").strip(), text(r, "geographic_name").strip(),
                           text(r, "region_code").strip().zfill(2))
    for r in at_level(popcen_rows, "3 - City"):
        pc, mc = text(r, "province_code").strip().zfill(3), text(r, "city_mun_code").strip().zfill(2)
        mun_lookup[(pc, mc)] = (text(r, "areaname").strip(), text(r, "geographic_name").strip())
    for r in at_level(popcen_rows, "4 - Barangay"):
        pc, mc = text(r, "province_code").strip().zfill(3), text(r, "city_mun_code").strip().zfill(2)
        bc = text(r, "barangay_code").strip().zfill(3)
        brgy_lookup[(pc, mc, bc)] = (text(r, "areaname").strip(), text(r, "geographic_name").strip())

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
        (FLAG-01 to FLAG-06) with details and recommended corrective actions.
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
        f_rec = pure_records[0]
        f_gc = str(f_rec.get("geocode") or "")
        if not resolved_prov_code and len(f_gc) >= 3:
            resolved_prov_code = f_gc[:3]
        if not resolved_mun_code and len(f_gc) >= 5:
            resolved_mun_code = f_gc[3:5]
        if not resolved_prov_name or not resolved_mun_name:
            if f_rec.get("province"):
                resolved_prov_name = resolved_prov_name or str(f_rec.get("province")).strip().upper()
            if f_rec.get("city_mun"):
                resolved_mun_name = resolved_mun_name or str(f_rec.get("city_mun")).strip().upper()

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
            if "FLAG-06" in flags_str:
                actions.append("Reconcile the Preliminary EARF with the EA GeoPackage; the deliverables use the GeoPackage values.")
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
        pppmm = str(city_mun_code)[:5] if len(str(city_mun_code)) >= 5 else str(city_mun_code)

        tree = self._get_root_subfolders_tree(root_dir)
        best_match = None
        best_score = 0

        for dirpath, folder_name, parent_name, gp_name, filenames, is_leaf in tree:
            score = 0

            # 1. 5-digit code match in folder name (e.g. '01915 - San Pedro', '01915_san_pedro', '01915')
            if pppmm and pppmm in folder_name:
                score += 80
                if folder_name.startswith(pppmm):
                    score += 20

            # 2. City / Municipality name match
            if mun_name:
                if _clean_hier_name(folder_name) == _clean_hier_name(mun_name):
                    score += 120
                elif _match_hier_names(folder_name, mun_name):
                    score += 65

            # 3. Existing deliverables or files with 5-digit code prefix inside folder
            if pppmm and any(f.startswith(f"{pppmm}_") or f.startswith(f"{pppmm}.") for f in filenames):
                score += 90

            if score > 0:
                if prov_name and _match_hier_names(parent_name, prov_name):
                    score += 30
                if reg_name:
                    top_dir = os.path.relpath(dirpath, root_dir).split(os.sep)[0]
                    if _match_hier_names(gp_name, reg_name) or _match_hier_names(top_dir, reg_name):
                        score += 40
                    elif any(kw in top_dir.lower() for kw in ("region", "ncr", "car", "barmm")):
                        score -= 40
                if is_leaf:
                    score += 15

                if score > best_score:
                    best_score = score
                    best_match = dirpath

        if best_score >= 60:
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
            rows = self.load_records_from_exported_gpkg(target_gpkg, city_mun=city_mun)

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
        export_matched_to_mis_excel(rows, out_excel, metadata=meta, popcen_rows=self.popcen)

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
                rows = self.load_records_from_exported_gpkg(target_gpkg, city_mun=city_mun)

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
        except Exception as err:
            # The Excel deliverables are read back from this GeoPackage; never fall back to other rows silently.
            raise RuntimeError(f"could not read back {os.path.basename(gpkg_path)}: {err}") from err

        if not raw_rows:
            return []

        # Load database records for 2024 baseline enrichment
        db_rows, _ = self.query_matched_records(
            city_mun=city_mun,
            limit=1000000,
            offset=0,
        )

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

            code_val = ea_code_of(d.get("code"))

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

            # Match with DB for 2024 EARF baseline info
            matched_db = None
            if m_uuid and m_uuid in db_by_uuid:
                matched_db = db_by_uuid[m_uuid]
            # the recoded EAN first: split pieces share one 2024 geocode, so ea_gc alone picks the wrong piece
            elif (bgy_gc, final_ean) in db_by_bgy_final_ean:
                matched_db = db_by_bgy_final_ean[(bgy_gc, final_ean)]
            elif ea_gc and ea_gc in db_by_ea_gc:
                matched_db = db_by_ea_gc[ea_gc]
            elif (bgy_gc, code_val) in db_by_bgy_prelim_ean:
                matched_db = db_by_bgy_prelim_ean[(bgy_gc, code_val)]
            elif (bgy_gc, final_ean) in db_by_bgy_orig_ean:
                matched_db = db_by_bgy_orig_ean[(bgy_gc, final_ean)]

            orig_2024_ea = ""
            if matched_db:
                orig_2024_ea = to_whole_number_str(matched_db.get("ean") or "").replace(".0", "").strip()
            if not orig_2024_ea:
                # not from the new code's first 3 digits: a split piece 005001 can come from EA 001000 (Adams)
                if ea_type == "RETAINED":
                    orig_2024_ea = final_ean
                elif final_ean and final_ean.isdigit() and len(final_ean) >= 3:
                    orig_2024_ea = f"{int(final_ean[:3]):03d}000"
                else:
                    orig_2024_ea = code_val or final_ean

            if orig_2024_ea.isdigit() and len(orig_2024_ea) < 6:
                orig_2024_ea = f"{int(orig_2024_ea):03d}000" if len(orig_2024_ea) <= 3 else f"{int(orig_2024_ea):06d}"

            base_hh = ""
            base_bldg = ""
            if matched_db:
                # 2024 values only (POPCEN, else the EARF's 2024 estimate), never the 2026 counts
                base_hh = to_whole_number_str(matched_db.get("no_of_households") or matched_db.get("popcen_households") or matched_db.get("number_of_households") or "").replace(".0", "").strip()
                base_bldg = to_whole_number_str(matched_db.get("number_of_buildings") or "").replace(".0", "").strip()
            elif ea_type == "RETAINED":
                base_hh = hhcount
                base_bldg = bldgcount

            eff_hh = hhcount if hhcount != "" else (to_whole_number_str(matched_db.get("household_count") or matched_db.get("earf_household_count") or "").replace(".0", "").strip() if matched_db else "")
            eff_bldg = bldgcount if bldgcount != "" else (to_whole_number_str(matched_db.get("building_count") or matched_db.get("earf_building_count") or "").replace(".0", "").strip() if matched_db else "")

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
                "new_enumeration_area_code": code_val or (matched_db.get("new_enumeration_area_code") if matched_db else "") or final_ean,
                "new_ean": code_val or final_ean,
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
                "popcen_remarks": str(matched_db.get("popcen_remarks") or "").strip() if matched_db else "",
                "in_popcen": matched_db.get("in_popcen", 1) if matched_db else 1,
                "in_earf": 1,
                "in_gpkg": 1,
                "has_geometry": 1,
                "from_exported_gpkg": True,
            }
            # Every written EA is kept, a duplicate ea_geocode included: the GeoPackage writer reports duplicates
            # (DUPLICATE_EA_GEOCODE) instead of renumbering them, so dropping one here would lose it silently.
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
            pcd_rows = self.load_records_from_exported_gpkg(target_gpkg, city_mun=city_mun)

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
        issues: Optional[List[Dict[str, str]]] = None,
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
        compute_recoded_enumeration_areas(rows)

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

        from .gpkg_manager import export_matched_records_to_gpkg

        return export_matched_records_to_gpkg(
            records=rows,
            out_gpkg_path=out_gpkg_path,
            layer_name=target_layer_name,
            crs_auth_id="EPSG:4326",
            geometry_sources=geometry_sources,
            popcen_rows=self.popcen,
            gpkg_rows=self.gpkg,
            progress_callback=progress_callback,
            city_mun=city_mun,
            issues=issues,
        )
