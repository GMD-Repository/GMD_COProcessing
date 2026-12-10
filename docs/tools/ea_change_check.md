# EA Change Check (Old vs New)

Script: [`gmd_processing_tools/ea_change_check.py`](../../gmd_processing_tools/ea_change_check.py) ·
Menu: **GMD CO Processing › EA Tools › EA Change Check (Old vs New)**

This tool compares the **old** EA layers with the **new** EA layers and lists every change between them:
EAs that were *multiplied* (more features with the same geocode), *decreased*, *removed* or *added*,
geometries that became *invalid*, *empty* or *multipart*, vertices with *invalid coordinates*, duplicated shapes, area changes and attribute
changes. Use it after editing EAs, to see that only the intended changes were made.

## Inputs

| Input | What to tick |
|---|---|
| **1. Old EA layers** | The EAs as they were (before editing, or a copy saved before the work) |
| **2. New EA layers** | The EAs now (after editing) |
| **3. Options** | **Minimum area change (m²)** (default 1), **Compare attributes**, **List shape-only changes** |
| **4. Output folder** | Where **Export Excel** writes the workbook (default: Downloads) |

Both lists show the project's polygon layers. The ticked layers of each list are merged, so a whole province
(one layer per city / municipality) can be compared in one go. A layer without an EA geocode field is greyed
out; a layer ticked in one list is greyed out in the other.

## Quick start

1. Load the old and the new EA layers in QGIS.
2. Tick the old layer(s) in **1. Old EA layers** and the new layer(s) in **2. New EA layers**. Click anywhere
   on a row to tick it. **Select All** ticks every EA layer not ticked in the other list; **Clear** unticks all.
3. Adjust **3. Options** if needed and press **Compare**.
4. The upper table compares the totals (**Old**, **New**, **Difference**). The lower table lists each change,
   problems first. Filter it with **Search** and **Show**.
5. Double-click a change to select and zoom to the EA (the new EA; the old one when it was removed).
6. Press **Add Changes Layer** for a map layer of the changed EAs, or **Export Excel** for the workbook.

## How it works

```mermaid
flowchart LR
  A[Old EA layers] --> R[Read and merge<br/>each list]
  B[New EA layers] --> R
  R --> K[Group features<br/>by EA geocode]
  K --> C{Same feature count<br/>per geocode?}
  C -->|no| M[Multiplied / Decreased /<br/>Removed / Added]
  C -->|yes| P[Pair: same shape first,<br/>then feature order]
  P --> G[Compare geometry,<br/>area and attributes]
  K --> V[Validity, empty,<br/>multipart, duplicates]
  M --> L[List of changes]
  G --> L
  V --> L
  L --> X["Changes layer / &lt;code&gt;_EA Change Check.xlsx"]
```

1. **Key**: each feature's EA geocode is read from `ea_geocode`, `geocode`, `psgc_ea` or `ea_psgc` (the first
   field found); without one, from `bgy_geocode` + `ean`. A new feature without a geocode is listed as
   *No geocode*.
2. **Count per geocode**: a geocode only in the old layers is *Removed*, only in the new *Added*. More features
   in the new is *Multiplied*, fewer is *Decreased* (with the old and new counts and total areas).
3. **Pairing**: when the count is the same, the features are paired: same shape first, then in feature order.
4. **Geometry**: compared in the CRS of the first old layer (other layers are transformed), snapped to a 1 mm
   grid (1e-8 degree in a geographic CRS), with vertex order and start point ignored. An area difference of at
   least the **Minimum area change** is *Area changed*; a smaller one is *Shape changed*. Areas are
   ellipsoidal (WGS 84), in m².
5. **Validity**: checked by GEOS on each layer's own geometry. The note gives the reason
   (e.g. *Self-intersection*).
6. **Coordinates**: every vertex of a new EA must be a number and, converted to lon / lat, lie inside the
   Philippines (lon 114–127.5, lat 4–21.5). Otherwise the EA is listed as *Invalid coordinates*; the note
   gives the number of such vertices and the first one (in the layer's own CRS), and says when the old EA had
   them too.
7. **Attributes**: fields in both layers are compared as trimmed text, numbers by value (`142` = `142.0`);
   blank and NULL are the same. `fid`, `_fid`, `ogc_fid`, `objectid` and `fid_1` are not compared. A field in
   only one side is listed once as *Field added* / *Field removed*.
8. **Duplicates**: new features with exactly the same shape, more often than in the old layers.

### Changes listed

| Change | Severity | Meaning |
|---|---|---|
| Removed | Problem | The EA geocode is in the old layers but not in the new layers |
| Multiplied | Problem | The new layers have more features with this geocode than the old (e.g. 1 → 3) |
| Invalid geometry | Problem | The new EA's geometry is invalid; the old one was valid (or the EA is new) |
| Invalid coordinates | Problem | A vertex of the new EA is not a number or lies outside the Philippines (e.g. at 0,0, X and Y swapped, or a wrong CRS) |
| Empty geometry | Problem | The new EA has no geometry; the old one had |
| Duplicate geometry | Problem | Several new features have exactly the same shape (more than in the old) |
| No geocode | Problem | A new feature has no EA geocode, so it cannot be matched |
| Added | Review | The EA geocode is only in the new layers |
| Decreased | Review | The new layers have fewer features with this geocode than the old (e.g. 3 → 1) |
| Became multipart | Review | The new EA has several parts; the old one had one |
| Area changed | Review | The EA's area changed by at least the minimum area change |
| Attribute changed | Review | A field of the EA has another value |
| Field added | Review | A field is only in the new layers |
| Field removed | Review | A field is only in the old layers |
| Still invalid | Info | The geometry is invalid in both the old and the new EA |
| Geometry fixed | Info | The old geometry was invalid; the new one is valid |
| Shape changed | Info | Vertices moved but the area changed by less than the minimum area change |

**Problem** (red) is very likely a mistake; **Review** (yellow) should be checked as intended; **Info** (blue)
is for information.

The totals table compares: Features, EA geocodes, Invalid geometries, Invalid coordinates, Empty geometries, Multipart EAs,
Features without geocode and Total area (m²).

## Output

- **Add Changes Layer**: a memory layer *EA changes*, one feature per changed EA (the new geometry; the old
  one for removed EAs), coloured by change. Fields: `change`, `severity`, `geocode`, `name`, `field`,
  `old_value`, `new_value`, `note`, `source`.
- **Export Excel**: `<citymun code>_EA Change Check.xlsx` (or `EA_EA Change Check.xlsx` when the EAs span
  several cities / municipalities) with a **Summary** sheet (the layers, the totals and the count of each
  change) and a **Changes** sheet (one row per change, with filters). Columns: Change, Severity, Geocode,
  Name, Field, Old value, New value, Note, Old feature, New feature.

## Troubleshooting

- **A layer is greyed out**: it has no EA geocode field (see *How it works*), or it is ticked in the other list.
- **Many *Shape changed* rows with an area change near 0**: vertices moved very slightly (e.g. after matching
  vertices or reprojecting). Untick **List shape-only changes**.
- **Many *Removed* / *Added* pairs**: the EAs were renumbered, or the old and new layers use different geocode
  fields.
- ***Invalid coordinates* on every EA of a layer**: the layer probably has the wrong CRS set (e.g. UTM
  coordinates in a layer marked EPSG:4326). Check the layer's CRS in its properties.
- **Cannot write the file**: the workbook is open in Excel. Close it and export again.
- Unsaved edits in a layer are included (the layer is read as it is in QGIS).
