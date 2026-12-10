# -*- coding: utf-8 -*-
"""PyQGIS helpers: EA source layers, their geocodes, the EA polygons per City/Mun, source identity."""

import os
import re

import pandas as pd

from .geocode import polygon_geocode

def layer_geometry_source(lyr):
    """What to give the GeoPackage writer for one ticked EA layer.

    A layer stored in a file becomes its URI with an explicit '|layername=' (so only that table is read,
    and a layer filter / subset string is kept). Any other layer (memory, scratch) is passed as the layer.
    """
    src = lyr.source()
    base = src.split("|")[0]
    if lyr.providerType() != "ogr" or not os.path.exists(base):
        return lyr
    if "|layername=" not in src:
        try:
            from qgis.core import QgsProviderRegistry
            table = QgsProviderRegistry.instance().decodeUri("ogr", src).get("layerName")
        except Exception:  # noqa: BLE001
            table = None
        if table:
            rest = src[len(base):]
            src = f"{base}|layername={table}{rest}"
    return src


def text_field(name):
    """A string QgsField (QMetaType on QGIS 3.38+, where the QVariant form is deprecated)."""
    from qgis.core import Qgis, QgsField
    if Qgis.versionInt() >= 33800:
        from qgis.PyQt.QtCore import QMetaType
        return QgsField(name, getattr(QMetaType, "QString", None) or QMetaType.Type.QString)
    from qgis.PyQt.QtCore import QVariant
    return QgsField(name, QVariant.String)


def city_polygons(sources, codes, step=print):
    """Exactly the EA polygons of each City/Mun in `codes`, read from the loaded EA sources in ONE pass.

    Each polygon's City/Mun comes from its own codes (polygon_geocode), never from the file name. Polygons of
    other City/Muns are left out; polygons with no usable geocode are counted. An exact duplicate (same geocode
    and same geometry, e.g. the same EA in two loaded files) is kept once. The 'geocode' field of each result
    layer is the 14-digit code, so the GeoPackage writer reads the right City/Mun.

    Returns ({code: (memory layer, {"kept", "duplicates", "same_shape"})}, no_geocode_count).
    """
    from qgis.core import (QgsCoordinateTransform, QgsCoordinateTransformContext, QgsFeature, QgsProject,
                           QgsVectorLayer)
    codes = set(codes)
    layers = [lyr for src in sources for lyr in ea_source_layers(src)]
    crs = layers[0].crs() if layers else None
    names = []
    for lyr in layers:
        for f in lyr.fields():
            n = f.name()
            if n.lower() not in ("fid", "geocode") and n not in names:
                names.append(n)

    out, feats, stats, seen, shapes = {}, {}, {}, {}, {}
    for code in codes:
        lyr = QgsVectorLayer(f"MultiPolygon?crs={crs.authid() if crs else 'EPSG:4326'}", f"ea_{code}", "memory")
        if crs is not None and crs.isValid():
            lyr.setCrs(crs)
        lyr.dataProvider().addAttributes([text_field("geocode")] + [text_field(n) for n in names])
        lyr.updateFields()
        out[code], feats[code], seen[code], shapes[code] = lyr, [], set(), {}
        stats[code] = {"kept": 0, "duplicates": 0, "same_shape": 0}
    no_geocode = 0
    ctx = QgsProject.instance().transformContext() or QgsCoordinateTransformContext()
    for lyr in layers:
        tr = QgsCoordinateTransform(lyr.crs(), crs, ctx) if crs and lyr.crs() != crs else None
        fnames = [f.name() for f in lyr.fields()]
        for feat in lyr.getFeatures():
            if not feat.hasGeometry() or feat.geometry().isEmpty():
                continue
            attrs = {n: feat[n] for n in fnames}
            gc = polygon_geocode(attrs)
            if not gc:
                no_geocode += 1
                continue
            code = gc[:5]
            if code not in codes:
                continue
            geom = feat.geometry()
            if tr is not None:
                geom.transform(tr)
            geom.convertToMultiType()
            wkb = geom.asWkb()
            shape = wkb.data() if hasattr(wkb, "data") else bytes(wkb)
            if (gc, shape) in seen[code]:
                stats[code]["duplicates"] += 1
                continue
            seen[code].add((gc, shape))
            if shape in shapes[code] and shapes[code][shape] != gc:
                stats[code]["same_shape"] += 1
                step(f"    note: EA {gc} has the same shape as EA {shapes[code][shape]} (both kept)")
            shapes[code].setdefault(shape, gc)
            f = QgsFeature(out[code].fields())
            f.setGeometry(geom)
            f.setAttributes([gc] + [None if attrs.get(n) is None or str(attrs.get(n)) == "NULL"
                                    else str(attrs.get(n)) for n in names])
            feats[code].append(f)
    result = {}
    for code in codes:
        out[code].dataProvider().addFeatures(feats[code])
        stats[code]["kept"] = len(feats[code])
        result[code] = (out[code], stats[code])
    return result, no_geocode


