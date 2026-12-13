"""Tests del crossfade, normalizacion y beatmatch del mixer."""
import math
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dj_mixer  # noqa: E402
from dj_mixer import DJMixer, MPVDeck, crossfade_gains  # noqa: E402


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
        self.master_db = 0.0
        self.pct = 0.0
        self.speed = 1.0
        self.current_file = None
        self.track_info = None
        self.bass_calls = []
        self.speed_calls = []
        self.vol_history = []
        self.start_arg = 0.0
        self.paused = False

    def refresh_af(self):
        self.af_refreshes = getattr(self, "af_refreshes", 0) + 1

    def is_idle(self):
        return self.idle

    def set_volume(self, vol):
        self.volume = vol
        self.vol_history.append(vol)

    def ramp_volume(self, vol, duration_sec=0.0, steps=1):
        self.volume = vol
        self.vol_history.append(vol)

    def set_speed(self, value):
        self.speed = value
        self.speed_calls.append(value)

    def set_bass_cut(self, db=0.0):
        self.bass_calls.append(db)

    def load(self, path, start_paused=False, start=0.0):
        self.loaded = path
        self.current_file = path
        self.start_arg = start
        self.paused = bool(start_paused)
        self.idle = False

    def pause(self, state=True):
        self.paused = bool(state)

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
    mixer.music_duck = 1.0
    mixer.voice_token = 0
    mixer.voice_lock = threading.Lock()
    mixer.mix_mode = 'beat'
    return mixer


class _FakeVoiceDeck:
    def __init__(self):
        self.volume = None
        self.loaded = None
        self.stopped = False

    def is_idle(self):
        return True

    def set_volume(self, vol):
        self.volume = vol

    def load(self, path, start_paused=False, start=0.0):
        self.loaded = path

    def stop(self):
        self.stopped = True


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


def test_ducking_baja_los_dos_decks_y_restaura():
    mixer = _fake_mixer()
    mixer.deck_voice = _FakeVoiceDeck()
    mixer.deck_a.idle = False
    mixer.deck_b.idle = False
    mixer.deck_a.pct = 1.0
    mixer.deck_b.pct = 1.0

    mixer.play_voice_with_ducking('/voz.mp3', duck_time=0.01, max_wait=0.1)

    # durante la locucion la musica queda muy baja...
    assert mixer.deck_a.vol_history[0] <= 16
    assert mixer.deck_b.vol_history[0] <= 16
    # ...y la voz suena por encima del maestro
    assert mixer.deck_voice.volume > 100
    # al terminar, todo vuelve a su nivel
    assert mixer.music_duck == 1.0
    assert mixer.deck_a.volume == 100.0
    assert mixer.deck_b.volume == 100.0
    assert mixer.ducking_active is False


def test_crossfade_respeta_el_ducking():
    mixer = _fake_mixer()
    mixer.music_duck = 0.15
    mixer._apply(mixer.deck_a, 1.0)
    assert mixer.deck_a.volume == 15.0
    mixer.music_duck = 1.0
    mixer._apply(mixer.deck_a, 1.0)
    assert mixer.deck_a.volume == 100.0


def test_level_del_deck_es_solo_el_fade():
    mixer = _fake_mixer()
    assert mixer._level(1.0) == 100.0
    assert mixer._level(0.5) == 50.0
    assert mixer._level(0.25) == 25.0


def test_ganancia_y_maestro_van_antes_del_limitador():
    deck = MPVDeck("A", "/tmp/no_existe.sock")
    deck.gain_db = -6.0
    deck.master_db = 20.0 * math.log10(1.5)     # maestro en 150
    graph = deck._af_graph()
    assert graph.startswith("lavfi=[volume=")
    assert graph.endswith(MPVDeck.LIMITER + "]")
    assert "bass" not in graph
    # con bass swap el filtro queda antes del limitador
    deck.bass_db = -18.0
    graph = deck._af_graph()
    assert "bass=g=-18.0" in graph
    assert graph.endswith(MPVDeck.LIMITER + "]")


