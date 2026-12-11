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
