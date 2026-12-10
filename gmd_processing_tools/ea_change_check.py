r"""EA Change Check — compares the old EA layers with the new EA layers and lists what changed between them:
EAs multiplied, decreased, removed or added, geometries that became invalid, empty or multipart, vertices with
invalid coordinates, duplicated shapes, area / shape changes and attribute changes.

Inputs (tick lists of the project's polygon layers; the ticked layers of each list are merged):
  Old EA layers   the EAs as they were (e.g. the 2024 EA layers or the file before editing)
  New EA layers   the EAs now (e.g. the 2026 EA layers or the edited file)

Matching: on the EA geocode (ea_geocode / geocode / psgc_ea, else bgy_geocode + ean). EAs of one geocode are
paired in two steps: same shape first, then in feature order.

Changes listed (Severity: Problem / Review / Info):
  Removed, Multiplied, Invalid geometry, Invalid coordinates, Empty geometry, Duplicate        Problem
  geometry, No geocode
  Added, Decreased, Became multipart, Area changed, Attribute changed, Field added / removed   Review
  Still invalid, Geometry fixed, Shape changed                                                 Info
Geometry is compared in the CRS of the first old layer, after snapping to a 1 mm grid (1e-8 degree) and
normalising (vertex order / start point ignored). Areas are ellipsoidal (WGS 84), in m².
Invalid coordinates: a vertex that is not a number, or lies outside the Philippines (PH_EXTENT) in lon / lat.

The engine (everything above the "window" section) has no Qt widget code.
"""
# Menu / panel entry (read by the GMD CO Processing plugin)
TOOL_NAME = "EA Change Check (Old vs New)"
TOOL_GROUP = "EA Tools"
TOOL_ICON = "icons/ea_change_check.svg"

import hashlib
import math
import os
import re
import sys
import time
import traceback
from datetime import datetime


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

# ═════════════════════════════ configuration ═════════════════════════════
KEY_FIELDS = ["ea_geocode", "geocode", "psgc_ea", "ea_psgc"]   # the EA geocode, first found is used
BGY_FIELDS = ["bgy_geocode", "bgy_geo", "barangay_code"]       # fallback key: barangay geocode + EA number
EAN_FIELDS = ["ean", "ea_no", "ea_number"]
NAME_FIELDS = ["barangay", "bgy_name", "city_mun"]             # shown in the Name column
SKIP_FIELDS = {"fid", "_fid", "ogc_fid", "objectid", "fid_1"}  # feature numbers: never compared
EA_LAYER_HINT = re.compile(r"(^|[^a-z])ea|ea($|[^a-z])", re.I)
BGY_LAYER_HINT = re.compile(r"bgy|barangay", re.I)
DEFAULT_MIN_AREA_CHANGE = 1.0   # m²: smaller area differences are "Shape changed" (Info), not "Area changed"
# lon / lat box of the Philippines (with a margin): a vertex outside it has invalid coordinates
PH_EXTENT = (114.0, 4.0, 127.5, 21.5)   # (lon min, lat min, lon max, lat max)

PROBLEM, REVIEW, INFO = "Problem", "Review", "Info"
SEVERITY_ORDER = {PROBLEM: 0, REVIEW: 1, INFO: 2}
# change -> (severity, meaning); the order is the order of the Show filter and the Help tab
CHANGES = {
    "Removed": (PROBLEM, "The EA geocode is in the old layers but not in the new layers"),
    "Multiplied": (PROBLEM, "The new layers have more features with this geocode than the old (e.g. 1 → 3)"),
    "Invalid geometry": (PROBLEM, "The new EA's geometry is invalid; the old one was valid (or the EA is new)"),
    "Invalid coordinates": (PROBLEM, "A vertex of the new EA is not a number or lies outside the Philippines "
                                     "(e.g. at 0,0, X and Y swapped, or a wrong CRS)"),
    "Empty geometry": (PROBLEM, "The new EA has no geometry; the old one had"),
    "Duplicate geometry": (PROBLEM, "Several new features have exactly the same shape (more than in the old)"),
    "No geocode": (PROBLEM, "A new feature has no EA geocode, so it cannot be matched"),
    "Added": (REVIEW, "The EA geocode is only in the new layers"),
    "Decreased": (REVIEW, "The new layers have fewer features with this geocode than the old (e.g. 3 → 1)"),
    "Became multipart": (REVIEW, "The new EA has several parts; the old one had one"),
    "Area changed": (REVIEW, "The EA's area changed by at least the minimum area change"),
    "Attribute changed": (REVIEW, "A field of the EA has another value"),
    "Field added": (REVIEW, "A field is only in the new layers"),
    "Field removed": (REVIEW, "A field is only in the old layers"),
    "Still invalid": (INFO, "The geometry is invalid in both the old and the new EA"),
    "Geometry fixed": (INFO, "The old geometry was invalid; the new one is valid"),
    "Shape changed": (INFO, "Vertices moved but the area changed by less than the minimum area change"),
}
COLUMNS = ["Change", "Severity", "Geocode", "Name", "Field", "Old value", "New value", "Note",
           "Old feature", "New feature"]
STAT_ROWS = [("features", "Features"), ("geocodes", "EA geocodes"), ("invalid", "Invalid geometries"),
             ("coords", "Invalid coordinates"),
             ("empty", "Empty geometries"), ("multipart", "Multipart EAs"), ("nokey", "Features without geocode"),
             ("area", "Total area (m²)")]


# ═════════════════════════════ reading ═════════════════════════════
def text(value):
    """A field value as trimmed text; NULL / None / nan are ''."""
    if value is None:
        return ""
    if hasattr(value, "isNull") and value.isNull():
        return ""
    if hasattr(value, "toString") and not isinstance(value, str):
        value = value.toString()
    s = str(value).strip()
    return "" if s.lower() in ("null", "nan", "none") else s


def same_value(a, b):
    """Equal text, or equal numbers (142 = 142.0)."""
    if a == b:
        return True
    try:
        return abs(float(a) - float(b)) <= 1e-9
    except (TypeError, ValueError):
        return False


def _find(lower_names, candidates):
    return next((lower_names[c] for c in candidates if c in lower_names), None)


def key_source(field_names):
    """How a layer's EA geocode is read: ('geocode', field) or ('bgy+ean', (bgy field, ean field)), else None."""
    lower = {n.lower(): n for n in field_names}
    f = _find(lower, KEY_FIELDS)
    if f:
        return ("geocode", f)
    b, e = _find(lower, BGY_FIELDS), _find(lower, EAN_FIELDS)
    if b and e:
        return ("bgy+ean", (b, e))
    return None


def key_text(source):
    if source is None:
        return "none"
    return source[1] if source[0] == "geocode" else f"{source[1][0]} + {source[1][1]}"


def feature_key(attrs, source):
    """The EA geocode of a feature (attrs: {field: text}); '' when it has none."""
    if source is None:
        return ""
    if source[0] == "geocode":
        v = attrs.get(source[1], "")
        digits = re.sub(r"\D", "", v)
        return digits if len(digits) == 14 else v
    b = re.sub(r"\D", "", attrs.get(source[1][0], ""))
    e = re.sub(r"\D", "", attrs.get(source[1][1], ""))
    if not b or not e:
        return ""
    return b[:8].ljust(8, "0") + e.zfill(6)[-6:]


