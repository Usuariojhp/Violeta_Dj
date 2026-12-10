"""Tests del crossfade equal-power y el cambio instantaneo."""
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dj_mixer import DJMixer, crossfade_gains  # noqa: E402


def test_curvas_equal_power_extremos():
    assert crossfade_gains(0) == (1.0, 0.0)
    out, inc = crossfade_gains(1)
    assert abs(out) < 1e-9 and abs(inc - 1.0) < 1e-9


def test_curvas_equal_power_potencia_constante():
    for i in range(0, 101):
        out, inc = crossfade_gains(i / 100)
        assert abs(out * out + inc * inc - 1.0) < 1e-9


def test_curvas_recortan_fuera_de_rango():
    assert crossfade_gains(-0.5) == (1.0, 0.0)
    assert crossfade_gains(1.5)[1] == 1.0


class _FakeDeck:
    def __init__(self):
        self.volume = None
        self.loaded = None
        self.stopped = False
        self.idle = True

    def is_idle(self):
        return self.idle

    def set_volume(self, vol):
        self.volume = vol

    def load(self, path):
        self.loaded = path
        self.idle = False

    def stop(self):
        self.stopped = True


def _fake_mixer():
    mixer = DJMixer.__new__(DJMixer)
    mixer.deck_a = _FakeDeck()
    mixer.deck_b = _FakeDeck()
    mixer.active_deck = None
    mixer.current_track = None
    mixer.master_volume = 100.0
    mixer.fade_lock = threading.Lock()
    mixer.fade_token = 0
    return mixer


def test_crossfade_cero_cambia_al_instante():
    mixer = _fake_mixer()
    mixer.play_track({'path': '/a.mp3'}, crossfade_sec=0)
    assert mixer.active_deck is mixer.deck_a
    assert mixer.deck_a.volume == 100.0
    mixer.play_track({'path': '/b.mp3'}, crossfade_sec=0)
    assert mixer.active_deck is mixer.deck_b
    assert mixer.deck_b.loaded == '/b.mp3'
    assert mixer.deck_b.volume == 100.0
    assert mixer.deck_a.stopped is True
