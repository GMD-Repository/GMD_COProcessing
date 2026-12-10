# -*- coding: utf-8 -*-
"""Light / dark colours and the one stylesheet of the EARF Post-Processing (v2) windows.

Colour and size values follow the qgis-ui-identity design skill, which took them from
AI Agent by TerraLab 2.1.0 (src/ui/tokens.py, GPL-2.0-or-later, (c) 2026 TerraLab).
Only the values are used; no TerraLab code, name or logo.
"""

import re

# Semantic colours: TOKENS[is_dark][role]
TOKENS = {
    False: {
        "page": "#f7f8fa", "raised": "#ffffff", "sunk": "#f4f6f8", "field": "#eef0f3",
        "hover": "#eff1f4", "pressed": "#e2e5ea",
        "text": "#1f2124", "text2": "#5b5f66", "text3": "#696d73",
        "border": "#e2e5ea", "border_strong": "#cdd2d9", "border_input": "#80868f",
        "accent": "#2e7d32", "accent_hover": "#1b5e20", "accent_pressed": "#0f3d13", "accent_text": "#4d7c0f",
        "accent_tint": "rgba(67, 160, 71, 0.10)", "accent_tint_on": "rgba(67, 160, 71, 0.20)",
        "on_accent": "#ffffff", "accent_border": "rgba(67, 160, 71, 0.45)", "on_accent_disabled": "#0f3d13",
        "success": "#147a3d", "warning": "#b35200", "danger": "#c9353a", "danger_tint": "#fcecec",
        # Status tags (fill, text) as solid colours, usable by QColor
        "tag_pass": ("#e6f4ea", "#1e7e3e"), "tag_warn": ("#fdf3d8", "#946200"), "tag_fail": ("#fdecec", "#c4302b"),
    },
    True: {
        "page": "#17181a", "raised": "#232427", "sunk": "#1f2022", "field": "#2b2c2f",
        "hover": "#2a2b2e", "pressed": "#313236",
        "text": "#f2f3f4", "text2": "#a5a8ad", "text3": "#8f939a",
        "border": "#2e3033", "border_strong": "#3a3c40", "border_input": "#7a7d83",
        "accent": "#2e7d32", "accent_hover": "#1b5e20", "accent_pressed": "#0f3d13", "accent_text": "#66bb6a",
        "accent_tint": "rgba(67, 160, 71, 0.16)", "accent_tint_on": "rgba(67, 160, 71, 0.26)",
        "on_accent": "#ffffff", "accent_border": "rgba(67, 160, 71, 0.45)", "on_accent_disabled": "#e8f5e9",
        "success": "#3cbb72", "warning": "#f68f3c", "danger": "#ee5c61", "danger_tint": "#3b2a2c",
        # The skill's dark tags are rgba over a raised surface; these are the same colours made solid
        "tag_pass": ("#283b2f", "#6fd29a"), "tag_warn": ("#3f3829", "#e8c26a"), "tag_fail": ("#432c2e", "#f28b8f"),
    },
}

# Help HTML is written with these light colours; each is swapped for its role in the theme.
_HELP_ROLES = {"#111827": "text", "#1f2937": "text", "#374151": "border_strong", "#4b5563": "text2",
               "#f9fafb": "sunk", "#e5e7eb": "border"}


def is_dark(widget):
    """Follow the QGIS palette, not the OS setting."""
    return widget.palette().color(widget.palette().Window).lightness() < 128


def themed_help(html, t):
    for colour, role in _HELP_ROLES.items():
        html = html.replace(colour, t[role])
    return html


