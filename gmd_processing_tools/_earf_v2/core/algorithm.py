# -*- coding: utf-8 -*-
# Copied from gmd_processing_tools/_coprocessing/core/algorithm.py (commit a7f18b3) for EARF Post-Processing
# (v2), keeping only what _earf_v2 uses. Changed since: the import fallback chain is a plain relative import.
# _coprocessing is not imported.
"""
CO Processing - EARF Geocode Matching
======================================
QGIS 3.28+ / 3.40+ Processing Algorithm.

Purpose
-------
Matches three PSO preliminary EARF-related sources on a common GEOCODE key:

  1. 2024 POPCEN Estimated Number of Households (Excel)
       geocode = province_code + city_mun_code + barangay_code + ean
  2. Processed EA delineation/merging output (Multiple GeoPackage layers/files with geometry)
       geocode = Prov + Mun + Brgy + EA
  3. Preliminary EARF (Multiple Excel files)
       geocode = Prov + Mun + Brgy + EA

All sources are outer-joined on GEOCODE: every geocode appearing in ANY of
the sources is retained in the output, and a MATCH_STATUS field records
which sources contributed to each row:
  - MATCHED_ALL: Present in POPCEN, GeoPackage, and EARF
  - UNMATCHED_POPCEN_GPKG: Present in POPCEN and GeoPackage only
  - UNMATCHED_POPCEN_EARF: Present in POPCEN and EARF only
  - UNMATCHED_GPKG_EARF: Present in GeoPackage and EARF only
  - UNMATCHED_POPCEN: Present in POPCEN only
  - UNMATCHED_GPKG: Present in GeoPackage only
  - UNMATCHED_EARF: Present in EARF only

Output is a single GeoPackage layer (geometries inherited and combined from the
EA GeoPackage layers where available) plus an optional plain CSV mirror of the
same table for easy sharing or import into a web viewer.
"""

import os
import re
from qgis.PyQt.QtCore import QCoreApplication, QVariant

try:
    from qgis.PyQt.QtCore import QMetaType
    FIELD_STRING_TYPE = QMetaType.Type.QString
except (ImportError, AttributeError):
    FIELD_STRING_TYPE = QVariant.String

from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsField,
    QgsFields,
    QgsGeometry,
    QgsMapLayer,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFile,
    QgsProcessingParameterFileDestination,
    QgsProcessingParameterMultipleLayers,
    QgsProcessingParameterString,
    QgsVectorLayer,
    QgsWkbTypes,
)


from .excel_utils import patch_openpyxl

patch_openpyxl()

# --------------------------------------------------------------------------
# Field-name configuration
# Adjust these if column headers in source files differ.
# --------------------------------------------------------------------------
POPCEN_FIELDS = {
    "province": "province_code",
    "city_mun": "city_mun_code",
    "barangay": "barangay_code",
    "ea": "ean",
}

GPKG_EARF_FIELDS = {
    "province": "Prov",
    "city_mun": "Mun",
    "barangay": "Brgy",
    "ea": "EA",
}

# Zero-padding widths applied to each code segment before concatenation (14-digit standard).
CODE_WIDTHS = {
    "province": 3,
    "city_mun": 2,
    "barangay": 3,
    "ea": 6,
}


def _clean_field_val(val):
    """Clean up raw string / numeric representation from Excel or layer attributes."""
    if val is None:
        return ""
    s = str(val).strip()
    if s.lower() in ("nan", "none", "null"):
        return ""
    # Strip trailing ".0" added to float-formatted integers
    if s.endswith(".0"):
        s = s[:-2].strip()
    return s


def to_whole_number_str(val) -> str:
    """
    Formats numeric / float strings or numbers as whole numbers without trailing decimals
    (e.g., 2024.0 -> '2024', '1004.0' -> '1004', '72.0' -> '72').
    Preserves non-numeric strings, empty values as '', and retains intact integer strings with leading zeros.
    """
    if val is None:
        return ""
    if isinstance(val, float) and (val != val or str(val).lower() == "nan"):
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


def ea_code_of(value) -> str:
    """A layer's `code` read as an EA code: only a 6-digit value counts.
    PSO EA layers keep a feature-class code there (1004 EA, 1003 barangay), which is never an EA code."""
    s = to_whole_number_str(value)
    return s if len(s) == 6 and s.isdigit() else ""


