# -*- coding: utf-8 -*-
"""Theme, sizes, the window stylesheet and painted widgets for QGIS plugins (qgis-ui-identity skill).

Copy this file and lucide.py into the plugin (for example ui/ui_kit.py, ui/lucide.py), then:

    from .ui_kit import apply_theme, button, prepare
    ok = button("Run", "play", "primary")       # role: primary | danger | quiet | link | None (secondary)
    ...build the window...
    prepare(window)                               # keyboard-only focus rings, styled drop-down rows, button heights
    apply_theme(window)                           # stylesheet + icons; call again on QEvent.PaletteChange

Variants are dynamic properties read by the stylesheet:
    QPushButton role = primary | danger | quiet | link          QToolButton role = chip, active = true
    QLabel kind = title | heading | subtitle | byline | hint | muted | figure | caption | msg (+ tone)
    QLabel/QWidget tone = info | success | warning | error      QFrame name = card | sheet | inset | settingsGroup |
    settingsRow | divider | segmented | noticeBar | popover      QProgressBar tone = accent
After changing a property at run time call repolish(widget).
"""

import re
import sys

from qgis.PyQt.QtCore import QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, QT_VERSION_STR, QTimer
from qgis.PyQt.QtGui import QColor, QFontDatabase, QPainter, QPalette, QPen
from qgis.PyQt.QtWidgets import (QAbstractButton, QApplication, QComboBox, QFrame, QGraphicsOpacityEffect,
                                 QHBoxLayout, QLabel, QPushButton, QStyledItemDelegate, QTableView, QWidget)

try:
    from . import lucide
except ImportError:  # run as a loose script (demo.py)
    import lucide

# ---------------------------------------------------------------- tokens (from design-tokens.json)

TOKENS = {False: {'text_primary': '#1f2124',
                   'text_secondary': '#5b5f66',
                   'text_tertiary': '#696d73',
                   'text_hover': '#33363b',
                   'surface_page': '#f7f8fa',
                   'surface_canvas': '#eef0f3',
                   'surface_raised': '#ffffff',
                   'surface_sunk': '#f4f6f8',
                   'surface_field': '#eef0f3',
                   'surface_hover': '#eff1f4',
                   'surface_pressed': '#e2e5ea',
                   'surface_stripe': 'rgba(73, 73, 73, 0.075)',
                   'surface_stripe_bg': '#f5f5f5',
                   'border_default': '#e2e5ea',
                   'border_strong': '#cdd2d9',
                   'border_weak': '#eef0f3',
                   'border_input': '#80868f',
                   'accent': '#2e7d32',
                   'accent_hover': '#2e7d32',
                   'accent_text': '#4d7c0f',
                   'accent_tint': 'rgba(67, 160, 71, 0.10)',
                   'accent_tint_on': 'rgba(67, 160, 71, 0.20)',
                   'accent_fill_hover': '#1b5e20',
                   'accent_fill_pressed': '#0f3d13',
                   'accent_border': 'rgba(67, 160, 71, 0.45)',
                   'accent_border_soft': 'rgba(67, 160, 71, 0.24)',
                   'cta_fill': '#2e7d32',
                   'cta_fill_hover': '#1b5e20',
                   'cta_fill_pressed': '#0f3d13',
                   'on_cta': '#ffffff',
                   'on_accent': '#ffffff',
                   'on_accent_disabled': '#0f3d13',
                   'success': '#147a3d',
                   'success_tint': '#e8f5ed',
                   'alert': '#b35200',
                   'alert_tint': '#fdf1e5',
                   'danger': '#c9353a',
                   'danger_tint': '#fcecec',
                   'tooltip_bg': '#25272b',
                   'tooltip_text': '#f6f7f8',
                   'tooltip_muted': '#a5a8ad',
                   'tooltip_border': '#3a3c40',
                   'shadow_alpha': 0.1},
          True: {'text_primary': '#f2f3f4',
                  'text_secondary': '#a5a8ad',
                  'text_tertiary': '#8f939a',
                  'text_hover': '#d7dade',
                  'surface_page': '#17181a',
                  'surface_canvas': '#1c1d1f',
                  'surface_raised': '#232427',
                  'surface_sunk': '#1f2022',
                  'surface_field': '#2b2c2f',
                  'surface_hover': '#2a2b2e',
                  'surface_pressed': '#313236',
                  'surface_stripe': 'rgba(255, 255, 255, 0.055)',
                  'surface_stripe_bg': '#1b1c1e',
                  'border_default': '#2e3033',
                  'border_strong': '#3a3c40',
                  'border_weak': '#27282b',
                  'border_input': '#7a7d83',
                  'accent': '#2e7d32',
                  'accent_hover': '#2e7d32',
                  'accent_text': '#66bb6a',
                  'accent_tint': 'rgba(67, 160, 71, 0.16)',
                  'accent_tint_on': 'rgba(67, 160, 71, 0.26)',
                  'accent_fill_hover': '#1b5e20',
                  'accent_fill_pressed': '#0f3d13',
                  'accent_border': 'rgba(67, 160, 71, 0.45)',
                  'accent_border_soft': 'rgba(67, 160, 71, 0.24)',
                  'cta_fill': '#2e7d32',
                  'cta_fill_hover': '#1b5e20',
                  'cta_fill_pressed': '#0f3d13',
                  'on_cta': '#ffffff',
                  'on_accent': '#ffffff',
                  'on_accent_disabled': '#e8f5e9',
                  'success': '#3cbb72',
                  'success_tint': 'rgba(60, 187, 114, 0.14)',
                  'alert': '#f68f3c',
                  'alert_tint': 'rgba(246, 143, 60, 0.14)',
                  'danger': '#ee5c61',
                  'danger_tint': 'rgba(238, 92, 97, 0.14)',
                  'tooltip_bg': '#111214',
                  'tooltip_text': '#f2f3f4',
                  'tooltip_muted': '#a5a8ad',
                  'tooltip_border': '#2e3033',
                  'shadow_alpha': 0.34}}

