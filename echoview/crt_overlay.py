"""CRT line and picture distortion drawn in a narrow strip."""

import random
import time

from PySide6.QtCore import Qt, QPoint, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from echoview.presentation import CRT_OVERLAY_LIMITS, bounded_int


class CRTOverlay(QWidget):
    FRAME_MS = 40
    SWEEP_SECONDS = 1.4

    def __init__(self, parent, bounds, picture_layers, clock_label):
        super().__init__(parent)
        self.bounds = bounds
        self.picture_layers = picture_layers
        self.clock_label = clock_label
        self.layers = ()
        self.started_at = None
        self.draw_line = False
        self.distort_picture = False
        self.line_height = 0
        self.interval_seconds = CRT_OVERLAY_LIMITS["crt_interval_seconds"][0]
        self.intensity = CRT_OVERLAY_LIMITS["crt_intensity"][0]
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._step)

    def apply_settings(self, settings):
        intensity = bounded_int(settings.get("crt_intensity"), *CRT_OVERLAY_LIMITS["crt_intensity"])
        interval = bounded_int(settings.get("crt_interval_seconds"), *CRT_OVERLAY_LIMITS["crt_interval_seconds"])
        interval_changed = interval != self.interval_seconds
        self.intensity = intensity
        self.interval_seconds = interval
        self.draw_line = bool(settings.get("crt_rolling_line", False))
        self.distort_picture = bool(settings.get("crt_distortion", False))
        if not (self.draw_line or self.distort_picture):
            self.stop()
        elif not self.timer.isActive() or (interval_changed and self.started_at is None):
            self._wait()
        elif self.started_at is not None:
            self._step()

    def stop(self):
        self.timer.stop()
        self.started_at = None
        self.layers = ()
        self.hide()

    def _wait(self):
        self.started_at = None
        self.layers = ()
        self.hide()
        mean_ms = self.interval_seconds * 1000
        spread_ms = self.interval_seconds * 400
        self.timer.start(random.randint(mean_ms - spread_ms, mean_ms + spread_ms))

    def _step(self):
        rect = self.bounds()
        if rect is None or rect.isEmpty():
            self._wait()
            return

        now = time.monotonic()
        if self.started_at is None:
            self.started_at = now
            self.raise_()
        progress = (now - self.started_at) / self.SWEEP_SECONDS
        if progress >= 1:
            self._wait()
            return

        layers = self.picture_layers() if self.distort_picture else ()
        if not (self.draw_line or layers):
            self._wait()
            return
        if layers and not self.layers:
            self.clock_label.raise_()
        self.layers = layers
        self.line_height = min(rect.height(), max(4, min(12, rect.height() // 90)))
        height = min(rect.height(), max(16, min(48, rect.height() // 22))) if layers else self.line_height
        y = rect.y() + round((1 - progress) * (rect.height() - height))
        self.setGeometry(rect.x(), y, rect.width(), height)
        self.show()
        self.update()
        self.timer.start(self.FRAME_MS)

    def paintEvent(self, event):
        painter = QPainter(self)
        strength = self.intensity / 100
        if self.layers:
            self._paint_distortion(painter, strength)
        if self.draw_line:
            y = (self.height() - self.line_height) // 2
            painter.fillRect(0, y, self.width(), self.line_height, QColor(0, 0, 0, round(165 * strength)))
            painter.fillRect(0, y, self.width(), 1, QColor(255, 255, 255, round(255 * strength)))
            painter.fillRect(0, y + 1, self.width(), 1, QColor(255, 255, 255, round(135 * strength)))
        painter.end()

    def _paint_distortion(self, painter, strength):
        painter.fillRect(self.rect(), Qt.black)
        displacement = max(1, round(self.width() * .025 * strength))
        # Alternate horizontal offsets across a few scanline groups. The clip
        # keeps each draw confined to its group, even for full-size pixmaps.
        offsets = (.25, -.55, 1, -.8, .35, -.15)
        origin = self.pos()
        for index, offset in enumerate(offsets):
            start = index * self.height() // len(offsets)
            end = (index + 1) * self.height() // len(offsets)
            painter.setClipRect(0, start, self.width(), end - start)
            shift = QPoint(round(displacement * offset), 0)
            for position, pixmap in self.layers:
                painter.drawPixmap(position - origin + shift, pixmap)
        painter.setClipping(False)
