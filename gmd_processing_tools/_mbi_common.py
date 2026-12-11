r"""Shared by the two tabs of the MBI Coverage Selector: _mbi_bgy_selector.py (Barangay Selector)
and _mbi_ea_selector.py (EA Selector): MBI field names, status values, colours, and the small
feature / geometry helpers both tabs use the same way.

Not a menu entry (file name starts with "_"). The tabs import it as `from _mbi_common import ...`;
mbi_coverage_selector.py puts this folder on sys.path and drops a stale copy from sys.modules
first, so an edited file is picked up when the window is rebuilt.
"""

# ===== MBI layer fields we read (written by EA_topochecker.py) =====
MBI_CASE_UUID = "case_uuid"
MBI_EA_NAME = "ea_name"          # EA name (only when the MBI layer was made from EA layers)
MBI_GEOCODE = "geocode"          # barangay geocode of the row's area
MBI_LEVEL = "mbi_level"
MBI_TYPE = "mbi_type"
MBI_NUM_BLDG = "num_bldg_pts"
MBI_BARANGAY = "barangay"
MBI_CITY_MUN = "city_mun"
STATUS_FIELD = "coverage_status"  # written by the EA Selector
STATUS_COVERED = "1_Covered"
STATUS_NOT_COVERED = "2_Not Covered"
STATUS_PARTIAL = "3_Partially Covered"   # split overlap: part of it has no covering barangay / EA yet
# MBI area left over after the chosen barangays' parts that still counts as covered (geometry
# rounding along barangay boundaries, not a real leftover): m², or this share of the MBI.
SLIVER_M2 = 0.5
SLIVER_SHARE = 0.001
DETECT_GONE = "No longer detected"     # remaining MBI the check no longer finds
# Status colours (table cells; text is forced dark so it stays readable in dark themes)
# Two families that never look alike: WARM / green = decision status, COOL = MBI level.
# All soft pastels (easy on the eyes; text stays dark on them).
COLOUR_PENDING = "#ffe0b2"     # soft peach: still to decide
COLOUR_COVERED = "#c8e6c9"     # soft green: chosen / covered
COLOUR_RELEASED = "#eceff1"    # pale grey: gives it up / not extended
COLOUR_PARTIAL = "#fff3c4"     # soft cream-yellow: partly covered
# MBI level: cool lavender -> blue -> aqua -> slate (darker = more severe), never a status colour.
LEVEL_COLOURS = {
    "1_": "#d9c8ee",   # Inter-Region            lavender
    "2_": "#d3d6f3",   # Inter-Province          periwinkle
    "3_": "#cfe3f6",   # Inter-City/Municipality sky blue
    "4_": "#d3edf0",   # Inter-Barangay          pale aqua
    "5_": "#e4e8eb",   # Within-Barangay         slate
}
LEVEL_NAMES = {"1_": "Inter-Region", "2_": "Inter-Province", "3_": "Inter-City/Mun",
               "4_": "Inter-Barangay", "5_": "Within-Barangay"}


# Role / Status column: plain words saying what a tick does.
TEXT_CHOOSE = ""   # untouched rows stay blank: the how-to line under the viewer explains the tick


def role_texts(mbi_type, unit):
    """(ticked text, not-chosen text, ticked tooltip, not-chosen tooltip) for one MBI type."""
    kind = (mbi_type or "").lower()
    if kind == "gap":
        return ("✔ Covers — its boundary is extended over the gap",
                "Not extended — stays as it is",
                f"\nThis {unit} absorbs the whole gap: its boundary is extended to fill it.",
                f"\nAnother {unit} absorbs the gap; this one is not changed.")
    if kind == "overlap":
        return ("✔ Covers — keeps the overlap",
                "✖ Gives up the overlap — cut out of it",
                f"\nThis {unit} keeps the overlapping area.",
                f"\nAnother {unit} keeps the overlap, so it is cut out of this {unit}.")
    return ("✔ Covers — takes this area",
            "✖ Gives up this area",
            f"\nThis {unit} takes the whole MBI area.",
            f"\nAnother {unit} takes the MBI area, so this {unit} gives it up.")


def _field_value(feature, field_name):
    """Safely read a field from a QgsFeature, returning None for NULL / missing."""
    if not field_name or feature.fields().indexOf(field_name) < 0:
        return None
    v = feature[field_name]
    if v is None or (hasattr(v, "isNull") and v.isNull()):
        return None
    return v


def _text(feature, field_name):
    v = _field_value(feature, field_name)
    return "" if v is None else str(v).strip()


def _pick_field(layer, candidates):
    """Return the first matching field name (case-insensitive) or None."""
    names = {f.name().lower(): f.name() for f in layer.fields()}
    for c in candidates:
        if c.lower() in names:
            return names[c.lower()]
    return None


def _norm_type(value):
    """'1_Gap' / 'gap' -> 'Gap', '2_Overlap' -> 'Overlap', '3_Disputed' -> 'Disputed'."""
    v = str(value or "").strip()
    low = v.lower()
    if "disput" in low:
        return "Disputed"
    if "overlap" in low:
        return "Overlap"
    if "gap" in low:
        return "Gap"
    return v


def _polygonal(geom):
    """Polygon part of a geometry (an intersection can add lines / points), or None."""
    from qgis.core import QgsGeometry, QgsWkbTypes
    if geom is None or geom.isNull() or geom.isEmpty():
        return None
    if geom.type() == QgsWkbTypes.PolygonGeometry:
        return geom
    polys = [QgsGeometry(p) for p in geom.asGeometryCollection()
             if p.type() == QgsWkbTypes.PolygonGeometry and not p.isEmpty()]
    if not polys:
        return None
    return QgsGeometry.unaryUnion(polys) if len(polys) > 1 else polys[0]


def _area(geom, da=None):
    """Area in m² (QgsDistanceArea with an ellipsoid), 0 for no geometry."""
    if geom is None or geom.isNull() or geom.isEmpty():
        return 0.0
    return da.measureArea(geom) if da is not None else geom.area()


def _pct(share):
    """0.4 -> '40%', never rounding a part to a misleading 0% / 100%."""
    if 0 < share < 0.01:
        return "<1%"
    if 0.99 < share < 1:
        return ">99%"
    return f"{100 * share:.0f}%"


# Fields the MBI Checker reads from each barangay layer ('geocode' is required: areas
# without it cannot be matched to a barangay; 'boundary' = Contested marks disputed areas).
CHECKER_REQUIRED_FIELDS = ["geocode"]
# Child-algorithm chatter the checker's feedback receives; kept out of the log.
_NOISY_LOG = ("Results:", "Packaging layer", "Using specified destination CRS",
              "Setting output type", "No spatial index", "Scratch layer queued",
              "Done setting layer style", "Exporting Overlap Layer")


def infer_mbi_type(layer_name):
    name = layer_name.lower()
    if "overlap" in name and "gap" not in name:
        return "Overlap"
    if "gap" in name and "overlap" not in name:
        return "Gap"
    return ""


LEFT_WIDTH = 315


class _Cancelled(Exception):
    pass
