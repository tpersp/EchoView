"""CRT line and picture distortion drawn in a narrow strip."""

from math import sin, tau
import random
import time

from PySide6.QtCore import Qt, QPoint, QRect, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from echoview.presentation import CRT_OVERLAY_LIMITS, bounded_int

DISTORTION_OFFSETS = tuple(sin(tau * index / 20) for index in range(21))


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
        self.band_rect = QRect()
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
        layers = self.picture_layers() if self.distort_picture else ()
        if not (self.draw_line or layers):
            self._wait()
            return
        if layers and not self.layers:
            self.clock_label.raise_()
        self.layers = layers
        self.line_height = min(rect.height(), max(4, min(12, rect.height() // 90)))
        height = min(rect.height(), max(24, min(112, rect.height() // 9))) if layers else self.line_height
        travel = rect.height() + height
        duration = self.SWEEP_SECONDS * travel / rect.height()
        progress = (now - self.started_at) / duration
        if progress >= 1:
            self._wait()
            return

        # Ease in and out while moving the whole band through the picture.
        eased = progress * progress * (3 - 2 * progress)
        y = rect.y() + rect.height() - round(eased * travel)
        self.band_rect = QRect(rect.x(), y, rect.width(), height)
        visible = self.band_rect.intersected(rect)
        if visible.isEmpty():
            self.hide()
        else:
            self.setGeometry(visible)
            self.show()
            self.update()
        self.timer.start(self.FRAME_MS)

    def paintEvent(self, event):
        painter = QPainter(self)
        # Keep the distortion and line positioned in the full band even
        # while the widget only covers the part still inside the picture.
        painter.translate(self.band_rect.topLeft() - self.pos())
        strength = self.intensity / 100
        if self.layers:
            self._paint_distortion(painter, strength)
        if self.draw_line:
            y = (self.band_rect.height() - self.line_height) // 2
            painter.fillRect(0, y, self.width(), self.line_height, QColor(0, 0, 0, round(165 * strength)))
            painter.fillRect(0, y, self.width(), 1, QColor(255, 255, 255, round(255 * strength)))
            painter.fillRect(0, y + 1, self.width(), 1, QColor(255, 255, 255, round(135 * strength)))
        painter.end()

    def _paint_distortion(self, painter, strength):
        height = self.band_rect.height()
        painter.fillRect(0, 0, self.width(), height, Qt.black)
        origin = self.band_rect.topLeft()
        for position, pixmap in self.layers:
            painter.drawPixmap(position - origin, pixmap)

        # Bend in opposite directions around the center and return to the
        # original picture at either end. Keep the edges filled with the
        # original picture where a horizontal shift would expose a gap.
        displacement = max(1, round(self.width() * .04 * strength))
        slice_count = len(DISTORTION_OFFSETS)
        for index, offset in enumerate(DISTORTION_OFFSETS):
            shift = round(displacement * offset)
            if not shift:
                continue
            start = index * height // slice_count
            end = (index + 1) * height // slice_count
            x = max(0, shift)
            width = self.width() - abs(shift)
            painter.setClipRect(x, start, width, end - start)
            painter.fillRect(x, start, width, end - start, Qt.black)
            for position, pixmap in self.layers:
                painter.drawPixmap(position - origin + QPoint(shift, 0), pixmap)
        painter.setClipping(False)
