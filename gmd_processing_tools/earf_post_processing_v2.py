# -*- coding: utf-8 -*-
r"""EARF Post-Processing (v2) - match POPCEN, Preliminary EARF and EA GeoPackages on geocode, then export deliverables.

Same matching rules and deliverable writers as EARF Post-Processing, in the house window layout: sources and
Match on the left, the matched list, checks and exports on the right. No database: the sources are read
straight from the files / layers and kept in memory while the window is open.

Steps:
  1. Load the sources (2024 POPCEN Excel, Preliminary EARF Excel, EA GeoPackages: ticked project layers,
     files or a folder).
  2. Match Sources: outer join on geocode; each row gets a match status (which sources have it).
  3. Review the list (search, City/Mun, Show, EA Type, Flags), then export the final deliverables
     (<pppmm>_ea2026.gpkg, final EARF, MIS and PCD workbooks), the Output Summary and the validation reports.

How to run:
  - From the GMD CO Processing panel: select "EARF Post-Processing (v2)" and click "Run".
  - From the QGIS menu: GMD CO Processing > EA Tools > EARF Post-Processing (v2).
"""

# Menu / panel entry (read by the GMD CO Processing plugin)
TOOL_NAME = "EARF Post-Processing (v2)"
TOOL_GROUP = "EA Tools"
TOOL_ICON = "icons/earf_post_processing.svg"

import collections
import os
import re
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# Reload the bundled engine each run so edits take effect without restarting QGIS.
for _mod_name in list(sys.modules):
    if _mod_name.startswith("_coprocessing"):
        del sys.modules[_mod_name]

import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402

import pandas as pd  # noqa: E402

from _coprocessing.db.database import (  # noqa: E402
    DEFAULT_FINAL_EXPORT_ROOT,
    POPCENDatabase,
    _match_hier_names,
    audit_matched_flags,
    compute_recoded_enumeration_areas,
    find_earf_files_in_folder,
    find_gpkg_files_in_folder,
    find_popcen_files_in_folder,
    is_summary_header_record,
    is_valid_mun_name,
)
from _coprocessing.core.algorithm import (  # noqa: E402
    GPKG_EARF_FIELDS,
    POPCEN_FIELDS,
    build_geocode,
    read_earf_table,
    to_whole_number_str,
)
from _coprocessing.core.prelim_earf_validator import (  # noqa: E402
    generate_validation_excel_report,
    run_prelim_earf_validations,
)
from _coprocessing.core.gpkg_validator import (  # noqa: E402
    generate_gpkg_validation_excel_report,
    run_gpkg_validations,
)

# ================= SETTINGS =================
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
    "FLAG-04: Null EA Count", "FLAG-05: Duplicate Geocode",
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
GRP_STYLE = ("QGroupBox { font-weight:600; margin-top:6px; } "
             "QGroupBox::title { subcontrol-origin:margin; left:8px; }")

# Light / dark palettes (same values as the MBI EA Selector)
THEMES = {
    False: {
        "title": "#2C3E50", "sub": "#7F8C8D", "line": "#BDC3C7", "hint": "#455a64", "summary": "#37474f",
        "log": ("background: #FFFFFF; color: #1F2937; font-family: Consolas, monospace; "
                "font-size: 11px; border: 1px solid #BDC3C7;"),
        "table": "",
        "list": """
            QListWidget { border: 1px solid #b0bec5; outline: 0; }
            QListWidget::item { padding: 3px 4px; }
            QListWidget::indicator:checked { background-color: #1565c0; border: 1px solid #1565c0; }
        """,
        "tabs": """
            QTabBar::tab {
                font-weight: bold; font-size: 12px; min-width: 180px; padding: 10px 24px;
                margin-right: 2px; background-color: #EAEDED; color: #2C3E50;
                border-top-left-radius: 4px; border-top-right-radius: 4px;
            }
            QTabBar::tab:selected { background-color: #FFFFFF; color: #2980B9; border-bottom: 3px solid #3498DB; }
            QTabBar::tab:hover:!selected { background-color: #D5D8DC; }
            QTabWidget::pane { border: 1px solid #BDC3C7; }
        """,
        "help": ("QTextBrowser { background-color: #ffffff; color: #1f2937; font-size: 12px;"
                 " border: 1px solid #d1d5db; border-radius: 4px; padding: 8px; }"),
    },
    True: {
        "title": "#ECEFF1", "sub": "#B0BEC5", "line": "#455A64", "hint": "#B0BEC5", "summary": "#ECEFF1",
        "log": ("background: #1E2327; color: #ECEFF1; font-family: Consolas, monospace; "
                "font-size: 11px; border: 1px solid #37474F;"),
        "table": """
            QTableWidget { background-color: #263238; alternate-background-color: #1E2327;
                           color: #ECEFF1; selection-background-color: #1976D2;
                           selection-color: white; gridline-color: #37474F; }
            QHeaderView::section { background-color: #37474F; color: #ECEFF1;
                                   border: 1px solid #455A64; padding: 4px; }
            QTableCornerButton::section { background-color: #37474F; }
        """,
        "list": """
            QListWidget { border: 1px solid #455A64; border-radius: 4px; outline: 0;
                          background-color: #263238; alternate-background-color: #1E2327; color: #ECEFF1; }
            QListWidget::item { padding: 3px 4px; }
            QListWidget::item:hover { background-color: #37474F; }
        """,
        "tabs": """
            QTabBar::tab {
                font-weight: bold; font-size: 12px; min-width: 180px; padding: 10px 24px;
                margin-right: 2px; background-color: #263238; color: #B0BEC5;
                border-top-left-radius: 4px; border-top-right-radius: 4px;
            }
            QTabBar::tab:selected { background-color: #37474F; color: #4FC3F7; border-bottom: 3px solid #29B6F6; }
            QTabBar::tab:hover:!selected { background-color: #324148; color: #ECEFF1; }
            QTabWidget::pane { border: 1px solid #455A64; }
        """,
        "help": ("QTextBrowser { background-color: #263238; color: #ECEFF1; font-size: 12px;"
                 " border: 1px solid #455A64; border-radius: 4px; padding: 8px; }"),
    },
}
HELP_DARK_SWAPS = [("#111827", "#ECEFF1"), ("#1f2937", "#ECEFF1"), ("#374151", "#B0BEC5"),
                   ("#4b5563", "#B0BEC5"), ("#f9fafb", "#1E2327"), ("#e5e7eb", "#455A64")]

_ROW = '<tr{bg}><td style="border:1px solid #e5e7eb;"><b>{a}</b></td><td style="border:1px solid #e5e7eb;">{b}</td></tr>'


def _help_table(rows):
    body = "".join(_ROW.format(bg=' style="background:#f9fafb;"' if i % 2 == 0 else "", a=a, b=b)
                   for i, (a, b) in enumerate(rows))
    return f'<table cellspacing="0" cellpadding="4" style="border-collapse:collapse; width:100%;">{body}</table>'


_H3 = '<h3 style="color:#111827; margin:12px 0 4px 0;">'

HELP_HTML = f"""
<div style="font-family:'Segoe UI',Arial,sans-serif; color:#1f2937; font-size:12px; line-height:1.5;">
  <div style="border-bottom:2px solid #374151; padding-bottom:8px; margin-bottom:14px;">
    <h2 style="margin:0 0 4px 0; color:#111827; font-size:17px;">EARF Post-Processing (v2)</h2>
    <div style="color:#4b5563;">Match 2024 POPCEN, Preliminary EARF and EA GeoPackages on geocode, then export the
    final deliverables</div>
  </div>

  {_H3}Quick Start</h3>
  <ol style="margin-top:0;">
    <li>Under <b>2024 POPCEN</b>, click <b>Load Files…</b> (Excel / CSV) or <b>Load Folder…</b>.</li>
    <li>Under <b>Preliminary EARF</b>, load the EARF Excel files or their folder.</li>
    <li>Under <b>EA GeoPackages</b>, tick the EA layers loaded in QGIS and click <b>Load Ticked Layers</b>,
        or load GeoPackage files / a folder. A layer or file already loaded is skipped.</li>
    <li>Click <b>Match Sources</b>. Every geocode found in any source is listed with its status. With
        <b>Match after loading</b> ticked (default), this runs by itself after each load.</li>
    <li>Pick a <b>City/Mun</b> and review the list (search, <b>Show</b>, <b>EA Type</b>, <b>Flags</b>).</li>
    <li>Set the <b>Export root</b>, tick the deliverables and click <b>Export Deliverables</b>. With
        <i>All City/Mun</i> every matched City/Municipality is exported into its own subfolder.</li>
  </ol>
  <p style="margin:0 0 8px 0;">No database is used: the sources are read straight from the files and layers
  and kept in memory while this window is open (closing it clears them). <b>Replace what is loaded</b> (on)
  replaces a source when you load it again; off adds to it. After loading more data, click <b>Match Sources</b>
  again (done for you when <b>Match after loading</b> is ticked). The last folders used and the export root
  are remembered.</p>

  {_H3}Match status</h3>
  {_help_table([
    ("✔ In all 3 sources", "<code>MATCHED_ALL</code>: POPCEN, GeoPackage and EARF (green)"),
    ("Missing in EARF / GeoPackage / POPCEN",
     "<code>UNMATCHED_POPCEN_GPKG</code> / <code>UNMATCHED_POPCEN_EARF</code> / <code>UNMATCHED_GPKG_EARF</code>: "
     "two sources (yellow)"),
    ("POPCEN only / GeoPackage only / EARF only",
     "<code>UNMATCHED_POPCEN</code> / <code>UNMATCHED_GPKG</code> / <code>UNMATCHED_EARF</code>: one source (peach)"),
  ])}

  {_H3}How matching works</h3>
  <ul style="margin-top:0;">
    <li>The key is the 14-digit <b>geocode</b>: province + city/mun + barangay + EA number. For each EA polygon
        it is worked out from whatever code fields the layer has, in this order: <code>geocode</code> /
        <code>ea_geocode</code> / <code>psgc_ea</code>, then <code>bgy_geocode</code> + <code>ean</code>, then the
        province, city/mun and barangay codes + <code>ean</code>. A 16-digit code with the region in front loses
        the 2 region digits. The City/Mun is the first 5 digits, never taken from the file name. Codes the layer
        lacks (for example no <code>city_mun</code> column) are filled in from the geocode. A split EA keeps its
        base EA geocode.</li>
    <li>POPCEN is read only for the City/Municipalities found in the EARF or GeoPackage data. An EA missing in
        POPCEN takes its codes and names from its POPCEN barangay row.</li>
    <li>A geocode with several EARF / GeoPackage rows (a delineated EA) gives one row each, paired by new EA code.</li>
    <li><b>HH Count</b> / <b>Bldg Count</b> come from the GeoPackage first, then the EARF. <b>HH Diff</b> is the
        EARF minus the POPCEN household count.</li>
    <li><b>EA Type</b> is RETAINED, DELINEATED or MERGED; <b>Source Year</b> is 2024 for RETAINED, else 2026.
        <b>Recoded EAN</b> is computed per barangay.</li>
  </ul>

  {_H3}Buttons</h3>
  {_help_table([
    ("Match Sources", "Rebuilds the matched list from the three loaded sources (replaces the previous match)."),
    ("Export Deliverables", "Writes the ticked files into the City/Municipality subfolder of the export root: "
     "<code>&lt;pppmm&gt;_ea2026.gpkg</code>, <code>&lt;pppmm&gt;_final_earf_&lt;citymun&gt;.xlsx</code>, "
     "<code>&lt;pppmm&gt;_MIS_&lt;citymun&gt;.xlsx</code>, <code>&lt;pppmm&gt;_earf2026_PCD.xlsx</code>. "
     "If a City/Mun has no subfolder, you are offered to create <code>&lt;pppmm&gt;_&lt;citymun&gt;</code> in "
     "the export root. The EA polygons are read once for all City/Muns; a summary is written to the Log."),
    ("Output Summary…", "Excel <code>&lt;pppmm&gt;_&lt;citymun&gt;_summary.xlsx</code>: rollups and the itemised "
     "validation flags, for the current filters."),
    ("Validation Reports…", "Preliminary EARF and GeoPackage completeness &amp; consistency workbooks for the "
     "chosen City/Mun."),
    ("QA Review", "Checks the exported deliverables of the chosen City/Mun against the PSA output QA rules."),
    ("Add Layer to Map", "Adds the exported <code>&lt;pppmm&gt;_ea2026.gpkg</code> of the chosen City/Mun."),
    ("Clear", "Empties the matched list (the loaded sources are kept) and the log."),
  ])}

  {_H3}Troubleshooting</h3>
  <ul style="margin-top:0;">
    <li><b>Subfolder not found:</b> the export root needs a folder for the City/Municipality
        (Region / Province / City-Mun). Answer <b>Yes</b> to create <code>&lt;pppmm&gt;_&lt;citymun&gt;</code>
        folders in the export root, or pick another root.</li>
    <li><b>Layer greyed out in the EA list:</b> it has no EA number field (a barangay or other layer), or no
        geocode can be worked out from its fields; hover over it to see why. Other columns are not required.</li>
    <li><b>Feature count of &lt;pppmm&gt;_ea2026.gpkg:</b> it holds exactly the EA polygons of the City/Mun in
        the loaded EA layers, each found from its own codes. An EA in two loaded files (same geocode and same
        shape) is written once, and polygons without a geocode are skipped; the Log gives these counts. If the
        written GeoPackage has more features than that, it is removed and reported, so extra features are never
        delivered.</li>
    <li><b>"NOT exported: no EA polygons":</b> no loaded EA layer has polygons of that City/Mun; nothing is
        written for it (no empty GeoPackage).</li>
    <li><b>Export refused, GeoPackage open in QGIS:</b> remove the old &lt;pppmm&gt;_ea2026.gpkg from the
        project before exporting it again.</li>
    <li><b>Many "POPCEN only" rows:</b> the EARF or GeoPackage of that barangay is not loaded yet.</li>
  </ul>
</div>
"""


