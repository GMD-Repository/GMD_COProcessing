# Component catalogue

Every recipe below is written against the token names in [design-tokens.json](design-tokens.json). `{surface_raised}` means `tokens.LIGHT["surface_raised"]` or `tokens.DARK[...]`. Upper-case names (`{FONT_BODY}`, `{RADIUS_CONTROL}`) are the scalar tokens. Pixel values in QSS must go through the font-scale helper (SKILL.md section 3) before the sheet is applied.

All of it is implemented in [../assets/ui_kit.py](../assets/ui_kit.py) (`window_qss()`, `Switch`, `Spinner`, `Toast`, `tag()`). Put all of this in **one stylesheet on the plugin's own window**. Choose variants with dynamic properties (`role`, `kind`, `active`, `ring`), not with separate per-widget sheets.

Contents:
- Buttons: primary, CTA, secondary, danger, quiet, link, icon, tool/chip, segmented, floating
- Focus ring
- Text fields: form field, compact field, search pill, multi-line, composer
- Drop-down (QComboBox)
- Switch and check box
- List and navigation rows
- Menus (QMenu)
- Popovers
- Tooltips
- Alerts: inline message, notice bar, prompt notice, field hint
- Toasts
- Confirm dialog
- Cards, sheets, insets, settings groups
- Badges, tags, chips
- Progress: bar, spinner, status line
- Scroll bars
- Tabs
- Tables and read-only text
- Shadows and elevation

---

## Buttons

All buttons: `border-radius: {RADIUS_CONTROL}px`, `font-size: {FONT_BODY}px`, `font-weight: {WEIGHT_MEDIUM}`, horizontal padding `0 12px`.

| Variant | Height | Rest | Hover | Pressed | Disabled | Use |
|---|---|---|---|---|---|---|
| Primary | 32 | `{accent}` fill, `{on_accent}` text, no border | `{accent_fill_hover}` | `{accent_fill_pressed}` | `{accent_border}` fill, `{on_accent_disabled}` text | The one main action of a region |
| CTA (wide) | 36 | `{cta_fill}`, `{on_cta}`, padding `0 16px`, `{FONT_BASE}` | `{cta_fill_hover}` | `{cta_fill_pressed}` | as primary | Full-width start / sign-in / upgrade action |
| Secondary | 32 | `{surface_raised}`, `{text_primary}`, 1px `{border_strong}` | `{surface_hover}` | `{surface_pressed}` | `{text_tertiary}` text, `{border_default}` border | Every other action |
| Danger | 32 | `{surface_raised}`, `{danger}` text, 1px `{border_strong}` | `{danger_tint}` | `{danger_tint}` + `{danger}` border | as secondary | Delete, remove, discard |
| Quiet | auto | transparent, `{text_secondary}`, padding `4px 8px` | `{surface_hover}`, `{text_primary}` | `{surface_pressed}` | `{text_tertiary}` | Later, Cancel inside cards, low-priority actions |
| Link | auto | transparent, no border, padding `4px 0`, `{text_secondary}`, `{FONT_HINT}`, `text-align: left` | underline + `{text_primary}` | | `{text_tertiary}` | Footer links, "Learn more" |

```css
QPushButton { background: {surface_raised}; color: {text_primary}; border: 1px solid {border_strong};
  border-radius: {RADIUS_CONTROL}px; padding: 0 12px; font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; }
QPushButton:hover { background: {surface_hover}; }
QPushButton:pressed { background: {surface_pressed}; }
QPushButton:disabled { color: {text_tertiary}; border-color: {border_default}; }

QPushButton[role="primary"] { background: {accent}; color: {on_accent}; border: none; }
QPushButton[role="primary"]:hover { background: {accent_fill_hover}; }
QPushButton[role="primary"]:pressed { background: {accent_fill_pressed}; }
QPushButton[role="primary"]:disabled { background: {accent_border}; color: {on_accent_disabled}; }

QPushButton[role="danger"] { color: {danger}; }
QPushButton[role="danger"]:hover { background: {danger_tint}; }
QPushButton[role="danger"]:pressed { background: {danger_tint}; border-color: {danger}; }

QPushButton[role="quiet"] { background: transparent; border: none; color: {text_secondary}; padding: 4px 8px; }
QPushButton[role="quiet"]:hover { background: {surface_hover}; color: {text_primary}; }

QPushButton[role="link"] { background: transparent; border: none; padding: 4px 0; color: {text_secondary};
  font-size: {FONT_HINT}px; text-align: left; }
QPushButton[role="link"]:hover { color: {text_primary}; text-decoration: underline; }
```

