# -*- coding: utf-8 -*-
"""The EARF Post-Processing (v2) window: sources, Match, the matched list, checks and exports."""

import os
import time

from ..db.database import (
    DEFAULT_FINAL_EXPORT_ROOT,
    _match_hier_names,
    find_earf_files_in_folder,
    find_gpkg_files_in_folder,
    find_popcen_files_in_folder,
    is_valid_mun_name,
)

from ..config import (
    DEFAULT_PAGE_SIZE,
    DIALOG_NAME,
    DIALOG_SUBTITLE,
    DIALOG_TITLE,
    EA_TYPE_CHOICES,
    EA_TYPE_COLOURS,
    FLAG_CHOICES,
    LEFT_WIDTH,
    NO_RESULTS,
    PAGE_SIZES,
    STATUS_CHOICES,
    STATUS_COLOURS,
    STATUS_TEXT,
    TABLE_COLUMNS,
    clean_name,
    deliverable_names,
)
from ..export import write_deliverables
from ..layers import (
    ea_layer_check,
    layer_geometry_source,
    read_ea_frame,
    same_source,
    source_key,
)
from ..matching import match_sources
from ..readers import gpkg_rows_from_frame, read_earf_file, read_popcen_file
from ..store import MemoryStore
from .help import HELP_HTML
from .icons import icon as lucide_icon, icon_file, set_icons
from .widgets import Spinner
from .style import (TOKENS, font_scale, is_dark, keyboard_rings, quiet_tables, repolish, scale_px, styled_popups,
                    themed_help,
                    window_qss)

# Window icon: gmd_processing_tools/ + the tool script's TOOL_ICON
_HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOL_ICON = "icons/earf_post_processing_v2.svg"