def looks_like_ea(layer):
    names = {n.lower() for n in layer.fields().names()}
    if names & {"ea_geocode", "ean", "bgy_geo", "psgc_ea"}:
        return True
    return bool(EA_LAYER_HINT.search(layer.name())) and not BGY_LAYER_HINT.search(layer.name())


def validity(geom):
    """(valid?, reason) of a geometry by GEOS."""
    try:
        if geom.isGeosValid():
            return True, ""
    except Exception:
        pass
    reason = "invalid geometry"
    try:
        from qgis.core import Qgis
        errors = geom.validateGeometry(Qgis.GeometryValidationEngine.Geos)
    except Exception:
        try:
            from qgis.core import QgsGeometry
            errors = geom.validateGeometry(QgsGeometry.ValidatorGeos)
        except Exception:
            errors = []
    if errors:
        reason = errors[0].what()
    return False, reason


def part_count(geom):
    if not geom.isMultipart():
        return 1
    try:
        return geom.constGet().numGeometries()
    except Exception:
        return len(geom.asGeometryCollection())


def shape_hash(geom, grid):
    """Same shape (after snapping to the grid; vertex order / start point ignored) -> same hash."""
    g = geom.snappedToGrid(grid, grid)
    if g.isNull() or g.isEmpty():
        g = geom.__class__(geom)
    g.normalize()
    return hashlib.md5(bytes(g.asWkb())).hexdigest()


def coordinate_problem(geom, to_wgs84):
    """'' when every vertex is a finite number inside the Philippines (PH_EXTENT, in lon / lat), else the reason
    (geom in the layer's own CRS; to_wgs84 converts it to lon / lat)."""
    lon0, lat0, lon1, lat1 = PH_EXTENT

    def inside(x, y):
        return lon0 <= x <= lon1 and lat0 <= y <= lat1

    bb = geom.boundingBox()
    corners = (bb.xMinimum(), bb.yMinimum(), bb.xMaximum(), bb.yMaximum())
    wkt = geom.asWkt(0).lower()   # the bounding box skips NaN vertices: look for them in the text
    has_nan = "nan" in wkt or "inf" in wkt
    if not has_nan and all(math.isfinite(v) for v in corners):   # fast path: the whole outline is inside
        try:
            box = to_wgs84.transformBoundingBox(bb)
            if inside(box.xMinimum(), box.yMinimum()) and inside(box.xMaximum(), box.yMaximum()):
                return ""
        except Exception:
            pass
    from qgis.core import QgsPointXY
    nan, out, first_nan, first_out = 0, 0, None, None
    for v in geom.vertices():
        x, y = v.x(), v.y()
        if not (math.isfinite(x) and math.isfinite(y)):
            nan += 1
            first_nan = first_nan or (x, y)
            continue
        try:
            p = to_wgs84.transform(QgsPointXY(x, y))
            ok = inside(p.x(), p.y())
        except Exception:
            ok = False
        if not ok:
            out += 1
            first_out = first_out or (x, y)
    parts = []
    if nan:
        parts.append(f"{nan} vertex(es) not a number, e.g. ({first_nan[0]}, {first_nan[1]})")
    if out:
        parts.append(f"{out} vertex(es) outside the Philippines, e.g. ({first_out[0]:.6f}, {first_out[1]:.6f})")
    return "; ".join(parts)


def read_layers(layers, crs, step=print):
    """Every feature of the ticked layers -> (records, {lower field: field name}).

    A record: layer id / name, fid, key, name, attrs {lower field: text}, geom (in crs, or None),
    hash, area (m²), valid, reason, parts, coords (invalid coordinates: the reason, else '')."""
    from qgis.core import (QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsDistanceArea, QgsGeometry,
                           QgsProject)
    wgs84 = QgsCoordinateReferenceSystem("EPSG:4326")
    ctx = QgsProject.instance().transformContext()
    da = QgsDistanceArea()
    da.setSourceCrs(crs, ctx)
    da.setEllipsoid("WGS84")
    grid = 1e-8 if crs.isGeographic() else 1e-3
    records, schema = [], {}
    for layer in layers:
        names = layer.fields().names()
        for n in names:
            schema.setdefault(n.lower(), n)
        source = key_source(names)
        lower = {n.lower(): n for n in names}
        name_field = _find(lower, NAME_FIELDS)
        ean_field = _find(lower, EAN_FIELDS)
        xform = None if layer.crs() == crs else QgsCoordinateTransform(layer.crs(), crs, ctx)
        to_wgs84 = QgsCoordinateTransform(layer.crs(), wgs84, ctx)
        step(f"  reading {layer.name()} ({layer.featureCount()} features, geocode: {key_text(source)})…")
        for f in layer.getFeatures():
            raw = {n: text(v) for n, v in zip(names, f.attributes())}
            label = raw.get(name_field, "") if name_field else ""
            if ean_field and raw.get(ean_field):
                label = f"{label} - EA {raw[ean_field]}" if label else f"EA {raw[ean_field]}"
            rec = {"layer": layer.id(), "layer_name": layer.name(), "fid": f.id(),
                   "key": feature_key(raw, source), "name": label,
                   "attrs": {n.lower(): v for n, v in raw.items() if n.lower() not in SKIP_FIELDS},
                   "geom": None, "hash": "", "area": 0.0, "valid": True, "reason": "", "parts": 0,
                   "coords": ""}
            g = f.geometry()
            if g is not None and not g.isNull() and not g.isEmpty():
                g = QgsGeometry(g)
                rec["coords"] = coordinate_problem(g, to_wgs84)
                rec["valid"], rec["reason"] = validity(g)
                rec["parts"] = part_count(g)
                if xform is not None:
                    try:
                        g.transform(xform)
                    except Exception as exc:
                        step(f"    fid {f.id()}: cannot transform ({exc})")
                rec["geom"] = g
                rec["hash"] = shape_hash(g, grid)
                try:
                    rec["area"] = da.measureArea(g)
                except Exception:
                    rec["area"] = g.area()
            records.append(rec)
    return records, schema


def stats(records):
    keyed = [r for r in records if r["key"]]
    return {"features": len(records), "geocodes": len({r["key"] for r in keyed}),
            "invalid": sum(1 for r in records if r["geom"] is not None and not r["valid"]),
            "empty": sum(1 for r in records if r["geom"] is None),
            "multipart": sum(1 for r in records if r["parts"] > 1),
            "coords": sum(1 for r in records if r["coords"]),
            "nokey": len(records) - len(keyed),
            "area": sum(r["area"] for r in records)}


# ═════════════════════════════ comparing ═════════════════════════════
def ref_text(recs):
    return "; ".join(f"{r['layer_name']} fid {r['fid']}" for r in recs)


def area_text(a):
    return f"{a:,.2f} m²"


def _pair(old, new):
    """Pair the features of one geocode: same shape first, then in feature order -> [(old, new)]."""
    old, new = list(old), list(new)
    pairs = []
    for n in list(new):
        o = next((o for o in old if n["hash"] and o["hash"] == n["hash"]), None)
        if o is not None:
            pairs.append((o, n))
            old.remove(o)
            new.remove(n)
    pairs.extend(zip(old, new))
    return pairs


