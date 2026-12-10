r"""[TEST] EARF Post Counter-Check — compares the content of the post-processing files of two folders (the
initial files and the recent files) and lists every change, or reports that they are still consistent.

Inputs: two folders, each holding the same four files as [TEST] EARF Post Inconsistency Checks:
  EA GeoPackage            <citymun>_ea2026.gpkg (every layer)
  PCD EARF                 <citymun>_earf2026_PCD.xlsx (every sheet)
  Final EARF               <citymun>_final_earf_<name>.xlsx (every sheet: Final EARF + Reconciliation Log)
  MIS EARF                 <citymun>_MIS_<name>.xlsx (every sheet)
The files are found by name in each folder (the newest file of each kind); any of them can be changed in the
window. The same folder can be used twice (e.g. the original and its _fixed copy).

Matching (record = GeoPackage feature or spreadsheet row):
  key       the 14-digit geocode: Prov+Mun+Brgy+EA (2024 EA) when the sheet has those columns, else its
            Geocode / ea_geocode column; a geocode repeated in a sheet (split rows) is matched by its order.
            Rows without a geocode are matched by row number.
  GeoPackage an EA whose geocode changed but whose geometry did not is matched by its geometry.
Changes listed:
  Record added / removed, Field changed (initial and recent value), Geometry changed (with the area),
  Column added / removed, Sheet / layer added / removed, file missing in one folder.
Values are compared as trimmed text; numbers are equal when their values are (142 = 142.0). The fid /
row-number fields are not compared.

The readers (header-row detection, value cleaning) come from test_earf_post_inconsistency_checks.py, so both
tools read the files the same way. The engine (everything above the "window" section) has no Qt code.
"""
# Menu / panel entry (read by the GMD CO Processing plugin)
TOOL_NAME = "[TEST] EARF Post Counter-Check"
TOOL_GROUP = "[TEST] EA Post-Processing"
TOOL_ICON = "icons/earf_inconsistency.svg"

import hashlib
import importlib.util
import os
import re
import sys
import time
import traceback
from datetime import datetime

import pandas as pd


def _openpyxl_without_lxml():
    """Make openpyxl write XML with the standard library, never lxml.

    Inside QGIS, lxml's libxml2 clashes with the one QGIS/GDAL load: openpyxl's Workbook()/save then
    crashes QGIS outright (Windows access violation in xmlDictReference). OPENPYXL_LXML=False covers a
    first import; when another plugin already imported openpyxl with lxml, its modules are dropped so
    the next import rebuilds them on xml.etree (openpyxl fixes lxml-or-not at import, in many modules).
    """
    os.environ["OPENPYXL_LXML"] = "False"
    oxml = sys.modules.get("openpyxl.xml")
    if oxml is not None and getattr(oxml, "LXML", False):
        for name in [n for n in sys.modules if n == "openpyxl" or n.startswith("openpyxl.")]:
            del sys.modules[name]


_openpyxl_without_lxml()

ENGINE_FILE = "test_earf_post_inconsistency_checks.py"


