# -*- coding: utf-8 -*-
"""Source readers (no database): POPCEN and Preliminary EARF files, EA polygon rows."""

import os
import uuid

import pandas as pd

from .core.algorithm import (
    GPKG_EARF_FIELDS,
    POPCEN_FIELDS,
    build_geocode,
    read_earf_table,
    to_whole_number_str,
)

from .geocode import polygon_geocode

def _cell(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("nan", "none", "null", "nat") else s


POPCEN_COLUMNS = ["geocode", "geographic_name", "geographic_level", "region_code", "province_code",
                  "city_mun_code", "barangay_code", "ean", "no_of_eas", "areaname", "household_population",
                  "no_of_households", "ea_subject_for_delineation", "ea_subject_for_merging", "ea_with_gap_overlap",
                  "estimated_number_of_households", "remarks"]


def _sheet_rows(path):
    """Rows (tuples of cell values) of the first sheet of an Excel / CSV file, read once.

    .xlsx is streamed with openpyxl in read-only mode (no full workbook in memory, no second read for the
    header); .csv / .xls go through pandas."""
    low = path.lower()
    if low.endswith(".csv"):
        yield from pd.read_csv(path, header=None, dtype=str, keep_default_na=False).itertuples(index=False, name=None)
        return
    if low.endswith(".xls"):
        yield from pd.read_excel(path, header=None, dtype=str).itertuples(index=False, name=None)
        return
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        yield from wb.worksheets[0].iter_rows(values_only=True)
    finally:
        wb.close()


def _popcen_text(v):
    """Cell text like pandas dtype=str gives it (whole numbers without '.0')."""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return _cell(v)


def read_popcen_file(path):
    """POPCEN rows of one Excel / CSV file, with the same columns and header detection as the original's
    POPCEN import (load_popcen_data), but in one pass over the sheet and only for the columns used."""
    rows_iter = _sheet_rows(path)
    head = []
    header_idx = None
    for row in rows_iter:
        head.append(row)
        s = " ".join(str(v).lower() for v in row if v is not None)
        if "province_code" in s and "barangay_code" in s:
            header_idx = len(head) - 1
            break
        if len(head) >= 15:
            break
    if header_idx is None:  # no recognised header in the first 15 rows: same fallback as the original
        header_idx = 0
        if not head:
            return []
        data_start = head[1:]
    else:
        data_start = []
    main, cat = head[header_idx], head[header_idx - 1] if header_idx > 0 else ()
    cols = []
    for i, m in enumerate(main):
        m = _popcen_text(m)
        c = _popcen_text(cat[i]) if i < len(cat) else ""
        cols.append(m or c or f"Col_{i + 1}")
    lookup = {}
    for i, c in enumerate(cols):
        lookup.setdefault(str(c).strip().lower().replace(" ", "_").replace("/", "_").replace(".", ""), i)
    idx = {k: lookup.get(k) for k in POPCEN_COLUMNS}
    rows = []

    def take(row):
        rec = {k: (_popcen_text(row[i]) if i is not None and i < len(row) else "") for k, i in idx.items()}
        if not any(rec.values()):
            return
        gc = build_geocode(rec, POPCEN_FIELDS)  # as the original: a stored geocode first, else the codes
        rec["geocode"] = gc or rec["geocode"]
        rows.append(rec)
    for row in data_start:
        take(row)
    for row in rows_iter:
        take(row)
    return rows


def read_earf_file(path):
    """Preliminary EARF rows of one Excel file, mapped like the original's EARF import."""
    df = read_earf_table(path)
    if df.empty:
        return []
    lookup = {str(c).strip().lower(): c for c in df.columns}
    fname = os.path.basename(path)
    rows = []
    for raw in df.to_dict(orient="records"):
        def get(keys):
            for k in keys:
                col = lookup.get(k.lower())
                if col is not None and _cell(raw.get(col)):
                    return _cell(raw.get(col))
            return ""
        prov, mun = get(["prov", "province", "prov_code", "p_code"]), get(["mun", "city_mun", "mun_code", "m_code"])
        brgy, ea = get(["brgy", "barangay", "brgy_code"]), get(["ea", "ean", "ea_code"])
        gc = get(["geocode", "psgc_ea"])
        if not gc and (prov or mun or brgy or ea):
            gc = build_geocode(raw, GPKG_EARF_FIELDS)
        ne = get(["new enumeration area code (2026)", "new enumeration area code", "new ea code (2026)",
                  "new ea code", "new_ean", "new_ea_code", "code"]).replace(".0", "")
        ne = "" if ne == "-" else (ne.zfill(6) if ne.isdigit() and len(ne) < 6 else ne)
        ea_type = get(["ea type", "ea_type", "type"])
        rows.append({
            "geocode": gc, "prov": prov, "mun": mun, "brgy": brgy, "ea": ea,
            "number_of_eas": get(["number of eas", "number_of_eas", "eas"]),
            "areaname": get(["province, city, municipality, barangay, and ea", "areaname", "geographic_name", "name"]),
            "number_of_households": get(["number of households", "number_of_households", "2024 estimated"]),
            "number_of_buildings": get(["number of buildings", "number_of_buildings"]),
            "new_enumeration_area_code": ne,
            "household_count": get(["household count (2026)", "household count", "household_count", "hh_count",
                                    "hhcount"]),
            "building_count": get(["building count (2026)", "building count", "building_count", "bldg_count",
                                   "bldgcount"]),
            "ea_type": "RETAINED" if ea_type.lower() == "restored previous ea" else ea_type,
            "source_year": get(["source year", "source_year", "sy", "source yr", "year"]),
            "remarks": get(["remarks", "remark", "notes"]),
            "source_file": fname,
        })
    return rows


def gpkg_rows_from_frame(df, taken_uuids):
    """EA GeoPackage rows from read_ea_frame() output, mapped like the original's GeoPackage import.

    A missing or repeated map_uuid gets a new one (taken_uuids is updated), as in the original.
    """
    if df is None or df.empty:
        return []
    lower = {str(c).strip().lower(): c for c in df.columns if c is not None}

    def col(*names):
        return next((lower[n] for n in names if n in lower), None)
    c = {
        "map_uuid": col("map_uuid", "uuid"), "region": col("region", "reg", "region_code", "reg_code", "r_code"),
        "province": col("province", "prov", "prov_code", "p_code", "province_code"),
        "city_mun": col("city_mun", "mun", "city", "city_municipality", "city_mun_code", "mun_code", "m_code"),
        "barangay": col("barangay", "brgy", "barangay_code", "brgy_code", "b_code"),
        "ean": col("ean", "ea", "ea_code"),
        "name": col("name", "areaname", "geographic_name", "barangay_name"),
        # not "code": PSO EA layers keep a feature-class code there (1004 EA, 1003 barangay), not the EA code
        "new_ean": col("new_ean", "new_ea_code", "new enumeration area code", "new_enumeration_area_code"),
        "hh_count": col("hh_count", "hhcount", "household_count", "household count", "number_of_households",
                        "number of households"),
        "bldg_count": col("bldg_count", "bldgcount", "building_count", "building count", "number_of_buildings",
                          "number of buildings"),
        "ea_type": col("ea_type", "type", "ea type"), "eacount": col("eacount", "ea_count", "number_of_eas",
                                                                      "number of eas"),
        "hhcount": col("hhcount", "hh_count"), "bldgcount": col("bldgcount", "bldg_count"),
        "sy": col("sy", "source_year", "year"), "code": col("code", "new_ean"),
        "remarks": col("remarks", "remark", "notes", "description"),
        "layer_source": col("layer_source", "layer", "source"), "source_file": col("source_file", "filename", "file"),
        "geom_status": col("geom_status", "geometry_status", "geometry", "geom"),
    }
    whole = {"hh_count", "bldg_count", "eacount", "hhcount", "bldgcount", "sy", "code"}
    rows = []
    for raw in df.to_dict(orient="records"):
        rec = {k: (_cell(raw.get(src)) if src else "") for k, src in c.items()}
        for k in whole:
            rec[k] = to_whole_number_str(rec[k])
        # same rule as the GeoPackage deliverable (region-prefixed / ea_geocode / bgy_geocode + ean handled)
        rec["geocode"] = polygon_geocode(raw) or _cell(raw.get("geocode")) or build_geocode(raw, GPKG_EARF_FIELDS)
        gc = rec["geocode"]
        if len(gc) == 14 and gc.isdigit():
            # codes not in the layer (or under another name) are taken from the geocode itself
            for k, part in (("province", gc[:3]), ("city_mun", gc[3:5]), ("barangay", gc[5:8]), ("ean", gc[8:])):
                if not rec[k]:
                    rec[k] = part
        if rec["ea_type"].lower() == "restored previous ea":
            rec["ea_type"] = "RETAINED"
        rec["geom_status"] = rec["geom_status"] or "Polygon"
        if not rec["map_uuid"] or rec["map_uuid"] in taken_uuids:
            rec["map_uuid"] = str(uuid.uuid4())
        taken_uuids.add(rec["map_uuid"])
        rows.append(rec)
    return rows
