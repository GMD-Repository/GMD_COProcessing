# Layouts and screens

These are how the components in [components.md](components.md) combine into a plugin's screens. Sizes are logical px before font scaling.

## Dock panel

- Minimum width 320. Outer margin 12 (16 for an empty state). Content spacing 8–12.
- Background `{surface_page}`.
- Order from top to bottom:
  1. Header (optional when the dock title bar already names the tool).
  2. Scrolling content.
  3. Action footer pinned at the bottom: one primary action, secondary actions to its left.
- At 320px, everything must still fit:
  - Labels wrap before they are cut.
  - Buttons in a row move to a second row or turn into icon buttons with tooltips.
  - No horizontal scroll except inside tables.

## Tool dialog (desktop form)

- Window background `{surface_page}`. Margins 12–16.
- Header row:
  - a 36px tool mark (the plugin's own icon);
  - the title (`{FONT_HEADING}` `{WEIGHT_TITLE}`) and a byline (`{FONT_HINT}` `{text_secondary}`);
  - a 1px `{border_default}` divider below.
- Two-column forms: a left column of steps (inputs) at about 360–420px in a transparent scroll area, and a right column for results, preview or a log.
- Group inputs per step in cards or group-box cards with a short title ("1. Inputs", "2. Options").
- The run area sits at the bottom of the left column:
  - the primary action (Run, Export);
  - Stop in the danger role, enabled only while running;
  - a progress bar;
  - a one-line status.
- Results area: KPI cards in a row, then tables or a log. The summary line uses `{FONT_BASE}` medium.
- Close or Cancel at the bottom right, as a secondary button.
- Tabs only for truly separate views (Run / Help). See the tabs recipe.

## Header

- 36px high, `{surface_page}` background, 1px bottom `{border_default}`.
- Left side:
  - the plugin's mark (24px, 8px gap);
  - the title (`{FONT_BODY}` 600 `{text_primary}`);
  - an optional byline (`{FONT_MICRO}` `{text_tertiary}`).
- Right side: 28px icon buttons (settings, help, more ▾ opening a `QMenu`). Spacing 4.
- A promoted action in the header is a 28px primary or CTA pill with `{FONT_BODY}`. In a narrow dock it shrinks to `{FONT_HINT}` and `0 8px` padding (a `compact` property).
- Don't repeat window controls the dock already has (close, float).

## Settings window

A split layout:

| Part | Spec |
|---|---|
| Window | `QDialog`, about 860×600, resizable, min 640×480 |
| Sidebar | fixed width 228; `{surface_page}`; 1px right `{border_default}`; padding 12; spacing 12 |
| Sidebar top | Optional account or plugin block: avatar or mark, name `{FONT_BASE}` medium, detail `{FONT_HINT}` `{text_secondary}` |
| Navigation | `QListWidget#nav` (list row recipe), item height 32, 16px icon + label, `{FONT_BASE}` |
| Sidebar bottom | Version and link buttons (`{FONT_HINT}`, link role) |
| Content | `QStackedWidget` on `{surface_sunk}`; each page is a transparent `QScrollArea` |
| Page body | margins 28 left/right, 24 bottom; spacing 12 |
| Page title | `{FONT_TITLE}` `{WEIGHT_TITLE}` `{text_primary}`, letter-spacing −0.3px; optional subtitle `{FONT_BASE}` `{text_secondary}` |
| Section heading | `{FONT_BASE}` medium `{text_primary}`, 12px above the group, left indent 4 |
| Group | settings-group card (components.md) |
| Row | padding 12; left: name `{FONT_BASE}` + description `{FONT_HINT}` `{text_secondary}` (wraps); right: the control, vertically centred |
| Row controls | switch for on/off; combo (min-width 160) for choices; line edit for text and paths (with a browse icon button); segmented for 2–4 options; secondary button for actions ("Clear cache…") |
| Danger zone | last group on the page, tinted `{danger_tint}`, a danger button |

Behaviour:

- Changes apply at once (switches and combos), so there is no OK/Apply.
- A setting that needs a restart says so in the row description.
- Text fields save on edit-finished.
- Settings are stored with `QgsSettings` under the plugin's own key.
- Keyboard: Up/Down move through the nav; Tab goes from the nav into the page.
- Remember the last page opened.

Large figures on a usage or statistics page use `{FONT_FIGURE}` `{WEIGHT_TITLE}`, letter-spacing −0.5px, with a `{FONT_BASE}` `{text_secondary}` caption under them.

## Menus and overflow

- Put rare commands in an overflow `QMenu` from a 28px "more" icon button. Order: everyday actions, separator, settings and help, separator, destructive.
- A context menu on rows has the same row actions as the hover icons, so keyboard and mouse users get the same commands.
- Use a popover (components.md) when an option needs a description or the list needs a search box.

## Empty state

- Vertically centred in the panel: stretch 3 above, about 2 below.
- Content, top to bottom:
  - a 40px plugin mark or a 32px icon in `{text_tertiary}`;
  - a 16px gap;
  - the title (`{FONT_TITLE}` medium `{text_primary}`), one line, saying what this place is for;
  - one hint line (`{FONT_HINT}` `{text_secondary}`);
  - the actions.
- Starting points: up to 3 suggestion buttons, each a sheet-radius (16) quiet button with `8px 12px` padding, `{FONT_BODY}`, left-aligned. A row of small `{RADIUS_CHIP}` chip buttons (`4px 8px`, `{FONT_HINT}`) for examples.
- Show one primary action at most ("Load layers").

## GIS content cards

- **Layer or file card**: a card or inset row (28–36px) with:
  - the type badge or native QGIS geometry icon;
  - the name (`{FONT_BODY}` medium, elided in the middle);
  - a detail line (`{FONT_HINT}` `{text_secondary}`: feature count, CRS, path);
  - 24px hover actions on the right: zoom to, show on map, open, remove.
- **Layer tick list**: a `QListWidget` with check boxes, and a header row with Select all / Clear (quiet buttons) and a count. Non-polygon or unusable layers are disabled with a tooltip that says why, not hidden.
- **Result summary**: a row of KPI cards (passed, warnings, failed, files), then the issues table with status tags.
- Map actions change the project only on an explicit click. Destructive project changes (remove layers, overwrite files) need a confirm dialog.

## Update, gate and about cards

- Raised card, radius `{RADIUS_CARD}` + 4, a badge at the top (count/plan badge style).
- Title `{FONT_HEADING}` `{WEIGHT_TITLE}`, body `{FONT_BODY}` `{text_secondary}`, a note `{FONT_BODY}` `{text_primary}`, a hint `{FONT_HINT}` `{text_tertiary}`.
- Actions: a CTA button, and a quiet "Later" button.
- About dialog: the mark, name, version and author on `{surface_page}`, a short paragraph, and link buttons. Licence and credits go in a `QTextBrowser`.
