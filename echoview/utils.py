#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import json
import subprocess
import requests
import random
import psutil
import shutil
import tempfile
from functools import lru_cache
from echoview.presentation import RESOURCE_PROFILES

from echoview.config import (
    APP_VERSION,
    VIEWER_HOME,
    IMAGE_DIR,
    CONFIG_PATH,
    LOG_PATH,
    WEB_BG,
)

ASPECT_LABELS = {
    "square": 1.0,
    "landscape": 16.0 / 9.0,
    "portrait": 9.0 / 16.0,
}

def is_ignored_folder(name: str) -> bool:
    """Return True when the folder should be hidden/ignored (leading underscore)."""
    if not name:
        return False
    base = os.path.basename(str(name))
    return base.startswith("_")


def _classify_ratio(ratio: float) -> str:
    """
    Return the closest aspect bucket among square, landscape, portrait.
    When ratio is zero/invalid, return "unknown".
    """
    if ratio <= 0:
        return "unknown"
    best = None
    best_diff = 1e9
    for label, target in ASPECT_LABELS.items():
        diff = abs(ratio - target)
        if diff < best_diff:
            best_diff = diff
            best = label
    return best or "unknown"


def _video_dimensions_ffprobe(path: str) -> tuple[int, int] | tuple[()]:
    """Use ffprobe (if available) to fetch video width/height."""
    if not shutil.which("ffprobe"):
        return ()
    try:
        out = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=s=x:p=0",
                path,
            ],
            timeout=5,
        ).decode().strip()
        if "x" in out:
            w_str, h_str = out.split("x", 1)
            return int(w_str), int(h_str)
    except Exception:
        return ()
    return ()


def media_aspect_label(path: str) -> str:
    """Classify media, reusing metadata only while the file is unchanged."""
    path = os.path.abspath(os.fspath(path))
    try:
        stat = os.stat(path)
    except OSError:
        return "unknown"
    return _cached_media_aspect_label(
        path, stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns,
        stat.st_ctime_ns,
    )


