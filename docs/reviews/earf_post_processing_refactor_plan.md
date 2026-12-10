# Review: EARF Post-Processing — audit and refactor plan

**Status:** Steps 1–2, step 3 (copied-core clean-up A–C) and step D (behaviour fixes) done on branch `refactor/earf-v2-package` (not committed) · **Date:** 2026-12-10 · **Base:** `dev` @ a7f18b3

Line-level detail lives in the project skill: [.claude/skills/earf-post-processing/](../../.claude/skills/earf-post-processing/SKILL.md)
([reference.md](../../.claude/skills/earf-post-processing/reference.md)). This page gives the findings, the proposal and the questions.

## 1. Audit findings

**Scope correction.** `earf_post_processing.py` is not an older implementation. It is a 108-line launcher for
`COProcessingDialog` in `_coprocessing/` (≈25k lines: `ui/dialog.py` 10.7k, `db/database.py` 7.8k, `db/gpkg_manager.py` 1.3k).
The "~2,000 lines" monolith is **V2** (`earf_post_processing_v2.py`, 2,430 lines). V2 is not independent: it
subclasses `POPCENDatabase` and calls the same GeoPackage and Excel writers. **All three reported issues sit in code
both tools share** (the writer and matching inputs), plus V2-specific glue.

| Area | Finding | Evidence |
|---|---|---|
| Entry / lifecycle | Scripts run via `runpy.run_path` from the dock; `_`-prefixed files are hidden from the menu; modules are purged from `sys.modules` on reload | `ui/dock_widget.py:157`, `script_registry.py`, `__init__.py`, `plugin.py:254` |
| Structure | V2 mixes 5 layers in one file: constants/help (75–283), pure matching (285–559), readers (563–745), in-memory store (755–1005), PyQGIS helpers (1008–1251), Qt dialog + export orchestration (1255–2397) | V2 |
| Duplication | Matching rules exist twice (DLG inline ~3100–3420 and V2 `match_sources`) | DLG, V2 |
| Coupling | V2 makes the shared Excel/GPKG writers read its data by building a temp SQLite file and **monkeypatching module functions** of `_coprocessing.db.database` | V2 769–801 |
| Threading | Export worker uses `QgsProject` and project-owned layer objects off the GUI thread | V2 1100, 1149, 1016 |
| Error handling | Writer swallows lookup errors (`except Exception: pass`), ignores `addFeature` result | GM 561, 617, 1074 |
| Data integrity | Writer **renumbers** colliding EAs to the first free `NNN000`, or **drops** them when >1 source layer | GM 985–994 |
| CRS | Writer output CRS = first source layer's CRS; Output QA rule SPA-01 demands EPSG:4326 | GM 680–682, `output_qa.py` ~950 |
| Versions | `metadata.txt` min 3.22; verified 3.28.15 (Py 3.9, GDAL 3.8.3, GEOS 3.12.1) and 3.40.10 (Py 3.12, GDAL 3.11.3, GEOS 3.13.1); `QVariant` field types deprecated from 3.38 (30 uses in GM) | probe run under both QGIS builds |
| Tests | None. `test_earf_*.py` are tools, not tests | repo |

