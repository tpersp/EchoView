"""Local media discovery and slideshow rotation."""
from collections import Counter
import os
import random
import stat

from echoview.presentation import bounded_int

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif")
VIDEO_EXTENSIONS = (".mp4", ".mov", ".avi", ".mkv", ".webm")
MEDIA_REFRESH_MS = 60_000


def scan_media_folder(folder, extensions):
    """List matching names in playback order, allowing callers to handle I/O errors."""
    return [os.path.join(folder, name) for name in sorted(os.listdir(folder))
            if name.lower().endswith(extensions)]


def scan_media_refresh(folders, extensions, specific, previous, aspect, known_aspects, classify):
    """Scan selected locations, keeping the previous entries for unavailable folders."""
    paths = []
    aspects = {}
    for folder in folders:
        try:
            if specific:
                path = os.path.join(folder, specific)
                try:
                    candidates = [path] if stat.S_ISREG(os.stat(path).st_mode) else []
                except FileNotFoundError:
                    # Preserve the last entry if its folder is also gone or unmounted.
                    os.stat(os.path.dirname(path))
                    candidates = []
            else:
                candidates = scan_media_folder(folder, extensions)
        except OSError:
            paths.extend(path for path in previous
                         if path == os.path.join(folder, specific) or os.path.dirname(path) == folder)
            aspects.update((path, label) for path, label in known_aspects.items()
                           if os.path.dirname(path) == folder)
            continue
        if aspect in ("", "any", None):
            paths.extend(candidates)
            continue
        for path in candidates:
            label = known_aspects.get(path) or classify(path)
            if label != "unknown":
                aspects[path] = label
            if label == aspect:
                paths.append(path)
    return paths, aspects


def refresh_rotation(paths, next_index, discovered, current, shuffle):
    """Return the updated rotation and the index of the next item to play."""
    if not discovered:
        return [], 0
    if not shuffle:
        positions = {path: index for index, path in enumerate(discovered)}
        if current in positions:
            return discovered, (positions[current] + 1) % len(discovered)
        next_path = next((path for path in paths[next_index:] if path in positions), None)
        return discovered, positions.get(next_path, 0)

    remaining = Counter(discovered)
    kept = []
    played = 0
    for index, path in enumerate(paths):
        if remaining[path] > 0:
            remaining[path] -= 1
            kept.append(path)
            played += index < next_index
    added = list(remaining.elements())
    random.shuffle(added)
    updated = kept + added
    if played == len(updated):
        reshuffle_cycle(updated, current)
        played = 0
    elif played == 0 and len(updated) > 1 and updated[0] == current:
        # A removal can undo the no-repeat guarantee at a shuffle boundary.
        index = next((index for index, path in enumerate(updated) if path != current), None)
        if index is not None:
            updated[0], updated[index] = updated[index], updated[0]
    return updated, played


def image_delay_ms(settings):
    interval = bounded_int(settings.get("image_interval"), 60, 1, 86400)
    if not settings.get("image_jitter_enabled"):
        return interval * 1000
    requested = bounded_int(settings.get("image_jitter_seconds"), 3, 0, 86400)
    # Keep both ends equally far from the base interval and allow at least one second.
    spread_ms = min(requested, interval - 1) * 1000
    return interval * 1000 + random.randint(-spread_ms, spread_ms)


def reshuffle_cycle(paths, previous, rng=random):
    """Prepare a complete new pass without repeating the item just selected."""
    if len(paths)<2:return
    rng.shuffle(paths)
    if paths[0]==previous:
        alternatives=[index for index,path in enumerate(paths) if path!=previous]
        if alternatives:
            index=rng.choice(alternatives)
            paths[0],paths[index]=paths[index],paths[0]
