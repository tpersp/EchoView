"""Native layouts with synthetic artwork. No Spotify API or NAS access."""
from pathlib import Path
import os
import sys
import tempfile
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
with tempfile.TemporaryDirectory(prefix='echoview-layouts-') as directory:
    os.environ['VIEWER_HOME'] = directory
    os.environ['IMAGE_DIR'] = directory
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
    from PIL import Image, ImageDraw
    from PySide6.QtWidgets import QApplication
    from echoview.spotify_card import SpotifyCard, classic_panel_colours
    from echoview.spotify_background import foreground_colour
    from echoview.spotify_client import Playback
    from echoview import viewer
    image = Image.new('RGB',(600,600),'#162d45')
    draw = ImageDraw.Draw(image)
    draw.ellipse((70,70,530,530), fill='#78d8bc')
    draw.ellipse((180,180,420,420),fill='#162d45')
    draw.ellipse((270,270,330,330),fill='#edf2f7')
    path = Path(directory)/'art.png'; image.save(path)
    previous_path = Path(directory)/'previous.png'
    Image.new('RGB', (160, 160), '#c65c47').save(previous_path)
    app = QApplication([])
    card = SpotifyCard()
    info = {'song':'Midnight in Motion','artist':'The Echoes','album':'After Hours','device_name':'Living room',
            'previous_song':'Before Sunrise', 'previous_artist':'Travelers', 'previous_art_path':str(previous_path)}
    for layout in ('album_card','poster'):
        for width,height in ((1280,720),(720,1280),(640,480),(320,240)):
            card.resize(width,height); card.show()
            card.set_track(str(path),info,{'spotify_layout':layout,'spotify_show_device':True,'spotify_show_previous':True},1.0)
            assert card.labels[3].text() == 'Playing on Living room'
            app.processEvents()
            assert card.rect().contains(card.artwork.geometry())
            for label in card.labels:
                assert card.rect().contains(label.geometry())
            assert not card.artwork.pixmap().isNull()
            assert card.previous.isVisible() and card.rect().contains(card.previous.geometry())
            assert all(not label.geometry().intersects(card.previous.geometry()) for label in card.labels)
            assert not card.artwork.geometry().intersects(card.previous.geometry())
            assert (card.previous.song, card.previous.artist) == ('Before Sunrise', 'Travelers')
            assert card.previous.grab().toImage().pixelColor(8, card.previous.height() // 2).red() == 198
            assert card.previous.surface.alpha() == 0
            assert card.previous.height() <= 52 and card.previous.width() <= 232
            if layout == 'album_card' and width >= height * 1.2:
                assert card.previous.x() == card.artwork.x()
                assert card.previous.y() > card.artwork.geometry().bottom()
                assert card.previous.geometry().right() < card.labels[0].x()
            else:
                assert (card.previous.geometry().right() < card.artwork.x()
                        or card.previous.geometry().bottom() < card.artwork.y())
            if width==1280:
                card.grab().save(f'/tmp/echoview-{layout}-preview.png')
    card.resize(1024, 600)
    for mode in ('black', 'artwork', 'gradient', 'blurred'):
        style = {'spotify_layout':'album_card', 'spotify_background_mode':mode,
                 'spotify_background_dim':0, 'spotify_show_previous':True}
        themed = {**info, 'art_colors': ('#fff1c8', '#e4dbac')}
        card.set_track(str(path), themed, style, 1.0)
        assert card.previous.ink.name() == foreground_colour(style, themed['art_colors'])
        assert card.previous.surface.alpha() == 0
    live_style = {'spotify_layout':'album_card', 'spotify_background_mode':'blurred',
                  'spotify_background_dim':50, 'spotify_show_previous':True,
                  'spotify_negative_font':False, 'spotify_font_color':'#feffe0'}
    card.set_track(str(path), info, live_style, 1.0)
    app.processEvents()
    assert card.previous.ink.name() == '#feffe0'
    assert card.previous.surface.alpha() == 0
    sample_area = card.previous.geometry()
    x, y = sample_area.right() - 3, sample_area.bottom() - 3
    assert card.grab().toImage().pixelColor(x, y) == card.blurred_pixmap.toImage().pixelColor(x, y)
    card.grab().save('/tmp/echoview-previous-blurred-preview.png')
    history = card.previous
    assert not history.title_timer.isActive()
    long_title = {**info, 'previous_song': 'A long song title with a different ending that must remain readable'}
    card.set_track(str(path), long_title, live_style, 1.0)
    assert history.title_distance > 0 and history.title_timer.interval() == history.TITLE_PAUSE_MS
    beginning = history.grab().toImage()
    history._advance_title()
    history.title_scroll_started -= 1
    history._advance_title()
    offset = history.title_offset
    assert 0 < offset < history.title_distance and history.grab().toImage() != beginning
    card.set_track(str(path), long_title, live_style, 1.0)
    assert history.title_offset == offset and history.title_phase == 'scroll'
    history.title_scroll_started -= 60
    history._advance_title()
    assert history.title_offset == history.title_distance and history.title_phase == 'end'
    assert history.title_timer.interval() == history.TITLE_PAUSE_MS
    history._advance_title()
    assert history.title_offset == 0 and history.title_phase == 'start'
    card.set_track('',info,{'spotify_layout':'poster'},1.0)
    assert not card.labels[3].text()
    assert card.previous.isHidden()
    assert not history.title_timer.isActive()
    card.set_track('',{}, {'spotify_show_device':True},1.0)
    assert not card.labels[3].text()
    assert card.artwork.text() == 'Artwork unavailable'
    card.set_track(str(path),{'song':'<b>Plain text title</b>','artist':'Artist '*30,'album':'Album '*30},
                   {'spotify_layout':'album_card','rotate':90},1.25)
    app.processEvents()
    card.close()
    display={'mode':'calibration','spotify_show_progress':True,'fallback_mode':'none'}
    viewer.load_config=lambda:{'displays':{'fixture':display}}
    window=viewer.DisplayWindow('fixture',display,app.primaryScreen())
    window.current_mode='spotify'
    gif = Path(directory)/'fallback.gif'
    Image.new('RGB',(32,32),'red').save(gif,save_all=True,append_images=[Image.new('RGB',(32,32),'blue')],duration=100,loop=0)
    from PySide6.QtGui import QMovie
    movie = QMovie(str(gif)); movie.start()
    window.current_movie = movie
    for layout in ('album_card','poster','classic'):
        window.disp_cfg['spotify_layout']=layout
        window.disp_cfg['spotify_show_device']=True
        window.disp_cfg['spotify_show_previous']=True
        window.spotify_fetch_id=window.spotify_fetch_pending=1
        window.handle_spotify_result(1,Playback('playing',song='Fixture',artist='Artist',album='Album',device_name='Living room',
                                    previous_song='Before Sunrise',previous_artist='Travelers',previous_art_path=str(previous_path),
                                    art_path=str(path),progress_ms=1000,duration_ms=180000,
                                    fetched_time=time.monotonic(),next_poll_at=time.monotonic()+60))
        app.processEvents()
        assert window.current_movie is None
        assert movie.state() == QMovie.NotRunning
        assert window.spotify_card.isVisible() == (layout!='classic')
        assert window.foreground_label.isVisible() == (layout=='classic')
        if layout=='classic':
            assert 'Playing on Living room' in window.spotify_info_label.text()
            assert window.spotify_previous_card.isVisible() and not window.spotify_previous_card.artwork.isNull()
            ink, surface = classic_panel_colours(window.disp_cfg)
            assert window.spotify_previous_card.ink == ink and window.spotify_previous_card.surface == surface
            window.disp_cfg.update(spotify_negative_font=False, spotify_font_color='#202020')
            window.render_spotify(str(path))
            assert window.spotify_previous_card.surface.name() == '#ffffff'
            window.disp_cfg['spotify_negative_font'] = True
        else:
            assert window.spotify_card.labels[3].text() == 'Playing on Living room'
            assert window.spotify_card.previous.isVisible() and not window.spotify_card.previous.artwork.isNull()
        window.disp_cfg['spotify_show_previous']=False
        window.disp_cfg['spotify_show_device']=False
        window.render_spotify(str(path))
        if layout=='classic':
            assert 'Playing on Living room' not in window.spotify_info_label.text()
        else:
            assert not window.spotify_card.labels[3].text()
    window.disp_cfg['spotify_layout']='album_card'; window.render_spotify(str(path))
    window.spotify_fetch_id=window.spotify_fetch_pending=2
    window.handle_spotify_result(2,Playback('paused',next_poll_at=time.monotonic()+60))
    assert not window.spotify_card.isVisible()
    assert window.foreground_label.isVisible()
    # Classic must retain maximum artwork size and paint track details on top,
    # including small displays, safe areas and each progress placement.
    from types import SimpleNamespace
    from PySide6.QtCore import QRect
    window.disp_cfg.update(spotify_layout='classic',spotify_show_song=True,spotify_show_artist=True,
                           spotify_show_album=True,spotify_show_device=True,spotify_show_time=True,
                           spotify_show_progress=True,spotify_font_size=18,rotate=0)
    window.spotify_fetch_id=window.spotify_fetch_pending=3
    window.handle_spotify_result(3,Playback('playing',song='A very long title '*12,artist='Artist',album='Album',device_name='Living room',
                                previous_song='A very long previous title '*10, previous_art_path=str(previous_path),
                                art_path=str(path),progress_ms=24000,duration_ms=194000,
                                fetched_time=time.monotonic(),next_poll_at=time.monotonic()+60))
    deadline=time.monotonic()+3
    while window.current_pixmap is None and time.monotonic()<deadline:
        app.processEvents();time.sleep(.005)
    assert window.current_pixmap is not None
    geometry_samples=[]
    for width,height in ((320,240),(240,320),(800,480),(480,800)):
        window.assigned_screen=SimpleNamespace(geometry=lambda w=width,h=height:QRect(0,0,w,h))
        window.disp_cfg['safe_area']={'left':5,'right':5,'top':5,'bottom':5}
        window.disp_cfg['spotify_show_previous']=True
        window.render_spotify(str(path));app.processEvents();window.updateForegroundScaled()
        rect=window.presentation_rect()
        assert rect.contains(window.spotify_info_label.geometry())
        previous = window.spotify_previous_card
        assert previous.isVisible() and rect.contains(previous.geometry())
        assert previous.song.startswith('A very long')
        assert not previous.geometry().intersects(window.spotify_info_label.geometry())
        window.disp_cfg['spotify_show_previous']=False
        for position in ('top-left','top-center','top-right','bottom-left','bottom-center','bottom-right'):
            for progress in ('above_info','below_info','top-center','bottom-center'):
                window.disp_cfg.update(spotify_info_position=position,spotify_progress_position=progress)
                window.render_spotify(str(path));app.processEvents();window.updateForegroundScaled()
                rect=window.presentation_rect();drawn=window.foreground_drawn_rect.translated(rect.topLeft())
                assert min(drawn.width(),drawn.height())>=min(rect.width(),rect.height())-1, 'Text must not shrink the cover'
                assert drawn.contains(window.spotify_info_label.geometry()), (width,height,position,progress)
                assert rect.contains(window.spotify_progress_bar.geometry())
                assert len(window.spotify_info_label.rows)==4
                label=window.spotify_info_label.geometry()
                geometry_samples.append({'width':width,'height':height,'position':position,'progress':progress,
                    'panel':[label.x(),label.y(),label.width(),label.height()],
                    'art':[drawn.x(),drawn.y(),drawn.width(),drawn.height()]})
    import json
    Path('/tmp/echoview-classic-geometry.json').write_text(json.dumps(geometry_samples))
    window.disp_cfg.update(spotify_negative_font=False,spotify_font_color='#101620',spotify_info_position='bottom-left')
    window.render_spotify(str(path));app.processEvents()
    label_image=window.spotify_info_label.grab().toImage()
    assert label_image.pixelColor(label_image.width()//2,2).lightness()>180, 'Dark manual text needs a light panel'
    window.disp_cfg.update(spotify_negative_font=True,spotify_show_device=False)
    window.render_spotify(str(path));app.processEvents()
    assert len(window.spotify_info_label.rows)==3
    window.grab().save('/tmp/echoview-classic-native.png')
    for field in ('song','artist','album','device'):window.disp_cfg['spotify_show_'+field]=False
    window.render_spotify(str(path));app.processEvents()
    assert not window.spotify_info_label.isVisible()
    window.close(); app.processEvents()
    print('Native layouts passed: landscape/portrait/4:3, missing artwork, long text, rotation, classic switching and fallback cleanup.')
