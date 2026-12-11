---
name: earf-post-processing
description: Technical reference for the EARF Post-Processing tools (gmd_processing_tools/earf_post_processing.py, earf_post_processing_v2.py) and the _coprocessing engine they share (db/database.py, db/gpkg_manager.py, core/algorithm.py). Read before changing, debugging, refactoring or reviewing EARF matching, the <pppmm>_ea2026.gpkg writer, region_code / PSGC handling, geometry handling, deliverable naming or the export folders. Saves re-scanning ~25k lines.
---

# EARF Post-Processing — core reference

Facts below were verified by reading the code on branch `dev` (commit a7f18b3, 2026-12-10).
Lines marked **ASSUMPTION** or **OPEN** are not verified. Never present them as rules. Details and
line references: [reference.md](reference.md). Audit and refactor plan:
[docs/reviews/earf_post_processing_refactor_plan.md](../../../docs/reviews/earf_post_processing_refactor_plan.md).

## Two tools, two engines (since 2026-12-10)
`_coprocessing` is **deprecated**. V2 has its own core: the parts of `_coprocessing` it uses were copied
into `_earf_v2/core/` and `_earf_v2/db/` (same layout), then cleaned (refactor plan, step 3): lookups read
the loaded rows (`db/lookups.py`), unreached database code and import fallbacks removed, recode / reprojection /
read-back errors raised instead of ignored. V2 never imports `_coprocessing`; `tests/earf_v2/test_independence.py`
enforces this.
| | Original (deprecated engine) | V2 |
|---|---|---|
| Entry | `gmd_processing_tools/earf_post_processing.py` (108 lines, launcher only) | `gmd_processing_tools/earf_post_processing_v2.py` (thin entry) + package `gmd_processing_tools/_earf_v2/` (module map in reference.md) |
| UI | `_coprocessing/ui/dialog.py` `COProcessingDialog` (10.7k lines) | `_earf_v2/ui/dialog.py` `make_dialog_class()` → `Dialog`; Review Deliverables `_earf_v2/ui/qa_dialog.py` |
| Storage | SQLite DBs via `POPCENDatabase` (`_coprocessing/db/database.py`) | In memory: `_earf_v2/store.py` `MemoryStore(POPCENDatabase)` (base class from `_earf_v2/db/database.py`), no DB |
| Matcher | inline in `dialog.py` (~L3100–3420) | `_earf_v2/matching.py` `match_sources()`: a re-implementation of the same rules |
| GPKG writer | `_coprocessing/db/gpkg_manager.py` | `_earf_v2/db/gpkg_manager.py` (copy), via `MemoryStore.export_matched_to_gpkg` |
| Excel writers | `_coprocessing/db/database.py` `export_*` | `_earf_v2/db/database.py` (copy); POPCEN names from `MemoryStore.popcen` via `db/lookups.py` |
| Rules / checks | `_coprocessing/core/` | `_earf_v2/core/` (copy): `algorithm`, `excel_utils`, `prelim_earf_validator`, `gpkg_validator`, `output_qa` |

- **Fixes for V2 go into `_earf_v2/`** (core/db included), never into `_coprocessing`.
- The original tool keeps `_coprocessing` and its bugs until it is retired.
- The toolbar button still opens the **original** (`plugin.py:_open_earf_post_processing`). Point it at V2 before deleting `_coprocessing`.
- `_earf_v2/__init__.py` imports `core.excel_utils` first: it keeps openpyxl off lxml, which crashes QGIS on Windows. Never remove it.
- `POPCENDatabase` in `_earf_v2/db/database.py` is only a base class: its export methods call the store's
  `query_matched_records` / `get_citymun_hierarchy` and read `self.popcen` / `self.gpkg`. No SQLite, no temp files.
- Step D rules of the `_earf_v2` GeoPackage writer (never undo silently): no invented codes or dropped polygons on a
  clash (`DUPLICATE_EA_GEOCODE`), region from source field → record → 16-digit geocode → POPCEN (`NO_REGION_CODE`),
  deterministic `map_uuid` (`derived_map_uuid`), repair invalid polygons only within 1 % area change, output EPSG:4326.
  Every problem goes to the `issues` list → `<pppmm>_export_issues.csv`. The read-back for the Excel files keeps
  duplicate codes. The original tool (`_coprocessing`) still renumbers, drops and draws random uuids.
