"""Artwork-first Spotify layouts; constructed only by the native viewer."""
import time

from PySide6.QtCore import Qt, QRect, QSize, QTimer
from PySide6.QtGui import QFont, QPixmap, QTransform, QPainter, QBrush, QColor, QLinearGradient, QGradient, QFontMetrics
from PySide6.QtWidgets import QWidget, QLabel
from echoview.displays import fit_dimensions
from echoview.presentation import text_stretch, bounded_int
from echoview.spotify_background import background_style, background_colours, foreground_colour, BlurredArtwork


def classic_panel_colours(options):
    ink = QColor('#edf2f7' if options.get('spotify_negative_font', True)
                 else options.get('spotify_font_color', '#ffffff'))
    surface = QColor(0, 0, 0, 184) if ink.lightness() >= 128 else QColor(255, 255, 255, 210)
    return ink, surface


class PreviousTrackCard(QWidget):
    """A small, separate history card using already cached Spotify artwork."""

    TITLE_PAUSE_MS = 1400
    TITLE_FRAME_MS = 40

    def __init__(self, parent):
        super().__init__(parent)
        self.song = self.artist = self.art_path = ''
        self.artwork = QPixmap()
        self.pixel_aspect = 1.0
        self.ink = QColor('#edf2f7')
        self.surface = QColor(0, 0, 0, 184)
        self.classic = True
        self.title_key = None
        self.title_offset = 0
        self.title_distance = 0
        self.title_phase = 'start'
        self.title_scroll_started = 0
        self.title_timer = QTimer(self)
        self.title_timer.setSingleShot(True)
        self.title_timer.timeout.connect(self._advance_title)
        self.hide()

    def set_track(self, info, options, pixel_aspect):
        self.song = ' '.join(info.get('previous_song', '').split()) if options.get('spotify_show_previous') else ''
        self.artist = ' '.join(info.get('previous_artist', '').split()) if self.song else ''
        self.pixel_aspect = pixel_aspect
        self.classic = options.get('spotify_layout', 'classic') == 'classic'
        path = info.get('previous_art_path', '') if self.song else ''
        if path != self.art_path:
            self.art_path = path
            self.artwork = QPixmap(path) if path else QPixmap()
        if not self.song:
            self.hide()
        elif self.classic:
            self.ink, self.surface = classic_panel_colours(options)
        else:
            self.ink = QColor(foreground_colour(options, info.get('art_colors', ())))
            self.surface = QColor(Qt.transparent)
        self._sync_title()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_title()

    def hideEvent(self, event):
        self.title_timer.stop()
        self.title_key = None
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_title()

    def _row_geometry(self):
        height = self.height()
        pad = max(4, height // 10)
        side = max(1, height - 2 * pad)
        art_width = min(self.width() // 3, max(1, round(side / self.pixel_aspect)))
        cover = QRect(pad, pad, art_width, side)
        x = cover.right() + pad + 1
        return cover, QRect(x, pad, max(1, self.width() - x - pad),
                            max(1, side // (3 if self.artist else 2)))

    def _row_font(self, row_height, factor, bold):
        font = QFont(self.font())
        font.setStretch(text_stretch(self.pixel_aspect))
        font.setPixelSize(max(7, min(row_height, round(self.height() * factor))))
        font.setWeight((QFont.Bold if self.classic else QFont.Medium) if bold else QFont.Normal)
        return font

    def _sync_title(self):
        if not self.isVisible():
            return
        _, row = self._row_geometry()
        font = self._row_font(row.height(), .26, True)
        key = (self.song, row.width(), font.key())
        if key == self.title_key:
            return
        self.title_key = key
        self.title_timer.stop()
        self.title_offset = 0
        self.title_distance = max(0, QFontMetrics(font).horizontalAdvance(self.song) - row.width())
        self.title_phase = 'start'
        if self.title_distance:
            self.title_timer.start(self.TITLE_PAUSE_MS)

    def _advance_title(self):
        if not self.isVisible() or not self.title_distance:
            return
        if self.title_phase == 'end':
            self.title_offset = 0
            self.title_phase = 'start'
            delay = self.TITLE_PAUSE_MS
        else:
            now = time.monotonic()
            if self.title_phase == 'start':
                self.title_scroll_started = now
                self.title_phase = 'scroll'
            speed = max(32, min(70, self.title_distance / 9))
            self.title_offset = min(self.title_distance, round((now - self.title_scroll_started) * speed))
            if self.title_offset == self.title_distance:
                self.title_phase = 'end'
                delay = self.TITLE_PAUSE_MS
            else:
                delay = self.TITLE_FRAME_MS
        _, row = self._row_geometry()
        self.update(row.translated(0, row.height()))
        self.title_timer.start(delay)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.classic:
            painter.setPen(Qt.NoPen)
            painter.setBrush(self.surface)
            painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 8, 8)
        cover, row = self._row_geometry()
        if self.artwork.isNull():
            placeholder = QColor(self.ink)
            placeholder.setAlpha(40)
            painter.fillRect(cover, placeholder)
            painter.setPen(self.ink)
            painter.drawText(cover, Qt.AlignCenter, '♫')
        else:
            painter.setRenderHint(QPainter.SmoothPixmapTransform)
            painter.drawPixmap(cover, self.artwork)

        rows = [('Last seen', .18, 188 if self.classic else 156, False),
                (self.song, .26, 255 if self.classic else 235, True),
                (self.artist, .19, 210 if self.classic else 184, False)]
        if not self.artist:
            rows.pop()
        for index, (text, factor, alpha, bold) in enumerate(rows):
            font = self._row_font(row.height(), factor, bold)
            painter.setFont(font)
            color = QColor(self.ink)
            color.setAlpha(alpha)
            painter.setPen(color)
            target = row.translated(0, index * row.height())
            alignment = Qt.AlignLeft | Qt.AlignVCenter
            if index == 1 and self.title_distance:
                painter.save()
                painter.setClipRect(target)
                target.translate(-self.title_offset, 0)
                target.setWidth(row.width() + self.title_distance + 2)
                painter.drawText(target, alignment, text)
                painter.restore()
            else:
                line = QFontMetrics(font).elidedText(text, Qt.ElideRight, row.width())
                painter.drawText(target, alignment, line)
        painter.end()


class SpotifyCard(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('spotify-card')
        self.setStyleSheet('QLabel { background: transparent; color: #edf2f7; }')
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.background_brush = QBrush(QColor('#000000'))
        self.artwork = QLabel(self)
        self.artwork.setAlignment(Qt.AlignCenter)
        self.artwork.setStyleSheet('background: #1c2634; color: #9ba9bc; border-radius: 8px;')
        self.labels = [QLabel(self) for _ in range(4)]
        for label in self.labels:
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
        self.previous = PreviousTrackCard(self)
        self.pixmap = QPixmap()
        self.path = None
        self.rotation = None
        self.scaled_key = None
        self.layout_name = 'album_card'
        self.options = {}
        self.pixel_aspect = 1.0
        self.background_key = None
        self.art_colors = ()
        self.blurred_artwork = BlurredArtwork()
        self.blurred_pixmap = QPixmap()

    def set_track(self, path, info, options, pixel_aspect):
        self.options, self.pixel_aspect = options, pixel_aspect
        self.layout_name = options.get('spotify_layout', 'album_card')
        self.art_colors = info.get('art_colors',())
        background = background_style(options,self.art_colors)
        if background != self.background_key:
            if options.get('spotify_background_mode') == 'gradient':
                first, second = background_colours(options,self.art_colors)
                gradient = QLinearGradient(0,0,1,0)
                gradient.setCoordinateMode(QGradient.CoordinateMode.ObjectBoundingMode)
                gradient.setColorAt(0,QColor(first))
                gradient.setColorAt(1,QColor(second))
                self.background_brush = QBrush(gradient)
            else:
                self.background_brush = QBrush(QColor(background))
            self.background_key = background
            self.update()
        rotation = bounded_int(options.get('rotate', 0), 0, -3600, 3600)
        if path != self.path or rotation != self.rotation:
            self.path, self.rotation, self.scaled_key = path, rotation, None
            self.pixmap = QPixmap(path) if path else QPixmap()
            if rotation and not self.pixmap.isNull():
                self.pixmap = self.pixmap.transformed(QTransform().rotate(rotation), Qt.SmoothTransformation)
        for label, name in zip(self.labels, ('song', 'artist', 'album', 'device')):
            text = ('Playing on ' + info['device_name'] if info.get('device_name') else '') if name == 'device' else info.get(name, '')
            label.setText(text if options.get('spotify_show_' + name, name != 'device') else '')
            label.setVisible(bool(label.text()))
        self.previous.set_track(info, options, pixel_aspect)
        self.arrange()

    def paintEvent(self, event):
        # Custom QWidget backgrounds must be painted during normal window
        # painting, not merely when QWidget.grab()/render() forces a background.
        painter = QPainter(self)
        painter.fillRect(self.rect(),self.background_brush)
        if not self.blurred_pixmap.isNull():
            painter.drawPixmap(0,0,self.blurred_pixmap)

    def hideEvent(self, event):
        self.blurred_artwork = BlurredArtwork()
        self.blurred_pixmap = QPixmap()
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def arrange(self):
        if not hasattr(self, 'labels'):
            return
        w, h = self.width(), self.height()
        if self.options.get("spotify_background_mode") == "blurred":
            self.blurred_pixmap = self.blurred_artwork.get(self.pixmap,self.options.get("spotify_background_dim",65),self.size())
        else:
            self.blurred_pixmap = QPixmap()
            self.blurred_artwork = BlurredArtwork()
        self.update()
        margin = max(8, min(40, min(w, h) // 15))
        gap = max(8, margin)
        # Reserve the bottom edge for progress and display safe-area insets.
        usable_h = max(1, h - margin * 2 - 25)
        poster = self.layout_name == 'poster' or w * self.pixel_aspect < h * 1.2
        history_height = min(52, max(38, h // 11))
        history_gap = max(6, min(14, margin // 2))
        show_previous = bool(self.previous.song) and usable_h >= 125 and w >= 145
        history_rect = QRect()
        if poster:
            art_space = max(1, int((w - 2 * margin) * self.pixel_aspect))
            side = max(1, min(int(usable_h * .60), art_space))
            art_w = max(1, round(side / self.pixel_aspect))
            art_x, art_y = (w - art_w) // 2, margin
            left_space = art_x - margin - history_gap
            if show_previous and left_space >= 135:
                history_w = min(216, left_space)
                history_rect = QRect(art_x - history_gap - history_w,
                                     art_y + max(0, (side - history_height) // 2), history_w, history_height)
            elif show_previous:
                history_w = min(216, w - 2 * margin)
                history_rect = QRect((w - history_w) // 2, margin, history_w, history_height)
                art_y += history_height + history_gap
                side = max(1, min(int((usable_h - history_height - history_gap) * .55), art_space))
                art_w = max(1, round(side / self.pixel_aspect))
                art_x = (w - art_w) // 2
            self.artwork.setGeometry(art_x, art_y, art_w, side)
            text_y = art_y + side + gap
            text_rect = QRect(margin, text_y, max(1, w - 2 * margin), max(1, margin + usable_h - text_y))
        else:
            art_width_limit = max(1, int((w - 3 * margin) * .48))
            show_previous = show_previous and art_width_limit >= 95
            reserve = history_height + history_gap if show_previous else 0
            side = max(1, min(usable_h - reserve, int(art_width_limit * self.pixel_aspect)))
            art_w = max(1, round(side / self.pixel_aspect))
            art_y = margin + (usable_h - side - reserve) // 2
            self.artwork.setGeometry(margin, art_y, art_w, side)
            text_rect = QRect(margin+art_w+gap, margin, max(1,w-art_w-2*margin-gap), usable_h)
            if show_previous:
                history_rect = QRect(margin, art_y + side + history_gap,
                                     min(232, max(95, art_w)), history_height)
        self.previous.setVisible(not history_rect.isEmpty())
        if not history_rect.isEmpty():
            self.previous.setGeometry(history_rect)
        size = self.artwork.size()
        key = (self.path, size.width(), size.height(), self.pixel_aspect)
        if key != self.scaled_key:
            if self.pixmap.isNull():
                self.artwork.clear()
                self.artwork.setText('Artwork unavailable')
            else:
                width, height = fit_dimensions(self.pixmap.width(), self.pixmap.height(), size.width(), size.height(), self.pixel_aspect)
                self.artwork.setPixmap(self.pixmap.scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
            self.scaled_key = key
        base = bounded_int(self.options.get('spotify_font_size', 18), 18, 8, max(8, h//12))
        visible = [label for label in self.labels if label.text()]
        heights = []
        color = foreground_colour(self.options,self.art_colors)
        for index, label in enumerate(self.labels):
            font = QFont(label.font())
            font.setPixelSize(max(8, round(base * (1.8 if index == 0 else 1 if index == 1 else .85 if index == 2 else .75))))
            font.setBold(index == 0)
            font.setStretch(text_stretch(self.pixel_aspect))
            label.setFont(font)
            label.setStyleSheet('color: ' + color + '; background: transparent;')
            label.setAlignment((Qt.AlignHCenter if poster else Qt.AlignLeft) | Qt.AlignVCenter)
            if label in visible:
                heights.append(max(font.pixelSize()+6, label.heightForWidth(text_rect.width())))
        total = sum(heights) + max(0,len(heights)-1)*8
        scale = min(1, text_rect.height()/max(1,total))
        top = text_rect.y() + max(0,round((text_rect.height()-total*scale)/2))
        for label, height in zip(visible, heights):
            if show_previous and scale < 1:
                font = label.font()
                font.setPixelSize(max(7, round(font.pixelSize() * scale)))
                label.setFont(font)
            label.setGeometry(text_rect.x(), top, text_rect.width(), max(1,round(height*scale)))
            top += round((height+8)*scale)


class SpotifyClassicLabel(QLabel):
    """Compact track information painted over the full-sized Classic cover."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.useDifference = False  # Kept for the viewer's existing font controls.
        self.rows = []
        self.options = {}

    def set_track(self, info, options):
        self.options = options
        self.rows = []
        for name, factor in (('song',1.25),('artist',1),('album',.85),('device',.75)):
            text = ('Playing on '+info['device_name'] if info.get('device_name') else '') if name=='device' else info.get(name,'')
            if text and options.get('spotify_show_'+name,name!='device'):
                # Metadata is always plain text; one bounded row per field.
                self.rows.append((' '.join(text.split()),factor,name=='song'))
        self.updateGeometry()
        self.update()

    def row_fonts(self, scale=1):
        for text,factor,bold in self.rows:
            font=QFont(self.font())
            font.setPixelSize(max(1,round(self.font().pixelSize()*factor*scale)))
            font.setBold(bold)
            yield text,font

    def heightForWidth(self, width):
        return 16+sum(round(font.pixelSize()*1.4) for _,font in self.row_fonts()) if self.rows else 0

    def sizeHint(self):
        return QSize(320,self.heightForWidth(320))

    def paintEvent(self, event):
        if not self.rows:
            return
        painter=QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color, panel = classic_panel_colours(self.options)
        painter.setPen(Qt.NoPen)
        painter.setBrush(panel)
        painter.drawRoundedRect(self.rect(),8,8)
        painter.setPen(color)
        natural=max(1,self.heightForWidth(self.width())-16)
        scale=min(1,max(1,self.height()-16)/natural)
        y=8
        horizontal=self.alignment() & Qt.AlignHorizontal_Mask
        for text,font in self.row_fonts(scale):
            height=round(font.pixelSize()*1.4)
            painter.setFont(font)
            metrics=QFontMetrics(font)
            text=metrics.elidedText(text,Qt.ElideRight,max(1,self.width()-16))
            painter.drawText(QRect(8,y,max(1,self.width()-16),height),horizontal|Qt.AlignVCenter,text)
            y+=height
