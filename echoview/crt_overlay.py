"""A short rolling band drawn over the viewer's Qt surface."""

import random
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget


class CRTRollingLine(QWidget):
    FRAME_MS = 40
    SWEEP_SECONDS = 1.4

    def __init__(self, parent, bounds):
        super().__init__(parent)
        self.bounds = bounds
        self.started_at = None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._step)

    def set_enabled(self, enabled):
        if enabled:
            if not self.timer.isActive():
                self._wait()
        else:
            self.stop()

    def stop(self):
        self.timer.stop()
        self.started_at = None
        self.hide()

    def _wait(self):
        self.started_at = None
        self.hide()
        self.timer.start(random.randint(15_000, 35_000))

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
        painter.fillRect(self.rect(), QColor(0, 0, 0, 42))
        painter.fillRect(0, 0, self.width(), 1, QColor(255, 255, 255, 68))
        painter.fillRect(0, 1, self.width(), 1, QColor(255, 255, 255, 24))
        painter.end()
