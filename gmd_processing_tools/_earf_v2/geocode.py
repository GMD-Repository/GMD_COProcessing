# -*- coding: utf-8 -*-
"""EA geocode helpers: EAN to 6 digits, a stored geocode to 14 digits, a polygon's geocode from its fields."""

import re

from .core.algorithm import GPKG_EARF_FIELDS, build_geocode, to_whole_number_str

def _ean6(value):
    s = to_whole_number_str(value)
    if s.isdigit() and len(s) < 6:
        s = f"{int(s):03d}000" if len(s) <= 3 else f"{int(s):06d}"
    return s


def norm_geocode(value):
    """14-digit EA geocode from a stored value: digits only; a 16-digit code with the region in front
    (e.g. 0600604015001000) loses the 2 region digits."""
    s = str(value if value is not None else "").strip()
    if s.endswith(".0"):
        s = s[:-2]
    s = re.sub(r"\D", "", s)
    return s[2:] if len(s) == 16 else s


def polygon_geocode(attrs):
    """The 14-digit geocode of one EA polygon, found from whatever code fields it has."""
    lower = {str(k).strip().lower(): v for k, v in attrs.items() if k is not None}
    for key in ("geocode", "ea_geocode", "psgc_ea"):
        gc = norm_geocode(lower.get(key))
        if len(gc) == 14:
            return gc
    bgy = norm_geocode(lower.get("bgy_geocode"))
    bgy = bgy[2:] if len(bgy) == 10 else bgy  # region-prefixed barangay code
    ean = next((v for v in (lower.get("ean"), lower.get("ea")) if v is not None and str(v).strip()
                and str(v) != "NULL"), "")
    ean = re.sub(r"\D", "", str(ean)[:-2] if str(ean).endswith(".0") else str(ean))
    if len(bgy) == 8 and ean:
        return bgy + ean.zfill(6)
    gc = norm_geocode(build_geocode(attrs, GPKG_EARF_FIELDS))
    return gc if len(gc) >= 8 else ""
