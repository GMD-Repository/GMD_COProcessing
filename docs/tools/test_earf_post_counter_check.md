# [TEST] EARF Post Counter-Check

Script: [`gmd_processing_tools/test_earf_post_counter_check.py`](../../gmd_processing_tools/test_earf_post_counter_check.py) ·
Menu: **GMD CO Processing › [TEST] EA Post-Processing › [TEST] EARF Post Counter-Check**

> **Test tool.** It reads the same four files as
> [\[TEST\] EARF Post Inconsistency Checks](test_earf_post_inconsistency_checks.md), with the same readers.

This tool counter-checks the post-processing files *before and after*. It compares the **initial** files in
one folder with the **recent** files in another: every record, every field, and the GeoPackage geometry.
It lists each change. When nothing changed, the files are reported as **Consistent**.

## Inputs

Two folders. Each holds the same four files:

| Kind | Example (Sapa-Sapa) | Compared |
|---|---|---|
| EA GeoPackage | `07010_ea2026.gpkg` | every layer (`sapa_sapa`) |
| PCD EARF | `07010_earf2026_PCD.xlsx` | every sheet (*Final EARF*) |
| Final EARF | `07010_final_earf_sapa_sapa.xlsx` | every sheet (*Final EARF*, *Reconciliation Log*) |
| MIS EARF | `07010_MIS_sapa_sapa.xlsx` | every sheet (*MIS*) |

A file is found by its name: `.gpkg`, or a spreadsheet whose name contains `pcd`, `final` or `mis`. Workbooks
written by the GMD tools (names with *Incons* or *Counter-Check*) are skipped.

## Quick start

1. Choose **1. Initial folder** (the files as they were) and **2. Recent folder** (the files now).
2. The tool finds the four files in each folder by their names. When a folder has several files of one kind,
   the newest is used; the log lists the files compared. The same folder can be used twice. The oldest file of
   each kind is then the initial file (for example, an EARF and its `_fixed` copy).
3. Press **Run Counter-Check**. The upper table has one row per sheet or layer, with the record counts, the
   number of changes and the **Status**: *Consistent* (green) or *Changed* (orange).
4. Click a row to list its changes. Filter them with **Search** or the change list. Double-click a GeoPackage
   change to zoom to the EA (the GeoPackage must be loaded in QGIS).
5. Set **3. Output folder** and press **Export Excel**.

## How it works

```mermaid
flowchart LR
  A[Initial folder] --> F{Find the 4 files<br/>by name}
  B[Recent folder] --> F
  F --> P[Pair each sheet / layer<br/>by name]
  P --> K[Match records<br/>on the geocode]
  K --> D[Compare every field<br/>and the geometry]
  D --> S{Any change?}
  S -->|no| C[Consistent]
  S -->|yes| L[List of changes]
  C --> W["&lt;code&gt;_EARF Counter-Check.xlsx"]
  L --> W
```

1. **Files**: each kind is looked up in both folders. A file missing from one folder is listed as *Missing in
   initial* / *Missing in recent*. Byte-for-byte identical files are noted as *identical file*.
2. **Sheets and layers** of a file pair are matched by name. A sheet or layer in only one file is listed as
   added or removed.
3. **Reading**: the EARF header row (*Prov / Mun / Brgy / EA*, MIS *prv / mun / bgy / ea*) and the
   Reconciliation Log header are found as in the Post Inconsistency Checks. Empty rows and the `(1) (2) …` row
   are dropped. The GeoPackage is read as it is saved in the file, so unsaved edits in QGIS are not included.
4. **Records are matched on the 14-digit geocode**: Prov+Mun+Brgy+EA (the 2024 EA) when the sheet has those
   columns, otherwise its *Geocode* / `ea_geocode` column. A geocode on several rows (an EA split into parts)
   is matched in its order, and its second row shows as *geocode [2]*. Rows with no geocode are matched by
   row number.
5. **GeoPackage**: an EA whose geocode changed but whose shape did not is matched by its geometry. The note
   gives the old and the new geocode.
6. **Values** are compared as trimmed text. Numbers are compared by value (`142` = `142.0`). Blank, *NULL*
   and *nan* are equal. The `fid` fields are row numbers and are not compared.
7. **Geometry** is compared after normalising, so vertex order and start point are ignored. The area is in m²
   (WGS84 ellipsoid).

### Changes listed

| change | Meaning |
|---|---|
| Record added | The record is only in the recent file (its values are listed) |
| Record removed | The record is only in the initial file |
| Field changed | One field has another value (initial and recent value) |
| Geometry changed | The EA's shape changed (initial and recent area, and the difference) |
| Column added / removed | A column (field) is only in one of the files |

Status of a row: *Consistent*, *Changed*, *Missing in initial* / *Missing in recent*, *Sheet added* /
*Sheet removed* (*Layer …* for the GeoPackage), *Same file* (one file chosen for both sides), *Not found*
or *Error* (the note says why).

## Output

`<code>_EARF Counter-Check.xlsx` in the output folder (`<code>` is the city/municipality code of the file
names):

- **Summary**: the two folders, the overall result (*CONSISTENT* or *CHANGED* with the number of changes),
  and one row per sheet / layer with its counts and status. A row with changes links to its sheet.
- One sheet per changed sheet / layer (for example *GPKG sapa_sapa*, *Final Final EARF*, *MIS MIS*). Its
  columns are *change, geocode, name, field, initial value, recent value, initial ref, recent ref, note*.
  The *ref* columns give the Excel row or the GeoPackage fid in each file.

## Troubleshooting

- *A file is not found* (the log shows *(not found)*): its name must contain `pcd`, `final` or `mis` (GeoPackage: `.gpkg`). Otherwise
  rename it, or keep only the files to compare in the folder.
- *Many Record added / removed pairs with the same EA*: the geocode itself was renumbered. In the GeoPackage
  these are matched by geometry, unless the shape changed too.
- *Cannot write the file*: the workbook is open in Excel. Close it and export again.
- The tool needs `test_earf_post_inconsistency_checks.py` in the same folder (it reads the files with it).