def compare(old_recs, new_recs, old_schema, new_schema, min_area_change=DEFAULT_MIN_AREA_CHANGE,
            attributes=True, shapes=True):
    """Changes from the old EA records to the new -> list of change rows (sorted by severity)."""
    rows = []

    def add(change, geocode="", name="", field="", old="", new="", note="", old_refs=(), new_refs=()):
        rows.append({"Change": change, "Severity": CHANGES[change][0], "Geocode": geocode, "Name": name,
                     "Field": field, "Old value": old, "New value": new, "Note": note,
                     "Old feature": ref_text(old_refs), "New feature": ref_text(new_refs),
                     "_old": [(r["layer"], r["fid"]) for r in old_refs],
                     "_new": [(r["layer"], r["fid"]) for r in new_refs]})

    for low, name in new_schema.items():
        if low not in old_schema and low not in SKIP_FIELDS:
            add("Field added", field=name, note="the field is only in the new layers")
    for low, name in old_schema.items():
        if low not in new_schema and low not in SKIP_FIELDS:
            add("Field removed", field=name, note="the field is only in the old layers")
    common_fields = [f for f in new_schema if f in old_schema and f not in SKIP_FIELDS]

    old_by, new_by = {}, {}
    for r in old_recs:
        if r["key"]:
            old_by.setdefault(r["key"], []).append(r)
    for r in new_recs:
        if r["key"]:
            new_by.setdefault(r["key"], []).append(r)
        else:
            add("No geocode", name=r["name"], note="the feature has no EA geocode and cannot be matched",
                new_refs=[r])

    def total(recs):
        return area_text(sum(r["area"] for r in recs))

    for key in sorted(set(old_by) | set(new_by)):
        o, n = old_by.get(key, []), new_by.get(key, [])
        name = (n or o)[0]["name"]
        if not n:
            add("Removed", key, name, old=f"{len(o)} feature(s), {total(o)}", new="—",
                note="not found in the new layers", old_refs=o)
            continue
        if not o:
            add("Added", key, name, old="—", new=f"{len(n)} feature(s), {total(n)}",
                note="not in the old layers", new_refs=n)
        elif len(n) > len(o):
            same = sum(1 for a, b in _pair(o, n) if a["hash"] and a["hash"] == b["hash"])
            extra = len(n) - len(o)
            add("Multiplied", key, name, field="feature count", old=f"{len(o)} ({total(o)})",
                new=f"{len(n)} ({total(n)})",
                note=f"+{extra} feature(s); {same} keep(s) the old shape", old_refs=o, new_refs=n)
        elif len(n) < len(o):
            add("Decreased", key, name, field="feature count", old=f"{len(o)} ({total(o)})",
                new=f"{len(n)} ({total(n)})", note=f"-{len(o) - len(n)} feature(s)", old_refs=o, new_refs=n)

        pairs = _pair(o, n) if o and len(o) == len(n) else []
        paired = {id(b): a for a, b in pairs}
        old_invalid = any(r["geom"] is not None and not r["valid"] for r in o)
        old_parts = max((r["parts"] for r in o), default=0)
        for b in n:
            a = paired.get(id(b))
            refs_a = [a] if a is not None else o
            if b["geom"] is None:
                if a is None or a["geom"] is not None:
                    add("Empty geometry", key, b["name"], field="geometry",
                        old="has geometry" if refs_a else "—", new="empty", old_refs=refs_a, new_refs=[b])
                continue
            if b["coords"]:
                was = (a["coords"] if a is not None else next((r["coords"] for r in o if r["coords"]), ""))
                add("Invalid coordinates", key, b["name"], field="coordinates",
                    old="invalid" if was else ("valid" if refs_a else "—"), new="invalid",
                    note=b["coords"] + ("; also in the old EA" if was else ""), old_refs=refs_a, new_refs=[b])
            if not b["valid"]:
                was_invalid = (a["geom"] is not None and not a["valid"]) if a is not None else old_invalid
                add("Still invalid" if was_invalid else "Invalid geometry", key, b["name"], field="geometry",
                    old="invalid" if was_invalid else ("valid" if refs_a else "—"), new="invalid",
                    note=b["reason"], old_refs=refs_a, new_refs=[b])
            elif a is not None and a["geom"] is not None and not a["valid"]:
                add("Geometry fixed", key, b["name"], field="geometry", old="invalid", new="valid",
                    note=f"was: {a['reason']}", old_refs=[a], new_refs=[b])
            if b["parts"] > 1 and (a["parts"] if a is not None else old_parts) <= 1:
                add("Became multipart", key, b["name"], field="parts",
                    old=str(a["parts"] if a is not None else (old_parts or "—")), new=str(b["parts"]),
                    note="" if o else "new EA", old_refs=refs_a, new_refs=[b])
        for a, b in pairs:
            if a["hash"] and b["hash"] and a["hash"] != b["hash"]:
                d = b["area"] - a["area"]
                pct = f" ({d / a['area'] * 100:+.2f}%)" if a["area"] >= 1 else ""
                if abs(d) >= min_area_change:
                    add("Area changed", key, b["name"], field="area", old=area_text(a["area"]),
                        new=area_text(b["area"]), note=f"{d:+,.2f} m²{pct}", old_refs=[a], new_refs=[b])
                elif shapes:
                    add("Shape changed", key, b["name"], field="geometry", old=area_text(a["area"]),
                        new=area_text(b["area"]), note=f"vertices moved; area {d:+,.4f} m²",
                        old_refs=[a], new_refs=[b])
            if attributes:
                for f in common_fields:
                    va, vb = a["attrs"].get(f, ""), b["attrs"].get(f, "")
                    if f in a["attrs"] and f in b["attrs"] and not same_value(va, vb):
                        add("Attribute changed", key, b["name"], field=new_schema[f], old=va, new=vb,
                            old_refs=[a], new_refs=[b])

    # the same shape on several new features (more often than in the old layers)
    old_count = {}
    for r in old_recs:
        if r["hash"]:
            old_count[r["hash"]] = old_count.get(r["hash"], 0) + 1
    groups = {}
    for r in new_recs:
        if r["hash"]:
            groups.setdefault(r["hash"], []).append(r)
    for h, recs in groups.items():
        if len(recs) > 1 and len(recs) > old_count.get(h, 0):
            keys = sorted({r["key"] or "(no geocode)" for r in recs})
            add("Duplicate geometry", ", ".join(keys), recs[0]["name"], field="geometry",
                old=f"{old_count.get(h, 0)} feature(s) with this shape", new=f"{len(recs)} features",
                note=f"{len(recs)} features have the same shape (area {area_text(recs[0]['area'])})",
                new_refs=recs)

    order = list(CHANGES)
    rows.sort(key=lambda r: (SEVERITY_ORDER[r["Severity"]], order.index(r["Change"]), r["Geocode"]))
    return rows