def build_geocode(row_dict, field_map=None):
    """
    Concatenate zero-padded code segments into one 14-digit geocode string,
    or retrieve pre-existing geocode attribute.
    Returns empty string if all segments are blank.
    """
    if field_map is None:
        field_map = GPKG_EARF_FIELDS

    # Lowercase lookup dictionary to support case-insensitive headers
    lower_dict = {str(k).strip().lower(): v for k, v in row_dict.items() if k is not None}

    # 1. Direct geocode check: If a valid numeric geocode attribute is already present in the row
    # (e.g. from uploaded GeoPackage or POPCEN/EARF), preserve it directly.
    for direct_key in ("geocode", "psgc_ea", "ea_geocode", "ean_code"):
        if direct_key in lower_dict:
            cleaned_direct = _clean_field_val(lower_dict[direct_key])
            if cleaned_direct and len(cleaned_direct) >= 9 and cleaned_direct.replace(".0", "").isdigit():
                return cleaned_direct.replace(".0", "")

    fallback_keys = {
        "province": ["province_code", "prov_code", "prov", "p_code", "province"],
        "city_mun": ["city_mun_code", "mun_code", "mun", "m_code", "city_mun", "city"],
        "barangay": ["barangay_code", "brgy_code", "brgy", "bgy", "b_code", "barangay"],
        "ea": ["ean", "ea", "ea_code", "ean_code"],
    }

    parts = []
    has_any = False
    has_all_numeric_segments = True
    for seg in ("province", "city_mun", "barangay", "ea"):
        target_name = field_map.get(seg, "")
        raw = row_dict.get(target_name)
        if raw is None and target_name:
            raw = lower_dict.get(target_name.strip().lower())

        if raw is None or _clean_field_val(raw) == "":
            for fb_key in fallback_keys.get(seg, []):
                if fb_key in lower_dict:
                    val_candidate = lower_dict[fb_key]
                    if _clean_field_val(val_candidate):
                        raw = val_candidate
                        break

        cleaned = _clean_field_val(raw)
        if cleaned:
            has_any = True
            # Segment must be numeric to be valid code segment
            cleaned_digits = cleaned.replace(".0", "")
            if not cleaned_digits.isdigit():
                has_all_numeric_segments = False
        else:
            has_all_numeric_segments = False
        parts.append(cleaned.zfill(CODE_WIDTHS[seg]))

    # When all 4 standard PSGC hierarchy segments (Prov, Mun, Brgy, and base EAN/EA) are explicitly
    # available as numeric codes (e.g. Prov=806, Mun=01, Brgy=051, EAN=002000), construct geocode.
    if has_all_numeric_segments:
        return "".join(parts)

    for direct_key in ("geocode", "psgc_ea", "ea_geocode", "ean_code"):
        if direct_key in lower_dict:
            cleaned_direct = _clean_field_val(lower_dict[direct_key])
            if cleaned_direct and len(cleaned_direct) >= 9:
                return cleaned_direct

    if not has_any:
        return ""

    return "".join(parts)


def read_earf_table(file_path, sheet_name=0):
    """
    Reads a Preliminary EARF Excel file and auto-detects multi-tier header rows.
    Supports row headers like 'Prov', 'Mun', 'Brgy', 'EA', skips metadata banner rows
    and numeric index rows (e.g. '(2)', '(3)'...).
    """
    import pandas as pd
    if not file_path or not os.path.exists(file_path):
        return pd.DataFrame()

    sheet_arg = sheet_name.strip() if isinstance(sheet_name, str) and sheet_name.strip() else 0
    patch_openpyxl()
    df_raw = pd.read_excel(file_path, sheet_name=sheet_arg, header=None, nrows=20, dtype=str, engine="openpyxl")

    header_idx = None
    for idx, row in df_raw.iterrows():
        s = " ".join([str(v).lower() for v in row if pd.notna(v)])
        if ("prov" in s or "province" in s) and ("brgy" in s or "barangay" in s) and "ea" in s:
            header_idx = idx
            break

    if header_idx is None:
        header_idx = 0

    main_row = df_raw.iloc[header_idx]
    cols = []
    for c_i in range(len(main_row)):
        m_val = str(main_row[c_i]).strip().replace("\n", " ") if pd.notna(main_row[c_i]) else ""
        if m_val and m_val.lower() != "nan":
            cols.append(m_val)
        else:
            cols.append(f"Col_{c_i + 1}")

    skip_rows = header_idx + 1
    if skip_rows < len(df_raw):
        next_row = df_raw.iloc[skip_rows]
        if any(str(v).strip().startswith("(") and str(v).strip().endswith(")") for v in next_row if pd.notna(v)):
            skip_rows += 1

    patch_openpyxl()
    df = pd.read_excel(file_path, sheet_name=sheet_arg, skiprows=skip_rows, header=None, dtype=str, engine="openpyxl")
    num_cols = min(len(cols), len(df.columns))
    df = df.iloc[:, :num_cols]
    df.columns = cols[:num_cols]

    # Calculate geocode
    df["geocode"] = df.apply(lambda r: build_geocode(r.to_dict(), GPKG_EARF_FIELDS), axis=1)

    # Map common alias headers for 2026 counts to canonical columns
    for col in list(df.columns):
        c_low = str(col).strip().lower().replace("_", " ")
        if ("household" in c_low and "count" in c_low) or c_low in ("hh count", "hhcount"):
            if "household_count" not in df.columns:
                df["household_count"] = df[col]
        elif ("building" in c_low and "count" in c_low) or c_low in ("bldg count", "bldgcount"):
            if "building_count" not in df.columns:
                df["building_count"] = df[col]
        elif "ea type" in c_low or c_low == "type":
            if "ea_type" not in df.columns:
                df["ea_type"] = df[col]
        elif "source year" in c_low or c_low in ("source_year", "sy", "source yr", "year"):
            if "source_year" not in df.columns:
                df["source_year"] = df[col]

    return df
