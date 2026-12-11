---
name: qgis-ui-identity
description: Design system for QGIS plugin interfaces (PyQGIS / Qt 5 and 6). Use when building, restyling or reviewing any plugin dock, dialog, settings window, form, toolbar, menu, popover, alert, toast or GIS data card. Gives semantic light/dark colour tokens, type scale, spacing, and tested QSS recipes for every component (buttons, fields, drop-downs, switches, lists, menus, tooltips, progress, scroll bars, tabs, tables), plus screen layouts and Qt pitfalls. Quiet neutral surfaces, one green accent, compact desktop ergonomics, keyboard-only focus rings, font scaling with the QGIS font setting. Brand-neutral: each plugin keeps its own name, logo and accent.
---

# QGIS UI Identity

## Purpose

A shared design system that makes QGIS plugins look like one calm, modern, native desktop family, not embedded web pages. The language is quiet, neutral, compact and rounded, with one green accent. The map and the user's task stay the focus.

It covers the look only. Each plugin keeps its own name, logo, wording and workflow; do not add features to match a design.

**Files:**

- [design-tokens.json](references/design-tokens.json): every colour, size, motion and component value, light and dark.
- [components.md](references/components.md): QSS recipes and specs for every control. Buttons, focus ring, text fields, drop-down, switch and check box, list and navigation rows, menus, popovers, tooltips, alerts, toasts, confirm dialog, cards and settings groups, badges and tags, progress, scroll bars, tabs, tables, shadows.
- [layouts.md](references/layouts.md): how they combine. Dock panel, tool dialog, header, settings window, menus and overflow, empty state, GIS cards, update and about cards.
- **assets/**: code to copy into a plugin's `ui/` folder. Works on QGIS 3.28 (Qt 5) and later; uses Qt 6-safe scoped enums.
  - [ui_kit.py](assets/ui_kit.py): `TOKENS`, `TAGS`, `FILE_BADGES`, the size constants, and:
    - `is_dark()`, `theme()`, `solid()` (rgba blended to hex);
    - `font_scale()`, `scale_px()`;
    - `window_qss()`: the whole stylesheet from components.md;
    - `apply_theme(window)` and `prepare(window)` (keyboard focus rings, button heights, drop-down delegates);
    - `button()`, `icon_button()`, `tag()`, `repolish()`;
    - painted `Switch` and `Spinner`, and a fading `Toast`.
  - [lucide.py](assets/lucide.py): 184 Lucide icons (ISC notice included), `svg()`, `pixmap()`, `icon()`, `icon_file()` for QSS `url()`, `set_icons(root, t)` for buttons with a `lucide` property, `names()`.
  - [demo.py](assets/demo.py): renders a gallery of every component, the menu, a toast and all icons to PNG in light and dark. Run it with QGIS's Python after changing the kit, and look at the PNGs.

## Workflow

1. Read the target plugin's widgets, theme helpers, supported QGIS versions and user workflow. Find the primary action and the information order.
2. Copy `assets/ui_kit.py` and `assets/lucide.py` into the plugin's `ui/` folder. Rename `lucide.ICON_DIR` to something unique to the plugin. If the plugin already has a theme module, take what it lacks from these instead. No colour literals in screens.
3. Build the window with `button(text, icon, role)`, `icon_button()`, `tag()`, `Switch`, and `kind` / `tone` properties on labels and frames. Then call `prepare(window)` once and `apply_theme(window)`, and call `apply_theme` again on `QEvent.PaletteChange`. Trim `window_qss()` to the recipes the plugin uses if it should stay small.
4. Compose screens from [layouts.md](references/layouts.md): header, content, actions, status. Keep business logic, signals and stored settings unchanged unless asked.
5. Give every control its states. Check narrow and wide sizes and both themes by rendering (section 10). Report what was not tested.

## 1. Design principles

- Neutral grey surfaces, near-black / near-white text, 1px borders, and green only for the main action, selection and success. No gradients, glass, neon, big shadows or web-style hero sections.
- Clear hierarchy, short labels, visible status, low noise, progressive disclosure. Don't nest cards when a divider or plain text will do.
- Compact enough for a docked GIS panel. Content wraps or moves before essential actions are cut.
- Native Qt widgets and the host font. Custom painting only where QSS can't do it (switch, spinner, shadow).
- One primary action per region. Every other action is secondary or quiet.

## 2. Colours

Main roles (the full set, with tints, tooltip, tag and file-badge colours, is in `design-tokens.json`):

| Token | Role | Light | Dark |
|---|---|---|---|
| `surface_page` | Window / dock background | `#f7f8fa` | `#17181a` |
| `surface_raised` | Cards, fields, menus | `#ffffff` | `#232427` |
| `surface_sunk` | Insets, settings content, disabled fields | `#f4f6f8` | `#1f2022` |
| `surface_field` | Neutral tint, chips, segmented track | `#eef0f3` | `#2b2c2f` |
| `surface_hover` | Hover | `#eff1f4` | `#2a2b2e` |
| `surface_pressed` | Pressed, selected row | `#e2e5ea` | `#313236` |
| `text_primary` | Main text | `#1f2124` | `#f2f3f4` |
| `text_secondary` | Descriptions, icons | `#5b5f66` | `#a5a8ad` |
| `text_tertiary` | Hints, disabled, placeholders | `#696d73` | `#8f939a` |
| `border_default` | Cards, dividers | `#e2e5ea` | `#2e3033` |
| `border_strong` | Buttons, menus, popovers, scroll handle | `#cdd2d9` | `#3a3c40` |
| `border_input` | Field and combo borders | `#80868f` | `#7a7d83` |
| `accent` | Primary fill, switch on | `#2e7d32` | `#2e7d32` |
| `accent_fill_hover` / `_pressed` | Primary hover / pressed | `#1b5e20` / `#0f3d13` | same |
| `accent_text` | Green text, links, focus ring | `#4d7c0f` | `#66bb6a` |
| `accent_tint` / `accent_tint_on` | Active icon button, selection | green at 0.10 / 0.20 | 0.16 / 0.26 |
| `on_accent` | Text on green | `#ffffff` | `#ffffff` |
| `success` / `success_tint` | Success | `#147a3d` / `#e8f5ed` | `#3cbb72` / 0.14 |
| `alert` / `alert_tint` | Warning | `#b35200` / `#fdf1e5` | `#f68f3c` / 0.14 |
| `danger` / `danger_tint` | Error, destructive | `#c9353a` / `#fcecec` | `#ee5c61` / 0.14 |
| `tooltip_bg` / `tooltip_text` | Tooltip, toast (dark in both themes) | `#25272b` / `#f6f7f8` | `#111214` / `#f2f3f4` |

- Accent fill and accent text are different roles: never use the dark green fill as small text on a dark background.
- A plugin with its own brand colour may replace the accent roles, keeping the neutrals. Check contrast for the new fill, text and tint.
- Data colours (status, class, match type) are functional. Keep them, readable in both themes, using the tag palette, and don't turn them into the accent.

**Theme:** dark when `QApplication.palette().color(QPalette.Window).lightness() < 128`. Decide it when the window is built, and again on `PaletteChange`; never only at import. Follow the QGIS palette, not the OS setting.

## 3. Typography

Use the host font. On Windows, use Segoe UI when the host family is empty or a legacy alias; elsewhere inherit the Qt font. Keep CJK fallbacks. Never ship a typeface.

| Token | px | Use |
|---|---:|---|
| `FONT_FIGURE` | 32 | Single headline number |
| `FONT_TITLE` | 21 | Page title, KPI value, empty-state title |
| `FONT_HEADING` | 17 | Dialog / section heading |
| `FONT_PROSE` | 14 | Long reading text |
| `FONT_BASE` | 13 | Inputs, list items, setting names |
| `FONT_BODY` | 12 | Buttons, compact body, menus |
| `FONT_HINT` | 11 | Hints, metadata, tags |
| `FONT_MICRO` | 10 | Bylines, badges |

- Weights: medium 500 (600 on Windows with Qt 6, where 500 renders as regular); titles 600.
- Mono: `Consolas, 'DejaVu Sans Mono', Menlo, monospace`.
- Prose: line height about 155%, 12px paragraph gap.

**Font scaling.** QSS `font-size: Npx` ignores the font size chosen in QGIS Options. Compute `scale = QgsSettings().value("qgis/stylesheet/fontPointSize") / QFontDatabase.systemFont(GeneralFont).pointSizeF()`, clamped to 1–2. Multiply every px size and fixed control height by it, never shrinking. Scale the sheet once.

## 4. Geometry and spacing

| Family | Values (px) |
|---|---|
| Spacing | 4 tight, 8 card, 12 outer, 16 stage |
| Padding | 12 card, 24 dialog |
| Radii | 4 chip, 8 control / row, 12 card / menu / popover, 16 sheet / pill |
| Heights | 32 button, 28 small button / row / icon button, 36 wide CTA / header, 24 chip / min hit |
| Glyphs | 16 default, 18 row, 14 small |
| Dock | min width 320, margin 12 (16 empty state) |
| Settings | nav 228 wide, items 32, rows padded 12, page sides 28 |

Keep the 4 / 8 / 12 / 16 rhythm. Grow sizes when fonts, translation or accessibility need it. Use layouts, stretches and size policies, not absolute positions.

## 5. Components (summary)

The full recipes are in [components.md](references/components.md). The rules that matter most:

- **Buttons:** primary = green fill, white text, no border, radius 8, 32px. Secondary = raised fill, 1px strong border. Danger = secondary with red text and red tint on hover. Quiet = transparent, secondary text. Disabled primary = `accent_border` fill with `on_accent_disabled` text.
- **Focus:** a 2px ring for keyboard focus only, via `Qt.TabFocus` and a `ring` property. Ring colour: `text_primary` on green, `accent_text` on secondary, `danger` on danger. Padding shrinks by 1px so text doesn't move.
- **Fields:** raised fill, 1px `border_input`, radius 8; hover `text_tertiary` border; focus `accent_border` (or 2px `accent_text`); disabled on `surface_sunk`.
- **Drop-downs:** 28px drop-down area with a rendered chevron PNG; a styled popup with 24px rows. Needs `QStyledItemDelegate`.
- **Switch:** painted 38×22, green track when on, white knob, for settings that apply at once.
- **Menus and popovers:** raised, 1px strong border, radius 12, 4px padding, 28px rows with radius 4, hover `surface_hover`.
- **Tooltips and toasts:** dark in both themes (`tooltip_*`). A toast lasts 3 s (6 s for a warning) and is never used for errors that need action.
- **Alerts:** tinted inline cards (info / success / warning / error) next to the cause, a dismissible notice bar for announcements, field hints for validation. Every alert has text and an icon, not colour alone.
- **Cards:** raised, 1px default border, radius 12, padding 12. Settings groups are cards of rows with inset dividers.
- **Progress:** a 4px bar with the count in a label, a 14px painted spinner, a status line; Stop replaces Run while busy.
- **Scroll bars:** 8px, transparent track, `border_strong` handle with radius 4, no arrows.

## 6. Icons

- Use Lucide outline icons (ISC licence; keep its notice with the icon data). Copy the SVG paths you need into the plugin.
- Render from a 24×24 viewBox with round caps and joins. Stroke 2.4 at ≤13px, 2.2 at ≤16px, 2.0 above. Show them at 14–18px. Render through `QSvgRenderer` at 2× for high-DPI.
- Colour: `text_secondary` for neutral actions; `on_accent` on primary buttons; `danger` on danger buttons; `accent_text` for active or success; `text_tertiary` when disabled.
- Use native QGIS layer and geometry icons where they carry GIS meaning.
- Every icon-only control needs a tooltip and an accessible name.
- The plugin's toolbar icon is its own: a rounded tile in the plugin's colour with one white Lucide glyph works well at 16–24px.

## 7. Motion and states

| Interaction | ms | Easing |
|---|---:|---|
| Hover / exit | 120 | — |
| Fade | 150 | OutQuint |
| Pop-in | 160 | OutQuint |
| Move | 240 | InOutQuart |
| Fold / expand | 300 | InOutQuart |

- Animate opacity and small movement only. Skip animation offscreen or when reduced motion is set. Every state must be clear without motion.
- Every control has normal, hover, pressed, keyboard focus and disabled states, and where relevant selected, loading and error.
- Status uses text or an icon as well as colour.
- Long work runs off the main thread, with progress and Stop. No fake progress or fake success.

## 8. Implementation conventions

- Import Qt from `qgis.PyQt`. Handle Qt 5 / Qt 6 enum differences with helpers. Support the plugin's declared QGIS range (test the oldest).
- **One stylesheet on the plugin's own window**, never on `QApplication` or QGIS widgets. Child message boxes inherit it.
- Choose variants with dynamic properties (`role="primary"`, `kind`, `tone`, `active`, `ring`). After changing one at run time, `style().unpolish(w); style().polish(w)`.
- Object names for unique parts (`#nav`, `#toast`, `#settingsGroup`). Set `WA_StyledBackground` on custom `QWidget` surfaces.
- Build in this order: tokens → stylesheet function → helpers (`button(text, icon, role)`, `card()`, `set_icons(root, tokens)`) → screens.
- Keep UI separate from processing, files and network. Use signals and slots and proper parenting.
- All user text through `self.tr()` / `QCoreApplication.translate`. Allow for long translations and RTL. Elide only where essential, with the full text in a tooltip.

## 9. Verification checklist

- Both themes render with consistent surfaces and readable text. Aim for 4.5:1 for text and 3:1 for meaningful non-text, including disabled states.
- At ~320px dock width and when wide, nothing overlaps or is cut off, and there is no stray horizontal scroll.
- Keyboard: Tab order, the focus ring, Enter on the default button, Esc closes popovers and dialogs. Tooltips and accessible names on icon-only controls.
- Hover, pressed, selected, disabled, loading and error states all show.
- A larger QGIS font size, 150% DPI and long translated labels don't break layouts.
- Existing actions, signals, processing and stored settings still work.
- Tested on the QGIS / Qt versions available. If only static checks were possible, say so.

## 10. Qt pitfalls and how to check the result

- **Tabs:** `font-weight` / `font-size` in `QTabBar::tab` makes Qt size with one font and paint with another, so labels are clipped. Keep fonts out of the tab rule and set `min-width`.
- **Scroll areas:** the viewport keeps the host's grey. Use `QScrollArea > QWidget > QWidget { background: transparent; }`.
- **Group boxes as cards:** use `margin-top` for the title, `::title { subcontrol-origin: margin; left: 12px; }`, and reduce the layout's top margin to about 8px, or the card opens with an empty band.
- **`QColor("rgba(...)")`** is not parsed by Qt 5. For item backgrounds, blend the tint over `surface_raised` to a solid colour.
- **Heights:** QSS `min-height` is applied at polish time and replaces `setFixedHeight`'s minimum. Set button heights one way only: `setFixedHeight(scaled)` on every button, plus `QDialogButtonBox QPushButton { min-height: 28px; min-width: 72px; }` for message boxes.
- **Drop-down rows:** `QComboBox QAbstractItemView::item` rules are ignored by the default combo delegate. Set `QStyledItemDelegate` on each combo after building the window. The chevron must be an image file: write PNGs per colour to a temp folder and use forward slashes.
- **`&` in button text** is a mnemonic. "Fix & Export" shows as "Fix _Export". Write `&&`.
- **Layout spacing:** a `QGridLayout` with different horizontal and vertical spacing reports `spacing() == -1`, and layouts nested in it then fall back to a style default that the stylesheet shrinks to almost nothing. Call `setSpacing()` on every layout (4 / 8 / 12).
- **`QTableView::item` rules drop cell colours:** any `::item` rule makes Qt ignore colours set on cells in code, which silently removes status colour coding. Style tables at table level only (alternating rows, `selection-*`).
- **Run status must stay in view:** put progress, status text and Stop outside a scrolling input column, or they scroll away while a job runs.
- **Frames inside rounded containers:** a list, table or browser with its own border, radius or background inside a rounded card or tab pane shows square corners and double borders. One frame per area: the container draws it, and the children are transparent and borderless.
- **A widget's own `setStyleSheet("background: …")`** replaces the window's rules for that widget, so its radius and padding are lost. Give per-widget sheets the whole rule (see `ui_kit.tag()`), or use properties instead.
- **Hard-coded `QFont("Segoe UI", n)`** ignores the host font. Style by object name or property instead.
- **Rounded `QMenu` / popup corners** need a frameless, translucent window, or the corners are square on some platforms.
- **`QGraphicsDropShadowEffect`** on big widgets repaints slowly. Paint a cached blurred pixmap instead (components.md, Shadows).

**Check by rendering, not by reading the code.**

For the kit itself, run `assets/demo.py <out_folder> [scale]` with QGIS's Python. For a plugin window:

1. In QGIS's Python (`python-qgis-ltr.bat` on Windows), create `QgsApplication([], True)` and build the window without showing it.
2. Fill it with sample data.
3. Call `widget.grab()` once to settle the layout, then `widget.grab().save("x.png")`, and look at the PNG.
4. For dark, call `app.setStyle("Fusion")` and set a dark `QPalette` first: the Windows style ignores a dark palette.
5. Render both themes, every tab, open drop-downs, a scaled font (1.25×) with keyboard focus on a button, and the oldest supported QGIS.

This catches clipping and wrong backgrounds, but not QGIS's own dark-theme stylesheet or hover states. Say so when reporting.
