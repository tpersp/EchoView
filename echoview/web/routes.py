#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import re
import secrets
import subprocess
import requests
import json
from copy import deepcopy
from urllib.parse import urlsplit
from flask import (
    Blueprint, request, redirect, url_for, render_template,
    send_from_directory, send_file, jsonify, session, current_app, flash
)
from echoview.config import (
    APP_VERSION,
    WEB_BG,
    IMAGE_DIR,
    LOG_PATH,
    UPDATE_BRANCH,
    VIEWER_HOME,
    SPOTIFY_CACHE_PATH,
)
from echoview.utils import (
    load_config, save_config, init_config, log_message,
    get_system_stats, get_subfolders,
    get_hostname, get_ip_address, get_pi_model,
    get_storage_stats, format_bytes,
    CONFIG_PATH,
    is_ignored_folder,
)
from echoview.spotify_state import read_state, state_directory
from echoview.live_settings import visual_changes, request_update
from echoview.web.spotify_auth import DEFAULT_SCOPE, validate_config, cached_status, oauth_client, auth_method
from echoview.presentation import (
    safe_area_settings, RESOURCE_PROFILES, EDGES, CRT_OVERLAY_LIMITS,
    CRT_MAX_TIMERS, CRT_TIMED_EFFECTS, crt_timer_settings,
)
from echoview.displays import (discover_monitors, reconcile_displays, mode_choices,
                               apply_output_mode, DISPLAY_ASPECTS, display_pixel_aspect)
from echoview import embed_utils
from echoview.web.media import folder_page, resolve_folder, resolve_file, parse_folder_order, IMAGE_EXT, SORTS
from echoview import presets, scheduling
from echoview.branches import branch_options, selected_branch, valid_branch

# Supported media file extensions for the upload/file-manager features.
VALID_MEDIA_EXT = (
    ".jpg", ".jpeg", ".png", ".gif",
    ".mp4", ".mov", ".avi", ".mkv", ".webm"
)
CRT_OVERLAY_TOGGLES = {
    'crt_rolling_line': 'CRT rolling line',
    'crt_distortion': 'CRT distortion',
    'crt_sync_twitch': 'Horizontal sync twitch',
    'crt_scanlines': 'Scanlines',
    'crt_signal_dropout': 'Signal dropout',
}


def _read_crt_timers(form, monitor):
    row_ids = form.getlist(f'{monitor}_crt_timer_row')
    if len(row_ids) > CRT_MAX_TIMERS:
        raise ValueError(f'Use up to {CRT_MAX_TIMERS} CRT timers per display.')
    if len(set(row_ids)) != len(row_ids) or any(not row.isascii() or not row.isdecimal() for row in row_ids):
        raise ValueError('Invalid CRT timer rows.')
    _, minimum, maximum = CRT_OVERLAY_LIMITS['crt_interval_seconds']
    timers = []
    for row in row_ids:
        prefix = f'{monitor}_crt_timer_{row}'
        try:
            interval = int(form.get(f'{prefix}_interval', ''))
        except ValueError:
            interval = minimum - 1
        if not minimum <= interval <= maximum:
            raise ValueError(f'CRT timer pause must be a whole number from {minimum} to {maximum} seconds.')
        selected = form.getlist(f'{prefix}_effects')
        if any(effect not in CRT_TIMED_EFFECTS for effect in selected):
            raise ValueError('Choose valid CRT timer effects.')
        timers.append({'interval_seconds': interval,
                       'effects': [effect for effect in CRT_TIMED_EFFECTS if effect in selected]})
    return timers


def detect_monitors_extended():
    return discover_monitors()


def get_local_monitors_from_config(cfg):
    # A saved preference is not evidence that a hardware mode was applied.
    inventory = discover_monitors()
    return {name: {"resolution": inventory.get(name, {}).get("current_mode") or "?"}
            for name in cfg.get("displays", {})}

def compute_overlay_preview(overlay_cfg, monitors_dict):
    """
    Used for overlay preview, only.
    This new version ignores manual sizing settings (removed) and
    computes a preview overlay box automatically.
    """
    selection = overlay_cfg.get("monitor_selection", "All")
    if selection == "All":
        maxw, maxh = 0, 0
        for dname, minfo in monitors_dict.items():
            try:
                w_str, h_str = minfo["resolution"].split("x")
                w, h = int(w_str), int(h_str)
                if w > maxw:
                    maxw = w
                if h > maxh:
                    maxh = h
            except:
                pass
        if maxw == 0 or maxh == 0:
            total_w, total_h = 1920, 1080
        else:
            total_w, total_h = maxw, maxh
    else:
        if selection in monitors_dict:
            try:
                part = monitors_dict[selection]["resolution"]
                w_str, h_str = part.split("x")
                total_w, total_h = int(w_str), int(h_str)
            except:
                total_w, total_h = 1920, 1080
        else:
            total_w, total_h = 1920, 1080

    max_preview_w = 400
    if total_w > 0:
        scale_factor = float(max_preview_w) / float(total_w)
    else:
        scale_factor = 0.2
    preview_width = int(total_w * scale_factor)
    preview_height = int(total_h * scale_factor)

    # Auto-compute overlay preview box as a fixed proportion of preview size
    overlay_box_width = int(preview_width * 0.3)
    overlay_box_height = int(preview_height * 0.2)
    overlay_box_left = int(preview_width * 0.05)
    overlay_box_top = int(preview_height * 0.05)
    preview_overlay = {
         "width": overlay_box_width,
         "height": overlay_box_height,
         "left": overlay_box_left,
         "top": overlay_box_top,
    }
    return (preview_width, preview_height, preview_overlay)

main_bp = Blueprint("main", __name__, static_folder="static")


@main_bp.app_context_processor
def controller_ui_context():
    return {'ui_version': APP_VERSION, 'ui_background_available': os.path.isfile(WEB_BG)}


