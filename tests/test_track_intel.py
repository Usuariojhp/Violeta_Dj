"""Tests de la cache de track_intel (camelot incluido)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import track_intel  # noqa: E402


def test_cache_restaura_camelot_desde_key(tmp_path, monkeypatch):
    audio = tmp_path / "tema.mp3"
    audio.write_bytes(b"x")
    st = os.stat(str(audio))
    stamp = "%d-%d" % (int(st.st_mtime), int(st.st_size))
    cache = {str(audio): {"stamp": stamp, "duration": 200, "genre": None,
                          "bpm": 120, "key": "A minor", "energy": 0.7}}
    monkeypatch.setattr(track_intel, "_load_cache", lambda: cache)
    monkeypatch.setattr(track_intel, "_save_cache", lambda c: None)
    tracks, report = track_intel.enrich_tracks(
        [{"path": str(audio), "filename": "tema.mp3"}])
    assert report["enriched"] == 0
    assert tracks[0]["camelot"] == "8A"


def test_analisis_nuevo_guarda_camelot_en_cache(tmp_path, monkeypatch):
    audio = tmp_path / "tema.mp3"
    audio.write_bytes(b"x")
    cache = {}
    monkeypatch.setattr(track_intel, "_load_cache", lambda: cache)
    saved = {}
    monkeypatch.setattr(track_intel, "_save_cache", lambda c: saved.update(c))
    monkeypatch.setattr(track_intel, "detect_bpm_key",
                        lambda path: (124.0, "B major"))
    tracks, _ = track_intel.enrich_tracks(
        [{"path": str(audio), "filename": "tema.mp3"}], use_audio=True)
    assert tracks[0]["camelot"] == "1B"
    # la cache va por ruta, no por tonalidad (antes se pisaba sola)
    assert cache[str(audio)]["camelot"] == "1B"
    assert cache[str(audio)]["key"] == "B major"
    assert saved[str(audio)]["camelot"] == "1B"