# Status tags and file badges: (fill, ink). Dark fills are rgba; use solid() for QColor / item backgrounds.
TAGS = {False: {'neutral': ('#eef0f3', '#5b5f66'),
                 'info': ('#e7f0fd', '#1f5fbf'),
                 'success': ('#e6f4ea', '#1e7e3e'),
                 'alert': ('#fdf3d8', '#946200'),
                 'danger': ('#fdecec', '#c4302b'),
                 'purple': ('#f0eafc', '#6b3fc4')},
        True: {'neutral': ('#2b2c2f', '#a5a8ad'),
                'info': ('rgba(90, 150, 240, 0.20)', '#8db7f5'),
                'success': ('rgba(60, 187, 114, 0.18)', '#6fd29a'),
                'alert': ('rgba(230, 180, 60, 0.18)', '#e8c26a'),
                'danger': ('rgba(238, 92, 97, 0.18)', '#f28b8f'),
                'purple': ('rgba(160, 120, 240, 0.20)', '#bea2f5')}}
FILE_BADGES = {False: {'pdf': ('#fdecec', '#c4302b'),
                        'table': ('#e6f4ea', '#1e7e3e'),
                        'text': ('#fdf3d8', '#946200'),
                        'vector': ('#e7f0fd', '#1f5fbf'),
                        'raster': ('#f0eafc', '#6b3fc4'),
                        'image': ('#e0f4f3', '#0f7b75'),
                        'web': ('#fdeee2', '#ad4f00'),
                        'other': ('#eef0f3', '#5b5f66')},
               True: {'pdf': ('rgba(238, 92, 97, 0.18)', '#f28b8f'),
                       'table': ('rgba(60, 187, 114, 0.18)', '#6fd29a'),
                       'text': ('rgba(230, 180, 60, 0.18)', '#e8c26a'),
                       'vector': ('rgba(90, 150, 240, 0.20)', '#8db7f5'),
                       'raster': ('rgba(160, 120, 240, 0.20)', '#bea2f5'),
                       'image': ('rgba(60, 190, 180, 0.18)', '#6fd3cb'),
                       'web': ('rgba(246, 143, 60, 0.18)', '#f6a865'),
                       'other': ('#2b2c2f', '#a5a8ad')}}

