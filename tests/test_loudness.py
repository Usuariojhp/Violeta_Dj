"""Tests de normalizacion de volumen (gain por pista)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import loudness  # noqa: E402


def test_gain_lleva_al_objetivo():
    assert loudness.gain_from_means([-6.0, -6.0]) == round(
        loudness.TARGET_DB + 6.0, 2)
    assert loudness.gain_from_means([-13.0]) == 0.0


def test_gain_respeta_topes():
    assert loudness.gain_from_means([-40.0]) == loudness.MAX_GAIN
    assert loudness.gain_from_means([0.0]) == loudness.MIN_GAIN
    assert loudness.gain_from_means([]) is None
    assert loudness.gain_from_means([None, None]) is None


def test_cache_guarda_y_evita_remedir(tmp_path, monkeypatch):
    audio = tmp_path / "tema.flac"
    audio.write_bytes(b"x")
    cache_file = tmp_path / "gain.json"
    monkeypatch.setattr(loudness, "CACHE_PATH", str(cache_file))
    monkeypatch.setattr(loudness, "_cache", None)
    monkeypatch.setattr(loudness, "measure_gain_db", lambda path: -6.5)

    assert loudness.cached_gain_db(str(audio)) is None
    assert loudness.gain_db(str(audio)) == -6.5
    assert loudness.cached_gain_db(str(audio)) == -6.5

    def boom(path):
        raise AssertionError("no deberia volver a medir")

    monkeypatch.setattr(loudness, "measure_gain_db", boom)
    assert loudness.gain_db(str(audio)) == -6.5


def test_cache_invalida_si_cambia_el_archivo(tmp_path, monkeypatch):
    audio = tmp_path / "tema.mp3"
    audio.write_bytes(b"a")
    monkeypatch.setattr(loudness, "CACHE_PATH", str(tmp_path / "gain.json"))
    monkeypatch.setattr(loudness, "_cache", None)
    monkeypatch.setattr(loudness, "measure_gain_db", lambda path: -3.0)
    loudness.gain_db(str(audio))
    assert loudness.cached_gain_db(str(audio)) == -3.0
    audio.write_bytes(b"contenido distinto")
    os.utime(str(audio), (1, 1))
    assert loudness.cached_gain_db(str(audio)) is None