def _load_engine():
    """The readers of [TEST] EARF Post Inconsistency Checks, loaded without opening its window."""
    here = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
    path = os.path.join(here, ENGINE_FILE)
    if not os.path.isfile(path):
        raise ImportError(f"{ENGINE_FILE} is missing from {here}; this tool reads the files with it.")
    old = os.environ.get("EA_INCONS_NO_DIALOG")
    os.environ["EA_INCONS_NO_DIALOG"] = "1"
    try:
        spec = importlib.util.spec_from_file_location("_earf_post_counter_check_engine", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        if old is None:
            os.environ.pop("EA_INCONS_NO_DIALOG", None)
        else:
            os.environ["EA_INCONS_NO_DIALOG"] = old
    return mod


E = _load_engine()

# ═════════════════════════════ configuration ═════════════════════════════
# (key, label, short label for sheet names, file-name pattern)
ROLES = [
    ("gpkg", "EA GeoPackage", "GPKG", re.compile(r"\.gpkg$", re.I)),
    ("pcd", "PCD EARF", "PCD", re.compile(r"pcd", re.I)),
    ("final", "Final EARF", "Final", re.compile(r"final", re.I)),
    ("mis", "MIS EARF", "MIS", re.compile(r"(^|[^a-z])mis([^a-z]|$)", re.I)),
]
ROLE_LABEL = {r[0]: r[1] for r in ROLES}
ROLE_SHORT = {r[0]: r[2] for r in ROLES}
# workbooks written by the GMD tools are never inputs
OUTPUT_NAMES = re.compile(r"incons|counter.?check|comparison", re.I)
SKIP_FIELDS = {"fid", "_fid", "ogc_fid", "geom", "geometry"}   # row / feature numbers: not compared
CHANGE_COLS = ["change", "geocode", "name", "field", "initial value", "recent value", "initial ref",
               "recent ref", "note"]
CHANGE_TYPES = ("Record added", "Record removed", "Field changed", "Geometry changed", "Column added",
                "Column removed")


# ═════════════════════════════ finding the files ═════════════════════════════
def find_files(folder):
    """{role: [paths, best first]} of one folder: the newest file of each kind first
    (GeoPackage: a name with ea2026 first)."""
    out = {r[0]: [] for r in ROLES}
    if not folder or not os.path.isdir(folder):
        return out
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    folder = os.path.normpath(folder)
    files = [os.path.join(folder, n) for n in names
             if not n.startswith("~$") and not OUTPUT_NAMES.search(n)
             and os.path.isfile(os.path.join(folder, n))]
    for role, _, _, pat in ROLES:
        if role == "gpkg":
            hits = [f for f in files if pat.search(f)]
            hits.sort(key=lambda f: (bool(re.search(r"ea_?2026", os.path.basename(f), re.I)),
                                     os.path.getmtime(f)), reverse=True)
        else:
            hits = [f for f in files if f.lower().endswith(E.SPREADSHEET_EXT) and pat.search(os.path.basename(f))]
            hits.sort(key=os.path.getmtime, reverse=True)
        out[role] = hits
    return out


def folder_pairs(folder_a, folder_b):
    """{role: (initial path or None, recent path or None)}: the newest file of each kind in each folder.
    The same folder twice: the oldest file of a kind is the initial one, the newest the recent one."""
    found_a, found_b = find_files(folder_a), find_files(folder_b)
    same = bool(folder_a and folder_b) and         os.path.normcase(os.path.abspath(folder_a)) == os.path.normcase(os.path.abspath(folder_b))
    pairs = {}
    for role, *_ in ROLES:
        a, b = found_a[role], found_b[role]
        first = (min(a, key=os.path.getmtime) if same and len(a) > 1 else a[0]) if a else None
        pairs[role] = (first, b[0] if b else None)
    return pairs


def file_md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def output_prefix(paths):
    """City/mun code from the file names ('07010_...'), else 'EARF'."""
    codes = {m.group(1) for p in paths if p for m in [re.match(r"(\d{5})_", os.path.basename(p))] if m}
    return codes.pop() if len(codes) == 1 else "EARF"


# ═════════════════════════════ reading ═════════════════════════════
def _col_ids(names):
    """Column name -> comparison id (normalised; a repeated name gets #2, #3 …)."""
    ids, seen = {}, {}
    for c in names:
        n = E.norm(c) or str(c)
        seen[n] = seen.get(n, 0) + 1
        ids[n if seen[n] == 1 else f"{n}#{seen[n]}"] = c
    return ids


def _display(name):
    return re.sub(r"\s+", " ", str(name)).strip()


def _keyed(vals, base, refs, names):
    """Index the rows by geocode + order of the geocode (rows without one: by row number)."""
    base = base.fillna("")
    occ = base.groupby(base).cumcount() + 1
    has = base != ""
    key = (base + "#" + occ.astype(str)).where(has, "@" + refs)
    vals = vals.copy()
    vals["_label"] = base.where(occ == 1, base + " [" + occ.astype(str) + "]").where(has, "(" + refs + ")")
    vals["_name"] = names
    vals["_ref"] = refs
    vals.index = key.values
    return vals


def _geocode_base(vals):
    """14-digit key of each row: Prov+Mun+Brgy+EA when the sheet has them, else its geocode column."""
    keys = list(vals.columns)
    base = pd.Series("", index=vals.index)
    parts = [E.pick(keys, *c) for c in (("prov", "prv", "province_code"), ("mun", "city_mun_code"),
                                        ("brgy", "bgy", "barangay_code"), ("ea", "ean"))]
    if all(parts):
        comp = (E.code(vals[parts[0]], 3) + E.code(vals[parts[1]], 2) + E.code(vals[parts[2]], 3)
                + E.code(vals[parts[3]], 6))
        base = comp.where(comp.str.fullmatch(r"\d{14}"), "")
    gcol = E.pick(keys, "geocode", "ea_geocode", "psgc_ea")
    if gcol:
        g = vals[gcol].str.replace(r"\D", "", regex=True)
        base = base.where(base != "", g.where(g.str.len() == 14, ""))
    return base


def read_table(path, sheet=None):
    """One spreadsheet sheet -> (rows indexed by key, {comparison id: column name})."""
    raw = E.read_sheet_raw(path, sheet)
    if raw.empty:
        return pd.DataFrame(columns=["_label", "_name", "_ref"]), {}
    h = None
    for req in (E.EARF_HEADER, ["province_code", "barangay_code"], ["geocode"]):
        h = E.find_header(raw, req)
        if h is not None:
            break
    if h is None:   # a sheet in no known layout: its first row with two or more values
        filled = raw.notna().sum(axis=1)
        h = int((filled >= 2).values.argmax()) if (filled >= 2).any() else 0
    df = E.frame_from(raw, h, fallback_idx=h - 1 if h > 0 else None)
    ids = _col_ids([c for c in df.columns if c != "_row"])
    vals = pd.DataFrame({i: E.clean(df[c]) for i, c in ids.items()}, index=df.index)
    blank = vals == ""
    numbered = vals.apply(lambda s: s.str.fullmatch(r"\(\d+\)")).fillna(False).astype(bool) | blank
    vals = vals[~blank.all(axis=1) & ~numbered.all(axis=1)]   # empty rows and the '(1) (2) …' row
    refs = "row " + df.loc[vals.index, "_row"].astype(str)
    ncol = E.pick(list(ids), contains=["province_city", "areaname", "geographic_name", "name"])
    names = vals[ncol] if ncol else pd.Series("", index=vals.index)
    return _keyed(vals, _geocode_base(vals), refs, names), ids


def sheet_names(path):
    if path.lower().endswith(".csv"):
        return [None]
    with pd.ExcelFile(path) as book:
        return list(book.sheet_names)


def gpkg_layer_names(path):
    import warnings
    from osgeo import ogr
    with warnings.catch_warnings():   # GDAL's FutureWarning about UseExceptions
        warnings.simplefilter("ignore", FutureWarning)
        ds = ogr.Open(path, 0)
    if ds is None:
        raise ValueError(f"cannot open {path}")
    try:
        return [ds.GetLayerByIndex(i).GetName() for i in range(ds.GetLayerCount())]
    finally:
        ds = None


def read_gpkg_layer(path, layername):
    """One GeoPackage layer (as saved in the file) -> (rows indexed by key, {comparison id: field})."""
    from qgis.core import QgsDistanceArea, QgsGeometry, QgsProject, QgsVectorLayer
    lyr = QgsVectorLayer(f"{path}|layername={layername}", layername, "ogr")
    if not lyr.isValid():
        raise ValueError(f"cannot open layer '{layername}' of {os.path.basename(path)}")
    da = QgsDistanceArea()
    da.setSourceCrs(lyr.crs(), QgsProject.instance().transformContext())
    da.setEllipsoid("WGS84")
    names = lyr.fields().names()
    rows = []
    for f in lyr.getFeatures():
        d = dict(zip(names, f.attributes()))
        gkey, area = "", None
        if f.hasGeometry() and not f.geometry().isEmpty():
            g = QgsGeometry(f.geometry())
            area = da.measureArea(g)
            g.normalize()   # same shape, other vertex order / start point -> same key
            gkey = hashlib.md5(bytes(g.asWkb())).hexdigest()
        d["_fidv"], d["_geom"], d["_area"] = f.id(), gkey, area
        rows.append(d)
    del lyr
    df = pd.DataFrame(rows, columns=names + ["_fidv", "_geom", "_area"]).sort_values("_fidv", kind="stable")
    ids = _col_ids(names)
    vals = pd.DataFrame({i: E.clean(df[c]) for i, c in ids.items()}, index=df.index)
    cmap = E.gpkg_colmap(names)
    gfield = cmap["geocode"]
    base = pd.Series("", index=vals.index)
    if gfield:
        g = vals[E.norm(gfield)].str.replace(r"\D", "", regex=True)
        base = g.where(g.str.len() == 14, "")
    if not base.ne("").any():
        base = _geocode_base(vals)
    bgy = vals[E.norm(cmap["barangay"])] if cmap["barangay"] else pd.Series("", index=vals.index)
    ean = vals[E.norm(cmap["ean"])] if cmap["ean"] else pd.Series("", index=vals.index)
    names_s = (bgy + " - EA " + ean).where(ean != "", bgy)
    refs = "fid " + df["_fidv"].astype(str)
    out = _keyed(vals, base, refs, names_s)
    out["_fid"] = df["_fidv"].values
    out["_geom"] = df["_geom"].values
    out["_area"] = df["_area"].values
    return out, ids


# ═════════════════════════════ comparing ═════════════════════════════
def _same(a, b):
    """Equal text, or equal numbers (142 = 142.0 = 142.00)."""
    eq = a == b
    na, nb = pd.to_numeric(a, errors="coerce"), pd.to_numeric(b, errors="coerce")
    return eq | (na.notna() & nb.notna() & ((na - nb).abs() <= 1e-9))


def _summary(row, cols):
    s = "; ".join(f"{_display(c)}: {row[i]}" for i, c in cols.items()
                  if E.norm(c) not in SKIP_FIELDS and row.get(i, "") != "")
    return s if len(s) <= 300 else s[:297] + "…"


def _area_text(v):
    return "" if v is None or pd.isna(v) else f"area {v:,.2f} m²"


def diff_tables(a, cols_a, b, cols_b):
    """Changes from table a (initial) to table b (recent) -> (changes DataFrame, counts)."""
    out = []

    def add(change, ra=None, rb=None, field="", va="", vb="", note=""):
        r = rb if rb is not None else ra
        out.append({"change": change, "geocode": r["_label"] if r is not None else "",
                    "name": r["_name"] if r is not None else "", "field": field,
                    "initial value": va, "recent value": vb,
                    "initial ref": ra["_ref"] if ra is not None else "",
                    "recent ref": rb["_ref"] if rb is not None else "", "note": note,
                    "_fid_a": ra.get("_fid") if ra is not None else None,
                    "_fid_b": rb.get("_fid") if rb is not None else None})

    for i in cols_a:
        if i not in cols_b:
            add("Column removed", field=_display(cols_a[i]))
    for i in cols_b:
        if i not in cols_a:
            add("Column added", field=_display(cols_b[i]))

    # GeoPackage: a geocode that changed while the geometry did not is the same EA
    notes = {}
    if "_geom" in a.columns and "_geom" in b.columns:
        rem = a[~a.index.isin(b.index)]
        new = b[~b.index.isin(a.index)]
        ga, gb = rem["_geom"][rem["_geom"] != ""], new["_geom"][new["_geom"] != ""]
        ca, cb = ga.value_counts(), gb.value_counts()
        rename = {}
        for k, g in ga.items():
            if ca[g] == 1 and cb.get(g, 0) == 1:
                kb = gb.index[gb == g][0]
                rename[k] = kb
                notes[kb] = f"matched by geometry: geocode {a.at[k, '_label']} -> {b.at[kb, '_label']}"
        if rename:
            a = a.rename(index=rename)

    removed = a.index[~a.index.isin(b.index)]
    added = b.index[~b.index.isin(a.index)]
    both = b.index[b.index.isin(a.index)]
    for k in removed:
        add("Record removed", ra=a.loc[k], va=_summary(a.loc[k], cols_a))
    for k in added:
        add("Record added", rb=b.loc[k], vb=_summary(b.loc[k], cols_b))

    changed_keys = set()
    common = [i for i in cols_b if i in cols_a and E.norm(cols_b[i]) not in SKIP_FIELDS]
    if len(both):
        A, B = a.loc[both], b.loc[both]
        for i in common:
            diff = ~_same(A[i], B[i])
            for k in both[diff.values]:
                changed_keys.add(k)
                add("Field changed", ra=A.loc[k], rb=B.loc[k], field=_display(cols_b[i]),
                    va=A.at[k, i], vb=B.at[k, i], note=notes.get(k, ""))
        if "_geom" in A.columns and "_geom" in B.columns:
            diff = A["_geom"] != B["_geom"]
            for k in both[diff.values]:
                changed_keys.add(k)
                aa, ab = A.at[k, "_area"], B.at[k, "_area"]
                vb = _area_text(ab)
                if vb and _area_text(aa):
                    vb += f" ({ab - aa:+,.2f} m²)"
                add("Geometry changed", ra=A.loc[k], rb=B.loc[k], field="geometry", va=_area_text(aa), vb=vb,
                    note=notes.get(k, ""))
    ch = pd.DataFrame(out, columns=CHANGE_COLS + ["_fid_a", "_fid_b"])
    counts = {"initial": len(a), "recent": len(b), "added": len(added), "removed": len(removed),
              "modified": len(changed_keys), "fields": int((ch["change"] == "Field changed").sum()),
              "geometry": int((ch["change"] == "Geometry changed").sum()),
              "columns": int(ch["change"].isin(("Column added", "Column removed")).sum())}
    return ch, counts


def _item(role, path_a, path_b, part, status, note="", counts=None, changes=None, kind=""):
    c = counts or {}
    return {"role": role, "file_a": path_a or "", "file_b": path_b or "", "part": part or "", "kind": kind,
            "status": status, "note": note,
            **{k: c.get(k) for k in ("initial", "recent", "added", "removed", "modified", "fields",
                                     "geometry", "columns")},
            "changes": changes if changes is not None else pd.DataFrame(columns=CHANGE_COLS)}


def total_changes(item):
    return len(item["changes"])


def compare_pair(role, path_a, path_b, step=print):
    """Every sheet (or GeoPackage layer) of one file pair -> list of items."""
    if not path_a and not path_b:
        return [_item(role, None, None, "", "Not found", "no file of this kind in either folder")]
    if not path_b:
        return [_item(role, path_a, None, "", "Missing in recent", "the recent folder has no file of this kind")]
    if not path_a:
        return [_item(role, None, path_b, "", "Missing in initial", "the initial folder has no file of this kind")]
    if os.path.normcase(os.path.abspath(path_a)) == os.path.normcase(os.path.abspath(path_b)):
        return [_item(role, path_a, path_b, "", "Same file", "the same file was chosen as initial and recent")]
    identical = file_md5(path_a) == file_md5(path_b)
    gpkg = role == "gpkg"
    kind = "layer" if gpkg else "sheet"
    try:
        parts_a = gpkg_layer_names(path_a) if gpkg else sheet_names(path_a)
        parts_b = gpkg_layer_names(path_b) if gpkg else sheet_names(path_b)
    except Exception as exc:
        return [_item(role, path_a, path_b, "", "Error", str(exc))]
    ids_a = {E.norm(p) if p else "": p for p in parts_a}
    ids_b = {E.norm(p) if p else "": p for p in parts_b}
    items = []
    for pid, pb in ids_b.items():
        if pid not in ids_a:
            items.append(_item(role, path_a, path_b, pb, f"{kind.title()} added",
                               f"the {kind} is only in the recent file", kind=kind))
            continue
        pa = ids_a[pid]
        step(f"  {ROLE_LABEL[role]}: comparing {kind} '{pb or os.path.basename(path_b)}'…")
        try:
            if gpkg:
                (ta, ca), (tb, cb) = read_gpkg_layer(path_a, pa), read_gpkg_layer(path_b, pb)
            else:
                (ta, ca), (tb, cb) = read_table(path_a, pa), read_table(path_b, pb)
            ch, counts = diff_tables(ta, ca, tb, cb)
        except Exception as exc:
            items.append(_item(role, path_a, path_b, pb, "Error", str(exc), kind=kind))
            continue
        status = "Changed" if len(ch) else "Consistent"
        note = "identical file" if identical else ("" if len(ch) else "same content (the file itself differs)")
        items.append(_item(role, path_a, path_b, pb, status, note, counts, ch, kind=kind))
    for pid, pa in ids_a.items():
        if pid not in ids_b:
            items.append(_item(role, path_a, path_b, pa, f"{kind.title()} removed",
                               f"the {kind} is only in the initial file", kind=kind))
    return items


def compare_folders(pairs, step=print):
    """pairs: {role: (initial path or None, recent path or None)} -> list of items (in ROLES order)."""
    items = []
    for role, *_ in ROLES:
        pa, pb = pairs.get(role, (None, None))
        items.extend(compare_pair(role, pa, pb, step))
    return items


def is_consistent(item):
    return item["status"] in ("Consistent", "Same file")


def overall(items):
    """(consistent?, one-line result)."""
    compared = [i for i in items if i["status"] not in ("Not found",)]
    bad = [i for i in compared if not is_consistent(i)]
    n = sum(total_changes(i) for i in compared)
    if not compared:
        return False, "Nothing compared: no files found."
    if not bad:
        return True, "CONSISTENT: the recent files have the same content as the initial files."
    return False, (f"CHANGED: {n} change(s) in {len(bad)} of {len(compared)} file part(s) "
                   "(sheets / layers / files).")


# ═════════════════════════════ Excel report ═════════════════════════════
def _sheet_title(item, used):
    base = f"{ROLE_SHORT[item['role']]} {item['part'] or ''}".strip()
    base = re.sub(r"[\[\]:*?/\\]", "_", base)[:31]
    name, n = base, 2
    while name.lower() in used:
        suffix = f" ({n})"
        name, n = base[:31 - len(suffix)] + suffix, n + 1
    used.add(name.lower())
    return name


def write_report(items, path, folder_a="", folder_b=""):
    """Summary sheet + one sheet of changes per changed sheet / layer."""
    _openpyxl_without_lxml()
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="1F4E78")
    fills = {"ok": PatternFill("solid", fgColor="E2EFDA"), "hit": PatternFill("solid", fgColor="FCE4D6"),
             "skip": PatternFill("solid", fgColor="ECEFF1"),
             "Record added": PatternFill("solid", fgColor="E2EFDA"),
             "Record removed": PatternFill("solid", fgColor="F8CBAD"),
             "Field changed": PatternFill("solid", fgColor="FFF2CC"),
             "Geometry changed": PatternFill("solid", fgColor="DDEBF7")}
    thin = Side(style="thin", color="BFBFBF")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap = Alignment(wrap_text=True, vertical="top")

    def header(ws, row, names, widths):
        for j, (name, w) in enumerate(zip(names, widths), start=2):
            cell = ws.cell(row=row, column=j, value=name)
            cell.font, cell.fill, cell.border = head_font, head_fill, box
            cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
            ws.column_dimensions[get_column_letter(j)].width = w
        ws.column_dimensions["A"].width = 3
        ws.freeze_panes = f"B{row + 1}"

    ok, result = overall(items)
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "EARF Counter-Check: Initial vs Recent files"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = f"Initial folder: {folder_a}"
    ws["A3"] = f"Recent folder: {folder_b}"
    ws["A4"] = f"Generated {datetime.now():%Y-%m-%d %H:%M}"
    ws["A4"].font = Font(italic=True, color="7F7F7F")
    ws["A5"] = result
    ws["A5"].font = Font(bold=True, color="375623" if ok else "C00000")
    names = ["File", "Initial file", "Recent file", "Sheet / layer", "Initial records", "Recent records",
             "Added", "Removed", "Modified records", "Field changes", "Geometry changes", "Column changes",
             "Status", "Note"]
    header(ws, 7, names, [14, 30, 30, 20, 10, 10, 9, 9, 10, 10, 10, 10, 14, 40])
    used = {"summary"}
    detail = []
    for r, it in enumerate(items, start=8):
        vals = [ROLE_LABEL[it["role"]], os.path.basename(it["file_a"]), os.path.basename(it["file_b"]),
                it["part"], it["initial"], it["recent"], it["added"], it["removed"], it["modified"],
                it["fields"], it["geometry"], it["columns"], it["status"], it["note"]]
        for j, v in enumerate(vals, start=2):
            cell = ws.cell(row=r, column=j, value=v)
            cell.border, cell.alignment = box, wrap
        ws.cell(row=r, column=14).fill = (fills["ok"] if is_consistent(it)
                                          else fills["skip"] if it["status"] == "Not found" else fills["hit"])
        if len(it["changes"]):
            title = _sheet_title(it, used)
            detail.append((title, it))
            link = ws.cell(row=r, column=5)
            link.hyperlink = f"#'{title}'!A1"
            link.font = Font(color="0563C1", underline="single")

    for title, it in detail:
        sh = wb.create_sheet(title)
        sh["A1"] = f"{ROLE_LABEL[it['role']]} — {it['part'] or os.path.basename(it['file_b'])}: changes"
        sh["A1"].font = Font(bold=True, size=13)
        sh["B2"] = '=HYPERLINK("#\'Summary\'!A1","< Summary")'
        sh["B2"].font = Font(color="0563C1", underline="single")
        sh["D2"] = f"Initial: {it['file_a']}    Recent: {it['file_b']}"
        sh["D2"].font = Font(italic=True, color="7F7F7F")
        header(sh, 3, CHANGE_COLS, [16, 18, 26, 22, 40, 40, 11, 11, 40])
        df = it["changes"]
        for r, values in enumerate(df[CHANGE_COLS].itertuples(index=False, name=None), start=4):
            for j, v in enumerate(values, start=2):
                cell = sh.cell(row=r, column=j, value=None if v is None or v == "" else str(v))
                cell.border, cell.number_format = box, "@"
                cell.alignment = wrap
            fill = fills.get(values[0])
            if fill:
                sh.cell(row=r, column=2).fill = fill
        sh.auto_filter.ref = f"B3:{get_column_letter(len(CHANGE_COLS) + 1)}{len(df) + 3}"
    wb.save(path)
    return path


