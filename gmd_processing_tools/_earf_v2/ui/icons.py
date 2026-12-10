# -*- coding: utf-8 -*-
"""Lucide outline icons for the EARF Post-Processing (v2) windows, drawn in the theme's colours.

Icon shapes from Lucide (https://lucide.dev), ISC License:
    Copyright (c) for portions of Lucide are held by Cole Bemis 2013-2022 as part of Feather (MIT).
    All other copyright (c) for Lucide are held by Lucide Contributors 2022.
    Permission to use, copy, modify, and/or distribute this software for any purpose with or without fee
    is hereby granted, provided that the above copyright notice and this permission notice appear in all copies.

A button opts in with the property "lucide" (an icon name); set_icons() then gives it the icon in the colour
of its role: white on primary, danger on danger, secondary ink on the rest, tertiary ink when disabled.
"""

SHAPES = {
    "book-open": "<path d=\"M12 7v14\"/> <path d=\"M3 18a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h5a4 4 0 0 1 4 4 4 4 0 0 1 4-4h5a1 1 0 0 1 1 1v13a1 1 0 0 1-1 1h-6a3 3 0 0 0-3 3 3 3 0 0 0-3-3z\"/>",
    "chevron-down": "<path d=\"m6 9 6 6 6-6\"/>",
    "chevron-right": "<path d=\"m9 18 6-6-6-6\"/>",
    "circle-stop": "<circle cx=\"12\" cy=\"12\" r=\"10\"/> <rect x=\"9\" y=\"9\" width=\"6\" height=\"6\" rx=\"1\"/>",
    "clipboard-list": "<rect width=\"8\" height=\"4\" x=\"8\" y=\"2\" rx=\"1\" ry=\"1\"/> <path d=\"M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2\"/> <path d=\"M12 11h4\"/> <path d=\"M12 16h4\"/> <path d=\"M8 11h.01\"/> <path d=\"M8 16h.01\"/>",
    "combine": "<path d=\"M10 18H5a3 3 0 0 1-3-3v-1\"/> <path d=\"M14 2a2 2 0 0 1 2 2v4a2 2 0 0 1-2 2\"/> <path d=\"M20 2a2 2 0 0 1 2 2v4a2 2 0 0 1-2 2\"/> <path d=\"m7 21 3-3-3-3\"/> <rect x=\"14\" y=\"14\" width=\"8\" height=\"8\" rx=\"2\"/> <rect x=\"2\" y=\"2\" width=\"8\" height=\"8\" rx=\"2\"/>",
    "eraser": "<path d=\"m7 21-4.3-4.3c-1-1-1-2.5 0-3.4l9.6-9.6c1-1 2.5-1 3.4 0l5.6 5.6c1 1 1 2.5 0 3.4L13 21\"/> <path d=\"M22 21H7\"/> <path d=\"m5 11 9 9\"/>",
    "file-down": "<path d=\"M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z\"/> <path d=\"M14 2v4a2 2 0 0 0 2 2h4\"/> <path d=\"M12 18v-6\"/> <path d=\"m9 15 3 3 3-3\"/>",
    "file-plus": "<path d=\"M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z\"/> <path d=\"M14 2v4a2 2 0 0 0 2 2h4\"/> <path d=\"M9 15h6\"/> <path d=\"M12 18v-6\"/>",
    "files": "<path d=\"M20 7h-3a2 2 0 0 1-2-2V2\"/> <path d=\"M9 18a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h7l4 4v10a2 2 0 0 1-2 2Z\"/> <path d=\"M3 7.6v12.8A1.6 1.6 0 0 0 4.6 22h9.8\"/>",
    "folder-open": "<path d=\"m6 14 1.5-2.9A2 2 0 0 1 9.24 10H20a2 2 0 0 1 1.94 2.5l-1.54 6a2 2 0 0 1-1.95 1.5H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H18a2 2 0 0 1 2 2v2\"/>",
    "folder-search": "<path d=\"M10.7 20H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h3.9a2 2 0 0 1 1.69.9l.81 1.2a2 2 0 0 0 1.67.9H20a2 2 0 0 1 2 2v4.1\"/> <path d=\"m21 21-1.9-1.9\"/> <circle cx=\"17\" cy=\"17\" r=\"3\"/>",
    "git-compare": "<circle cx=\"18\" cy=\"18\" r=\"3\"/> <circle cx=\"6\" cy=\"6\" r=\"3\"/> <path d=\"M13 6h3a2 2 0 0 1 2 2v7\"/> <path d=\"M11 18H8a2 2 0 0 1-2-2V9\"/>",
    "layers": "<path d=\"m12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83Z\"/> <path d=\"m22 17.65-9.17 4.16a2 2 0 0 1-1.66 0L2 17.65\"/> <path d=\"m22 12.65-9.17 4.16a2 2 0 0 1-1.66 0L2 12.65\"/>",
    "list-checks": "<path d=\"m3 17 2 2 4-4\"/> <path d=\"m3 7 2 2 4-4\"/> <path d=\"M13 6h8\"/> <path d=\"M13 12h8\"/> <path d=\"M13 18h8\"/>",
    "list-tree": "<path d=\"M21 12h-8\"/> <path d=\"M21 6H8\"/> <path d=\"M21 18h-8\"/> <path d=\"M3 6v4c0 1.1.9 2 2 2h3\"/> <path d=\"M3 10v6c0 1.1.9 2 2 2h3\"/>",
    "map": "<path d=\"M14.106 5.553a2 2 0 0 0 1.788 0l3.659-1.83A1 1 0 0 1 21 4.619v12.764a1 1 0 0 1-.553.894l-4.553 2.277a2 2 0 0 1-1.788 0l-4.212-2.106a2 2 0 0 0-1.788 0l-3.659 1.83A1 1 0 0 1 3 19.381V6.618a1 1 0 0 1 .553-.894l4.553-2.277a2 2 0 0 1 1.788 0z\"/> <path d=\"M15 5.764v15\"/> <path d=\"M9 3.236v15\"/>",
    "merge": "<path d=\"m8 6 4-4 4 4\"/> <path d=\"M12 2v10.3a4 4 0 0 1-1.172 2.872L4 22\"/> <path d=\"m20 22-5-5\"/>",
    "package": "<path d=\"M11 21.73a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73z\"/> <path d=\"M12 22V12\"/> <polyline points=\"3.29 7 12 12 20.71 7\"/> <path d=\"m7.5 4.27 9 5.15\"/>",
    "refresh-cw": "<path d=\"M3 12a9 9 0 0 1 9-9 9.75 9.75 0 0 1 6.74 2.74L21 8\"/> <path d=\"M21 3v5h-5\"/> <path d=\"M21 12a9 9 0 0 1-9 9 9.75 9.75 0 0 1-6.74-2.74L3 16\"/> <path d=\"M8 16H3v5\"/>",
    "search": "<circle cx=\"11\" cy=\"11\" r=\"8\"/> <path d=\"m21 21-4.3-4.3\"/>",
    "sheet": "<rect width=\"18\" height=\"18\" x=\"3\" y=\"3\" rx=\"2\" ry=\"2\"/> <line x1=\"3\" x2=\"21\" y1=\"9\" y2=\"9\"/> <line x1=\"3\" x2=\"21\" y1=\"15\" y2=\"15\"/> <line x1=\"9\" x2=\"9\" y1=\"9\" y2=\"21\"/> <line x1=\"15\" x2=\"15\" y1=\"9\" y2=\"21\"/>",
    "shield": "<path d=\"M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z\"/>",
    "shield-check": "<path d=\"M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z\"/> <path d=\"m9 12 2 2 4-4\"/>",
    "trending-up": "<polyline points=\"22 7 13.5 15.5 8.5 10.5 2 17\"/> <polyline points=\"16 7 22 7 22 13\"/>",
    "workflow": "<rect width=\"8\" height=\"8\" x=\"3\" y=\"3\" rx=\"2\"/> <path d=\"M7 11v4a2 2 0 0 0 2 2h4\"/> <rect width=\"8\" height=\"8\" x=\"13\" y=\"13\" rx=\"2\"/>",
    "wrench": "<path d=\"M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z\"/>",
    "x": "<path d=\"M18 6 6 18\"/> <path d=\"m6 6 12 12\"/>",
}
MIRRORED = {"chevron-left": "chevron-right"}  # drawn as the mirror image of another shape