def test_subir_el_maestro_no_pasa_del_100_en_el_deck():
    mixer = _fake_mixer()
    mixer.deck_a.idle = False
    mixer.deck_a.pct = 1.0
    mixer.set_master_volume(150)
    assert abs(mixer.deck_a.master_db - 3.5218) < 0.01
    assert mixer.deck_a.volume == 100.0      # el boost va en el filtro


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
            return {'bpm': 124.0, 'offset': 0.5}
        if path == '/nueva.mp3':
            return {'bpm': 120.0, 'offset': 0.25}
        return None

    monkeypatch.setattr(dj_mixer.beatdetect, 'peek', fake_peek)
    mixer = _fake_mixer()
    old = mixer.deck_a
    old.track_info = {'path': '/vieja.mp3'}
    old.speed = 1.0
    ratio, start = mixer.sync_plan(old, '/nueva.mp3')
    assert abs(ratio - (124.0 / 120.0)) < 1e-9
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


def test_mix_due_por_lookahead():
    status = {'playing': True, 'pos': 118.0, 'dur': 120.0}
    assert dj_mixer.mix_due(status, 3.0) is True
    assert dj_mixer.mix_due({'playing': True, 'pos': 60.0, 'dur': 120.0}, 3.0) is False
    assert dj_mixer.mix_due({'playing': False, 'pos': 118.0, 'dur': 120.0}, 3.0) is False
    assert dj_mixer.mix_due({'playing': True, 'pos': 4.0, 'dur': 8.0}, 3.0) is False


def test_mix_due_por_outro():
    status = {'playing': True, 'pos': 60.0, 'dur': 120.0}
    assert dj_mixer.mix_due(status, 3.0, outro_start=59.0) is True
    assert dj_mixer.mix_due(status, 3.0, outro_start=61.0) is False


def test_harmonic_crossfade_acorta_si_choca():
    old = {'camelot': '8B'}   # C mayor
    same = {'camelot': '8B'}
    clash = {'camelot': '3A'}
    assert dj_mixer.harmonic_crossfade(old, same, 8.0) == 8.0
    assert dj_mixer.harmonic_crossfade(old, clash, 8.0) == 3.0
    assert dj_mixer.harmonic_crossfade(old, clash, 2.0) == 2.0
    # sin datos no se toca
    assert dj_mixer.harmonic_crossfade({}, clash, 8.0) == 8.0
    assert dj_mixer.harmonic_crossfade(old, {}, 8.0) == 8.0


def test_sync_plan_entra_despues_de_la_intro(monkeypatch):
    monkeypatch.setattr(dj_mixer.beatdetect, 'peek', lambda path: {
        '/vieja.mp3': {'bpm': 120.0, 'offset': 37.94},
        '/nueva.mp3': {'bpm': 120.0, 'offset': 58.62, 'intro_end': 8.0},
    }.get(path))
    mixer = _fake_mixer()
    old = mixer.deck_a
    old.track_info = {'path': '/vieja.mp3'}
    ratio, start = mixer.sync_plan(old, '/nueva.mp3')
    assert ratio == 1.0
    # entra despues de la intro, como maximo un beat mas tarde
    assert 8.0 - 1e-9 <= start <= 8.5 + 1e-9


def test_tempo_vuelve_con_pitch_bend_lento(monkeypatch):
    monkeypatch.setattr(dj_mixer.beatdetect, "peek", lambda path: {
        "/a.mp3": {"bpm": 124.0, "offset": 0.0},
        "/b.mp3": {"bpm": 120.0, "offset": 0.0},
    }.get(path))
    mixer = _fake_mixer()
    mixer.SETTLE_SECS = 0.8
    mixer.SETTLE_STEP = 0.1
    mixer.play_track({"path": "/a.mp3"}, crossfade_sec=0)
    mixer.deck_a.idle = False
    mixer.deck_a.pct = 1.0
    mixer.play_track({"path": "/b.mp3"}, crossfade_sec=0.3)
    time.sleep(0.15)
    # durante el fundido el tempo NO se toca (antes saltaba a 1.0 al 90%)
    assert mixer.deck_b.speed_calls == [124.0 / 120.0]
    time.sleep(1.2)
    assert mixer.deck_b.speed == 1.0
    # vuelve en varios pasos pequenos, no en un salto seco
    assert len(mixer.deck_b.speed_calls) > 3
    assert mixer.deck_b.speed_calls[-1] == 1.0