def ea_source_layers(source):
    """Polygon layers of an EA source: a layer object, a project layer id, a 'file|layername=' URI or a file
    (every polygon table in it)."""
    from qgis.core import QgsProject, QgsVectorLayer, QgsWkbTypes
    from .db.database import get_gpkg_polygon_layer_info
    if not isinstance(source, str):
        layers = [source]
    elif QgsProject.instance().mapLayer(source) is not None:
        layers = [QgsProject.instance().mapLayer(source)]
    elif "|layername=" in source:
        layers = [QgsVectorLayer(source, os.path.basename(source.split("|")[0]), "ogr")]
    else:
        try:
            _, tables, _ = get_gpkg_polygon_layer_info(source)
        except Exception:  # noqa: BLE001
            tables = []
        base = os.path.splitext(os.path.basename(source))[0]
        layers = [QgsVectorLayer(f"{source}|layername={t}" if t else source, f"{base} - {t}" if t else base, "ogr")
                  for t in (tables or [None])]
    return [lyr for lyr in layers if isinstance(lyr, QgsVectorLayer) and lyr.isValid()
            and lyr.geometryType() == QgsWkbTypes.PolygonGeometry]


def ea_layer_check(lyr, sample=200):
    """(ok, reason): an EA layer is usable when its polygons' geocodes can be worked out from any of their code
    fields (geocode, ea_geocode, bgy_geocode + ean, or province / city-mun / barangay codes + ean). Name columns
    such as city_mun are not required."""
    from qgis.core import QgsFeatureRequest
    names = [f.name() for f in lyr.fields()]
    if not {n.lower() for n in names} & {"ean", "ea", "ea_code", "ea_geocode", "psgc_ea", "new_ean"}:
        return False, "no EA number field (ean / ea / ea_geocode / new_ean): a barangay or other layer"
    seen = 0
    for feat in lyr.getFeatures(QgsFeatureRequest().setLimit(sample)):
        seen += 1
        if len(polygon_geocode({n: feat[n] for n in names})) >= 8:
            return True, ""
    if not seen:
        return False, "no features"
    return False, ("no EA geocode found: needs geocode / ea_geocode, or bgy_geocode + ean, or province, "
                   "city-mun and barangay codes + ean")


def read_ea_frame(source):
    """(DataFrame, skipped): the EA polygons of a source, one row per polygon with its fields, 'geocode' worked
    out by polygon_geocode and the source name. Polygons whose geocode cannot be worked out are counted in
    `skipped` and left out. Unlike the original's load_gpkg_data, no fixed set of columns is required."""
    rows, skipped = [], 0
    for lyr in ea_source_layers(source):
        names = [f.name() for f in lyr.fields()]
        src_name = os.path.basename(lyr.source().split("|")[0]) if lyr.providerType() == "ogr" else lyr.name()
        for feat in lyr.getFeatures():
            if not feat.hasGeometry() or feat.geometry().isEmpty():
                continue
            attrs = {n: feat[n] for n in names}
            gc = polygon_geocode(attrs)
            if len(gc) < 8:
                skipped += 1
                continue
            row = {n: (None if v is None or str(v) == "NULL" else v) for n, v in attrs.items()}
            row["geocode"] = gc
            row["layer_source"] = lyr.name()
            row["source_file"] = src_name
            row["geom_status"] = geom_label(feat)
            rows.append(row)
    return pd.DataFrame(rows), skipped


def geom_label(feat):
    from qgis.core import QgsWkbTypes
    try:
        return QgsWkbTypes.displayString(feat.geometry().wkbType())
    except Exception:  # noqa: BLE001
        return "Polygon"


def gpkg_feature_count(path):
    """Features in the (single) layer of a written GeoPackage, or -1 if it cannot be opened."""
    from qgis.core import QgsVectorLayer
    lyr = QgsVectorLayer(path, "check", "ogr")
    return lyr.featureCount() if lyr.isValid() else -1


def source_key(src):
    """Identity of an EA source: (file, table), table '*' for a whole file; ('layer', id) for a memory layer."""
    if isinstance(src, str):
        base, _, rest = src.partition("|")
        m = re.search(r"layername=([^|]+)", rest)
        return (os.path.normcase(os.path.abspath(base)), m.group(1) if m else "*")
    try:
        return ("layer", src.id())
    except Exception:  # noqa: BLE001
        return ("obj", id(src))


def same_source(a, b):
    """True when two source keys read the same polygons (same file and table, or the whole file)."""
    return a[0] == b[0] and (a[1] == b[1] or "*" in (a[1], b[1]))