FONT_FIGURE, FONT_TITLE, FONT_HEADING, FONT_PROSE = 32, 21, 17, 14
FONT_BASE, FONT_BODY, FONT_HINT, FONT_MICRO = 13, 12, 11, 10
WEIGHT_TITLE = 600
# 500 renders as regular on Windows with Qt 6
WEIGHT_MEDIUM = 600 if sys.platform.startswith("win") and not QT_VERSION_STR.startswith("5.") else 500
MONO_FAMILY = "Consolas, 'DejaVu Sans Mono', Menlo, monospace"
RADIUS_CHIP, RADIUS_CONTROL, RADIUS_CARD, RADIUS_SHEET = 4, 8, 12, 16
SPACE_TIGHT, SPACE_CARD, SPACE_OUTER, SPACE_STAGE = 4, 8, 12, 16
CARD_PADDING, DIALOG_PADDING = 12, 24
HEIGHT_BUTTON, HEIGHT_BUTTON_SMALL, HEIGHT_BUTTON_WIDE = 32, 28, 36
HEIGHT_ROW, HEIGHT_CHIP, HEIGHT_ICON_BUTTON, HEIGHT_HEADER = 28, 24, 28, 36
GLYPH, GLYPH_ROW, GLYPH_SMALL = 16, 18, 14
MOTION_HOVER_MS, MOTION_FADE_MS, MOTION_POP_MS, MOTION_EXIT_MS, MOTION_MOVE_MS, MOTION_FOLD_MS = 120, 150, 160, 120, 240, 300
TOAST_MS, TOAST_WARN_MS = 3000, 6000

_RGBA = re.compile(r"rgba\(\s*(\d+),\s*(\d+),\s*(\d+),\s*([\d.]+)\s*\)")


def solid(colour, over):
    """An rgba() colour blended over a hex background, as '#rrggbb' (Qt 5's QColor can't parse rgba())."""
    m = _RGBA.fullmatch(colour.strip())
    if not m:
        return colour
    r, g, b, a = int(m[1]), int(m[2]), int(m[3]), float(m[4])
    base = QColor(over)
    mix = [round(c * a + o * (1 - a)) for c, o in zip((r, g, b), (base.red(), base.green(), base.blue()))]
    return "#%02x%02x%02x" % tuple(mix)


def is_dark(widget=None):
    """Follow the QGIS palette, not the OS setting."""
    pal = widget.palette() if widget is not None else QApplication.palette()
    return pal.color(QPalette.ColorRole.Window).lightness() < 128


def theme(widget=None):
    return TOKENS[is_dark(widget)]


# ---------------------------------------------------------------- font scaling

_PX = re.compile(r"\b(font-size|min-height|max-height|min-width|height|width):\s*(\d+)px")


def font_scale():
    """How much larger than the OS font the user made QGIS's font (Options > General), clamped 1.0-2.0.

    QSS px sizes ignore that setting, so px sizes and fixed heights are multiplied by this.
    """
    try:
        from qgis.core import QgsSettings

        chosen = float(QgsSettings().value("qgis/stylesheet/fontPointSize", 0.0, type=float) or 0.0)
        chosen = chosen or QApplication.font().pointSizeF()
        system = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont).pointSizeF()
        return max(1.0, min(2.0, chosen / system)) if chosen > 0 and system > 0 else 1.0
    except Exception:  # noqa: BLE001 - styling must never stop the window from opening
        return 1.0


def scale_px(value, scale=None):
    """Scale an int, or every font-size / height / width px value in a stylesheet. Never shrinks."""
    scale = font_scale() if scale is None else max(1.0, scale)
    if isinstance(value, (int, float)):
        return int(round(value * scale))
    return _PX.sub(lambda m: f"{m[1]}: {int(round(int(m[2]) * scale))}px", value)


# ---------------------------------------------------------------- helpers