@lru_cache(maxsize=2048)
def _cached_media_aspect_label(path, device, inode, size, mtime_ns, ctime_ns):
    """
    Return "square", "landscape", "portrait", or "unknown" for a media file.
    Images/GIFs are inspected with Pillow; videos use ffprobe when available.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext in (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp"):
        try:
            from PIL import Image  # Lazy import to avoid overhead during module load

            with Image.open(path) as img:
                w, h = img.size
        except Exception:
            return "unknown"
    elif ext in (".mp4", ".mov", ".avi", ".mkv", ".webm"):
        dims = _video_dimensions_ffprobe(path)
        if not dims:
            return "unknown"
        w, h = dims
    else:
        return "unknown"

    if w <= 0 or h <= 0:
        return "unknown"
    ratio = float(w) / float(h)
    return _classify_ratio(ratio)

def init_config():
    if not os.path.exists(CONFIG_PATH):
        default_cfg = {
            "theme": "dark",
            "resource_profile": "standard",
            # displays dictionary for multi-display logic
            "displays": {
                "Display0": {
                    "mode": "random_image",
                    "fallback_mode": "random_image",   # <-- New fallback mode default
                    "image_interval": 60,
                    "image_jitter_enabled": False,
                    "image_jitter_seconds": 3,
                    "image_category": "",
                    "specific_image": "",
                    "shuffle_mode": False,
                    "mixed_folders": [],
                    "rotate": 0,
                    "web_url": "",
                    "web_use_external_browser": False,
                    "embed_metadata": None,
                    "youtube_autoplay": True,
                    "youtube_mute": True,
                    "youtube_captions": False,
                    "youtube_quality": "default",
                    "spotify_info_position": "bottom-center",
                    "spotify_show_progress": False,
                    "spotify_progress_position": "bottom-center",   # New: progress bar location setting
                    "spotify_progress_theme": "dark",         # New: progress bar theme option
                    "spotify_progress_update_interval": 200,       # New: update interval in ms
                    "spotify_font_color": "#FFFFFF",
                    "video_category": "",
                    "specific_video": "",
                    "schedule": [],
                    "shuffle_videos": False,
                    "video_mute": True,
                    "video_volume": 100,
                    "video_play_to_end": True,
                    "video_max_seconds": 120,
                    "aspect_filter": "any",
                    "output_mode": "auto",
                    "display_aspect": "auto",
                    "safe_area": {"left": 0, "right": 0, "top": 0, "bottom": 0},
                }
            },
            "overlay": {
                "overlay_enabled": True,       # Changed from False so overlay is always on
                "clock_enabled": False,        # Off by default
                "crt_rolling_line": False,
                "crt_distortion": False,
                "crt_sync_twitch": False,
                "crt_scanlines": False,
                "crt_signal_dropout": False,
                "background_enabled": False,   # Off by default
                "font_color": "#FFFFFF",
                "bg_color": "#000000",
                "bg_opacity": 0.4,
                "offset_x": 20,
                "offset_y": 20,
                "overlay_width": 300,
                "overlay_height": 150,
                "clock_font_size": 26,
                "clock_position": "top-center",
                "layout_style": "stacked",
                "padding_x": 8,
                "padding_y": 6,
                "monitor_selection": "All"
            },
            "gui": {
                "background_blur_radius": 20,
                "background_scale_percent": 100,
                "foreground_scale_percent": 100
            },
            "cache_capacity": 15,
            "preload_count": 1,
            # Persist a list of websites visited in web page mode.  When a
            # new URL is entered for a display it will be appended here.  The
            # UI uses a datalist to offer these as suggestions, making it
            # easier to switch back to previously viewed pages.
            "saved_websites": [],
            "spotify": {
                "client_id": "",
                "client_secret": "",
                "redirect_uri": "",
                "scope": "user-read-currently-playing user-read-playback-state"
            }
        }
        save_config(default_cfg)
    try:
        with open(CONFIG_PATH, "r") as f:
            cfg = json.load(f)
    except Exception:
        return


def load_config():
    if not os.path.exists(CONFIG_PATH):
        init_config()
    with open(CONFIG_PATH, "r") as f:
        cfg = json.load(f)
    if upgrade_config(cfg):
        save_config(cfg)
    return cfg

def save_config(cfg):
    """Publish a complete config so readers never see a partially written file."""
    directory = os.path.dirname(os.path.abspath(CONFIG_PATH))
    os.makedirs(directory, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=directory,
            prefix=".viewerconfig-", suffix=".tmp", delete=False,
        ) as f:
            temp_path = f.name
            json.dump(cfg, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, CONFIG_PATH)
    finally:
        if temp_path is not None and os.path.exists(temp_path):
            os.unlink(temp_path)

def log_message(msg):
    from echoview.log_store import append_log
    append_log(LOG_PATH,msg)
    print(msg)

def get_system_stats():
    cpu = psutil.cpu_percent(interval=0.4)
    mem = psutil.virtual_memory()
    mem_used_mb = (mem.total - mem.available) / (1024 * 1024)
    mem_total_mb = mem.total / (1024 * 1024)
    load1 = 0
    try:
        load1 = os.getloadavg()[0]
    except:
        pass
    temp = "N/A"
    try:
        out = subprocess.check_output(["vcgencmd", "measure_temp"]).decode().strip()
        temp = out.removeprefix("temp=").replace("'C", "°C")
    except:
        pass
    return (cpu, mem_used_mb, mem_total_mb, load1, temp)

def get_storage_stats(path=IMAGE_DIR):
    """Return used and total bytes for the given path."""
    try:
        usage = shutil.disk_usage(path)
        return usage.used, usage.total
    except Exception:
        return 0, 0

def format_bytes(num_bytes):
    """Return human readable string like 1.2GB given bytes."""
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(num_bytes)
    for unit in units:
        if size < 1024.0:
            return f"{size:.1f}{unit}"
        size /= 1024.0
    return f"{size:.1f}PB"

def get_hostname():
    try:
        return subprocess.check_output(["hostname"]).decode().strip()
    except:
        return "UnknownHost"

def get_ip_address():
    try:
        out = subprocess.check_output(["hostname", "-I"]).decode().strip()
        ips = out.split()
        for ip in ips:
            if not ip.startswith("127."):
                return ip
        return "Unknown"
    except:
        return "Unknown"

def get_pi_model():
    path = "/proc/device-tree/model"
    if os.path.exists(path):
        with open(path, "r") as f:
            return f.read().strip()
    return "Unknown Model"

def get_subfolders():
    """Return a sorted list of subfolders inside IMAGE_DIR."""
    try:
        with os.scandir(IMAGE_DIR) as entries:
            folders = [entry.name for entry in entries
                       if not is_ignored_folder(entry.name) and entry.is_dir()]
        folders.sort(key=lambda x: x.lower())
        return folders
    except Exception:
        return []

def count_files_in_folder(folder_path):
    if not os.path.isdir(folder_path) or is_ignored_folder(folder_path):
        return 0
    cnt = 0
    valid_ext = (
        ".png", ".jpg", ".jpeg", ".gif",
        ".mp4", ".mov", ".avi", ".mkv", ".webm"
    )
    for f in os.listdir(folder_path):
        if f.lower().endswith(valid_ext):
            cnt += 1
    return cnt


def upgrade_config(cfg):
    """
    Ensure newer configuration keys exist when loading viewerconfig.json from
    earlier EchoView releases.
    """
    changed = False
    displays = cfg.get("displays", {})
    if cfg.get("resource_profile") not in RESOURCE_PROFILES:
        cfg["resource_profile"] = "pi3" if any(d.get("resource_profile") == "pi3" for d in displays.values()) else "standard"
        changed = True
    for dcfg in displays.values():
        if "safe_area" not in dcfg:
            dcfg["safe_area"] = {"left": 0, "right": 0, "top": 0, "bottom": 0}
            changed = True
        if "resource_profile" in dcfg:
            del dcfg["resource_profile"]
            changed = True
        # Legacy chosen_mode was display-only; never activate it on upgrade.
        for key in ("output_mode", "display_aspect"):
            if key not in dcfg:
                dcfg[key] = "auto"
                changed = True
        if "embed_metadata" not in dcfg:
            dcfg["embed_metadata"] = None
            changed = True
        if "web_use_external_browser" not in dcfg:
            dcfg["web_use_external_browser"] = False
            changed = True
        if "youtube_autoplay" not in dcfg:
            dcfg["youtube_autoplay"] = True
            changed = True
        if "youtube_mute" not in dcfg:
            dcfg["youtube_mute"] = True
            changed = True
        if "youtube_captions" not in dcfg:
            dcfg["youtube_captions"] = False
            changed = True
        if "youtube_quality" not in dcfg:
            dcfg["youtube_quality"] = "default"
            changed = True
        if "aspect_filter" not in dcfg:
            dcfg["aspect_filter"] = "any"
            changed = True
        if "specific_video" not in dcfg:
            dcfg["specific_video"] = ""
            changed = True
        if "schedule" not in dcfg:
            dcfg["schedule"] = []
            changed = True
    return changed
