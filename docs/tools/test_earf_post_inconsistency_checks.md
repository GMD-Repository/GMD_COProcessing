# [TEST] EARF Post Inconsistency Checks

Script: [`gmd_processing_tools/test_earf_post_inconsistency_checks.py`](../../gmd_processing_tools/test_earf_post_inconsistency_checks.py) ·
Menu: **GMD CO Processing › [TEST] EA Post-Processing › [TEST] EARF Post Inconsistency Checks**

> **Test tool.** A mirror of [\[TEST\] EARF Inconsistency Checks](test_earf_inconsistency.md) with the
> same checks, run on the post-processing inputs.

This tool runs the EARF inconsistency checks on four inputs: the 2026 EA GeoPackage, the PCD EARF, the Final
EARF and the MIS EARF. The 2024 POPCEN reference is the **Reconciliation Log** sheet of the Final EARF. Where
the template's **Recommended Action** can be automated, the tool also fixes the records. It writes one
workbook per input in the *EA List of Inconsistencies* template:

- `<code>_EA List of Incons (GPKG).xlsx`
- `<code>_EA List of Incons (PCD EARF).xlsx`
- `<code>_EA List of Incons (Final EARF).xlsx`
- `<code>_EA List of Incons (MIS EARF).xlsx`

## Inputs

| # | Input | Example (Sapa-Sapa) | Sheet |
|---|---|---|---|
| 1 | EA GeoPackage (layer) | `07010_ea2026.gpkg` | layer `sapa_sapa` |
| 2 | PCD EARF | `07010_earf2026_PCD.xlsx` | *Final EARF* |
| 3 | Final EARF Sheet | `07010_final_earf_sapa_sapa.xlsx` | *Final EARF* (its *Reconciliation Log* is read too) |
| 4 | MIS EARF Sheet | `07010_MIS_sapa_sapa.xlsx` | *MIS* |

The New EA Code column is *Final Enumeration Area Code* in the EARF sheets. In the GeoPackage it is `new_ean`,
or `ean` when there is no `new_ean` field (`ean` already holds the 2026 code). A check whose column an input lacks is listed as
**n/a** with the reason. For example, the PCD and MIS sheets have no EA Type or Source Year, and the MIS sheet
has no household or building count.

## Quick start

1. Add the EA GeoPackage layer to the QGIS project and choose it in **1. EA GeoPackage (ea2026)** (press
   **Refresh Layers** if it is missing).
2. **2. PCD EARF**, **3. Final EARF Sheet** and **4. MIS EARF Sheet** are files, not layers. The tool searches
   the GeoPackage's folder and fills in the spreadsheet whose name contains `pcd`, `final` or `mis`. Otherwise
   press **Browse…** or type the path, then pick the **Sheet**. The GeoPackage and at least one EARF are required.
3. Press **Run Check**. The upper table lists each check per input (**Workbook** column) with its
   **Frequency**, **Auto-fix** count and **Recommended Action**.
4. Click a check to see its records. Double-click a GeoPackage record to zoom to that EA.
5. Nothing is fixed until you choose. Tick the **Auto-fix** box of each validation_id you want fixed; each input
   is ticked separately. The **Planned Fixes** tab lists the changes of the ticked checks only.
6. Set **5. Output folder**, then press **Export Excel**. This is required before fixing.
7. Press **Apply Selected Fixes**:
   - GeoPackage: the fixes go into the layer's edit session. **Save** (or **Roll Back**) the edits in QGIS.
   - Each EARF: the fixes are saved to `<file name>_fixed.xlsx` in the output folder, which becomes that
     input. The original is not changed.

   The tool then checks again, so only what is left is listed. Export again to record it.

## How it works

```mermaid
flowchart LR
  G[EA GeoPackage layer] --> C{15 checks}
  P2[PCD EARF] --> C
  F[Final EARF] --> C
  M[MIS EARF] --> C
  F -->|Reconciliation Log| R[2024 POPCEN reference]
  R --> C
  C --> P[Planned fixes<br/>Recommended Action]
  P -->|Apply Selected Fixes| GE[GeoPackage edit session]
  P -->|Apply Selected Fixes| EF["EARF _fixed.xlsx copies"]
  C --> W["4 workbooks<br/>Summary + 1 sheet per check + fixes"]
```

1. **GeoPackage**: features are read with their attributes and a key of the normalized geometry (for
   `dup_geom`). Unsaved edits are included. `geocode` is
   the final code, made of the barangay code plus `new_ean`. The 2024 code is the barangay code plus `ean`.
2. **EARF sheets**: each file is read directly. The tool finds the *Prov / Mun / Brgy / EA* header (MIS:
   *prv / mun / bgy / ea*) and skips the `(2) (3) …` row. Only EA rows are checked: a name that starts with *EA*,
   or ends with *- EA 001000* (MIS). Province, city and barangay names
   come from the title rows. The 2024 code is Prov+Mun+Brgy+EA. The final code uses the New EA Code in
   place of EA when that code is filled.
3. **Reconciliation Log** (Final EARF): the 2024 POPCEN worksheet. Rows above EA level are dropped. The
   *EA Subject for Delineation / Merging* flags are kept, and so are the 2026 codes each 2024 EA became
   (*New Enumeration Area Code*).
4. All checks run as whole-column pandas operations.
5. **Fixes** are planned on a copy of the data (nothing is changed until **Apply Selected Fixes**), in the order below.

