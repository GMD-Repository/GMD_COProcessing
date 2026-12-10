# -*- coding: utf-8 -*-
"""Read the loaded POPCEN / GeoPackage rows the way the writers' old SQL lookups read their tables.

The writers used to query a throwaway SQLite copy of these rows, where every value was stored as text
(``str(value or "")``) and a query naming a missing column failed, was ignored, and left the lookup empty.
Here a missing key reads as "" instead, so one absent field no longer empties a whole lookup.
"""


def text(row, key):
    """A value as the old lookup tables held it: text, "" for None / missing."""
    return str(row.get(key, "") or "")


def at_level(rows, level):
    """POPCEN rows whose geographic_level contains `level` (SQL ``LIKE '%level%'``, case-insensitive)."""
    level = level.lower()
    return [r for r in rows or () if level in text(r, "geographic_level").lower()]
