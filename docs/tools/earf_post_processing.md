# EARF Post-Processing

**Script:** [`gmd_processing_tools/earf_post_processing.py`](../../gmd_processing_tools/earf_post_processing.py)
(window and engine in [`gmd_processing_tools/_coprocessing/`](../../gmd_processing_tools/_coprocessing/))
**Menu:** GMD CO Processing › EA Tools › EARF Post-Processing

Loads the 2024 POPCEN, the Preliminary EARF and the EA GeoPackages into local databases, matches them on the
14-digit geocode, and exports the final GeoPackage and EARF deliverables per city/municipality.
The [EARF Post-Processing (v2)](earf_post_processing_v2.md) does the same matching without a database.

The window opens as **CO Processing — EARF Post-Processing & Geocode Matching** and stays open beside QGIS.
Running the tool again brings the open window to the front.

## Quick start

1. Open **GMD CO Processing › EA Tools › EARF Post-Processing**.
2. On the **EARF Post-Processing** tab, load each source:
   - **2024 POPCEN**: pick the **POPCEN Folder:** with **Browse Folder...** (tick **Subfolders** to include them), then **Consolidate Folder to DB...**. A single file goes in with **Import Single File to DB...**.
   - **Prelim EARF**: pick the **EARF Folder:**, then **Consolidate Folder to DB...**. Use **Run Validation Checks** and **Export Validation Report (Excel)** to check the files.
   - **GeoPackage**: pick the **GPKG Folder:**, then **Consolidate Folder to DB...**. In **Select GeoPackage Files to Consolidate into Database**, keep **Replace existing database records (Recommended)** ticked and click **Upload Selected to Database**. Use **Run Consistency Check** and **Resolve Duplicate UUIDs** if needed.
3. On the **Geocode Matching** tab, check the **Source Readiness:** badges (POPCEN / EARF / GPKG), then click **Match Sources Now**.
4. Review the results with **Match Status:**, **EA Lifecycle:**, **Flags:** and **City/Mun:**. **Add Layer to Map** shows them in QGIS; **Export Output Summary (Excel)...** saves the table.
5. Set the **Export Folder:** (**Browse...** or **Search Folder...**), tick the **Export Files:** you need and click **Export final data**.
6. On the **Dashboard** tab, set the **Root Directory:** and click **Scan / Refresh** to monitor deliverables. Use **Audit & Review Outputs (QA)** to check a city/mun's outputs and **Export Report...** for a monitoring report.

## How it works

```mermaid
flowchart LR
    P["2024 POPCEN (Excel / CSV)"] --> DB[("Local databases: popcen / earf / gpkg")]
    E["Prelim EARF (*_earf*.xlsx)"] --> DB
    G["EA GeoPackages"] --> DB
    DB --> K["Build 14-digit geocode"]
    K --> J["Match Sources Now: outer join on geocode"]
    J --> C["Combine unmatched partners + recode EAN"]
    C --> F["Flags FLAG-01..05"]
    F --> X["Export final data"]
    X --> O["_ea2026.gpkg + Final EARF / MIS / PCD .xlsx"]
```

1. **Load.** Each source is consolidated into its own SQLite database in `_coprocessing/secured/`
   (`popcen_database.db`, `earf_database.db`, `gpkg_database.db`). POPCEN folder scans take `.xlsx`, `.xls` and `.csv`
   files; EARF folder scans take `.xlsx` / `.xls` files with `_earf` in the name; GeoPackage scans take
   `.gpkg` / `.sqlite`. All skip `~$` lock files. The input Excel files are never edited.
2. **Build the geocode.** Every row gets a 14-digit geocode: province (3) + city/mun (2) + barangay (3) + EA (6),
   zero-padded. An existing `geocode`, `psgc_ea`, `ea_geocode` or `ean_code` value is used when it has at least
   9 digits; otherwise the geocode is built from the code fields (column names matched case-insensitively,
   trailing `.0` stripped).
3. **Filter POPCEN.** Rows whose Level is not an EA (`0`–`4`-, Philippines, region, province, HUC, city,
   municipality, barangay) are dropped. POPCEN is limited to the cities/municipalities (first 5 digits) present
   in the GeoPackage or EARF; prefixes ending in `00` are ignored.
4. **Match.** POPCEN, GeoPackage and EARF are outer-joined on the geocode. A geocode found in all three is
   `MATCHED_ALL`; otherwise the status is `UNMATCHED_` plus the sources it is in, in the order POPCEN, GPKG, EARF
   (for example `UNMATCHED_POPCEN_GPKG`). Rows are stable-sorted by geocode. When a geocode repeats, only the
   first row keeps `popcen_no_of_households`.
5. **Combine partners.** Unmatched rows that share province + city/mun + barangay + new EAN are combined into
   one row (barangay `000` is skipped). A new EAN of 3 digits or fewer becomes `NNN000`; longer ones are padded
   to 6 digits. A combined row is `MATCHED_ALL` if it is in POPCEN, otherwise `UNMATCHED_GPKG_EARF`.