def test_beatmatch_no_pasa_del_4_por_ciento(monkeypatch):
    monkeypatch.setattr(dj_mixer.beatdetect, "peek", lambda path: {
        "/vieja.mp3": {"bpm": 120.0, "offset": 0.0},
        "/lejos.mp3": {"bpm": 126.0, "offset": 0.0},
        "/cerca.mp3": {"bpm": 123.0, "offset": 0.0},
    }.get(path))
    mixer = _fake_mixer()
    mixer.deck_a.track_info = {"path": "/vieja.mp3"}

    assert mixer.sync_plan(mixer.deck_a, "/lejos.mp3") == (1.0, 0.0)
    assert mixer.sync_plan(mixer.deck_a, "/cerca.mp3")[0] == 120.0 / 123.0


def test_mix_due_cubre_todo_el_crossfade():
    assert dj_mixer.mix_due({"playing": True, "dur": 100.0, "pos": 92.0}, 8.0)
    assert not dj_mixer.mix_due({"playing": True, "dur": 100.0, "pos": 90.0}, 8.0)
    assert dj_mixer.mix_due({"playing": True, "dur": 100.0, "pos": 96.0}, 3.0)
    assert not dj_mixer.mix_due({"playing": True, "dur": 100.0, "pos": 95.0}, 3.0)


def test_fundido_se_acorta_si_queda_poca_musica():
    mixer = _fake_mixer()
    mixer.play_track({'path': '/a.mp3'}, crossfade_sec=0)
    mixer.deck_a.idle = False
    mixer.deck_a.pct = 1.0
    # Quedan 1.5 s de pista: un fundido de 8 s seguiria sobre silencio.
    mixer.deck_a.last_dur = 20.0
    mixer.deck_a.last_pos = 18.5
    mixer.play_track({'path': '/b.mp3'}, crossfade_sec=8.0)
    time.sleep(2.2)
    assert mixer.deck_b.pct == 1.0
    assert mixer.deck_a.stopped is True


def test_fundido_largo_sigue_en_curso_a_los_2s():
    mixer = _fake_mixer()
    mixer.play_track({'path': '/a.mp3'}, crossfade_sec=0)
    mixer.deck_a.idle = False
    mixer.deck_a.pct = 1.0
    mixer.deck_a.last_dur = 200.0
    mixer.deck_a.last_pos = 30.0
    mixer.play_track({'path': '/b.mp3'}, crossfade_sec=8.0)
    time.sleep(2.0)
    assert mixer.deck_b.pct < 0.5      # el fundido dura los 8 s pedidos
    assert mixer.deck_a.stopped is False
    mixer.fade_token += 1              # corta el hilo del test


def test_gain_no_se_aplica_a_mitad_de_pista(monkeypatch):
    mixer = _fake_mixer()
    deck = mixer.deck_a
    deck.current_file = "/tarde.mp3"
    deck.get_time_pos = lambda: 42.0
    monkeypatch.setattr(dj_mixer.loudness, "cached_gain_db", lambda p: None)
    monkeypatch.setattr(dj_mixer.loudness, "gain_db", lambda p: 5.0)
    mixer._attach_gain(deck, "/tarde.mp3")
    time.sleep(0.2)
    assert deck.gain_db == 0.0      # sin salto de volumen a mitad de cancion