def run_compare(old_layers, new_layers, min_area_change=DEFAULT_MIN_AREA_CHANGE, attributes=True, shapes=True,
                step=print):
    """Read and compare -> result dict (rows, stats, records, crs)."""
    if not old_layers or not new_layers:
        raise ValueError("Tick at least one old and one new EA layer.")
    crs = old_layers[0].crs()
    step(f"Common CRS: {crs.authid() or crs.description()}")
    step("Old EA layers:")
    old_recs, old_schema = read_layers(old_layers, crs, step)
    step("New EA layers:")
    new_recs, new_schema = read_layers(new_layers, crs, step)
    step("Comparing…")
    rows = compare(old_recs, new_recs, old_schema, new_schema, min_area_change, attributes, shapes)
    return {"rows": rows, "old": stats(old_recs), "new": stats(new_recs), "crs": crs,
            "records": {(r["layer"], r["fid"]): r for r in old_recs + new_recs},
            "old_layers": [l.name() for l in old_layers], "new_layers": [l.name() for l in new_layers]}


def counts_by_change(rows):
    out = {}
    for r in rows:
        out[r["Change"]] = out.get(r["Change"], 0) + 1
    return out


def overall(result):
    """(no changes?, one-line result)."""
    rows = result["rows"]
    if not rows:
        return True, "NO CHANGES: the new EA layers match the old ones."
    sev = {s: sum(1 for r in rows if r["Severity"] == s) for s in (PROBLEM, REVIEW, INFO)}
    o, n = result["old"]["features"], result["new"]["features"]
    return False, (f"{len(rows)} change(s): {sev[PROBLEM]} problem(s), {sev[REVIEW]} to review, {sev[INFO]} info. "
                   f"Features {o:,} → {n:,} ({n - o:+,}).")


def output_prefix(result):
    """City/mun code (first 5 digits of the geocodes) when all EAs share one, else 'EA'."""
    codes = {k[:5] for k in (r["key"] for r in result["records"].values()) if re.fullmatch(r"\d{14}", k or "")}
    return codes.pop() if len(codes) == 1 else "EA"


# ═════════════════════════════ Excel report ═════════════════════════════
def write_report(result, path, min_area_change=DEFAULT_MIN_AREA_CHANGE):
    """Summary sheet (layers, counts, changes per type) + Changes sheet."""
    _openpyxl_without_lxml()
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="1F4E78")
    sev_fill = {PROBLEM: PatternFill("solid", fgColor="F8CBAD"), REVIEW: PatternFill("solid", fgColor="FFF2CC"),
                INFO: PatternFill("solid", fgColor="DDEBF7")}
    thin = Side(style="thin", color="BFBFBF")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap = Alignment(wrap_text=True, vertical="top")

    def header(ws, row, names, widths, col=1):
        for j, (name, w) in enumerate(zip(names, widths), start=col):
            cell = ws.cell(row=row, column=j, value=name)
            cell.font, cell.fill, cell.border = head_font, head_fill, box
            cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
            ws.column_dimensions[get_column_letter(j)].width = w

    def put(ws, row, values, col=1):
        for j, v in enumerate(values, start=col):
            cell = ws.cell(row=row, column=j, value=v)
            cell.border, cell.alignment = box, wrap

    ok, line = overall(result)
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws["A1"] = "EA Change Check: Old vs New EA"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = "Old EA layers: " + ", ".join(result["old_layers"])
    ws["A3"] = "New EA layers: " + ", ".join(result["new_layers"])
    ws["A4"] = (f"Generated {datetime.now():%Y-%m-%d %H:%M}; minimum area change {min_area_change:g} m²; "
                f"CRS {result['crs'].authid()}")
    ws["A4"].font = Font(italic=True, color="7F7F7F")
    ws["A5"] = line
    ws["A5"].font = Font(bold=True, color="375623" if ok else "C00000")
    header(ws, 7, ["", "Old", "New", "Difference"], [30, 16, 16, 16])
    for r, (k, label) in enumerate(STAT_ROWS, start=8):
        a, b = result["old"][k], result["new"][k]
        put(ws, r, [label, round(a, 2), round(b, 2), round(b - a, 2)])
        if k == "area":
            for j in (2, 3, 4):
                ws.cell(row=r, column=j).number_format = "#,##0.00"
    start = 8 + len(STAT_ROWS) + 1
    header(ws, start, ["Change", "Severity", "Count", "Meaning"], [30, 16, 16, 70])
    counts = counts_by_change(result["rows"])
    for r, (change, (sev, meaning)) in enumerate(CHANGES.items(), start=start + 1):
        put(ws, r, [change, sev, counts.get(change, 0), meaning])
        if counts.get(change):
            ws.cell(row=r, column=1).fill = sev_fill[sev]

    sh = wb.create_sheet("Changes")
    header(sh, 1, COLUMNS, [20, 10, 18, 30, 18, 24, 24, 40, 26, 26])
    for r, row in enumerate(result["rows"], start=2):
        for j, c in enumerate(COLUMNS, start=1):
            v = row[c]
            cell = sh.cell(row=r, column=j, value=None if v in (None, "") else str(v))
            cell.border, cell.alignment, cell.number_format = box, wrap, "@"
        sh.cell(row=r, column=1).fill = sev_fill[row["Severity"]]
    sh.freeze_panes = "A2"
    sh.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{max(len(result['rows']) + 1, 2)}"
    wb.save(path)
    return path


def changes_layer(result, name="EA changes"):
    """A memory layer with one feature per changed EA (new geometry; old geometry for removed EAs)."""
    from qgis.core import (QgsCategorizedSymbolRenderer, QgsFeature, QgsField, QgsFillSymbol, QgsGeometry,
                           QgsRendererCategory, QgsVectorLayer)
    from qgis.PyQt.QtCore import QVariant
    layer = QgsVectorLayer(f"MultiPolygon?crs={result['crs'].authid() or result['crs'].toWkt()}", name, "memory")
    fields = ["change", "severity", "geocode", "name", "field", "old_value", "new_value", "note", "source"]
    pr = layer.dataProvider()
    pr.addAttributes([QgsField(f, QVariant.String) for f in fields])
    layer.updateFields()
    feats = []
    for row in result["rows"]:
        refs, source = (row["_new"], "new") if row["_new"] else (row["_old"], "old")
        for ref in refs:
            rec = result["records"].get(ref)
            if rec is None or rec["geom"] is None:
                continue
            g = QgsGeometry(rec["geom"])
            g.convertToMultiType()
            f = QgsFeature(layer.fields())
            f.setGeometry(g)
            f.setAttributes([row["Change"], row["Severity"], row["Geocode"], row["Name"], row["Field"],
                             str(row["Old value"]), str(row["New value"]), row["Note"],
                             f"{source}: {rec['layer_name']} fid {rec['fid']}"])
            feats.append(f)
    pr.addFeatures(feats)
    layer.updateExtents()
    cats = []
    for change in CHANGES:
        colour = CHANGE_COLOURS[change][0]
        sym = QgsFillSymbol.createSimple({"color": colour + "99", "outline_color": colour, "outline_width": "0.6"})
        cats.append(QgsRendererCategory(change, sym, change))
    layer.setRenderer(QgsCategorizedSymbolRenderer("change", cats))
    return layer


# ═════════════════════════════ window ═════════════════════════════
DIALOG_NAME = "EAChangeCheckDialog"
DIALOG_TITLE = "EA Change Check (Old vs New)"
DIALOG_SUBTITLE = ("Compares the old EA layers with the new EA layers and lists what changed: EAs multiplied, "
                   "decreased, removed or added, geometries that became invalid, empty or multipart, duplicated "
                   "shapes, invalid coordinates, area changes and attribute changes.")