| validation_id | Rule | Automatic fix |
|---|---|---|
| `dup_ea` | Two or more records whose attributes are all identical. Only `fid` and the Excel row number are ignored | The first record is kept; the copies are deleted |
| `dup_geom` | GPKG workbook only: two or more EAs with the same geometry, even if their attributes differ. Vertex order and start point are ignored | The first EA is kept; the others are deleted (check their attributes before saving) |
| `dup_new_ean` | The same New EA Code value on two or more records in one barangay. Merged EAs are excepted | The first record keeps the code; the others are renumbered (EADM rule) |
| `missing_geo` | GPKG workbook only: 2024 EAs of the Reconciliation Log not in the GeoPackage (only its city/muns). An EA counts as present when its 2024 geocode or any 2026 code it became is found (EA 000000 delineated into 001000 and 002000). EAs the GeoPackage marks **Merged** are not missing | Flag only (list) |
| `earf_missing_geo` | Each EARF workbook: the same, for that EARF sheet | Flag only (list) |
| `inv_ea_type` | EA Type is something other than Retained, Delineated or Merged | Set to **Retained** |
| `inv_hhcount` | Household count equals building count. In the EARF workbooks the Geocode is Prov+Mun+Brgy+New EA Code (or EA when blank) | Flag only (no building-point input) |
| `inv_new_ean` | New EA Code is not 6 digits | Flag only |
| `inv_sy` | Retained must be 2024; Delineated and Merged must be 2026 | Source Year set from the EA Type |
| `null_ea_count` | EA count is blank. In the EARF, only the first row of each 2024 EA is checked | Flag only |
| `null_ea_type` | EA Type is blank | Flag only |
| `null_hhcount` | Household count is blank | Flag only |
| `null_new_ean` | A Delineated or Merged EA has no New EA Code | Delineated: renumbered (EADM rule). Merged: flag only |
| `null_remarks` | Reads the inputs together: the Reconciliation Log marks the EA for delineation or merging, but it is Retained with **no** remarks in the GeoPackage, **or** Retained **with** remarks in an EARF (an EARF row with no remarks is not flagged). Listed in every workbook that has EA Type; the remarks column names the file(s) and the reason | Flag only |
| `null_sy` | Source Year is blank | Source Year set from the EA Type |

Only the ticked validation_ids are fixed. They run in this order: `dup_ea` → `dup_geom` → `inv_ea_type` → `inv_sy` /
`null_sy` → `null_new_ean` → `dup_new_ean`. Each fix works on the result of
the ticked fixes before it. For example, an invalid EA Type fixed to Retained then gets Source Year 2024, but
only when `inv_ea_type` is ticked too. The **Auto-fix** count assumes the checks above it are also fixed; the
**Planned Fixes** tab shows what will really change.

### Rules used by the fixes

- **EA Type** is written the way the file writes its types (`RETAINED` or `Retained`).
- **Source Year**: Retained = 2024, Delineated / Merged = 2026. A blank EA Type is left flagged.
- **EADM renumbering**: an EA keeps its own (mother) code when that code is free in the barangay. Otherwise it
  gets the next EA number after the highest one in the barangay, followed by the mother's 3 digits. For
  example, mother `005000` with last EA `009000` gives `010005`. A barangay's single EA `000000` splits into
  `001000`, `002000`, and so on. In the GeoPackage, `geocode` is updated to barangay + New EA Code. A repeated
  code on an identical copy of another record is not renumbered: it is a `dup_ea` case, so tick `dup_ea` to
  delete the copy.
- The GeoPackage and each EARF are fixed separately. Check that renumbered codes agree in all of them.

## Output

Each workbook has:

- A **Summary** sheet with each check's frequency and Recommended Action, with links to the check sheets. Its
  remarks column says how many records were (or will be) fixed automatically, *not fixed automatically* when the check was not ticked, or *flag only*.
- One sheet per check that found something.
- A **fixes** sheet listing every automatic change, with the old value, the new value and an explanation.

If you export after **Apply Selected Fixes**, the frequencies show what is left and the fixes are listed as *fixed*.

### New EA Code remarks

On the `null_new_ean`, `dup_new_ean` and `inv_new_ean` sheets (and in the results table), each record's remarks
say what happened to it:

- *TO BE FIXED* (before applying) or *FIXED* (after), with the old and the new New EA Code and the EADM
  explanation. For example: *FIXED: new_ean (blank) -> 008007 (EADM: next EA number after the barangay's last
  EA (007) is 008, followed by the mother EA 007 = 008007)*.
- Or why it is not fixed: the check was not ticked; it is a Merged EA (no numbering rule); `inv_new_ean` is flag
  only (renumber manually); it is an identical copy (`dup_ea`); or *kept*, for the first record of a repeated code.

Exported after **Apply Selected Fixes**, these sheets still list the fixed records (marked *FIXED*) above the
ones that are left.

Checks that find no inconsistency are left out of the results table and of the exported workbooks. A check
that could not run (for example, no Reconciliation Log, or a column the input lacks) is still listed on the Summary as *Not checked*.

## Troubleshooting

- *no 'Prov / Mun / Brgy / EA' header row found*: the wrong sheet is loaded.
- *the layer has no 'geocode' field*: the chosen layer is not an ea2026 layer.
- *Cannot write the file*: the workbook is open in Excel. Close it and export again.
- *Not checked: no Reconciliation Log sheet in the Final EARF*: the missing-geocode checks and `null_remarks`
  need the Final EARF workbook with its Reconciliation Log sheet.
- *only .xlsx / .xlsm EARF files can be fixed*: save the EARF as .xlsx first.
- GeoPackage fixes are lost if the layer edits are rolled back or QGIS is closed without saving.
