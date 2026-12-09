"""CRT overlays for the viewer's Qt surface."""

from math import ceil, sin, tau
import random
import time

from PySide6.QtCore import Qt, QPoint, QRect, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from echoview.presentation import CRT_OVERLAY_LIMITS

DISTORTION_OFFSETS = tuple(sin(tau * index / 20) for index in range(21))


class CRTOverlay(QWidget):
    FRAME_MS = 40
    SWEEP_SECONDS = 1.4
    SCANLINE_SECONDS = 1.4

    def __init__(self, parent, bounds, picture_layers, clock_label, scanlines_changed):
        super().__init__(parent)
        self.bounds = bounds
        self.picture_layers = picture_layers
        self.clock_label = clock_label
        self.scanlines_changed = scanlines_changed
        self.layers = ()
        self.started_at = None
        self.draw_line = False
        self.distort_picture = False
        self.effects = ()
        self.active_effect = None
        self.pulse_position = .5
        self.twitch_offset = 0
        self.streaks = ()
        self.line_height = 0
        self.band_rect = QRect()
        self.interval_seconds = CRT_OVERLAY_LIMITS["crt_interval_seconds"][0]
        self.intensity = CRT_OVERLAY_LIMITS["crt_intensity"][0]
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._step)

    def apply_settings(self, timer, intensity):
        interval = timer["interval_seconds"]
        selected = timer["effects"]
        interval_changed = interval != self.interval_seconds
        self.intensity = intensity
        self.interval_seconds = interval
        self.draw_line = "crt_rolling_line" in selected
        self.distort_picture = "crt_distortion" in selected
        self.effects = tuple(effect for effect, enabled in (
            ("rolling", self.draw_line or self.distort_picture),
            ("twitch", "crt_sync_twitch" in selected),
            ("dropout", "crt_signal_dropout" in selected),
            ("scanlines", "crt_scanlines" in selected),
        ) if enabled)
        if not self.effects:
            self.stop()
        elif not self.timer.isActive() or (interval_changed and self.started_at is None):
            self._wait()
        elif self.started_at is not None:
            self._step()

    def stop(self):
        self.timer.stop()
        had_scanlines = self.active_effect == "scanlines"
        self.started_at = None
        self.active_effect = None
        self.layers = ()
        self.hide()
        if had_scanlines:
            self.scanlines_changed()

    def _wait(self):
        self.stop()
        mean_ms = self.interval_seconds * 1000
        spread_ms = self.interval_seconds * 400
        self.timer.start(random.randint(mean_ms - spread_ms, mean_ms + spread_ms))

    def _step(self):
        rect = self.bounds()
        if rect is None or rect.isEmpty():
            self._wait()
            return

        needs_picture = (self.active_effect == "twitch"
                         or (self.active_effect == "rolling" and self.distort_picture)
                         or (self.active_effect is None and (self.distort_picture or "twitch" in self.effects)))
        picture = self.picture_layers() if needs_picture else ()
        available = tuple(effect for effect in self.effects
                          if effect in ("dropout", "scanlines") or picture
                          or (effect == "rolling" and self.draw_line))
        if not available or (self.active_effect is not None and self.active_effect not in available):
            self._wait()
            return

        now = time.monotonic()
        if self.active_effect is None:
            self._begin_effect(random.choice(available), now)
        effect = self.active_effect
        elapsed = now - self.started_at
        if effect == "scanlines":
            remaining = self.SCANLINE_SECONDS - elapsed
            if remaining <= 0:
                self._wait()
            else:
                self.timer.start(ceil(remaining * 1000))
            return

        layers = picture if effect == "twitch" or (effect == "rolling" and self.distort_picture) else ()
        if layers and not self.layers:
            self.clock_label.raise_()
        self.layers = layers

        if effect == "rolling":
            band = self._rolling_band(rect, elapsed)
        else:
            band = self._pulse_band(rect, elapsed)
        if band is None:
            self._wait()
            return

        self.band_rect = band
        visible = band.intersected(rect)
        if visible.isEmpty():
            self.hide()
        else:
            self.setGeometry(visible)
            self.show()
            self.update()
        next_frame = 130 if effect == "dropout" else self.FRAME_MS
        self.timer.start(next_frame)

    def _begin_effect(self, effect, now):
        self.active_effect = effect
        self.started_at = now
        if effect == "scanlines":
            self.scanlines_changed()
            return
        self.raise_()
        if effect == "rolling":
            return
        self.clock_label.raise_()
        self.pulse_position = random.uniform(.17, .83)
        if effect == "twitch":
            self.twitch_direction = random.choice((-1, 1))
        else:
            self.streaks = []
            for index in range(4):
                length = random.uniform(.06, .25)
                self.streaks.append((random.uniform(0, 1 - length), index / 4, length))

    def _rolling_band(self, rect, elapsed):
        self.line_height = min(rect.height(), max(4, min(12, rect.height() // 90)))
        height = min(rect.height(), max(24, min(112, rect.height() // 9))) if self.layers else self.line_height
        travel = rect.height() + height
        duration = self.SWEEP_SECONDS * travel / rect.height()
        progress = elapsed / duration
        if progress >= 1:
            return None

        # Ease in and out while moving the whole band through the picture.
        eased = progress * progress * (3 - 2 * progress)
        y = rect.y() + rect.height() - round(eased * travel)
        return QRect(rect.x(), y, rect.width(), height)

    def _pulse_band(self, rect, elapsed):
        if self.active_effect == "twitch":
            if elapsed >= .16:
                return None
            height = min(rect.height(), max(8, min(40, rect.height() // 20)))
            self.twitch_offset = self.twitch_direction * (1 if elapsed < .08 else -.28)
        else:
            if elapsed >= .12:
                return None
            height = min(rect.height(), max(12, min(64, rect.height() // 13)))
        y = rect.y() + round(self.pulse_position * (rect.height() - height))
        return QRect(rect.x(), y, rect.width(), height)

    def paintEvent(self, event):
        painter = QPainter(self)
        # Keep the distortion and line positioned in the full band even
        # while the widget only covers the part still inside the picture.
        painter.translate(self.band_rect.topLeft() - self.pos())
        strength = self.intensity / 100
        if self.layers:
            offsets = (self.twitch_offset,) if self.active_effect == "twitch" else DISTORTION_OFFSETS
            self._paint_distortion(painter, strength, offsets)
        if self.active_effect == "dropout":
            painter.setBrush(QColor(0, 0, 0, round(240 * strength)))
            painter.setPen(Qt.NoPen)
            height = self.band_rect.height()
            for x, y, length in self.streaks:
                painter.drawRect(round(x * self.width()), round(y * height),
                                 max(1, round(length * self.width())), max(1, height // 12))
        elif self.active_effect == "rolling" and self.draw_line:
            y = (self.band_rect.height() - self.line_height) // 2
            painter.fillRect(0, y, self.width(), self.line_height, QColor(0, 0, 0, round(165 * strength)))
            painter.fillRect(0, y, self.width(), 1, QColor(255, 255, 255, round(255 * strength)))
            painter.fillRect(0, y + 1, self.width(), 1, QColor(255, 255, 255, round(135 * strength)))
        painter.end()

    def _paint_distortion(self, painter, strength, offsets):
        height = self.band_rect.height()
        painter.fillRect(0, 0, self.width(), height, Qt.black)
        origin = self.band_rect.topLeft()
        for position, pixmap in self.layers:
            painter.drawPixmap(position - origin, pixmap)

        # Bend in opposite directions around the center and return to the
        # original picture at either end. Keep the edges filled with the
        # original picture where a horizontal shift would expose a gap.
        displacement = max(1, round(self.width() * .04 * strength))
        slice_count = len(offsets)
        for index, offset in enumerate(offsets):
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


class CRTScanlines(QWidget):
    """A repeating translucent line texture with no animation timer."""

    def __init__(self, parent):
        super().__init__(parent)
        self.enabled = False
        self.intensity = 0
        self.tile = QPixmap()
        self.tile_key = None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()

    def apply_settings(self, settings, intensity):
        self.enabled = bool(settings.get("crt_scanlines", False))
        self.intensity = intensity

    def place(self, bounds, *, timed=False):
        if not (self.enabled or timed) or bounds is None or bounds.isEmpty():
            self.hide()
            return
        # Leave several untouched rows between dark bands, even on smaller
        # outputs where a one-pixel alternating pattern can blend together.
        spacing = max(5, round(bounds.height() / 120))
        key = (spacing, self.intensity)
        if self.tile_key != key:
            self.tile_key = key
            self.tile = QPixmap(1, spacing)
            self.tile.fill(Qt.transparent)
            painter = QPainter(self.tile)
            painter.fillRect(0, 0, 1, round(spacing / 3), QColor(0, 0, 0, round(self.intensity * 1.4)))
            painter.end()
            self.update()
        self.setGeometry(bounds)
        self.raise_()
        self.show()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawTiledPixmap(self.rect(), self.tile)
        painter.end()