def svg(name, colour, size):
    """The icon as SVG text: 24 x 24 view box, stroke thicker at small sizes so it stays legible."""
    body = SHAPES[MIRRORED.get(name, name)]
    if name in MIRRORED:
        body = f'<g transform="translate(24,0) scale(-1,1)">{body}</g>'
    stroke = 2.4 if size <= 13 else 2.2 if size <= 16 else 2.0
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{colour}" '
            f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')


def pixmap(name, colour, size, ratio=2.0):
    from qgis.PyQt.QtCore import QByteArray, QRectF, Qt
    from qgis.PyQt.QtGui import QPainter, QPixmap
    from qgis.PyQt.QtSvg import QSvgRenderer

    px = QPixmap(int(size * ratio), int(size * ratio))
    px.fill(Qt.transparent)
    painter = QPainter(px)
    painter.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(svg(name, colour, size).encode("utf-8"))).render(painter, QRectF(0, 0, px.width(), px.height()))
    painter.end()
    px.setDevicePixelRatio(ratio)
    return px


def icon_file(name, colour, size=12):
    """The icon saved as a PNG, for stylesheet rules that need a file (QComboBox::down-arrow).

    Returns the path with forward slashes, ready for url(...). Files are reused per name, colour and size.
    """
    import os
    import tempfile

    folder = os.path.join(tempfile.gettempdir(), "gmd_earf_v2_icons")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{name}_{colour.lstrip('#')}_{size}.png")
    if not os.path.exists(path):
        pixmap(name, colour, size).save(path, "PNG")
    return path.replace("\\", "/")


def icon(name, colour, disabled_colour, size=16):
    from qgis.PyQt.QtGui import QIcon

    ic = QIcon()
    ic.addPixmap(pixmap(name, colour, size), QIcon.Normal)
    ic.addPixmap(pixmap(name, disabled_colour, size), QIcon.Disabled)
    return ic


def set_icons(root, t, size=16):
    """Give every button under root that has a "lucide" property its icon in the theme t."""
    from qgis.PyQt.QtCore import QSize
    from qgis.PyQt.QtWidgets import QAbstractButton

    for b in [root] + root.findChildren(QAbstractButton):
        name = b.property("lucide") if isinstance(b, QAbstractButton) else None
        if not name:
            continue
        role = b.property("role")
        colour = t["on_accent"] if role == "primary" else t["danger"] if role == "danger" else t["text2"]
        disabled = t["on_accent_disabled"] if role == "primary" else t["text3"]
        b.setIcon(icon(name, colour, disabled, size))
        b.setIconSize(QSize(size, size))