def repolish(widget):
    """Re-apply the stylesheet after a dynamic property changes."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def button(text, icon=None, role=None, height=HEIGHT_BUTTON, tip=None):
    """A QPushButton with a Lucide icon name and a role; height is scaled by prepare()."""
    b = QPushButton(text)
    if icon:
        b.setProperty("lucide", icon)
    if role:
        b.setProperty("role", role)
    b.setProperty("h", height)
    if tip:
        b.setToolTip(tip)
    return b


def tag(text, tone="neutral", dark=None, badge=False):
    """A status tag (tone: neutral, info, success, alert, danger, purple) or, with badge=True, a file-type badge
    (pdf, table, text, vector, raster, image, web, other). Always add the word: colour is never the only cue.

    The colours go in the label's own stylesheet, which replaces the window's rule for that label, so the whole
    rule is set here. Call again (or rebuild) after a theme change.
    """
    dark = is_dark() if dark is None else dark
    t = TOKENS[dark]
    fill, ink = (FILE_BADGES if badge else TAGS)[dark][tone]
    w = QLabel(text)
    w.setAlignment(Qt.AlignmentFlag.AlignCenter)
    w.setStyleSheet(scale_px(f"QLabel {{ background: {solid(fill, t['surface_raised'])}; color: {ink}; border: none;"
                             f" border-radius: {RADIUS_CHIP}px; padding: {'0 4px' if badge else '1px 6px'};"
                             f" font-size: {FONT_MICRO if badge else FONT_HINT}px; font-weight: {WEIGHT_MEDIUM}; }}"))
    return w


def icon_button(icon, tip, size=HEIGHT_ICON_BUTTON):
    """A square QToolButton with only an icon. The tooltip doubles as the accessible name."""
    from qgis.PyQt.QtWidgets import QToolButton

    b = QToolButton()
    b.setProperty("lucide", icon)
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setFixedSize(size, size)
    return b


def prepare(root, scale=None):
    """Run once after the window is built: keyboard-only focus rings, button heights, drop-down rows."""
    scale = font_scale() if scale is None else scale
    for b in root.findChildren(QAbstractButton):
        if isinstance(b, (QPushButton,)) or b.property("lucide"):
            b.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            b.setProperty("ring", True)
        if isinstance(b, QPushButton):
            b.setFixedHeight(scale_px(int(b.property("h") or HEIGHT_BUTTON), scale))
    for c in root.findChildren(QComboBox):
        c.setItemDelegate(QStyledItemDelegate(c))  # without it ::item rules are ignored
    for v in root.findChildren(QTableView):  # row lines come from the stylesheet; the grid would double them
        v.setShowGrid(False)
        v.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        v.verticalHeader().setDefaultSectionSize(scale_px(HEIGHT_ROW, scale))
        v.horizontalHeader().setHighlightSections(False)
        v.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)


def apply_theme(root, scale=None):
    """Set the stylesheet and icons for the current palette. Call again on QEvent.PaletteChange."""
    t = theme(root)
    scale = font_scale() if scale is None else scale
    root.setStyleSheet(window_qss(t, scale, lucide.icon_file("chevron-down", t["text_secondary"]),
                                  lucide.icon_file("chevron-down", t["text_tertiary"])))
    lucide.set_icons(root, t, scale_px(GLYPH, scale))
    for w in root.findChildren(QWidget):
        if isinstance(w, (Switch, Spinner)):
            w.update()
    return t


# ---------------------------------------------------------------- the stylesheet

def window_qss(t, scale=1.0, chevron=None, chevron_off=None):
    """The one stylesheet for a plugin window, built from the theme t. Set it on the window, not the app."""
    arrow = f'QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}' if chevron else ""
    arrow_off = f'QComboBox::down-arrow:disabled {{ image: url("{chevron_off}"); }}' if chevron_off else ""
    wm, wt = WEIGHT_MEDIUM, WEIGHT_TITLE
    return scale_px(f"""
QDialog, QDockWidget > QWidget, QWidget#page {{ background: {t['surface_page']}; color: {t['text_primary']}; }}
QLabel {{ background: transparent; color: {t['text_primary']}; }}
QLabel[kind="figure"] {{ font-size: {FONT_FIGURE}px; font-weight: {wt}; }}
QLabel[kind="title"] {{ font-size: {FONT_TITLE}px; font-weight: {wt}; }}
QLabel[kind="heading"] {{ font-size: {FONT_HEADING}px; font-weight: {wt}; }}
QLabel[kind="subtitle"] {{ font-size: {FONT_BASE}px; font-weight: {wm}; }}
QLabel[kind="caption"] {{ font-size: {FONT_HINT}px; font-weight: {wm}; color: {t['text_secondary']}; }}
QLabel[kind="muted"] {{ font-size: {FONT_BODY}px; color: {t['text_secondary']}; }}
QLabel[kind="hint"] {{ font-size: {FONT_HINT}px; color: {t['text_secondary']}; }}
QLabel[kind="hint"][tone="error"] {{ color: {t['danger']}; }}
QLabel[kind="hint"][tone="warning"] {{ color: {t['alert']}; }}
QLabel[kind="byline"] {{ font-size: {FONT_MICRO}px; color: {t['text_tertiary']}; }}
QLabel[kind="msg"] {{ border: none; border-radius: {RADIUS_CARD}px; padding: 8px 12px; font-size: {FONT_BODY}px; background: {t['surface_field']}; }}
QLabel[kind="msg"][tone="success"] {{ background: {t['success_tint']}; }}
QLabel[kind="msg"][tone="warning"] {{ background: {t['alert_tint']}; }}
QLabel[kind="msg"][tone="error"] {{ background: {t['danger_tint']}; color: {t['danger']}; }}

