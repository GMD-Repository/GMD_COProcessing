# -*- coding: utf-8 -*-
"""The Help tab text (colours and the window stylesheet are in style.py)."""

# Inline colours below are the light theme; style.themed_help swaps them for the active theme.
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
    <li>A geocode with several EARF / GeoPackage rows (a delineated EA) gives one row per GeoPackage piece, paired
        by new EA code, then in file order. A daughter piece (e.g. 005002) is a new EA, so it reads
        <i>Missing in POPCEN</i>.</li>
    <li><b>HH Count</b> / <b>Bldg Count</b> come from the GeoPackage first, then the EARF. <b>HH Diff</b> is the
        HH Count minus the POPCEN household count; for a delineated EA, the sum of its pieces, on the first piece.</li>
    <li><b>New EAN</b> (the Final EARF's Prelim EA Code) is the PSO's new EA code: the GeoPackage piece's
        <i>new_ean</i>, else the EARF, else the polygon geocode's EA. The GeoPackage <i>code</i> (1004 EA, 1003 barangay) is a
        feature class, never an EA code.</li>
    <li><b>FLAG-06</b> marks a row where the EARF and the GeoPackage disagree on the new EA code or the 2026
        counts; the GeoPackage values are used. Split pieces are not FLAG-05 duplicates.</li>
    <li>The Final EARF's 2024 columns hold 2024 values only: POPCEN households, else the EARF's 2024 estimate.
        A split piece the EARF leaves blank stays blank. In the Final EARF the EA name column sits under
        2024 EARF and names the 2024 EA (a split piece 005000 from EA 001000 reads EA 001000). In the PCD it
        sits under 2026 Preliminary EA and names the Final EA Code (EA 005000), and the PCD lists each
        barangay's EAs by Final EA Code. In both,
        <b>Number of EAs</b> counts each 2024 EA once: a split piece after the first is blank.</li>
    <li><b>EA Type</b> is RETAINED, DELINEATED or MERGED. <b>Source Year</b> is the PSO's (EARF, else the
        GeoPackage <i>sy</i>); when blank, 2024 for RETAINED, else 2026. <b>Recoded EAN</b> is computed per
        barangay; new pieces of a delineated EA are numbered after the last EA, in the order of the 2024 EA
        they came from (Atok: 005002 from EA 002000 → 004000, 004003 from EA 003000 → 005000).</li>
    <li>In the Final EARF and the PCD each daughter sits right under the EA it came from, and the Final EARF
        Remarks name the link: <i>Delineated from EA 002000 into 002000, 004000</i> on the mother,
        <i>Delineated from EA 002000 (Prelim 005002)</i> on the daughter. The Reconciliation Log repeats the
        same remark; its 2024 POPCEN Remarks column shows only the POPCEN file's own remark.</li>
  </ul>

  {_H3}Buttons</h3>
  {_help_table([
    ("Match Sources", "Rebuilds the matched list from the three loaded sources (replaces the previous match)."),
    ("Export Deliverables", "Writes the ticked files into the City/Municipality subfolder of the export root: "
     "<code>&lt;pppmm&gt;_ea2026.gpkg</code>, <code>&lt;pppmm&gt;_final_earf_&lt;citymun&gt;.xlsx</code>, "
     "<code>&lt;pppmm&gt;_MIS_&lt;citymun&gt;.xlsx</code>, <code>&lt;pppmm&gt;_earf2026_PCD.xlsx</code>. "
     "If a City/Mun has no subfolder, you are offered to create <code>&lt;pppmm&gt;_&lt;citymun&gt;</code> in "
     "the export root. The EA polygons are read once for all City/Muns; a summary is written to the Log. "
     "Anything to check is listed in <code>&lt;pppmm&gt;_export_issues.csv</code> (see Troubleshooting)."),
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
    <li><b>&lt;pppmm&gt;_export_issues.csv:</b> written next to the deliverables when the GeoPackage export finds
        something to fix (removed again when a later export finds nothing). <code>DUPLICATE_EA_GEOCODE</code>: two
        EAs have the same final code; both are written, fix the codes in the EARF or the EA layer.
        <code>NO_REGION_CODE</code>: no region_code in the EA layer, its geocode or the loaded POPCEN; load the
        province's POPCEN. <code>GEOMETRY_REPAIRED</code>: an invalid polygon was repaired (area change shown).
        <code>INVALID_GEOMETRY_NOT_REPAIRED</code>: the repair would change the area by more than 1 %, so the
        original was written; fix it in the EA layer. <code>OTHER_CITY_MUN</code>: the polygon's barangay code is
        in another City/Mun, so it was not written here.</li>
  </ul>
</div>
"""
