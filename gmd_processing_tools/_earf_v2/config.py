# -*- coding: utf-8 -*-
"""Settings of EARF Post-Processing (v2): list / filter choices, window texts, deliverable file names."""

import re

PAGE_SIZES = [100, 250, 500, 1000]
DEFAULT_PAGE_SIZE = 250
LEFT_WIDTH = 330

STATUS_CHOICES = [
    "All Records", "MATCHED_ALL", "Discrepancies Only",
    "UNMATCHED_POPCEN_GPKG", "UNMATCHED_POPCEN_EARF", "UNMATCHED_GPKG_EARF",
    "UNMATCHED_POPCEN", "UNMATCHED_GPKG", "UNMATCHED_EARF",
]
EA_TYPE_CHOICES = ["All EA Types", "Retained Only", "Delineated / Split Only", "Merged EAs Only"]
FLAG_CHOICES = [
    "All Records", "Any Flag / Issue",
    "FLAG-01: Duplicate New EA", "FLAG-02: Delin/Merg without Remarks", "FLAG-03: Source Year Mismatch",
    "FLAG-04: Null EA Count", "FLAG-05: Duplicate Geocode", "FLAG-06: EARF vs GeoPackage",
]

# Plain-words status shown in the list (the stored value stays the match_status code).
STATUS_TEXT = {
    "MATCHED_ALL": "✔ In all 3 sources",
    "UNMATCHED_POPCEN_GPKG": "Missing in EARF",
    "UNMATCHED_POPCEN_EARF": "Missing in GeoPackage",
    "UNMATCHED_GPKG_EARF": "Missing in POPCEN",
    "UNMATCHED_POPCEN": "POPCEN only",
    "UNMATCHED_GPKG": "GeoPackage only",
    "UNMATCHED_EARF": "EARF only",
}
# Warm / green decision family (house colours): done green, partial yellow, needs work peach.
STATUS_COLOURS = {
    "MATCHED_ALL": "#c8e6c9",
    "UNMATCHED_POPCEN_GPKG": "#fff3c4", "UNMATCHED_POPCEN_EARF": "#fff3c4", "UNMATCHED_GPKG_EARF": "#fff3c4",
    "UNMATCHED_POPCEN": "#ffe0b2", "UNMATCHED_GPKG": "#ffe0b2", "UNMATCHED_EARF": "#ffe0b2",
}
EA_TYPE_COLOURS = {"RETAINED": "#2e7d32", "DELINEATED": "#1565c0", "MERGED": "#b45309"}

TABLE_COLUMNS = ["Status", "Geocode", "Barangay", "Areaname", "EAN (2024)", "New EAN", "Recoded EAN",
                 "EA Type", "Source Year", "POPCEN HH", "HH Count", "Bldg Count", "HH Diff", "Flags", "Remarks"]

DIALOG_NAME = "EarfPostProcessingV2Dialog"
DIALOG_TITLE = "EARF Post-Processing"
DIALOG_SUBTITLE = ("Load 2024 POPCEN, Preliminary EARF and EA GeoPackages, match them on geocode, "
                   "then export the final deliverables per City/Municipality.")
NO_RESULTS = "Nothing matched yet. Load the sources on the left, then click Match Sources."


def clean_name(name, fallback="ea2026"):
    s = re.sub(r"\s*\([^)]*\)", "", name or "")
    return re.sub(r"[^a-zA-Z0-9]+", "_", s).strip("_").lower() or fallback


def deliverable_names(code, mun_name):
    """File names of the deliverables of one City/Municipality (same as EARF Post-Processing)."""
    pppmm, cm = code[:5], clean_name(mun_name)
    return {"gpkg": f"{pppmm}_ea2026.gpkg", "earf": f"{pppmm}_final_earf_{cm}.xlsx",
            "mis": f"{pppmm}_MIS_{cm}.xlsx", "pcd": f"{pppmm}_earf2026_PCD.xlsx",
            "summary": f"{pppmm}_{clean_name(mun_name, 'citymun')}_summary.xlsx", "layer": cm,
            "issues": f"{pppmm}_export_issues.csv"}
