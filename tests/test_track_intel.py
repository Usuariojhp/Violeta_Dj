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


# --- tonalidad sin librosa -------------------------------------------------

def test_normaliza_nombres_de_clave():
    assert track_intel.normalize_key_name("Am") == "A minor"
    assert track_intel.normalize_key_name("Amin") == "A minor"
    assert track_intel.normalize_key_name("F#m") == "F# minor"
    assert track_intel.normalize_key_name("C#") == "C# major"
    assert track_intel.normalize_key_name("Bb major") == "A# major"
    assert track_intel.key_to_camelot("Bb major") == "6B"
    assert track_intel.normalize_key_name("garbage") is None
    assert track_intel.normalize_key_name("") is None

    assert track_intel.key_to_camelot("Am") == "8A"
    assert track_intel.key_to_camelot("8a") == "8A"
    assert track_intel.key_to_camelot("12B") == "12B"
    assert track_intel.key_to_camelot("13A") is None
    assert track_intel.key_to_camelot("F# major") == "2B"


def test_camelot_a_tonalidad_ida_y_vuelta():
    pares = {"8A": "A minor", "8B": "C major", "2B": "F# major",
             "4A": "F minor", "12A": "C# minor", "1B": "B major",
             "6B": "A# major", "7A": "D minor"}
    for camelot, key in pares.items():
        assert track_intel.camelot_to_key(camelot) == key
        assert track_intel.key_to_camelot(key) == camelot
    assert track_intel.camelot_to_key("13A") is None
    assert track_intel.camelot_to_key("A minor") is None
    assert track_intel.camelot_to_key("") is None


def test_key_desde_tags_de_mutagen():
    class Frame:
        def __init__(self, text):
            self.text = text

    class FakeAudio:
        tags = {"TKEY": [Frame(["Am"])]}

    assert track_intel._key_from_mutagen(FakeAudio()) == "A minor"
    assert track_intel._key_from_mutagen(object()) is None

    class CamelotAudio:
        tags = {"TKEY": [Frame(["8A"])]}

    assert track_intel._key_from_mutagen(CamelotAudio()) == "A minor"


def test_key_from_chroma_con_perfiles():
    np = __import__("numpy")
    assert track_intel.key_from_chroma(np.roll(track_intel.KK_MAJOR, 0)) == "C major"
    assert track_intel.key_from_chroma(np.roll(track_intel.KK_MINOR, 9)) == "A minor"
    # plano: no hay tonalidad que elegir
    assert track_intel.key_from_chroma([1 / 12] * 12) is None


def test_chroma_distingue_tonal_de_ruido():
    np = __import__("numpy")
    rng = np.random.default_rng(5)
    noise = rng.standard_normal(11025 * 10).astype("float32") * 0.2
    chroma = track_intel.chroma_vector(noise, 11025)
    assert track_intel.chroma_contrast(chroma) < track_intel.KEY_MIN_CONTRAST


def _write_scale(path, notes, secs_each=0.7, sr=22050):
    import wave
    np = __import__("numpy")
    hz = {"C": 261.63, "C#": 277.18, "D": 293.66, "D#": 311.13, "E": 329.63,
          "F": 349.23, "F#": 369.99, "G": 392.00, "G#": 415.30, "A": 440.0,
          "A#": 466.16, "B": 493.88}
    chunks = []
    for note in notes:
        t = np.linspace(0, secs_each, int(sr * secs_each), endpoint=False)
        wave_data = sum(np.sin(2 * np.pi * hz[note] * k * t) * amp
                        for k, amp in ((1, 1.0), (2, 0.35), (3, 0.15), (4, 0.08)))
        chunks.append(wave_data)
    y = np.concatenate(chunks) / 1.58 * 0.4
    data = (y * 32767).astype("<i2")
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(sr)
        fh.writeframes(data.tobytes())


def test_analyze_key_sin_librosa(tmp_path):
    import shutil
    import pytest
    pytest.importorskip("numpy")
    if not shutil.which("ffmpeg"):
        pytest.skip("sin ffmpeg")
    audio = tmp_path / "escala.wav"
    _write_scale(audio, ["G", "A", "B", "C", "D", "E", "F#", "G"])
    key = track_intel.analyze_key(str(audio))
    assert key == "G major"
    assert track_intel.key_to_camelot(key) == "9B"


def test_analyze_key_descarta_ruido(tmp_path):
    import shutil
    import pytest
    pytest.importorskip("numpy")
    if not shutil.which("ffmpeg"):
        pytest.skip("sin ffmpeg")
    np = __import__("numpy")
    import wave
    audio = tmp_path / "ruido.wav"
    rng = np.random.default_rng(7)
    y = (rng.standard_normal(22050 * 40) * 0.2).astype("<i2")
    with wave.open(str(audio), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(22050)
        fh.writeframes(y.tobytes())
    assert track_intel.analyze_key(str(audio)) is None


def test_prefetch_key_guarda_clave_y_camelot(tmp_path, monkeypatch):
    audio = tmp_path / "tema.mp3"
    audio.write_bytes(b"x")
    cache = {}
    monkeypatch.setattr(track_intel, "_load_cache", lambda: cache)
    monkeypatch.setattr(track_intel, "_save_cache", lambda c: None)
    monkeypatch.setattr(track_intel, "key_from_tags", lambda path: None)
    monkeypatch.setattr(track_intel, "analyze_key", lambda path: "F minor")
    track_intel.prefetch_key(str(audio))
    for _ in range(50):
        if cache.get(str(audio), {}).get("key_checked"):
            break
        __import__("time").sleep(0.02)
    entry = cache[str(audio)]
    assert entry["key"] == "F minor"
    assert entry["camelot"] == "4A"
    assert track_intel.cached_key(str(audio)) == {"key": "F minor",
                                                  "camelot": "4A"}
