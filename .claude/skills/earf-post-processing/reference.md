# EARF Post-Processing — detailed reference

Line numbers are for commit a7f18b3 (`dev`, 2026-12-10). Re-check them after edits.
**V2 line numbers refer to the single-file V2 at a7f18b3** (`git show a7f18b3:gmd_processing_tools/earf_post_processing_v2.py`).
V2 has since been split, unchanged, into `gmd_processing_tools/_earf_v2/` (module map below).

Abbreviations: **V2** = `gmd_processing_tools/earf_post_processing_v2.py` (at a7f18b3), **DB** = `_coprocessing/db/database.py`,
**GM** = `_coprocessing/db/gpkg_manager.py`, **DLG** = `_coprocessing/ui/dialog.py`, **ALG** = `_coprocessing/core/algorithm.py`.

**DB / GM / ALG line numbers are in `_coprocessing` (deprecated).** V2 uses copies in `_earf_v2/db/database.py`,
`_earf_v2/db/gpkg_manager.py` and `_earf_v2/core/algorithm.py`, trimmed to what V2 reaches, so their line numbers
differ: search by function name. Copied at commit a7f18b3, then cleaned in refactor step 3 (lookups from the loaded
rows via `_earf_v2/db/lookups.py`, unreached DB code removed, recode / reprojection / read-back errors raised).

## Where V2's code lives now (`gmd_processing_tools/_earf_v2/`)
| V2 lines (a7f18b3) | Now in |
|---|---|
| 21–38, 2401–2430 | `earf_post_processing_v2.py`: `TOOL_*`, `sys.path`, purge of `_coprocessing*` + `_earf_v2*`, `show_dialog` |
| 75–116, 1241–1251 | `config.py`: choices, window texts, `clean_name`, `deliverable_names` |
| 117–281 | `ui/help.py`: `HELP_HTML`. The window styles were replaced by `ui/style.py` (`TOKENS` light/dark, `window_qss`, `themed_help`; qgis-ui-identity design), also used by `ui/qa_dialog.py` |
| 292–296, 1030–1055 | `geocode.py`: `_ean6`, `norm_geocode`, `polygon_geocode` |
| 285–289, 299–559 | `matching.py`: helpers + `match_sources` |
| 563–745 | `readers.py` |
| 748–1005 | `store.py`: `MemoryStore` |
| 1008–1027, 1058–1238 | `layers.py`: `layer_geometry_source`, `text_field`, `city_polygons`, `ea_source_layers`, `ea_layer_check`, `read_ea_frame`, `geom_label`, `gpkg_feature_count`, `source_key`, `same_source` |
| 2180–2275 (`write()` closure) | `export.py`: `write_deliverables(db, picked, targets, geom_sources, args, step, prog, stop)` |
| 1255–2397 | `ui/dialog.py`: `make_dialog_class()` (its `write()` now calls `write_deliverables`) |

## V2 map (a7f18b3)
| Lines | What |
|---|---|
| 21–23 | `TOOL_NAME/GROUP/ICON` (menu metadata) |
| 31–38 | `sys.path` insert, purge `_coprocessing*` from `sys.modules` on every run |
| 46–72 | imports from `_coprocessing` (DB, ALG, prelim_earf_validator, gpkg_validator) |
| 75–283 | UI constants, themes, `HELP_HTML` |
| 285–347 | helpers `_clean_count`, `_ean6`, `_first_by_key`, `_status`, `_gpkg_geocode`, `_entry_code` |
| 350–559 | `match_sources` (pure Python) |
| 563–745 | readers `_sheet_rows`, `read_popcen_file`, `read_earf_file`, `gpkg_rows_from_frame` |
| 755–1005 | `MemoryStore(POPCENDatabase)`: in-memory query API + `lookups()` temp-SQLite trick |
| 1008–1251 | PyQGIS helpers `layer_geometry_source`, `norm_geocode`, `polygon_geocode`, `text_field`, `city_polygons`, `ea_source_layers`, `ea_layer_check`, `read_ea_frame`, `gpkg_feature_count`, `source_key`, `same_source`, `clean_name`, `deliverable_names` |
| 1255–2397 | `make_dialog_class()`: `Worker(QThread)` 1275, `Dialog` 1309; export orchestration `export_deliverables` 2136–2289 (contains the `write()` job) |
| 2401–2430 | `show_dialog()` + run-on-import guard (`EARF_POST_PROCESSING_NO_DIALOG`) |