def _save_and_restart(cfg):
    """Keep successful saves even when applying them fails; report both states."""
    try:
        save_config(cfg)
    except (OSError, TypeError, ValueError):
        return {'saved': False, 'message': 'Could not save settings. Check free space and configuration permissions. Playback was not changed.'}, 503
    try:
        subprocess.run(['sudo', '-n', 'systemctl', 'restart', 'echoview.service'],
                       check=True, timeout=20, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return {'saved': True, 'message': 'Settings saved, but the viewer restart could not be confirmed. Check the service logs or use Restart Viewer.'}, 503
    return {'saved': True, 'message': 'Settings saved and viewer restarted.'}, 200


def apply_live_settings(cfg, names, kind='spotify'):
    return request_update(state_directory(VIEWER_HOME), cfg, names, kind=kind)


def _save_display_settings(cfg, previous):
    names = visual_changes(previous, cfg)
    if not names:
        return _save_and_restart(cfg)
    return _save_live_settings(cfg, names)


def _save_live_settings(cfg, names, kind='spotify'):
    try:
        save_config(cfg)
    except (OSError, TypeError, ValueError):
        return {'saved': False, 'message': 'Could not save settings. Playback was not changed.'}, 503
    try:
        confirmed = (apply_live_settings(cfg, names) if kind == 'spotify' else
                     apply_live_settings(cfg, names, kind=kind))
        if confirmed:
            label = 'Overlay' if kind == 'overlay' else 'Visual'
            return {'saved': True, 'message': f'{label} settings applied. Playback kept running.'}, 200
    except (OSError, TypeError, ValueError):
        pass
    return {'saved': True, 'message': 'Settings saved, but the live update could not be confirmed. Use Restart Viewer if the display has not updated.'}, 503


def _media_action_response(result, status, folder):
    if request.accept_mimetypes.best == 'application/json':
        return jsonify(result), status
    flash(result['message'])
    return redirect(url_for('main.upload_media', folder=folder))


@main_bp.route('/media/play', methods=['POST'])
def play_media():
    cfg = deepcopy(load_config())
    display = cfg.get('displays', {}).get(request.form.get('display', ''))
    folder = request.form.get('folder', '')
    if display is None:
        return _media_action_response({'saved': False, 'message': 'Choose a configured display.'}, 400, folder)
    action = request.form.get('selection', '')
    try:
        if action == 'file':
            filename = request.form.get('filename', '')
            resolve_file(IMAGE_DIR, folder, filename)
            display['aspect_filter'] = 'any'  # An explicit selection should not silently disappear.
            if filename.lower().endswith(IMAGE_EXT):
                display.update(mode='specific_image', image_category=folder, specific_image=filename)
            else:
                display.update(mode='videos', video_category=folder, specific_video=filename)
        elif action in ('folder_images', 'folder_videos'):
            path = resolve_folder(IMAGE_DIR, folder)
            if not os.path.isdir(path):
                raise FileNotFoundError()
            if action == 'folder_images':
                display.update(mode='random_image', image_category=folder)
            else:
                display.update(mode='videos', video_category=folder, specific_video='')
        else:
            raise ValueError('Choose a file or folder to play.')
    except ValueError as exc:
        return _media_action_response({'saved': False, 'message': str(exc)}, 400, folder)
    except OSError:
        return _media_action_response({'saved': False, 'message': 'Media is unavailable. Check the NAS connection or refresh this folder.'}, 404, folder)
    result, status = _save_and_restart(cfg)
    return _media_action_response(result, status, folder)


@main_bp.route('/display/presets', methods=['POST'])
def display_presets():
    cfg = deepcopy(load_config())
    try:
        name = presets.valid_name(request.form.get('name', ''))
        action = request.form.get('action', '')
        saved = cfg.setdefault('display_presets', {})
        if action == 'save':
            if any(existing.casefold() == name.casefold() for existing in saved):
                raise ValueError('That preset name already exists. Choose a new name or delete the old preset first.')
            if len(saved) >= presets.MAX_PRESETS:
                raise ValueError('You can save up to 20 presets. Delete one before adding another.')
            saved[name] = presets.snapshot(cfg)
            save_config(cfg)
            flash(f'Preset “{name}” saved from the applied display settings.')
        elif action == 'delete':
            if name not in saved:
                raise ValueError('That preset no longer exists. Refresh the page.')
            del saved[name]
            save_config(cfg)
            flash(f'Preset “{name}” deleted. Playback was not changed.')
        elif action == 'apply':
            if name not in saved:
                raise ValueError('That preset no longer exists. Refresh the page.')
            updated = presets.restore(cfg, saved[name])
            if updated == cfg:
                flash(f'Preset “{name}” is already applied.')
            else:
                result, status = _save_display_settings(updated, cfg)
                flash(result['message'])
        else:
            raise ValueError('Unknown preset action.')
    except ValueError as exc:
        flash(str(exc))
    except OSError:
        flash('Could not save presets. Playback was not changed.')
    return redirect(url_for('main.index'))

@main_bp.route("/stats")
def stats_json():
    cpu, mem_used_mb, mem_total_mb, load1, temp = get_system_stats()
    used_bytes, total_bytes = get_storage_stats()
    used_human = format_bytes(used_bytes)
    total_human = format_bytes(total_bytes)
    return jsonify({
        "cpu_percent": cpu,
        "mem_used_mb": round(mem_used_mb, 1),
        "mem_total_mb": round(mem_total_mb, 1),
        "load_1min": round(load1, 2),
        "temp": temp,
        "disk_used": used_human,
        "disk_total": total_human
    })


@main_bp.route('/schedule/clock')
def schedule_clock():
    response = jsonify(scheduling.device_clock())
    response.cache_control.no_store = True
    return response

@main_bp.route("/list_monitors")
def list_monitors():
    return jsonify({name: {**monitor, "resolution": monitor["current_mode"],
                           "offset_x": monitor["x"], "offset_y": monitor["y"],
                           "available_modes": mode_choices(monitor)}
                    for name, monitor in discover_monitors().items()})

@main_bp.route("/list_folders")
def list_folders():
    return jsonify(get_subfolders())


@main_bp.route("/player/youtube")
def youtube_player():
    cfg = load_config()
    display = cfg.get("displays", {}).get(request.args.get("display", ""))
    if not display:
        return "Unknown display.", 404
    previous = embed_utils.deserialize_embed_metadata(display.get("embed_metadata"))
    metadata = embed_utils.classify_url(display.get("web_url") or (previous.original_url if previous else ""))
    if metadata.embed_type != "youtube" or not (metadata.video_id or metadata.playlist_id or metadata.channel_id):
        return "A video, playlist or channel ID is needed for embedding. Select the external browser for channel handles.", 400
    origin = request.url_root.rstrip("/")
    embed_url = embed_utils.playback_embed_url(metadata, display, origin)
    return render_template("youtube_player.html", embed_url=embed_url)


@main_bp.route("/streaming/status")
def streaming_status():
    from echoview.streaming import capabilities
    return jsonify(capabilities())


@main_bp.route("/embed/refresh", methods=["POST"])
def refresh_embed():
    payload = request.get_json(silent=True) or {}
    display = payload.get("display")
    url = (payload.get("url") or "").strip()
    cfg = load_config()

    if not display:
        return jsonify({"ok": False, "error": "missing_display"}), 400
    displays = cfg.get("displays", {})
    if display not in displays:
        return jsonify({"ok": False, "error": "unknown_display"}), 404

    metadata = None
    if url:
        try:
            metadata = embed_utils.classify_url(url, enrich=True)
        except Exception as exc:  # pragma: no cover - defensive logging
            log_message(f"Embed classification failed for {url}: {exc}")
            return jsonify({"ok": False, "error": "classification_failed"}), 500

    display_cfg = displays[display]
    display_cfg["web_url"] = url
    display_cfg["embed_metadata"] = embed_utils.serialize_embed_metadata(metadata)

    if url and cfg.get("saved_websites"):
        enriched = None
        if metadata:
            enriched = {
                "url": url,
                "title": metadata.title,
                "provider": metadata.provider,
                "embed_type": metadata.embed_type,
                "metadata": embed_utils.serialize_embed_metadata(metadata),
            }
        for idx, entry in enumerate(cfg["saved_websites"]):
            if (entry == url) or (isinstance(entry, dict) and entry.get("url") == url):
                cfg["saved_websites"][idx] = enriched if enriched else url
                break

    save_config(cfg)

    response = {
        "ok": True,
        "embed_type": metadata.embed_type if metadata else "iframe",
        "metadata": display_cfg["embed_metadata"],
        "options": {
            "youtube_autoplay": display_cfg.get("youtube_autoplay", True),
            "youtube_mute": display_cfg.get("youtube_mute", True),
            "youtube_captions": display_cfg.get("youtube_captions", False),
            "youtube_quality": display_cfg.get("youtube_quality", "default"),
        },
    }
    return jsonify(response)

@main_bp.route("/images/<path:filename>")
def serve_image(filename):
    return send_from_directory(IMAGE_DIR, filename)

@main_bp.route("/thumb/<path:filename>")
def serve_thumbnail(filename):
    """Return a small JPEG thumbnail for the requested image."""
    size = request.args.get("size", "200")
    try:
        size = int(size)
    except Exception:
        size = 200
    src_path = os.path.join(IMAGE_DIR, filename)
    if not os.path.exists(src_path):
        return "", 404
    thumb_dir = os.path.join(VIEWER_HOME, ".thumbcache")
    os.makedirs(thumb_dir, exist_ok=True)
    safe_name = filename.replace("/", "_")
    thumb_path = os.path.join(thumb_dir, f"{safe_name}_{size}.jpg")
    if (not os.path.exists(thumb_path) or
            os.path.getmtime(thumb_path) < os.path.getmtime(src_path)):
        from PIL import Image
        try:
            im = Image.open(src_path)
            im.thumbnail((size, size))
            im.convert("RGB").save(thumb_path, "JPEG")
        except Exception:
            return send_from_directory(IMAGE_DIR, filename)
    return send_file(thumb_path, mimetype="image/jpeg")

@main_bp.route("/bg_image")
def bg_image():
    if os.path.exists(WEB_BG):
        return send_file(WEB_BG)
    return "", 404

@main_bp.route("/download_log")
def download_log():
    if os.path.exists(LOG_PATH):
        return send_file(LOG_PATH, as_attachment=True)
    return "No log file found", 404

@main_bp.route("/download/<path:filename>")
def download_file(filename):
    """Download a media file."""
    full_path = os.path.join(IMAGE_DIR, filename)
    if os.path.exists(full_path):
        return send_file(full_path, as_attachment=True)
    return "", 404

@main_bp.route("/move_image", methods=["POST"])
def move_image():
    rel_path = request.form.get("path", "")
    dest = request.form.get("dest", "")
    src = os.path.join(IMAGE_DIR, rel_path)
    dest_dir = os.path.join(IMAGE_DIR, dest)
    if os.path.isfile(src) and os.path.isdir(dest_dir):
        dst = os.path.join(dest_dir, os.path.basename(src))
        os.rename(src, dst)
    return redirect(url_for("main.upload_media"))

@main_bp.route("/upload_media", methods=["GET", "POST"])
def upload_media():
    cfg = load_config()
    theme = cfg.get("theme", "dark")
    if request.method == "GET":
        sort_opt = request.args.get("sort", "name_asc")
        if sort_opt not in SORTS:
            sort_opt = "name_asc"
        subfolders = get_subfolders()
        return render_template(
            "upload_media.html",
            theme=theme,
            selected_folder=request.args.get("folder"),
            sort_option=sort_opt,
            subfolders=subfolders,
        )

    files = request.files.getlist("mediafiles")
    if not files:
        return "No files selected", 400

    subfolder = request.form.get("subfolder", "")

    target_dir = os.path.join(IMAGE_DIR, subfolder)
    if not os.path.exists(target_dir):
        os.makedirs(target_dir)

    for f in files:
        if not f.filename:
            continue
        lf = f.filename.lower()
        if not lf.endswith(VALID_MEDIA_EXT):
            log_message(f"Unsupported file type: {f.filename}")
            continue
        final_path = os.path.join(target_dir, f.filename)
        f.save(final_path)
        log_message(f"Uploaded file: {final_path}")

    return redirect(url_for("main.upload_media"))


@main_bp.route('/media/folder')
def media_folder():
    try:
        result = folder_page(IMAGE_DIR, request.args.get('folder', ''),
                             request.args.get('sort', 'name_asc'),
                             request.args.get('page', 1, type=int), request.args.get('q', ''))
    except ValueError:
        return 'Invalid media folder.', 400
    except OSError:
        return 'Cannot read this folder. Check the media connection and retry.', 503
    return render_template('media_folder.html', **result, subfolders=get_subfolders(),
                           display_names=list(load_config().get('displays', {})))


@main_bp.route('/media/images')
def media_images():
    try:
        result = folder_page(IMAGE_DIR, request.args.get('folder', ''),
                             page=request.args.get('page', 1, type=int),
                             query=request.args.get('q', ''), images=True,
                             aspect=request.args.get('aspect', 'any'))
    except ValueError:
        return jsonify(error='Invalid media folder.'), 400
    except OSError:
        return jsonify(error='Cannot read images. Check the media connection and retry.'), 503
    return jsonify(result)

@main_bp.get('/media/video-preview')
def media_video_preview():
    from pathlib import Path
    from echoview.web.media import VIDEO_EXT
    from echoview.web.video_preview import request_preview
    try:
        name = request.args.get('file', '')
        if not name.lower().endswith(VIDEO_EXT):raise ValueError('Not a video')
        source = resolve_file(IMAGE_DIR, request.args.get('folder', ''), name)
        path, status = request_preview(source, Path(VIEWER_HOME) / '.video-preview-cache',
                                       animated=request.args.get('motion') == '1')
    except ValueError:
        return jsonify(error='Invalid video.'), 400
    except OSError:
        return jsonify(error='Video preview unavailable.'), 503
    if status == 200:
        return send_file(path, mimetype='image/jpeg', conditional=True, max_age=300)
    response = jsonify(pending=status == 202)
    response.status_code = status
    response.headers['Retry-After'] = '1'
    response.headers['Cache-Control'] = 'no-store'
    return response


@main_bp.get('/media/videos')
def media_videos():
    try:
        result = folder_page(IMAGE_DIR, request.args.get('folder', ''),
                             page=request.args.get('page', 1, type=int),
                             query=request.args.get('q', ''), videos=True)
    except ValueError:
        return jsonify(error='Invalid media folder.'), 400
    except OSError:
        return jsonify(error='Cannot read videos. Check the media connection and retry.'), 503
    return jsonify(result)


@main_bp.post('/identify_displays')
def identify_displays():
    cfg = load_config()
    try:
        applied = request_update(state_directory(VIEWER_HOME), cfg,
                                 list(cfg.get('displays', {})), kind='identify', channel='identify')
    except (OSError, ValueError):
        applied = False
    message = 'Display names shown for five seconds.' if applied else 'Cannot reach active displays. Check viewer status and try again.'
    if request.accept_mimetypes.best == 'application/json':
        return jsonify(**({'message': message} if applied else {'error': message})), 200 if applied else 503
    flash(message)
    return redirect(url_for('main.index'))


@main_bp.get('/status')
def status_page():
    return render_template('status.html',theme=load_config().get('theme','dark'))


@main_bp.get('/recovery_status')
def recovery_status():
    from pathlib import Path
    from echoview.recovery import read, status, storage_missing
    cfg=load_config()
    snapshot=read(state_directory(VIEWER_HOME))
    missing=False
    try:
        missing=storage_missing(IMAGE_DIR,Path('/etc/fstab').read_text(),Path('/proc/self/mountinfo').read_text())
    except (OSError,ValueError):pass
    response=jsonify(status(cfg,snapshot,missing))
    response.headers['Cache-Control']='no-store'
    return response


@main_bp.route("/restart_viewer", methods=["POST"])
def restart_viewer():
    try:
        subprocess.run(['sudo','-n','systemctl','restart','echoview.service'],
                       check=True,capture_output=True,timeout=15)
    except (OSError,subprocess.SubprocessError):
        if request.accept_mimetypes.best=='application/json':
            return jsonify(error='Viewer restart could not be confirmed. Check the service logs.'),503
        flash('Viewer restart could not be confirmed. Check the service logs.')
        return redirect(url_for('main.index'))
    if request.accept_mimetypes.best=='application/json':
        return jsonify(message='Viewer restart requested. Waiting for playback status.'),202
    return redirect(url_for('main.index'))

@main_bp.route("/restart_device", methods=["POST"])
def restart_device():
    try:
        subprocess.check_output(["sudo", "reboot"])
        return redirect(url_for("main.index"))
    except subprocess.CalledProcessError as e:
        return f"Failed to restart device: {e}", 500

@main_bp.route("/power_off", methods=["POST"])
def power_off():
    try:
        subprocess.check_output(["sudo", "poweroff"])
        return "Device is powering off...", 200
    except subprocess.CalledProcessError as e:
        return f"Failed to power off: {e}", 500

@main_bp.route("/delete_image", methods=["POST"])
def delete_image():
    rel_path = request.form.get("path", "")
    full = os.path.join(IMAGE_DIR, rel_path)
    if os.path.exists(full):
        os.remove(full)
    return redirect(url_for("main.upload_media"))

@main_bp.route("/rename_image", methods=["POST"])
def rename_image():
    rel_path = request.form.get("path", "")
    new_name = request.form.get("new_name", "")
    if not rel_path or not new_name:
        return redirect(url_for("main.upload_media"))
    full = os.path.join(IMAGE_DIR, rel_path)
    new_full = os.path.join(os.path.dirname(full), new_name)
    if os.path.exists(full):
        os.rename(full, new_full)
    return redirect(url_for("main.upload_media"))

@main_bp.route("/delete_folder", methods=["POST"])
def delete_folder():
    folder = request.form.get("folder", "")
    full = os.path.join(IMAGE_DIR, folder)
    if os.path.isdir(full):
        try:
            for f in os.listdir(full):
                os.remove(os.path.join(full, f))
            os.rmdir(full)
        except Exception:
            pass
    return redirect(url_for("main.upload_media"))

@main_bp.route("/rename_folder", methods=["POST"])
def rename_folder():
    folder = request.form.get("folder", "")
    new_name = request.form.get("new_name", "")
    if folder and new_name:
        src = os.path.join(IMAGE_DIR, folder)
        dst = os.path.join(IMAGE_DIR, new_name)
        if os.path.isdir(src):
            os.rename(src, dst)
    return redirect(url_for("main.upload_media"))

@main_bp.route("/create_folder", methods=["POST"])
def create_folder():
    name = request.form.get("folder_name", "").strip()
    if name:
        path = os.path.join(IMAGE_DIR, name)
        os.makedirs(path, exist_ok=True)
    return redirect(url_for("main.upload_media"))

@main_bp.route("/settings", methods=["GET", "POST"])
def settings():
    cfg = load_config()
    if request.method == "POST":
        action = request.form.get("action", "appearance")
        if action == "update_branch":
            branch = request.form.get("update_branch", "")
            if not valid_branch(branch):
                return "Invalid update branch.", 400
            cfg["update_branch"] = branch
            save_config(cfg)
            flash("Update branch saved. Updates will use this branch; no update has been started.")
            return redirect(url_for("main.settings"))
        if action == "resource_profile":
            profile = request.form.get("resource_profile", "")
            if profile not in RESOURCE_PROFILES:
                return "Invalid resource profile.", 400
            cfg["resource_profile"] = profile
            for display in cfg.get("displays", {}).values():
                display.pop("resource_profile", None)
            save_config(cfg)
            try:
                subprocess.run(["sudo", "-n", "systemctl", "restart", "echoview.service"], check=True,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=100)
                flash("Device resource profile saved and applied to all displays.")
            except (OSError, subprocess.SubprocessError):
                flash("Device resource profile saved; restart the viewer to apply it.")
            return redirect(url_for("main.settings"))
        new_theme = request.form.get("theme", cfg.get("theme", "dark"))
        cfg["theme"] = new_theme

        if new_theme == "custom":
            if "bg_image" in request.files:
                f = request.files["bg_image"]
                if f and f.filename:
                    f.save(WEB_BG)


        if "gui" not in cfg:
            cfg["gui"] = {}
        try:
            cfg["gui"]["background_blur_radius"] = int(request.form.get("background_blur_radius", cfg["gui"].get("background_blur_radius", 20)))
        except:
            cfg["gui"]["background_blur_radius"] = 20

        try:
            cfg["gui"]["background_scale_percent"] = int(request.form.get("background_scale_percent", cfg["gui"].get("background_scale_percent", 100)))
        except:
            cfg["gui"]["background_scale_percent"] = 100

        try:
            cfg["gui"]["foreground_scale_percent"] = int(request.form.get("foreground_scale_percent", cfg["gui"].get("foreground_scale_percent", 100)))
        except:
            cfg["gui"]["foreground_scale_percent"] = 100

        try:
            cfg["cache_capacity"] = int(request.form.get("cache_capacity", cfg.get("cache_capacity", 15)))
        except:
            cfg["cache_capacity"] = cfg.get("cache_capacity", 15)
        try:
            cfg["preload_count"] = int(request.form.get("preload_count", cfg.get("preload_count", 1)))
        except:
            cfg["preload_count"] = cfg.get("preload_count", 1)
        if cfg["preload_count"] < 0:
            cfg["preload_count"] = 0

        save_config(cfg)
        return redirect(url_for("main.settings"))

    else:
        cfg = load_config()
        theme = cfg.get("theme", "dark")
        return render_template(
            "settings.html",
            theme=theme,
            cfg=cfg,
            update_branch=selected_branch(cfg, UPDATE_BRANCH),
            branches=branch_options(VIEWER_HOME, selected_branch(cfg, UPDATE_BRANCH))["branches"],
            version=APP_VERSION
        )

@main_bp.route('/toggle_theme', methods=['POST'])
def toggle_theme():
    """Quickly switch between dark and light themes and redirect back."""
    cfg = load_config()
    current = cfg.get('theme', 'dark')
    cfg['theme'] = 'light' if current == 'dark' else 'dark'
    save_config(cfg)
    return redirect(request.form.get('return_to') or url_for('main.index'))

@main_bp.route("/clear_config", methods=["POST"])
def clear_config():
    """
    Wipes the viewerconfig.json and resets it to defaults.
    Then restarts echoview.
    """
    if os.path.exists(CONFIG_PATH):
        os.remove(CONFIG_PATH)
        log_message("viewerconfig.json has been deleted. Re-initializing config.")
    init_config()  # recreate default config
    try:
        subprocess.check_call(["sudo", "systemctl", "restart", "echoview.service"])
    except subprocess.CalledProcessError as e:
        log_message(f"Failed to restart echoview.service after clearing config: {e}")
    return redirect(url_for("main.settings"))

def spotify_setup_address(cfg):
    """Return the configured callback origin only after validating its URL."""
    try:
        validate_config(cfg)
    except ValueError:
        return None
    callback = urlsplit(cfg["redirect_uri"])
    current = urlsplit(request.url_root)
    if (callback.hostname, callback.port) != (current.hostname, current.port):
        return f"{callback.scheme}://{callback.netloc}/configure_spotify"
    return None


@main_bp.route("/configure_spotify", methods=["GET", "POST"])
def configure_spotify():
    cfg = load_config()
    cfg.setdefault("spotify", {})
    if request.method == "POST":
        new = {key: request.form.get(key, "").strip()
               for key in ("client_id", "client_secret", "redirect_uri")}
        new["scope"] = request.form.get("scope", DEFAULT_SCOPE).strip()
        method = request.form.get("auth_method", auth_method(new))
        if method == "authorization_code" and not new["client_secret"] and new["client_id"] == cfg["spotify"].get("client_id"):
            new["client_secret"] = cfg["spotify"].get("client_secret", "")
        if "auth_method" in request.form:
            new["auth_method"] = method
        if method == "pkce":
            new["client_secret"] = ""
        try:
            validate_config(new)
        except ValueError as exc:
            return str(exc), 400
        if new != cfg["spotify"]:
            # Invalidate before saving: never use another application's cached token.
            try:
                os.unlink(SPOTIFY_CACHE_PATH)
            except FileNotFoundError:
                pass
            except OSError:
                return "Cannot invalidate old Spotify token; check cache permissions.", 500
            session.pop("spotify_browser", None)
        cfg["spotify"] = new
        save_config(cfg)
        return redirect(url_for("main.configure_spotify"))
    return render_template("configure_spotify.html", spotify=cfg["spotify"],
                           theme=cfg.get("theme", "dark"),
                           spotify_setup_url=spotify_setup_address(cfg["spotify"]),
                           spotify_auth_method=auth_method(cfg["spotify"]),
                           spotify_status=cached_status(cfg["spotify"], SPOTIFY_CACHE_PATH))


@main_bp.get("/spotify/now-playing")
def spotify_now_playing():
    cfg = load_config()
    active = any(display.get('mode') == 'spotify' for display in cfg.get('displays', {}).values())
    state = read_state(state_directory(VIEWER_HOME), cfg.get('spotify', {}), active)
    for field in ('artwork', 'previous_artwork'):
        if state.get(field):
            state[field] = url_for('main.spotify_artwork', key=state[field])
    response = jsonify(state)
    response.headers['Cache-Control'] = 'no-store'
    return response


@main_bp.get("/spotify/artwork/<key>.jpg")
def spotify_artwork(key):
    if len(key) != 16 or any(char not in '0123456789abcdef' for char in key):
        return 'Artwork unavailable', 404
    path = state_directory(VIEWER_HOME) / f'art-{key}.jpg'
    if not path.is_file():
        return 'Artwork unavailable', 404
    return send_file(path, mimetype='image/jpeg', max_age=3600)


@main_bp.route("/spotify_auth")
def spotify_auth():
    cfg = load_config().get("spotify", {})
    # A callback on another address cannot receive this browser's session cookie.
    # Show the setup link before issuing state or sending the user to Spotify.
    if spotify_setup_address(cfg):
        return redirect(url_for("main.configure_spotify"))
    try:
        browser = secrets.token_urlsafe(32)
        session["spotify_browser"] = browser
        if auth_method(cfg) == "pkce":
            verifier = secrets.token_urlsafe(64)
            auth = oauth_client(cfg, SPOTIFY_CACHE_PATH, verifier=verifier)
            state = current_app.extensions["spotify_states"].issue(browser, cfg, verifier=verifier)
        else:
            auth = oauth_client(cfg, SPOTIFY_CACHE_PATH)
            state = current_app.extensions["spotify_states"].issue(browser, cfg)
        return redirect(auth.get_authorize_url(state=state))
    except ValueError as exc:
        return str(exc), 400
    except Exception:
        return "Could not start Spotify authorization. Check installation and cache permissions.", 503


@main_bp.route("/callback")
def callback():
    cfg = load_config().get("spotify", {})
    state = request.args.get("state", "")
    browser = session.pop("spotify_browser", None)
    proof = current_app.extensions["spotify_states"].consume(state, browser, cfg) if state and browser else False
    if not proof or (auth_method(cfg) == "pkce" and not isinstance(proof, str)):
        return "Authorization expired or state did not match. Start authorization again in the same browser and address.", 400
    if request.args.get("error"):
        return "Spotify authorization was declined. You can authorize again.", 400
    code = request.args.get("code")
    if not code:
        return "Authorization failed: no code provided.", 400
    try:
        auth = (oauth_client(cfg, SPOTIFY_CACHE_PATH, verifier=proof) if auth_method(cfg) == "pkce"
                else oauth_client(cfg, SPOTIFY_CACHE_PATH))
        token = auth.get_access_token(code, check_cache=False)
        # SpotifyPKCE returns an access-token string; OAuth returns the full dict.
        if isinstance(token, str):
            token = auth.cache_handler.get_cached_token()
        if not isinstance(token, dict) or not token.get("access_token"):
            return "Spotify did not return a valid token. Authorize again.", 502
        if not set(cfg.get("scope", DEFAULT_SCOPE).split()).issubset(str(token.get("scope", "")).split()):
            try:
                os.unlink(SPOTIFY_CACHE_PATH)
            except FileNotFoundError:
                pass
            return "Spotify did not grant the required permissions. Authorize again.", 400
    except Exception:
        # Provider exceptions may contain authorization codes or credentials.
        return "Spotify token exchange failed. Check credentials, registered redirect URI and network, then authorize again.", 502
    return redirect(url_for("main.configure_spotify"))


@main_bp.route("/spotify_check", methods=["POST"])
def spotify_check():
    cfg = load_config().get("spotify", {})
    try:
        auth = oauth_client(cfg, SPOTIFY_CACHE_PATH)
        token = auth.get_cached_token()  # Spotipy validates scopes and refreshes expired tokens.
        if not token:
            return "No usable Spotify token. Authorize again.", 400
        import spotipy
        spotipy.Spotify(auth=token["access_token"], requests_timeout=5,
                        retries=0, status_retries=0).current_playback()
        return "Spotify connection verified. No active playback is also a valid result."
    except Exception as exc:
        status = getattr(exc, "http_status", None)
        if status == 401:
            return "Spotify token rejected. Authorize again.", 401
        if status == 403:
            return "Spotify access denied. Check scopes, Developer Dashboard allowed users and app-owner Premium status.", 403
        if status == 429:
            return "Spotify rate or quota limit reached. Wait before checking again.", 429
        return "Spotify connection or refresh failed. Check network and credentials; reauthorize if access was revoked.", 503

def clock_preview_geometry(display, name, monitor):
    resolution = str(monitor.get('current_mode') or display.get('output_mode') or '')
    match = re.match(r'(\d+)x(\d+)', resolution)
    width, height = map(int, match.groups()) if match else (1920, 1080)
    if width <= 0 or height <= 0:
        width, height = 1920, 1080
    pixel_aspect = display_pixel_aspect(display.get('display_aspect', 'auto'), width, height, name)
    return dict(width=width, height=height, pixel_aspect=pixel_aspect,
                aspect=width*pixel_aspect/height, safe_area=safe_area_settings(display.get('safe_area', {})))


@main_bp.route("/overlay_config", methods=["GET", "POST"])
def overlay_config():
    cfg = deepcopy(load_config())
    if request.method == "POST":
        sizes = {}
        for monitor in cfg.get("displays", {}):
            try:
                sizes[monitor] = int(request.form.get(f"{monitor}_clock_font_size", "26"))
            except (ValueError, TypeError):
                return "Clock font size must be an integer from 8 to 512.", 400
            if not 8 <= sizes[monitor] <= 512:
                return "Clock font size must be an integer from 8 to 512.", 400
        changed = []
        positions = {'top-left', 'top-center', 'top-right', 'center', 'bottom-left', 'bottom-center', 'bottom-right'}
        for monitor, display in cfg.get('displays', {}).items():
            old_overlay = display.get('overlay', cfg.get('overlay', {}))
            new_overlay = {**old_overlay,
                "clock_enabled": (f"{monitor}_clock_enabled" in request.form),
                "clock_font_size": sizes[monitor],
                "font_color": request.form.get(f"{monitor}_font_color", "#FFFFFF"),
                "auto_negative_font": (f"{monitor}_auto_negative_font" in request.form),
                "clock_position": request.form.get(f"{monitor}_clock_position", "bottom-center"),
            }
            clock_format = request.form.get(f'{monitor}_clock_format', old_overlay.get('clock_format', '24'))
            if clock_format not in ('12', '24'):
                return 'Choose a 12-hour or 24-hour clock.', 400
            # Old/cached forms lack these fields; retain their existing format.
            if f'{monitor}_clock_format' in request.form:
                show_seconds = f'{monitor}_clock_show_seconds' in request.form
                for key, value, default in (('clock_format', clock_format, '24'),
                                            ('clock_show_seconds', show_seconds, True)):
                    if key in old_overlay or value != default:
                        new_overlay[key] = value
            if f'{monitor}_clock_blink_present' in request.form:
                blink = f'{monitor}_clock_blink_separators' in request.form
                if 'clock_blink_separators' in old_overlay or blink:
                    new_overlay['clock_blink_separators'] = blink
            for key in CRT_OVERLAY_TOGGLES:
                if f'{monitor}_{key}_present' in request.form:
                    enabled = f'{monitor}_{key}' in request.form
                    if key in old_overlay or enabled:
                        new_overlay[key] = enabled
            for key, label in (('crt_intensity', 'CRT intensity'),
                               ('crt_interval_seconds', 'CRT interval')):
                raw = request.form.get(f'{monitor}_{key}')
                if raw is None:
                    continue
                default, minimum, maximum = CRT_OVERLAY_LIMITS[key]
                try:
                    value = int(raw)
                except ValueError:
                    value = minimum - 1
                if not minimum <= value <= maximum:
                    return f'{label} must be a whole number from {minimum} to {maximum}.', 400
                if key in old_overlay or value != default:
                    new_overlay[key] = value
            if f'{monitor}_crt_timers_present' in request.form:
                try:
                    timers = _read_crt_timers(request.form, monitor)
                except ValueError as exc:
                    return str(exc), 400
                if 'crt_timers' in old_overlay or timers != crt_timer_settings(new_overlay):
                    new_overlay['crt_timers'] = timers
            if new_overlay['clock_position'] not in positions:
                return 'Choose a valid clock position.', 400
            if new_overlay != old_overlay:
                display['overlay'] = new_overlay
                changed.append(monitor)
        # Preserve legacy offsets when the current form does not expose them.
        for key in ('offset_x', 'offset_y'):
            if key in request.form:
                try:
                    value = int(request.form[key])
                except (TypeError, ValueError):
                    return 'Overlay offsets must be integers.', 400
                if value != cfg.get('overlay', {}).get(key):
                    cfg.setdefault('overlay', {})[key] = value
                    changed = list(cfg.get('displays', {}))
        if changed:
            result, status = _save_live_settings(cfg, changed, kind='overlay')
            flash(result['message'])
        else:
            flash('No changes to apply. Playback was left running.')
        return redirect(url_for("main.overlay_config"))
    else:
        monitors_cfg = cfg.get("displays", {})
        inventory = detect_monitors_extended()
        return render_template(
            "overlay.html",
            theme=cfg.get("theme", "dark"),
            monitors=monitors_cfg,
            overlay_defaults=cfg.get('overlay', {}),
            crt_limits=CRT_OVERLAY_LIMITS,
            crt_effects={key: CRT_OVERLAY_TOGGLES[key] for key in CRT_TIMED_EFFECTS},
            crt_timers={name: crt_timer_settings(display.get('overlay', cfg.get('overlay', {})))
                        for name, display in monitors_cfg.items()},
            crt_max_timers=CRT_MAX_TIMERS,
            preview_geometry={name: clock_preview_geometry(display, name, inventory.get(name, {}))
                              for name, display in monitors_cfg.items()},
            overlay_clock=scheduling.device_clock(),
        )


@main_bp.route('/overlay_preview/<display>')
def overlay_preview_frame(display):
    from io import BytesIO
    from echoview.overlay_preview import request_frame, PreviewUnavailable
    if display not in load_config().get('displays', {}):
        return 'Unknown display', 404
    try:
        frame = request_frame(state_directory(VIEWER_HOME) / 'overlay-preview', display)
        response = send_file(BytesIO(frame), mimetype='image/jpeg', max_age=0)
    except (OSError, PreviewUnavailable):
        response = jsonify(error='Preview unavailable')
        response.status_code = 503
    response.headers['Cache-Control'] = 'no-store'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response

@main_bp.route("/display/presentation", methods=["POST"])
def configure_presentation():
    cfg = load_config()
    name = request.form.get("display", "")
    if name not in cfg.get("displays", {}):
        return "Unknown display.", 400
    display = cfg["displays"][name]
    old = safe_area_settings(display.get("safe_area", {}))
    try:
        margins = safe_area_settings({edge: request.form.get("safe_" + edge, old.get(edge, 0)) for edge in EDGES}, strict=True)
    except ValueError as exc:
        return str(exc), 400
    display.update(safe_area=margins)
    save_config(cfg)
    try:
        subprocess.run(["sudo", "systemctl", "restart", "echoview.service"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        flash("Safe-area settings saved.")
    except (OSError, subprocess.SubprocessError):
        flash("Presentation settings saved; restart the viewer to apply them.")
    return redirect(url_for("main.index"))


@main_bp.route("/display/output", methods=["POST"])
def configure_output():
    cfg = load_config()
    name = request.form.get("display", "")
    if name not in cfg.get("displays", {}):
        return "Unknown display.", 400
    selection = request.form.get("output_mode", "auto")
    aspect = request.form.get("display_aspect", "auto")
    if aspect not in DISPLAY_ASPECTS:
        return "Invalid physical display aspect ratio.", 400
    try:
        apply_output_mode(name, selection)
    except ValueError as exc:
        return str(exc), 400
    except RuntimeError as exc:
        return str(exc), 503
    cfg["displays"][name]["output_mode"] = selection
    cfg["displays"][name]["display_aspect"] = aspect
    save_config(cfg)
    try:
        subprocess.run(["sudo", "systemctl", "restart", "echoview.service"], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        flash("Display mode applied and settings saved.")
    except (OSError, subprocess.SubprocessError):
        flash("Display mode applied and settings saved; restart the viewer to use the new aspect setting.")
    return redirect(url_for("main.index"))


@main_bp.route("/", methods=["GET", "POST"])
def index():
    cfg = deepcopy(load_config())

    # Re-detect extended monitors, just to show their current resolution
    ext_mons = detect_monitors_extended()
    if "displays" not in cfg:
        cfg["displays"] = {}

    if reconcile_displays(cfg, ext_mons):
        save_config(cfg)

    if request.method == "POST":
        action = request.form.get("action", "")
        if action == "update_displays":
            previous = deepcopy(cfg)
            # Update display modes, categories, etc.
            for dname in cfg["displays"]:
                pre = dname + "_"
                if pre + "mode" not in request.form:
                    continue
                dcfg = cfg["displays"][dname]
                new_mode = request.form.get(pre + "mode", dcfg["mode"])
                if new_mode == 'scheduled':
                    try:
                        entries = json.loads(request.form.get(pre + 'schedule', json.dumps(dcfg.get('schedule', []))))
                        dcfg['schedule'] = scheduling.normalize_schedule(entries)
                    except (TypeError, ValueError) as exc:
                        return f'Cannot save schedule: {exc}', 400
                new_interval_s = request.form.get(pre + "image_interval", str(dcfg["image_interval"]))
                new_cat = request.form.get(pre + "image_category", dcfg["image_category"])
                if is_ignored_folder(new_cat):
                    new_cat = ""
                aspect_filter = request.form.get(pre + "aspect_filter", dcfg.get("aspect_filter", "any"))
                if aspect_filter not in ("any", "square", "landscape", "portrait"):
                    aspect_filter = "any"
                shuffle_val = request.form.get(pre + "shuffle_mode", "no")
                new_spec = request.form.get(pre + "specific_image", dcfg["specific_image"])
                rotate_str = request.form.get(pre + "rotate", "0")
                mixed_str = request.form.get(pre + "mixed_order", json.dumps(dcfg.get('mixed_folders', [])))
                try:
                    mixed_list = parse_folder_order(mixed_str)
                except ValueError as exc:
                    return str(exc), 400
                new_vid_cat = request.form.get(pre + "video_category", dcfg.get("video_category", ""))
                if is_ignored_folder(new_vid_cat):
                    new_vid_cat = ""
                shuffle_videos_val = request.form.get(pre + "shuffle_videos", "no")
                video_mute_val = request.form.get(pre + "video_mute")
                video_vol_str = request.form.get(pre + "video_volume", str(dcfg.get("video_volume", 100)))
                video_play_to_end_val = request.form.get(pre + "video_play_to_end")
                video_max_str = request.form.get(pre + "video_max_seconds", str(dcfg.get("video_max_seconds", 120)))

                try:
                    new_interval = int(new_interval_s)
                except:
                    new_interval = dcfg["image_interval"]
                if new_mode == 'scheduled' and not 1 <= new_interval <= 86400:
                    return 'Scheduled image interval must be between 1 and 86400 seconds.', 400
                jitter_range = request.form.get(pre + "image_jitter_seconds")
                if jitter_range is not None:
                    try:
                        jitter_seconds = int(jitter_range)
                    except ValueError:
                        jitter_seconds = -1
                    if not 0 <= jitter_seconds <= 86400:
                        return 'Jitter range must be a whole number from 0 to 86400 seconds.', 400
                    dcfg["image_jitter_seconds"] = jitter_seconds
                jitter_enabled = request.form.get(pre + "image_jitter_enabled")
                if request.form.get(pre + "image_jitter_present") or jitter_enabled is not None:
                    dcfg["image_jitter_enabled"] = jitter_enabled == "yes"
                try:
                    new_rotate = int(rotate_str)
                except:
                    new_rotate = 0

                old_url = dcfg.get("web_url", "").strip()
                new_url = request.form.get(pre + "web_url", dcfg.get("web_url", ""))

                dcfg["mode"] = new_mode
                dcfg["image_interval"] = new_interval
                dcfg["image_category"] = new_cat
                dcfg["shuffle_mode"] = (shuffle_val == "yes")
                dcfg["specific_image"] = new_spec
                dcfg["rotate"] = new_rotate
                dcfg["aspect_filter"] = aspect_filter
                dcfg["web_url"] = new_url
                dcfg["web_use_external_browser"] = True if request.form.get(pre + "web_use_external_browser") else False
                dcfg["youtube_autoplay"] = True if request.form.get(pre + "youtube_autoplay") else False
                dcfg["youtube_mute"] = True if request.form.get(pre + "youtube_mute") else False
                dcfg["youtube_captions"] = True if request.form.get(pre + "youtube_captions") else False
                dcfg["youtube_quality"] = request.form.get(pre + "youtube_quality", dcfg.get("youtube_quality", "default")) or "default"

                url_stripped = new_url.strip()
                metadata_obj = None
                needs_refresh = url_stripped != old_url or not dcfg.get("embed_metadata")
                if needs_refresh:
                    if url_stripped:
                        try:
                            metadata_obj = embed_utils.classify_url(url_stripped)
                        except Exception as exc:  # pragma: no cover
                            log_message(f"Embed classification failed during save for {url_stripped}: {exc}")
                            metadata_obj = None
                    dcfg["embed_metadata"] = embed_utils.serialize_embed_metadata(metadata_obj)
                else:
                    metadata_obj = embed_utils.deserialize_embed_metadata(dcfg.get("embed_metadata"))

                if request.form.get(pre + "save_web"):
                    cfg.setdefault("saved_websites", [])
                    if url_stripped:
                        existing_entries = cfg["saved_websites"]
                        already_present = any(
                            (entry == url_stripped)
                            or (isinstance(entry, dict) and entry.get("url") == url_stripped)
                            for entry in existing_entries
                        )
                        if not already_present:
                            entry = {"url": url_stripped}
                            if metadata_obj:
                                entry.update({
                                    "title": metadata_obj.title,
                                    "provider": metadata_obj.provider,
                                    "embed_type": metadata_obj.embed_type,
                                    "metadata": embed_utils.serialize_embed_metadata(metadata_obj),
                                })
                            existing_entries.append(entry if entry.get("metadata") else url_stripped)

                # If Spotify, store extras
                if new_mode == "spotify":
                    layout = request.form.get(pre + 'spotify_layout', dcfg.get('spotify_layout', 'classic'))
                    if layout not in ('classic', 'album_card', 'poster'):
                        return 'Invalid Spotify layout.', 400
                    dcfg['spotify_layout'] = layout
                    background_mode = request.form.get(pre+'spotify_background_mode', dcfg.get('spotify_background_mode','black'))
                    if background_mode not in ('black','artwork','gradient','blurred'):
                        return 'Invalid Spotify background.', 400
                    try:
                        background_dim = int(request.form.get(pre+'spotify_background_dim',dcfg.get('spotify_background_dim',65)))
                    except (TypeError,ValueError):
                        return 'Background dimming must be an integer from 0 to 95.', 400
                    if not 0 <= background_dim <= 95:
                        return 'Background dimming must be an integer from 0 to 95.', 400
                    dcfg.update(spotify_background_mode=background_mode, spotify_background_dim=background_dim)
                    dcfg["fallback_mode"] = request.form.get(pre + "fallback_mode", dcfg.get("fallback_mode", "random_image"))
                    dcfg["spotify_show_song"] = True if request.form.get(pre + "spotify_show_song") else False
                    dcfg["spotify_show_artist"] = True if request.form.get(pre + "spotify_show_artist") else False
                    dcfg["spotify_show_album"] = True if request.form.get(pre + "spotify_show_album") else False
                    dcfg['spotify_show_device'] = bool(request.form.get(pre + 'spotify_show_device'))
                    if request.form.get(pre + 'spotify_previous_present'):
                        dcfg['spotify_show_previous'] = bool(request.form.get(pre + 'spotify_show_previous'))
                    try:
                        dcfg["spotify_font_size"] = int(request.form.get(pre + "spotify_font_size", "18"))
                    except:
                        dcfg["spotify_font_size"] = 18
                    dcfg["spotify_negative_font"] = True if request.form.get(pre + "spotify_negative_font") else False
                    dcfg["spotify_font_color"] = request.form.get(pre + "spotify_font_color", dcfg.get("spotify_font_color", "#FFFFFF"))
                    dcfg["spotify_info_position"] = request.form.get(pre + "spotify_info_position", dcfg.get("spotify_info_position", "bottom-center"))
                    # New: store the live progress bar option and its settings
                    dcfg["spotify_show_progress"] = True if request.form.get(pre + "spotify_show_progress") else False
                    if request.form.get(pre + 'spotify_time_present'):
                        dcfg['spotify_show_time'] = bool(request.form.get(pre + 'spotify_show_time'))
                    dcfg["spotify_smooth_progress"] = bool(request.form.get(pre + "spotify_smooth_progress"))
                    dcfg["spotify_progress_position"] = request.form.get(pre + "spotify_progress_position", dcfg.get("spotify_progress_position", "below_info"))
                    dcfg["spotify_progress_theme"] = request.form.get(pre + "spotify_progress_theme", dcfg.get("spotify_progress_theme", "default"))
                    try:
                        dcfg["spotify_progress_update_interval"] = int(request.form.get(pre + "spotify_progress_update_interval", dcfg.get("spotify_progress_update_interval", 200)))
                    except:
                        dcfg["spotify_progress_update_interval"] = 200

                if new_mode == "mixed":
                    dcfg["mixed_folders"] = mixed_list
                if new_mode == "videos":
                    old_video_category = dcfg.get("video_category", "")
                    dcfg["video_category"] = new_vid_cat
                    selected_video = request.form.get(pre + "specific_video", dcfg.get("specific_video", ""))
                    if (new_vid_cat != old_video_category
                            and request.form.get(pre + 'specific_video_folder') != new_vid_cat):
                        selected_video = ''
                    if selected_video and (os.path.basename(selected_video) != selected_video
                                           or not selected_video.lower().endswith((".mp4", ".mov", ".avi", ".mkv", ".webm"))):
                        return 'Invalid video selection.', 400
                    dcfg["specific_video"] = selected_video
                    dcfg["shuffle_videos"] = (shuffle_videos_val == "yes")
                if new_mode in ('videos', 'scheduled'):
                    dcfg["video_mute"] = True if video_mute_val else False
                    try:
                        dcfg["video_volume"] = int(video_vol_str)
                    except:
                        dcfg["video_volume"] = dcfg.get("video_volume", 100)
                    dcfg["video_play_to_end"] = True if video_play_to_end_val else False
                    try:
                        dcfg["video_max_seconds"] = int(video_max_str)
                    except:
                        dcfg["video_max_seconds"] = dcfg.get("video_max_seconds", 120)
            if cfg == previous:
                flash('No changes to apply. Playback was left running.')
            else:
                result, status = _save_display_settings(cfg, previous)
                flash(result['message'])
            return redirect(url_for("main.index"))

    # Navigation must not scan every NAS folder or inspect media headers.
    # Specific-image choices load separately when their section is opened.
    subfolders = get_subfolders()
    cpu, mem_line, temp, disk_line = "…", "…", "…", "…"
    load1 = 0
    host = get_hostname()
    ipaddr = get_ip_address()
    model = get_pi_model()
    theme = cfg.get("theme", "dark")

    sub_info_line = ""

    spotify_status = cached_status(cfg.get("spotify", {}), SPOTIFY_CACHE_PATH)

    final_monitors = {}
    for name in cfg["displays"]:
        monitor = ext_mons.get(name, {})
        final_monitors[name] = {
            "resolution": monitor.get("current_mode") or "Unknown",
            "refresh": monitor.get("current_rate"),
            "connected": monitor.get("connected", False), "active": monitor.get("active", False),
            "available_modes": mode_choices(monitor), "model_name": monitor.get("model") or "Unknown",
            "kind": monitor.get("kind", "unknown"),
        }

    return render_template(
        "index.html",
        cfg=cfg,
        schedule_clock=scheduling.device_clock(),
        subfolders=subfolders,
        cpu=cpu,
        mem_line=mem_line,
        load1=round(load1, 2),
        temp=temp,
        disk_usage=disk_line,
        host=host,
        ipaddr=ipaddr,
        model=model,
        theme=theme,
        version=APP_VERSION,
        sub_info_line=sub_info_line,
        monitors=final_monitors,
        display_aspects=DISPLAY_ASPECTS,
        spotify_status=spotify_status
    )


def _update_response(reboot=False):
    from echoview.updates import update, UpdateError
    try:
        if request.accept_mimetypes.best == 'application/json':
            from echoview.update_jobs import start
            state = start(VIEWER_HOME, selected_branch(load_config(), UPDATE_BRANCH),
                          CONFIG_PATH, SPOTIFY_CACHE_PATH, reboot=reboot)
            return jsonify(state), 202
        update(VIEWER_HOME, selected_branch(load_config(), UPDATE_BRANCH), CONFIG_PATH, SPOTIFY_CACHE_PATH, reboot=reboot)
    except UpdateError as exc:
        log_message(str(exc))
        if request.accept_mimetypes.best == 'application/json':
            return jsonify(error=str(exc)), 409
        return render_template("maintenance.html", message=str(exc), pending=False), 500
    message = ("Installation completed. Reboot requested; wait for the device to return."
               if reboot else "Installation completed and viewer is active. Controller restart queued.")
    return render_template("maintenance.html", message=message, pending=True), 202


@main_bp.route("/update_app", methods=["POST"])
def update_app():
    return _update_response()


@main_bp.route("/full_update", methods=["POST"])
def full_update():
    return _update_response(reboot=True)


@main_bp.route("/restart_services", methods=["POST"])
def restart_services():
    from echoview.updates import restart_services as restart, UpdateError
    try:
        restart()
    except UpdateError as exc:
        return render_template("maintenance.html", message=str(exc), pending=False), 500
    return render_template("maintenance.html", message="Viewer is active. Controller restart queued.", pending=True), 202


@main_bp.route("/update_branches", methods=["GET"])
def update_branches():
    branch = selected_branch(load_config(), UPDATE_BRANCH)
    return jsonify(branch_options(VIEWER_HOME, branch, remote=True))


@main_bp.route('/update_status', methods=['GET'])
def update_status():
    from echoview.update_jobs import status
    response = jsonify(**status(VIEWER_HOME), version=APP_VERSION)
    response.headers['Cache-Control'] = 'no-store'
    return response


@main_bp.route('/check_update', methods=['POST'])
def check_update():
    from echoview.update_jobs import check_release
    from echoview.updates import UpdateError
    try:
        result = check_release(VIEWER_HOME, selected_branch(load_config(), UPDATE_BRANCH))
    except UpdateError as exc:
        return jsonify(error=str(exc)), 503
    return jsonify(result)