QPushButton {{ background: {t['surface_raised']}; color: {t['text_primary']}; border: 1px solid {t['border_strong']};
  border-radius: {RADIUS_CONTROL}px; padding: 0 12px; font-size: {FONT_BODY}px; font-weight: {wm}; }}
QPushButton:hover {{ background: {t['surface_hover']}; }}
QPushButton:pressed {{ background: {t['surface_pressed']}; }}
QPushButton:disabled {{ color: {t['text_tertiary']}; border-color: {t['border_default']}; }}
QPushButton[ring="true"]:focus {{ border: 2px solid {t['accent_text']}; padding: 0 11px; outline: none; }}
QPushButton[role="primary"] {{ background: {t['accent']}; color: {t['on_accent']}; border: none; }}
QPushButton[role="primary"]:hover {{ background: {t['accent_fill_hover']}; }}
QPushButton[role="primary"]:pressed {{ background: {t['accent_fill_pressed']}; }}
QPushButton[role="primary"]:disabled {{ background: {t['accent_border']}; color: {t['on_accent_disabled']}; }}
QPushButton[role="primary"][ring="true"]:focus {{ border: 2px solid {t['text_primary']}; padding: 0 10px; }}
QPushButton[role="danger"] {{ color: {t['danger']}; }}
QPushButton[role="danger"]:hover {{ background: {t['danger_tint']}; }}
QPushButton[role="danger"]:pressed {{ background: {t['danger_tint']}; border-color: {t['danger']}; }}
QPushButton[role="danger"]:disabled {{ color: {t['text_tertiary']}; }}
QPushButton[role="danger"][ring="true"]:focus {{ border-color: {t['danger']}; }}
QPushButton[role="quiet"] {{ background: transparent; border: none; color: {t['text_secondary']}; padding: 4px 8px; }}
QPushButton[role="quiet"]:hover {{ background: {t['surface_hover']}; color: {t['text_primary']}; }}
QPushButton[role="quiet"]:pressed {{ background: {t['surface_pressed']}; color: {t['text_primary']}; }}
QPushButton[role="quiet"][ring="true"]:focus {{ padding: 2px 6px; }}
QPushButton[role="link"] {{ background: transparent; border: none; padding: 4px 0; color: {t['text_secondary']};
  font-size: {FONT_HINT}px; text-align: left; }}
QPushButton[role="link"]:hover {{ color: {t['text_primary']}; text-decoration: underline; }}
QDialogButtonBox QPushButton {{ min-height: 28px; min-width: 72px; }}

QToolButton {{ background: transparent; border: none; padding: 4px; border-radius: {RADIUS_CONTROL}px; color: {t['text_primary']}; }}
QToolButton:hover {{ background: {t['surface_hover']}; }}
QToolButton:pressed {{ background: {t['surface_pressed']}; }}
QToolButton[active="true"] {{ background: {t['accent_tint']}; }}
QToolButton[ring="true"]:focus {{ border: 2px solid {t['accent_text']}; outline: none; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolButton[role="chip"] {{ border: 1px solid {t['border_default']}; padding: 4px 8px; font-size: {FONT_BODY}px; font-weight: {wm}; }}
QToolButton[role="chip"]:hover {{ border-color: {t['border_strong']}; }}
QToolButton[role="chip"]:pressed, QToolButton[role="chip"][active="true"] {{ background: {t['surface_pressed']}; border-color: {t['border_strong']}; }}

QFrame#segmented {{ background: {t['surface_field']}; border: none; border-radius: {RADIUS_CONTROL}px; }}
QFrame#segmented QPushButton {{ background: transparent; color: {t['text_secondary']}; border: 1px solid transparent;
  border-radius: {RADIUS_CHIP}px; padding: 0 12px; }}
QFrame#segmented QPushButton:hover {{ color: {t['text_primary']}; }}
QFrame#segmented QPushButton:checked {{ background: {t['surface_raised']}; color: {t['text_primary']}; border: 1px solid {t['border_default']}; }}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox {{ color: {t['text_primary']}; background: {t['surface_raised']};
  border: 1px solid {t['border_input']}; border-radius: {RADIUS_CONTROL}px; padding: 0 8px; font-size: {FONT_BODY}px;
  selection-background-color: {t['accent_tint_on']}; selection-color: {t['text_primary']}; }}