def test_gain_se_aplica_si_la_pista_acaba_de_empezar(monkeypatch):
    mixer = _fake_mixer()
    deck = mixer.deck_a
    deck.current_file = "/temprano.mp3"
    deck.get_time_pos = lambda: 0.2
    monkeypatch.setattr(dj_mixer.loudness, "cached_gain_db", lambda p: None)
    monkeypatch.setattr(dj_mixer.loudness, "gain_db", lambda p: 5.0)
    mixer._attach_gain(deck, "/temprano.mp3")
    time.sleep(0.2)
    assert deck.gain_db == 5.0


def test_play_track_completa_clave_desde_la_cache(monkeypatch):
    import track_intel
    monkeypatch.setattr(dj_mixer.beatdetect, "prefetch", lambda p: None)
    monkeypatch.setattr(dj_mixer.loudness, "prefetch", lambda p: None)
    monkeypatch.setattr(track_intel, "prefetch_key", lambda p: None)
    monkeypatch.setattr(track_intel, "cached_key",
                        lambda p: {"key": "A minor", "camelot": "8A"}
                        if p == "/nueva.mp3" else None)
    mixer = _fake_mixer()
    mixer.play_track({"path": "/vieja.mp3"}, crossfade_sec=0)
    mixer.play_track({"path": "/nueva.mp3"}, crossfade_sec=0)
    assert mixer.deck_b.track_info["camelot"] == "8A"

    # una clave ya presente no se pisa
    mixer._fill_key({"path": "/nueva.mp3", "camelot": "8B"})


# --- entrada al beat y recuperacion de mpv ----------------------------------

def test_beat_phase_offset_correccion_mas_corta():
    # fases 0.9 vs 0.1: lo mas corto es retroceder 0.2 de beat (=0.1 s)
    assert abs(dj_mixer.beat_phase_offset(0.45, 0.0, 0.5, 0.05, 0.0, 0.5) + 0.1) < 1e-9
    # fases iguales: no hay nada que corregir
    assert dj_mixer.beat_phase_offset(10.0, 0.0, 0.5, 10.0, 0.0, 0.5) == 0.0
    # sin intervalo no se puede calcular
    assert dj_mixer.beat_phase_offset(1.0, 0.0, 0.0, 1.0, 0.0, 0.5) == 0.0


def test_start_on_beat_espera_la_fase(monkeypatch):
    monkeypatch.setattr(dj_mixer.beatdetect, 'peek',
                        lambda path: {'bpm': 120.0, 'offset': 0.0})
    mixer = _fake_mixer()
    old, new = mixer.deck_a, mixer.deck_b
    old.track_info = {'path': '/vieja.mp3'}
    old.speed = 1.0
    new.speed = 1.0
    # fase 0.4 al principio; luego 0.0, que es la fase de entrada pedida
    positions = iter([10.2, 10.0])
    old.get_time_pos = lambda: next(positions, 10.0)
    assert mixer._start_on_beat(old, new, '/nueva.mp3', 0.0,
                                mixer.fade_token) is True
    assert new.paused is False


def test_start_on_beat_sin_datos_despausa_ya(monkeypatch):
    monkeypatch.setattr(dj_mixer.beatdetect, 'peek', lambda path: None)
    mixer = _fake_mixer()
    new = mixer.deck_b
    new.paused = True
    assert mixer._start_on_beat(mixer.deck_a, new, '/nueva.mp3', 0.0,
                                mixer.fade_token) is True
    assert new.paused is False


def test_start_on_beat_aborta_si_otro_fade_manda(monkeypatch):
    monkeypatch.setattr(dj_mixer.beatdetect, 'peek',
                        lambda path: {'bpm': 120.0, 'offset': 0.0})
    mixer = _fake_mixer()
    old, new = mixer.deck_a, mixer.deck_b
    old.track_info = {'path': '/vieja.mp3'}
    new.paused = True
    mixer.fade_token = 7
    assert mixer._start_on_beat(old, new, '/nueva.mp3', 0.0, 6) is False
    assert new.paused is False


