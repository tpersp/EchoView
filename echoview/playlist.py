"""In-memory slideshow timing and shuffle cycles."""
import random

from echoview.presentation import bounded_int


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