QLineEdit {{ min-height: 28px; }}
QPlainTextEdit, QTextEdit {{ padding: 4px 8px; }}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {t['text_tertiary']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 2px solid {t['accent_text']}; }}
QLineEdit:disabled, QPlainTextEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ background: {t['surface_sunk']}; border-color: {t['border_default']}; color: {t['text_tertiary']}; }}
QPlainTextEdit#log {{ font-family: {MONO_FAMILY}; font-size: {FONT_HINT}px; background: {t['surface_field']};
  border: 1px solid {t['border_default']}; border-radius: {RADIUS_CHIP}px; color: {t['text_secondary']}; }}

QComboBox {{ color: {t['text_primary']}; background: {t['surface_raised']}; border: 1px solid {t['border_input']};
  border-radius: {RADIUS_CONTROL}px; padding: 0 28px 0 8px; font-size: {FONT_BODY}px; min-height: 26px; }}
QComboBox:hover {{ border-color: {t['text_tertiary']}; }}
QComboBox:focus, QComboBox:on {{ border-color: {t['accent_text']}; }}
QComboBox:disabled {{ background: {t['surface_sunk']}; color: {t['text_tertiary']}; border-color: {t['border_default']}; }}
QComboBox::drop-down {{ border: none; width: 28px; subcontrol-origin: padding; subcontrol-position: center right; }}
{arrow}
{arrow_off}
QComboBox QAbstractItemView {{ color: {t['text_primary']}; background: {t['surface_raised']}; border: 1px solid {t['border_strong']};
  border-radius: {RADIUS_CONTROL}px; padding: 4px; outline: none;
  selection-background-color: {t['surface_pressed']}; selection-color: {t['text_primary']}; }}
QComboBox QAbstractItemView::item {{ min-height: 24px; padding: 0 8px; border-radius: {RADIUS_CHIP}px; }}
QComboBox QAbstractItemView::item:hover {{ background: {t['surface_hover']}; }}
QComboBox QAbstractItemView::item:selected {{ background: {t['surface_pressed']}; }}

QListWidget, QListView, QTreeView {{ background: {t['surface_raised']}; border: 1px solid {t['border_default']};
  border-radius: {RADIUS_CONTROL}px; outline: none; padding: 4px; font-size: {FONT_BODY}px; color: {t['text_primary']}; }}
QListWidget::item, QListView::item {{ padding: 4px 8px; border: 1px solid transparent; border-radius: {RADIUS_CONTROL}px; }}
QListWidget::item:hover, QListView::item:hover {{ background: {t['surface_hover']}; }}
QListWidget::item:selected, QListView::item:selected {{ background: {t['surface_pressed']}; color: {t['text_primary']}; }}
QListWidget::item:selected:focus {{ border-color: {t['accent_border']}; }}
QListWidget#nav {{ background: transparent; border: none; padding: 4px 8px; font-size: {FONT_BASE}px; }}

QMenu {{ background: {t['surface_raised']}; border: 1px solid {t['border_strong']}; border-radius: {RADIUS_CARD}px; padding: 4px; }}
QMenu::item {{ background: transparent; padding: 4px 8px; min-height: 20px; border-radius: {RADIUS_CHIP}px;
  color: {t['text_secondary']}; font-size: {FONT_BODY}px; }}
QMenu::item:selected {{ background: {t['surface_hover']}; color: {t['text_primary']}; }}
QMenu::item:disabled {{ color: {t['text_tertiary']}; }}
QMenu::separator {{ height: 1px; background: {t['border_default']}; margin: 4px 8px; }}
QToolTip {{ color: {t['tooltip_text']}; background: {t['tooltip_bg']}; border: 1px solid {t['tooltip_border']};
  border-radius: {RADIUS_CHIP}px; padding: 4px 8px; font-size: {FONT_HINT}px; }}

