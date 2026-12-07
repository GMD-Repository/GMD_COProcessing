# EA Attribute Validator

**Script:** [`gmd_processing_tools/ea_attribute_validator.py`](../../gmd_processing_tools/ea_attribute_validator.py)
**Menu:** GMD CO Processing › EA Tools › EA Attribute Validator

Checks the attribute fields of the EA layers loaded in QGIS against the **correct EA fields coded in the script**
(`EXPECTED_FIELDS`) and lists every
inconsistent field in a scratch layer. Nothing is edited or moved.
It opens as a standard QGIS Processing dialog; the right-hand panel of the dialog holds its help.

---

## Quick start

1. Load the EA GeoPackages to check.
2. **EA layer(s) to check** — tick the layers (Select All works).
3. **Strict field order (same order as the correct fields)** — on by default.
4. Click **Run**.

When it ends, a message says either **All layer(s) are consistent with the correct EA fields** (the output layer is
empty) or **NOT CONSISTENT** with the names of the layers that failed.

---

## How it works

```mermaid
flowchart LR
    T[EXPECTED_FIELDS in the script] --> E[Expected fields]
    L[Ticked EA layers] --> F[Fields of each layer]
    E --> C{Same fields?}
    F --> C
    C -- yes --> OK[Consistent]
    C -- no --> R[Rows in EA Attribute Inconsistencies]
    OK --> M[Message box]
    R --> M
```

1. **Expected fields**, in order: `map_uuid`, `geocode`, `region`, `province`, `city_mun`, `barangay`,
   `ean`, `name`, `code`, `hhcount`, `bldgcount`, `sy`, `new_ean`, `hh_count`, `bldg_count`, `ea_type`,
   `eacount`, `remarks`. To change them, edit `EXPECTED_FIELDS` at the top of the script.
2. Each ticked layer's fields (ignoring `fid`, `geom`, `geometry`, `geom_point`, `shape`, `globalid`) are
   compared with them:
   - **Missing** — an expected field the layer does not have.
   - **Extra** — a field the layer has that is not an expected field.
   - **Wrong order** — with strict order on and no missing/extra fields, each field whose position differs.
3. A layer with no issue is **consistent**.

---

## Outputs

**EA Attribute Inconsistencies** (scratch table, no geometry) — one row per inconsistent field:

| Field | Meaning |
|-------|---------|
| layer | layer name |
| source | file path of the layer |
| field | field name |
| issue | Missing / Extra / Wrong order |
| expected_pos | position in the expected fields (1 = first) |
| found_pos | position in the layer |

Empty when every layer is consistent. Right-click › **Make Permanent** to keep it.

---

## Troubleshooting

| Message | Fix |
|---------|-----|
| Tick at least one EA layer to check. | Tick layers in **EA layer(s) to check**. |
| Every field shows Wrong order | Untick **Strict field order** if only the field names matter. |
