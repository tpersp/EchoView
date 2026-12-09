from collections import Counter
import random
from echoview import playlist
from echoview.playlist import reshuffle_cycle


def test_each_pass_contains_every_item_once_and_boundaries_do_not_repeat():
    paths=[f'folder-{i//100}/gif-{i}.gif' for i in range(300)]
    expected=Counter(paths);rng=random.Random(42);previous=None;orders=[]
    for _ in range(20):
        reshuffle_cycle(paths,previous,rng)
        assert Counter(paths)==expected
        assert paths[0]!=previous
        orders.append(tuple(paths))
        previous=paths[-1]
    assert len(set(orders))==20


def test_boundary_collision_is_corrected_without_dropping_items():
    class Forced:
        def shuffle(self,paths):paths[:]=['last','first','middle']
        def choice(self,values):return values[-1]
    paths=['first','middle','last']
    reshuffle_cycle(paths,'last',Forced())
    assert paths==['middle','first','last']


def test_empty_singleton_and_duplicate_only_lists_are_safe():
    for paths in ([],['one'],['one','one']):
        before=list(paths);reshuffle_cycle(paths,'one',random.Random(1))
        assert paths==before


def test_image_delay_uses_fixed_interval_until_jitter_is_enabled(monkeypatch):
    def unexpected_draw(*args):
        raise AssertionError("Fixed timing should not draw a random offset")

    monkeypatch.setattr(playlist.random, "randint", unexpected_draw)
    assert playlist.image_delay_ms({"image_interval": 15, "image_jitter_seconds": 3}) == 15000


def test_jitter_samples_both_ends_and_preserves_a_one_second_minimum(monkeypatch):
    settings = {"image_interval": 15, "image_jitter_enabled": True, "image_jitter_seconds": 3}
    monkeypatch.setattr(playlist.random, "randint", lambda low, high: low)
    assert playlist.image_delay_ms(settings) == 12000
    settings["image_interval"] = 2
    assert playlist.image_delay_ms(settings) == 1000
    monkeypatch.setattr(playlist.random, "randint", lambda low, high: high)
    assert playlist.image_delay_ms(settings) == 3000
    settings["image_interval"] = 15
    assert playlist.image_delay_ms(settings) == 18000