def repolish(widget):
    """Re-apply the stylesheet after a dynamic property (role, hintKind) changes."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)


_FONT_PX = re.compile(r"font-size:\s*(\d+)px")


def font_scale():
    """How much larger than the OS font the user made QGIS's font (Settings > Options > General), 1.0-2.0.

    QSS px sizes ignore that setting, so every px font size and fixed button height is scaled by this.
    """
    try:
        from qgis.core import QgsSettings
        from qgis.PyQt.QtGui import QFontDatabase
        from qgis.PyQt.QtWidgets import QApplication

        chosen = float(QgsSettings().value("qgis/stylesheet/fontPointSize", 0.0, type=float) or 0.0)
        chosen = chosen or QApplication.font().pointSizeF()
        system = QFontDatabase.systemFont(QFontDatabase.GeneralFont).pointSizeF()
        return max(1.0, min(2.0, chosen / system)) if chosen > 0 and system > 0 else 1.0
    except Exception:  # noqa: BLE001 - styling must never stop the window from opening
        return 1.0


def scale_px(value, scale):
    """Scale an int (px) or every "font-size: Npx" in a stylesheet; never makes anything smaller."""
    if scale <= 1.0:
        return value
    if isinstance(value, int):
        return int(value * scale + 0.5)
    return _FONT_PX.sub(lambda m: f"font-size: {int(int(m.group(1)) * scale + 0.5)}px", value)


def styled_popups(root):
    """Let the stylesheet reach the rows of every drop-down list (Qt's own combo delegate ignores ::item)."""
    from qgis.PyQt.QtWidgets import QComboBox, QStyledItemDelegate

    for combo in root.findChildren(QComboBox):
        combo.setItemDelegate(QStyledItemDelegate(combo))


def quiet_tables(root, scale=1.0):
    """Tables: no grid, alternating rows to separate them, 28 px rows and left-aligned headers."""
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtWidgets import QTableView

    for v in root.findChildren(QTableView):
        v.setShowGrid(False)
        v.setAlternatingRowColors(True)
        v.verticalHeader().setDefaultSectionSize(scale_px(28, scale))
        v.horizontalHeader().setHighlightSections(False)
        v.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)


def keyboard_rings(root):
    """Buttons take focus from the keyboard only, so the focus ring never shows after a mouse click."""
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtWidgets import QPushButton

    for b in root.findChildren(QPushButton):
        b.setFocusPolicy(Qt.TabFocus)
        b.setProperty("ring", True)