Neither version is "correct": V2 fixed the original's worst duplicate source (project layers as geometry), but added
a folder-creation path and made region loss more likely (no DB lookups when POPCEN isn't loaded).

## 2. Root causes of the known issues

### Missing `region_code`
All of the following are verified in code. Which one hits your data depends on the inputs.
1. **The polygon's own region digits are thrown away.** V2 `norm_geocode` cuts 16-digit codes to 14. The writer never derives region from a code.
2. **Matched rows without a POPCEN match get no region.** `match_sources` takes it only from the POPCEN EA or barangay row.
3. **The fallback lookup silently fails.** With POPCEN not loaded, V2's temp table has no `region_code` column, the writer's query errors, and the error is swallowed. All names and regions come out empty.
4. **Source field names are lost.** `reg_code` / `regcode` / `REGION_CODE` are folded into `region`, which is used as a *name*. The writer reads only the exact key `region_code`.
5. *Unverified:* per-City/Mun POPCEN extracts without `2 - Province` rows, and numeric province codes losing leading zeros (`"12"` vs `"012"`).

**Reproduced on real data (Altavas, 00401, `C:\Users\Admin\Documents\test`).** The input EA GeoPackage has no
`region_code` field, only the `region` name, and 14-digit geocodes. With the Aklan POPCEN loaded, all 38 EAs get
`region_code = 06`. Without POPCEN (same EARF and GeoPackage), **all 38 get an empty `region_code`** while
`region` still reads "Region VI (Western Visayas)". No error is shown. This is cause 3 above; causes 1 and 2 leave
no fallback.

**Fix direction.** Resolve region in one function: source `region_code` under any synonym → 16-digit prefix → POPCEN (EA, barangay, province) with zero-padded keys. Validate before export, listing EAs with no region. Never guess; leave it empty and report it.

### Duplicate GeoPackages / duplicate EAs

**Verified on real data (Malita (Capital), 08603).** The folder holds one deliverable set (`_ea2026.gpkg`,
`_final_earf_malita.xlsx`, `_MIS_malita.xlsx`, `_earf2026_PCD.xlsx`). The duplicates are **duplicate EAs inside one
GeoPackage**, not duplicate files.

| Check | Result |
|---|---|
| Features / CRS / invalid / empty `region_code` | 297 / EPSG:4326 / 0 / 0 |
| Pairs overlapping > 50 % of the smaller EA | 135 (128 cover ≥ 99 % of the larger) |
| PCD rows with Old Geocode ≠ Geocode | 134; in 129 of them the Old Geocode is another EA that is still delivered |
| Twin pairs that fit "renumbered to the code it collided with" exactly | 117 |
| RETAINED EAs with `hhcount = 0` | 129 of 269 |

Example (Bito, `08603001`): EA `004000` has the same polygon as `001000`, a different `map_uuid`, PCD Old Geocode
`08603001001000` and New EA code `001000`. The counts (124 HH) sit on `004000`; the real `001000` has 0.
`005000`/`006000` repeat this for `002000`/`003000`: the "next free `NNN000`" sequence of `gpkg_manager.py` 985–994.

**Root cause (verified).** Two input records carry the same EA geocode, and the collision rule renumbers the second one
into an invented EA code instead of reporting it. The same recoding shows in the PCD and the Reconciliation Log, so
the Excel writers apply it too. *Still open:* why the inputs have two records per EA (twin polygons in the source
GeoPackage, or two EARF rows with the same new code). Answering that needs the run's inputs, which are not in the folder.

Other paths that can cause duplicates (code-verified, not seen in Malita):
1. **Original:** previous deliverables are read back as geometry sources (all open project polygon layers plus a recursive folder scan; the writer keeps any file whose name contains `pppmm`).
2. **Both:** `find_gpkg_files_in_folder` falls back to *every* .gpkg when none ends in `_latest`.
3. **V2:** a second `<pppmm>_<citymun>` folder can be created when the existing folder is not recognised, for example when the City/Mun name is unknown.
4. The legacy name `*_reconciled_ea2026.gpkg` is only read, never written, by current code.

**Fix direction.** Replace renumbering with a blocking report: list each colliding geocode with both sources and
`map_uuid`s, and write neither twin until it is resolved (see Q5). Refuse any source whose name matches the deliverable pattern (`*_ea2026.gpkg`) or which lives under the export root. Never auto-create a folder when one with the same `pppmm` already exists anywhere under the root. Report duplicate geocodes per City/Mun before writing.

### Invalid geometries
1. **Nothing checks or repairs validity between load and write.** Invalid inputs are copied as-is, and only Output QA (SPA-02) flags them afterwards.
2. **Reprojection to the first layer's CRS is a possible processing source.** Unverified without data.

**Reproduced on real data (Taft, 02623, `C:\Users\Admin\Documents\test`).** One of 32 input EAs, `02623020002000`,
is invalid ("Ring self-intersection at 125.415003, 11.904877"; 1 part, 19 vertices). It reaches `02623_ea2026.gpkg`
unchanged and unflagged; the other 31 are valid in and out, so here the fault comes from the input, not from processing
(cause 1). `makeValid` Structure gives one valid Polygon and Linework one valid polygon, both with 0.000% area change,
on 3.28 and 3.40. Region (`08` on all 32) and duplicates (32 in, 32 out, all `MATCHED_ALL`) are clean for Taft.

**Fix direction.**
- Measure `isGeosValid()` on input and again after transform, so input faults and processing faults can be told apart.
- Repair with `makeValid(Qgis.MakeValidMethod.Structure)`, available in both installed builds. Keep only polygon parts and re-check validity.
- Log the area change per EA. Do not write features above a threshold; list them.
- No silent drops.

## 3. Current vs proposed architecture

**Current:** one script containing UI, orchestration, PyQGIS I/O and pure logic. It reaches into `_coprocessing`
through inheritance and monkeypatching.

**Proposed:** keep the menu script as a thin entry point and move the code, mostly unchanged, into a hidden package.
`_coprocessing` stays as it is unless you approve a shared fix (see Q6).

```
gmd_processing_tools/
  earf_post_processing_v2.py     # TOOL_* metadata + show_dialog() only (menu contract unchanged)
  _earf_v2/                      # leading "_" = not listed as a tool
    config.py                    # constants, deliverable names, output schema, status/flag choices
    geocode.py                   # norm/polygon geocode, _ean6, region resolution   (pure Python)
    readers.py                   # POPCEN / EARF / EA-row readers                    (pure Python + pandas/openpyxl)
    matching.py                  # match_sources, _status                            (pure Python)
    store.py                     # MemoryStore (adapter to the shared writers)
    layers.py                    # PyQGIS source discovery, layer checks, read_ea_frame
    geometry.py                  # validate / repair / area-delta report             (new)
    checks.py                    # pre/post export checks: region, duplicates, geometry, counts (new)
    export.py                    # deliverable job (today's write() inside the dialog), no Qt
    ui/dialog.py, ui/help.py     # Qt only; Worker; HELP_HTML, themes
tests/earf_v2/                   # outside gmd_processing_tools so tests never show up as tools
```

Not proposed: services/repository layers, dependency injection, a switch to `QgsTask`. The existing `QThread`
worker is fine once only file paths and copied features cross the thread boundary.

## 4. Module responsibilities and dependencies

`config ← geocode ← readers, matching ← store ← export ← ui`; `layers, geometry, checks` are used by `export` and `ui`.
- **Pure modules** (`config`, `geocode`, `readers`, `matching`) import no `qgis`, so they can be unit-tested with plain Python.
- **Only `ui/`** imports `qgis.PyQt.QtWidgets`.
- **Only `ui/`** touches `QgsProject` (to turn ticked layers into URIs or feature copies before the worker starts).

## 5. Incremental plan (each step ships alone and is checked against the baseline)

0. **Baseline.** Write a headless harness that runs the current V2 functions on sample data (needs your files). Record feature counts, schema, region codes, validity, CRS, area/extent, files and layers, time and memory.
1. **Move pure code** into `config/geocode/readers/matching` (move only, no logic change) plus unit tests. Update the module-purge lists.
2. **Move PyQGIS helpers and the export job** out of the dialog into `layers.py` / `export.py` (move only).
3. **Thread safety.** Resolve sources on the GUI thread; the worker gets URIs or copied features only.
4. **Region code.** Single resolver, pre-export check (report-only first), post-write check.
5. **Duplicates.** Output-as-input guard at load and export; no auto-create when a `pppmm` folder exists; duplicate-geocode report.
6. **Geometry.** Report-only first, then repair with area-delta logging per Q4.
7. **Performance** (§6).
8. Update the Help tab, `docs/tools/earf_post_processing_v2.md` and the skill; run `check-tool`.

Steps 1–2 change no behaviour. Steps 3–6 each change behaviour and get their own regression test and PR.

**Steps 1–2 result (2026-12-10).**
- **Split:** V2 now lives in `gmd_processing_tools/_earf_v2/` (`config`, `geocode`, `readers`, `matching`, `store`, `layers`, `export`, `ui/dialog`, `ui/help`); the script keeps `TOOL_*` and `show_dialog`.
- **Move-only check:** every original line is still present, apart from imports and section-header comments. The only new code is imports, docstrings and the call `write()` → `export.write_deliverables`.
- **Equivalence:** on Malita, the original and the split code gave identical readers, matched rows, polygon counts and window on QGIS 3.28.15 and 3.40.10. The export wrote all four deliverables.
- **Unit tests:** 16 in `tests/earf_v2/`, passing on both builds.
- **Altavas (real inputs: POPCEN, EARF, EA GeoPackage):** the original and the split code matched on every row on 3.28 and 3.40. The split build ran inside QGIS (plugin zip installed 11:03, export 11:09). Its export matched a headless export of the same inputs in every GeoPackage attribute, every geometry and every Excel cell. The one exception is the `map_uuid` of a split EA (below).
- **New finding:** when two input polygons share a `map_uuid` (the two pieces of a delineated EA), the second gets a random `uuid4` on **every** export. So `map_uuid` / `correspondence_geocode` of `00401013003000` differ between runs, and the deliverable is not reproducible. A deterministic id (for example `uuid5` of the source uuid + geocode) would fix this, but it is a behaviour change and needs approval.
- **Checked, intended rules:** the EARF's split code `003002` delivered as `003000` is PSA Rule D in `compute_recoded_enumeration_areas` (a split EA is appended after the last base EA). EAs `…004000000` and `…012000000` are single-EA barangays (Rule A, and POPCEN lists them as EAs).
- **Own core (decided 2026-12-10: `_coprocessing` is deprecated).** V2 no longer imports `_coprocessing`.
  - **What was copied:** the 8,100 of its 24,200 lines that V2 reaches. `algorithm`, `excel_utils` and the two validators went to `_earf_v2/core/`, `output_qa` too, `database` and `gpkg_manager` went to `_earf_v2/db/`, and `qa_dialog` went to `_earf_v2/ui/`.
  - **How:** the copies are unchanged and keep `_coprocessing`'s folder layout; only unreached functions were left out. An undefined-name check shows the same 4 names as the original, all latent (`f_rec`, `cur`, `conn` in database, `Set` as an annotation).
  - **Verified:** every action, run on Altavas with and without POPCEN, gave identical output before (on `_coprocessing`) and after on QGIS 3.28 and 3.40. That covers the 4 deliverables, the Output Summary (except its "Generated" time), both validation reports and the Review Deliverables QA result.
  - **This answers Q6: fixes go into V2's core only.** The original tool keeps `_coprocessing` until it is retired, and the toolbar button still opens it.
- **Step 3, copied-core clean-up (2026-12-10).** The copied writers carried the old database design, and errors
  were ignored in 26 places. Done, each step checked against a baseline of every action (Taft with and without POPCEN, Malita;
  QGIS 3.28 and 3.40; only the Output Summary's "Generated" time differs):
  - **A. Lookups in memory.** The GeoPackage and MIS writers build their region / province / City/Mun / barangay
    names and GeoPackage metadata from the loaded rows (`_earf_v2/db/lookups.py`). The temp SQLite file and the
    patched `get_default_*_db_path` functions are gone. A missing field now reads as "" instead of emptying the whole lookup
    (the old silent failure behind the missing `region_code`).
  - **C. Dead code.** ~1,050 lines of database set-up, migration and query code V2 never reached are removed
    (including the `cur` / `conn` bug), the import fallback chains that could swap in do-nothing stubs are plain imports,
    `f_rec` is defined. `database.py` 4,225 → ~3,180 lines.
  - **B. Errors reported.** Recode failures, a failed reprojection (the polygon would be written in the wrong CRS) and a
    failed read-back of the exported GeoPackage (the Excel files would silently use other rows) now fail that City/Mun's
    export with a message in the Log and the "Not exported" list. Number-parsing fallbacks (bad count → 0) are unchanged.
  - Not yet: step E (splitting the 300–800-line writers).
- **Step D, behaviour fixes (approved 2026-12-10; Q4, Q5 answered with the recommendations).** In
  `_earf_v2/db/gpkg_manager.py`; every problem goes to `<pppmm>_export_issues.csv` and the Log:
  - **Duplicates (Q5):** a clash that the PSA recode rules cannot resolve is written with its true code and reported
    (`DUPLICATE_EA_GEOCODE`); no invented `NNN000` code, no dropped polygon. The read-back for the Excel files no longer
    drops the second row of a duplicate code (`load_records_from_exported_gpkg`).
  - **Region:** source field (`region_code` / `reg_code` / `regcode`, any case) → matched record → 16-digit geocode →
    POPCEN province; still empty → `NO_REGION_CODE`.
  - **`map_uuid`:** a missing or already-written uuid gets `uuid5(source uuid | ea_geocode | n)`; same inputs, same ids.
  - **Geometry (Q4):** invalid → `makeValid` Structure, polygon parts only; area change ≤ 1 % → repaired
    (`GEOMETRY_REPAIRED`), otherwise original kept (`INVALID_GEOMETRY_NOT_REPAIRED`).
  - **CRS (decided earlier):** output always EPSG:4326 (the first source layer's CRS is no longer kept).
  - A polygon whose barangay is in another City/Mun is still not written, but now listed (`OTHER_CITY_MUN`).
- **Old (`_coprocessing`) vs new (`_earf_v2`), every action, QGIS 3.40; 3.28 gives the same new output:**
  - *Taft, with and without POPCEN:* only `02623020002000` differs, repaired (area change 0.000 %), and Review Deliverables
    SPA-02 goes FAIL → PASS (4 failures instead of 5). Every Excel file and both validation reports are identical.
  - *Taft without `region_code` in the EA layer (Altavas-like):* without POPCEN both builds write 32 empty `region_code`s;
    only the new one lists them (`NO_REGION_CODE` 32). With POPCEN both write `08`.
  - *Malita:* 297 features in both. 38 EAs keep their true code instead of an invented one, leaving 15 duplicate codes,
    all listed; QA FLG-01 / FLG-05 now FAIL (they PASSed only because the codes were invented). Excel row counts are
    unchanged. Household / building numbers differ only in the 11 barangays with a reported duplicate (and the province
    total): the 2024 baseline is joined by EA code, so with twins it is repeated, where the old build attached another
    EA's baseline to the invented code. Neither is right until the codes are fixed; the new build says so.
  - Two runs of the new build give identical output, `map_uuid` included.
- **Extra fix:** `database.py` ~L6126 used Python 3.12-only f-strings, so both EARF tools failed to import on QGIS 3.28. The quotes were changed and the AST is identical to the original. Step 0 still needs the run's inputs.

## 6. Performance opportunities

| Where | Now | Change |
|---|---|---|
| GM 876, 882 | `if r not in list` on dicts, O(n²) | track `id(r)` in sets |
| V2 553, DB 6722, GM 819 | recode computed 3× | compute once at match |
| V2 956 `get_citymun_hierarchy` | full POPCEN scan per call, in loops | one index built at load |
| V2 1121–1128 `city_polygons` | full WKB bytes kept twice per polygon | keep a digest instead |
| V2 1184 → 693 | features → DataFrame → dicts | build dicts directly |
| V2 880 `filter_matched` | re-filter and sort on every page turn | cache per filter set |

## 7. Compatibility risks

- **Module reload.** The new `_earf_v2` package must be added to the purge lists in `__init__.py`, `plugin.unload()` and the script, or Plugin Reloader keeps stale code.
- **Shared writers.** Fixing `gpkg_manager` / `database.py` changes the **original** tool too, which is what the toolbar button opens.
- **Collision rule.** Changing EAN renumbering or dropping (GM 985–994) changes deliverable contents. Needs a business decision (Q5).
- **CRS.** Switching output to EPSG:4326 changes coordinates in the files; keeping the source CRS keeps failing QA SPA-01 (Q1).
- **Region code.** Filling `region_code` where it was empty changes outputs that may already have been delivered.
- **QGIS 3.22.** Untested; `makeValid(method, …)` may not exist there. Raising the minimum to 3.28 is the safe choice (Q7).

## 8. Testing and validation

- **Unit tests** (plain Python): geocode/EAN normalisation, region resolver, `match_sources` statuses, deliverable names, duplicate detection.
- **Integration tests** (headless QGIS via `python-qgis-ltr.bat`, confirmed working on 3.28 and 3.40): memory-layer fixtures with
  - a 16-digit geocode and no POPCEN,
  - `reg_code` / `regcode` fields,
  - a bow-tie polygon,
  - an earlier output in the source folder,
  - the same EA in two files.
- **Regression:** golden comparison of the baseline against each step (§5), using a script that diffs counts, schema, `region_code`, validity, CRS, area/extent and the file list.
- **Repeat runs:** export twice into the same root; expect one folder, one gpkg, and the same contents.
- **In QGIS:** install, load, run, unload and reload the plugin on 3.28 and 3.40 (manual: there is no GUI automation).

## 9. Open questions (answers needed before step 3)

**Answered 2026-12-10:**
- Q1 is **EPSG:4326**.
- Q3/Q8 use `C:\Users\Admin\Documents\Malita (Capital)`. It holds outputs only, so the step 0 baseline also needs that run's inputs.
- Q2 ("same region") is read as `region_code` + `region`, as in the Malita output.
- Q6 ("same") is read as **fix the shared writer**, so both tools benefit.

Q2 and Q6 are interpretations awaiting confirmation. Q4, Q5 and Q7 are still open; **Q5 now decides the duplicate fix**.

1. **CRS:** must `<pppmm>_ea2026.gpkg` be EPSG:4326 (as QA SPA-01 says), or keep the source CRS (as the writer does)?
2. **Region code:** which field name do the EA GeoPackages use (`regcode`, `reg_code`, `region_code`)? Is a 16-digit geocode's prefix authoritative? May region come from the POPCEN province row?
3. **Duplicates:** can you share one example (paths of the duplicate files)? Are they duplicate *files*, or duplicate *EAs* inside one file?
4. **Geometry repair:** auto-repair with an area-change limit (what limit?), or flag only and let staff fix the polygons?
5. **EA collisions:** is renumbering a colliding EA to the next free `NNN000` an intended rule, or a bug?
6. **Scope:** fix only V2 (V2 gets its own GPKG writer; the original is untouched), or fix the shared writer so both tools benefit?
7. **QGIS minimum:** OK to raise `qgisMinimumVersion` to 3.28?
8. **Sample data:** which POPCEN / EARF / EA GeoPackage set (one or two City/Muns) can be used for the baseline?