- An error inside one City/Mun's export propagates to `export.write_deliverables`, which lists it as
  "NOT exported: … FAILED" and goes on with the next. Do not add `except Exception: pass` around writer steps.

## Plugin lifecycle (verified)
- `__init__.py:classFactory` → `plugin.GMDCOProcessingPlugin`. Tools are scripts in `gmd_processing_tools/`
  found by `script_registry.discover_scripts()` (files **not** starting with `_`; metadata from `TOOL_NAME`,
  `TOOL_GROUP`, `TOOL_ICON` read with `ast`, the script is not run).
- A script runs via `ui/dock_widget.py:run_script` → `runpy.run_path(path, init_globals={"iface": ...})`.
  `gmd_processing_tools/` is on `sys.path` only during that call; V2 adds itself permanently (`_HERE`).
- Module reload: `__init__.py` and `plugin.unload()` purge `sys.modules` names starting with `GMD_COProcessing`,
  `_coprocessing`, `_earf_v2`, `gmd_processing_tools` and `dialog/database/plugin/script_registry`. **Any new top-level
  package must be added to both purge lists and to the purge in the script itself** (as `_earf_v2` is).

## Versions (verified on this machine, 2026-12-10)
`metadata.txt` says `qgisMinimumVersion=3.22`. Installed: QGIS 3.28.15 (Py 3.9.18, Qt 5.15.2, GDAL 3.8.3,
GEOS 3.12.1) and 3.40.10 (Py 3.12.11, Qt 5.15.13, GDAL 3.11.3, GEOS 3.13.1); also 3.38.3, 3.40.9.
Both tested builds have `QgsGeometry.makeValid(method: Qgis.MakeValidMethod, keepCollapsed)`.
3.22 is not installed: **OPEN** whether it is still supported. Code must run on Python 3.9 (no `match`, no `X | Y` types,
no same-quote nesting inside f-strings: `f"{f("x")}"` is Python 3.12+ only. That bug in `database.py` ~L6126 made both
EARF tools fail to import on QGIS 3.28 until 2026-12-10). Check with `ast.parse` of every file under the 3.28 Python.
`QVariant` field types are deprecated from 3.38: use V2's `text_field()` pattern for new fields.

## Data flow (V2)
1. Load (worker thread): `read_popcen_file`, `read_earf_file`, `read_ea_frame`+`gpkg_rows_from_frame` →
   `db.popcen / db.earf / db.gpkg` (lists of dicts). Project layers load on the GUI thread (`import_layers`).
2. `match_sources(db)`: outer join on 14-digit geocode → `db.matched`, then `compute_recoded_enumeration_areas`
   and `audit_matched_flags` (FLAG-01..06).
3. Export (worker): `city_polygons(geom_sources, codes)` builds one memory layer per City/Mun →
   `db.export_matched_to_gpkg(...)` → `export_matched_records_to_gpkg` → `<pppmm>_ea2026.gpkg`; then
   Final EARF / MIS / PCD Excel writers. Count check: written features must equal polygons kept, else the gpkg is deleted.

## Verified rules (from code — confirm business intent before changing)
- Geocode key = 14 digits `PPP MM BBB EEEEEE`. A 16-digit code loses its 2 region digits (`norm_geocode`).
  City/Mun = first 5 digits (`pppmm`), never the file name.
- Header/summary rows (geocode ending `00000000`, or `000000` with no counts) are dropped.
- EAN normalisation `_ean6`: ≤3 digits → `NNN000`, 4–5 digits → zero-pad to 6.
- Match status from presence in POPCEN/EARF/GPKG: `MATCHED_ALL`, `UNMATCHED_POPCEN_GPKG`, … (`_status`).
- `ea_type`: DELIN/SPLIT → `DELINEATED` sy 2026; MERG → `MERGED` sy 2026; else `RETAINED` sy 2024.
  `_earf_v2` (2026-12-11): that sy is only the fallback; the PSO's own Source Year (EARF, else GPKG `sy`) wins
  (`input_source_year` in matching.py, both `sy_val` sites in gpkg_manager.py).
- GPKG `code` is a **feature class** (1004 EA, 1003 barangay; seen in every real PSO layer), never an EA code.
  `_earf_v2` reads it as one only when it has 6 digits (`core/algorithm.py` `ea_code_of`). Before 2026-12-11 V2
  read it as the new EA code, so every Final EARF Prelim EA Code was `001004`.