THEMES = {
    False: {"title": "#2C3E50", "sub": "#7F8C8D", "hint": "#455a64", "summary": "#37474f",
            "ok": "#e2efda", "hit": "#fce4d6",
            "log": "background:#FFFFFF; color:#1F2937; font-family:Consolas,monospace; font-size:11px;"
                   " border:1px solid #BDC3C7;",
            "help": "QTextBrowser { background:#ffffff; color:#1f2937; font-size:12px;"
                    " border:1px solid #d1d5db; border-radius:4px; padding:8px; }"},
    True: {"title": "#ECEFF1", "sub": "#B0BEC5", "hint": "#B0BEC5", "summary": "#ECEFF1",
           "ok": "#2e4d34", "hit": "#5d4037",
           "log": "background:#1E2327; color:#ECEFF1; font-family:Consolas,monospace; font-size:11px;"
                  " border:1px solid #37474F;",
           "help": "QTextBrowser { background:#263238; color:#ECEFF1; font-size:12px;"
                   " border:1px solid #455A64; border-radius:4px; padding:8px; }"},
}
TAB_STYLE = """
    QTabBar::tab { font-weight:bold; font-size:12px; min-width:180px; padding:10px 24px; margin-right:2px;
                   border-top-left-radius:4px; border-top-right-radius:4px; }
    QTabBar::tab:selected { border-bottom:3px solid #3498DB; }
"""
# severity row colours: (light, dark)
SEVERITY_COLOURS = {PROBLEM: ("#f8cbad", "#6d3b2e"), REVIEW: ("#fff3c4", "#5c5326"), INFO: ("#dbe9f7", "#2f4256")}
# map colour of each change (the Changes layer and the legend)
CHANGE_COLOURS = {
    "Removed": ("#c62828",), "Multiplied": ("#ef6c00",), "Invalid geometry": ("#ad1457",),
    "Invalid coordinates": ("#b71c1c",), "Empty geometry": ("#6d4c41",), "Duplicate geometry": ("#d84315",), "No geocode": ("#5d4037",),
    "Added": ("#2e7d32",), "Decreased": ("#f9a825",), "Became multipart": ("#8e24aa",),
    "Area changed": ("#1565c0",), "Attribute changed": ("#00838f",), "Field added": ("#558b2f",),
    "Field removed": ("#9e9d24",), "Still invalid": ("#c2185b",), "Geometry fixed": ("#43a047",),
    "Shape changed": ("#546e7a",),
}

_CHANGE_ROWS = "".join(
    f'<tr><td style="border:1px solid #e5e7eb;"><b>{c}</b></td><td style="border:1px solid #e5e7eb;">{s}</td>'
    f'<td style="border:1px solid #e5e7eb;">{m}</td></tr>' for c, (s, m) in CHANGES.items())

HELP_HTML = f"""
<h2>{DIALOG_TITLE}</h2>
<p>Compares the <b>old</b> EA layers with the <b>new</b> EA layers and lists every change between them: EAs
that were <i>multiplied</i> (more features with the same geocode), <i>decreased</i>, <i>removed</i> or
<i>added</i>, geometries that became <i>invalid</i>, <i>empty</i> or <i>multipart</i>, vertices with
<i>invalid coordinates</i>, duplicated shapes, area changes and attribute changes. Use it after editing EAs, to see that only the intended changes were made.</p>

<h3>Quick start</h3>
<ol>
<li>Load the old and the new EA layers in QGIS (e.g. the EA layer before and after editing, or a copy saved
before the work).</li>
<li>In <b>1. Old EA layers</b> tick the old layer(s); in <b>2. New EA layers</b> tick the new layer(s). Click
anywhere on a row to tick it. <b>Select All</b> ticks every EA layer not ticked in the other list; <b>Clear</b>
unticks them all. The ticked layers of each list are merged, so a whole province (one layer per city /
municipality) can be compared in one go. A layer ticked in one list is greyed out in the other.</li>
<li>In <b>3. Options</b> set the <b>Minimum area change (m²)</b> (default {DEFAULT_MIN_AREA_CHANGE:g}), and
choose whether to <b>Compare attributes</b> and <b>List shape-only changes</b>.</li>
<li>Press <b>Compare</b>. The upper table compares the totals (Old, New, Difference); the lower table lists
each change, problems first.</li>
<li>Filter the list with <b>Search</b> and <b>Show</b>. Double-click a change to select and zoom to the EA (the
new EA; the old one when it was removed).</li>
<li>Press <b>Add Changes Layer</b> for a map layer of the changed EAs (coloured by change), or set
<b>4. Output folder</b> and press <b>Export Excel</b>.</li>
</ol>

<h3>How EAs are matched</h3>
<ul>
<li>On the EA geocode: the field <code>ea_geocode</code>, <code>geocode</code>, <code>psgc_ea</code> or
<code>ea_psgc</code> (the first found); without one, <code>bgy_geocode</code> + <code>ean</code>. A layer
with none of these is greyed out.</li>
<li>When a geocode has the same number of features in both, they are paired: same shape first, then in feature
order. Paired EAs are compared for geometry, area and attributes.</li>
<li>When the number differs, the geocode is listed once as <i>Multiplied</i> or <i>Decreased</i>, with the
old and new feature counts and total areas.</li>
<li>Geometry is compared in the CRS of the first old layer, after snapping to a 1 mm grid (1e-8 degree in
a geographic CRS) and ignoring vertex order and start point. Areas are ellipsoidal (WGS 84), in m².</li>
<li>Validity is checked by GEOS on each layer's own geometry; the note gives the reason (e.g.
<i>Self-intersection</i>, <i>Ring Self-intersection</i>).</li>
<li>Coordinates: every vertex of a new EA must be a number and, converted to lon / lat, lie inside the
Philippines (lon {PH_EXTENT[0]:g}–{PH_EXTENT[2]:g}, lat {PH_EXTENT[1]:g}–{PH_EXTENT[3]:g}). Otherwise the EA
is listed as <i>Invalid coordinates</i>; the note gives the number of such vertices and the first one (in the
layer's own CRS), and says when the old EA had them too.</li>
<li>Attributes are compared as trimmed text; numbers by value (<code>142</code> = <code>142.0</code>); blank
and NULL are the same. The <code>fid</code> / <code>objectid</code> fields are not compared.</li>
</ul>

<h3>Changes listed</h3>
<p><b>Problem</b> (red): very likely a mistake. <b>Review</b> (yellow): check that it was intended.
<b>Info</b> (blue): for information.</p>
<table cellspacing="0" cellpadding="4" style="border-collapse:collapse; width:100%;">
<tr><th align="left">Change</th><th align="left">Severity</th><th align="left">Meaning</th></tr>
{_CHANGE_ROWS}
</table>

<h3>Output</h3>
<ul>
<li><b>Add Changes Layer</b>: a memory layer <i>EA changes</i> with one feature per changed EA (fields
<i>change, severity, geocode, name, field, old_value, new_value, note, source</i>), coloured by change.</li>
<li><b>Export Excel</b>: <code>&lt;citymun code&gt;_EA Change Check.xlsx</code> in the output folder, with a
<b>Summary</b> sheet (the layers, the totals and the count of each change) and a <b>Changes</b> sheet (one row
per change, with filters).</li>
</ul>

<h3>Troubleshooting</h3>
<ul>
<li>A layer is greyed out: it has no EA geocode field (see <i>How EAs are matched</i>), or it is ticked in the
other list.</li>
<li>Many <i>Shape changed</i> rows with an area change near 0: the vertices moved very slightly (e.g. after
matching vertices or reprojecting). Untick <b>List shape-only changes</b> to hide them.</li>
<li>Many <i>Removed</i> / <i>Added</i> pairs: the EAs were renumbered, or the old and new layers use different
geocode fields.</li>
<li><i>Cannot write the file</i>: the workbook is open in Excel. Close it and export again.</li>
<li><i>Invalid coordinates</i> on every EA of a layer: the layer probably has the wrong CRS set (e.g. UTM
coordinates in a layer marked EPSG:4326). Check the layer's CRS in its properties.</li>
<li>Unsaved edits in the new layer are included (the layer is read as it is in QGIS).</li>
</ul>
"""