## Shared engine entry points used by V2
- DB: `POPCENDatabase` (2701), `export_matched_to_gpkg` (6688), `export_filtered_matched_to_csv` (6222, Final EARF),
  `export_filtered_matched_to_mis_excel` (6185), `export_filtered_matched_to_pcd_excel` (6554),
  `export_output_summary_to_excel` (6657), `resolve_final_export_subfolder` (5973), `find_subfolder_for_citymun` (5895),
  `compute_recoded_enumeration_areas` (631), `audit_matched_flags` (876), `is_summary_header_record` (458),
  `find_gpkg_files_in_folder` (235), `get_gpkg_polygon_layer_info` (353).
- GM: `MATCHED_GPKG_FIELD_DEFINITIONS` (476), `export_matched_records_to_gpkg` (500–1292).
- ALG: `POPCEN_FIELDS` (80), `GPKG_EARF_FIELDS` (87: Prov/Mun/Brgy/EA), `to_whole_number_str` (143), `build_geocode` (196),
  `read_earf_table` (268).
- QA: `_coprocessing/core/output_qa.py` SPA-01 CRS must be EPSG:4326 (~950), SPA-02 `isGeosValid` (~971).

## Writer internals (GM `export_matched_records_to_gpkg`)
1. Name lookups (527–562) from the POPCEN SQLite at `popcen_db_path`: region (level `1 - Region`), province
   (`2 - Province`, value = (name, region_code)), city/mun, barangay. **Any SQL error is swallowed** (`except Exception: pass`).
2. Metadata cache (564–618) from the GPKG SQLite; also `target_source_files` (basenames of loaded source files).
3. Geometry sources (632–776): a string source is skipped unless its basename is in `target_source_files` **or contains
   `pppmm`** (653–656). Target CRS is overwritten with the first source layer's CRS (680–682). Each polygon is
   reprojected to it if needed. No validity check.
4. Writer (783–805): GPKG, `MultiPolygon`, `CreateOrOverwriteFile`.
5. Per polygon (889–1074): match a record by map_uuid → (bgy, ean) → geocode → ean. Final EAN priority:
   record final/recoded → polygon attrs → metadata → recomputed. On `ea_geocode` collision: try the alternate EAN;
   if still colliding and ≤1 source layer, **renumber to the first free `NNN000`** (985–992), else **drop the polygon**
   (`continue`, 994). `writer.addFeature()` result is not checked (1074).
6. Fallback branch (1076–1285): DB-only mode, not reached by V2 (V2 always passes geometry).

## Known issues — verified mechanisms

### 1. Missing region_code
Resolution order in the writer (GM 999–1001): `attrs["region_code"]` (exact key, case-sensitive) →
matched record `region_code` → `prov_lookup[province_code][1]`. Each link can fail:
- **V2 drops the region from the polygon's own code**: `norm_geocode` (V2 1030–1037) cuts a 16-digit code to 14.
  `polygon_geocode` returns that 14-digit code; the writer never derives region from a code (GM 959–968 only fills p/m/b).
- **Matched record has no region for non-POPCEN EAs**: `match_sources` (V2 447–457) takes `region_code` only from the
  POPCEN EA row or the POPCEN *barangay* row; `gc[:2]` is used only for 16-digit geocodes, which V2 never produces.
  So every `UNMATCHED_GPKG` / `UNMATCHED_GPKG_EARF` row whose barangay is not in the loaded POPCEN has `region_code=""`.