QFrame#card, QGroupBox {{ background: {t['surface_raised']}; border: 1px solid {t['border_default']}; border-radius: {RADIUS_CARD}px; }}
QGroupBox {{ margin-top: 14px; padding-top: 8px; font-size: {FONT_BASE}px; font-weight: {wm}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {t['text_primary']}; }}
QFrame#sheet, QFrame#popover {{ background: {t['surface_raised']}; border: 1px solid {t['border_strong']}; border-radius: {RADIUS_SHEET}px; }}
QFrame#popover {{ border-radius: {RADIUS_CARD}px; }}
QFrame#inset {{ background: {t['surface_sunk']}; border: 1px solid {t['border_default']}; border-radius: {RADIUS_CONTROL}px; }}
QFrame#settingsGroup {{ background: {t['surface_raised']}; border: 1px solid {t['border_default']}; border-radius: {RADIUS_CARD}px; }}
QFrame#settingsGroup[tone="error"] {{ background: {t['danger_tint']}; border-color: {t['danger']}; }}
QFrame#settingsRow {{ background: transparent; border: none; }}
QFrame#divider {{ background: {t['border_default']}; border: none; min-height: 1px; max-height: 1px; }}
QWidget#noticeBar {{ background: {t['accent_tint']}; border: 1px solid {t['accent_border_soft']}; border-radius: {RADIUS_CARD}px; }}
QWidget#noticeBar[tone="warning"] {{ background: {t['alert_tint']}; border-color: {t['alert']}; }}
QFrame#toast {{ background: {t['tooltip_bg']}; border: 1px solid {t['tooltip_border']}; border-radius: {RADIUS_CARD}px; }}
QFrame#toast QLabel {{ color: {t['tooltip_text']}; font-size: {FONT_BODY}px; }}
QFrame#toast QPushButton {{ background: transparent; border: none; padding: 0; color: {t['tooltip_text']}; }}
QFrame#toast QPushButton:hover {{ text-decoration: underline; }}

QProgressBar {{ background: rgba(128, 128, 128, 0.18); border: none; border-radius: 2px; max-height: 4px; min-height: 4px; }}
QProgressBar::chunk {{ background: {t['text_tertiary']}; border-radius: 2px; }}
QProgressBar[tone="accent"]::chunk {{ background: {t['accent']}; }}

QTabWidget::tab-bar {{ left: 0; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {t['text_secondary']}; padding: 6px 10px; margin-right: 4px;
  border: none; border-bottom: 2px solid transparent; }}
QTabBar::tab:hover {{ color: {t['text_primary']}; border-bottom-color: {t['border_strong']}; }}
QTabBar::tab:selected {{ color: {t['text_primary']}; border-bottom-color: {t['accent']}; }}
QTabBar::tab:disabled {{ color: {t['text_tertiary']}; }}
QTabWidget::pane {{ background: {t['surface_raised']}; border: 1px solid {t['border_default']};
  border-radius: {RADIUS_CARD}px; margin-top: 6px; padding: 4px; }}
QTabWidget QStackedWidget > QWidget {{ background: transparent; }}
QTabWidget QListWidget, QTabWidget QListView, QTabWidget QTreeView, QTabWidget QTableWidget,
QTabWidget QTableView, QTabWidget QTextBrowser {{ background: transparent; border: none; border-radius: 0; }}

QTableWidget, QTableView {{ background: {t['surface_raised']}; border: 1px solid {t['border_default']}; border-radius: {RADIUS_CONTROL}px;
  font-size: {FONT_BODY}px; color: {t['text_primary']}; outline: none;
  selection-background-color: {t['accent_tint_on']}; selection-color: {t['text_primary']}; }}