# ═════════════════════════════ window ═════════════════════════════
DIALOG_NAME = "EARFPostCounterCheckTestDialog"
DIALOG_TITLE = "[TEST] EARF Post Counter-Check"
DIALOG_SUBTITLE = ("Compares the content of the initial files with the recent files (EA GeoPackage, PCD EARF, "
                   "Final EARF and MIS EARF) record by record and field by field, and lists every change — or "
                   "reports that they are still consistent.")
THEMES = E.THEMES
TAB_STYLE = E.TAB_STYLE

HELP_HTML = f"""
<h2>{DIALOG_TITLE}</h2>
<p>This is a <b>test</b> tool. It counter-checks the post-processing files <i>before and after</i>: the
<b>initial</b> files in one folder against the <b>recent</b> files in another. It compares their content
(every record and every field, and the GeoPackage geometry) and lists each change. When nothing changed, it
reports the files as <b>Consistent</b>.</p>

<h3>Quick start</h3>
<ol>
<li>Choose the <b>1. Initial folder</b> (the files as they were) and the <b>2. Recent folder</b> (the files
now). Each holds the same four files as <i>[TEST] EARF Post Inconsistency Checks</i>:
<code>&lt;code&gt;_ea2026.gpkg</code>, <code>&lt;code&gt;_earf2026_PCD.xlsx</code>,
<code>&lt;code&gt;_final_earf_&lt;name&gt;.xlsx</code> and <code>&lt;code&gt;_MIS_&lt;name&gt;.xlsx</code>.</li>
<li>The tool finds the file of each kind in both folders by its name (<code>.gpkg</code>, or a spreadsheet
whose name contains <i>pcd</i>, <i>final</i> or <i>mis</i>). When a folder has several, the newest is used. The
log lists the files compared. The same folder can be chosen twice: the oldest file of each kind is then the
initial file and the newest the recent one (e.g. the original EARF and its <code>_fixed</code> copy).</li>
<li>Press <b>Run Counter-Check</b>. The upper table has one row per sheet (or GeoPackage layer) with its
record counts, the number of changes and its <b>Status</b>: <i>Consistent</i> (green) or <i>Changed</i>
(orange).</li>
<li>Click a row to list its changes below. Double-click a GeoPackage change to zoom to the EA (the GeoPackage
must be loaded in QGIS).</li>
<li>Set <b>3. Output folder</b> and press <b>Export Excel</b>.</li>
</ol>

<h3>What is compared</h3>
<ul>
<li><b>Every sheet</b> of each EARF workbook (e.g. <i>Final EARF</i> and <i>Reconciliation Log</i>) and
<b>every layer</b> of the GeoPackage, matched by name. A sheet or layer in only one file is listed as
added or removed.</li>
<li><b>Records</b> are matched on the 14-digit geocode: Prov+Mun+Brgy+EA (the 2024 EA) when the sheet has
those columns, otherwise its <i>Geocode</i> / <code>ea_geocode</code> column. A geocode on several rows (an EA
split into parts) is matched in its order (1st with 1st, 2nd with 2nd); the second row shows as
<i>geocode [2]</i>. Rows with no geocode are matched by row number.</li>
<li><b>GeoPackage</b>: the file as it is saved (unsaved edits in QGIS are not included). An EA whose geocode
changed but whose geometry did not is still matched (by its geometry). The note gives the old and the new
geocode. Geometry is compared after normalising (vertex order and start point are ignored).</li>
<li><b>Values</b> are compared as trimmed text, and numbers by value (<code>142</code> = <code>142.0</code>).
Blank, <i>NULL</i> and <i>nan</i> are the same. The <code>fid</code> fields are not compared (they are
row numbers).</li>
<li>The header row and the <code>(1) (2) …</code> column-number row are found the same way as in
<i>[TEST] EARF Post Inconsistency Checks</i>.</li>
</ul>

<h3>Changes listed</h3>
<table cellspacing="0" cellpadding="4" style="border-collapse:collapse; width:100%;">
<tr><th align="left">change</th><th align="left">Meaning</th></tr>
<tr><td style="border:1px solid #e5e7eb;"><b>Record added</b></td><td style="border:1px solid #e5e7eb;">The
record is only in the recent file (its values are listed)</td></tr>
<tr><td style="border:1px solid #e5e7eb;"><b>Record removed</b></td><td style="border:1px solid #e5e7eb;">The
record is only in the initial file</td></tr>
<tr><td style="border:1px solid #e5e7eb;"><b>Field changed</b></td><td style="border:1px solid #e5e7eb;">One
field of a record has another value (initial and recent value)</td></tr>
<tr><td style="border:1px solid #e5e7eb;"><b>Geometry changed</b></td><td style="border:1px solid #e5e7eb;">The
EA's shape changed (initial and recent area in m², and the difference)</td></tr>
<tr><td style="border:1px solid #e5e7eb;"><b>Column added / removed</b></td>
<td style="border:1px solid #e5e7eb;">A column (field) is only in one of the files</td></tr>
</table>
<p>Status of each row: <i>Consistent</i>, <i>Changed</i>, <i>Missing in recent</i> / <i>Missing in
initial</i> (no such file in that folder), <i>Sheet added / removed</i>, <i>Same file</i> (the same file
was chosen twice), <i>Not found</i> or <i>Error</i> (the note says why). <i>identical file</i> in the note
means the two files are byte-for-byte the same.</p>

<h3>Output</h3>
<p><code>&lt;code&gt;_EARF Counter-Check.xlsx</code> in the output folder: a <b>Summary</b> sheet with the two
folders, the overall result and one row per sheet / layer (with links), and one sheet per changed sheet /
layer listing its changes (<i>change, geocode, name, field, initial value, recent value, initial ref, recent
ref, note</i>). The <i>ref</i> columns give the Excel row or the GeoPackage fid in each file.</p>

<h3>Troubleshooting</h3>
<ul>
<li>A file is not found (the log shows <i>(not found)</i>): its name must contain <i>pcd</i>, <i>final</i> or <i>mis</i> (GeoPackage:
<code>.gpkg</code>). Workbooks written by the GMD tools (<i>Incons</i>, <i>Counter-Check</i>) are skipped.</li>
<li>Many <i>Record added / removed</i> pairs with the same geocode: the geocode itself was changed (renumbered).
In the GeoPackage these are matched by geometry when the shape did not change too.</li>
<li><i>Cannot write the file</i>: the workbook is open in Excel. Close it and export again.</li>
<li>The tool needs <code>{ENGINE_FILE}</code> in the same folder (it reads the files with it).</li>
</ul>
"""


