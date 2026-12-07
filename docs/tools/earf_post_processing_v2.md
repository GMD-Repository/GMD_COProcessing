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
   **Load Ticked Layers**, or load GeoPackage files / a folder. Layers without the required GeoPackage fields
   are greyed out.
4. Click **Match Sources**.
5. Pick a **City/Mun** and review the list (search box, **Show**, **EA Type**, **Flags**, page buttons).
6. Set the **Export root**, tick **GeoPackage**, **Final EARF**, **MIS** and/or **PCD EARF**, and click
   **Export Deliverables**. With *All City/Mun*, every matched City/Municipality is exported into its own subfolder.

**Replace what is loaded** (on by default) replaces a source when you load it again; turn it off to add to it.
After loading more data, click **Match Sources** again. Loading, matching and exports run in the background;
**Stop** cancels them.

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
   or repeated GeoPackage `map_uuid` gets a new one.
2. **Key.** Every row gets the 14-digit geocode (province + city/mun + barangay + EA number). A GeoPackage
   split EA keeps its base EA geocode.
3. **POPCEN scope.** POPCEN is read only for the City/Municipalities found in the EARF or GeoPackage data. An EA
   that is missing in POPCEN takes its codes and names from its POPCEN barangay row.
4. **Join.** All geocodes from the three sources are outer-joined. A geocode with several EARF / GeoPackage rows
   (a delineated EA) gives one row each, paired by new EA code.
5. **Values.** HH Count and Bldg Count come from the GeoPackage first, then the EARF. HH Diff is the EARF count
   minus the POPCEN count. EA Type is RETAINED, DELINEATED or MERGED, and Source Year is 2024 for RETAINED and
   2026 otherwise. Recoded EAN is computed per barangay.
6. **Flags.** The validation flags (FLAG-01 to FLAG-05) are computed, and the result replaces the previous match.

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
| **Export Deliverables** | `<pppmm>_ea2026.gpkg`, `<pppmm>_final_earf_<citymun>.xlsx`, `<pppmm>_MIS_<citymun>.xlsx`, `<pppmm>_earf2026_PCD.xlsx` in the City/Municipality subfolder of the export root (it must exist). Existing files are overwritten only after you confirm. The geometry comes from the polygon layers loaded in QGIS. |
| **Output Summary…** | `<pppmm>_<citymun>_summary.xlsx`: rollups and itemised validation flags for the current filters |
| **Validation Reports…** | `<pppmm>_<citymun>_prelim_earf_validation.xlsx` and `<pppmm>_<citymun>_gpkg_validation.xlsx` |
| **QA Review** | Checks the exported deliverables of the City/Mun against the PSA output QA rules |
| **Add Layer to Map** | Adds the exported `<pppmm>_ea2026.gpkg` of the City/Mun |

The export uses the **Show** and **EA Type** filters and the search text. The writers look up region, province,
City/Mun and barangay names in the loaded POPCEN and GeoPackage rows. While an export runs, these rows are kept in
a temporary file in the system temp folder, which is deleted when the export ends. The GeoPackage attribute schema is the
same as in [EARF Post-Processing](earf_post_processing.md#official-geopackage-attribute-schema-20-fields).

## Troubleshooting

- **Subfolder not found.** The export root needs a Region / Province / City-Mun folder for the City/Municipality.
  The root itself is also accepted when its name matches the City/Mun.
- **Layer greyed out in the EA list.** It lacks the required GeoPackage fields; hover over it to see which.
- **Many "POPCEN only" rows.** The EARF or GeoPackage of those barangays has not been loaded yet.
- **Names missing in the deliverables.** Load the 2024 POPCEN file that covers the City/Municipality.