QTableView::item {{ padding: 0 8px; border: none; border-bottom: 1px solid {t['border_default']}; }}
QTableView::item:hover {{ background: {t['surface_hover']}; }}
QTableView::item:selected {{ background: {t['accent_tint_on']}; color: {t['text_primary']}; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{ background: transparent; color: {t['text_secondary']}; border: none;
  border-bottom: 1px solid {t['border_strong']}; padding: 4px 8px; font-size: {FONT_HINT}px; font-weight: {wm}; }}
QHeaderView::section:hover {{ color: {t['text_primary']}; }}
QTableCornerButton::section {{ background: transparent; border: none; border-bottom: 1px solid {t['border_strong']}; }}
QTextBrowser {{ background: transparent; border: none; font-size: {FONT_BASE}px; color: {t['text_primary']}; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; border: none; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0; border: none; }}
QScrollBar::handle:vertical {{ background: {t['border_strong']}; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:horizontal {{ background: {t['border_strong']}; border-radius: 4px; min-width: 32px; }}
QScrollBar::handle:hover, QScrollBar::handle:pressed {{ background: {t['text_tertiary']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none; background: none; }}
QScrollBar::up-arrow, QScrollBar::down-arrow, QScrollBar::left-arrow, QScrollBar::right-arrow {{ width: 0; height: 0; image: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QAbstractScrollArea::corner {{ background: transparent; border: none; }}
""", scale)


# ---------------------------------------------------------------- painted widgets

class Switch(QAbstractButton):
    """On/off switch for settings that apply at once. 38 x 22; checkable; keyboard focus only."""

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(bool(checked))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(38, 22)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def sizeHint(self):  # noqa: N802
        return QSize(38, 22)

    def paintEvent(self, _event):  # noqa: N802
        t = theme(self)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        ink = QColor(t["text_primary"])
        on = self.isChecked()
        track = QColor(t["accent"]) if on else QColor(ink)
        if not on:
            track.setAlphaF(0.28)
        if not self.isEnabled():
            track.setAlphaF(0.18)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        r = rect.height() / 2
        p.drawRoundedRect(rect, r, r)
        knob_d = rect.height() - 6
        x = rect.right() - 3 - knob_d if on else rect.left() + 3
        knob = QColor("#ffffff") if on else QColor(ink)
        if not on:
            knob.setAlphaF(0.9)
        p.setBrush(knob)
        p.drawEllipse(QRectF(x, rect.top() + 3, knob_d, knob_d))
        if self.hasFocus():
            ring = QColor(ink)
            ring.setAlphaF(0.55)
            p.setPen(QPen(ring, 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            inner = rect.adjusted(1, 1, -1, -1)
            p.drawRoundedRect(inner, inner.height() / 2, inner.height() / 2)
        p.end()


class Spinner(QWidget):
    """Busy indicator: a 270 degree arc turning 30 degrees every 80 ms. Runs only while visible."""

    def __init__(self, diameter=14, parent=None):
        super().__init__(parent)
        self._angle, self._d, self._wanted = 0, diameter, False
        self.setFixedSize(diameter, diameter)
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._advance)

    def start(self):
        self._wanted = True
        if self.isVisible():
            self._timer.start()

    def stop(self):
        self._wanted = False
        self._timer.stop()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if self._wanted:
            self._timer.start()

    def hideEvent(self, event):  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _advance(self):
        self._angle = (self._angle + 30) % 360
        self.update()

    def paintEvent(self, _event):  # noqa: N802
        colour = QColor(theme(self)["text_primary"])
        colour.setAlphaF(0.7)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        side = self._d - 4.0
        pen = QPen(colour)
        pen.setWidthF(max(1.6, self._d / 7.0))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side), int(-self._angle * 16), 270 * 16)
        p.end()


class Toast(QFrame):
    """Short, non-blocking confirmation at the bottom of host, with an optional link (e.g. Undo).

    Toast.show_text(host, "Layer added", "Undo", undo_callback). Not for errors that need action.
    """

    _current = {}

    def __init__(self, host, text, link=None, on_link=None, warning=False):
        super().__init__(host)
        self.setObjectName("toast")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(self)
        row.setContentsMargins(CARD_PADDING, SPACE_CARD, CARD_PADDING, SPACE_CARD)
        row.setSpacing(SPACE_CARD)
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(label)
        if link:
            b = QPushButton(link)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda: (on_link and on_link(), self.close()))
            row.addWidget(b)
        self._timer = QTimer(self, singleShot=True, interval=TOAST_WARN_MS if warning else TOAST_MS)
        self._timer.timeout.connect(self._fade_out)
        self._fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._fx)

    @classmethod
    def show_text(cls, host, text, link=None, on_link=None, warning=False):
        old = cls._current.get(id(host))
        if old is not None:
            old.close()
        toast = cls(host, text, link, on_link, warning)
        cls._current[id(host)] = toast
        toast.adjustSize()
        toast.move(max(0, (host.width() - toast.width()) // 2), max(0, host.height() - toast.height() - 16))
        toast.show()
        toast.raise_()
        toast._animate(0.0, 1.0, MOTION_FADE_MS)
        toast._timer.start()
        return toast

    def _animate(self, start, end, ms, done=None):
        self._anim = QPropertyAnimation(self._fx, b"opacity", self)
        self._anim.setDuration(ms)
        self._anim.setStartValue(start)
        self._anim.setEndValue(end)
        self._anim.setEasingCurve(QEasingCurve.Type.OutQuint)
        if done:
            self._anim.finished.connect(done)
        self._anim.start()

    def _fade_out(self):
        self._animate(1.0, 0.0, MOTION_EXIT_MS, self.close)

    def enterEvent(self, event):  # noqa: N802 - hovering keeps it open
        self._timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802
        self._timer.start()
        super().leaveEvent(event)
