# -*- coding: utf-8 -*-
"""Painted widgets of the EARF Post-Processing (v2) windows."""

from qgis.PyQt.QtCore import QRectF, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QPainter, QPen
from qgis.PyQt.QtWidgets import QWidget

from .style import TOKENS, is_dark


class Spinner(QWidget):
    """Busy indicator: a 270 degree arc turning 30 degrees every 80 ms, only while running and visible."""

    def __init__(self, diameter=14, parent=None):
        super().__init__(parent)
        self._angle, self._d, self._running = 0, diameter, False
        self.setFixedSize(diameter, diameter)
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._advance)

    def start(self):
        self._running = True
        if self.isVisible():
            self._timer.start()
        self.update()

    def stop(self):
        self._running = False
        self._timer.stop()
        self.update()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if self._running:
            self._timer.start()

    def hideEvent(self, event):  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _advance(self):
        self._angle = (self._angle + 30) % 360
        self.update()

    def paintEvent(self, _event):  # noqa: N802
        if not self._running:  # keeps its place in the layout, draws nothing when idle
            return
        colour = QColor(TOKENS[is_dark(self)]["text"])
        colour.setAlphaF(0.7)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        side = self._d - 4.0
        pen = QPen(colour)
        pen.setWidthF(max(1.6, self._d / 7.0))
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side),
                  int(-self._angle * 16), 270 * 16)
        p.end()