def test_reinicia_mpv_muerto_solo_una_vez():
    mixer = _fake_mixer()
    mixer._alive_lock = threading.Lock()
    mixer._alive_checked = 0.0
    mixer.ALIVE_CHECK_SECS = 60

    class _Muerto:
        def poll(self):
            return 1

    restarted = []
    mixer.deck_a.proc = _Muerto()
    mixer.deck_a.restart = lambda: restarted.append('a')
    mixer.deck_b.proc = None
    mixer._ensure_decks_alive()
    mixer._ensure_decks_alive()      # throttled: no reinicia dos veces
    assert restarted == ['a']


def test_restart_reanuda_la_pista(monkeypatch):
    deck = MPVDeck("A", "/tmp/no_existe.sock")
    deck.current_file = "/tema.mp3"
    deck.last_pos = 42.0
    deck.speed = 1.02
    deck.bass_db = -18.0
    deck.pct = 0.5
    calls = []
    monkeypatch.setattr(deck, "quit", lambda: calls.append("quit"))
    monkeypatch.setattr(deck, "start", lambda: calls.append("start"))
    monkeypatch.setattr(deck, "is_paused", lambda: False)
    monkeypatch.setattr(deck, "load", lambda p, start_paused=False, start=0.0:
                        calls.append(("load", p, start)))
    monkeypatch.setattr(deck, "set_speed", lambda v: calls.append(("speed", v)))
    monkeypatch.setattr(deck, "set_bass_cut", lambda v=0.0: calls.append(("bass", v)))
    monkeypatch.setattr(deck, "refresh_af", lambda: calls.append("af"))
    monkeypatch.setattr(deck, "set_volume", lambda v: calls.append(("vol", v)))
    assert deck.restart() is True
    assert calls[:3] == ["quit", "start", ("load", "/tema.mp3", 42.0)]
    assert ("speed", 1.02) in calls
    assert ("bass", -18.0) in calls
    assert ("vol", 50.0) in calls


# --- alineacion fina con audio-pts ------------------------------------------

def _bpm_grid(monkeypatch, bpm=120.0):
    monkeypatch.setattr(dj_mixer.beatdetect, 'peek', lambda path: {
        '/vieja.mp3': {'bpm': bpm, 'offset': 0.0},
        '/nueva.mp3': {'bpm': bpm, 'offset': 0.0},
    }.get(path))


def test_start_on_beat_prefiere_audio_pts(monkeypatch):
    _bpm_grid(monkeypatch)
    mixer = _fake_mixer()
    old, new = mixer.deck_a, mixer.deck_b
    old.track_info = {'path': '/vieja.mp3'}
    old.speed = 1.0
    calls = {'time_pos': 0}

    def time_pos():
        calls['time_pos'] += 1
        return 10.2          # fase 0.4: seria un disparo tarde

    old.get_audio_pts = lambda: 10.0   # fase 0: ya esta en el beat
    old.get_time_pos = time_pos
    assert mixer._start_on_beat(old, new, '/nueva.mp3', 0.0,
                                mixer.fade_token) is True
    assert new.paused is False
    assert calls['time_pos'] == 0


def test_audible_pos_cae_a_time_pos_si_no_hay_audio_pts():
    class _SoloTimePos:
        def get_audio_pts(self):
            return None

        def get_time_pos(self):
            return 4.2

    assert DJMixer._audible_pos(_SoloTimePos()) == 4.2
    # la alineacion fina no acepta time-pos como regla
    assert DJMixer._audible_pos(_SoloTimePos(), fallback=False) is None


def test_sync_plan_usa_el_grid_natural_con_tempo_cambiado(monkeypatch):
    _bpm_grid(monkeypatch)
    mixer = _fake_mixer()
    old = mixer.deck_a
    old.track_info = {'path': '/vieja.mp3'}
    old.speed = 1.02                 # el deck ya venia beatmatcheado
    old.get_time_pos = lambda: 30.0  # 60 beats exactos de 0.5 s: fase 0
    ratio, start = mixer.sync_plan(old, '/nueva.mp3')
    assert abs(ratio - 1.02) < 1e-9
    assert start == 0.0