# ================= MATCHING ENGINE =================
def _clean_count(value):
    s = str(value or "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    return "" if s.lower() in ("nan", "none", "null") else s


def _ean6(value):
    s = to_whole_number_str(value)
    if s.isdigit() and len(s) < 6:
        s = f"{int(s):03d}000" if len(s) <= 3 else f"{int(s):06d}"
    return s


def _first_by_key(row, keys):
    for k in keys:
        for rk, rv in row.items():
            if str(rk).strip().lower() == k and rv is not None and str(rv).strip() not in ("", "nan"):
                return str(rv).strip()
    return ""


def _status(in_p, in_e, in_g):
    if in_p and in_e and in_g:
        return "MATCHED_ALL"
    if in_p and in_g:
        return "UNMATCHED_POPCEN_GPKG"
    if in_p and in_e:
        return "UNMATCHED_POPCEN_EARF"
    if in_g and in_e:
        return "UNMATCHED_GPKG_EARF"
    if in_p:
        return "UNMATCHED_POPCEN"
    if in_g:
        return "UNMATCHED_GPKG"
    return "UNMATCHED_EARF"


def _gpkg_geocode(r):
    bgy_gc = str(r.get("bgy_geocode", "") or "").strip()
    ean_val = str(r.get("ean", "") or "").strip()
    gc = f"{bgy_gc}{ean_val.zfill(6)}" if bgy_gc and ean_val else str(r.get("geocode", "") or "").strip()
    # A split EA (e.g. geocode ...003002 with ean 002000) keeps its base EA geocode.
    if len(gc) >= 14 and gc[:8].isdigit() and ean_val.isdigit():
        ean_std = f"{int(ean_val):03d}000" if len(ean_val) <= 3 else f"{int(ean_val):06d}"
        if not gc.endswith(ean_std):
            gc = f"{gc[:8]}{ean_std}"
    if not gc:
        new_ean = str(r.get("new_ean", "") or "").strip()
        if bgy_gc and new_ean:
            gc = f"{bgy_gc}{new_ean.zfill(6)}"
        else:
            for k in ("map_uuid", "fid", "id"):
                if r.get(k):
                    gc = f"GPKG_UNMATCHED_{r.get(k)}"
                    break
    return gc


def _entry_code(entry):
    c = str(entry.get("new_enumeration_area_code") or entry.get("new_ean") or entry.get("code")
            or entry.get("ean") or "").strip().replace(".0", "")
    return c.zfill(6) if c.isdigit() and len(c) < 6 else c


def match_sources(db, step=print, progress=None, cancelled=lambda: False):
    """Outer-join the three loaded sources (MemoryStore) on geocode; the result goes to db.matched.

    Same rules as EARF Post-Processing's Match Sources Now. Returns the number of matched rows,
    or None when cancelled.
    """
    progress = progress or (lambda pct: None)

    # 1. Preliminary EARF (summary header rows left out)
    earf = collections.defaultdict(list)
    if db.earf:
        for r in db.earf:
            gc = str(r.get("geocode", "")).strip()
            if not gc or gc.endswith("00000000"):
                continue
            new_e = str(r.get("new_enumeration_area_code", "") or r.get("new_ean", "") or "").strip()
            hh = str(r.get("household_count", "") or r.get("number_of_households", "") or "").strip()
            bl = str(r.get("building_count", "") or r.get("number_of_buildings", "") or "").strip()
            if gc.endswith("000000") and (not new_e or new_e == "000000") and not hh and not bl:
                continue
            earf[gc].append(r)
    step(f"Preliminary EARF: {sum(map(len, earf.values())):,} row(s), {len(earf):,} geocode(s).")
    progress(10)

    # 2. EA GeoPackages
    gpkg = collections.defaultdict(list)
    for r in db.gpkg:
        gc = _gpkg_geocode(r)
        if gc and not gc.endswith("00000000"):
            gpkg[gc].append(r)
    step(f"EA GeoPackages: {sum(map(len, gpkg.values())):,} feature(s), {len(gpkg):,} geocode(s).")
    progress(20)

    # 3. POPCEN, only for the City/Municipalities found in EARF / GeoPackages
    citymuns = {gc[:5] for gc in list(earf) + list(gpkg)
                if len(gc) >= 5 and gc[:5].isdigit() and not gc[:5].endswith("00")}
    popcen = collections.defaultdict(list)
    bgy_rows = {}

    def _take(r):
        gc = str(r.get("geocode", "")).strip()
        level = str(r.get("geographic_level", "")).strip()
        if "5 - EA" in level and gc:
            popcen[gc].append(r)
        elif "4 - Barangay" in level:
            bgy_rows[gc[:8]] = r

    for r in db.popcen:
        if not citymuns or str(r.get("geocode", ""))[:5] in citymuns:
            _take(r)
    step(f"2024 POPCEN: {sum(map(len, popcen.values())):,} EA row(s) in {len(citymuns) or 'all'} City/Mun.")
    progress(30)

    if not (popcen or earf or gpkg):
        raise ValueError("All three sources are empty: load at least one source first.")

    geocodes = sorted(set(popcen) | set(earf) | set(gpkg))
    records = []
    for i, gc in enumerate(geocodes):
        if i % 500 == 0:
            if cancelled():
                return None
            progress(30 + int(55 * i / max(1, len(geocodes))))
        p_rows, e_rows, g_rows = popcen.get(gc, []), earf.get(gc, []), gpkg.get(gc, [])

        # Pair split rows of EARF and GeoPackage by their new EA code.
        if len(e_rows) > 1 and len(g_rows) > 1:
            used, aligned = set(), []
            for e in e_rows:
                code = _entry_code(e)
                hit = next((j for j, g in enumerate(g_rows) if j not in used and _entry_code(g) == code), None)
                if hit is None:
                    aligned.append({})
                else:
                    aligned.append(g_rows[hit])
                    used.add(hit)
            aligned += [g for j, g in enumerate(g_rows) if j not in used]
            g_rows = aligned

        n = max(len(p_rows), len(e_rows), len(g_rows), 1)
        for k in range(n):
            p = p_rows[k] if k < len(p_rows) else {}
            e = e_rows[k] if k < len(e_rows) else {}
            g = g_rows[k] if k < len(g_rows) else {}
            status = _status(bool(p), bool(e), bool(g))

            if p:
                geo_name = str(p.get("geographic_name", "") or "").strip()
                geo_level = str(p.get("geographic_level", "") or "5 - EA").strip()
                reg, prov = str(p.get("region_code", "") or "").strip(), str(p.get("province_code", "") or "").strip()
                mun, brgy = str(p.get("city_mun_code", "") or "").strip(), str(p.get("barangay_code", "") or "").strip()
                old_ean = _ean6(p.get("ean", "") or "")
                no_eas = str(p.get("no_of_eas", "") or "").strip()
                an = str(p.get("areaname", "") or "").strip()
                hh_pop = str(p.get("household_population", "") or "").strip()
                phh = str(p.get("no_of_households", "") or "").strip()
                src = p
            else:
                # Not in POPCEN as an EA: codes and names from its POPCEN barangay row.
                b = bgy_rows.get(gc[:8], {})
                reg, prov = str(b.get("region_code", "") or "").strip(), str(b.get("province_code", "") or "").strip()
                mun, brgy = str(b.get("city_mun_code", "") or "").strip(), str(b.get("barangay_code", "") or "").strip()
                geo_name = str(b.get("geographic_name", "") or g.get("barangay", "") or "").strip()
                geo_level = "5 - EA" if geo_name else ""
                if len(gc) == 14 and gc.isdigit():
                    prov, mun, brgy = prov or gc[:3], mun or gc[3:5], brgy or gc[5:8]
                elif len(gc) == 16 and gc.isdigit():
                    reg, prov, mun, brgy = reg or gc[:2], prov or gc[2:5], mun or gc[5:7], brgy or gc[7:10]
                cand = gc[-6:] if len(gc) >= 14 and gc[-6:].isdigit() and gc[-6:] != "000000" else \
                    str(e.get("ea") or g.get("ean") or "").strip().replace(".0", "")
                old_ean = _ean6(cand)
                no_eas = "1" if old_ean else ""
                an = f"{geo_name} - EA {old_ean}" if geo_name and old_ean else \
                    str(e.get("areaname") or g.get("name") or geo_name or "").strip()
                hh_pop = phh = ""
                src = b
            delin = str(src.get("ea_subject_for_delineation", "") or "").strip()
            merge = str(src.get("ea_subject_for_merging", "") or "").strip()
            gap = str(src.get("ea_with_gap_overlap", "") or "").strip()
            p_rem = str(src.get("remarks", "") or "").strip()

            ehh = str(e.get("household_count") or e.get("number_of_households") or g.get("hhcount")
                      or g.get("hh_count") or "").strip()
            e_hh = _clean_count(e.get("household_count") or e.get("earf_household_count")
                                or _first_by_key(e, ("household count (2026)", "household count",
                                                     "household_count_2026", "hh_count", "hhcount")))
            e_bl = _clean_count(e.get("building_count") or e.get("earf_building_count")
                                or _first_by_key(e, ("building count (2026)", "building count",
                                                     "building_count_2026", "bldg_count", "bldgcount")))
            diff = ""
            try:
                if phh not in ("", "-", "nan", "None") and ehh not in ("", "-", "nan", "None"):
                    d = int(round(float(ehh) - float(phh)))
                    diff = f"{d:+d}" if d else "0"
            except ValueError:
                pass

            new_raw = e.get("new_enumeration_area_code") or e.get("new_ean") or g.get("new_ean") or ""
            if not new_raw and g.get("code"):
                g_code = str(g.get("code", "")).strip().replace(".0", "")
                if len(g_code) == 6 and g_code.isdigit():
                    new_raw = g_code
            if not new_raw:
                cand = to_whole_number_str(str(e.get("ea") or g.get("ean") or g.get("new_ean") or "")
                                           .strip().replace(".0", ""))
                new_raw = cand if cand and cand != "1004" else (gc[-6:] if len(gc) >= 6 and gc[-6:].isdigit() else "")
            new_ean = _ean6(new_raw)
            is_reset = 1 if new_ean and old_ean and new_ean != old_ean else 0

            ea_t = str(e.get("ea_type") or g.get("ea_type") or "").strip()
            rem = str(e.get("remarks") or g.get("remarks") or (p.get("remarks") if p else "") or "").strip()
            low_t, low_r = ea_t.lower(), rem.lower()
            if n > 1 or "split" in low_t or "delineat" in low_t or "split" in low_r or "delineat" in low_r:
                lifecycle = "DELINEATED"
            elif "merg" in low_t or "merg" in low_r:
                lifecycle = "MERGED"
            elif is_reset:
                lifecycle = "RESET"
            elif "retain" in low_t:
                lifecycle = "RETAINED"
            elif p and not e and not g:
                lifecycle = "BASELINE"
            else:
                lifecycle = "RETAINED"

            has_geom = 1 if g and str(g.get("geom_status", "")).lower() != "no geometry" else 0
            g_hh = _clean_count(g.get("hh_count") or g.get("hhcount"))
            g_bl = _clean_count(g.get("bldg_count") or g.get("bldgcount"))
            hh_cnt = g_hh or e_hh or ehh
            bl_cnt = _clean_count(g_bl or e_bl or e.get("building_count"))
            raw_type = str(g.get("ea_type") or g.get("type") or g.get("code") or e.get("ea_type")
                           or ea_t or lifecycle or "").strip().upper()
            if "DELIN" in raw_type or "SPLIT" in raw_type:
                ea_type, year = "DELINEATED", "2026"
            elif "MERG" in raw_type:
                ea_type, year = "MERGED", "2026"
            else:
                ea_type, year = "RETAINED", "2024"
            e_rem = str(e.get("remarks") or g.get("remarks") or "").strip()

            rec = {
                "geocode": gc, "geographic_name": geo_name, "geographic_level": geo_level,
                "region_code": reg, "province_code": prov, "city_mun_code": mun, "barangay_code": brgy,
                "ean": old_ean, "no_of_eas": no_eas, "areaname": an, "household_population": hh_pop,
                "no_of_households": phh, "ea_subject_for_delineation": delin, "ea_subject_for_merging": merge,
                "popcen_remarks": p_rem, "new_enumeration_area_code": new_ean, "household_count": hh_cnt,
                "building_count": bl_cnt, "ea_type": ea_type, "source_year": year, "earf_remarks": e_rem,
                "recoded_ean": "", "match_status": status, "in_popcen": int(bool(p)), "in_earf": int(bool(e)),
                "in_gpkg": int(bool(g)), "popcen_households": phh, "earf_households": ehh, "household_diff": diff,
                "earf_household_count": hh_cnt, "earf_building_count": bl_cnt, "popcen_delineation": delin,
                "popcen_merging": merge, "popcen_gap_overlap": gap, "new_ean": new_ean, "is_reset": is_reset,
                "ea_lifecycle": lifecycle, "remarks": e_rem or p_rem or rem,
                "gpkg_layers": str(g.get("layer_source") or g.get("source_file") or ""),
                "has_geometry": has_geom,
                "geom_type": str(g.get("geom_status") or ("Polygon" if has_geom else "No Geometry")),
                "gpkg_hh_count": g_hh, "gpkg_bldg_count": g_bl,
            }
            if not is_summary_header_record(rec):
                records.append(rec)

    if cancelled():
        return None
    progress(88)
    compute_recoded_enumeration_areas(records)
    audit_matched_flags(records)  # FLAG-01 to FLAG-05, as when the original stores its match
    for i, r in enumerate(records, 1):
        r["id"] = i
    db.matched = records
    progress(100)
    return len(records)


# ================= SOURCE READERS (no database) =================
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
        "new_ean": col("new_ean", "code", "new_ea_code", "new enumeration area code", "new_enumeration_area_code"),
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


# Writers of the original take a database object; MemoryStore gives them the in-memory rows instead.
# Some writers also look up region / province / city / barangay names in the bundled POPCEN and GeoPackage
# databases by themselves. During an export (MemoryStore.lookups()) they are pointed at a throwaway file in
# the temp folder holding the loaded POPCEN and GeoPackage rows; it is deleted when the export ends.
_LOOKUP_DIR = tempfile.gettempdir()


class MemoryStore(POPCENDatabase):
    """Sources and matched rows held in memory, with the query methods the original's writers call."""

    ALL_CITIES = ("All Records", "All City/Mun", "All Uploaded City/Mun", "")

    def __init__(self):  # noqa: D107 - deliberately no database set-up
        self.popcen, self.earf, self.gpkg, self.matched = [], [], [], []
        self.qa_results = {}
        # Geometry for the GeoPackage deliverable: ONLY the EA sources loaded in the EA GeoPackages box
        # (file paths / layer URIs, or a layer object for memory / scratch layers). The writer exports every
        # polygon of these sources in the City/Mun, so nothing else may be in this list.
        self.geom_sources = []
        self.popcen_db_path = self.db_path = self.earf_db_path = self.gpkg_db_path = ""

    def lookups(self):
        """Context manager: name lookups of the writers read the loaded rows (temporary file, removed after)."""
        import contextlib
        from _coprocessing.db import database as engine

        @contextlib.contextmanager
        def _ctx():
            path = os.path.join(_LOOKUP_DIR, f"gmd_earf_v2_lookup_{os.getpid()}_{id(self)}.sqlite")
            # Built once and reused until the loaded POPCEN / GeoPackage rows change (a load replaces the lists).
            sig = (id(self.popcen), len(self.popcen), id(self.gpkg), len(self.gpkg))
            if getattr(self, "_lookup_sig", None) != sig or not os.path.exists(path):
                self.drop_lookup()
                with contextlib.closing(sqlite3.connect(path)) as conn:
                    for table, rows in (("popcen_records", self.popcen), ("gpkg_records", self.gpkg)):
                        cols = sorted({k for r in rows for k in r} | {"geocode"})
                        conn.execute(f"CREATE TABLE {table} ({', '.join(f'[{c}] TEXT' for c in cols)})")
                        conn.executemany(f"INSERT INTO {table} VALUES ({', '.join('?' * len(cols))})",
                                         [[str(r.get(c, "") or "") for c in cols] for r in rows])
                        conn.execute(f"CREATE INDEX idx_{table}_gc ON {table} (geocode)")
                    conn.commit()
                self._lookup_sig = sig
            saved = {n: getattr(engine, n) for n in ("get_default_db_path", "get_default_gpkg_db_path",
                                                     "get_default_earf_db_path")}
            for n in saved:
                setattr(engine, n, lambda p=path: p)
            self.popcen_db_path = self.db_path = self.gpkg_db_path = self.earf_db_path = path
            try:
                yield path
            finally:
                for n, fn in saved.items():
                    setattr(engine, n, fn)
                self.popcen_db_path = self.db_path = self.earf_db_path = self.gpkg_db_path = ""
        return _ctx()

    def drop_lookup(self):
        """Delete the temporary lookup file (when the sources change and when the window closes)."""
        path = os.path.join(_LOOKUP_DIR, f"gmd_earf_v2_lookup_{os.getpid()}_{id(self)}.sqlite")
        for suffix in ("", "-wal", "-shm", "-journal"):
            try:
                os.remove(path + suffix)
            except OSError:
                pass
        self._lookup_sig = None

    def export_output_summary_to_excel(self, out_excel, search=None, status=None, ea_lifecycle=None,
                                       flag_filter=None, discrepancy_only=False, city_mun=None, metadata=None):
        # Full place names up front: the shared writer fails when the province or city name is missing.
        meta = dict(metadata or {})
        if city_mun:
            hier = self.get_citymun_hierarchy(city_mun)
            meta.setdefault("province_code", hier["province_code"])
            meta.setdefault("city_mun_code", str(city_mun)[3:5])
            meta["province"] = meta.get("province") or hier["province"] or "PROVINCE"
            meta["city_mun"] = meta.get("municipality") or hier["city_mun"] or "MUNICIPALITY"
            meta["region"] = meta.get("region") or hier["region"]
        return super().export_output_summary_to_excel(out_excel, search, status, ea_lifecycle, flag_filter,
                                                      discrepancy_only, city_mun, meta)

    def _no_connection(self, *_args):
        raise sqlite3.OperationalError("EARF Post-Processing (v2) works without a database")

    _get_connection = _get_earf_connection = _get_gpkg_connection = _no_connection

    # ── counts ──
    def record_count(self):
        return len(self.popcen)

    def earf_record_count(self):
        return len(self.earf)

    def gpkg_record_count(self):
        return len(self.gpkg)

    def matched_record_count(self):
        return len(self.matched)

    def is_populated(self):
        return bool(self.popcen)

    def is_earf_populated(self):
        return bool(self.earf)

    def is_gpkg_populated(self):
        return bool(self.gpkg)

    def is_matched_populated(self):
        return bool(self.matched)

    def clear_matched_records(self):
        self.matched = []

    def store_qa_result(self, city_mun_code, summary):
        self.qa_results[city_mun_code] = summary

    def get_qa_result(self, city_mun_code):
        return self.qa_results.get(city_mun_code)

    # ── matched rows ──
    @staticmethod
    def _is_header(r):
        gc = str(r.get("geocode") or "")
        if gc.endswith("00000000"):
            return True
        empty = lambda k: str(r.get(k) or "") == ""  # noqa: E731
        return (gc.endswith("000000") and not int(r.get("in_popcen") or 0) and not int(r.get("has_geometry") or 0)
                and str(r.get("new_enumeration_area_code") or "") in ("", "000000")
                and empty("household_count") and empty("building_count"))

    def _in_city(self, r, city_mun):
        return not city_mun or city_mun in self.ALL_CITIES or str(r.get("geocode") or "")[:5] == str(city_mun)[:5]

    def filter_matched(self, search=None, status=None, ea_lifecycle=None, flag_filter=None,
                       discrepancy_only=False, city_mun=None):
        """Same filters as the original's query_matched_records, on the in-memory rows."""
        s = (search or "").strip().lower()
        keys = ("areaname", "geographic_name", "geocode", "ean", "new_ean", "new_enumeration_area_code",
                "recoded_ean", "ea_type", "remarks", "popcen_remarks", "earf_remarks")
        out = []
        for r in self.matched:
            if self._is_header(r) or not self._in_city(r, city_mun):
                continue
            if s and not any(s in str(r.get(k) or "").lower() for k in keys):
                continue
            st = r.get("match_status")
            if status and status != "All Records":
                if status == "Discrepancies Only" and st == "MATCHED_ALL":
                    continue
                if status != "Discrepancies Only" and st != status:
                    continue
            life, typ = str(r.get("ea_lifecycle") or "").upper(), str(r.get("ea_type") or "").upper()
            if ea_lifecycle and ea_lifecycle != "All EA Types":
                if ea_lifecycle == "Retained Only":
                    ok = life == "RETAINED" or "RETAIN" in typ
                elif ea_lifecycle in ("Delineated / Split Only", "Reset / Delineated Only", "Split EAs Only"):
                    ok = (int(r.get("is_reset") or 0) == 1 or life in ("RESET", "DELINEATED", "SPLIT")
                          or "DELIN" in typ or "SPLIT" in typ)
                elif ea_lifecycle == "Merged EAs Only":
                    ok = "MERG" in life or "MERG" in typ
                else:
                    ok = ea_lifecycle.upper() in life or ea_lifecycle.upper() in typ
                if not ok:
                    continue
            if discrepancy_only and st == "MATCHED_ALL" and not int(r.get("is_reset") or 0) \
                    and str(r.get("household_diff") or "") in ("", "0"):
                continue
            flags = str(r.get("validation_flags") or "")
            if flag_filter and flag_filter != "All Records":
                if flag_filter in ("Any Flag / Issue", "Any Flag", "Has Flag"):
                    if not flags:
                        continue
                elif flag_filter.split(":")[0].strip() not in flags:
                    continue
            out.append(r)
        out.sort(key=lambda r: (str(r.get("geocode") or ""), r.get("id", 0)))
        return out

    def query_matched_records(self, search=None, status=None, ea_lifecycle=None, flag_filter=None,
                              discrepancy_only=False, city_mun=None, limit=1000, offset=0):
        rows = self.filter_matched(search, status, ea_lifecycle, flag_filter, discrepancy_only, city_mun)
        return [dict(r) for r in rows[offset:offset + limit]], len(rows)

    def get_matched_kpis(self, city_mun=None):
        rows = [r for r in self.matched if not self._is_header(r) and self._in_city(r, city_mun)]
        st = collections.Counter(r.get("match_status") for r in rows)
        return {
            "total_geocodes": len(rows), "matched_all": st["MATCHED_ALL"],
            "popcen_gpkg": st["UNMATCHED_POPCEN_GPKG"], "popcen_earf": st["UNMATCHED_POPCEN_EARF"],
            "gpkg_earf": st["UNMATCHED_GPKG_EARF"],
            "single_source": st["UNMATCHED_POPCEN"] + st["UNMATCHED_GPKG"] + st["UNMATCHED_EARF"],
            "reset_eas": sum(1 for r in rows if int(r.get("is_reset") or 0) == 1
                             or str(r.get("ea_lifecycle") or "").upper() in ("RESET", "DELINEATED")
                             or (r.get("new_ean") and r.get("ean") != r.get("new_ean"))),
            "hh_diffs": sum(1 for r in rows if str(r.get("household_diff") or "") not in ("", "0")),
            "with_geom": sum(1 for r in rows if int(r.get("has_geometry") or 0) == 1),
        }

    def get_processed_citymuns(self):
        codes = sorted({str(r.get("geocode") or "")[:5] for r in self.matched
                        if len(str(r.get("geocode") or "")) >= 8 and str(r.get("geocode"))[:5].isdigit()
                        and str(r.get("geocode"))[:5] != "00000"})
        out = []
        for c in codes:
            name = self.get_citymun_hierarchy(c).get("city_mun")
            name = name if is_valid_mun_name(name) else f"City/Mun {c}"
            out.append({"code": c, "name": name, "display": f"{c} - {name}"})
        return out

    def get_citymun_hierarchy(self, city_mun_code):
        cm = str(city_mun_code or "").strip()[:5]
        reg = prov = mun = reg_code = prov_code = ""
        for r in self.gpkg:
            if str(r.get("geocode") or "")[:5] == cm and r.get("region") and r.get("province") \
                    and is_valid_mun_name(r.get("city_mun")):
                reg, prov, mun = r["region"], r["province"], r["city_mun"]
                break
        for r in self.popcen:
            level, gc = str(r.get("geographic_level") or ""), str(r.get("geocode") or "")
            if gc[:5] == cm:
                reg_code = reg_code or r.get("region_code", "")
                prov_code = prov_code or r.get("province_code", "")
                if not mun and ("3" in level or "City" in level or "Mun" in level) \
                        and is_valid_mun_name(r.get("geographic_name") or r.get("areaname")):
                    mun = r.get("geographic_name") or r.get("areaname")
        for r in self.popcen:
            level = str(r.get("geographic_level") or "")
            if not prov and "2 - Prov" in level and r.get("province_code") == prov_code and prov_code:
                prov = r.get("geographic_name", "")
            if not reg and "1 - Reg" in level and r.get("region_code") == reg_code and reg_code:
                reg = r.get("geographic_name", "")
        return {"region": reg, "province": prov, "city_mun": mun, "region_code": reg_code,
                "province_code": prov_code or cm[:3], "city_mun_code": cm}

    # ── validation reports ──
    def _city_rows(self, rows, city_mun_code, prov_key=None, mun_key=None):
        if not city_mun_code:
            return [dict(r, id=i) for i, r in enumerate(rows, 1)]
        out = []
        for i, r in enumerate(rows, 1):
            if str(r.get("geocode") or "")[:5] == city_mun_code or (
                    prov_key and r.get(prov_key) == city_mun_code[:3] and r.get(mun_key) == city_mun_code[3:5]):
                out.append(dict(r, id=i))
        return out

    def export_prelim_earf_validation_excel(self, output_path, city_mun_code=None, progress_callback=None):
        earf = self._city_rows(self.earf, city_mun_code, "prov", "mun")
        out = run_prelim_earf_validations(earf_records=earf, popcen_records=self._city_rows(self.popcen,
                                          city_mun_code), progress_callback=progress_callback)
        return generate_validation_excel_report(output_path, {"summary": out.get("summary", []),
                                                              "issues_by_rule": out.get("issues_by_rule", {})})

    def export_gpkg_validation_excel(self, output_path, city_mun_code=None, progress_callback=None):
        out = run_gpkg_validations(
            gpkg_records=self._city_rows(self.gpkg, city_mun_code),
            earf_records=self._city_rows(self.earf, city_mun_code, "prov", "mun"),
            popcen_records=self._city_rows(self.popcen, city_mun_code), progress_callback=progress_callback)
        return generate_gpkg_validation_excel_report(output_path, {"summary": out.get("summary", []),
                                                                   "issues_by_rule": out.get("issues_by_rule", {})})


def layer_geometry_source(lyr):
    """What to give the GeoPackage writer for one ticked EA layer.

    A layer stored in a file becomes its URI with an explicit '|layername=' (so only that table is read,
    and a layer filter / subset string is kept). Any other layer (memory, scratch) is passed as the layer.
    """
    src = lyr.source()
    base = src.split("|")[0]
    if lyr.providerType() != "ogr" or not os.path.exists(base):
        return lyr
    if "|layername=" not in src:
        try:
            from qgis.core import QgsProviderRegistry
            table = QgsProviderRegistry.instance().decodeUri("ogr", src).get("layerName")
        except Exception:  # noqa: BLE001
            table = None
        if table:
            rest = src[len(base):]
            src = f"{base}|layername={table}{rest}"
    return src


def norm_geocode(value):
    """14-digit EA geocode from a stored value: digits only; a 16-digit code with the region in front
    (e.g. 0600604015001000) loses the 2 region digits."""
    s = str(value if value is not None else "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    s = re.sub(r"\D", "", s)
    return s[2:] if len(s) == 16 else s


def polygon_geocode(attrs):
    """The 14-digit geocode of one EA polygon, found from whatever code fields it has."""
    lower = {str(k).strip().lower(): v for k, v in attrs.items() if k is not None}
    for key in ("geocode", "ea_geocode", "psgc_ea"):
        gc = norm_geocode(lower.get(key))
        if len(gc) == 14:
            return gc
    bgy = norm_geocode(lower.get("bgy_geocode"))
    bgy = bgy[2:] if len(bgy) == 10 else bgy  # region-prefixed barangay code
    ean = next((v for v in (lower.get("ean"), lower.get("ea")) if v is not None and str(v).strip()
                and str(v) != "NULL"), "")
    ean = re.sub(r"\D", "", str(ean)[:-2] if str(ean).endswith(".0") else str(ean))
    if len(bgy) == 8 and ean:
        return bgy + ean.zfill(6)
    gc = norm_geocode(build_geocode(attrs, GPKG_EARF_FIELDS))
    return gc if len(gc) >= 8 else ""


def text_field(name):
    """A string QgsField (QMetaType on QGIS 3.38+, where the QVariant form is deprecated)."""
    from qgis.core import Qgis, QgsField
    if Qgis.versionInt() >= 33800:
        from qgis.PyQt.QtCore import QMetaType
        return QgsField(name, getattr(QMetaType, "QString", None) or QMetaType.Type.QString)
    from qgis.PyQt.QtCore import QVariant
    return QgsField(name, QVariant.String)


def city_polygons(sources, codes, step=print):
    """Exactly the EA polygons of each City/Mun in `codes`, read from the loaded EA sources in ONE pass.

    Each polygon's City/Mun comes from its own codes (polygon_geocode), never from the file name. Polygons of
    other City/Muns are left out; polygons with no usable geocode are counted. An exact duplicate (same geocode
    and same geometry, e.g. the same EA in two loaded files) is kept once. The 'geocode' field of each result
    layer is the 14-digit code, so the GeoPackage writer reads the right City/Mun.

    Returns ({code: (memory layer, {"kept", "duplicates", "same_shape"})}, no_geocode_count).
    """
    from qgis.core import (QgsCoordinateTransform, QgsCoordinateTransformContext, QgsFeature, QgsProject,
                           QgsVectorLayer)
    codes = set(codes)
    layers = [lyr for src in sources for lyr in ea_source_layers(src)]
    crs = layers[0].crs() if layers else None
    names = []
    for lyr in layers:
        for f in lyr.fields():
            n = f.name()
            if n.lower() not in ("fid", "geocode") and n not in names:
                names.append(n)

    out, feats, stats, seen, shapes = {}, {}, {}, {}, {}
    for code in codes:
        lyr = QgsVectorLayer(f"MultiPolygon?crs={crs.authid() if crs else 'EPSG:4326'}", f"ea_{code}", "memory")
        if crs is not None and crs.isValid():
            lyr.setCrs(crs)
        lyr.dataProvider().addAttributes([text_field("geocode")] + [text_field(n) for n in names])
        lyr.updateFields()
        out[code], feats[code], seen[code], shapes[code] = lyr, [], set(), {}
        stats[code] = {"kept": 0, "duplicates": 0, "same_shape": 0}
    no_geocode = 0
    ctx = QgsProject.instance().transformContext() or QgsCoordinateTransformContext()
    for lyr in layers:
        tr = QgsCoordinateTransform(lyr.crs(), crs, ctx) if crs and lyr.crs() != crs else None
        fnames = [f.name() for f in lyr.fields()]
        for feat in lyr.getFeatures():
            if not feat.hasGeometry() or feat.geometry().isEmpty():
                continue
            attrs = {n: feat[n] for n in fnames}
            gc = polygon_geocode(attrs)
            if not gc:
                no_geocode += 1
                continue
            code = gc[:5]
            if code not in codes:
                continue
            geom = feat.geometry()
            if tr is not None:
                geom.transform(tr)
            geom.convertToMultiType()
            wkb = geom.asWkb()
            shape = wkb.data() if hasattr(wkb, "data") else bytes(wkb)
            if (gc, shape) in seen[code]:
                stats[code]["duplicates"] += 1
                continue
            seen[code].add((gc, shape))
            if shape in shapes[code] and shapes[code][shape] != gc:
                stats[code]["same_shape"] += 1
                step(f"    note: EA {gc} has the same shape as EA {shapes[code][shape]} (both kept)")
            shapes[code].setdefault(shape, gc)
            f = QgsFeature(out[code].fields())
            f.setGeometry(geom)
            f.setAttributes([gc] + [None if attrs.get(n) is None or str(attrs.get(n)) == "NULL"
                                    else str(attrs.get(n)) for n in names])
            feats[code].append(f)
    result = {}
    for code in codes:
        out[code].dataProvider().addFeatures(feats[code])
        stats[code]["kept"] = len(feats[code])
        result[code] = (out[code], stats[code])
    return result, no_geocode


def ea_source_layers(source):
    """Polygon layers of an EA source: a layer object, a project layer id, a 'file|layername=' URI or a file
    (every polygon table in it)."""
    from qgis.core import QgsProject, QgsVectorLayer, QgsWkbTypes
    from _coprocessing.db.database import get_gpkg_polygon_layer_info
    if not isinstance(source, str):
        layers = [source]
    elif QgsProject.instance().mapLayer(source) is not None:
        layers = [QgsProject.instance().mapLayer(source)]
    elif "|layername=" in source:
        layers = [QgsVectorLayer(source, os.path.basename(source.split("|")[0]), "ogr")]
    else:
        try:
            _, tables, _ = get_gpkg_polygon_layer_info(source)
        except Exception:  # noqa: BLE001
            tables = []
        base = os.path.splitext(os.path.basename(source))[0]
        layers = [QgsVectorLayer(f"{source}|layername={t}" if t else source, f"{base} - {t}" if t else base, "ogr")
                  for t in (tables or [None])]
    return [lyr for lyr in layers if isinstance(lyr, QgsVectorLayer) and lyr.isValid()
            and lyr.geometryType() == QgsWkbTypes.PolygonGeometry]


def ea_layer_check(lyr, sample=200):
    """(ok, reason): an EA layer is usable when its polygons' geocodes can be worked out from any of their code
    fields (geocode, ea_geocode, bgy_geocode + ean, or province / city-mun / barangay codes + ean). Name columns
    such as city_mun are not required."""
    from qgis.core import QgsFeatureRequest
    names = [f.name() for f in lyr.fields()]
    if not {n.lower() for n in names} & {"ean", "ea", "ea_code", "ea_geocode", "psgc_ea", "new_ean"}:
        return False, "no EA number field (ean / ea / ea_geocode / new_ean): a barangay or other layer"
    seen = 0
    for feat in lyr.getFeatures(QgsFeatureRequest().setLimit(sample)):
        seen += 1
        if len(polygon_geocode({n: feat[n] for n in names})) >= 8:
            return True, ""
    if not seen:
        return False, "no features"
    return False, ("no EA geocode found: needs geocode / ea_geocode, or bgy_geocode + ean, or province, "
                   "city-mun and barangay codes + ean")


def read_ea_frame(source):
    """(DataFrame, skipped): the EA polygons of a source, one row per polygon with its fields, 'geocode' worked
    out by polygon_geocode and the source name. Polygons whose geocode cannot be worked out are counted in
    `skipped` and left out. Unlike the original's load_gpkg_data, no fixed set of columns is required."""
    rows, skipped = [], 0
    for lyr in ea_source_layers(source):
        names = [f.name() for f in lyr.fields()]
        src_name = os.path.basename(lyr.source().split("|")[0]) if lyr.providerType() == "ogr" else lyr.name()
        for feat in lyr.getFeatures():
            if not feat.hasGeometry() or feat.geometry().isEmpty():
                continue
            attrs = {n: feat[n] for n in names}
            gc = polygon_geocode(attrs)
            if len(gc) < 8:
                skipped += 1
                continue
            row = {n: (None if v is None or str(v) == "NULL" else v) for n, v in attrs.items()}
            row["geocode"] = gc
            row["layer_source"] = lyr.name()
            row["source_file"] = src_name
            row["geom_status"] = geom_label(feat)
            rows.append(row)
    return pd.DataFrame(rows), skipped


def geom_label(feat):
    from qgis.core import QgsWkbTypes
    try:
        return QgsWkbTypes.displayString(feat.geometry().wkbType())
    except Exception:  # noqa: BLE001
        return "Polygon"


def gpkg_feature_count(path):
    """Features in the (single) layer of a written GeoPackage, or -1 if it cannot be opened."""
    from qgis.core import QgsVectorLayer
    lyr = QgsVectorLayer(path, "check", "ogr")
    return lyr.featureCount() if lyr.isValid() else -1


def source_key(src):
    """Identity of an EA source: (file, table), table '*' for a whole file; ('layer', id) for a memory layer."""
    if isinstance(src, str):
        base, _, rest = src.partition("|")
        m = re.search(r"layername=([^|]+)", rest)
        return (os.path.normcase(os.path.abspath(base)), m.group(1) if m else "*")
    try:
        return ("layer", src.id())
    except Exception:  # noqa: BLE001
        return ("obj", id(src))


def same_source(a, b):
    """True when two source keys read the same polygons (same file and table, or the whole file)."""
    return a[0] == b[0] and (a[1] == b[1] or "*" in (a[1], b[1]))


def clean_name(name, fallback="ea2026"):
    s = re.sub(r"\s*\([^)]*\)", "", name or "")
    return re.sub(r"[^a-zA-Z0-9]+", "_", s).strip("_").lower() or fallback


def deliverable_names(code, mun_name):
    """File names of the deliverables of one City/Municipality (same as EARF Post-Processing)."""
    pppmm, cm = code[:5], clean_name(mun_name)
    return {"gpkg": f"{pppmm}_ea2026.gpkg", "earf": f"{pppmm}_final_earf_{cm}.xlsx",
            "mis": f"{pppmm}_MIS_{cm}.xlsx", "pcd": f"{pppmm}_earf2026_PCD.xlsx",
            "summary": f"{pppmm}_{clean_name(mun_name, 'citymun')}_summary.xlsx", "layer": cm}


# ================= DIALOG =================
def make_dialog_class():
    from qgis.core import QgsApplication, QgsProject, QgsVectorLayer, QgsWkbTypes
    from qgis.PyQt import QtWidgets
    from qgis.PyQt.QtCore import QEvent, QSize, Qt, QThread, QTimer, pyqtSignal
    from qgis.PyQt.QtGui import QBrush, QColor, QIcon

    LAYER_ID_ROLE = Qt.UserRole

    def group(title=""):
        box = QtWidgets.QGroupBox(title)
        box.setStyleSheet(GRP_STYLE)
        return box, QtWidgets.QVBoxLayout(box)

    def button(text, height=30, icon=None):
        b = QtWidgets.QPushButton(text)
        if icon:
            b.setIcon(QgsApplication.getThemeIcon(icon))
        b.setFixedHeight(height)
        return b

    class Worker(QThread):
        """Runs job(step, progress, cancelled) off the GUI thread."""
        line = pyqtSignal(str)
        pct = pyqtSignal(int)
        done = pyqtSignal(object, str)

        def __init__(self, job):
            super().__init__()
            self.job = job
            self.stop = False

        def run(self):
            try:
                result = self.job(self.line.emit, self.pct.emit, lambda: self.stop)
                self.done.emit(result, "")
            except Exception as err:  # noqa: BLE001 - shown to the user
                self.done.emit(None, str(err) or err.__class__.__name__)

    class CompactList(QtWidgets.QListWidget):
        def sizeHint(self):
            return QSize(super().sizeHint().width(), 90)

    class LayerCheckDelegate(QtWidgets.QStyledItemDelegate):
        """Clicking anywhere on a layer row toggles its checkbox."""

        def editorEvent(self, event, model, option, index):
            if not (index.flags() & Qt.ItemIsUserCheckable) or not (index.flags() & Qt.ItemIsEnabled):
                return False
            if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                cur = index.data(Qt.CheckStateRole)
                model.setData(index, Qt.Unchecked if cur == Qt.Checked else Qt.Checked, Qt.CheckStateRole)
                return True
            return False

    class Dialog(QtWidgets.QDialog):
        def __init__(self, iface, parent=None):
            super().__init__(parent)
            self.setObjectName(DIALOG_NAME)
            self.setWindowTitle(f"{DIALOG_TITLE} (v2) — EA Tools")
            icon = os.path.join(_HERE, TOOL_ICON)
            if os.path.exists(icon):
                self.setWindowIcon(QIcon(icon))
            self.setWindowFlags(self.windowFlags() | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint)
            self.setAttribute(Qt.WA_DeleteOnClose, True)
            self.setMinimumSize(980, 640)
            self.resize(1280, 820)

            self.iface = iface
            self.db = MemoryStore()  # no database: everything stays in memory while the window is open
            self.worker = None
            self.page = 0
            self.page_size = DEFAULT_PAGE_SIZE
            self.total = 0
            self.is_dark = self.palette().color(self.palette().Window).lightness() < 128

            root = QtWidgets.QVBoxLayout(self)
            root.setContentsMargins(12, 12, 12, 12)
            root.setSpacing(8)
            self.title_label = QtWidgets.QLabel(DIALOG_TITLE)
            root.addWidget(self.title_label)
            self.sub_label = QtWidgets.QLabel(DIALOG_SUBTITLE)
            self.sub_label.setWordWrap(True)
            root.addWidget(self.sub_label)
            self.sep_line = QtWidgets.QFrame()
            self.sep_line.setFrameShape(QtWidgets.QFrame.HLine)
            root.addWidget(self.sep_line)

            self.tabs = QtWidgets.QTabWidget()
            self.tabs.addTab(self._build_main_tab(), "EARF Post-Processing")
            self.tabs.addTab(self._build_help_tab(), "Help and Information")
            root.addWidget(self.tabs, 1)

            close_row = QtWidgets.QHBoxLayout()
            close_row.addStretch()
            close_btn = QtWidgets.QPushButton("Close")
            close_btn.setMinimumWidth(100)
            close_btn.clicked.connect(self.close)
            close_row.addWidget(close_btn)
            root.addLayout(close_row)

            self.export_root.setText(DEFAULT_FINAL_EXPORT_ROOT if os.path.isdir(DEFAULT_FINAL_EXPORT_ROOT) else "")
            self.fill_layers()
            QgsProject.instance().layersAdded.connect(self.fill_layers)
            QgsProject.instance().layersRemoved.connect(self.fill_layers)
            self.apply_theme()
            self.refresh_sources()
            self.refresh_citymuns()
            self.reload()

        # ──────────────── construction ────────────────
        def _build_main_tab(self):
            tab = QtWidgets.QWidget()
            outer = QtWidgets.QHBoxLayout(tab)
            outer.setContentsMargins(6, 6, 6, 6)
            outer.setSpacing(8)

            # ── LEFT: sources, match, progress ──
            left = QtWidgets.QWidget()
            left.setFixedWidth(LEFT_WIDTH)
            ll = QtWidgets.QVBoxLayout(left)
            ll.setContentsMargins(0, 0, 0, 0)
            ll.setSpacing(6)

            box, lay = group("2024 POPCEN")
            self.pop_hint = self._hint()
            lay.addWidget(self.pop_hint)
            row = QtWidgets.QHBoxLayout()
            b1, b2 = button("Load Files…", 26), button("Load Folder…", 26)
            b1.setToolTip("Read 2024 POPCEN Excel / CSV files.")
            b2.setToolTip("Read every POPCEN Excel / CSV file in a folder (and its subfolders).")
            b1.clicked.connect(lambda: self.import_files("popcen"))
            b2.clicked.connect(lambda: self.import_folder("popcen"))
            row.addWidget(b1)
            row.addWidget(b2)
            lay.addLayout(row)
            ll.addWidget(box)

            box, lay = group("Preliminary EARF")
            self.earf_hint = self._hint()
            lay.addWidget(self.earf_hint)
            row = QtWidgets.QHBoxLayout()
            b1, b2 = button("Load Files…", 26), button("Load Folder…", 26)
            b1.setToolTip("Read Preliminary EARF Excel files.")
            b2.setToolTip("Read every *_earf Excel file in a folder (and its subfolders).")
            b1.clicked.connect(lambda: self.import_files("earf"))
            b2.clicked.connect(lambda: self.import_folder("earf"))
            row.addWidget(b1)
            row.addWidget(b2)
            lay.addLayout(row)
            ll.addWidget(box)

            box, lay = group("EA GeoPackages")
            row = QtWidgets.QHBoxLayout()
            all_btn, none_btn = button("Select All", 24), button("Clear", 24)
            all_btn.setToolTip("Tick every EA layer whose geocodes can be worked out (greyed layers are left out).")
            none_btn.setToolTip("Untick every layer.")
            all_btn.clicked.connect(lambda: self.tick_layers(True))
            none_btn.clicked.connect(lambda: self.tick_layers(False))
            row.addWidget(all_btn)
            row.addWidget(none_btn)
            lay.addLayout(row)
            self.layer_list = CompactList()
            self.layer_list.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
            self.layer_list.setAlternatingRowColors(True)
            self.layer_list.setItemDelegate(LayerCheckDelegate(self.layer_list))
            self.layer_list.setMinimumHeight(90)
            self.layer_list.setToolTip("Polygon layers loaded in QGIS. Click a row to tick it; the ticked\n"
                                       "layers are read together by Load Ticked Layers.")
            lay.addWidget(self.layer_list, 1)
            imp = button("Load Ticked Layers", 28, "/mActionAddOgrLayer.svg")
            imp.clicked.connect(self.import_layers)
            lay.addWidget(imp)
            row = QtWidgets.QHBoxLayout()
            b1, b2 = button("Load Files…", 26), button("Load Folder…", 26)
            b1.setToolTip("Read EA GeoPackage files (*.gpkg).")
            b2.setToolTip("Read every *_latest GeoPackage in a folder (version folders skipped).")
            b1.clicked.connect(lambda: self.import_files("gpkg"))
            b2.clicked.connect(lambda: self.import_folder("gpkg"))
            row.addWidget(b1)
            row.addWidget(b2)
            lay.addLayout(row)
            self.gpkg_hint = self._hint()
            lay.addWidget(self.gpkg_hint)
            ll.addWidget(box, 1)

            self.replace_chk = QtWidgets.QCheckBox("Replace what is loaded")
            self.replace_chk.setChecked(True)
            self.replace_chk.setToolTip("On: loading a source replaces what was loaded for it.\n"
                                        "Off: the new records are added to it.")
            ll.addWidget(self.replace_chk)

            box, lay = group("Match")
            self.match_btn = button("Match Sources", 32, "/mActionStart.svg")
            self.match_btn.setDefault(True)
            self.match_btn.setToolTip("Outer-join the three sources on geocode and list every geocode found.\n"
                                      "Replaces the previous match.")
            self.match_btn.clicked.connect(self.run_match)
            lay.addWidget(self.match_btn)
            self.auto_match_chk = QtWidgets.QCheckBox("Match after loading")
            self.auto_match_chk.setChecked(str(self.setting("auto_match") or "true").lower() != "false")
            self.auto_match_chk.setToolTip("Run Match Sources by itself each time a source is loaded.")
            self.auto_match_chk.toggled.connect(lambda on: self.setting("auto_match", "true" if on else "false"))
            lay.addWidget(self.auto_match_chk)
            self.match_hint = self._hint("Every geocode found in any source is kept; the status says which "
                                         "sources have it.")
            lay.addWidget(self.match_hint)
            ll.addWidget(box)

            row = QtWidgets.QHBoxLayout()
            self.clear_btn = button("Clear", 30)
            self.clear_btn.setToolTip("Empty the matched list and the log (the loaded sources are kept).")
            self.clear_btn.clicked.connect(self.clear_all)
            self.stop_btn = button("Stop", 30, "/mActionStop.svg")
            self.stop_btn.setEnabled(False)
            self.stop_btn.clicked.connect(self.stop)
            row.addWidget(self.clear_btn)
            row.addWidget(self.stop_btn)
            ll.addLayout(row)
            self.progress = QtWidgets.QProgressBar()
            self.progress.setTextVisible(False)
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.progress.setFixedHeight(18)
            ll.addWidget(self.progress)
            left.setMinimumHeight(620)
            scroll = QtWidgets.QScrollArea()
            scroll.setWidget(left)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setFixedWidth(LEFT_WIDTH + 18)

            # ── RIGHT: summary, filters, list, actions, log ──
            right = QtWidgets.QWidget()
            rl = QtWidgets.QVBoxLayout(right)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(6)
            self.summary = QtWidgets.QLabel(NO_RESULTS)
            self.summary.setWordWrap(True)
            rl.addWidget(self.summary)

            f1 = QtWidgets.QHBoxLayout()
            self.search = QtWidgets.QLineEdit()
            self.search.setPlaceholderText("Filter by geocode, areaname, barangay, EAN or remarks…")
            self.search.setClearButtonEnabled(True)
            self.search.returnPressed.connect(self.reload)
            self.search.textChanged.connect(lambda t: None if t else self.reload())
            f1.addWidget(self.search, 1)
            f1.addWidget(QtWidgets.QLabel("City/Mun"))
            self.citymun = QtWidgets.QComboBox()
            self.citymun.setMinimumWidth(200)
            self.citymun.currentIndexChanged.connect(self.reload)
            f1.addWidget(self.citymun)
            rl.addLayout(f1)

            f2 = QtWidgets.QHBoxLayout()
            self.filters = {}
            for label, choices in (("Show", STATUS_CHOICES), ("EA Type", EA_TYPE_CHOICES), ("Flags", FLAG_CHOICES)):
                f2.addWidget(QtWidgets.QLabel(label))
                cb = QtWidgets.QComboBox()
                for c in choices:
                    cb.addItem(STATUS_TEXT.get(c, c), c)
                cb.currentIndexChanged.connect(self.reload)
                f2.addWidget(cb)
                self.filters[label] = cb
            f2.addStretch(1)
            self.prev_btn = QtWidgets.QToolButton()
            self.prev_btn.setText("◀")
            self.prev_btn.clicked.connect(lambda: self.turn(-1))
            self.page_label = QtWidgets.QLabel()
            self.next_btn = QtWidgets.QToolButton()
            self.next_btn.setText("▶")
            self.next_btn.clicked.connect(lambda: self.turn(1))
            self.size_cb = QtWidgets.QComboBox()
            for n in PAGE_SIZES:
                self.size_cb.addItem(f"{n} / page", n)
            self.size_cb.setCurrentIndex(PAGE_SIZES.index(DEFAULT_PAGE_SIZE))
            self.size_cb.currentIndexChanged.connect(self.on_page_size)
            for w in (self.prev_btn, self.page_label, self.next_btn, self.size_cb):
                f2.addWidget(w)
            rl.addLayout(f2)

            self.table = QtWidgets.QTableWidget(0, len(TABLE_COLUMNS))
            self.table.setHorizontalHeaderLabels(TABLE_COLUMNS)
            self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
            self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
            self.table.setAlternatingRowColors(True)
            self.table.setSortingEnabled(True)
            self.table.verticalHeader().setVisible(False)
            self.table.horizontalHeader().setStretchLastSection(True)
            rl.addWidget(self.table, 1)

            self.legend = QtWidgets.QLabel(
                '<span style="background:#c8e6c9; color:#212121;">&nbsp;In all 3 sources&nbsp;</span>&nbsp; '
                '<span style="background:#fff3c4; color:#212121;">&nbsp;Missing in one source&nbsp;</span>&nbsp; '
                '<span style="background:#ffe0b2; color:#212121;">&nbsp;One source only&nbsp;</span>&nbsp;&nbsp; '
                'EA Type: <b style="color:#2e7d32;">RETAINED</b> · <b style="color:#1565c0;">DELINEATED</b> · '
                '<b style="color:#b45309;">MERGED</b> &nbsp;·&nbsp; red Flags = validation flag')
            rl.addWidget(self.legend)

            self.action_group, gf = group("Checks and Exports")
            gf.setContentsMargins(10, 20, 10, 10)
            row = QtWidgets.QHBoxLayout()
            row.addWidget(QtWidgets.QLabel("Export root"))
            self.export_root = QtWidgets.QLineEdit(self.setting("export_root"))
            self.export_root.setPlaceholderText("Folder holding the Region / Province / City-Mun subfolders")
            self.export_root.editingFinished.connect(lambda: self.setting("export_root", self.root_dir()))
            row.addWidget(self.export_root, 1)
            browse = QtWidgets.QToolButton()
            browse.setText("…")
            browse.clicked.connect(self.browse_root)
            row.addWidget(browse)
            gf.addLayout(row)
            row = QtWidgets.QHBoxLayout()
            self.out_chk = {}
            for key, label in (("gpkg", "GeoPackage"), ("earf", "Final EARF"), ("mis", "MIS"), ("pcd", "PCD EARF")):
                chk = QtWidgets.QCheckBox(label)
                chk.setChecked(True)
                self.out_chk[key] = chk
                row.addWidget(chk)
            row.addStretch(1)
            gf.addLayout(row)
            row = QtWidgets.QHBoxLayout()
            self.export_btn = button("Export Deliverables", 32, "/mActionFileSave.svg")
            self.export_btn.setToolTip("Write the ticked deliverables of the chosen City/Mun (or of every matched\n"
                                       "City/Mun with 'All City/Mun') into its subfolder of the export root.")
            self.export_btn.clicked.connect(self.export_deliverables)
            summ = button("Output Summary…", 32)
            summ.setToolTip("Excel rollups and itemised validation flags, using the current filters.")
            summ.clicked.connect(self.export_summary)
            val = button("Validation Reports…", 32)
            val.setToolTip("Preliminary EARF and GeoPackage completeness & consistency workbooks of the City/Mun.")
            val.clicked.connect(self.export_validation)
            qa = button("QA Review", 32)
            qa.setToolTip("Check the exported deliverables of the City/Mun against the PSA output QA rules.")
            qa.clicked.connect(self.qa_review)
            add = button("Add Layer to Map", 32, "/mActionAddLayer.svg")
            add.clicked.connect(self.add_layer)
            row.addWidget(self.export_btn, 2)
            for w in (summ, val, qa, add):
                row.addWidget(w, 1)
            gf.addLayout(row)
            self.action_hint = self._hint("Deliverables are written only into an existing City/Municipality "
                                          "subfolder; existing files are overwritten after a prompt.")
            gf.addWidget(self.action_hint)
            rl.addWidget(self.action_group)

            rl.addWidget(QtWidgets.QLabel("Log"))
            self.log_view = QtWidgets.QPlainTextEdit()
            self.log_view.setReadOnly(True)
            self.log_view.setFixedHeight(130)
            rl.addWidget(self.log_view)

            outer.addWidget(scroll)
            outer.addWidget(right, 1)
            return tab

        def _build_help_tab(self):
            tab = QtWidgets.QWidget()
            lay = QtWidgets.QVBoxLayout(tab)
            lay.setContentsMargins(8, 8, 8, 8)
            self.help_text = QtWidgets.QTextBrowser()
            self.help_text.setOpenExternalLinks(True)
            lay.addWidget(self.help_text)
            return tab

        def _hint(self, text=""):
            lab = QtWidgets.QLabel(text)
            lab.setWordWrap(True)
            lab.setProperty("hintKind", "info")
            return lab

        def set_hint(self, label, text, kind="info"):
            label.setText(text)
            label.setProperty("hintKind", kind)
            colour = {"error": "#e57373" if self.is_dark else "#c62828",
                      "ok": "#81c784" if self.is_dark else "#2e7d32"}.get(kind, THEMES[self.is_dark]["hint"])
            label.setStyleSheet(f"color:{colour}; font-size:11px;")

        def apply_theme(self):
            t = THEMES[self.is_dark]
            self.title_label.setStyleSheet(f"font-size: 15px; font-weight: bold; color: {t['title']}; padding: 2px 0;")
            self.sub_label.setStyleSheet(f"color: {t['sub']}; font-size: 11px; margin-bottom: 4px;")
            self.sep_line.setStyleSheet(f"color: {t['line']};")
            self.tabs.setStyleSheet(t["tabs"])
            self.summary.setStyleSheet(f"font-size:13px; font-weight:600; color:{t['summary']};")
            self.log_view.setStyleSheet(t["log"])
            self.table.setStyleSheet(t["table"])
            self.layer_list.setStyleSheet(t["list"])
            self.legend.setStyleSheet(f"font-size:11px; color:{t['hint']}; padding:2px 0;")
            html = HELP_HTML
            if self.is_dark:
                for a, b in HELP_DARK_SWAPS:
                    html = html.replace(a, b)
            self.help_text.setStyleSheet(t["help"])
            self.help_text.setHtml(html)
            for lab in (self.pop_hint, self.earf_hint, self.gpkg_hint, self.match_hint, self.action_hint):
                self.set_hint(lab, lab.text(), lab.property("hintKind") or "info")

        def showEvent(self, event):
            super().showEvent(event)
            dark = self.palette().color(self.palette().Window).lightness() < 128
            if dark != self.is_dark:
                self.is_dark = dark
                self.apply_theme()

        def closeEvent(self, event):
            if self.worker is not None and self.worker.isRunning():
                self.worker.stop = True
                self.worker.wait(5000)
            self.db.drop_lookup()
            prj = QgsProject.instance()
            for sig in (prj.layersAdded, prj.layersRemoved):
                try:
                    sig.disconnect(self.fill_layers)
                except (TypeError, RuntimeError):
                    pass
            super().closeEvent(event)

        # ──────────────── helpers ────────────────
        def log(self, text):
            self.log_view.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {text}")

        def city(self):
            """(code, name) of the chosen City/Mun, or ('', '') for all."""
            code = self.citymun.currentData() or ""
            if not code:
                return "", ""
            name = self.citymun.currentText().split(" - ", 1)[-1]
            hier = self.db.get_citymun_hierarchy(code)
            if is_valid_mun_name(hier.get("city_mun")):
                name = hier["city_mun"]
            return code, name if is_valid_mun_name(name) else f"City/Mun {code}"

        def root_dir(self):
            return self.export_root.text().strip()

        @staticmethod
        def setting(key, value=None):
            """Read (value None) or save a remembered value (last folders, export root, options)."""
            from qgis.PyQt.QtCore import QSettings
            st = QSettings()
            k = f"GMD_COProcessing/earf_post_processing_v2/{key}"
            if value is None:
                return st.value(k, "")
            st.setValue(k, value)
            return value

        def remember_folder(self, kind, path):
            if path:
                self.setting(f"last_folder_{kind}", os.path.dirname(path) if os.path.isfile(path) else path)

        def target_folder(self, code, name):
            """The existing export subfolder of one City/Mun, or '' (with the reason logged)."""
            root = self.root_dir()
            if not root or not os.path.isdir(root):
                return ""
            folder, _ = self.db.resolve_final_export_subfolder(root, code)
            if folder and os.path.isdir(folder):
                return folder
            base = os.path.basename(os.path.normpath(root))
            if _match_hier_names(base, name) or code[:5] in base:
                return root  # the root itself is the City/Mun folder
            return ""

        def filter_args(self):
            return {"search": self.search.text().strip(),
                    "status": self.filters["Show"].currentData(),
                    "ea_lifecycle": self.filters["EA Type"].currentData()}

        def busy(self, on):
            self.match_btn.setEnabled(not on)
            self.action_group.setEnabled(not on)
            self.clear_btn.setEnabled(not on)
            self.stop_btn.setEnabled(on)
            if not on:
                self.progress.setValue(0)

        def start(self, title, job, finished):
            """Run job in a worker; finished(result) runs on success."""
            if self.worker is not None and self.worker.isRunning():
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "Another task is still running.")
                return
            self.log(f"{title}…")
            self.busy(True)
            t0 = time.time()
            self.worker = Worker(job)
            self.worker.line.connect(self.log)
            self.worker.pct.connect(lambda p: self.progress.setValue(max(0, min(100, int(p)))))

            def _done(result, err):
                self.busy(False)
                if err:
                    self.log(f"{title} failed: {err}")
                    QtWidgets.QMessageBox.critical(self, DIALOG_TITLE, f"{title} failed:\n{err}")
                    return
                if self.worker.stop:
                    self.log(f"{title} stopped.")
                    return
                self.log(f"{title} done in {time.time() - t0:.1f} s.")
                finished(result)

            self.worker.done.connect(_done)
            self.worker.start()

        def stop(self):
            if self.worker is not None and self.worker.isRunning():
                self.worker.stop = True
                self.log("Stopping…")

        def progress_cb(self, step, progress, cancelled):
            """A progress_callback(pct, msg) that reports and returns False to stop."""
            last = {"msg": ""}

            def cb(pct, msg=""):
                progress(pct)
                if msg and msg != last["msg"] and (pct >= 100 or int(pct) % 10 == 0):
                    step(msg)
                    last["msg"] = msg
                return not cancelled()
            return cb

        # ──────────────── sources ────────────────
        def refresh_sources(self):
            n = self.db.record_count()
            self.set_hint(self.pop_hint, f"Loaded: {n:,} record(s)" if n else "Not loaded yet.",
                          "ok" if n else "error")
            n = self.db.earf_record_count()
            self.set_hint(self.earf_hint, f"Loaded: {n:,} record(s)" if n else "Not loaded yet.",
                          "ok" if n else "error")
            n = self.db.gpkg_record_count()
            self.set_hint(self.gpkg_hint, f"Loaded: {n:,} feature(s)" if n else "Not loaded yet.",
                          "ok" if n else "error")

        def fill_layers(self, *_args):
            ticked = {self.layer_list.item(i).data(LAYER_ID_ROLE) for i in range(self.layer_list.count())
                      if self.layer_list.item(i).checkState() == Qt.Checked}
            layers = [lyr for lyr in QgsProject.instance().mapLayers().values()
                      if isinstance(lyr, QgsVectorLayer) and lyr.geometryType() == QgsWkbTypes.PolygonGeometry]
            layers.sort(key=lambda lyr: lyr.name().lower())
            self.layer_list.blockSignals(True)
            self.layer_list.clear()
            for lyr in layers:
                try:
                    ok, why = ea_layer_check(lyr)
                except Exception as err:  # noqa: BLE001
                    ok, why = False, str(err)
                item = QtWidgets.QListWidgetItem(lyr.name())
                item.setData(LAYER_ID_ROLE, lyr.id())
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable if ok else Qt.NoItemFlags)
                item.setCheckState(Qt.Checked if ok and lyr.id() in ticked else Qt.Unchecked)
                if not ok:
                    item.setForeground(QBrush(QColor("#9e9e9e")))
                    item.setToolTip("Not an EA layer: " + why)
                self.layer_list.addItem(item)
            self.layer_list.blockSignals(False)

        def tick_layers(self, on):
            for i in range(self.layer_list.count()):
                item = self.layer_list.item(i)
                if item.flags() & Qt.ItemIsEnabled:
                    item.setCheckState(Qt.Checked if on else Qt.Unchecked)

        def _keep(self, kind, rows, what, sources=()):
            """Put loaded rows into the in-memory source (replacing it or adding to it).

            sources: the EA files / layers the GeoPackage rows came from (geometry for the deliverable).
            """
            replace = self.replace_chk.isChecked()
            if not replace:
                rows = getattr(self.db, kind) + rows
            setattr(self.db, kind, rows)
            if kind == "gpkg":
                merged = [] if replace else list(self.db.geom_sources)
                keys = [source_key(s) for s in merged]
                for s in sources:
                    if not any(same_source(source_key(s), k) for k in keys):
                        keys.append(source_key(s))
                        merged.append(s)
                self.db.geom_sources = merged
                self.log(f"EA geometry sources: {len(merged)} (only these are written to <pppmm>_ea2026.gpkg).")
            self.log(f"{what}: {len(rows):,} record(s) loaded.")
            self.refresh_sources()
            if self.auto_match_chk.isChecked() and (self.db.earf or self.db.gpkg):
                self._match_when_free()
            elif self.db.matched:
                self.log("Sources changed: click Match Sources again to update the list.")

        def _match_when_free(self):
            """Run Match Sources as soon as the loading worker has ended."""
            if self.worker is not None and self.worker.isRunning():
                QTimer.singleShot(50, self._match_when_free)
            else:
                self.run_match()

        def _read_job(self, kind, files):
            """Worker job reading POPCEN / EARF Excel files or GeoPackage files into rows."""
            taken = set() if self.replace_chk.isChecked() else {r["map_uuid"] for r in self.db.gpkg}
            loaded = [] if self.replace_chk.isChecked() else [source_key(s) for s in self.db.geom_sources]

            def job(step, prog, stop):
                rows = []
                self._loaded_files = []
                for i, path in enumerate(files):
                    if stop():
                        return None
                    prog(int(100 * i / len(files)))
                    if kind == "gpkg":
                        k = source_key(path)
                        if any(same_source(k, o) for o in loaded):
                            # the same EA file twice would double its EAs in every deliverable
                            step(f"  {os.path.basename(path)}: already loaded, skipped")
                            continue
                        loaded.append(k)
                    try:
                        if kind == "popcen":
                            got = read_popcen_file(path)
                        elif kind == "earf":
                            got = read_earf_file(path)
                        else:
                            frame, skipped = read_ea_frame(path)
                            got = gpkg_rows_from_frame(frame, taken)
                            if skipped:
                                step(f"  {os.path.basename(path)}: {skipped:,} polygon(s) without a usable "
                                     f"geocode skipped")
                    except Exception as err:  # noqa: BLE001 - one bad file must not stop the rest
                        step(f"  Skipped {os.path.basename(path)}: {err}")
                        continue
                    step(f"  {os.path.basename(path)}: {len(got):,} row(s)")
                    rows += got
                    if got:
                        self._loaded_files.append(os.path.normpath(path))
                prog(100)
                return rows
            return job

        def _load(self, kind, files, title):
            if not files:
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "No matching files found.")
                return
            self.start(title, self._read_job(kind, files),
                       lambda rows: None if rows is None else self._keep(
                           kind, rows, title, list(getattr(self, "_loaded_files", []))))

        def import_files(self, kind):
            spec = {"popcen": ("Load 2024 POPCEN files", "Excel / CSV (*.xlsx *.xls *.csv)"),
                    "earf": ("Load Preliminary EARF files", "Excel (*.xlsx *.xls)"),
                    "gpkg": ("Load EA GeoPackages", "GeoPackage (*.gpkg *.sqlite)")}[kind]
            files, _ = QtWidgets.QFileDialog.getOpenFileNames(self, spec[0], self.setting(f"last_folder_{kind}"),
                                                              spec[1])
            if files:
                self.remember_folder(kind, files[0])
                self._load(kind, [f for f in files if not os.path.basename(f).startswith("~$")], spec[0])

        def import_folder(self, kind):
            title = {"popcen": "Load 2024 POPCEN folder", "earf": "Load Preliminary EARF folder",
                     "gpkg": "Load EA GeoPackage folder"}[kind]
            folder = QtWidgets.QFileDialog.getExistingDirectory(self, title, self.setting(f"last_folder_{kind}"))
            if not folder:
                return
            self.remember_folder(kind, folder)
            finder = {"popcen": find_popcen_files_in_folder, "earf": find_earf_files_in_folder,
                      "gpkg": find_gpkg_files_in_folder}[kind]
            self._load(kind, finder(folder, recursive=True), title)

        def import_layers(self):
            ids = [self.layer_list.item(i).data(LAYER_ID_ROLE) for i in range(self.layer_list.count())
                   if self.layer_list.item(i).checkState() == Qt.Checked]
            if not ids:
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "Tick at least one EA layer first.")
                return
            # Project layers are read on the GUI thread.
            QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
            rows, sources = [], []
            try:
                taken = set() if self.replace_chk.isChecked() else {r["map_uuid"] for r in self.db.gpkg}
                loaded = [] if self.replace_chk.isChecked() else [source_key(s) for s in self.db.geom_sources]
                for lid in ids:
                    lyr = QgsProject.instance().mapLayer(lid)
                    if lyr is None:
                        continue
                    src = layer_geometry_source(lyr)
                    if any(same_source(source_key(src), o) for o in loaded):
                        # the same EA file / table twice would double its EAs in every deliverable
                        self.log(f"  {lyr.name()}: same data as a layer already loaded, skipped")
                        continue
                    loaded.append(source_key(src))
                    frame, skipped = read_ea_frame(lyr)
                    got = gpkg_rows_from_frame(frame, taken)
                    if skipped:
                        self.log(f"  {lyr.name()}: {skipped:,} polygon(s) without a usable geocode skipped")
                    if not got:
                        self.log(f"  {lyr.name()}: no EA records")
                        continue
                    if isinstance(src, str):
                        # The GeoPackage writer keeps a source file only if a loaded row names it.
                        fname = os.path.basename(src.split("|")[0])
                        for r in got:
                            r["source_file"] = fname
                    rows += got
                    sources.append(src)
                    self.log(f"  {lyr.name()}: {len(got):,} row(s)")
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
            if not rows:
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, "The ticked layers gave no EA records.")
                return
            self._keep("gpkg", rows, f"{len(sources)} EA layer(s)", sources)

        # ──────────────── match ────────────────
        def run_match(self):
            def finished(n):
                if n is None:
                    return
                self.log(f"Matched {n:,} row(s).")
                self.refresh_citymuns()
                self.page = 0
                self.reload()
            self.start("Match Sources", lambda step, prog, stop: match_sources(self.db, step, prog, stop), finished)

        def clear_all(self):
            if self.db.matched_record_count() and QtWidgets.QMessageBox.question(
                    self, DIALOG_TITLE, "Empty the matched list? The loaded sources are kept.") \
                    != QtWidgets.QMessageBox.Yes:
                return
            self.db.clear_matched_records()
            self.log_view.clear()
            self.refresh_citymuns()
            self.reload()

        # ──────────────── list ────────────────
        def refresh_citymuns(self):
            current = self.citymun.currentData()
            self.citymun.blockSignals(True)
            self.citymun.clear()
            items = self.db.get_processed_citymuns() if self.db.is_matched_populated() else []
            self.citymun.addItem(f"All City/Mun ({len(items)})", "")
            for cm in items:
                self.citymun.addItem(cm["display"], cm["code"])
                if cm["code"] == current:
                    self.citymun.setCurrentIndex(self.citymun.count() - 1)
            self.citymun.blockSignals(False)

        def on_page_size(self):
            self.page_size = self.size_cb.currentData()
            self.page = 0
            self.reload(keep_page=True)

        def turn(self, step):
            self.page = max(0, self.page + step)
            self.reload(keep_page=True)

        def reload(self, *_args, keep_page=False):
            if not keep_page:
                self.page = 0
            code = self.citymun.currentData() or None
            rows, self.total = self.db.query_matched_records(
                flag_filter=self.filters["Flags"].currentData(), city_mun=code,
                limit=self.page_size, offset=self.page * self.page_size, **self.filter_args())
            pages = max(1, -(-self.total // self.page_size))
            self.page = min(self.page, pages - 1)
            self.page_label.setText(f"Page {self.page + 1 if self.total else 0} of {pages}")
            self.prev_btn.setEnabled(self.page > 0)
            self.next_btn.setEnabled(self.page < pages - 1)
            self.fill_table(rows)
            self.update_summary(code)

        def update_summary(self, code):
            if not self.db.is_matched_populated():
                self.summary.setText(NO_RESULTS)
                return
            k = self.db.get_matched_kpis(city_mun=code)
            self.summary.setText(
                f"{k['total_geocodes']:,} geocodes · {k['matched_all']:,} in all 3 sources · "
                f"{k['popcen_gpkg'] + k['popcen_earf'] + k['gpkg_earf']:,} missing in one · "
                f"{k['single_source']:,} in one source only · {k['reset_eas']:,} reset / delineated · "
                f"{k['hh_diffs']:,} HH differences  —  {self.total:,} listed")

        def fill_table(self, rows):
            self.table.setSortingEnabled(False)
            self.table.setRowCount(len(rows))
            dark = QBrush(QColor("#212121"))
            for i, r in enumerate(rows):
                status = r.get("match_status") or ""
                ea_type = str(r.get("ea_type") or "").upper()
                ea_type = "DELINEATED" if "DELIN" in ea_type or "SPLIT" in ea_type else \
                    "MERGED" if "MERG" in ea_type else "RETAINED"
                in_pop = bool(r.get("geographic_name") or str(r.get("in_popcen")) == "1")
                values = [
                    STATUS_TEXT.get(status, status), r.get("geocode"), r.get("geographic_name") if in_pop else "",
                    r.get("areaname"), r.get("ean") if in_pop else "",
                    r.get("new_enumeration_area_code") or r.get("new_ean"), r.get("recoded_ean"), ea_type,
                    "2024" if ea_type == "RETAINED" else "2026",
                    r.get("no_of_households") or r.get("popcen_households") if in_pop else "",
                    r.get("household_count") or r.get("earf_household_count"),
                    r.get("building_count") or r.get("earf_building_count"), r.get("household_diff"),
                    r.get("validation_flags"), r.get("earf_remarks") or r.get("remarks"),
                ]
                for c, v in enumerate(values):
                    text = str(v if v is not None else "")
                    if c not in (0, 2, 3, 13, 14) and text.endswith(".0"):
                        text = text[:-2]
                    if text.lower() in ("nan", "none", "null"):
                        text = ""
                    item = QtWidgets.QTableWidgetItem(text)
                    if c == 0:
                        item.setBackground(QColor(STATUS_COLOURS.get(status, "#eceff1")))
                        item.setForeground(dark)
                        item.setToolTip(status)
                    elif c == 7:
                        item.setForeground(QColor(EA_TYPE_COLOURS[ea_type]))
                    elif c == 13 and text:
                        item.setForeground(QColor("#c62828"))
                        item.setToolTip(str(r.get("flag_notes") or text))
                    elif c == 5 and text and text != str(values[4] or ""):
                        f = item.font()
                        f.setBold(True)
                        item.setFont(f)
                    self.table.setItem(i, c, item)
            self.table.setSortingEnabled(True)
            if rows:
                self.table.resizeColumnsToContents()

        # ──────────────── exports ────────────────
        def browse_root(self):
            folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Export root folder", self.root_dir())
            if folder:
                self.export_root.setText(folder)
                self.setting("export_root", folder)

        def city_targets(self, what):
            """[(code, name, folder)] for the chosen City/Mun or for every matched one; None if cancelled."""
            if not self.db.is_matched_populated():
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, "Match the sources first.")
                return None
            if not os.path.isdir(self.root_dir()):
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, "Choose an existing Export root folder first.")
                return None
            code, name = self.city()
            if code:
                cities = [(code, name)]
            else:
                cities = []
                for cm in self.db.get_processed_citymuns():
                    hier = self.db.get_citymun_hierarchy(cm["code"])
                    n = hier.get("city_mun") or cm.get("name")
                    cities.append((cm["code"], n if is_valid_mun_name(n) else f"City/Mun {cm['code']}"))
                if QtWidgets.QMessageBox.question(
                        self, DIALOG_TITLE, f"No City/Mun chosen: {what} for all {len(cities)} matched "
                        f"City/Municipalities into their subfolders of\n{self.root_dir()}?") != QtWidgets.QMessageBox.Yes:
                    return None
            found, missing = [], []
            for c, n in cities:
                folder = self.target_folder(c, n)
                (found if folder else missing).append((c, n, folder))
            if missing:
                names = "\n".join(f"• {n} ({c})" for c, n, _ in missing[:8])
                more = f"\n… and {len(missing) - 8} more" if len(missing) > 8 else ""
                if QtWidgets.QMessageBox.question(
                        self, DIALOG_TITLE, f"No subfolder found under\n{self.root_dir()}\nfor:\n{names}{more}\n\n"
                        f"Create them as <pppmm>_<citymun> folders in the export root?") == QtWidgets.QMessageBox.Yes:
                    for c, n, _ in missing:
                        folder = os.path.join(self.root_dir(), f"{c[:5]}_{clean_name(n)}")
                        try:
                            os.makedirs(folder, exist_ok=True)
                        except OSError as err:
                            self.log(f"Could not create {folder}: {err}")
                            continue
                        self.log(f"Created {folder}")
                        found.append((c, n, folder))
                    return found or None
                if not found:
                    QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, f"No subfolder found under\n{self.root_dir()}\nfor:\n"
                                                  f"{names}{more}")
                    return None
                if QtWidgets.QMessageBox.question(
                        self, DIALOG_TITLE, f"No subfolder found for:\n{names}{more}\n\nContinue with the other "
                        f"{len(found)}?") != QtWidgets.QMessageBox.Yes:
                    return None
            return found

        def export_deliverables(self):
            picked = [k for k, chk in self.out_chk.items() if chk.isChecked()]
            if not picked:
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, "Tick at least one deliverable.")
                return
            targets = self.city_targets("export the deliverables")
            if not targets:
                return
            if len(targets) == 1:
                c, n, folder = targets[0]
                names = deliverable_names(c, n)
                existing = [names[k] for k in picked if os.path.exists(os.path.join(folder, names[k]))]
                if existing and QtWidgets.QMessageBox.question(
                        self, DIALOG_TITLE, f"Overwrite in {folder}?\n" + "\n".join(f"• {f}" for f in existing)) \
                        != QtWidgets.QMessageBox.Yes:
                    return
            # Geometry: ONLY the EA sources loaded in the EA GeoPackages box (not every polygon layer in QGIS:
            # the writer exports every polygon of its sources, so barangay / MBI / earlier-output layers would
            # be added as extra features).
            geom_sources = list(self.db.geom_sources)
            if "gpkg" in picked and not geom_sources:
                QtWidgets.QMessageBox.warning(
                    self, DIALOG_TITLE, "No EA GeoPackage is loaded, so <pppmm>_ea2026.gpkg would have no "
                    "polygons.\nLoad the EA layers / GeoPackages in the EA GeoPackages box first.")
                return
            # A GeoPackage open in QGIS cannot be overwritten on Windows (and must not be read as a source).
            open_files = {os.path.normcase(os.path.abspath(lyr.source().split("|")[0]))
                          for lyr in QgsProject.instance().mapLayers().values() if isinstance(lyr, QgsVectorLayer)}
            if "gpkg" in picked:
                busy = [os.path.join(f, deliverable_names(c, n)["gpkg"]) for c, n, f in targets
                        if os.path.normcase(os.path.abspath(os.path.join(f, deliverable_names(c, n)["gpkg"])))
                        in open_files]
                if busy:
                    QtWidgets.QMessageBox.warning(
                        self, DIALOG_TITLE, "Remove these GeoPackages from the QGIS project first; they are "
                        "about to be overwritten:\n" + "\n".join(f"• {p}" for p in busy))
                    return
            args = self.filter_args()
            db = self.db

            def job(step, prog, stop):
                with db.lookups():
                    return write(step, prog, stop)

            def write(step, prog, stop):
                done, problems, summary = [], [], []
                polys, no_geocode = {}, 0
                if "gpkg" in picked:
                    # every EA polygon is read ONCE here and grouped by City/Mun (the outputs are never sources)
                    outs = {os.path.normcase(os.path.abspath(os.path.join(f, deliverable_names(c, n)["gpkg"])))
                            for c, n, f in targets}
                    sources = [s for s in geom_sources if not (isinstance(s, str) and source_key(s)[0] in outs)]
                    step(f"Reading the EA polygons of {len(targets)} City/Municipality(ies)…")
                    polys, no_geocode = city_polygons(sources, [c for c, _, _ in targets], step)
                    if no_geocode:
                        step(f"  {no_geocode:,} polygon(s) without a usable geocode skipped.")
                for i, (c, n, folder) in enumerate(targets):
                    if stop():
                        break
                    names = deliverable_names(c, n)
                    path = {k: os.path.join(folder, names[k]) for k in ("gpkg", "earf", "mis", "pcd")}
                    step(f"[{i + 1}/{len(targets)}] {n} ({c})")

                    def cb(pct, msg="", i=i):
                        prog(int(100 * (i + pct / 100 * 0.4) / len(targets)))
                        return not stop()

                    def drop_output():
                        for sfx in ("", "-wal", "-shm"):
                            try:
                                os.remove(path["gpkg"] + sfx)
                            except OSError:
                                pass
                    try:
                        if "gpkg" in picked:
                            # exactly the EA polygons of this City/Mun, found from each polygon's own codes
                            clean, st = polys[c]
                            step(f"  {n}: {st['kept']:,} EA polygon(s) of {c} found"
                                 + (f", {st['duplicates']:,} exact duplicate(s) left out" if st["duplicates"] else ""))
                            if not st["kept"]:
                                why = (f"no EA polygons of {c} in the loaded EA GeoPackages (looked in geocode, "
                                       f"ea_geocode, bgy_geocode + ean and the province / city-mun / barangay "
                                       f"codes; {no_geocode:,} polygon(s) had no usable geocode)")
                                step(f"  {n}: NOT exported: {why}.")
                                problems.append(f"{n} ({c}): {why}")
                                continue
                            cnt, geom = db.export_matched_to_gpkg(
                                out_gpkg_path=path["gpkg"], city_mun=c, geometry_sources=[clean],
                                layer_name=names["layer"], progress_callback=cb, **args)
                            written_n = gpkg_feature_count(path["gpkg"])
                            if 0 <= written_n < st["kept"]:
                                step(f"  {n}: WARNING: {written_n:,} feature(s) written, {st['kept']:,} EA polygon(s) "
                                     f"of {c} loaded. Check the codes of the missing EAs.")
                            if written_n > st["kept"] or written_n <= 0:
                                # never deliver extra EAs (or an empty / unreadable GeoPackage)
                                drop_output()
                                why = (f"{written_n:,} feature(s) written but {st['kept']:,} EA polygon(s) of {c} "
                                       f"loaded; GeoPackage removed")
                                step(f"  {n}: NOT exported: {why}.")
                                problems.append(f"{n} ({c}): {why}")
                                continue
                        else:
                            cnt, geom = db.query_matched_records(city_mun=c, limit=1, offset=0, **args)[1], 0
                            if not cnt:
                                step(f"  {n}: NOT exported: no matched records with the current filters.")
                                problems.append(f"{n} ({c}): no matched records with the current filters")
                                continue
                        gp = path["gpkg"] if "gpkg" in picked and os.path.exists(path["gpkg"]) else None
                        if "earf" in picked:
                            prog(int(100 * (i + 0.5) / len(targets)))
                            db.export_filtered_matched_to_csv(out_csv=path["earf"], city_mun=c, out_gpkg_path=gp,
                                                              **args)
                        if "mis" in picked:
                            prog(int(100 * (i + 0.7) / len(targets)))
                            db.export_filtered_matched_to_mis_excel(out_excel=path["mis"], city_mun=c,
                                                                    out_gpkg_path=gp, **args)
                        if "pcd" in picked:
                            prog(int(100 * (i + 0.85) / len(targets)))
                            db.export_filtered_matched_to_pcd_excel(out_excel=path["pcd"], city_mun=c,
                                                                    out_gpkg_path=gp, **args)
                    except Exception as err:  # noqa: BLE001 - one City/Mun failing must not stop the others
                        step(f"  {n}: FAILED: {err}")
                        problems.append(f"{n} ({c}): {err}")
                        continue
                    written = [names[k] for k in picked if os.path.exists(path[k])]
                    step(f"  {n}: {cnt:,} record(s), {geom:,} with geometry → {folder}: {', '.join(written)}")
                    done.append((c, n, folder, gp))
                    st = polys.get(c, (None, {}))[1]
                    summary.append(f"  {c}  {n}: {cnt:,} EA(s)"
                                   + (f", {st.get('duplicates', 0):,} duplicate(s) left out" if st.get("duplicates") else "")
                                   + f", {len(written)} file(s)")
                prog(100)
                step("Summary:")
                for line in summary:
                    step(line)
                for p_ in problems:
                    step(f"  NOT exported: {p_}")
                if no_geocode:
                    step(f"  {no_geocode:,} polygon(s) without a usable geocode were skipped.")
                return done, problems

            def finished(result):
                done, problems = result
                self.log(f"Deliverables written for {len(done)} City/Municipality(ies).")
                if problems:
                    QtWidgets.QMessageBox.warning(
                        self, DIALOG_TITLE, f"Not exported ({len(problems)}):\n"
                        + "\n".join(f"• {p}" for p in problems[:10])
                        + ("\n…" if len(problems) > 10 else "") + "\n\nDetails are in the Log.")
                if len(done) == 1 and done[0][3] and QtWidgets.QMessageBox.question(
                        self, DIALOG_TITLE, f"Exported to\n{done[0][2]}\n\nAdd the GeoPackage to the map?") \
                        == QtWidgets.QMessageBox.Yes:
                    self._add_gpkg(done[0][3], done[0][0], done[0][1])
            self.start("Export Deliverables", job, finished)

        def export_summary(self):
            code, name = self.city()
            flag = self.filters["Flags"].currentData()
            args = self.filter_args()
            if code:
                folder = self.target_folder(code, name) or self.root_dir()
                path, _ = QtWidgets.QFileDialog.getSaveFileName(
                    self, "Output Summary", os.path.join(folder, deliverable_names(code, name)["summary"]),
                    "Excel Workbook (*.xlsx)")
                if not path:
                    return
                if not path.lower().endswith(".xlsx"):
                    path += ".xlsx"
                targets = [(code, name, path)]
            else:
                found = self.city_targets("export the Output Summary")
                if not found:
                    return
                targets = [(c, n, os.path.join(f, deliverable_names(c, n)["summary"])) for c, n, f in found]
            db = self.db

            def job(step, prog, stop):
                with db.lookups():
                    for i, (c, n, path) in enumerate(targets):
                        if stop():
                            break
                        res = db.export_output_summary_to_excel(
                            out_excel=path, flag_filter=flag, city_mun=c, metadata={"municipality": n}, **args) or {}
                        step(f"{n}: {res.get('total_rows', 0):,} row(s), {res.get('total_flagged', 0):,} flag(s) "
                             f"→ {path}")
                        prog(int(100 * (i + 1) / len(targets)))
                return len(targets)
            self.start("Output Summary", job, lambda n: None)

        def export_validation(self):
            code, name = self.city()
            if not code:
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "Choose a City/Mun first.")
                return
            folder = QtWidgets.QFileDialog.getExistingDirectory(
                self, "Folder for the validation reports", self.target_folder(code, name) or self.root_dir())
            if not folder:
                return
            pppmm, cm = code[:5], clean_name(name, "citymun")
            earf_path = os.path.join(folder, f"{pppmm}_{cm}_prelim_earf_validation.xlsx")
            gpkg_path = os.path.join(folder, f"{pppmm}_{cm}_gpkg_validation.xlsx")
            db = self.db

            def job(step, prog, stop):
                out = []
                if db.is_earf_populated():
                    db.export_prelim_earf_validation_excel(earf_path, city_mun_code=code,
                                                           progress_callback=self.progress_cb(step, prog, stop))
                    out.append(earf_path)
                if db.is_gpkg_populated() and not stop():
                    db.export_gpkg_validation_excel(gpkg_path, city_mun_code=code,
                                                    progress_callback=self.progress_cb(step, prog, stop))
                    out.append(gpkg_path)
                return out
            self.start("Validation Reports", job, lambda out: [self.log(f"  → {p}") for p in out])

        def qa_review(self):
            try:
                from _coprocessing.ui.qa_dialog import DeliverablesReviewDialog
            except Exception as err:  # noqa: BLE001
                QtWidgets.QMessageBox.critical(self, DIALOG_TITLE, f"QA Review is not available: {err}")
                return
            code, name = self.city()
            if not code:
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "Choose a City/Mun first.")
                return
            folder = self.target_folder(code, name)
            if not folder:
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, f"No export subfolder found for {name}.")
                return

            def reexport(c):
                idx = self.citymun.findData(c)
                if idx >= 0:
                    self.citymun.setCurrentIndex(idx)
                self.export_deliverables()
                return True
            DeliverablesReviewDialog(parent=self, city_mun_code=code, target_dir=folder, parent_db=self.db,
                                     on_reexport_callback=reexport).exec_()

        def _add_gpkg(self, path, code, name):
            lyr = QgsVectorLayer(path, f"{code[:5]}_ea2026 - {clean_name(name)}", "ogr")
            if lyr.isValid():
                QgsProject.instance().addMapLayer(lyr)
                self.log(f"Added to the map: {path}")
            else:
                self.log(f"Could not open {path}")

        def add_layer(self):
            code, name = self.city()
            if not code:
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "Choose a City/Mun first.")
                return
            folder = self.target_folder(code, name)
            path = os.path.join(folder, deliverable_names(code, name)["gpkg"]) if folder else ""
            if not path or not os.path.exists(path):
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, f"No exported {code[:5]}_ea2026.gpkg found for "
                                              f"{name}. Export the deliverables first.")
                return
            self._add_gpkg(path, code, name)

    return Dialog


# ================= ENTRY POINT =================
def show_dialog():
    """Open the EARF Post-Processing (v2) window (non-modal, so the map stays usable)."""
    from qgis.PyQt.QtWidgets import QApplication, QDialog

    try:
        while QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()
    except Exception:  # noqa: BLE001
        pass
    qgis_iface = globals().get("iface")
    if qgis_iface is None:
        try:
            from qgis.utils import iface as qgis_iface
        except ImportError:
            qgis_iface = None
    main = qgis_iface.mainWindow() if qgis_iface is not None else None
    if main is not None:
        for old in main.findChildren(QDialog, DIALOG_NAME):
            old.close()
    dialog = make_dialog_class()(qgis_iface, main)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


if "qgis" in sys.modules and not os.environ.get("EARF_POST_PROCESSING_NO_DIALOG"):
    _DIALOG = show_dialog()
elif "qgis" not in sys.modules:
    print("Run this script inside QGIS: GMD CO Processing > EA Tools > EARF Post-Processing (v2).")