Set button heights with `setFixedHeight(scaled)` in code, not with QSS `min-height` (see SKILL.md section 10). Small buttons are 28px. A button with a leading icon uses a 16px glyph coloured `{on_accent}` (primary), `{danger}` (danger) or `{text_secondary}` (others); disabled glyph `{on_accent_disabled}` or `{text_tertiary}`.

**Icon button** (`QToolButton`, 28×28, 16px glyph, tooltip and accessible name required):

```css
QToolButton { background: transparent; border: none; padding: 4px; border-radius: {RADIUS_CONTROL}px; }
QToolButton:hover { background: {surface_hover}; }
QToolButton:pressed { background: {surface_pressed}; }
QToolButton[active="true"] { background: {accent_tint}; }   /* toggled on */
QToolButton::menu-indicator { image: none; width: 0; }      /* draw your own chevron */
```

A smaller inline icon button (inside a row or card, 24px) uses `border-radius: {RADIUS_CHIP}px`, hover `{surface_pressed}`, pressed `{border_strong}`.

**Tool / chip button with a menu** (outlined, e.g. "Mode ▾"):

```css
QToolButton[role="chip"] { background: transparent; border: 1px solid {border_default}; border-radius: {RADIUS_CONTROL}px;
  padding: 4px 8px; font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; color: {text_primary}; }
QToolButton[role="chip"]:hover { background: {surface_hover}; border-color: {border_strong}; }
QToolButton[role="chip"]:pressed, QToolButton[role="chip"][active="true"] { background: {surface_pressed}; border-color: {border_strong}; }
```

A borderless variant (text `{text_secondary}`, `{FONT_HINT}`, right padding = 12px chevron + 8) works for a selector sitting in a toolbar row.

**Segmented control** (2–4 exclusive options): a `QFrame#segmented` with `{surface_field}` background and `{RADIUS_CONTROL}` radius, holding checkable `QPushButton`s in a `QButtonGroup`:

```css
QFrame#segmented { background: {surface_field}; border: none; border-radius: {RADIUS_CONTROL}px; }
QFrame#segmented QPushButton { background: transparent; color: {text_secondary}; border: 1px solid transparent;
  border-radius: {RADIUS_CHIP}px; padding: 0 12px; font-size: {FONT_BODY}px; }
QFrame#segmented QPushButton:hover { color: {text_primary}; }
QFrame#segmented QPushButton:checked { background: {surface_raised}; color: {text_primary}; border: 1px solid {border_default};
  font-weight: {WEIGHT_MEDIUM}; }
```

**Floating round button** (e.g. "scroll to bottom"): 28×28, `{surface_raised}`, 1px `{border_strong}`, radius 14; hover `{surface_hover}` with `{text_tertiary}` border. Over photos or maps use `rgba(0,0,0,0.62)` fill with a `rgba(255,255,255,0.75)` 1px border, hover `0.88`.

## Focus ring

Show a ring for **keyboard focus only**:

1. After building the window, give every button `setFocusPolicy(Qt.TabFocus)` and `setProperty("ring", True)`.
2. Select `[ring="true"]:focus`, so a mouse click leaves no ring.
3. Shrink the padding by the extra border, so the label does not move.