def window_qss(t, scale=1.0, chevron=None, chevron_off=None):
    """Stylesheet set on one window; it reaches only that window's own widgets.

    Buttons: role="primary" (one green main action per area), role="danger" (Stop),
    anything else is secondary. Labels: objectName title / byline / summary / muted / kpiTitle /
    kpiValue, hintKind info / ok / error. Combo boxes and check boxes keep the native look.
    Focus rings need keyboard_rings(window). Font sizes are multiplied by scale (see font_scale).
    chevron / chevron_off: PNG paths of the drop-down arrow (icons.icon_file), normal and disabled;
    styling QComboBox removes its native arrow, so the drop-downs keep the native look without them.
    """
    combo = f"""
    QComboBox {{
        color: {t['text']}; background: {t['raised']}; border: 1px solid {t['border_input']};
        border-radius: 8px; padding: 0 28px 0 8px; min-height: 26px; font-size: 12px;
    }}
    QComboBox:hover {{ border-color: {t['text3']}; }}
    QComboBox:focus, QComboBox:on {{ border-color: {t['accent_text']}; }}
    QComboBox:disabled {{ color: {t['text3']}; background: {t['sunk']}; border-color: {t['border']}; }}
    QComboBox::drop-down {{
        border: none; width: 28px; subcontrol-origin: padding; subcontrol-position: center right;
    }}
    QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}
    QComboBox::down-arrow:disabled {{ image: url("{chevron_off or chevron}"); }}
    QComboBox QAbstractItemView {{
        color: {t['text']}; background: {t['raised']}; border: 1px solid {t['border_strong']};
        padding: 4px; outline: none;
        selection-background-color: {t['pressed']}; selection-color: {t['text']};
    }}
    QComboBox QAbstractItemView::item {{ min-height: 24px; padding: 0 8px; border-radius: 4px; }}
    QComboBox QAbstractItemView::item:hover {{ background: {t['hover']}; }}
    QComboBox QAbstractItemView::item:selected {{ background: {t['pressed']}; color: {t['text']}; }}
    """ if chevron else ""
    return scale_px(combo + f"""
    QDialog {{ background: {t['page']}; }}
    QLabel, QCheckBox {{ color: {t['text']}; }}
    QLabel#title {{ font-size: 17px; font-weight: 600; }}
    QLabel#byline, QLabel#muted {{ color: {t['text2']}; font-size: 11px; }}
    QLabel#summary {{ font-size: 13px; font-weight: 600; }}
    QLabel[hintKind="info"] {{ color: {t['text3']}; font-size: 11px; }}
    QLabel[hintKind="ok"] {{ color: {t['success']}; font-size: 11px; }}
    QLabel[hintKind="error"] {{ color: {t['danger']}; font-size: 11px; }}
    QScrollArea#side, QScrollArea#side > QWidget > QWidget {{ background: transparent; }}
    QFrame#divider {{ background: {t['border']}; border: none; max-height: 1px; min-height: 1px; }}

    QGroupBox {{
        background: {t['raised']}; border: 1px solid {t['border']}; border-radius: 12px;
        margin-top: 14px; padding: 8px 4px 4px 4px; font-weight: 600; color: {t['text']};
    }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {t['text']}; }}
    QFrame#card {{ background: {t['raised']}; border: 1px solid {t['border']}; border-radius: 12px; }}
    QFrame#card QLabel {{ background: transparent; border: none; }}
    QLabel#kpiTitle {{ color: {t['text2']}; font-size: 10px; font-weight: 600; }}
    QLabel#kpiValue {{ font-size: 21px; font-weight: 600; }}

    QPushButton {{
        background: {t['raised']}; color: {t['text']}; border: 1px solid {t['border_strong']};
        border-radius: 8px; padding: 0 12px; font-size: 12px;
    }}
    QPushButton:hover {{ background: {t['hover']}; }}
    QPushButton:pressed {{ background: {t['pressed']}; }}
    QPushButton[ring="true"]:focus {{ border: 2px solid {t['accent_text']}; padding: 0 11px; }}
    QPushButton:disabled {{ background: {t['sunk']}; color: {t['text3']}; border-color: {t['border']}; }}
    QPushButton[role="primary"] {{
        background: {t['accent']}; color: {t['on_accent']}; border: 1px solid {t['accent']}; font-weight: 600;
    }}
    QPushButton[role="primary"]:hover {{ background: {t['accent_hover']}; border-color: {t['accent_hover']}; }}
    QPushButton[role="primary"]:pressed {{ background: {t['accent_pressed']}; }}
    QPushButton[role="primary"][ring="true"]:focus {{ border: 2px solid {t['text']}; }}
    QPushButton[role="primary"]:disabled {{
        background: {t['accent_border']}; color: {t['on_accent_disabled']}; border-color: transparent;
    }}
    QPushButton[role="danger"] {{ color: {t['danger']}; }}
    QPushButton[role="danger"]:hover {{ background: {t['danger_tint']}; border-color: {t['danger']}; }}
    QPushButton[role="danger"]:pressed {{ background: {t['danger_tint']}; border-color: {t['danger']}; }}
    QPushButton[role="danger"][ring="true"]:focus {{ border: 2px solid {t['danger']}; }}
    QPushButton[role="danger"]:disabled {{ color: {t['text3']}; }}
    QToolButton {{
        background: transparent; color: {t['text']}; border: 1px solid transparent; border-radius: 8px;
        min-width: 24px; min-height: 24px;
    }}
    QToolButton:hover {{ background: {t['hover']}; border-color: {t['border']}; }}
    QToolButton:pressed {{ background: {t['pressed']}; }}
    QToolButton:disabled {{ color: {t['text3']}; }}
    QDialogButtonBox QPushButton {{ min-height: 28px; min-width: 72px; }}

    QLineEdit {{
        background: {t['raised']}; color: {t['text']}; border: 1px solid {t['border_input']};
        border-radius: 8px; padding: 4px 8px; min-height: 20px;
        selection-background-color: {t['accent']}; selection-color: {t['on_accent']};
    }}
    QLineEdit:focus {{ border: 2px solid {t['accent_text']}; padding: 3px 7px; }}

    QTabWidget::tab-bar {{ left: 0; }}
    QTabBar {{ qproperty-drawBase: 0; }}
    QTabBar::tab {{
        background: transparent; color: {t['text2']};
        padding: 6px 10px; margin-right: 4px; border: none; border-bottom: 2px solid transparent;
    }}
    QTabBar::tab:hover:!selected {{ color: {t['text']}; border-bottom-color: {t['border_strong']}; }}
    QTabBar::tab:selected {{ color: {t['text']}; border-bottom-color: {t['accent']}; }}
    QTabWidget::pane {{ border: 1px solid {t['border']}; border-radius: 12px; background: {t['raised']}; margin-top: 6px; }}
    /* a pane holding one table: the pane is the only frame, so the table drops its own */
    QTabWidget[frame="card"]::pane {{ padding: 4px; }}
    QTabWidget[frame="card"] QTableWidget {{ background: transparent; border: none; border-radius: 0; }}

    QTableWidget, QListWidget {{
        background: {t['raised']}; alternate-background-color: {t['sunk']}; color: {t['text']};
        border: 1px solid {t['border']}; border-radius: 8px;
        selection-background-color: {t['accent_tint_on']}; selection-color: {t['text']}; outline: 0;
    }}
    /* no QTableView::item rules: any of them makes Qt drop the cell colours set in code (match status) */
    QListWidget::item {{ padding: 3px 4px; }}
    QListWidget::item:hover {{ background: {t['hover']}; }}
    QHeaderView {{ background: transparent; border: none; }}
    QHeaderView::section {{
        background: transparent; color: {t['text2']}; font-size: 11px; font-weight: 600;
        border: none; border-bottom: 1px solid {t['border_strong']}; padding: 4px 6px;
    }}
    QHeaderView::section:hover {{ color: {t['text']}; }}
    QTableCornerButton::section {{ background: transparent; border: none; border-bottom: 1px solid {t['border_strong']}; }}

    QPlainTextEdit#log {{
        background: {t['sunk']}; color: {t['text']}; border: 1px solid {t['border']}; border-radius: 8px;
        font-family: Consolas, "DejaVu Sans Mono", Menlo, monospace; font-size: 11px; padding: 4px;
    }}
    QTextBrowser {{
        background: {t['raised']}; color: {t['text']}; border: none; border-radius: 12px; padding: 12px;
        font-size: 13px;
    }}
    QProgressBar {{ background: rgba(128, 128, 128, 0.18); border: none; border-radius: 2px; }}
    QProgressBar::chunk {{ background: {t['accent']}; border-radius: 2px; }}
    QLabel#statusText {{ color: {t['text2']}; font-size: 12px; font-weight: 600; }}
    QLabel#statusText[state="error"] {{ color: {t['danger']}; }}
    QLabel#statusText[state="ok"] {{ color: {t['success']}; }}
    QLabel#statusMeta {{ color: {t['text3']}; font-size: 11px; }}

    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; border: none; }}
    QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0; border: none; }}
    QScrollBar::handle:vertical {{ background: {t['border_strong']}; border-radius: 4px; min-height: 24px; }}
    QScrollBar::handle:horizontal {{ background: {t['border_strong']}; border-radius: 4px; min-width: 24px; }}
    QScrollBar::handle:hover, QScrollBar::handle:pressed {{ background: {t['text3']}; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none; background: none; }}
    QScrollBar::up-arrow, QScrollBar::down-arrow, QScrollBar::left-arrow, QScrollBar::right-arrow {{
        width: 0; height: 0; image: none;
    }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
    QAbstractScrollArea::corner {{ background: transparent; border: none; }}
    """, scale)
