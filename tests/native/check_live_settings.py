"""Native in-place Spotify apply with request/ack; no API or real media."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import os
import sys
import tempfile
import threading
import time
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
with tempfile.TemporaryDirectory(prefix='echoview-live-') as directory:
    os.environ['VIEWER_HOME']=directory; os.environ['IMAGE_DIR']=directory
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
    from PIL import Image
    from PySide6.QtWidgets import QApplication
    from echoview import viewer
    from echoview.spotify_client import Playback
    from echoview.live_settings import request_update,VisualSettingsReceiver
    cfg={'displays':{'fixture':{'mode':'calibration','spotify_show_progress':True,'fallback_mode':'none'}}}
    viewer.load_config=lambda:cfg
    app=QApplication([])
    window=viewer.DisplayWindow('fixture',cfg['displays']['fixture'],app.primaryScreen())
    window.current_mode='spotify'
    path=Path(directory)/'art.png'; Image.new('RGB',(64,64),'teal').save(path)
    window.spotify_fetch_id=window.spotify_fetch_pending=1
    window.handle_spotify_result(1,Playback('playing',song='Fixture',art_path=str(path),duration_ms=180000,
                                progress_ms=42000,fetched_time=time.monotonic(),next_poll_at=time.monotonic()+60))
    identity=window.winId(); timeline=window.spotify_timeline
    timer=window.slideshow_timer.interval(); fid=window.spotify_fetch_id
    gui=SimpleNamespace(window_by_connector={'fixture':window},cfg=cfg)
    receiver=VisualSettingsReceiver(directory,lambda req:viewer.EchoViewGUI._apply_live_visual_request(gui,req))
    def apply(config,names,kind='spotify'):
        results=[]
        worker=threading.Thread(target=lambda:results.append(request_update(directory,config,names,timeout=2,kind=kind)))
        worker.start()
        while worker.is_alive(): receiver.poll(); app.processEvents(); time.sleep(.01)
        worker.join(); return results[0]
    cfg['displays']['fixture'].update(mode='spotify',spotify_layout='poster',spotify_font_size=24)
    assert apply(cfg,['fixture'])
    assert window.spotify_card.isVisible()
    assert window.winId()==identity and window.spotify_fetch_id==fid
    assert window.spotify_timeline is timeline
    assert window.slideshow_timer.interval()==timer
    assert window.spotify_card.path==str(path)
    assert window.spotify_info['song']=='Fixture'
    cfg['displays']['fixture'].update(spotify_layout='classic',spotify_show_progress=False)
    assert apply(cfg,['fixture'])
    assert not window.spotify_card.isVisible() and not window.spotify_progress_bar.isVisible()
    assert not window.spotify_progress_timer.isActive()
    assert window.winId()==identity and window.spotify_timeline is timeline
    stale=deepcopy(cfg); stale['displays']['fixture']['spotify_font_size']=99
    assert not apply(stale,['fixture'])
    assert window.disp_cfg['spotify_font_size']==24
    assert not apply(cfg,['missing'])
    # While paused, changing presentation must not rotate the fallback image.
    window.spotify_info=None
    before=window.last_displayed_path
    cfg['displays']['fixture']['spotify_font_size']=28
    assert apply(cfg,['fixture'])
    assert window.last_displayed_path==before
    # Clock updates apply independently of media mode and Spotify presentation.
    gif=Path(directory)/'playing.gif'
    frames = [Image.new('RGB', (128, 128), color) for color in ('red', 'green')]
    for frame in frames:
        frame.paste('blue', (64, 0, 128, 128))
    frames[0].save(gif, save_all=True, append_images=frames[1:], duration=100, loop=0)
    from PySide6.QtGui import QMovie
    movie=QMovie(str(gif)); window.current_movie=movie
    window.foreground_label.setMovie(movie); movie.start()
    window.current_mode = 'random_image'
    line = window.crt_overlays[0]
    assert not line.timer.isActive() and not line.isVisible()
    cfg['displays']['fixture']['overlay'] = {'crt_rolling_line': True}
    assert apply(cfg, ['fixture'], kind='overlay')
    assert line.timer.isActive() and 15_000 <= line.timer.interval() <= 35_000
    line._step()
    assert not line.isVisible()
    line.started_at -= .25
    line._step()
    assert line.isVisible() and line.height() <= 12
    assert line.width() == window.presentation_rect().width()
    assert line.timer.interval() == 40
    before_intensity = line.grab().toImage().pixelColor(0, 0).red()
    sweep_started = line.started_at
    cfg['displays']['fixture']['overlay'].update(crt_intensity=95, crt_interval_seconds=10)
    assert apply(cfg, ['fixture'], kind='overlay')
    assert line.started_at == sweep_started and line.intensity == 95
    assert line.grab().toImage().pixelColor(0, 0).red() > before_intensity
    previous_y = line.y()
    line.started_at -= .5
    line._step()
    assert line.y() < previous_y
    line.started_at -= line.SWEEP_SECONDS
    line._step()
    assert not line.isVisible() and 6_000 <= line.timer.interval() <= 14_000
    cfg['displays']['fixture']['overlay']['crt_rolling_line'] = False
    assert apply(cfg, ['fixture'], kind='overlay')
    assert not line.timer.isActive() and not line.isVisible()
    assert window.current_movie is movie and movie.state() == QMovie.Running

    movie.setScaledSize(window.foreground_label.size())
    deadline = time.monotonic() + 2
    while movie.currentPixmap().width() != window.foreground_label.width():
        assert time.monotonic() < deadline
        app.processEvents()
        time.sleep(.01)
    cfg['displays']['fixture']['overlay']['crt_distortion'] = True
    assert apply(cfg, ['fixture'], kind='overlay')
    line._step()
    picture = window.presentation_rect()
    assert not line.isVisible() and line.band_rect.top() > picture.bottom()
    duration = line.SWEEP_SECONDS * (picture.height() + line.band_rect.height()) / picture.height()
    line.started_at = time.monotonic() - duration * .10
    line._step()
    assert 0 < line.height() < line.band_rect.height()
    assert line.geometry().bottom() == picture.bottom()
    line.started_at = time.monotonic() - duration * .50
    line._step()
    assert line.isVisible() and not line.draw_line and line.layers
    assert line.height() > 2 * line.line_height
    center = line.width() // 2
    delta = max(3, line.width() // 100)
    left, right = center - delta, center + delta
    assert movie.currentImage().pixelColor(right, 0).blue() > 200
    assert movie.currentImage().pixelColor(left, 0).blue() < 50
    warped = line.grab().toImage()
    assert warped.pixelColor(right, line.height() // 4).blue() < 50
    assert warped.pixelColor(left, line.height() * 3 // 4).blue() > 200
    for y in (0, line.height() // 2, line.height() - 1):
        assert warped.pixelColor(right, y).blue() > 200
        assert warped.pixelColor(left, y).blue() < 50
    assert warped.pixelColor(line.width() - 1, line.height() * 3 // 4).blue() > 200
    assert movie.state() == QMovie.Running
    cfg['displays']['fixture']['overlay']['crt_rolling_line'] = True
    assert apply(cfg, ['fixture'], kind='overlay')
    assert line.draw_line and line.layers
    y = (line.height() - line.line_height) // 2
    assert line.grab().toImage().pixelColor(right, y).blue() > 200
    line.started_at = time.monotonic() - duration * .90
    line._step()
    assert 0 < line.height() < line.band_rect.height()
    assert line.geometry().top() == picture.top()
    line.started_at = time.monotonic() - duration - .01
    line._step()
    assert not line.isVisible() and line.started_at is None

    cfg['displays']['fixture']['overlay'] = {'crt_sync_twitch': True, 'crt_intensity': 95}
    assert apply(cfg, ['fixture'], kind='overlay')
    with patch('echoview.crt_overlay.random.uniform', return_value=.2):
        line._step()
    assert line.active_effect == 'twitch' and line.isVisible() and line.layers
    first_twitch_y = line.y()
    sign = line.twitch_offset
    twitch = line.grab().toImage()
    if sign > 0:
        assert twitch.pixelColor(right, line.height() // 2).blue() < 50
    else:
        assert twitch.pixelColor(left, line.height() // 2).blue() > 200
    line.started_at = time.monotonic() - .10
    line._step()
    assert 0 < abs(line.twitch_offset) < abs(sign) and line.twitch_offset * sign < 0
    line.started_at -= .16
    line._step()
    assert not line.isVisible()
    with patch('echoview.crt_overlay.random.uniform', return_value=.8):
        line._step()
    assert line.y() > first_twitch_y + picture.height() // 3
    line.started_at -= .16
    line._step()

    cfg['displays']['fixture']['overlay'] = {'crt_signal_dropout': True, 'crt_scanlines': True}
    from PySide6.QtCore import QRect
    probe = QRect(picture.x() + right, picture.y(), 1, max(5, round(picture.height() / 120)))
    original_rows = window.main_widget.grab(probe).toImage()
    assert apply(cfg, ['fixture'], kind='overlay')
    scanlines = window.crt_scanlines
    assert scanlines.isVisible() and scanlines.geometry() == picture
    tile = scanlines.tile.toImage()
    dark_rows = round(tile.height() / 3)
    assert dark_rows >= 2 and tile.height() - dark_rows >= 3
    rendered_rows = window.main_widget.grab(probe).toImage()
    for y in range(tile.height()):
        before = original_rows.pixelColor(0, y)
        after = rendered_rows.pixelColor(0, y)
        if y < dark_rows:
            assert tile.pixelColor(0, y).alpha() >= 90 and after.blue() < before.blue() * .72
        else:
            assert tile.pixelColor(0, y).alpha() == 0 and after == before
    texture = scanlines.tile.cacheKey()
    scanlines.place(picture)
    assert scanlines.tile.cacheKey() == texture
    line._step()
    assert line.active_effect == 'dropout' and line.isVisible() and not line.layers
    assert len(line.streaks) == 4 and scanlines.isVisible()
    line.started_at -= .13
    line._step()
    assert not line.isVisible() and scanlines.isVisible()
    cfg['displays']['fixture']['overlay']['crt_signal_dropout'] = False
    assert apply(cfg, ['fixture'], kind='overlay')
    assert scanlines.isVisible() and not line.timer.isActive()
    cfg['displays']['fixture']['overlay']['crt_scanlines'] = False
    assert apply(cfg, ['fixture'], kind='overlay')
    assert not scanlines.isVisible() and movie.state() == QMovie.Running

    cfg['displays']['fixture']['overlay'] = {'crt_timers': [
        {'interval_seconds': 10, 'effects': ['crt_distortion']},
        {'interval_seconds': 40, 'effects': ['crt_signal_dropout']},
    ]}
    assert apply(cfg, ['fixture'], kind='overlay')
    rolling, dropout = window.crt_overlays
    assert rolling is line
    assert 6_000 <= rolling.timer.interval() <= 14_000
    assert 24_000 <= dropout.timer.interval() <= 56_000
    rolling._step()
    rolling.started_at -= .5
    rolling._step()
    dropout._step()
    assert rolling.active_effect == 'rolling' and rolling.isVisible()
    assert dropout.active_effect == 'dropout' and dropout.isVisible()
    cfg['displays']['fixture']['overlay']['crt_timers'].pop()
    assert apply(cfg, ['fixture'], kind='overlay')
    assert window.crt_overlays == [rolling] and rolling.isVisible()
    assert movie.state() == QMovie.Running

    cfg['displays']['fixture']['overlay']['crt_timers'] = [
        {'interval_seconds': 10, 'effects': ['crt_scanlines']},
        {'interval_seconds': 30, 'effects': ['crt_scanlines']},
    ]
    assert apply(cfg, ['fixture'], kind='overlay')
    first, second = window.crt_overlays
    assert not scanlines.isVisible()
    first._step()
    assert first.active_effect == 'scanlines' and scanlines.isVisible()
    assert 1300 <= first.timer.interval() <= 1400
    texture = scanlines.tile.cacheKey()
    second._step()
    assert second.active_effect == 'scanlines' and scanlines.tile.cacheKey() == texture
    first.started_at -= first.SCANLINE_SECONDS
    first._step()
    assert scanlines.isVisible()
    second.started_at -= second.SCANLINE_SECONDS
    second._step()
    assert not scanlines.isVisible() and movie.state() == QMovie.Running
    for mode in ('random_image','videos','web_page','spotify'):
        window.current_mode=mode
        if mode=='spotify':
            window.spotify_card.set_track(str(path),{'song':'Fixture'},{'spotify_layout':'album_card'},1)
            window.spotify_card.show()
        else:
            window.spotify_card.hide()
        cfg['displays']['fixture']['overlay']={'clock_enabled':True,'clock_font_size':32,
            'clock_position':'top-right','auto_negative_font':True,'font_color':'#123456'}
        before=window.last_displayed_path
        assert apply(cfg,['fixture'],kind='overlay')
        assert window.clock_label.isVisible() and window.clock_label.font().pixelSize()==32
        assert window.clock_label.useDifference is True
        assert window.current_mode==mode and window.winId()==identity
        assert window.current_movie is movie and movie.state()==QMovie.Running
        assert window.last_displayed_path==before and window.spotify_timeline is timeline
        cfg['displays']['fixture']['overlay'].update(clock_enabled=False,auto_negative_font=False,clock_font_size=28)
        assert apply(cfg,['fixture'],kind='overlay')
        assert not window.clock_label.isVisible() and not window.clock_label.useDifference
        assert '#123456' in window.clock_label.styleSheet()
        assert window.slideshow_timer.interval()==timer
    from datetime import datetime as RealDateTime
    class Clock:
        value=RealDateTime(2026,1,1,12,0,0)
        @classmethod
        def now(cls): return cls.value
    viewer.datetime=Clock
    cfg['displays']['fixture']['overlay'].update(clock_enabled=True,clock_format='12',clock_show_seconds=False,clock_font_size=28,clock_position='top-right')
    assert apply(cfg,['fixture'],kind='overlay')
    assert window.clock_label.text()=='12:00 PM'
    Clock.value=RealDateTime(2026,1,1,9,5,6);window.update_clock()
    width=window.clock_label.width();right=window.clock_label.geometry().right()
    assert window.clock_label.text()=='9:05 AM'
    Clock.value=RealDateTime(2026,1,1,10,5,6);window.update_clock()
    assert window.clock_label.text()=='10:05 AM' and window.clock_label.width()>width
    assert abs(window.clock_label.geometry().right()-right)<=1
    cfg['displays']['fixture']['overlay'].update(clock_format='24',clock_show_seconds=True)
    Clock.value=RealDateTime(2026,1,1,0,5,6)
    assert apply(cfg,['fixture'],kind='overlay')
    assert window.clock_label.text()=='00:05:06'
    assert window.winId()==identity and window.slideshow_timer.interval()==timer
    cfg['displays']['fixture']['overlay'].update(clock_blink_separators=True,clock_show_seconds=False)
    Clock.value=RealDateTime(2026,1,1,0,5,6,0)
    assert apply(cfg,['fixture'],kind='overlay')
    assert window.clock_timer.interval()==500 and window.clock_label.separators_visible
    text=window.clock_label.text();geometry=window.clock_label.geometry()
    Clock.value=RealDateTime(2026,1,1,0,5,6,500000);window.update_clock()
    assert not window.clock_label.separators_visible
    assert window.clock_label.text()==text and window.clock_label.geometry()==geometry
    cfg['displays']['fixture']['overlay']['clock_blink_separators']=False
    assert apply(cfg,['fixture'],kind='overlay')
    assert window.clock_timer.interval()==1000 and window.clock_label.separators_visible
    assert window.slideshow_timer.interval()==timer and window.winId()==identity
    cfg['displays']['disconnected']={'mode':'random_image'}
    assert apply(cfg,['fixture','disconnected'],kind='overlay')
    assert not apply(cfg,['disconnected'],kind='overlay')
    assert not apply(cfg,['fixture'],kind='unknown')
    movie.stop(); window.current_movie=None; window.foreground_label.setMovie(None)
    window.close(); app.processEvents()
    print('Native CRT overlay passed: separate and combined effects, shifted picture pixels, live settings and uninterrupted GIF.')
    print('Native CRT additions passed: sync twitch and return, signal dropout, static scanline texture, and live toggles.')
    print('Native CRT timers passed: different pauses, concurrent effects, timed scanlines and live timer removal.')
    print('Native clock live apply passed across images/video/web/Spotify: enable, disable, size, contrast, color, stable window and unchanged media/timers.')
    print('Native live apply passed: same window/timeline/artwork/poll timer, layout/progress changes, stale request rejection and paused fallback preservation.')