- Prelim EA Code = PSO new EA code: GPKG piece `new_ean` first, else EARF *New Enumeration Area Code*, else the
  geocode's EA (user decision 2026-12-11, Atok: the EARF was not made from the GPKG). Split pieces pair by code,
  then leftovers in file order (one row per GPKG piece). FLAG-06 = EARF vs GPKG code / 2026 HH / Bldg differ
  (`earf_new_ean`, `gpkg_new_ean`, `earf_hh_count`, `earf_bldg_count` on the record). FLAG-05 keys on
  `ea_geocode`, else 2024 geocode + Prelim code (`_dup_geocode_key`). HH Diff = HH Count − POPCEN; split EA:
  sum of pieces on the first piece. Daughter pieces stay `UNMATCHED_GPKG_EARF` (no POPCEN; user, 2026-12-11).
  Adams 02801 (real PSO data): EA 001000 split into `001000` + `005001`, recoded `001000` + `005000`; both
  pieces keep the 2024 geocode, so `load_records_from_exported_gpkg` looks up the recoded EAN before the geocode.
- Final EARF 2024 columns: POPCEN households, else the EARF 2024 estimate (`number_of_households` /
  `number_of_buildings` carried by matching); never the 2026 counts.
- Final EARF column 7 ("EA nnnnnn", under 2024 EARF) names the 2024 `ean`, not the recoded EAN
  (user decision 2026-12-11); only an EA with no 2024 code falls back to the final code.
- PCD column H ("EA nnnnnn") sits under the blue 2026 Preliminary EA banner (merge H3:L3; 2024 EARF is
  B3:G3) and names the final EA (`recoded_ean`). PCD rows sort by Final EA Code within each barangay;
  the Final EARF keeps each daughter under its mother (`split_families`). User decisions 2026-12-11.
- Number of EAs (Final col 6 / PCD col 7): 1 on the first row of each 2024 EA geocode, blank on later split
  pieces; province row = count of 2024 EAs (`seen_2024`), filled after the rows (user decision 2026-12-11).
- GPKG deliverable holds **only polygons from loaded EA sources**, never EARF/POPCEN-only rows.
- Output schema (`MATCHED_GPKG_FIELD_DEFINITIONS`): map_uuid, ea_geocode, bgy_geocode, province_code,
  city_mun_code, barangay_code, ean, region_code, region, province, city_mun, barangay, name (`EA <ean>`), code (feature class, 1004),
  correspondence_geocode (`<ea_geocode>:<map_uuid>:<sy>`), remarks, hhcount (int), bldgcount (int), ea_type, sy.
  Codes are zero-padded strings (`region_code` zfill 2, province 3, city_mun 2, barangay 3).
- Duplicate/missing `map_uuid`: original → new random `uuid4` on **every** export (Altavas `00401013003000` split
  pieces); `_earf_v2` → `derived_map_uuid` (uuid5), the same on every run.