def _mixer_con_audio_pts(old_pos, new_pos):
    mixer = _fake_mixer()
    mixer.ALIGN_WARMUP = 0.0
    mixer.ALIGN_SAMPLE_SECS = 0.0
    mixer.deck_a.get_audio_pts = lambda: old_pos
    mixer.deck_b.get_audio_pts = lambda: new_pos
    return mixer


def test_measure_phase_error_adelanta_la_entrante_retrasada(monkeypatch):
    _bpm_grid(monkeypatch)
    mixer = _mixer_con_audio_pts(10.0, 9.98)   # 20 ms atrasada
    mixer.deck_a.track_info = {'path': '/vieja.mp3'}
    extra = mixer._measure_phase_error(mixer.deck_a, mixer.deck_b,
                                       '/nueva.mp3')
    # 20 ms repartidos en los 4 s de correccion: +0.5 % de velocidad
    assert abs(extra - 0.005) < 1e-9


def test_measure_phase_error_frena_la_entrante_adelantada(monkeypatch):
    _bpm_grid(monkeypatch)
    mixer = _mixer_con_audio_pts(10.0, 10.02)  # 20 ms adelantada
    mixer.deck_a.track_info = {'path': '/vieja.mp3'}
    extra = mixer._measure_phase_error(mixer.deck_a, mixer.deck_b,
                                       '/nueva.mp3')
    assert abs(extra + 0.005) < 1e-9


def test_measure_phase_error_ignora_medio_beat(monkeypatch):
    _bpm_grid(monkeypatch)
    mixer = _mixer_con_audio_pts(10.0, 10.25)  # medio beat: fallo el plan grueso
    mixer.deck_a.track_info = {'path': '/vieja.mp3'}
    assert mixer._measure_phase_error(mixer.deck_a, mixer.deck_b,
                                      '/nueva.mp3') == 0.0


def test_measure_phase_error_sin_audio_pts_no_bloquea(monkeypatch):
    _bpm_grid(monkeypatch)
    mixer = _fake_mixer()     # decks de prueba: solo time-pos, sin audio-pts
    mixer.deck_a.track_info = {'path': '/vieja.mp3'}
    t0 = time.monotonic()
    assert mixer._measure_phase_error(mixer.deck_a, mixer.deck_b,
                                      '/nueva.mp3') == 0.0
    assert time.monotonic() - t0 < 0.05


def test_measure_phase_error_solo_en_modo_beat(monkeypatch):
    _bpm_grid(monkeypatch)
    mixer = _mixer_con_audio_pts(10.0, 9.98)
    mixer.deck_a.track_info = {'path': '/vieja.mp3'}
    mixer.mix_mode = 'bass'
    assert mixer._measure_phase_error(mixer.deck_a, mixer.deck_b,
                                      '/nueva.mp3') == 0.0


def test_crossfade_aplica_y_devuelve_el_ajuste_fino():
    mixer = _fake_mixer()
    mixer.ALIGN_WARMUP = 0.0
    mixer.ALIGN_SAMPLE_SECS = 0.0
    monkeypatch_peek = {'/a.mp3': {'bpm': 120.0, 'offset': 0.0},
                        '/b.mp3': {'bpm': 120.0, 'offset': 0.0}}
    original = dj_mixer.beatdetect.peek
    dj_mixer.beatdetect.peek = lambda path: monkeypatch_peek.get(path)
    try:
        mixer.deck_a.get_audio_pts = lambda: 10.0
        mixer.deck_b.get_audio_pts = lambda: 9.98
        mixer.play_track({'path': '/a.mp3'}, crossfade_sec=0)
        mixer.deck_a.idle = False
        mixer.deck_a.pct = 1.0
        mixer.play_track({'path': '/b.mp3'}, crossfade_sec=0.6)
        time.sleep(0.8)
    finally:
        dj_mixer.beatdetect.peek = original
    # se aplico el micro pitch bend y despues volvio al ratio del beatmatch
    assert any(abs(sp - 1.005) < 1e-9 for sp in mixer.deck_b.speed_calls)
    assert mixer.deck_b.speed == 1.0
