"""Tests de normalizacion de volumen (LUFS + cache)."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import loudness  # noqa: E402


def test_gain_lleva_al_objetivo():
    assert loudness.gain_from_lufs(-20.0) == round(
        loudness.TARGET_LUFS + 20.0, 2)
    assert loudness.gain_from_lufs(-14.0) == 0.0


def test_gain_respeta_topes():
    assert loudness.gain_from_lufs(-40.0) == loudness.MAX_GAIN
    assert loudness.gain_from_lufs(2.0) == loudness.MIN_GAIN
    assert loudness.gain_from_lufs(None) is None
    assert loudness.gain_from_lufs("x") is None


def test_gain_no_pasa_el_pico():
    # Sonoridad pide +6 dB, pero el pico ya esta en -1 dBFS: no se puede subir.
    assert loudness.gain_from_lufs(-20.0, true_peak=-1.0) == 0.0
    assert loudness.gain_from_lufs(-20.0, true_peak=-6.0) == 5.0


def test_parsea_ebur128_real(tmp_path, monkeypatch):
    audio = tmp_path / "tema.flac"
    audio.write_bytes(b"x")
    salida = """
[Parsed_ebur128_0 @ 0x1] t: 10.0 TARGET:-23 LUFS  M: -20.0 S: -20.0 I: -20.0 LUFS
  Integrated loudness:
    I:          -20.0 LUFS
  True peak:
    Peak:        -2.3 dBFS
"""
    class Fake:
        stderr = salida
    monkeypatch.setattr(loudness.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    monkeypatch.setattr(loudness.subprocess, "run", lambda *a, **k: Fake())
    data = loudness.measure_levels(str(audio))
    assert data == {"lufs": -20.0, "true_peak": -2.3}


def test_cache_guarda_y_evita_remedir(tmp_path, monkeypatch):
    audio = tmp_path / "tema.flac"
    audio.write_bytes(b"x")
    monkeypatch.setattr(loudness, "CACHE_PATH", str(tmp_path / "gain.json"))
    monkeypatch.setattr(loudness, "_cache", None)
    monkeypatch.setattr(loudness, "measure_levels",
                        lambda path: {"lufs": -20.5, "true_peak": -3.0})

    assert loudness.cached_gain_db(str(audio)) is None
    # pide +6.5 por sonoridad, pero el pico (-3 dBFS) solo admite +2.
    assert loudness.gain_db(str(audio)) == 2.0
    assert loudness.cached_gain_db(str(audio)) == 2.0

    def boom(path):
        raise AssertionError("no deberia volver a medir")

    monkeypatch.setattr(loudness, "measure_levels", boom)
    assert loudness.gain_db(str(audio)) == 2.0


def test_cache_vieja_rms_se_ignora(tmp_path, monkeypatch):
    """Las entradas del medidor RMS anterior no tienen 'lufs'."""
    audio = tmp_path / "tema.mp3"
    audio.write_bytes(b"a")
    cache_file = tmp_path / "gain.json"
    cache_file.write_text(
        '{"%s": {"stamp": "%s", "gain_db": -5}}' % (audio, loudness._stamp(str(audio))),
        encoding="utf-8")
    monkeypatch.setattr(loudness, "CACHE_PATH", str(cache_file))
    monkeypatch.setattr(loudness, "_cache", None)
    assert loudness.cached_gain_db(str(audio)) is None


def test_cache_invalida_si_cambia_el_archivo(tmp_path, monkeypatch):
    audio = tmp_path / "tema.mp3"
    audio.write_bytes(b"a")
    monkeypatch.setattr(loudness, "CACHE_PATH", str(tmp_path / "gain.json"))
    monkeypatch.setattr(loudness, "_cache", None)
    monkeypatch.setattr(loudness, "measure_levels",
                        lambda path: {"lufs": -17.0, "true_peak": -2.0})
    loudness.gain_db(str(audio))
    assert loudness.cached_gain_db(str(audio)) == 1.0
    audio.write_bytes(b"contenido distinto")
    os.utime(str(audio), (1, 1))
    assert loudness.cached_gain_db(str(audio)) is None


def test_prefetch_mide_en_segundo_plano(tmp_path, monkeypatch):
    audio = tmp_path / "previa.flac"
    audio.write_bytes(b"x")
    monkeypatch.setattr(loudness, "CACHE_PATH", str(tmp_path / "gain.json"))
    monkeypatch.setattr(loudness, "_cache", None)
    started = threading.Event()
    release = threading.Event()

    def lento(path):
        started.set()
        release.wait(5)
        return {"lufs": -18.0, "true_peak": -2.0}

    monkeypatch.setattr(loudness, "measure_levels", lento)
    t0 = time.time()
    loudness.prefetch(str(audio))
    assert time.time() - t0 < 0.5          # no bloquea
    assert started.wait(2)                # corre en otro hilo
    assert loudness.cached_gain_db(str(audio)) is None
    release.set()
    for _ in range(60):
        if loudness.cached_gain_db(str(audio)) is not None:
            break
        time.sleep(0.05)
    # +4 por sonoridad, recortado por el pico (-1 - (-2) = +1)
    assert loudness.cached_gain_db(str(audio)) == 1.0
