"""Tests de la interfaz de terminal."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_dj  # noqa: E402


def test_mix_chips_muestra_bpm_clave_y_modo():
    class _Mixer:
        mix_mode = "beat"

    class _Dummy:
        mixer = _Mixer()

    chips = ai_dj.DJLiviApp._mix_chips(
        _Dummy(), {"bpm": 124.4, "key": "A minor", "camelot": "8A"})
    assert "124 BPM" in chips
    assert "8A" in chips
    assert "beat" in chips

    # sin camelot se reconstruye desde la clave
    chips = ai_dj.DJLiviApp._mix_chips(_Dummy(), {"key": "F# minor"})
    assert "11A" in chips


def test_mix_chips_sin_datos():
    class _Mixer:
        mix_mode = "fade"

    class _Dummy:
        mixer = _Mixer()

    assert ai_dj.DJLiviApp._mix_chips(_Dummy(), None) == ""
    assert ai_dj.DJLiviApp._mix_chips(_Dummy(), {}) == ""


def test_progress_bar_con_marcas_conserva_el_ancho():
    class _Dummy:
        BAR_EMPTY = "░"

    bar = ai_dj.DJLiviApp._progress_bar(
        _Dummy(), 0.5, 40, [(0.1, ai_dj.C_YELLOW), (0.9, ai_dj.C_PINK)])
    assert ai_dj._vis_len(bar) == 40
    assert bar.count("│") == 2

    # sin marcas sigue midiendo lo mismo
    assert ai_dj._vis_len(ai_dj.DJLiviApp._progress_bar(_Dummy(), 0.0, 40)) == 40
    assert ai_dj._vis_len(ai_dj.DJLiviApp._progress_bar(_Dummy(), 1.0, 40)) == 40


def _queue_app(queue, index):
    class _App:
        current_queue = queue
        queue_index = index
        queue_sel = 0
        mode = "queue"
        played = None

        def play_current_track(self):
            self.played = self.current_queue[self.queue_index]

        def _queue_upcoming(self):
            return ai_dj.DJLiviApp._queue_upcoming(self)

    return _App()


def test_queue_move_reordena_solo_las_siguientes():
    app = _queue_app(["a", "b", "c", "d"], 0)
    app.queue_sel = 1                      # "c"
    ai_dj.DJLiviApp.queue_move(app, 1)
    assert app.current_queue == ["a", "b", "d", "c"]
    assert app.queue_sel == 2
    ai_dj.DJLiviApp.queue_move(app, -1)
    assert app.current_queue == ["a", "b", "c", "d"]
    # no se puede mover la que suena ni salir de rango
    app.queue_sel = 0
    ai_dj.DJLiviApp.queue_move(app, -1)
    assert app.current_queue == ["a", "b", "c", "d"]


def test_queue_play_selected_la_trae_al_frente():
    app = _queue_app(["a", "b", "c", "d"], 0)
    app.queue_sel = 2                      # "d"
    ai_dj.DJLiviApp.queue_play_selected(app)
    assert app.current_queue == ["a", "d", "b", "c"]
    assert app.queue_index == 1
    assert app.played == "d"


def test_queue_select_no_se_pasa_del_final():
    app = _queue_app(["a", "b", "c"], 0)
    ai_dj.DJLiviApp.queue_select(app, 99)
    assert app.queue_sel == 1              # solo quedan 2 por delante
    ai_dj.DJLiviApp.queue_select(app, -99)
    assert app.queue_sel == 0