- **Lookup DB without the column**: `MemoryStore.lookups()` (V2 778–787) builds `popcen_records` with only the columns
  present in the loaded rows. With no POPCEN loaded the table has only `geocode`, and `SELECT region_code ...` raises.
  The writer swallows the error (GM 561), so all four name lookups are empty. Silent.
  *Fixed in `_earf_v2` (step 3): the writers read `MemoryStore.popcen` directly; no lookup DB.*
- **Synonyms ignored**: V2 `gpkg_rows_from_frame` (705) maps `region/reg/region_code/reg_code/r_code` into one key
  `region`, which other code reads as the region **name** (`get_citymun_hierarchy` 960–962, writer `reg_name` 1003).
  A source column `reg_code` / `regcode` / `REGION_CODE` never reaches the `region_code` output.
- ASSUMPTION (needs a sample POPCEN file): a per-City/Mun POPCEN extract may lack `2 - Province` rows, and
  `_popcen_text` turns a numeric province code `12.0` into `"12"`, which will not match the zero-padded `"012"` key.

### 2. Duplicate GeoPackages / duplicate EAs
- **Original re-ingests outputs**: DLG 3850–3867 adds every polygon layer open in the project (incl. a previously
  exported `<pppmm>_ea2026.gpkg` that the tool itself offers to add to the map) and every .gpkg found recursively in
  the GPKG folder. GM 653–656 keeps any file whose name contains `pppmm`, so the old output is read again.
- **Folder search falls back to everything**: DB `find_gpkg_files_in_folder` (265–270) returns *all* .gpkg files when
  none matches `_latest`, which can include earlier deliverables (both tools use it for folder loads).
- **V2 creates a second City/Mun folder**: `city_targets` (V2 2110–2125) offers to create `<pppmm>_<citymun>` when
  `find_subfolder_for_citymun` scores <60. That happens for example when POPCEN is not loaded, so the name is unknown.
  The original refuses instead (DLG 3890–3897). Later runs pick whichever folder scores higher.
- Legacy name `<code>_<name>_reconciled_ea2026.gpkg` is only *read* as a fallback (DLG 4252). No current code writes it.
- OPEN: which of these the reported duplicates are (need example paths).

### 3. Invalid geometries
- No `isGeosValid` / `makeValid` / `native:fixgeometries` anywhere in load → match → write (grep, 2026-12-10).
  Invalid input polygons are copied as-is (`QgsGeometry(geom)`). Detected only afterwards by Output QA SPA-02.
- Possible processing sources (unverified): reprojection to the first layer's CRS (`city_polygons` 1100–1117, GM 686–703).
  `convertToMultiType()` does not affect validity.
- `writer.addFeature` failures are not checked. V2 compensates with a feature-count comparison (V2 2225–2236).

### 4. Thread safety
- `Worker(QThread)` (V2 1275) runs `city_polygons`, which calls `ea_source_layers` → `QgsProject.instance().mapLayer()`
  (1149) and `QgsProject.instance().transformContext()` (1100), and iterates layer **objects** for memory/scratch layers
  (`layer_geometry_source` returns the layer object, 1016–1017). Project-owned layers must not be used off the GUI thread.
- `MemoryStore.lookups()` replaces `get_default_db_path` etc. on the shared `_coprocessing.db.database` module for the
  whole process while a worker runs (790–799). *Removed in `_earf_v2` (step 3).*

### 5. Other verified defects
- `records_by_ean` / `records_by_bgy_ean` membership tests `if r not in list` (GM 876, 882): O(n²) dict comparisons.
- `compute_recoded_enumeration_areas` runs 3× per export (V2 553, DB 6722, GM 819).
- `get_citymun_hierarchy` (V2 956) scans all POPCEN rows twice per call and is called per City/Mun in loops.
- `city_polygons` keeps full WKB bytes of every polygon in two dicts for duplicate detection.
- The matching rules exist twice (DLG inline matcher, V2 `match_sources`): any rule change must be made in both or they diverge.
