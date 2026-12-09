"""A short rolling band drawn over the viewer's Qt surface."""

import random
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from echoview.presentation import CRT_OVERLAY_LIMITS, bounded_int


class CRTRollingLine(QWidget):
    FRAME_MS = 40
    SWEEP_SECONDS = 1.4

    def __init__(self, parent, bounds):
        super().__init__(parent)
        self.bounds = bounds
        self.started_at = None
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
        if intensity != self.intensity:
            self.intensity = intensity
            self.update()
        self.interval_seconds = interval
        if not settings.get("crt_rolling_line", False):
            self.stop()
        elif not self.timer.isActive() or (interval_changed and self.started_at is None):
            self._wait()

    def stop(self):
        self.timer.stop()
        self.started_at = None
        self.hide()

    def _wait(self):
        self.started_at = None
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

        height = min(rect.height(), max(4, min(12, rect.height() // 90)))
        y = rect.y() + round((1 - progress) * (rect.height() - height))
        self.setGeometry(rect.x(), y, rect.width(), height)
        self.show()
        self.timer.start(self.FRAME_MS)

    def paintEvent(self, event):
        painter = QPainter(self)
        strength = self.intensity / 100
        painter.fillRect(self.rect(), QColor(0, 0, 0, round(165 * strength)))
        painter.fillRect(0, 0, self.width(), 1, QColor(255, 255, 255, round(255 * strength)))
        painter.fillRect(0, 1, self.width(), 1, QColor(255, 255, 255, round(135 * strength)))
        painter.end()