6. **Set type and year.** `ea_type` DELINEATED or MERGED gets `sy` 2026; everything else is RETAINED with `sy` 2024.
7. **Recode the final EAN** per barangay (see [EAN recoding](#ean-recoding)).
8. **Flag** issues (see [Flags](#flags)).
9. **Export.** Files go into the existing city/mun subfolder under the **Export Folder:**; no new folders are
   created. The output CRS is the GeoPackage layer's CRS, else EPSG:4326.

## EAN recoding

| Rule | Case | Final EAN |
|------|------|-----------|
| A | Only one EA in the barangay | `000000` |
| B | Base EAs | Numbered in sequence, ending in `000` |
| C | Merged parts | Same code as the EA they merge into |
| D | Delineated / split EAs | Appended after the last base EA |

## Flags

| Flag | Meaning |
|------|---------|
| FLAG-01 | Duplicate new EA in the barangay |
| FLAG-02 | Delineation or merge without remarks |
| FLAG-03 | `sy` does not fit `ea_type` (RETAINED = 2024, others = 2026) |
| FLAG-04 | EA count is null, empty or zero |
| FLAG-05 | The same final 14-digit geocode on more than one feature |

Filter them on the **Geocode Matching** tab with **Flags:** (**Any Flag / Issue** shows all flagged rows).

## Which rows go where

| Output | Rows kept |
|--------|-----------|
| GeoPackage | Only rows in the GeoPackage or with a geometry; EARF-only or POPCEN-only EAs are never created |
| PCD EARF | RETAINED and DELINEATED/SPLIT EAs; absorbed MERGED partner rows, summary rows and rows without a GeoPackage feature / geometry are dropped |

## What gets written

| File | Contents |
|------|----------|
| `<pppmm>_ea2026.gpkg` | Final EA layer, named after the cleaned lowercase city/mun name (else the file name) |
| `<pppmm>_final_earf_<citymun>.xlsx` | Final EARF, with a **Reconciliation Log** sheet |
| `<pppmm>_MIS_<citymun>.xlsx` | MIS EARF |
| `<pppmm>_earf2026_PCD.xlsx` | PCD EARF (no Reconciliation Log) |
| Output summary Excel | From **Export Output Summary (Excel)...** |
| Duplicates report CSV | Duplicate records found |
| Validation report Excels | From **Export Validation Report (Excel)** |
| Monitoring report CSV | From **Export Report...** on the Dashboard |

GeoPackage fields: `fid`, `map_uuid`, `ea_geocode`, `bgy_geocode`, `province_code`, `city_mun_code`,
`barangay_code`, `ean`, `region_code`, `region`, `province`, `city_mun`, `barangay`, `name`, `code`,
`correspondence_geocode`, `remarks`, `hhcount`, `bldgcount`, `ea_type`, `sy`.

Geocode layout: see the geocode table in the [docs README](../README.md).

## Dashboard

Each city/mun row has **Copy Folder Path**, **Open Folder in Explorer**, **Export Deliverables Now** and
**Audit & Review Outputs (QA)**. Its cards show the four deliverables: **1. Output GeoPackage (.gpkg)**
(**Load GPKG to Map**), **2. Final EARF Excel (.xlsx)** (**Open Final EARF**), **3. MIS EARF Excel (.xlsx)**
(**Open MIS EARF**) and **4. PCD EARF Excel (.xlsx)** (**Open PCD EARF**). The QA audit checks the deliverables
against the PSA QA rules.

## Troubleshooting

| Problem | Fix |
|---------|-----|
| A **Source Readiness:** badge shows `Empty` (e.g. `POPCEN: Empty`) | Consolidate that source on the **EARF Post-Processing** tab first |
| Many `UNMATCHED_` rows | Check the geocode columns in the source; codes shorter than 9 digits are rebuilt from the code fields |
| POPCEN rows missing | Only EA-level rows of cities/muns present in the GeoPackage or EARF are kept |
| Export wrote nothing | The city/mun subfolder must already exist under the **Export Folder:** |
| Duplicate UUIDs in the GeoPackage | Use **Resolve Duplicate UUIDs** on the **GeoPackage** sub-tab |

## Related tools

- [EARF Post-Processing (v2)](earf_post_processing_v2.md)
- [\[TEST\] EARF Inconsistency Checks](test_earf_inconsistency.md)
- [\[TEST\] EARF Post Inconsistency Checks](test_earf_post_inconsistency_checks.md)
- [\[TEST\] EARF Post Counter-Check](test_earf_post_counter_check.md)

## For developers

The launcher reloads the `_coprocessing` modules and opens `COProcessingDialog`. Helpers in
`gmd_processing_tools/_coprocessing/`:

| Module | Role |
|--------|------|
| `core/algorithm.py` | Geocode building, matching, recoding, flags |
| `core/prelim_earf_validator.py` | Prelim EARF validation checks |
| `core/gpkg_validator.py` | GeoPackage consistency check |
| `core/output_qa.py` | QA audit of deliverables |
| `db/database.py` | SQLite databases |
| `db/gpkg_manager.py` | GeoPackage import / handling |
| `ui/dialog.py` | Main window |
| `ui/qa_dialog.py` | QA audit window |