def make_dialog_class():
    from qgis.core import QgsCoordinateTransform, QgsProject, QgsRectangle, QgsVectorLayer, QgsWkbTypes
    from qgis.PyQt import QtWidgets
    from qgis.PyQt.QtCore import QEvent, QSize, Qt, pyqtSignal
    from qgis.PyQt.QtGui import QBrush, QColor

    LAYER_ID_ROLE = Qt.UserRole
    LIKELY_ROLE = Qt.UserRole + 1
    USABLE_ROLE = Qt.UserRole + 2

    def button(label, height=32):
        b = QtWidgets.QPushButton(label)
        b.setFixedHeight(height)
        return b

    class CompactList(QtWidgets.QListWidget):
        def sizeHint(self):
            return QSize(super().sizeHint().width(), 110)

    class LayerCheckDelegate(QtWidgets.QStyledItemDelegate):
        """Clicking anywhere on a layer row toggles its checkbox."""

        def editorEvent(self, event, model, option, index):
            if not (index.flags() & Qt.ItemIsUserCheckable) or not (index.flags() & Qt.ItemIsEnabled):
                return False
            if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                current = index.data(Qt.CheckStateRole)
                model.setData(index, Qt.Unchecked if current == Qt.Checked else Qt.Checked, Qt.CheckStateRole)
                return True
            return False

    class LayerChecklist(QtWidgets.QWidget):
        """The project's polygon layers, one checkbox each, with Select All / Clear. Layers without an EA
        geocode are greyed out; a layer ticked in the other list is greyed out too."""
        changed = pyqtSignal()

        def __init__(self, tooltip):
            super().__init__()
            lay = QtWidgets.QVBoxLayout(self)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(4)
            row = QtWidgets.QHBoxLayout()
            self.all_btn = button("Select All", 24)
            self.all_btn.setToolTip("Tick every EA layer that is not ticked in the other list.")
            self.all_btn.clicked.connect(lambda: self._tick_all(True))
            self.none_btn = button("Clear", 24)
            self.none_btn.setToolTip("Untick every layer in this list.")
            self.none_btn.clicked.connect(lambda: self._tick_all(False))
            row.addWidget(self.all_btn)
            row.addWidget(self.none_btn)
            lay.addLayout(row)
            self.list = CompactList()
            self.list.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
            self.list.setAlternatingRowColors(True)
            self.list.setToolTip(tooltip)
            self.list.setItemDelegate(LayerCheckDelegate(self.list))
            self.list.setMinimumHeight(110)
            self.list.itemChanged.connect(lambda _item: self.changed.emit())
            lay.addWidget(self.list, 1)
            self.blocked = set()

        def items(self):
            return [self.list.item(i) for i in range(self.list.count())]

        def checked_ids(self):
            return {i.data(LAYER_ID_ROLE) for i in self.items() if i.checkState() == Qt.Checked}

        def layers(self):
            prj = QgsProject.instance()
            found = (prj.mapLayer(i.data(LAYER_ID_ROLE)) for i in self.items() if i.checkState() == Qt.Checked)
            return [lyr for lyr in found if lyr is not None]

        def fill(self):
            checked = self.checked_ids()
            layers = [lyr for lyr in QgsProject.instance().mapLayers().values()
                      if isinstance(lyr, QgsVectorLayer) and lyr.geometryType() == QgsWkbTypes.PolygonGeometry]
            rows = [(lyr, key_source(lyr.fields().names()) is not None) for lyr in layers]
            rows = [(lyr, usable, usable and looks_like_ea(lyr)) for lyr, usable in rows]
            rows.sort(key=lambda r: (not r[2], not r[1], r[0].name().lower()))
            self.list.blockSignals(True)
            self.list.clear()
            for lyr, usable, likely in rows:
                item = QtWidgets.QListWidgetItem(lyr.name())
                item.setData(LAYER_ID_ROLE, lyr.id())
                item.setData(LIKELY_ROLE, likely)
                item.setData(USABLE_ROLE, usable)
                item.setCheckState(Qt.Checked if usable and lyr.id() in checked else Qt.Unchecked)
                if not usable:
                    item.setToolTip(f"No EA geocode field. Expected one of: {', '.join(KEY_FIELDS)}, "
                                    "or bgy_geocode + ean.")
                else:
                    item.setToolTip(f"{lyr.featureCount()} features; geocode: "
                                    f"{key_text(key_source(lyr.fields().names()))}")
                if not likely:
                    item.setForeground(QBrush(QColor("#9e9e9e")))
                self.list.addItem(item)
            self.list.blockSignals(False)
            self.block_layers(self.blocked)

        def block_layers(self, ids):
            """Grey out the layers ticked in the other list."""
            self.blocked = set(ids)
            self.list.blockSignals(True)
            for item in self.items():
                usable = bool(item.data(USABLE_ROLE))
                blocked = item.data(LAYER_ID_ROLE) in self.blocked
                if blocked or not usable:
                    item.setCheckState(Qt.Unchecked)
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable if usable and not blocked
                              else Qt.NoItemFlags)
            self.list.blockSignals(False)

        def _tick_all(self, on):
            self.list.blockSignals(True)
            for item in self.items():
                can = bool(item.flags() & Qt.ItemIsEnabled) and item.data(LIKELY_ROLE)
                item.setCheckState(Qt.Checked if on and can else Qt.Unchecked)
            self.list.blockSignals(False)
            self.changed.emit()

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
            self.setMinimumSize(950, 640)
            self.resize(1240, 800)
            self.iface = iface
            self.result = None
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
            tabs.addTab(self._main_tab(th), "Change Check")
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

            prj = QgsProject.instance()
            prj.layersAdded.connect(self.refresh_layers)
            prj.layersRemoved.connect(self.refresh_layers)
            self.refresh_layers()

        # ───────────── layout ─────────────
        def _main_tab(self, th):
            page = QtWidgets.QWidget()
            lay = QtWidgets.QHBoxLayout(page)

            left = QtWidgets.QWidget()
            lv = QtWidgets.QVBoxLayout(left)
            lv.setContentsMargins(0, 0, 0, 0)
            hint = QtWidgets.QLabel("Tick the old EA layer(s) and the new EA layer(s). The ticked layers of each "
                                    "list are merged and matched on the EA geocode.")
            hint.setWordWrap(True)
            hint.setStyleSheet(f"color:{th['hint']}; font-size:11px;")
            lv.addWidget(hint)

            old_box = QtWidgets.QGroupBox("1. Old EA layers")
            QtWidgets.QVBoxLayout(old_box).addWidget(
                self._list("old", "The EAs as they were (before editing)."))
            new_box = QtWidgets.QGroupBox("2. New EA layers")
            QtWidgets.QVBoxLayout(new_box).addWidget(
                self._list("new", "The EAs now (after editing)."))
            lv.addWidget(old_box, 1)
            lv.addWidget(new_box, 1)

            opt_box = QtWidgets.QGroupBox("3. Options")
            ov = QtWidgets.QFormLayout(opt_box)
            self.min_area = QtWidgets.QDoubleSpinBox()
            self.min_area.setRange(0.0, 1e9)
            self.min_area.setDecimals(2)
            self.min_area.setValue(DEFAULT_MIN_AREA_CHANGE)
            self.min_area.setToolTip("An area difference of at least this is 'Area changed' (Review); a smaller "
                                     "one is 'Shape changed' (Info).")
            ov.addRow("Minimum area change (m²):", self.min_area)
            self.attr_chk = QtWidgets.QCheckBox("Compare attributes")
            self.attr_chk.setChecked(True)
            self.shape_chk = QtWidgets.QCheckBox("List shape-only changes")
            self.shape_chk.setChecked(True)
            self.shape_chk.setToolTip("List EAs whose vertices moved but whose area changed by less than the "
                                      "minimum area change.")
            ov.addRow(self.attr_chk)
            ov.addRow(self.shape_chk)
            lv.addWidget(opt_box)

            out_box = QtWidgets.QGroupBox("4. Output folder")
            ob = QtWidgets.QHBoxLayout(out_box)
            self.out_edit = QtWidgets.QLineEdit(os.path.join(os.path.expanduser("~"), "Downloads"))
            browse = QtWidgets.QPushButton("…")
            browse.setFixedWidth(30)
            browse.clicked.connect(self.pick_folder)
            ob.addWidget(self.out_edit)
            ob.addWidget(browse)
            lv.addWidget(out_box)

            self.run_btn = QtWidgets.QPushButton("Compare")
            self.run_btn.setMinimumHeight(34)
            self.run_btn.setStyleSheet("QPushButton { background:#1565c0; color:white; font-weight:bold;"
                                       " border-radius:4px; } QPushButton:disabled { background:#90a4ae; }")
            self.run_btn.clicked.connect(self.run)
            lv.addWidget(self.run_btn)
            self.clear_btn = QtWidgets.QPushButton("Clear Results")
            self.clear_btn.clicked.connect(self.clear_results)
            lv.addWidget(self.clear_btn)
            self.progress = QtWidgets.QProgressBar()
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
            self.progress.setTextVisible(False)
            self.progress.setMaximumHeight(8)
            lv.addWidget(self.progress)
            scroll = QtWidgets.QScrollArea()
            scroll.setWidget(left)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            scroll.setFixedWidth(360)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            lay.addWidget(scroll)

            right = QtWidgets.QVBoxLayout()
            self.summary = QtWidgets.QLabel("Tick the old and the new EA layers and press Compare.")
            self.summary.setStyleSheet(f"font-weight:bold; color:{th['summary']};")
            self.summary.setWordWrap(True)
            right.addWidget(self.summary)

            split = QtWidgets.QSplitter(Qt.Vertical)
            self.stat_table = QtWidgets.QTableWidget(len(STAT_ROWS), 3)
            self.stat_table.setHorizontalHeaderLabels(["Old", "New", "Difference"])
            self.stat_table.setVerticalHeaderLabels([label for _, label in STAT_ROWS])
            self.stat_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
            self.stat_table.horizontalHeader().setStretchLastSection(True)
            split.addWidget(self.stat_table)

            lower = QtWidgets.QWidget()
            lw = QtWidgets.QVBoxLayout(lower)
            lw.setContentsMargins(0, 0, 0, 0)
            frow = QtWidgets.QHBoxLayout()
            frow.addWidget(QtWidgets.QLabel("Search:"))
            self.search = QtWidgets.QLineEdit()
            self.search.setPlaceholderText("geocode, name, field, value…")
            self.search.textChanged.connect(self.filter_rows)
            frow.addWidget(self.search)
            frow.addWidget(QtWidgets.QLabel("Show:"))
            self.show_combo = QtWidgets.QComboBox()
            self.show_combo.addItem("All changes", None)
            for sev in (PROBLEM, REVIEW, INFO):
                self.show_combo.addItem(f"{sev} only", ("sev", sev))
            for c in CHANGES:
                self.show_combo.addItem(c, ("change", c))
            self.show_combo.currentIndexChanged.connect(self.filter_rows)
            frow.addWidget(self.show_combo)
            lw.addLayout(frow)
            self.row_table = QtWidgets.QTableWidget(0, len(COLUMNS))
            self.row_table.setHorizontalHeaderLabels(COLUMNS)
            self.row_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
            self.row_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
            self.row_table.verticalHeader().setVisible(False)
            self.row_table.horizontalHeader().setStretchLastSection(True)
            self.row_table.cellDoubleClicked.connect(self.zoom_to_row)
            lw.addWidget(self.row_table)
            legend = QtWidgets.QLabel(" ".join(
                f'<span style="background:{SEVERITY_COLOURS[s][self.dark]};">&nbsp;{s}&nbsp;</span>'
                for s in (PROBLEM, REVIEW, INFO)) + "&nbsp; Double-click a row to zoom to the EA.")
            legend.setStyleSheet(f"color:{th['hint']}; font-size:11px;")
            lw.addWidget(legend)
            self.lower_tabs = QtWidgets.QTabWidget()
            self.lower_tabs.addTab(lower, "Changes")
            split.addWidget(self.lower_tabs)
            split.setSizes([200, 460])
            right.addWidget(split, 1)

            act_box = QtWidgets.QGroupBox("Actions")
            act = QtWidgets.QHBoxLayout(act_box)
            self.layer_btn = QtWidgets.QPushButton("Add Changes Layer")
            self.layer_btn.setToolTip("Add a map layer of the changed EAs, coloured by change.")
            self.layer_btn.clicked.connect(self.add_layer)
            self.export_btn = QtWidgets.QPushButton("Export Excel")
            self.export_btn.clicked.connect(self.export)
            self.open_btn = QtWidgets.QPushButton("Open Output Folder")
            self.open_btn.clicked.connect(self.open_folder)
            for b in (self.layer_btn, self.export_btn):
                b.setEnabled(False)
            act.addWidget(self.layer_btn)
            act.addWidget(self.export_btn)
            act.addWidget(self.open_btn)
            act.addStretch()
            right.addWidget(act_box)

            self.log = QtWidgets.QPlainTextEdit()
            self.log.setReadOnly(True)
            self.log.setMaximumHeight(120)
            self.log.setStyleSheet(th["log"])
            right.addWidget(self.log)
            lay.addLayout(right, 1)
            return page

        def _list(self, which, tooltip):
            lst = LayerChecklist(tooltip)
            setattr(self, f"{which}_list", lst)
            lst.changed.connect(self.sync_lists)
            return lst

        # ───────────── layers ─────────────
        def refresh_layers(self, *_):
            try:
                self.old_list.fill()
                self.new_list.fill()
                self.sync_lists()
            except RuntimeError:   # the window is being deleted
                pass

        def sync_lists(self):
            self.new_list.block_layers(self.old_list.checked_ids())
            self.old_list.block_layers(self.new_list.checked_ids())

        def closeEvent(self, event):
            prj = QgsProject.instance()
            for sig in (prj.layersAdded, prj.layersRemoved):
                try:
                    sig.disconnect(self.refresh_layers)
                except (TypeError, RuntimeError):
                    pass
            super().closeEvent(event)

        # ───────────── actions ─────────────
        def say(self, msg):
            self.log.appendPlainText(f"[{datetime.now():%H:%M:%S}] {msg}")
            QtWidgets.QApplication.processEvents()

        def pick_folder(self):
            d = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose a folder", self.out_edit.text())
            if d:
                self.out_edit.setText(os.path.normpath(d))

        def open_folder(self):
            d = self.out_edit.text()
            if os.path.isdir(d) and sys.platform == "win32":
                os.startfile(d)

        def clear_results(self):
            self.result = None
            self.row_table.setRowCount(0)
            for r in range(self.stat_table.rowCount()):
                for c in range(3):
                    self.stat_table.setItem(r, c, QtWidgets.QTableWidgetItem(""))
            self.lower_tabs.setTabText(0, "Changes")
            self.summary.setText("Tick the old and the new EA layers and press Compare.")
            for b in (self.layer_btn, self.export_btn):
                b.setEnabled(False)

        def run(self):
            old, new = self.old_list.layers(), self.new_list.layers()
            if not old or not new:
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, "Tick at least one old and one new EA layer.")
                return
            self.run_btn.setEnabled(False)
            self.progress.setRange(0, 0)
            QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
            t0 = time.time()
            try:
                self.result = run_compare(old, new, self.min_area.value(), self.attr_chk.isChecked(),
                                          self.shape_chk.isChecked(), step=self.say)
                ok, line = overall(self.result)
                self.fill_stats()
                self.fill_rows()
                self.summary.setText(f"{line}  — {time.time() - t0:.1f}s.")
                self.say(line)
                for change, n in counts_by_change(self.result["rows"]).items():
                    self.say(f"  {change}: {n}")
                self.export_btn.setEnabled(True)
                self.layer_btn.setEnabled(bool(self.result["rows"]))
            except Exception as exc:
                self.say(f"ERROR: {exc}")
                self.say(traceback.format_exc())
                QtWidgets.QMessageBox.critical(self, DIALOG_TITLE, str(exc))
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
                self.progress.setRange(0, 1)
                self.progress.setValue(1)
                self.run_btn.setEnabled(True)

        def fill_stats(self):
            th = THEMES[self.dark]
            for r, (k, _) in enumerate(STAT_ROWS):
                a, b = self.result["old"][k], self.result["new"][k]
                fmt = (lambda v: f"{v:,.2f}") if k == "area" else (lambda v: f"{v:,}")
                diff = b - a
                vals = [fmt(a), fmt(b), ("+" if diff > 0 else "") + fmt(diff)]
                for c, v in enumerate(vals):
                    item = QtWidgets.QTableWidgetItem(v)
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    if c == 2:
                        changed = abs(diff) > (0.005 if k == "area" else 0)
                        item.setBackground(QBrush(QColor(th["hit"] if changed else th["ok"])))
                    self.stat_table.setItem(r, c, item)
            self.stat_table.resizeColumnsToContents()

        def fill_rows(self):
            rows = self.result["rows"]
            t = self.row_table
            t.setSortingEnabled(False)
            t.setRowCount(len(rows))
            for r, row in enumerate(rows):
                colour = QBrush(QColor(SEVERITY_COLOURS[row["Severity"]][self.dark]))
                for c, col in enumerate(COLUMNS):
                    v = row[col]
                    item = QtWidgets.QTableWidgetItem("" if v is None else str(v))
                    item.setData(Qt.UserRole, r)
                    if c < 2:
                        item.setBackground(colour)
                    if c >= 5:
                        item.setToolTip(str(v))
                    t.setItem(r, c, item)
            t.resizeColumnsToContents()
            for c in (3, 5, 6, 7, 8, 9):
                t.setColumnWidth(c, min(t.columnWidth(c), 260))
            self.lower_tabs.setTabText(0, f"Changes ({len(rows)})")
            self.filter_rows()

        def filter_rows(self):
            q = self.search.text().strip().lower()
            want = self.show_combo.currentData()
            t = self.row_table
            shown = 0
            for r in range(t.rowCount()):
                cells = [t.item(r, c).text() if t.item(r, c) else "" for c in range(t.columnCount())]
                hit = not q or any(q in v.lower() for v in cells)
                if want:
                    hit = hit and cells[0 if want[0] == "change" else 1] == want[1]
                t.setRowHidden(r, not hit)
                shown += hit
            if self.result is not None:
                self.lower_tabs.setTabText(0, f"Changes ({shown} of {t.rowCount()})" if shown != t.rowCount()
                                           else f"Changes ({t.rowCount()})")

        def zoom_to_row(self, row, _col):
            if self.result is None or self.iface is None:
                return
            rec = self.result["rows"][self.row_table.item(row, 0).data(Qt.UserRole)]
            refs = rec["_new"] or rec["_old"]
            if not refs:
                return
            prj = QgsProject.instance()
            canvas = self.iface.mapCanvas()
            by_layer = {}
            for lid, fid in refs:
                by_layer.setdefault(lid, []).append(fid)
            box = QgsRectangle()
            box.setMinimal()
            found = False
            for lid, fids in by_layer.items():
                layer = prj.mapLayer(lid)
                if layer is None:
                    continue
                layer.selectByIds(fids)
                bb = layer.boundingBoxOfSelected()
                if bb.isEmpty() and bb.width() == 0 and bb.height() == 0:
                    continue
                xf = QgsCoordinateTransform(layer.crs(), canvas.mapSettings().destinationCrs(), prj)
                try:
                    box.combineExtentWith(xf.transformBoundingBox(bb))
                    found = True
                except Exception:
                    pass
                self.iface.setActiveLayer(layer)
            if not found:
                self.say("The EA's layer is no longer loaded, or the EA has no geometry.")
                return
            box.scale(1.3)
            canvas.setExtent(box)
            canvas.refresh()
            for lid, fids in by_layer.items():
                layer = prj.mapLayer(lid)
                if layer is not None:
                    canvas.flashFeatureIds(layer, fids)

        def add_layer(self):
            if self.result is None:
                return
            layer = changes_layer(self.result)
            QgsProject.instance().addMapLayer(layer)
            self.say(f"Added layer '{layer.name()}' ({layer.featureCount()} features).")

        def export(self):
            if self.result is None:
                return False
            folder = self.out_edit.text().strip()
            if not folder:
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, "Choose the output folder first.")
                return False
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"{output_prefix(self.result)}_EA Change Check.xlsx")
            try:
                write_report(self.result, path, self.min_area.value())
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


if "qgis" in sys.modules and not os.environ.get("EA_CHANGE_CHECK_NO_DIALOG"):
    _DIALOG = show_dialog()
elif "qgis" not in sys.modules:
    print(f"Run this script inside QGIS: GMD CO Processing > {TOOL_NAME}.")