def make_dialog_class():
    from qgis.core import QgsProject, QgsVectorLayer, QgsWkbTypes
    from qgis.PyQt import QtWidgets
    from qgis.PyQt.QtCore import QEvent, QSize, Qt, QThread, QTimer, pyqtSignal
    from qgis.PyQt.QtGui import QBrush, QColor, QIcon

    LAYER_ID_ROLE = Qt.UserRole
    SCALE = font_scale()  # follow the font size chosen in QGIS options

    def group(title=""):
        box = QtWidgets.QGroupBox(title)
        return box, QtWidgets.QVBoxLayout(box)

    def button(text, height=32, icon=None, role=None):
        b = QtWidgets.QPushButton(text)
        if icon:
            b.setProperty("lucide", icon)  # drawn by icons.set_icons in the theme's colours
        if role:
            b.setProperty("role", role)  # styled by style.window_qss
        b.setFixedHeight(scale_px(height, SCALE))
        return b

    class Worker(QThread):
        """Runs job(step, progress, cancelled) off the GUI thread."""
        line = pyqtSignal(str)
        pct = pyqtSignal(int)
        done = pyqtSignal(object, str)

        def __init__(self, job):
            super().__init__()
            self.job = job
            self.stop = False

        def run(self):
            try:
                result = self.job(self.line.emit, self.pct.emit, lambda: self.stop)
                self.done.emit(result, "")
            except Exception as err:  # noqa: BLE001 - shown to the user
                self.done.emit(None, str(err) or err.__class__.__name__)

    class CompactList(QtWidgets.QListWidget):
        def sizeHint(self):
            return QSize(super().sizeHint().width(), 90)

    class LayerCheckDelegate(QtWidgets.QStyledItemDelegate):
        """Clicking anywhere on a layer row toggles its checkbox."""

        def editorEvent(self, event, model, option, index):
            if not (index.flags() & Qt.ItemIsUserCheckable) or not (index.flags() & Qt.ItemIsEnabled):
                return False
            if event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
                cur = index.data(Qt.CheckStateRole)
                model.setData(index, Qt.Unchecked if cur == Qt.Checked else Qt.Checked, Qt.CheckStateRole)
                return True
            return False

    class Dialog(QtWidgets.QDialog):
        def __init__(self, iface, parent=None):
            super().__init__(parent)
            self.setObjectName(DIALOG_NAME)
            self.setWindowTitle(f"{DIALOG_TITLE} (v2) — EA Tools")
            icon = os.path.join(_HERE, TOOL_ICON)
            if os.path.exists(icon):
                self.setWindowIcon(QIcon(icon))
            self.setWindowFlags(self.windowFlags() | Qt.WindowMinimizeButtonHint | Qt.WindowMaximizeButtonHint)
            self.setAttribute(Qt.WA_DeleteOnClose, True)
            self.setMinimumSize(980, 640)
            self.resize(1280, 820)

            self.iface = iface
            self.db = MemoryStore()  # no database: everything stays in memory while the window is open
            self.worker = None
            self.page = 0
            self.page_size = DEFAULT_PAGE_SIZE
            self.total = 0
            self.is_dark = is_dark(self)

            root = QtWidgets.QVBoxLayout(self)
            root.setContentsMargins(12, 12, 12, 12)
            root.setSpacing(8)
            header = QtWidgets.QHBoxLayout()
            header.setSpacing(12)
            mark = QtWidgets.QLabel()
            mark.setPixmap(QIcon(icon).pixmap(scale_px(36, SCALE), scale_px(36, SCALE)))
            mark.setAlignment(Qt.AlignTop)
            header.addWidget(mark)
            titles = QtWidgets.QVBoxLayout()
            titles.setSpacing(2)
            self.title_label = QtWidgets.QLabel(DIALOG_TITLE)
            self.title_label.setObjectName("title")
            titles.addWidget(self.title_label)
            self.sub_label = QtWidgets.QLabel(DIALOG_SUBTITLE)
            self.sub_label.setObjectName("byline")
            self.sub_label.setWordWrap(True)
            titles.addWidget(self.sub_label)
            header.addLayout(titles, 1)
            root.addLayout(header)
            self.sep_line = QtWidgets.QFrame()
            self.sep_line.setObjectName("divider")
            root.addWidget(self.sep_line)

            self.tabs = QtWidgets.QTabWidget()
            self.tabs.addTab(self._build_main_tab(), "EARF Post-Processing")
            self.tabs.addTab(self._build_help_tab(), "Help and Information")
            root.addWidget(self.tabs, 1)

            close_row = QtWidgets.QHBoxLayout()
            close_row.addStretch()
            close_btn = button("Close")
            close_btn.setMinimumWidth(100)
            close_btn.clicked.connect(self.close)
            close_row.addWidget(close_btn)
            root.addLayout(close_row)

            self.export_root.setText(DEFAULT_FINAL_EXPORT_ROOT if os.path.isdir(DEFAULT_FINAL_EXPORT_ROOT) else "")
            self.fill_layers()
            QgsProject.instance().layersAdded.connect(self.fill_layers)
            QgsProject.instance().layersRemoved.connect(self.fill_layers)
            keyboard_rings(self)
            styled_popups(self)
            quiet_tables(self, SCALE)
            self.apply_theme()
            self.refresh_sources()
            self.refresh_citymuns()
            self.reload()

        # ──────────────── construction ────────────────
        def _build_main_tab(self):
            tab = QtWidgets.QWidget()
            outer = QtWidgets.QHBoxLayout(tab)
            outer.setContentsMargins(6, 6, 6, 6)
            outer.setSpacing(8)

            # ── LEFT: sources, match, progress ──
            left = QtWidgets.QWidget()
            left.setFixedWidth(scale_px(LEFT_WIDTH, SCALE))
            ll = QtWidgets.QVBoxLayout(left)
            ll.setContentsMargins(0, 0, 0, 0)
            ll.setSpacing(6)

            box, lay = group("2024 POPCEN")
            self.pop_hint = self._hint()
            lay.addWidget(self.pop_hint)
            row = QtWidgets.QHBoxLayout()
            b1, b2 = button("Load Files…", 28, "file-plus"), button("Load Folder…", 28, "folder-open")
            b1.setToolTip("Read 2024 POPCEN Excel / CSV files.")
            b2.setToolTip("Read every POPCEN Excel / CSV file in a folder (and its subfolders).")
            b1.clicked.connect(lambda: self.import_files("popcen"))
            b2.clicked.connect(lambda: self.import_folder("popcen"))
            row.addWidget(b1)
            row.addWidget(b2)
            lay.addLayout(row)
            ll.addWidget(box)

            box, lay = group("Preliminary EARF")
            self.earf_hint = self._hint()
            lay.addWidget(self.earf_hint)
            row = QtWidgets.QHBoxLayout()
            b1, b2 = button("Load Files…", 28, "file-plus"), button("Load Folder…", 28, "folder-open")
            b1.setToolTip("Read Preliminary EARF Excel files.")
            b2.setToolTip("Read every *_earf Excel file in a folder (and its subfolders).")
            b1.clicked.connect(lambda: self.import_files("earf"))
            b2.clicked.connect(lambda: self.import_folder("earf"))
            row.addWidget(b1)
            row.addWidget(b2)
            lay.addLayout(row)
            ll.addWidget(box)

            box, lay = group("EA GeoPackages")
            row = QtWidgets.QHBoxLayout()
            all_btn, none_btn = button("Select All", 28, "list-checks"), button("Clear", 28, "x")
            all_btn.setToolTip("Tick every EA layer whose geocodes can be worked out (greyed layers are left out).")
            none_btn.setToolTip("Untick every layer.")
            all_btn.clicked.connect(lambda: self.tick_layers(True))
            none_btn.clicked.connect(lambda: self.tick_layers(False))
            row.addWidget(all_btn)
            row.addWidget(none_btn)
            lay.addLayout(row)
            self.layer_list = CompactList()
            self.layer_list.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
            self.layer_list.setAlternatingRowColors(True)
            self.layer_list.setItemDelegate(LayerCheckDelegate(self.layer_list))
            self.layer_list.setMinimumHeight(90)
            self.layer_list.setToolTip("Polygon layers loaded in QGIS. Click a row to tick it; the ticked\n"
                                       "layers are read together by Load Ticked Layers.")
            lay.addWidget(self.layer_list, 1)
            imp = button("Load Ticked Layers", 28, "layers")
            imp.clicked.connect(self.import_layers)
            lay.addWidget(imp)
            row = QtWidgets.QHBoxLayout()
            b1, b2 = button("Load Files…", 28, "file-plus"), button("Load Folder…", 28, "folder-open")
            b1.setToolTip("Read EA GeoPackage files (*.gpkg).")
            b2.setToolTip("Read every *_latest GeoPackage in a folder (version folders skipped).")
            b1.clicked.connect(lambda: self.import_files("gpkg"))
            b2.clicked.connect(lambda: self.import_folder("gpkg"))
            row.addWidget(b1)
            row.addWidget(b2)
            lay.addLayout(row)
            self.gpkg_hint = self._hint()
            lay.addWidget(self.gpkg_hint)
            ll.addWidget(box, 1)

            self.replace_chk = QtWidgets.QCheckBox("Replace what is loaded")
            self.replace_chk.setChecked(True)
            self.replace_chk.setToolTip("On: loading a source replaces what was loaded for it.\n"
                                        "Off: the new records are added to it.")
            ll.addWidget(self.replace_chk)

            box, lay = group("Match")
            self.match_btn = button("Match Sources", 32, "merge", "primary")
            self.match_btn.setDefault(True)
            self.match_btn.setToolTip("Outer-join the three sources on geocode and list every geocode found.\n"
                                      "Replaces the previous match.")
            self.match_btn.clicked.connect(self.run_match)
            lay.addWidget(self.match_btn)
            self.auto_match_chk = QtWidgets.QCheckBox("Match after loading")
            self.auto_match_chk.setChecked(str(self.setting("auto_match") or "true").lower() != "false")
            self.auto_match_chk.setToolTip("Run Match Sources by itself each time a source is loaded.")
            self.auto_match_chk.toggled.connect(lambda on: self.setting("auto_match", "true" if on else "false"))
            lay.addWidget(self.auto_match_chk)
            self.match_hint = self._hint("Every geocode found in any source is kept; the status says which "
                                         "sources have it.")
            lay.addWidget(self.match_hint)
            ll.addWidget(box)

            run_row = QtWidgets.QHBoxLayout()
            self.clear_btn = button("Clear", 32, "eraser")
            self.clear_btn.setToolTip("Empty the matched list and the log (the loaded sources are kept).")
            self.clear_btn.clicked.connect(self.clear_all)
            self.stop_btn = button("Stop", 32, "circle-stop", "danger")
            self.stop_btn.setEnabled(False)
            self.stop_btn.clicked.connect(self.stop)
            run_row.addWidget(self.clear_btn)
            run_row.addWidget(self.stop_btn)

            # Status: what is running and which step (or the last result), the percent, then the bar
            status = QtWidgets.QVBoxLayout()
            status.setSpacing(6)
            line = QtWidgets.QHBoxLayout()
            line.setSpacing(8)
            self.spinner = Spinner(scale_px(14, SCALE))
            self.status_text = QtWidgets.QLabel("Ready.")
            self.status_text.setObjectName("statusText")
            self.status_text.setMinimumWidth(10)  # elided by set_status, so a long step never widens the column
            self.status_pct = QtWidgets.QLabel("")
            self.status_pct.setObjectName("statusMeta")
            line.addWidget(self.spinner)
            line.addWidget(self.status_text, 1)
            line.addWidget(self.status_pct)
            status.addLayout(line)
            self.progress = QtWidgets.QProgressBar()
            self.progress.setTextVisible(False)
            self.progress.setRange(0, 100)
            self.progress.setValue(0)
            self.progress.setFixedHeight(scale_px(4, SCALE))
            status.addWidget(self.progress)
            left.setMinimumHeight(620)
            scroll = QtWidgets.QScrollArea()
            scroll.setObjectName("side")
            scroll.setWidget(left)
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setFixedWidth(scale_px(LEFT_WIDTH, SCALE) + 18)

            # ── RIGHT: summary, filters, list, actions, log ──
            right = QtWidgets.QWidget()
            rl = QtWidgets.QVBoxLayout(right)
            rl.setContentsMargins(0, 0, 0, 0)
            rl.setSpacing(6)
            self.summary = QtWidgets.QLabel(NO_RESULTS)
            self.summary.setObjectName("summary")
            self.summary.setWordWrap(True)
            rl.addWidget(self.summary)

            f1 = QtWidgets.QHBoxLayout()
            self.search = QtWidgets.QLineEdit()
            self.search.setPlaceholderText("Filter by geocode, areaname, barangay, EAN or remarks…")
            self.search.setClearButtonEnabled(True)
            self.search_icon = self.search.addAction(QIcon(), QtWidgets.QLineEdit.LeadingPosition)
            self.search.returnPressed.connect(self.reload)
            self.search.textChanged.connect(lambda t: None if t else self.reload())
            f1.addWidget(self.search, 1)
            f1.addWidget(QtWidgets.QLabel("City/Mun"))
            self.citymun = QtWidgets.QComboBox()
            self.citymun.setMinimumWidth(200)
            self.citymun.currentIndexChanged.connect(self.reload)
            f1.addWidget(self.citymun)
            rl.addLayout(f1)

            f2 = QtWidgets.QHBoxLayout()
            self.filters = {}
            for label, choices in (("Show", STATUS_CHOICES), ("EA Type", EA_TYPE_CHOICES), ("Flags", FLAG_CHOICES)):
                f2.addWidget(QtWidgets.QLabel(label))
                cb = QtWidgets.QComboBox()
                for c in choices:
                    cb.addItem(STATUS_TEXT.get(c, c), c)
                cb.currentIndexChanged.connect(self.reload)
                f2.addWidget(cb)
                self.filters[label] = cb
            f2.addStretch(1)
            self.prev_btn = QtWidgets.QToolButton()
            self.prev_btn.setProperty("lucide", "chevron-left")
            self.prev_btn.setToolTip("Previous page")
            self.prev_btn.clicked.connect(lambda: self.turn(-1))
            self.page_label = QtWidgets.QLabel()
            self.next_btn = QtWidgets.QToolButton()
            self.next_btn.setProperty("lucide", "chevron-right")
            self.next_btn.setToolTip("Next page")
            self.next_btn.clicked.connect(lambda: self.turn(1))
            self.size_cb = QtWidgets.QComboBox()
            for n in PAGE_SIZES:
                self.size_cb.addItem(f"{n} / page", n)
            self.size_cb.setCurrentIndex(PAGE_SIZES.index(DEFAULT_PAGE_SIZE))
            self.size_cb.currentIndexChanged.connect(self.on_page_size)
            for w in (self.prev_btn, self.page_label, self.next_btn, self.size_cb):
                f2.addWidget(w)
            rl.addLayout(f2)

            self.table = QtWidgets.QTableWidget(0, len(TABLE_COLUMNS))
            self.table.setHorizontalHeaderLabels(TABLE_COLUMNS)
            self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
            self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
            self.table.setAlternatingRowColors(True)
            self.table.setSortingEnabled(True)
            self.table.verticalHeader().setVisible(False)
            self.table.horizontalHeader().setStretchLastSection(True)
            rl.addWidget(self.table, 1)

            self.legend = QtWidgets.QLabel(
                '<span style="background:#c8e6c9; color:#212121;">&nbsp;In all 3 sources&nbsp;</span>&nbsp; '
                '<span style="background:#fff3c4; color:#212121;">&nbsp;Missing in one source&nbsp;</span>&nbsp; '
                '<span style="background:#ffe0b2; color:#212121;">&nbsp;One source only&nbsp;</span>&nbsp;&nbsp; '
                'EA Type: <b style="color:#2e7d32;">RETAINED</b> · <b style="color:#1565c0;">DELINEATED</b> · '
                '<b style="color:#b45309;">MERGED</b> &nbsp;·&nbsp; red Flags = validation flag')
            self.legend.setObjectName("muted")
            rl.addWidget(self.legend)

            self.action_group, gf = group("Checks and Exports")
            gf.setContentsMargins(12, 8, 12, 12)
            row = QtWidgets.QHBoxLayout()
            row.addWidget(QtWidgets.QLabel("Export root"))
            self.export_root = QtWidgets.QLineEdit(self.setting("export_root"))
            self.export_root.setPlaceholderText("Folder holding the Region / Province / City-Mun subfolders")
            self.export_root.editingFinished.connect(lambda: self.setting("export_root", self.root_dir()))
            row.addWidget(self.export_root, 1)
            browse = QtWidgets.QToolButton()
            browse.setProperty("lucide", "folder-search")
            browse.setToolTip("Choose the export root folder")
            browse.clicked.connect(self.browse_root)
            row.addWidget(browse)
            gf.addLayout(row)
            row = QtWidgets.QHBoxLayout()
            self.out_chk = {}
            for key, label in (("gpkg", "GeoPackage"), ("earf", "Final EARF"), ("mis", "MIS"), ("pcd", "PCD EARF")):
                chk = QtWidgets.QCheckBox(label)
                chk.setChecked(True)
                self.out_chk[key] = chk
                row.addWidget(chk)
            row.addStretch(1)
            gf.addLayout(row)
            row = QtWidgets.QHBoxLayout()
            self.export_btn = button("Export Deliverables", 32, "package", "primary")
            self.export_btn.setToolTip("Write the ticked deliverables of the chosen City/Mun (or of every matched\n"
                                       "City/Mun with 'All City/Mun') into its subfolder of the export root.")
            self.export_btn.clicked.connect(self.export_deliverables)
            summ = button("Output Summary…", 32, "sheet")
            summ.setToolTip("Excel rollups and itemised validation flags, using the current filters.")
            summ.clicked.connect(self.export_summary)
            val = button("Validation Reports…", 32, "clipboard-list")
            val.setToolTip("Preliminary EARF and GeoPackage completeness & consistency workbooks of the City/Mun.")
            val.clicked.connect(self.export_validation)
            qa = button("QA Review", 32, "shield-check")
            qa.setToolTip("Check the exported deliverables of the City/Mun against the PSA output QA rules.")
            qa.clicked.connect(self.qa_review)
            add = button("Add Layer to Map", 32, "map")
            add.clicked.connect(self.add_layer)
            row.addWidget(self.export_btn, 2)
            for w in (summ, val, qa, add):
                row.addWidget(w, 1)
            gf.addLayout(row)
            self.action_hint = self._hint("Deliverables are written only into an existing City/Municipality "
                                          "subfolder; existing files are overwritten after a prompt.")
            gf.addWidget(self.action_hint)
            rl.addWidget(self.action_group)

            rl.addWidget(QtWidgets.QLabel("Log"))
            self.log_view = QtWidgets.QPlainTextEdit()
            self.log_view.setObjectName("log")
            self.log_view.setReadOnly(True)
            self.log_view.setFixedHeight(scale_px(130, SCALE))
            rl.addWidget(self.log_view)

            # Run status and Stop stay below the scrolling inputs, so they are always in view while a job runs
            left_col = QtWidgets.QWidget()
            lc = QtWidgets.QVBoxLayout(left_col)
            lc.setContentsMargins(0, 0, 18, 0)  # 18: line up with the cards beside the scroll bar
            lc.setSpacing(8)
            lc.addWidget(scroll, 1)
            lc.addLayout(status)
            lc.addLayout(run_row)
            outer.addWidget(left_col)
            outer.addWidget(right, 1)
            return tab

        def _build_help_tab(self):
            tab = QtWidgets.QWidget()
            lay = QtWidgets.QVBoxLayout(tab)
            lay.setContentsMargins(8, 8, 8, 8)
            self.help_text = QtWidgets.QTextBrowser()
            self.help_text.setOpenExternalLinks(True)
            lay.addWidget(self.help_text)
            return tab

        def _hint(self, text=""):
            lab = QtWidgets.QLabel(text)
            lab.setWordWrap(True)
            lab.setProperty("hintKind", "info")
            return lab

        def set_hint(self, label, text, kind="info"):
            label.setText(text)
            label.setProperty("hintKind", kind)  # colour comes from style.window_qss
            repolish(label)

        def apply_theme(self):
            t = TOKENS[self.is_dark]
            self.setStyleSheet(window_qss(t, SCALE, icon_file("chevron-down", t["text2"]),
                                          icon_file("chevron-down", t["text3"])))  # scoped to this window, not the rest of QGIS
            self.help_text.setHtml(themed_help(HELP_HTML, t))
            set_icons(self, t, scale_px(16, SCALE))
            self.search_icon.setIcon(lucide_icon("search", t["text3"], t["text3"], 16))
            for i, name in enumerate(("workflow", "book-open")):
                self.tabs.setTabIcon(i, lucide_icon(name, t["text2"], t["text3"], 16))
            for i in range(self.layer_list.count()):
                item = self.layer_list.item(i)
                if not item.flags() & Qt.ItemIsEnabled:
                    item.setForeground(QBrush(QColor(t["text3"])))

        def showEvent(self, event):
            super().showEvent(event)
            dark = is_dark(self)
            if dark != self.is_dark:
                self.is_dark = dark
                self.apply_theme()

        def closeEvent(self, event):
            if self.worker is not None and self.worker.isRunning():
                self.worker.stop = True
                self.worker.wait(5000)
            prj = QgsProject.instance()
            for sig in (prj.layersAdded, prj.layersRemoved):
                try:
                    sig.disconnect(self.fill_layers)
                except (TypeError, RuntimeError):
                    pass
            super().closeEvent(event)

        # ──────────────── helpers ────────────────
        def log(self, text):
            self.log_view.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {text}")

        def city(self):
            """(code, name) of the chosen City/Mun, or ('', '') for all."""
            code = self.citymun.currentData() or ""
            if not code:
                return "", ""
            name = self.citymun.currentText().split(" - ", 1)[-1]
            hier = self.db.get_citymun_hierarchy(code)
            if is_valid_mun_name(hier.get("city_mun")):
                name = hier["city_mun"]
            return code, name if is_valid_mun_name(name) else f"City/Mun {code}"

        def root_dir(self):
            return self.export_root.text().strip()

        @staticmethod
        def setting(key, value=None):
            """Read (value None) or save a remembered value (last folders, export root, options)."""
            from qgis.PyQt.QtCore import QSettings
            st = QSettings()
            k = f"GMD_COProcessing/earf_post_processing_v2/{key}"
            if value is None:
                return st.value(k, "")
            st.setValue(k, value)
            return value

        def remember_folder(self, kind, path):
            if path:
                self.setting(f"last_folder_{kind}", os.path.dirname(path) if os.path.isfile(path) else path)

        def target_folder(self, code, name):
            """The existing export subfolder of one City/Mun, or '' (with the reason logged)."""
            root = self.root_dir()
            if not root or not os.path.isdir(root):
                return ""
            folder, _ = self.db.resolve_final_export_subfolder(root, code)
            if folder and os.path.isdir(folder):
                return folder
            base = os.path.basename(os.path.normpath(root))
            if _match_hier_names(base, name) or code[:5] in base:
                return root  # the root itself is the City/Mun folder
            return ""

        def filter_args(self):
            return {"search": self.search.text().strip(),
                    "status": self.filters["Show"].currentData(),
                    "ea_lifecycle": self.filters["EA Type"].currentData()}

        def busy(self, on):
            self.match_btn.setEnabled(not on)
            self.action_group.setEnabled(not on)
            self.clear_btn.setEnabled(not on)
            self.stop_btn.setEnabled(on)
            (self.spinner.start if on else self.spinner.stop)()
            if not on:
                self.progress.setValue(0)
                self.status_pct.setText("")

        def set_status(self, text, state=""):
            """One line above the run buttons: the task and step while busy, the outcome afterwards."""
            fm = self.status_text.fontMetrics()
            self.status_text.setText(fm.elidedText(text, Qt.ElideRight, max(60, self.status_text.width())))
            self.status_text.setToolTip(text)
            self.status_text.setProperty("state", state)
            repolish(self.status_text)

        def set_pct(self, p):
            p = max(0, min(100, int(p)))
            self.progress.setValue(p)
            self.status_pct.setText(f"{p} %")

        def start(self, title, job, finished):
            """Run job in a worker; finished(result) runs on success."""
            if self.worker is not None and self.worker.isRunning():
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "Another task is still running.")
                return
            self.log(f"{title}…")
            self.busy(True)
            self.set_status(f"{title}…")
            self.set_pct(0)
            t0 = time.time()
            self.worker = Worker(job)
            self.worker.line.connect(self.log)
            self.worker.line.connect(lambda msg: self.set_status(f"{title}: {msg.strip()}"))
            self.worker.pct.connect(self.set_pct)

            def _done(result, err):
                self.busy(False)
                if err:
                    self.log(f"{title} failed: {err}")
                    self.set_status(f"{title} failed.", "error")
                    QtWidgets.QMessageBox.critical(self, DIALOG_TITLE, f"{title} failed:\n{err}")
                    return
                if self.worker.stop:
                    self.log(f"{title} stopped.")
                    self.set_status(f"{title} stopped.")
                    return
                self.log(f"{title} done in {time.time() - t0:.1f} s.")
                self.set_status(f"{title} done in {time.time() - t0:.1f} s.", "ok")
                finished(result)

            self.worker.done.connect(_done)
            self.worker.start()

        def stop(self):
            if self.worker is not None and self.worker.isRunning():
                self.worker.stop = True
                self.log("Stopping…")

        def progress_cb(self, step, progress, cancelled):
            """A progress_callback(pct, msg) that reports and returns False to stop."""
            last = {"msg": ""}

            def cb(pct, msg=""):
                progress(pct)
                if msg and msg != last["msg"] and (pct >= 100 or int(pct) % 10 == 0):
                    step(msg)
                    last["msg"] = msg
                return not cancelled()
            return cb

        # ──────────────── sources ────────────────
        def refresh_sources(self):
            n = self.db.record_count()
            self.set_hint(self.pop_hint, f"Loaded: {n:,} record(s)" if n else "Not loaded yet.",
                          "ok" if n else "error")
            n = self.db.earf_record_count()
            self.set_hint(self.earf_hint, f"Loaded: {n:,} record(s)" if n else "Not loaded yet.",
                          "ok" if n else "error")
            n = self.db.gpkg_record_count()
            self.set_hint(self.gpkg_hint, f"Loaded: {n:,} feature(s)" if n else "Not loaded yet.",
                          "ok" if n else "error")

        def fill_layers(self, *_args):
            ticked = {self.layer_list.item(i).data(LAYER_ID_ROLE) for i in range(self.layer_list.count())
                      if self.layer_list.item(i).checkState() == Qt.Checked}
            layers = [lyr for lyr in QgsProject.instance().mapLayers().values()
                      if isinstance(lyr, QgsVectorLayer) and lyr.geometryType() == QgsWkbTypes.PolygonGeometry]
            layers.sort(key=lambda lyr: lyr.name().lower())
            self.layer_list.blockSignals(True)
            self.layer_list.clear()
            for lyr in layers:
                try:
                    ok, why = ea_layer_check(lyr)
                except Exception as err:  # noqa: BLE001
                    ok, why = False, str(err)
                item = QtWidgets.QListWidgetItem(lyr.name())
                item.setData(LAYER_ID_ROLE, lyr.id())
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable if ok else Qt.NoItemFlags)
                item.setCheckState(Qt.Checked if ok and lyr.id() in ticked else Qt.Unchecked)
                if not ok:
                    item.setForeground(QBrush(QColor(TOKENS[self.is_dark]["text3"])))
                    item.setToolTip("Not an EA layer: " + why)
                self.layer_list.addItem(item)
            self.layer_list.blockSignals(False)

        def tick_layers(self, on):
            for i in range(self.layer_list.count()):
                item = self.layer_list.item(i)
                if item.flags() & Qt.ItemIsEnabled:
                    item.setCheckState(Qt.Checked if on else Qt.Unchecked)

        def _keep(self, kind, rows, what, sources=()):
            """Put loaded rows into the in-memory source (replacing it or adding to it).

            sources: the EA files / layers the GeoPackage rows came from (geometry for the deliverable).
            """
            replace = self.replace_chk.isChecked()
            if not replace:
                rows = getattr(self.db, kind) + rows
            setattr(self.db, kind, rows)
            if kind == "gpkg":
                merged = [] if replace else list(self.db.geom_sources)
                keys = [source_key(s) for s in merged]
                for s in sources:
                    if not any(same_source(source_key(s), k) for k in keys):
                        keys.append(source_key(s))
                        merged.append(s)
                self.db.geom_sources = merged
                self.log(f"EA geometry sources: {len(merged)} (only these are written to <pppmm>_ea2026.gpkg).")
            self.log(f"{what}: {len(rows):,} record(s) loaded.")
            self.refresh_sources()
            if self.auto_match_chk.isChecked() and (self.db.earf or self.db.gpkg):
                self._match_when_free()
            elif self.db.matched:
                self.log("Sources changed: click Match Sources again to update the list.")

        def _match_when_free(self):
            """Run Match Sources as soon as the loading worker has ended."""
            if self.worker is not None and self.worker.isRunning():
                QTimer.singleShot(50, self._match_when_free)
            else:
                self.run_match()

        def _read_job(self, kind, files):
            """Worker job reading POPCEN / EARF Excel files or GeoPackage files into rows."""
            taken = set() if self.replace_chk.isChecked() else {r["map_uuid"] for r in self.db.gpkg}
            loaded = [] if self.replace_chk.isChecked() else [source_key(s) for s in self.db.geom_sources]

            def job(step, prog, stop):
                rows = []
                self._loaded_files = []
                for i, path in enumerate(files):
                    if stop():
                        return None
                    prog(int(100 * i / len(files)))
                    if kind == "gpkg":
                        k = source_key(path)
                        if any(same_source(k, o) for o in loaded):
                            # the same EA file twice would double its EAs in every deliverable
                            step(f"  {os.path.basename(path)}: already loaded, skipped")
                            continue
                        loaded.append(k)
                    try:
                        if kind == "popcen":
                            got = read_popcen_file(path)
                        elif kind == "earf":
                            got = read_earf_file(path)
                        else:
                            frame, skipped = read_ea_frame(path)
                            got = gpkg_rows_from_frame(frame, taken)
                            if skipped:
                                step(f"  {os.path.basename(path)}: {skipped:,} polygon(s) without a usable "
                                     f"geocode skipped")
                    except Exception as err:  # noqa: BLE001 - one bad file must not stop the rest
                        step(f"  Skipped {os.path.basename(path)}: {err}")
                        continue
                    step(f"  {os.path.basename(path)}: {len(got):,} row(s)")
                    rows += got
                    if got:
                        self._loaded_files.append(os.path.normpath(path))
                prog(100)
                return rows
            return job

        def _load(self, kind, files, title):
            if not files:
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "No matching files found.")
                return
            self.start(title, self._read_job(kind, files),
                       lambda rows: None if rows is None else self._keep(
                           kind, rows, title, list(getattr(self, "_loaded_files", []))))

        def import_files(self, kind):
            spec = {"popcen": ("Load 2024 POPCEN files", "Excel / CSV (*.xlsx *.xls *.csv)"),
                    "earf": ("Load Preliminary EARF files", "Excel (*.xlsx *.xls)"),
                    "gpkg": ("Load EA GeoPackages", "GeoPackage (*.gpkg *.sqlite)")}[kind]
            files, _ = QtWidgets.QFileDialog.getOpenFileNames(self, spec[0], self.setting(f"last_folder_{kind}"),
                                                              spec[1])
            if files:
                self.remember_folder(kind, files[0])
                self._load(kind, [f for f in files if not os.path.basename(f).startswith("~$")], spec[0])

        def import_folder(self, kind):
            title = {"popcen": "Load 2024 POPCEN folder", "earf": "Load Preliminary EARF folder",
                     "gpkg": "Load EA GeoPackage folder"}[kind]
            folder = QtWidgets.QFileDialog.getExistingDirectory(self, title, self.setting(f"last_folder_{kind}"))
            if not folder:
                return
            self.remember_folder(kind, folder)
            finder = {"popcen": find_popcen_files_in_folder, "earf": find_earf_files_in_folder,
                      "gpkg": find_gpkg_files_in_folder}[kind]
            self._load(kind, finder(folder, recursive=True), title)

        def import_layers(self):
            ids = [self.layer_list.item(i).data(LAYER_ID_ROLE) for i in range(self.layer_list.count())
                   if self.layer_list.item(i).checkState() == Qt.Checked]
            if not ids:
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "Tick at least one EA layer first.")
                return
            # Project layers are read on the GUI thread.
            QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
            rows, sources = [], []
            try:
                taken = set() if self.replace_chk.isChecked() else {r["map_uuid"] for r in self.db.gpkg}
                loaded = [] if self.replace_chk.isChecked() else [source_key(s) for s in self.db.geom_sources]
                for lid in ids:
                    lyr = QgsProject.instance().mapLayer(lid)
                    if lyr is None:
                        continue
                    src = layer_geometry_source(lyr)
                    if any(same_source(source_key(src), o) for o in loaded):
                        # the same EA file / table twice would double its EAs in every deliverable
                        self.log(f"  {lyr.name()}: same data as a layer already loaded, skipped")
                        continue
                    loaded.append(source_key(src))
                    frame, skipped = read_ea_frame(lyr)
                    got = gpkg_rows_from_frame(frame, taken)
                    if skipped:
                        self.log(f"  {lyr.name()}: {skipped:,} polygon(s) without a usable geocode skipped")
                    if not got:
                        self.log(f"  {lyr.name()}: no EA records")
                        continue
                    if isinstance(src, str):
                        # The GeoPackage writer keeps a source file only if a loaded row names it.
                        fname = os.path.basename(src.split("|")[0])
                        for r in got:
                            r["source_file"] = fname
                    rows += got
                    sources.append(src)
                    self.log(f"  {lyr.name()}: {len(got):,} row(s)")
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
            if not rows:
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, "The ticked layers gave no EA records.")
                return
            self._keep("gpkg", rows, f"{len(sources)} EA layer(s)", sources)

        # ──────────────── match ────────────────
        def run_match(self):
            def finished(n):
                if n is None:
                    return
                self.log(f"Matched {n:,} row(s).")
                self.refresh_citymuns()
                self.page = 0
                self.reload()
            self.start("Match Sources", lambda step, prog, stop: match_sources(self.db, step, prog, stop), finished)

        def clear_all(self):
            if self.db.matched_record_count() and QtWidgets.QMessageBox.question(
                    self, DIALOG_TITLE, "Empty the matched list? The loaded sources are kept.") \
                    != QtWidgets.QMessageBox.Yes:
                return
            self.db.clear_matched_records()
            self.log_view.clear()
            self.refresh_citymuns()
            self.reload()

        # ──────────────── list ────────────────
        def refresh_citymuns(self):
            current = self.citymun.currentData()
            self.citymun.blockSignals(True)
            self.citymun.clear()
            items = self.db.get_processed_citymuns() if self.db.is_matched_populated() else []
            self.citymun.addItem(f"All City/Mun ({len(items)})", "")
            for cm in items:
                self.citymun.addItem(cm["display"], cm["code"])
                if cm["code"] == current:
                    self.citymun.setCurrentIndex(self.citymun.count() - 1)
            self.citymun.blockSignals(False)

        def on_page_size(self):
            self.page_size = self.size_cb.currentData()
            self.page = 0
            self.reload(keep_page=True)

        def turn(self, step):
            self.page = max(0, self.page + step)
            self.reload(keep_page=True)

        def reload(self, *_args, keep_page=False):
            if not keep_page:
                self.page = 0
            code = self.citymun.currentData() or None
            rows, self.total = self.db.query_matched_records(
                flag_filter=self.filters["Flags"].currentData(), city_mun=code,
                limit=self.page_size, offset=self.page * self.page_size, **self.filter_args())
            pages = max(1, -(-self.total // self.page_size))
            self.page = min(self.page, pages - 1)
            self.page_label.setText(f"Page {self.page + 1 if self.total else 0} of {pages}")
            self.prev_btn.setEnabled(self.page > 0)
            self.next_btn.setEnabled(self.page < pages - 1)
            self.fill_table(rows)
            self.update_summary(code)

        def update_summary(self, code):
            if not self.db.is_matched_populated():
                self.summary.setText(NO_RESULTS)
                return
            k = self.db.get_matched_kpis(city_mun=code)
            self.summary.setText(
                f"{k['total_geocodes']:,} geocodes · {k['matched_all']:,} in all 3 sources · "
                f"{k['popcen_gpkg'] + k['popcen_earf'] + k['gpkg_earf']:,} missing in one · "
                f"{k['single_source']:,} in one source only · {k['reset_eas']:,} reset / delineated · "
                f"{k['hh_diffs']:,} HH differences  —  {self.total:,} listed")

        def fill_table(self, rows):
            self.table.setSortingEnabled(False)
            self.table.setRowCount(len(rows))
            dark = QBrush(QColor("#212121"))
            for i, r in enumerate(rows):
                status = r.get("match_status") or ""
                ea_type = str(r.get("ea_type") or "").upper()
                ea_type = "DELINEATED" if "DELIN" in ea_type or "SPLIT" in ea_type else \
                    "MERGED" if "MERG" in ea_type else "RETAINED"
                in_pop = bool(r.get("geographic_name") or str(r.get("in_popcen")) == "1")
                values = [
                    STATUS_TEXT.get(status, status), r.get("geocode"), r.get("geographic_name") if in_pop else "",
                    r.get("areaname"), r.get("ean") if in_pop else "",
                    r.get("new_enumeration_area_code") or r.get("new_ean"), r.get("recoded_ean"), ea_type,
                    "2024" if ea_type == "RETAINED" else "2026",
                    r.get("no_of_households") or r.get("popcen_households") if in_pop else "",
                    r.get("household_count") or r.get("earf_household_count"),
                    r.get("building_count") or r.get("earf_building_count"), r.get("household_diff"),
                    r.get("validation_flags"), r.get("earf_remarks") or r.get("remarks"),
                ]
                for c, v in enumerate(values):
                    text = str(v if v is not None else "")
                    if c not in (0, 2, 3, 13, 14) and text.endswith(".0"):
                        text = text[:-2]
                    if text.lower() in ("nan", "none", "null"):
                        text = ""
                    item = QtWidgets.QTableWidgetItem(text)
                    if c == 0:
                        item.setBackground(QColor(STATUS_COLOURS.get(status, "#eceff1")))
                        item.setForeground(dark)
                        item.setToolTip(status)
                    elif c == 7:
                        item.setForeground(QColor(EA_TYPE_COLOURS[ea_type]))
                    elif c == 13 and text:
                        item.setForeground(QColor(TOKENS[self.is_dark]["danger"]))
                        item.setToolTip(str(r.get("flag_notes") or text))
                    elif c == 5 and text and text != str(values[4] or ""):
                        f = item.font()
                        f.setBold(True)
                        item.setFont(f)
                    self.table.setItem(i, c, item)
            self.table.setSortingEnabled(True)
            if rows:
                self.table.resizeColumnsToContents()

        # ──────────────── exports ────────────────
        def browse_root(self):
            folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Export root folder", self.root_dir())
            if folder:
                self.export_root.setText(folder)
                self.setting("export_root", folder)

        def city_targets(self, what):
            """[(code, name, folder)] for the chosen City/Mun or for every matched one; None if cancelled."""
            if not self.db.is_matched_populated():
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, "Match the sources first.")
                return None
            if not os.path.isdir(self.root_dir()):
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, "Choose an existing Export root folder first.")
                return None
            code, name = self.city()
            if code:
                cities = [(code, name)]
            else:
                cities = []
                for cm in self.db.get_processed_citymuns():
                    hier = self.db.get_citymun_hierarchy(cm["code"])
                    n = hier.get("city_mun") or cm.get("name")
                    cities.append((cm["code"], n if is_valid_mun_name(n) else f"City/Mun {cm['code']}"))
                if QtWidgets.QMessageBox.question(
                        self, DIALOG_TITLE, f"No City/Mun chosen: {what} for all {len(cities)} matched "
                        f"City/Municipalities into their subfolders of\n{self.root_dir()}?") != QtWidgets.QMessageBox.Yes:
                    return None
            found, missing = [], []
            for c, n in cities:
                folder = self.target_folder(c, n)
                (found if folder else missing).append((c, n, folder))
            if missing:
                names = "\n".join(f"• {n} ({c})" for c, n, _ in missing[:8])
                more = f"\n… and {len(missing) - 8} more" if len(missing) > 8 else ""
                if QtWidgets.QMessageBox.question(
                        self, DIALOG_TITLE, f"No subfolder found under\n{self.root_dir()}\nfor:\n{names}{more}\n\n"
                        f"Create them as <pppmm>_<citymun> folders in the export root?") == QtWidgets.QMessageBox.Yes:
                    for c, n, _ in missing:
                        folder = os.path.join(self.root_dir(), f"{c[:5]}_{clean_name(n)}")
                        try:
                            os.makedirs(folder, exist_ok=True)
                        except OSError as err:
                            self.log(f"Could not create {folder}: {err}")
                            continue
                        self.log(f"Created {folder}")
                        found.append((c, n, folder))
                    return found or None
                if not found:
                    QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, f"No subfolder found under\n{self.root_dir()}\nfor:\n"
                                                  f"{names}{more}")
                    return None
                if QtWidgets.QMessageBox.question(
                        self, DIALOG_TITLE, f"No subfolder found for:\n{names}{more}\n\nContinue with the other "
                        f"{len(found)}?") != QtWidgets.QMessageBox.Yes:
                    return None
            return found

        def export_deliverables(self):
            picked = [k for k, chk in self.out_chk.items() if chk.isChecked()]
            if not picked:
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, "Tick at least one deliverable.")
                return
            targets = self.city_targets("export the deliverables")
            if not targets:
                return
            if len(targets) == 1:
                c, n, folder = targets[0]
                names = deliverable_names(c, n)
                existing = [names[k] for k in picked if os.path.exists(os.path.join(folder, names[k]))]
                if existing and QtWidgets.QMessageBox.question(
                        self, DIALOG_TITLE, f"Overwrite in {folder}?\n" + "\n".join(f"• {f}" for f in existing)) \
                        != QtWidgets.QMessageBox.Yes:
                    return
            # Geometry: ONLY the EA sources loaded in the EA GeoPackages box (not every polygon layer in QGIS:
            # the writer exports every polygon of its sources, so barangay / MBI / earlier-output layers would
            # be added as extra features).
            geom_sources = list(self.db.geom_sources)
            if "gpkg" in picked and not geom_sources:
                QtWidgets.QMessageBox.warning(
                    self, DIALOG_TITLE, "No EA GeoPackage is loaded, so <pppmm>_ea2026.gpkg would have no "
                    "polygons.\nLoad the EA layers / GeoPackages in the EA GeoPackages box first.")
                return
            # A GeoPackage open in QGIS cannot be overwritten on Windows (and must not be read as a source).
            open_files = {os.path.normcase(os.path.abspath(lyr.source().split("|")[0]))
                          for lyr in QgsProject.instance().mapLayers().values() if isinstance(lyr, QgsVectorLayer)}
            if "gpkg" in picked:
                busy = [os.path.join(f, deliverable_names(c, n)["gpkg"]) for c, n, f in targets
                        if os.path.normcase(os.path.abspath(os.path.join(f, deliverable_names(c, n)["gpkg"])))
                        in open_files]
                if busy:
                    QtWidgets.QMessageBox.warning(
                        self, DIALOG_TITLE, "Remove these GeoPackages from the QGIS project first; they are "
                        "about to be overwritten:\n" + "\n".join(f"• {p}" for p in busy))
                    return
            args = self.filter_args()
            db = self.db

            def job(step, prog, stop):
                return write_deliverables(db, picked, targets, geom_sources, args, step, prog, stop)

            def finished(result):
                done, problems = result
                self.log(f"Deliverables written for {len(done)} City/Municipality(ies).")
                if problems:
                    QtWidgets.QMessageBox.warning(
                        self, DIALOG_TITLE, f"Not exported ({len(problems)}):\n"
                        + "\n".join(f"• {p}" for p in problems[:10])
                        + ("\n…" if len(problems) > 10 else "") + "\n\nDetails are in the Log.")
                if len(done) == 1 and done[0][3] and QtWidgets.QMessageBox.question(
                        self, DIALOG_TITLE, f"Exported to\n{done[0][2]}\n\nAdd the GeoPackage to the map?") \
                        == QtWidgets.QMessageBox.Yes:
                    self._add_gpkg(done[0][3], done[0][0], done[0][1])
            self.start("Export Deliverables", job, finished)

        def export_summary(self):
            code, name = self.city()
            flag = self.filters["Flags"].currentData()
            args = self.filter_args()
            if code:
                folder = self.target_folder(code, name) or self.root_dir()
                path, _ = QtWidgets.QFileDialog.getSaveFileName(
                    self, "Output Summary", os.path.join(folder, deliverable_names(code, name)["summary"]),
                    "Excel Workbook (*.xlsx)")
                if not path:
                    return
                if not path.lower().endswith(".xlsx"):
                    path += ".xlsx"
                targets = [(code, name, path)]
            else:
                found = self.city_targets("export the Output Summary")
                if not found:
                    return
                targets = [(c, n, os.path.join(f, deliverable_names(c, n)["summary"])) for c, n, f in found]
            db = self.db

            def job(step, prog, stop):
                for i, (c, n, path) in enumerate(targets):
                    if stop():
                        break
                    res = db.export_output_summary_to_excel(
                        out_excel=path, flag_filter=flag, city_mun=c, metadata={"municipality": n}, **args) or {}
                    step(f"{n}: {res.get('total_rows', 0):,} row(s), {res.get('total_flagged', 0):,} flag(s) "
                         f"→ {path}")
                    prog(int(100 * (i + 1) / len(targets)))
                return len(targets)
            self.start("Output Summary", job, lambda n: None)

        def export_validation(self):
            code, name = self.city()
            if not code:
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "Choose a City/Mun first.")
                return
            folder = QtWidgets.QFileDialog.getExistingDirectory(
                self, "Folder for the validation reports", self.target_folder(code, name) or self.root_dir())
            if not folder:
                return
            pppmm, cm = code[:5], clean_name(name, "citymun")
            earf_path = os.path.join(folder, f"{pppmm}_{cm}_prelim_earf_validation.xlsx")
            gpkg_path = os.path.join(folder, f"{pppmm}_{cm}_gpkg_validation.xlsx")
            db = self.db

            def job(step, prog, stop):
                out = []
                if db.is_earf_populated():
                    db.export_prelim_earf_validation_excel(earf_path, city_mun_code=code,
                                                           progress_callback=self.progress_cb(step, prog, stop))
                    out.append(earf_path)
                if db.is_gpkg_populated() and not stop():
                    db.export_gpkg_validation_excel(gpkg_path, city_mun_code=code,
                                                    progress_callback=self.progress_cb(step, prog, stop))
                    out.append(gpkg_path)
                return out
            self.start("Validation Reports", job, lambda out: [self.log(f"  → {p}") for p in out])

        def qa_review(self):
            try:
                from .qa_dialog import DeliverablesReviewDialog
            except Exception as err:  # noqa: BLE001
                QtWidgets.QMessageBox.critical(self, DIALOG_TITLE, f"QA Review is not available: {err}")
                return
            code, name = self.city()
            if not code:
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "Choose a City/Mun first.")
                return
            folder = self.target_folder(code, name)
            if not folder:
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, f"No export subfolder found for {name}.")
                return

            def reexport(c):
                idx = self.citymun.findData(c)
                if idx >= 0:
                    self.citymun.setCurrentIndex(idx)
                self.export_deliverables()
                return True
            DeliverablesReviewDialog(parent=self, city_mun_code=code, target_dir=folder, parent_db=self.db,
                                     on_reexport_callback=reexport).exec_()

        def _add_gpkg(self, path, code, name):
            lyr = QgsVectorLayer(path, f"{code[:5]}_ea2026 - {clean_name(name)}", "ogr")
            if lyr.isValid():
                QgsProject.instance().addMapLayer(lyr)
                self.log(f"Added to the map: {path}")
            else:
                self.log(f"Could not open {path}")

        def add_layer(self):
            code, name = self.city()
            if not code:
                QtWidgets.QMessageBox.information(self, DIALOG_TITLE, "Choose a City/Mun first.")
                return
            folder = self.target_folder(code, name)
            path = os.path.join(folder, deliverable_names(code, name)["gpkg"]) if folder else ""
            if not path or not os.path.exists(path):
                QtWidgets.QMessageBox.warning(self, DIALOG_TITLE, f"No exported {code[:5]}_ea2026.gpkg found for "
                                              f"{name}. Export the deliverables first.")
                return
            self._add_gpkg(path, code, name)

    return Dialog
