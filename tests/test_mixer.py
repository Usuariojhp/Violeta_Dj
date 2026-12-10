"""Tests del crossfade, normalizacion y beatmatch del mixer."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dj_mixer  # noqa: E402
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
        self.gain_db = 0.0
        self.pct = 0.0
        self.speed = 1.0
        self.current_file = None
        self.track_info = None
        self.bass_calls = []
        self.vol_history = []
        self.start_arg = 0.0

    def is_idle(self):
        return self.idle

    def set_volume(self, vol):
        self.volume = vol
        self.vol_history.append(vol)

    def set_speed(self, value):
        self.speed = value

    def set_bass_cut(self, db=0.0):
        self.bass_calls.append(db)

    def load(self, path, start_paused=False, start=0.0):
        self.loaded = path
        self.current_file = path
        self.start_arg = start
        self.idle = False

    def stop(self):
        self.stopped = True

    def get_time_pos(self):
        return 30.0


def _fake_mixer():
    mixer = DJMixer.__new__(DJMixer)
    mixer.deck_a = _FakeDeck()
    mixer.deck_b = _FakeDeck()
    mixer.active_deck = None
    mixer.current_track = None
    mixer.master_volume = 100.0
    mixer.fade_lock = threading.Lock()
    mixer.fade_token = 0
    mixer.mix_mode = 'beat'
    return mixer


def test_set_volume_es_volumen_maestro():
    mixer = _fake_mixer()
    mixer.set_volume(90)
    assert mixer.master_volume == 90.0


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


def test_normalizacion_aplica_ganancia():
    mixer = _fake_mixer()
    mixer.deck_a.gain_db = -6.0
    assert abs(mixer._level(1.0, mixer.deck_a) - 50.12) < 0.1
    mixer.deck_a.gain_db = 0.0
    assert mixer._level(0.5, mixer.deck_a) == 50.0


def test_bass_swap_pasa_los_graves():
    mixer = _fake_mixer()
    mixer.play_track({'path': '/a.mp3'}, crossfade_sec=0)
    mixer.deck_a.bass_calls.clear()
    mixer.play_track({'path': '/b.mp3'}, crossfade_sec=0.2)
    assert mixer.deck_b.bass_calls[0] == -18.0  # entra sin graves
    time.sleep(0.35)  # 10 pasos x 0.02 s
    assert -18.0 in mixer.deck_a.bass_calls  # el saliente los pierde
    assert mixer.deck_b.bass_calls[-1] == 0.0  # el entrante los recupera
    assert mixer.deck_a.stopped is True


def test_reencadenar_fade_no_hace_picos():
    mixer = _fake_mixer()
    mixer.play_track({'path': '/a.mp3'}, crossfade_sec=0)
    mixer.play_track({'path': '/b.mp3'}, crossfade_sec=1.0)
    time.sleep(0.25)
    pct_b = mixer.deck_b.pct
    assert 0.1 < pct_b < 0.7
    mixer.play_track({'path': '/c.mp3'}, crossfade_sec=1.0)
    time.sleep(0.15)
    # B era la entrante a medio fade: no debe saltar a volumen pleno.
    assert max(mixer.deck_b.vol_history[-3:]) < 60
    assert mixer.deck_b.pct < pct_b + 0.05


def test_sync_plan_empareja_bpm(monkeypatch):
    def fake_peek(path):
        if path == '/vieja.mp3':
            return {'bpm': 126.0, 'offset': 0.5}
        if path == '/nueva.mp3':
            return {'bpm': 120.0, 'offset': 0.25}
        return None

    monkeypatch.setattr(dj_mixer.beatdetect, 'peek', fake_peek)
    mixer = _fake_mixer()
    old = mixer.deck_a
    old.track_info = {'path': '/vieja.mp3'}
    old.speed = 1.0
    ratio, start = mixer.sync_plan(old, '/nueva.mp3')
    assert abs(ratio - (126.0 / 120.0)) < 1e-9
    assert 0.25 <= start <= 0.25 + 60.0 / 120.0


def test_sync_plan_no_salta_la_intro(monkeypatch):
    monkeypatch.setattr(dj_mixer.beatdetect, 'peek', lambda path: {
        '/vieja.mp3': {'bpm': 120.0, 'offset': 37.94},
        '/nueva.mp3': {'bpm': 120.0, 'offset': 58.62},
    }.get(path))
    mixer = _fake_mixer()
    old = mixer.deck_a
    old.track_info = {'path': '/vieja.mp3'}
    ratio, start = mixer.sync_plan(old, '/nueva.mp3')
    assert ratio == 1.0
    assert 0.0 <= start <= 0.5 + 1e-9


def test_sync_plan_ignora_bpm_muy_distinto(monkeypatch):
    monkeypatch.setattr(dj_mixer.beatdetect, "peek", lambda path: {
        '/vieja.mp3': {'bpm': 90.0, 'offset': 0.0},
        '/nueva.mp3': {'bpm': 160.0, 'offset': 0.0},
    }.get(path))
    mixer = _fake_mixer()
    mixer.deck_a.track_info = {'path': '/vieja.mp3'}
    assert mixer.sync_plan(mixer.deck_a, '/nueva.mp3') == (1.0, 0.0)


def test_sync_plan_solo_en_modo_beat(monkeypatch):
    monkeypatch.setattr(dj_mixer.beatdetect, "peek", lambda path: {
        'bpm': 120.0, 'offset': 0.0})
    mixer = _fake_mixer()
    mixer.deck_a.track_info = {'path': '/vieja.mp3'}
    mixer.mix_mode = 'bass'
    assert mixer.sync_plan(mixer.deck_a, '/nueva.mp3') == (1.0, 0.0)
