# -*- coding: utf-8 -*-
"""
Helper utilities for Excel loading in QGIS.
Fixes known Windows fatal exception (Access Violation 0xC0000005) caused by
openpyxl delegating to lxml's C libxml2 (which clashes with the libxml2 QGIS/GDAL
load) inside QGIS.

If openpyxl was imported *before* this module (by another plugin or earlier code),
it has already chosen lxml in many of its submodules (Element, xmlfile, write_cell...).
Rebinding names misses some, so every loaded ``openpyxl.*`` module is dropped and the
next import rebuilds them on the pure-Python xml.etree.
"""

import os
import sys
import threading

# Ensure environment variable is set as early as possible
os.environ["OPENPYXL_LXML"] = "False"

# Block lxml from being imported by openpyxl to prevent loading lxml.etree C library into memory
if "lxml" not in sys.modules:
    sys.modules["lxml"] = None
if "lxml.etree" not in sys.modules:
    sys.modules["lxml.etree"] = None


_lock = threading.Lock()
_patched = False


def _openpyxl_uses_lxml():
    xml_pkg = sys.modules.get("openpyxl.xml")
    if xml_pkg is not None and getattr(xml_pkg, "LXML", False):
        return True
    funcs = sys.modules.get("openpyxl.xml.functions")
    el = getattr(funcs, "Element", None) if funcs is not None else None
    return bool(el is not None and "lxml" in (getattr(el, "__module__", "") or ""))


def patch_openpyxl():
    """
    Ensure openpyxl strictly uses Python's standard library xml.etree instead of
    lxml. Safe to call repeatedly; the real work runs at most once.
    """
    global _patched
    os.environ["OPENPYXL_LXML"] = "False"

    if _patched or "openpyxl" not in sys.modules:
        return  # not imported yet -> env var makes it import without lxml

    with _lock:
        if _patched:
            return
        try:
            if not _openpyxl_uses_lxml():
                _patched = True
                return

            # openpyxl picks lxml-or-not at import in many modules (e.g. cell/_writer's
            # write_cell), so rebinding names misses some: drop every openpyxl module and
            # let the next import rebuild them on xml.etree (OPENPYXL_LXML is False now).
            for name in [n for n in sys.modules if n == "openpyxl" or n.startswith("openpyxl.")]:
                del sys.modules[name]
            _patched = True
        except Exception:
            pass


# Automatically execute on import
patch_openpyxl()
