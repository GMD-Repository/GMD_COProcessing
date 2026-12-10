# -*- coding: utf-8 -*-
"""Render every component of ui_kit.py to PNG, light and dark, plus a sheet of all Lucide icons.

Run with QGIS's Python (Windows: python-qgis-ltr.bat demo.py <out_folder> [scale]). Look at the PNGs:
this is the check that the stylesheet, icons and painted widgets work on that QGIS / Qt version.
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from qgis.core import QgsApplication  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402
from qgis.PyQt.QtGui import QColor, QPainter, QPalette, QPixmap  # noqa: E402
from qgis.PyQt.QtWidgets import (QButtonGroup, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,  # noqa: E402
                                 QLineEdit, QListWidget, QMenu, QProgressBar, QPushButton, QTableWidget,
                                 QTableWidgetItem, QTabWidget, QToolButton, QVBoxLayout, QWidget)

import lucide  # noqa: E402
import ui_kit as k  # noqa: E402


def label(text, kind=None, tone=None):
    w = QLabel(text)
    if kind:
        w.setProperty("kind", kind)
    if tone:
        w.setProperty("tone", tone)
    w.setWordWrap(kind == "msg")
    if kind == "subtitle":
        w.setContentsMargins(0, k.SPACE_CARD, 0, 0)
    return w


def frame(name, layout_cls=QVBoxLayout, margins=12, spacing=8):
    f = QFrame()
    f.setObjectName(name)
    lay = layout_cls(f)
    lay.setContentsMargins(margins, margins, margins, margins)
    lay.setSpacing(spacing)
    return f, lay


def row(*widgets, stretch=True):
    h = QHBoxLayout()
    h.setSpacing(8)
    for w in widgets:
        h.addWidget(w)
    if stretch:
        h.addStretch(1)
    return h


def gallery(dark, scale=None):
    d = QDialog()
    d.setWindowTitle("ui_kit gallery")
    t = k.TOKENS[dark]
    grid = QGridLayout(d)
    grid.setContentsMargins(16, 16, 16, 16)
    grid.setHorizontalSpacing(16)
    grid.setVerticalSpacing(12)
    left, right = QVBoxLayout(), QVBoxLayout()
    for col in (left, right):  # set it: nested layouts in a grid with unequal h/v gaps get no usable default
        col.setSpacing(k.SPACE_CARD)
    grid.addLayout(left, 0, 0)
    grid.addLayout(right, 0, 1)

    # header
    mark = QLabel()
    mark.setPixmap(lucide.pixmap("map", t["accent_text"], 28))
    titles = QVBoxLayout()
    titles.setSpacing(0)
    titles.addWidget(label("Plugin title", "heading"))
    titles.addWidget(label("Byline · version 1.0", "byline"))
    head = row(mark, stretch=False)
    head.addLayout(titles)
    head.addStretch(1)
    for ic, tip in (("cog", "Settings"), ("info", "Help"), ("ellipsis", "More")):
        head.addWidget(k.icon_button(ic, tip))
    left.addLayout(head)
    div = QFrame()
    div.setObjectName("divider")
    left.addWidget(div)

    # buttons
    left.addWidget(label("Buttons", "subtitle"))
    off = k.button("Disabled", "play", "primary")
    off.setEnabled(False)
    left.addLayout(row(k.button("Run", "play", "primary"), k.button("Load files…", "file-plus"),
                       k.button("Remove", "trash-2", "danger"), k.button("Later", role="quiet"), off))
    chip = QToolButton()
    chip.setText("Mode")
    chip.setProperty("role", "chip")
    act = k.icon_button("layers", "Layers")
    act.setProperty("active", True)
    seg, seg_lay = frame("segmented", QHBoxLayout, 2, 2)
    group = QButtonGroup(seg)
    for i, name in enumerate(("List", "Map", "Table")):
        b = QPushButton(name)
        b.setCheckable(True)
        b.setChecked(i == 0)
        b.setProperty("h", 24)
        group.addButton(b)
        seg_lay.addWidget(b)
    left.addLayout(row(chip, act, seg, k.button("Learn more", role="link")))

    # fields
    left.addWidget(label("Fields", "subtitle"))
    edit = QLineEdit()
    edit.setPlaceholderText("Output folder")
    dis = QLineEdit("Read only")
    dis.setEnabled(False)
    combo = QComboBox()
    combo.addItems(["EPSG:4326 - WGS 84", "EPSG:3857", "EPSG:32651"])
    combo_off = QComboBox()
    combo_off.addItem("Disabled")
    combo_off.setEnabled(False)
    left.addLayout(row(edit, dis, stretch=False))
    left.addLayout(row(combo, combo_off, stretch=False))
    left.addWidget(label("Folder does not exist", "hint", "error"))
    sw_on, sw_off, sw_dis = k.Switch(True), k.Switch(False), k.Switch(True)
    sw_dis.setEnabled(False)
    left.addLayout(row(label("Switches"), sw_on, sw_off, sw_dis))

    # alerts
    left.addWidget(label("Alerts", "subtitle"))
    for tone, text in (("info", "12 layers loaded."), ("success", "Export finished: 3 files written."),
                       ("warning", "2 features have no region code."), ("error", "Could not open the GeoPackage.")):
        left.addWidget(label(text, "msg", tone if tone != "info" else None))
    notice, nl = frame("noticeBar", QHBoxLayout, 8)
    nl.addWidget(label("A new version is available."))
    nl.addStretch(1)
    nl.addWidget(k.icon_button("x", "Dismiss", 20))
    left.addWidget(notice)
    left.addStretch(1)

    # cards and KPIs
    right.addWidget(label("Cards", "subtitle"))
    kpis = QHBoxLayout()
    for cap, val in (("PASSED", "24"), ("WARNINGS", "2"), ("FAILED", "1")):
        c, cl = frame("card", spacing=2)
        cl.addWidget(label(cap, "caption"))
        cl.addWidget(label(val, "title"))
        kpis.addWidget(c)
    right.addLayout(kpis)

    # settings group
    grp, gl = frame("settingsGroup", margins=0, spacing=0)
    for i, (name, desc, ctl) in enumerate((("Load results", "Add output layers to the map.", k.Switch(True)),
                                           ("Theme", "Follows QGIS by default.", QComboBox()))):
        if isinstance(ctl, QComboBox):
            ctl.addItems(["Automatic", "Light", "Dark"])
        r, rl = frame("settingsRow", QHBoxLayout)
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(label(name, "subtitle"))
        text.addWidget(label(desc, "hint"))
        rl.addLayout(text)
        rl.addStretch(1)
        rl.addWidget(ctl)
        if i:
            line = QFrame()
            line.setObjectName("divider")
            gl.addWidget(line)
        gl.addWidget(r)
    right.addWidget(grp)

    # tags
    right.addWidget(label("Tags and badges", "subtitle"))
    tags = QHBoxLayout()
    tags.setSpacing(k.SPACE_TIGHT)
    for tone, word in (("success", "PASS"), ("alert", "WARN"), ("danger", "FAIL"), ("info", "INFO"), ("neutral", "SKIP")):
        tags.addWidget(k.tag(word, tone, dark))
    for kind, word in (("vector", "SHP"), ("table", "CSV"), ("pdf", "PDF")):
        tags.addWidget(k.tag(word, kind, dark, badge=True))
    tags.addStretch(1)
    right.addLayout(tags)

    # progress: spinner + status text, the bar under it, the count in words (never in the bar)
    right.addWidget(label("Progress", "subtitle"))
    status = QVBoxLayout()
    status.setSpacing(k.SPACE_TIGHT + 2)
    spin = k.Spinner(14)
    spin.start()
    status.addLayout(row(spin, label("Matching sources…", "muted"), label("12 of 40", "hint")))
    bar = QProgressBar()
    bar.setTextVisible(False)
    bar.setValue(30)
    bar.setProperty("tone", "accent")
    status.addWidget(bar)
    right.addLayout(status)

    # tabs with list and table: its own section, so a full gap above
    right.addSpacing(k.SPACE_CARD)
    tabs = QTabWidget()
    lst = QListWidget()
    for name in ("barangay_boundaries", "ea_2026_polygons", "roads (line - disabled)"):
        lst.addItem(name)
    lst.item(2).setFlags(Qt.ItemFlag.NoItemFlags)
    lst.setCurrentRow(1)
    tbl = QTableWidget(3, 3)
    tbl.setHorizontalHeaderLabels(["Rule", "Status", "Count"])
    tbl.verticalHeader().hide()  # row numbers add nothing here
    tbl.horizontalHeader().setStretchLastSection(True)
    tbl.setColumnWidth(0, 200)
    for r_, (rule, word, tone, count) in enumerate((("SPA-01  Polygon overlaps", "PASS", "success", "0"),
                                                    ("FLG-05  Missing region code", "FAIL", "danger", "3"),
                                                    ("GEO-02  Small slivers", "WARN", "alert", "1"))):
        tbl.setItem(r_, 0, QTableWidgetItem(rule))
        cell = QWidget()  # status as a tag, not coloured text
        cl = QHBoxLayout(cell)
        cl.setContentsMargins(8, 0, 0, 0)
        cl.addWidget(k.tag(word, tone, dark), 0, Qt.AlignmentFlag.AlignVCenter)
        cl.addStretch(1)
        tbl.setCellWidget(r_, 1, cell)
        num = QTableWidgetItem(count)
        num.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
        tbl.setItem(r_, 2, num)
    tbl.horizontalHeaderItem(2).setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
    tabs.addTab(lst, lucide.icon("list-checks", t["text_secondary"]), "Layers")
    tabs.addTab(tbl, lucide.icon("table-2", t["text_secondary"]), "Issues")
    tabs.setFixedHeight(k.scale_px(170, scale))
    right.addWidget(tabs)
    right.addStretch(1)
    right.addLayout(row(k.button("Cancel"), k.button("Export", "package", "primary")))
    return d, combo


def dark_palette():
    p = QPalette()
    t = k.TOKENS[True]
    for role, colour in ((QPalette.ColorRole.Window, t["surface_page"]), (QPalette.ColorRole.Base, t["surface_raised"]),
                         (QPalette.ColorRole.WindowText, t["text_primary"]), (QPalette.ColorRole.Text, t["text_primary"]),
                         (QPalette.ColorRole.Button, t["surface_raised"]), (QPalette.ColorRole.ButtonText, t["text_primary"])):
        p.setColor(role, QColor(colour))
    return p


def icon_sheet(path, colour, background):
    names = lucide.names()
    cols, cell = 16, 28
    rows = (len(names) + cols - 1) // cols
    sheet = QPixmap(cols * cell * 2, rows * cell * 2)
    sheet.setDevicePixelRatio(2)
    sheet.fill(QColor(background))
    p = QPainter(sheet)
    for i, name in enumerate(names):
        p.drawPixmap((i % cols) * cell + 6, (i // cols) * cell + 6, lucide.pixmap(name, colour, 16))
    p.end()
    sheet.save(path)


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    scale = float(sys.argv[2]) if len(sys.argv) > 2 else None
    os.makedirs(out, exist_ok=True)
    app = QgsApplication([], True)
    for dark in (False, True):
        if dark:
            app.setStyle("Fusion")  # the Windows style ignores a dark palette
            app.setPalette(dark_palette())
        d, combo = gallery(dark, scale)
        k.prepare(d, scale)
        t = k.apply_theme(d, scale)
        assert t is k.TOKENS[dark], "theme detection disagrees with the palette"
        d.resize(1100, 720)
        d.grab()
        name = "dark" if dark else "light"
        d.grab().save(os.path.join(out, f"gallery_{name}.png"))
        tabs = d.findChild(QTabWidget)
        tabs.setCurrentIndex(1)
        tabs.grab().save(os.path.join(out, f"table_{name}.png"))
        tabs.setCurrentIndex(0)
        menu = QMenu(d)
        menu.addAction(lucide.icon("zoom-in", t["text_secondary"]), "Zoom to layer")
        menu.addAction(lucide.icon("copy", t["text_secondary"]), "Copy path")
        menu.addSeparator()
        menu.addAction(lucide.icon("trash-2", t["danger"]), "Remove")
        menu.adjustSize()
        menu.grab().save(os.path.join(out, f"menu_{name}.png"))
        d.show()
        k.Toast.show_text(d, "Layer added", "Undo", lambda: None)
        end = time.time() + 0.4  # let the fade-in finish
        while time.time() < end:
            app.processEvents()
        d.grab().save(os.path.join(out, f"toast_{name}.png"))
        d.close()
        icon_sheet(os.path.join(out, f"icons_{name}.png"), t["text_primary"], t["surface_page"])
    print("saved to", os.path.abspath(out))


if __name__ == "__main__":
    main()
