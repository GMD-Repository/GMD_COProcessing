# EARF Post-Processing (v2)

**Script:** [`gmd_processing_tools/earf_post_processing_v2.py`](../../gmd_processing_tools/earf_post_processing_v2.py)
(readers and deliverable writers reused from [`gmd_processing_tools/_coprocessing/`](../../gmd_processing_tools/_coprocessing/))
**Menu:** GMD CO Processing › EA Tools › EARF Post-Processing (v2)

Matches 2024 POPCEN, Preliminary EARF and EA GeoPackages on **geocode** and exports the final deliverables.
It uses the same matching rules and deliverable writers as [EARF Post-Processing](earf_post_processing.md), in the
house window layout: sources and **Match Sources** on the left; the matched list, **Checks and Exports** and the Log
on the right.

**No database.** The sources are read straight from the Excel files and EA layers and kept in memory while the
window is open. Closing the window clears them. Nothing is written to the POPCEN / EARF / GeoPackage databases
in `_coprocessing/secured/`, and nothing is read from them.

---

## Quick start

1. **2024 POPCEN**: click **Load Files…** (Excel / CSV) or **Load Folder…**.
2. **Preliminary EARF**: load the EARF Excel files or their folder.
3. **EA GeoPackages**: tick the EA layers loaded in QGIS (**Select All** / **Clear**) and click
   **Load Ticked Layers**, or load GeoPackage files / a folder. A layer is greyed out only when it has no EA
   number field or no geocode can be worked out from its fields. A layer or file that is already loaded is skipped.
4. Click **Match Sources** (with **Match after loading** ticked, the default, it runs by itself after each load).
5. Pick a **City/Mun** and review the list (search box, **Show**, **EA Type**, **Flags**, page buttons).
6. Set the **Export root**, tick **GeoPackage**, **Final EARF**, **MIS** and/or **PCD EARF**, and click
   **Export Deliverables**. With *All City/Mun*, every matched City/Municipality is exported into its own subfolder.

**Replace what is loaded** (on by default) replaces a source when you load it again; turn it off to add to it.
After loading more data, click **Match Sources** again (automatic with **Match after loading**). Loading, matching and
exports run in the background; **Stop** cancels them. The last folders used and the export root are remembered
between sessions.

## How it works

```mermaid
flowchart LR
    P[POPCEN Excel] --> MEM[Loaded rows<br/>in memory]
    E[Preliminary EARF<br/>Excel] --> MEM
    G[EA layers /<br/>GeoPackages] --> MEM
    MEM --> M[Match Sources<br/>outer join on geocode]
    M --> L[Matched list<br/>status per row]
    L --> X[Deliverables · Output Summary ·<br/>Validation Reports · QA Review]
```

1. **Load.** Each source is read into memory, with the same column mapping as the original's imports. A missing
   or repeated GeoPackage `map_uuid` gets a new one. EA layers need no fixed set of columns; polygons whose geocode
   cannot be worked out are skipped and counted in the Log.
2. **Key.** Every row gets the 14-digit geocode (province + city/mun + barangay + EA number). For an EA polygon it
   is worked out from the first of these that the layer has: `geocode` / `ea_geocode` / `psgc_ea`, then
   `bgy_geocode` + `ean`, then the province, city/mun and barangay codes + `ean`. A 16-digit code with the region
   in front loses the 2 region digits. The City/Mun is the first 5 digits, never the file name. Codes the layer
   lacks (for example no `city_mun` column) are filled in from the geocode. A split EA keeps its base EA geocode.
3. **POPCEN scope.** POPCEN is read only for the City/Municipalities found in the EARF or GeoPackage data. An EA
   that is missing in POPCEN takes its codes and names from its POPCEN barangay row.
4. **Join.** All geocodes from the three sources are outer-joined. A geocode with several EARF / GeoPackage rows
   (a delineated EA) gives one row per GeoPackage piece, paired by new EA code, then in file order, so an EARF
   that was not made from the GeoPackage adds no extra rows. A daughter piece (e.g. 005002) is a new EA, so it
   reads *Missing in POPCEN*.
