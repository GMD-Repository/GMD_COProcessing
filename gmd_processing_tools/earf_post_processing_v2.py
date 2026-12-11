# -*- coding: utf-8 -*-
r"""EARF Post-Processing (v2) - match POPCEN, Preliminary EARF and EA GeoPackages on geocode, then export deliverables.

Same matching rules and deliverable writers as EARF Post-Processing, in the house window layout: sources and
Match on the left, the matched list, checks and exports on the right. No database: the sources are read
straight from the files / layers and kept in memory while the window is open.

Steps:
  1. Load the sources (2024 POPCEN Excel, Preliminary EARF Excel, EA GeoPackages: ticked project layers,
     files or a folder).
  2. Match Sources: outer join on geocode; each row gets a match status (which sources have it).
  3. Review the list (search, City/Mun, Show, EA Type, Flags), then export the final deliverables
     (<pppmm>_ea2026.gpkg, final EARF, MIS and PCD workbooks), the Output Summary and the validation reports.

How to run:
  - From the GMD CO Processing panel: select "EARF Post-Processing (v2)" and click "Run".
  - From the QGIS menu: GMD CO Processing > EA Tools > EARF Post-Processing (v2).
"""

# Menu / panel entry (read by the GMD CO Processing plugin)
TOOL_NAME = "EARF Post-Processing (v2)"
TOOL_GROUP = "EA Tools"
TOOL_ICON = "icons/earf_post_processing_v2.svg"

import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__)) if "__file__" in globals() else os.getcwd()
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

# Reload this tool's package each run so edits take effect without restarting QGIS.
for _mod_name in list(sys.modules):
    if _mod_name.startswith("_earf_v2"):
        del sys.modules[_mod_name]

from _earf_v2.config import DIALOG_NAME  # noqa: E402
from _earf_v2.ui.dialog import make_dialog_class  # noqa: E402


# ================= ENTRY POINT =================
def show_dialog():
    """Open the EARF Post-Processing (v2) window (non-modal, so the map stays usable)."""
    from qgis.PyQt.QtWidgets import QApplication, QDialog

    try:
        while QApplication.overrideCursor() is not None:
            QApplication.restoreOverrideCursor()
    except Exception:  # noqa: BLE001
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


if "qgis" in sys.modules and not os.environ.get("EARF_POST_PROCESSING_NO_DIALOG"):
    _DIALOG = show_dialog()
elif "qgis" not in sys.modules:
    print("Run this script inside QGIS: GMD CO Processing > EA Tools > EARF Post-Processing (v2).")