```css
QPushButton[ring="true"]:focus { border: 2px solid {accent_text}; padding: 0 11px; outline: none; }
QPushButton[role="primary"][ring="true"]:focus { border: 2px solid {text_primary}; padding: 0 10px; }
QPushButton[role="danger"][ring="true"]:focus { border-color: {danger}; }
QToolButton[ring="true"]:focus { border: 2px solid {accent_text}; outline: none; }
```

The default button (`setDefault(True)`) still answers Enter. Fields show focus with their border colour (below), not a ring. List rows show it as a `{accent_border}` border on the selected item.

## Text fields

**Form field** (settings, dialogs, 30px tall = button height − 2):

```css
QLineEdit { color: {text_primary}; background: {surface_raised}; border: 1px solid {border_input};
  border-radius: {RADIUS_CONTROL}px; padding: 0 8px; font-size: {FONT_BODY}px;
  selection-background-color: {accent_tint_on}; selection-color: {text_primary}; }
QLineEdit:hover { border-color: {text_tertiary}; }
QLineEdit:focus { border-color: {accent_border}; }   /* or 2px {accent_text} for stronger feedback */
QLineEdit:disabled { background: {surface_sunk}; border-color: {border_default}; color: {text_tertiary}; }
```

Placeholder text uses `{text_tertiary}` (set the palette's `PlaceholderText` role). A placeholder never replaces a label.

**Compact field inside a card**: `{surface_field}` background, 1px `{border_strong}`, focus 1px `{accent}`.

**Search pill**: height 32, radius = height/2, left padding 40px for a 16px search glyph (add it with `QLineEdit.addAction(icon, LeadingPosition)`), right padding 14px. Focus changes the border to `{text_secondary}`. Inside a popover, the search field is borderless and transparent with `{FONT_BASE}` text, and a 1px rule below it.

**Multi-line** (`QPlainTextEdit`): like the form field with padding `4px 8px`. Logs and code use `{MONO_FAMILY}` at `{FONT_HINT}`, `{surface_field}` background, `{border_default}` border, `{RADIUS_CHIP}` radius and `{text_secondary}` text.

**Composer** (a large input with controls inside): `QFrame#composer` `{surface_raised}`, 1px `{border_strong}`, radius `{RADIUS_SHEET}`. Set a property `focused="true"` on focus-in and give it a 1px `{accent_border}` border. The inner `QPlainTextEdit` is transparent and borderless at `{FONT_BASE}`.

## Drop-down (QComboBox)

Styling a combo removes its native arrow, so supply all of it:

```css
QComboBox { color: {text_primary}; background: {surface_raised}; border: 1px solid {border_input};
  border-radius: {RADIUS_CONTROL}px; padding: 0 28px 0 8px; font-size: {FONT_BODY}px; min-height: 26px; }
QComboBox:hover { border-color: {text_tertiary}; }
QComboBox:focus, QComboBox:on { border-color: {accent_text}; }
QComboBox:disabled { background: {surface_sunk}; color: {text_tertiary}; border-color: {border_default}; }
QComboBox::drop-down { border: none; width: 28px; subcontrol-origin: padding; subcontrol-position: center right; }
QComboBox::down-arrow { image: url("<chevron.png>"); width: 12px; height: 12px; }
QComboBox::down-arrow:disabled { image: url("<chevron-disabled.png>"); }
QComboBox QAbstractItemView { color: {text_primary}; background: {surface_raised}; border: 1px solid {border_strong};
  border-radius: {RADIUS_CONTROL}px; padding: 4px; outline: none;
  selection-background-color: {surface_pressed}; selection-color: {text_primary}; }
QComboBox QAbstractItemView::item { min-height: 24px; padding: 0 8px; border-radius: {RADIUS_CHIP}px; }
QComboBox QAbstractItemView::item:hover { background: {surface_hover}; }
QComboBox QAbstractItemView::item:selected { background: {surface_pressed}; }
```

- Render the chevron-down glyph to a PNG per colour (`{text_secondary}`, `{text_tertiary}`) in a temp folder. Use forward slashes in the `url()`.
- `::item` rules only apply after `combo.setItemDelegate(QStyledItemDelegate(combo))`.

## Switch and check box

Use a **switch** for an on/off setting that applies at once, and a **check box** for a choice that is submitted with a form or for ticking items in a list.

The switch is painted (a `QAbstractButton`, checkable, `TabFocus`, pointing-hand cursor), 38×22:

- Track: a rounded rect with radius = height/2. On: `{accent}`. Off: `{text_primary}` at alpha 0.28. Disabled: alpha 0.18.
- Knob: diameter = height − 6, inset 3px. White when on; `{text_primary}` at 0.9 alpha when off. It slides from left to right over `{MOTION_HOVER_MS}`–`{MOTION_FADE_MS}`.
- Focus: a 1.5px ring in `{text_primary}` at 0.55 alpha, 1px inside the track.
- Pair it with a label on the left of the row. Give it an accessible name.

Check boxes and radio buttons can stay native. If styled, use an 16px indicator, radius 4 (check) or 8 (radio), 1px `{border_input}`. Checked state: `{accent}` fill with a white check PNG.

## List and navigation rows

Rows are 28px high (32 for navigation), `{RADIUS_CONTROL}` radius, 4px × 8px padding:

```css
QListWidget#nav { background: transparent; border: none; outline: none; padding: 4px 8px; font-size: {FONT_BASE}px; }
QListWidget#nav::item { padding: 4px 8px; border: 1px solid transparent; border-radius: {RADIUS_CONTROL}px; color: {text_primary}; }
QListWidget#nav::item:hover { background: {surface_hover}; }
QListWidget#nav::item:selected { background: {surface_pressed}; color: {text_primary}; }
QListWidget#nav::item:selected:focus { border-color: {accent_border}; }
```

- Row icon: 16px, `{text_secondary}` (18px in tall rows).
- Secondary text: `{FONT_HINT}` `{text_secondary}`. Metadata such as counts and dates: `{text_tertiary}`.
- Elide long paths in the middle and show the full text in a tooltip.
- In custom-painted rows, give the row three states as properties, `current`, `hover` and `held`, mapped to `{surface_field}`, `{surface_hover}` and `{surface_pressed}`.

## Menus (QMenu)

```css
QMenu { background: {surface_raised}; border: 1px solid {border_strong}; border-radius: {RADIUS_CARD}px; padding: 4px; }
QMenu::item { background: transparent; padding: 4px 8px; min-height: 20px; border-radius: {RADIUS_CHIP}px;
  color: {text_secondary}; font-size: {FONT_BODY}px; }
QMenu::item:selected { background: {surface_hover}; color: {text_primary}; }
QMenu::item:disabled { color: {text_tertiary}; }
QMenu::separator { height: 1px; background: {border_default}; margin: 4px 8px; }
```

- Rows are 28px (20 + 2×4 padding).
- Icons are 16px in `{text_secondary}`.
- Destructive items go last, after a separator, with `{danger}` text set on the action's font or with a custom widget action.
- A rounded `QMenu` shows square corners on some platforms unless `WA_TranslucentBackground` is set and the menu is frameless (`Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint`). Check by rendering.

## Popovers

A popover is a `QFrame` window opened with `Qt.Popup | Qt.FramelessWindowHint`, anchored to its trigger. It is used for pickers that need more than a menu: a section heading, notes per row, search, or a price or status line.

```css
QFrame#popover { background: {surface_raised}; border: 1px solid {border_strong}; border-radius: {RADIUS_CARD}px; }
QFrame#popover QLabel[kind="section"] { font-size: {FONT_HINT}px; color: {text_tertiary}; padding: 8px 8px 4px 8px; }
QFrame#popover QLabel[kind="title"] { font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; color: {text_primary}; }
QFrame#popover QLabel[kind="note"] { font-size: {FONT_HINT}px; color: {text_secondary}; }
QFrame#popover QLabel[kind="tag"] { font-size: {FONT_MICRO}px; color: {text_tertiary}; }
QFrame#popover QFrame[kind="rule"] { background: {border_default}; border: none; max-height: 1px; min-height: 1px; }
QFrame#popover QLabel[kind="empty"] { font-size: {FONT_BODY}px; color: {text_tertiary}; padding: 16px; }
```

- Rows: `{RADIUS_CONTROL}` radius with the `current`/`hover`/`held` states above. The current choice is marked with a check glyph in `{accent_text}`.
- Padding is 4px around the rows. Width follows the content, about 240–320px.
- Keep it on screen: flip it above the trigger when there is no room below.
- Close it with Esc; return focus to the trigger.
- For a shadow, paint it yourself (see Shadows): a `Qt.Popup` frame gets no drop shadow from QSS.

## Tooltips

Tooltips are dark in both themes, so they stand out over any surface:

```css
QToolTip { color: {tooltip_text}; background: {tooltip_bg}; border: 1px solid {tooltip_border};
  border-radius: {RADIUS_CHIP}px; padding: 4px 8px; font-size: {FONT_HINT}px; }
```

- Keep tooltips to a short plain sentence.
- Escape user text, or Qt may treat it as rich text.
- Secondary detail in a rich tooltip uses `{tooltip_muted}`.
- Every icon-only control needs one.

## Alerts

Four forms, from most to least prominent. Choose by how long the message matters.

**Inline message card**: status that stays until the situation changes, such as a failed run or a missing input.

```css
QLabel[kind="msg"] { border: none; border-radius: {RADIUS_CARD}px; padding: 8px 12px; font-size: {FONT_BODY}px; color: {text_primary}; }
QLabel[kind="msg"][tone="info"]    { background: {surface_field}; }
QLabel[kind="msg"][tone="success"] { background: {success_tint}; }
QLabel[kind="msg"][tone="warning"] { background: {alert_tint}; }
QLabel[kind="msg"][tone="error"]   { background: {danger_tint}; color: {danger}; }
```

Start the text with a 16px status glyph in the tone colour, plus a verb. Error text is `{danger}`; the others stay `{text_primary}`, so the tint carries the tone. Offer the fix ("Choose folder…", "Retry") as a quiet or secondary button in the same card.

**Notice bar**: a dismissible strip at the top of a panel, for announcements and updates.

```css
QWidget#noticeBar { background: {accent_tint}; border: 1px solid {accent_border_soft}; border-radius: {RADIUS_CARD}px; }
QWidget#noticeBar[tone="warning"] { background: {alert_tint}; border-color: {alert}; }
QWidget#noticeBar QLabel { background: transparent; border: none; font-size: {FONT_BODY}px; color: {text_primary}; }
```

- Margins 12/8/8/8, spacing 10. Close button: a 16px "x" icon button on the right.
- A "Read more" link is `{accent_text}` with weight `{WEIGHT_MEDIUM}` and no underline.

**Prompt notice**: a borderless tinted strip (`{alert_tint}`, `{RADIUS_CONTROL}`) just above an input. It has a `{FONT_BODY}` medium title and a `{FONT_HINT}` `{text_secondary}` detail line.

**Field hint**: a `{FONT_HINT}` label under a field, `{text_secondary}` normally, `{danger}` for errors, `{alert}` for warnings. Use it for validation next to the field instead of a modal box.

## Toasts

Transient, non-blocking confirmation, such as "Layer added" or "Copied", optionally with one undo-style link:

```css
QFrame#toast { background: {tooltip_bg}; border: 1px solid {tooltip_border}; border-radius: {RADIUS_CARD}px; }
QFrame#toast QLabel { color: {tooltip_text}; font-size: {FONT_BODY}px; background: transparent; }
QFrame#toast QLabel[kind="dot"] { color: {tooltip_muted}; }          /* " · " separator */
QFrame#toast QPushButton { background: transparent; border: none; padding: 0; color: {tooltip_text};
  font-size: {FONT_BODY}px; font-weight: {WEIGHT_MEDIUM}; }
QFrame#toast QPushButton:hover { text-decoration: underline; }
QFrame#toast QPushButton:disabled { color: {tooltip_muted}; text-decoration: none; }
```

- Margins 12/8. Place it centred at the bottom of the host panel, rising in from below. Fade in over `{MOTION_FADE_MS}` and out over `{MOTION_EXIT_MS}`.
- Visible for 3 s (6 s for a warning). Hovering pauses the timer.
- One toast at a time; a new one replaces the old.
- Never use a toast for an error that needs action. Use an inline message.

## Confirm dialog

For destructive or irreversible decisions only:

- `QDialog` on `{surface_page}`, 24px padding, 12px spacing, width about 400px.
- Title: `{FONT_HEADING}` `{WEIGHT_TITLE}` `{text_primary}`.
- Body: `{FONT_BASE}` `{text_secondary}`. State what will happen and to what, for example "Delete 3 layers from this project? The files on disk are not changed."
- Optional detail list: `{FONT_BASE}` `{text_primary}` items, a `{FONT_BODY}` `{text_tertiary}` note indented under each.
- Optional 1px `{border_default}` divider above the buttons.
- Buttons at the bottom right: a quiet or secondary Cancel, then the action as a danger or primary button labelled with the verb ("Delete", not "OK"). Cancel is the default for destructive actions.

## Cards, sheets, insets, settings groups

```css
QFrame#card  { background: {surface_raised}; border: 1px solid {border_default}; border-radius: {RADIUS_CARD}px; }
QFrame#sheet { background: {surface_raised}; border: 1px solid {border_strong}; border-radius: {RADIUS_SHEET}px; }
QFrame#inset { background: {surface_sunk};   border: 1px solid {border_default}; border-radius: {RADIUS_CONTROL}px; }
QFrame#card QLabel, QFrame#sheet QLabel, QFrame#inset QLabel { background: transparent; border: none; }
```

- **Card**: padding 12, inner spacing 8. Title `{FONT_BASE}` medium, body `{FONT_BODY}` `{text_secondary}`, actions at the bottom right.
- **Sheet**: a larger floating panel, such as a dialog body or an overlay.
- **Inset**: a recessed result list or preview inside a card.
- **Card heading row**: a 16px glyph, then a title, then right-aligned 24px icon actions (Open, Show on map, Remove).
- **KPI card**: a `{FONT_MICRO}`–`{FONT_HINT}` caption in `{text_secondary}` over a `{FONT_TITLE}` `{WEIGHT_TITLE}` figure. Use `{FONT_FIGURE}` for a single headline number.
- **Settings group**: `QFrame#settingsGroup` `{surface_raised}`, 1px `{border_default}`, `{RADIUS_CARD}`. It holds `QFrame#settingsRow` children, which are transparent and borderless with 12px padding, separated by 1px `{border_default}` dividers inset 12px from each side. A tinted group for a warning or danger zone uses `{alert_tint}`/`{danger_tint}` and a border in the tone colour.
- **QGroupBox as a card**: raised fill, 1px border, 12px radius, `margin-top` for the title, `::title { subcontrol-origin: margin; left: 12px; }`.

Do not nest cards. Inside a card use dividers, insets or plain spacing.

## Badges, tags, chips

| Kind | Shape | Colours |
|---|---|---|
| Status tag (PASS/WARN/FAIL, type) | radius `{RADIUS_CHIP}`, padding `1px 6px` or `4px 8px`, `{FONT_HINT}` medium | `TAGS_LIGHT/DARK[tone]` = (fill, ink): neutral, info, success, alert, danger, purple |
| File-type badge | 30×16, radius 4, `{FONT_MICRO}` bold caps (PDF, CSV, SHP) | `FILE_BADGES_LIGHT/DARK[kind]`: pdf, table, text, vector, raster, image, web, other |
| Count / plan badge | pill, radius `{RADIUS_CHIP}`, `{accent_tint}` fill, 1px `{accent_border_soft}`, `{FONT_HINT}` medium `{accent_text}` | "New", "Pro", "3" |
| Removable chip | 24px high, `{surface_field}` fill, `{RADIUS_CHIP}`, label + 12px "x" icon button | Selected filters, attachments |
| Avatar / initials | circle, `{accent_tint_on}` fill, `{accent_text}` text, size × 0.4 font | Account rows |

Tag fills in Qt 5 can't be `rgba()` on `QTableWidgetItem` backgrounds: blend the dark tag fill over `{surface_raised}` to get a solid colour. Status is never colour alone: keep the word (PASS, FAIL) or an icon.

## Progress

**Bar**: a thin determinate or indeterminate line under the item it describes.

```css
QProgressBar { background: rgba(128,128,128,0.18); border: none; border-radius: 2px; max-height: 4px; min-height: 4px; }
QProgressBar::chunk { background: {text_tertiary}; border-radius: 2px; }
QProgressBar[tone="accent"]::chunk { background: {accent}; }
```

Hide the text (`setTextVisible(False)`) and write the progress in an adjacent label ("12 of 40 layers"). A full-width bar with text for a long batch job may be 8px with `{surface_field}` track and `{accent}` chunk.

**Spinner**: painted, 14px default (16–20 for a panel). An arc of 270° with a round cap; pen width max(1.6, d/7); colour `{text_primary}` at 0.7 alpha. Advance 30° every 80 ms. Stop the timer on `hideEvent` and start it on `showEvent`.

**Status line**: a `{FONT_BODY}` medium `{text_secondary}` label with a spinner in front, and an elapsed time `{FONT_HINT}` `{text_tertiary}` on the right. While running, the primary action becomes Stop (danger role or a `running` property). Never show a fake percentage.

**Skeleton rows**: while loading lists, show 2–3 rounded bars in `{surface_field}`, not a spinner in the middle of an empty panel.

## Scroll bars

Thin, borderless, no arrows, transparent track:

```css
QScrollBar:vertical { background: transparent; width: 8px; margin: 0; border: none; }
QScrollBar:horizontal { background: transparent; height: 8px; margin: 0; border: none; }
QScrollBar::handle:vertical { background: {border_strong}; border-radius: 4px; min-height: 32px; }
QScrollBar::handle:horizontal { background: {border_strong}; border-radius: 4px; min-width: 32px; }
QScrollBar::handle:hover, QScrollBar::handle:pressed { background: {text_tertiary}; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; border: none; background: none; }
QScrollBar::up-arrow, QScrollBar::down-arrow, QScrollBar::left-arrow, QScrollBar::right-arrow { width: 0; height: 0; image: none; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QAbstractScrollArea::corner { background: transparent; border: none; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
```

Over images or neutral overlays, a theme-free variant uses `rgba(128,128,128,0.35)`, hover 0.6, a 10px bar with a `2px 3px` handle margin.

## Tabs

Left-aligned underline tabs over a content card. **The pane is the only frame**: what sits inside it has no border, radius or background of its own, otherwise its square edges clash with the pane's rounded corners and the borders double up.

```css
QTabWidget::tab-bar { left: 0; }
QTabBar { qproperty-drawBase: 0; }
QTabBar::tab { background: transparent; color: {text_secondary}; padding: 6px 10px; margin-right: 4px;
  border: none; border-bottom: 2px solid transparent; }
QTabBar::tab:hover { color: {text_primary}; border-bottom-color: {border_strong}; }
QTabBar::tab:selected { color: {text_primary}; border-bottom-color: {accent}; }
QTabBar::tab:disabled { color: {text_tertiary}; }
QTabWidget::pane { background: {surface_raised}; border: 1px solid {border_default};
  border-radius: {RADIUS_CARD}px; margin-top: 6px; padding: 4px; }
QTabWidget QStackedWidget > QWidget { background: transparent; }
QTabWidget QListWidget, QTabWidget QListView, QTabWidget QTreeView, QTabWidget QTableWidget,
QTabWidget QTableView, QTabWidget QTextBrowser { background: transparent; border: none; border-radius: 0; }
```

- Tabs size to their content. No `min-width`: it centres the label and pushes the icon away from it.
- No `font-weight` or `font-size` in `QTabBar::tab`: Qt sizes the tab with one font and paints with another, and clips the label.
- An optional 16px icon per tab in `{text_secondary}` sits right before the label.
- Leave a section gap (8–16px) above a tab widget: it starts a new section.
- For 2–4 views of the same data, prefer the segmented control.

## Tables and read-only text

Tables use alternating rows, not a grid, and a quiet header:

```css
QTableWidget, QTableView { background: {surface_raised}; border: 1px solid {border_default}; border-radius: {RADIUS_CONTROL}px;
  font-size: {FONT_BODY}px; color: {text_primary}; outline: none; alternate-background-color: {surface_sunk};
  selection-background-color: {accent_tint_on}; selection-color: {text_primary}; }
QHeaderView { background: transparent; border: none; }
QHeaderView::section { background: transparent; color: {text_secondary}; border: none;
  border-bottom: 1px solid {border_strong}; padding: 4px 8px; font-size: {FONT_HINT}px; font-weight: {WEIGHT_MEDIUM}; }
QTableCornerButton::section { background: transparent; border: none; border-bottom: 1px solid {border_strong}; }
```

In code (`ui_kit.prepare()` does this):
- `setShowGrid(False)` and `setAlternatingRowColors(True)`;
- row height 28 (`verticalHeader().setDefaultSectionSize`);
- headers left-aligned, matching the cells;
- `setHighlightSections(False)`.

**No `QTableView::item` rules.** Any `::item` rule, even just a border or a `:selected` state, makes Qt ignore the cell colours set in code (`setBackground`, `BackgroundRole`). That silently removes status or class colour coding. Use the table-level `selection-*` and `alternate-background-color` properties instead. If thin row lines are a must, draw them in a `QStyledItemDelegate`.

Design rules:
- Hide the vertical header unless row numbers mean something.
- Stretch the last column.
- Right-align numbers and their header.
- Show status as a tag (`ui_kit.tag()` in a cell widget, vertically centred), not as coloured text.
- A filled header (`{surface_sunk}`) is only for a table that stands alone outside a card; inside a rounded container its square corners clash.
- `QTextBrowser` for help pages: transparent, borderless, `{FONT_BASE}`, line height about 155%, 12px paragraph gap. Links in `{accent_text}`. Swap the HTML's colours for the dark theme from the same tokens.
- Code and log blocks: see the multi-line field.

## Shadows and elevation

QSS has no box-shadow. Elevation comes mainly from the border and surface steps:

- page < raised
- border_default for cards
- border_strong for floating items

Only floating items (popovers, toasts, sheets) get a shadow. Paint a blurred rounded rect behind the frame from these levels (blur, y-offset, alpha light / dark):

| Level | Blur | Y | Alpha light | Alpha dark |
|---|---:|---:|---:|---:|
| card | 6 | 2 | 0.06 | 0.20 |
| raised | 10 | 2 | 0.08 | 0.22 |
| overlay | 28 | 8 | 0.10 | 0.34 |
| lift | 24 | 3 | 0.10 | 0.40 |

Render the blur once per size into a cached pixmap: `QGraphicsBlurEffect` on a `QGraphicsScene`, with device pixel ratio applied. Do not use `QGraphicsDropShadowEffect` on large widgets; it repaints slowly. If painting is not worth it, skip the shadow and rely on the `{border_strong}` edge.