5. **Values.** HH Count and Bldg Count come from the GeoPackage first, then the EARF. HH Diff is the HH Count
   minus the POPCEN count; for a delineated EA, the sum of its pieces minus the POPCEN count, on the first piece. EA Type is RETAINED, DELINEATED or MERGED. Source Year is the PSO's own value (EARF,
   else the GeoPackage `sy`); when it is blank, 2024 for RETAINED and 2026 otherwise. Recoded EAN is computed per
   barangay: new pieces of a delineated EA are numbered after the last EA, in the order of the 2024 EA they came
   from (Atok, Cattubo: 005002 from EA 002000 → 004000, 004003 from EA 003000 → 005000).
   - In the Final EARF and the PCD each daughter sits right under the EA it came from, and the Final EARF
     Remarks name the link: "Delineated from EA 002000 into 002000, 004000" on the mother and "Delineated from
     EA 002000 (Prelim 005002)" on the daughter. Any other PSO remark is kept after it. The Reconciliation Log
     (sheet 2) repeats the same remark in its 2026 EARF *Remarks* column; its 2024 POPCEN *Remarks* column shows
     only the POPCEN file's own remark, as does the CSV export's.
   - **New EAN** (the Final EARF's *Prelim Enumeration Area Code*) is the PSO's new EA code: the GeoPackage
     piece's `new_ean` first, else the EARF's New Enumeration Area Code, else the EA of the polygon's geocode.
     The GeoPackage `code` field (1004 for an EA, 1003 for a barangay) is a feature class and is never read as
     an EA code.
   - The Final EARF's **2024 EARF** columns hold 2024 values only: POPCEN households, else the EARF's 2024
     estimate, and the EARF's 2024 building estimate. A split piece that the EARF leaves blank stays blank.
   - In the Final EARF, the EA name column sits under **2024 EARF** and names the 2024 EA: a split piece
     renumbered 005000 from EA 001000 reads "EA 001000". An EA with no 2024 EA keeps its final code.
   - In the PCD, the EA name column sits under **2026 Preliminary EA** and names the Final EA Code
     ("EA 005000"), and each barangay's EAs are listed by Final EA Code (001000, 002000, 003000, …).
   - **Number of EAs** counts each 2024 EA once: the split piece after the first is blank, and the province
     row shows the number of 2024 EAs (Adams: 4, though the PCD lists 5 final EAs).
6. **Flags.** The validation flags (FLAG-01 to FLAG-06) are computed, and the result replaces the previous match.
   FLAG-06 marks a row where the EARF and the GeoPackage disagree on the new EA code or the 2026 household /
   building counts (the GeoPackage values are used). FLAG-05 (duplicate geocode) counts the 2024 geocode with
   the new EA code, so split pieces are not duplicates.

## Match status

| Shown as | `match_status` | Colour |
|----------|----------------|--------|
| ✔ In all 3 sources | `MATCHED_ALL` | green |
| Missing in EARF | `UNMATCHED_POPCEN_GPKG` | yellow |
| Missing in GeoPackage | `UNMATCHED_POPCEN_EARF` | yellow |
| Missing in POPCEN | `UNMATCHED_GPKG_EARF` | yellow |
| POPCEN only / GeoPackage only / EARF only | `UNMATCHED_POPCEN` / `UNMATCHED_GPKG` / `UNMATCHED_EARF` | peach |

## List columns

Status, Geocode, Barangay, Areaname, EAN (2024), New EAN (bold when it differs), Recoded EAN, EA Type,
Source Year, POPCEN HH, HH Count, Bldg Count, HH Diff, Flags (red, notes in the tooltip), Remarks.

## Checks and Exports

| Button | Output |
|--------|--------|
| **Export Deliverables** | `<pppmm>_ea2026.gpkg`, `<pppmm>_final_earf_<citymun>.xlsx`, `<pppmm>_MIS_<citymun>.xlsx`, `<pppmm>_earf2026_PCD.xlsx` in the City/Municipality subfolder of the export root; if it is missing, you are offered to create `<pppmm>_<citymun>` in the export root. Existing files are overwritten only after you confirm. The geometry is exactly the EA polygons of the City/Mun in the EA layers loaded in the EA GeoPackages box (see below). |
| **Output Summary…** | `<pppmm>_<citymun>_summary.xlsx`: rollups and itemised validation flags for the current filters |
| **Validation Reports…** | `<pppmm>_<citymun>_prelim_earf_validation.xlsx` and `<pppmm>_<citymun>_gpkg_validation.xlsx` |
| **QA Review** | Checks the exported deliverables of the City/Mun against the PSA output QA rules |
| **Add Layer to Map** | Adds the exported `<pppmm>_ea2026.gpkg` of the City/Mun |

**Feature count of `<pppmm>_ea2026.gpkg`.** Before writing, the loaded EA layers are read once and their polygons
are grouped by City/Mun into one clean set each: each polygon's City/Mun comes from its own geocode, an EA found twice (same
geocode and same shape, for example in two loaded files) is kept once, and polygons without a geocode are left out.
The Log gives these counts. After writing, the features are counted again; if the GeoPackage has more features than
the clean set, it is removed and reported, so extra features are never delivered. Fewer features give a warning in
the Log. At the end, the Log lists each City/Mun with its EA count, duplicates left out and files written, and
what was not exported.

