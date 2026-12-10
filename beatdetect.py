"""BPM y primer beat por pista, con cache, para el beatmatch del mixer.

Usa librosa si esta disponible (mas preciso). Si no, estima con numpy a
partir de una envolvente de onsets decodificada con ffmpeg. En Termux sin
librosa ni numpy simplemente devuelve None y el mixer hace un fade normal.

Cache: ~/.cache/violeta/beats.json (por ruta + mtime + tamano).
"""
import json
import math
import os
import shutil
import subprocess
import threading

CACHE_PATH = os.path.join(os.path.expanduser("~/.cache/violeta"), "beats.json")
BPM_MIN = 75.0
BPM_MAX = 170.0
SAMPLE_SECS = 60.0

_lock = threading.Lock()
_analysis_lock = threading.Lock()
_inflight = set()
_cache = None


def _load_cache():
    global _cache
    if _cache is None:
        try:
            with open(CACHE_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            _cache = data if isinstance(data, dict) else {}
        except Exception:
            _cache = {}
    return _cache


def _save_cache(cache):
    try:
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        tmp = CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cache, fh)
        os.replace(tmp, CACHE_PATH)
    except Exception:
        pass


def _stamp(path):
    try:
        st = os.stat(path)
        return "%d-%d" % (int(st.st_mtime), int(st.st_size))
    except OSError:
        return None


def fold_bpm(bpm, lo=BPM_MIN, hi=BPM_MAX):
    """Pliega el BPM al rango [lo, hi) para evitar errores de octava."""
    try:
        value = float(bpm)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    while value >= hi:
        value /= 2.0
    while value < lo:
        value *= 2.0
    return value


def bpm_from_envelope(env, fps):
    """BPM por autocorrelacion de una envolvente de onsets."""
    try:
        import numpy as np
    except Exception:
        return None
    if fps <= 0 or len(env) < 16:
        return None
    x = np.asarray(env, dtype=float)
    x = x - x.mean()
    if not np.any(x):
        return None
    ac = np.correlate(x, x, mode="full")[len(x) - 1:]
    lo = max(1, int(math.floor(fps * 60.0 / BPM_MAX)))
    hi = min(len(ac) - 2, int(math.ceil(fps * 60.0 / BPM_MIN)))
    if hi <= lo:
        return None
    lag = lo + int(np.argmax(ac[lo:hi]))
    if lo < lag < len(ac) - 1:
        a, b, c = ac[lag - 1], ac[lag], ac[lag + 1]
        denom = a - 2 * b + c
        if denom:
            lag = lag + 0.5 * (a - c) / denom
    return fold_bpm(60.0 * fps / lag)


def _duration(path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            capture_output=True, text=True, timeout=15).stdout.strip()
        return float(out) if out else None
    except Exception:
        return None


def _sample_offset(duration):
    if not duration or duration <= 0:
        return 0.0
    return max(0.0, min(duration * 0.3, duration - SAMPLE_SECS))


def _analyze_librosa(path, offset):
    try:
        import librosa
        import numpy as np
    except Exception:
        return None
    try:
        y, sr = librosa.load(path, sr=22050, mono=True,
                             duration=SAMPLE_SECS, offset=offset)
        if y.size == 0:
            return None
        tempo, beats = librosa.beat.beat_track(y=y, sr=sr)
        bpm = float(np.atleast_1d(tempo)[0])
        if bpm <= 0:
            return None
        first = 0.0
        if beats is not None and len(beats):
            first = float(librosa.frames_to_time(int(beats[0]), sr=sr)) + offset
        return {"bpm": round(fold_bpm(bpm), 1), "offset": round(first, 2),
                "src": "librosa"}
    except Exception:
        return None


def _analyze_fast(path, offset):
    try:
        import numpy as np
    except Exception:
        return None
    if not shutil.which("ffmpeg"):
        return None
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error",
           "-ss", "%.2f" % offset, "-t", "%.2f" % SAMPLE_SECS, "-i", path,
           "-ac", "1", "-ar", "22050", "-f", "f32le", "-acodec", "pcm_f32le", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, timeout=45).stdout
    except Exception:
        return None
    y = np.frombuffer(raw, dtype=np.float32)
    sr, hop = 22050, 512
    if y.size < sr * 2:
        return None
    frames = y.size // hop
    rms = np.sqrt(np.mean(y[:frames * hop].reshape(frames, hop) ** 2, axis=1)
                  + 1e-12)
    onset = np.maximum(0.0, np.diff(rms))
    bpm = bpm_from_envelope(onset, sr / hop)
    if not bpm:
        return None
    first = 0.0
    if onset.size:
        threshold = onset.max() * 0.3
        peaks = np.where(onset >= threshold)[0]
        if peaks.size:
            first = offset + float(peaks[0] * hop) / sr
    return {"bpm": round(bpm, 1), "offset": round(first, 2), "src": "fast"}


def analyze(path):
    """Analiza una pista (bloquea 1-3 s). Devuelve dict o None."""
    if not path or not os.path.isfile(path):
        return None
    offset = _sample_offset(_duration(path))
    result = _analyze_librosa(path, offset)
    if result is None:
        result = _analyze_fast(path, offset)
    return result


def _entry_valid(entry, path):
    return isinstance(entry, dict) and entry.get("stamp") == _stamp(path) \
        and entry.get("bpm")


def peek(path):
    """Datos ya cacheados (rapido) o None."""
    if not path:
        return None
    with _lock:
        entry = _load_cache().get(path)
    return entry if _entry_valid(entry, path) else None


def get(path):
    """Cache o analisis nuevo (bloquea). Los analisis se serializan."""
    hit = peek(path)
    if hit is not None:
        return hit
    with _analysis_lock:
        hit = peek(path)
        if hit is not None:
            return hit
        result = analyze(path)
        if result is None:
            return None
        entry = dict(result, stamp=_stamp(path))
        with _lock:
            cache = _load_cache()
            cache[path] = entry
            _save_cache(cache)
        return entry


def prefetch(path):
    """Analiza en segundo plano (una sola vez por ruta)."""
    if not path or peek(path) is not None:
        return
    with _lock:
        if path in _inflight:
            return
        _inflight.add(path)

    def work():
        try:
            get(path)
        finally:
            with _lock:
                _inflight.discard(path)

    threading.Thread(target=work, daemon=True).start()