def make_dialog_class():
    from qgis.core import QgsProject
    from qgis.PyQt import QtWidgets
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtGui import QBrush, QColor

    class Dialog(QtWidgets.QDialog):
        def __init__(self, iface, parent=None):
            super().__init__(parent)
            self.setObjectName(DIALOG_NAME)
            self.setWindowTitle(f"{DIALOG_TITLE} — EA Tools")
            icon = os.path.join(os.path.dirname(os.path.abspath(__file__)), TOOL_ICON) \
                if "__file__" in globals() else ""
            if icon and os.path.exists(icon):
                from qgis.PyQt.QtGui import QIcon
                self.setWindowIcon(QIcon(icon))
            self.setWindowFlags(self.windowFlags() | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint)
            self.setAttribute(Qt.WA_DeleteOnClose, True)
            self.setMinimumSize(900, 620)
            self.resize(1180, 780)
            self.iface = iface
            self.items = None
            self.folders = ("", "")
            self.dark = self.palette().color(self.palette().Window).lightness() < 128
            th = THEMES[self.dark]

            root = QtWidgets.QVBoxLayout(self)
            title = QtWidgets.QLabel(DIALOG_TITLE)
            title.setStyleSheet(f"font-size:18px; font-weight:bold; color:{th['title']};")
            sub = QtWidgets.QLabel(DIALOG_SUBTITLE)
            sub.setWordWrap(True)
            sub.setStyleSheet(f"color:{th['sub']};")
            root.addWidget(title)
            root.addWidget(sub)
            tabs = QtWidgets.QTabWidget()
            tabs.setStyleSheet(TAB_STYLE)
            tabs.addTab(self._main_tab(th), "Counter-Check")
            help_view = QtWidgets.QTextBrowser()
            help_view.setOpenExternalLinks(True)
            help_view.setStyleSheet(th["help"])
            help_view.setHtml(HELP_HTML.replace("#e5e7eb", "#455A64") if self.dark else HELP_HTML)
            tabs.addTab(help_view, "Help and Information")
            root.addWidget(tabs, 1)
            close_row = QtWidgets.QHBoxLayout()
            close_row.addStretch()
            close = QtWidgets.QPushButton("Close")
            close.setMinimumWidth(100)
            close.clicked.connect(self.close)
            close_row.addWidget(close)
            root.addLayout(close_row)

        # ───────────── layout ─────────────
        def _folder_box(self, title, slot):
            box = QtWidgets.QGroupBox(title)
            row = QtWidgets.QHBoxLayout(box)
            edit = QtWidgets.QLineEdit()
            edit.setPlaceholderText("Folder with the gpkg, PCD, Final and MIS files")
            btn = QtWidgets.QPushButton("…")
            btn.setFixedWidth(30)
            btn.clicked.connect(slot)
            row.addWidget(edit)
            row.addWidget(btn)
            return box, edit

        def _main_tab(self, th):
            page = QtWidgets.QWidget()
            lay = QtWidgets.QHBoxLayout(page)

            left = QtWidgets.QWidget()
            left.setFixedWidth(340)
            lv = QtWidgets.QVBoxLayout(left)
            lv.setContentsMargins(0, 0, 0, 0)
            hint = QtWidgets.QLabel("Choose the folder of the initial files and the folder of the recent files. "
                                    "The four files (gpkg, PCD, Final and MIS EARF) are found in each folder by their names.")
            hint.setWordWrap(True)
            hint.setStyleSheet(f"color:{th['hint']}; font-size:11px;")
            lv.addWidget(hint)
            box_a, self.folder_a = self._folder_box("1. Initial folder", lambda: self.pick_folder(self.folder_a))
            box_b, self.folder_b = self._folder_box("2. Recent folder", lambda: self.pick_folder(self.folder_b))
            lv.addWidget(box_a)
            lv.addWidget(box_b)

            out_box = QtWidgets.QGroupBox("3. Output folder")
            ob = QtWidgets.QHBoxLayout(out_box)
            self.out_edit = QtWidgets.QLineEdit(os.path.join(os.path.expanduser("~"), "Downloads"))
            browse = QtWidgets.QPushButton("…")
            browse.setFixedWidth(30)
            browse.clicked.connect(lambda: self.pick_folder(self.out_edit))
            ob.addWidget(self.out_edit)
            ob.addWidget(browse)
            lv.addWidget(out_box)

            self.run_btn = QtWidgets.QPushButton("Run Counter-Check")
            self.run_btn.setMinimumHeight(34)
            self.run_btn.setStyleSheet("QPushButton { background:#1565c0; color:white; font-weight:bold;"
                                       " border-radius:4px; } QPushButton:disabled { background:#90a4ae; }")
            self.run_btn.clicked.connect(self.run)
            lv.addWidget(self.run_btn)
            self.progress = QtWidgets.QProgressBar()
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
            self.progress.setTextVisible(False)
            self.progress.setMaximumHeight(8)
            lv.addWidget(self.progress)
            lv.addStretch()
            scroll = QtWidgets.QScrollArea()
            scroll.setWidget(left)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            scroll.setFixedWidth(360)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            lay.addWidget(scroll)

            right = QtWidgets.QVBoxLayout()
            self.summary = QtWidgets.QLabel("Choose the initial and the recent folder and press Run Counter-Check.")
            self.summary.setStyleSheet(f"font-weight:bold; color:{th['summary']};")
            self.summary.setWordWrap(True)
            right.addWidget(self.summary)

            split = QtWidgets.QSplitter(Qt.Vertical)
            self.item_heads = ["File", "Sheet / layer", "Initial", "Recent", "Added", "Removed", "Modified",
                               "Field changes", "Geometry", "Status", "Note"]
            self.item_table = QtWidgets.QTableWidget(0, len(self.item_heads))
            self.item_table.setHorizontalHeaderLabels(self.item_heads)
            self.item_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
            self.item_table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
            self.item_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
            self.item_table.verticalHeader().setVisible(False)
            self.item_table.horizontalHeader().setStretchLastSection(True)
            self.item_table.itemSelectionChanged.connect(self.show_changes)
            split.addWidget(self.item_table)

            lower = QtWidgets.QWidget()
            lw = QtWidgets.QVBoxLayout(lower)
            lw.setContentsMargins(0, 0, 0, 0)
            frow = QtWidgets.QHBoxLayout()
            frow.addWidget(QtWidgets.QLabel("Search:"))
            self.search = QtWidgets.QLineEdit()
            self.search.setPlaceholderText("geocode, name, field, value…")
            self.search.textChanged.connect(self.filter_rows)
            frow.addWidget(self.search)
            self.change_filter = QtWidgets.QComboBox()
            self.change_filter.addItem("All changes", None)
            for c in CHANGE_TYPES:
                self.change_filter.addItem(c, c)
            self.change_filter.currentIndexChanged.connect(self.filter_rows)
            frow.addWidget(self.change_filter)
            lw.addLayout(frow)
            self.row_table = QtWidgets.QTableWidget(0, 0)
            self.row_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
            self.row_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
            self.row_table.setAlternatingRowColors(True)
            self.row_table.verticalHeader().setVisible(False)
            self.row_table.horizontalHeader().setStretchLastSection(True)
            self.row_table.cellDoubleClicked.connect(self.zoom_to_row)
            lw.addWidget(self.row_table)
            self.lower_tabs = QtWidgets.QTabWidget()
            self.lower_tabs.addTab(lower, "Changes")
            split.addWidget(self.lower_tabs)
            split.setSizes([240, 400])
            right.addWidget(split, 1)

            act = QtWidgets.QHBoxLayout()
            self.export_btn = QtWidgets.QPushButton("Export Excel")
            self.export_btn.setEnabled(False)
            self.export_btn.clicked.connect(self.export)
            self.open_btn = QtWidgets.QPushButton("Open Output Folder")
            self.open_btn.clicked.connect(self.open_folder)
            act.addWidget(self.export_btn)
            act.addWidget(self.open_btn)
            act.addStretch()
            right.addLayout(act)

            self.log = QtWidgets.QPlainTextEdit()
            self.log.setReadOnly(True)
            self.log.setMaximumHeight(120)
            self.log.setStyleSheet(th["log"])
            right.addWidget(self.log)
            lay.addLayout(right, 1)
            return page

        # ───────────── actions ─────────────
        def say(self, text):
            self.log.appendPlainText(f"[{datetime.now():%H:%M:%S}] {text}")
            QtWidgets.QApplication.processEvents()

        def pick_folder(self, edit):
            d = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose a folder", edit.text())
            if d:
                edit.setText(os.path.normpath(d))

        def open_folder(self):
            d = self.out_edit.text()
            if os.path.isdir(d) and sys.platform == "win32":
                os.startfile(d)

        def run(self):
            fa, fb = self.folder_a.text().strip().strip('"'), self.folder_b.text().strip().strip('"')
            for label, f in (("initial", fa), ("recent", fb)):
                if not f or not os.path.isdir(f):
                    QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, f"Choose the {label} folder.")
                    return
            pairs = folder_pairs(fa, fb)
            if not any(a and b for a, b in pairs.values()):
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE,
                                              "No file of the same kind was found in both folders.")
                return
            self.run_btn.setEnabled(False)
            self.progress.setRange(0, 0)
            QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
            t0 = time.time()
            try:
                self.say(f"Initial: {fa}")
                self.say(f"Recent:  {fb}")
                for role, (a, b) in pairs.items():
                    self.say(f"  {ROLE_LABEL[role]}: {os.path.basename(a) if a else '(not found)'} -> "
                             f"{os.path.basename(b) if b else '(not found)'}")
                self.items = compare_folders(pairs, step=self.say)
                self.folders = (fa, fb)
                ok, result = overall(self.items)
                self.fill_item_table()
                self.summary.setText(f"{result}  — {time.time() - t0:.1f}s."
                                     + ("" if ok else " Click a row to list its changes."))
                self.say(result)
                self.export_btn.setEnabled(True)
                first = next((r for r, it in enumerate(self.items) if len(it["changes"])), None)
                if first is not None:
                    self.item_table.selectRow(first)
                else:
                    self.show_changes()
            except Exception as exc:
                self.say(f"ERROR: {exc}")
                self.say(traceback.format_exc())
                QtWidgets.QMessageBox.critical(self, DIALOG_TITLE, str(exc))
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
                self.progress.setRange(0, 1)
                self.progress.setValue(1)
                self.run_btn.setEnabled(True)

        def fill_item_table(self):
            th = THEMES[self.dark]
            t = self.item_table
            t.setRowCount(0)
            for it in self.items:
                r = t.rowCount()
                t.insertRow(r)
                vals = [ROLE_LABEL[it["role"]], it["part"] or "", it["initial"], it["recent"], it["added"],
                        it["removed"], it["modified"], it["fields"], it["geometry"], it["status"], it["note"]]
                colour = (th["ok"] if is_consistent(it) else th["skip"] if it["status"] == "Not found"
                          else th["hit"])
                for c, v in enumerate(vals):
                    item = QtWidgets.QTableWidgetItem("" if v is None else str(v))
                    item.setData(Qt.UserRole, r)
                    item.setBackground(QBrush(QColor(colour)))
                    if c in (0, 1):
                        item.setToolTip(f"Initial: {it['file_a'] or '(none)'}\nRecent: {it['file_b'] or '(none)'}")
                    t.setItem(r, c, item)
            t.resizeColumnsToContents()

        def current_item(self):
            sel = self.item_table.selectedItems()
            if not sel or self.items is None:
                return None
            return self.items[sel[0].data(Qt.UserRole)]

        def show_changes(self):
            it = self.current_item()
            t = self.row_table
            t.setRowCount(0)
            if it is None:
                t.setColumnCount(0)
                self.lower_tabs.setTabText(0, "Changes")
                return
            df = it["changes"]
            t.setColumnCount(len(CHANGE_COLS))
            t.setHorizontalHeaderLabels(CHANGE_COLS)
            t.setRowCount(len(df))
            for r, values in enumerate(df[CHANGE_COLS].itertuples(index=False, name=None)):
                for c, v in enumerate(values):
                    item = QtWidgets.QTableWidgetItem("" if v is None else str(v))
                    item.setData(Qt.UserRole, r)
                    if c >= 4:
                        item.setToolTip(str(v))
                    t.setItem(r, c, item)
            t.resizeColumnsToContents()
            for c in (4, 5, 8):
                t.setColumnWidth(c, min(t.columnWidth(c), 320))
            self.lower_tabs.setTabText(0, f"Changes ({len(df)})")
            self.filter_rows()

        def filter_rows(self):
            text = self.search.text().strip().lower()
            kind = self.change_filter.currentData()
            t = self.row_table
            for r in range(t.rowCount()):
                cells = [t.item(r, c).text() if t.item(r, c) else "" for c in range(t.columnCount())]
                hit = (not text or any(text in v.lower() for v in cells)) and (not kind or cells[0] == kind)
                t.setRowHidden(r, not hit)

        def _project_layer(self, path, layername):
            want = os.path.normcase(os.path.abspath(path))
            for layer in QgsProject.instance().mapLayers().values():
                src, name = E.split_source(layer.source())
                if os.path.normcase(os.path.abspath(src)) == want and (name or layer.name()) == layername:
                    return layer
            return None

        def zoom_to_row(self, row, _col):
            it = self.current_item()
            if it is None or it["role"] != "gpkg" or self.iface is None:
                return
            rec = it["changes"].iloc[self.row_table.item(row, 0).data(Qt.UserRole)]
            for path, fid in ((it["file_b"], rec.get("_fid_b")), (it["file_a"], rec.get("_fid_a"))):
                if fid is None or pd.isna(fid):
                    continue
                layer = self._project_layer(path, it["part"])
                if layer is None:
                    continue
                layer.selectByIds([int(fid)])
                self.iface.setActiveLayer(layer)
                self.iface.mapCanvas().zoomToSelected(layer)
                self.iface.mapCanvas().flashFeatureIds(layer, [int(fid)])
                return
            self.say("Load the GeoPackage layer in QGIS to zoom to this EA (the recent file for a changed or "
                     "added EA, the initial file for a removed EA).")

        def export(self):
            if self.items is None:
                return False
            folder = self.out_edit.text().strip()
            if not folder:
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, "Choose the output folder first.")
                return False
            os.makedirs(folder, exist_ok=True)
            prefix = output_prefix([i["file_b"] or i["file_a"] for i in self.items])
            path = os.path.join(folder, f"{prefix}_EARF Counter-Check.xlsx")
            try:
                write_report(self.items, path, *self.folders)
            except PermissionError as exc:
                QtWidgets.QMessageBox.critical(self, DIALOG_TITLE,
                                               f"Cannot write the file (is it open in Excel?)\n{exc}")
                return False
            self.say(f"Saved {path}")
            QtWidgets.QMessageBox.information(self, DIALOG_TITLE, f"Saved:\n{path}")
            return True

    return Dialog


def show_dialog():
    from qgis.PyQt.QtWidgets import QApplication, QDialog
    try:
        while QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()
    except Exception:
        pass
    qgis_iface = globals().get("iface")
    if qgis_iface is None:
        try:
            from qgis.utils import iface as qgis_iface
        except ImportError:
            qgis_iface = None
    main = qgis_iface.mainWindow() if qgis_iface is not None else None
    if main is not None:
        for old in main.findChildren(QDialog, DIALOG_NAME):
            old.close()
    dialog = make_dialog_class()(qgis_iface, main)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


if "qgis" in sys.modules and not os.environ.get("EA_COUNTER_CHECK_NO_DIALOG"):
    _DIALOG = show_dialog()
elif "qgis" not in sys.modules:
    print(f"Run this script inside QGIS: GMD CO Processing > {TOOL_NAME}.")