- EA recoding is a PSA rule set in `compute_recoded_enumeration_areas` (DB), not a bug:
  - Rule A: a barangay with a single EA is coded `000000`.
  - Rule B: base EAs are numbered `NNN000`.
  - Rule C: merged parts share their target's code.
  - Rule D: split EAs are appended after the last base EA (EARF `003002` → `003000`), in the order of their
    source 2024 EA, then their own code (user decision 2026-12-11; Atok `005002`/EA 002000 → `004000`,
    `004003`/EA 003000 → `005000`).
  - Final EARF / PCD writer: `split_families(b_recs)` puts each daughter right under its mother (the piece that
    keeps the 2024 code) and writes the Final EARF remark "Delineated from EA X into A, B" / "Delineated from
    EA X (Prelim P)"; any other PSO remark follows after "; ". The Reconciliation Log's 2026 EARF Remarks
    column repeats the Sheet 1 remark (`final_remarks`, keyed by `id(record)`); its 2024 POPCEN Remarks column
    is `popcen_remarks` only, carried from the matched record in `load_records_from_exported_gpkg` (no
    fallback to the EARF remark; the CSV export's POPCEN Remarks column likewise). User decision 2026-12-11.
  This differs from the writer's collision renumbering (issue 2).
- Test data: `C:\Users\Admin\Documents\test` (now Taft 02623: Eastern Samar POPCEN, EARF, EA GeoPackage with one
  invalid polygon `02623020002000`, plus a QGIS export in `output\`; it held Altavas 00401 before) and `C:\Users\Admin\Documents\Malita (Capital)` (deliverables only, no inputs).
- Deliverable names (`deliverable_names`): `<pppmm>_ea2026.gpkg` (layer = cleaned City/Mun name),
  `<pppmm>_final_earf_<cm>.xlsx`, `<pppmm>_MIS_<cm>.xlsx`, `<pppmm>_earf2026_PCD.xlsx`, `<pppmm>_<cm>_summary.xlsx`, `<pppmm>_export_issues.csv` (V2, only when there are issues).
- Export folder: existing City/Mun subfolder under the export root, found by score in
  `POPCENDatabase.find_subfolder_for_citymun` (code in name +80/+100, name match +65/+120, `<pppmm>_*` files +90, ≥60 wins).

## Known issues (root causes in reference.md §Known issues)
1. **Missing region_code** (REPRODUCED on Altavas 00401, 2026-12-10: without POPCEN all 38 EAs get an empty
   `region_code` while `region` is filled; with POPCEN they get `06`): no fallback from a 14-digit code. The 16-digit prefix is discarded. The writer reads only the
   exact key `region_code` or POPCEN `2 - Province` rows. The lookup silently returns empty when POPCEN is not loaded.
2. **Duplicate EAs inside one GeoPackage (VERIFIED on Malita 08603, 2026-12-10)**: when two input records share an
   EA geocode, the collision rule (`gpkg_manager.py` 985–994, mirrored in the Excel writers) renumbers the second
   to the next free `NNN000` in the barangay. Result in `08603_ea2026.gpkg`: 129 of 297 EAs are twins, with the same
   footprint and a different `map_uuid`. The PCD Old Geocode points at an EA that is still delivered. Counts usually
   sit on the fabricated code while the real code has `hhcount=0`.
   Also possible, not seen in Malita:
   - the original tool adds every open project polygon layer (earlier outputs included) as a geometry source;
   - V2 may create a second City/Mun folder;
   - the folder search falls back to *all* .gpkg files.
3. **Invalid geometries**: no validity check or repair between load and write; only Output QA rule SPA-02 detects them.
4. **Threading**: V2 export worker can touch project-owned memory layers and `QgsProject` off the GUI thread;
5. **CRS conflict (DECIDED 2026-12-10: output must be EPSG:4326)**: writer keeps the first source layer's CRS
   (`gpkg_manager.py` ~L681) while Output QA SPA-01 requires EPSG:4326.

## Critical rules (do not violate)
- Never fabricate or guess a `region_code`, EAN or geocode; leave it empty **and report it**.
- Never drop a feature silently: every skipped/failed polygon is counted and logged.
- Never touch `QgsProject`, project layers or widgets from a worker thread; pass file URIs or features copied on the GUI thread.
- Never read a deliverable (`*_ea2026.gpkg`) back in as a source; never overwrite a gpkg that is open in the project.
- Keep codes as zero-padded **strings**; never let pandas/openpyxl turn them into numbers.
- Behaviour changes to the shared `_coprocessing` writers affect the original tool too: say so in the PR.
- No geometry repair without logging the before/after area per feature.

## Testing
- Headless QGIS Python works: `& "C:\Program Files\QGIS 3.40.10\bin\python-qgis-ltr.bat" script.py`
  (PowerShell; do **not** pass `-I`, it drops the QGIS paths). Set `EARF_POST_PROCESSING_NO_DIALOG=1` to run the
  script without opening the window. V2's functions are imported from `_earf_v2.*`, not from the script.
- Unit tests: `tests/earf_v2/` (unittest, QGIS Python). From the repository root:
  `& "C:\Program Files\QGIS 3.40.10\bin\python-qgis-ltr.bat" -m unittest discover -s tests -t .`
  Run them on 3.28.15 too. `tests/` is `export-ignore`d, so it never reaches the plugin zip.
- Tests marked "Known issue … update this test there" pin today's faulty behaviour on purpose.
- Use the `check-tool` skill (review + conventions + smoke tests) before committing.
- Tests must live outside `gmd_processing_tools/`: every `.py` there without a leading `_` appears as a menu tool.