The export uses the **Show** and **EA Type** filters and the search text. The writers look up region, province,
City/Mun and barangay names in the loaded POPCEN and GeoPackage rows. The GeoPackage attribute schema is the
same as in [EARF Post-Processing](earf_post_processing.md#official-geopackage-attribute-schema-20-fields).

**Rules of the GeoPackage writer.** Nothing is renumbered, invented or dropped without being listed in
`<pppmm>_export_issues.csv` (columns `issue`, `ea_geocode`, `map_uuid`, `detail`), written next to the deliverables
when there is something to fix and removed when a later export finds nothing:

| Issue | What the writer did |
|---|---|
| `DUPLICATE_EA_GEOCODE` | Two EAs end with the same final code. Both are written with that code (the Excel files keep both rows); fix the codes in the EARF or the EA layer. Earlier versions renumbered the second EA to the next free `NNN000` code without telling. |
| `NO_REGION_CODE` | No `region_code` in the EA layer (`region_code`, `reg_code` or `regcode`), in a 16-digit geocode, or in the loaded POPCEN province. Written empty; load the province's POPCEN file. |
| `GEOMETRY_REPAIRED` | An invalid polygon was repaired with QGIS *make valid* (Structure method); the area change is given. |
| `INVALID_GEOMETRY_NOT_REPAIRED` | The repair would change the area by more than 1 % or not give a valid polygon, so the original polygon was written. Fix it in the EA layer. |
| `OTHER_CITY_MUN` | The polygon's barangay code is in another City/Mun; it is not written to this GeoPackage. |

The output is always in EPSG:4326, and a `map_uuid` that is missing or already used gets an id derived from the
source uuid and the EA geocode, so exporting the same inputs again gives the same ids.

## Troubleshooting

- **Subfolder not found.** The export root needs a Region / Province / City-Mun folder for the City/Municipality.
  The root itself is also accepted when its name matches the City/Mun. Answer **Yes** to create
  `<pppmm>_<citymun>` folders in the export root instead.
- **"N feature(s) written but M EA polygon(s) loaded; GeoPackage removed".** The writer produced more features than
  the EA polygons of the City/Mun, so the GeoPackage was not delivered. Check the Log for EAs with the same geocode.
- **"NOT exported: no EA polygons".** No loaded EA layer has polygons of that City/Mun (by their geocodes), so nothing
  is written for it (no empty GeoPackage, no Excel files). The reasons are shown at the end of the export and in the Log.
- **"N polygon(s) without a usable geocode skipped".** Those polygons have none of the code fields listed under
  *How it works* (or they are empty); fill them in the EA layer and load it again.
- **Export refused because a GeoPackage is open in QGIS.** Remove the old `<pppmm>_ea2026.gpkg` from the project
  before exporting it again.
- **Layer greyed out in the EA list.** It has no EA number field (a barangay or other layer), or no geocode can be
  worked out from its fields; hover over it to see why.
- **Many "POPCEN only" rows.** The EARF or GeoPackage of those barangays has not been loaded yet.
- **Names missing in the deliverables.** Load the 2024 POPCEN file that covers the City/Municipality.
