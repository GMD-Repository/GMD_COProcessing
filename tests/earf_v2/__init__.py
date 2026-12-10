"""Tests of gmd_processing_tools/_earf_v2 (EARF Post-Processing v2).

Run from the repository root with QGIS's Python (the shared _coprocessing engine imports qgis):

    & "C:\\Program Files\\QGIS 3.40.10\\bin\\python-qgis-ltr.bat" -m unittest discover -s tests -t . -v
"""
import atexit
import os
import sys

TOOLS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "gmd_processing_tools"))
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

from qgis.core import QgsApplication  # noqa: E402

if QgsApplication.instance() is None:
    QGS_APP = QgsApplication([], False)
    QGS_APP.initQgis()
    atexit.register(QGS_APP.exitQgis)
