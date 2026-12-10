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
