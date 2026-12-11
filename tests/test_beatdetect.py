"""Tests del detector de BPM (parte pura y cache)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import beatdetect  # noqa: E402


def test_fold_bpm_evita_octavas():
    assert beatdetect.fold_bpm(198.0) == pytest.approx(99.0)
    assert beatdetect.fold_bpm(60.0) == pytest.approx(120.0)
    assert beatdetect.fold_bpm(128.0) == pytest.approx(128.0)
    assert beatdetect.fold_bpm(0) is None
    assert beatdetect.fold_bpm(None) is None


def test_bpm_desde_envolvente():
    np = pytest.importorskip("numpy")
    fps = 100.0
    env = np.zeros(1200, dtype=float)
    # pulsos cada 0.5 s = 120 BPM
    for i in range(0, 1200, 50):
        env[i] = 1.0
    bpm = beatdetect.bpm_from_envelope(env, fps)
    assert bpm == pytest.approx(120.0, abs=1.5)


def test_envolvente_vacia():
    assert beatdetect.bpm_from_envelope([], 100.0) is None


def test_cache_peek_y_get(tmp_path, monkeypatch):
    audio = tmp_path / "tema.flac"
    audio.write_bytes(b"x")
    monkeypatch.setattr(beatdetect, "CACHE_PATH", str(tmp_path / "beats.json"))
    monkeypatch.setattr(beatdetect, "_cache", None)
    monkeypatch.setattr(beatdetect, "analyze",
                        lambda path: {"bpm": 122.0, "offset": 0.4, "src": "test"})
    assert beatdetect.peek(str(audio)) is None
    entry = beatdetect.get(str(audio))
    assert entry["bpm"] == 122.0
    assert beatdetect.peek(str(audio))["bpm"] == 122.0


def test_intro_end_detecta_la_entrada():
    rms = [0.01] * 6 + [0.5] * 20
    assert beatdetect.find_intro_end(rms, 0.5) == 3.0
    assert beatdetect.find_intro_end([0.0] * 10, 0.5) is None
    assert beatdetect.find_intro_end([], 0.5) is None


def test_outro_start_detecta_la_cola():
    rms = [0.5] * 20 + [0.01] * 8
    # 20 ventanas buenas (10 s) + 8 bajas (4 s); el outro empieza en 10 s.
    assert beatdetect.find_outro_start(rms, 0.5, 0.0) == 10.0
    # Sin racha suficiente al final no hay outro.
    assert beatdetect.find_outro_start([0.5] * 20 + [0.01] * 2, 0.5, 0.0) is None


def test_structure_con_audio_real(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("sin ffmpeg")
    pytest.importorskip("numpy")
    audio = tmp_path / "estructura.wav"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
         "-i", "sine=frequency=440:duration=20",
         "-af", "volume='if(lt(t,3),0.04,if(lt(t,15),1,0.04))':eval=frame",
         str(audio)], check=True)
    intro_end, outro_start = beatdetect._structure(str(audio), 20.0)
    assert abs(intro_end - 3.0) <= 1.5
    assert abs(outro_start - 15.0) <= 1.5


def _make_track(path, duration, loud_until):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        pytest.skip("sin ffmpeg")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
         "-i", "sine=frequency=440:duration=%d" % duration,
         "-af", "volume='if(lt(t,%s),1,0.03)':eval=frame" % loud_until,
         "-ac", "1", "-ar", "8000", str(path)], check=True)


def test_structure_detecta_outro_largo(tmp_path):
    pytest.importorskip("numpy")
    audio = tmp_path / "largo.wav"
    # 240 s con outro de 90 s: antes la ventana de 45 s no lo veia.
    _make_track(audio, 240, 150)
    _intro, outro = beatdetect._structure(str(audio), 240.0)
    assert abs(outro - 150.0) <= 2.0


def test_structure_detecta_fade_final_corto(tmp_path):
    pytest.importorskip("numpy")
    audio = tmp_path / "corto.wav"
    # Fade de 2.5 s al final: la racha de 3 s no lo ve, la de 1.5 s si.
    _make_track(audio, 60, 57.5)
    _intro, outro = beatdetect._structure(str(audio), 60.0)
    assert outro is not None
    assert abs(outro - 57.5) <= 1.5


def test_entrada_v2_conserva_bpm_y_solo_recalcula_estructura(tmp_path, monkeypatch):
    audio = tmp_path / "v2.wav"
    audio.write_bytes(b"x")
    entry = {"stamp": beatdetect._stamp(str(audio)), "version": 2,
             "bpm": 128.0, "offset": 1.0, "outro_start": 10.0}
    cache = {str(audio): entry}
    monkeypatch.setattr(beatdetect, "_load_cache", lambda: cache)
    monkeypatch.setattr(beatdetect, "_save_cache", lambda c: None)
    monkeypatch.setattr(beatdetect, "_duration", lambda p: 200.0)
    monkeypatch.setattr(beatdetect, "_structure", lambda p, d: (3.0, 150.0))
    called = []
    monkeypatch.setattr(beatdetect, "analyze", lambda p: called.append(p))

    # peek sirve el BPM viejo (no se pierde el beatmatch)
    assert beatdetect.peek(str(audio))["bpm"] == 128.0
    fresh = beatdetect.get(str(audio))
    assert called == []                      # no se reanaliza el BPM
    assert fresh["bpm"] == 128.0
    assert fresh["outro_start"] == 150.0     # estructura nueva
    assert fresh["struct_version"] == beatdetect.STRUCT_VERSION
    assert cache[str(audio)]["outro_start"] == 150.0
