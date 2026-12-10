# -*- coding: utf-8 -*-
"""EARF Post-Processing (v2): the code behind gmd_processing_tools/earf_post_processing_v2.py.

The leading underscore keeps this package out of the GMD CO Processing menu. Modules:
  config    list / filter choices, window texts, deliverable file names
  geocode   EAN and geocode normalisation
  readers   POPCEN / Preliminary EARF / EA polygon rows (no database)
  matching  Match Sources (outer join on geocode)
  store     MemoryStore: the loaded rows behind the original's writers
  layers    PyQGIS: EA source layers, polygons per City/Mun
  export    the Export Deliverables job (runs in the worker thread)
  ui        the window (dialog), its styles / Help tab, the Review Deliverables window (qa_dialog)
  core, db  the rules and deliverable writers this tool uses, copied from _coprocessing (commit a7f18b3) so this
            package does not import _coprocessing
"""

# First, as _coprocessing/__init__.py did: keeps openpyxl off lxml, which crashes QGIS on Windows.
from .core import excel_utils  # noqa: F401

