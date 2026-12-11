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
CACHE_VERSION = 3  # v3: outro mas largo y detecta fades finales cortos
STRUCT_VERSION = 3  # version de las heuristicas de intro/outro (v2 se recalcula solo)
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


def find_intro_end(rms, win_secs, frac=0.5, hold=4):
    """Segundo donde arranca la parte 'de verdad' tras la intro.

    Recorre la envolvente hasta encontrar `hold` ventanas seguidas por
    encima de `frac` x mediana. Devuelve None si nunca pasa.
    """
    values = [float(v) for v in rms]
    if not values or win_secs <= 0:
        return None
    ordered = sorted(values)
    median = ordered[len(ordered) // 2]
    if median <= 0:
        return None
    threshold = median * frac
    run = 0
    for i, value in enumerate(values):
        if value >= threshold:
            run += 1
            if run >= hold:
                return max(0.0, (i - hold + 1) * win_secs)
        else:
            run = 0
    return None


def find_outro_start(rms, win_secs, tail_start, frac=0.35, hold=6):
    """Segundo (absoluto) donde empieza la cola final baja de la pista.

    Mira la envolvente desde el final hacia atras: cuando se corta una
    racha de al menos `hold` ventanas bajas, ahi empieza el outro.

    La referencia es la ventana mas fuerte del tramo decodificado y no la
    mediana: si el outro ocupa la mayor parte de la ventana, la mediana ya
    es "bajo" y no hay contraste para encontrarlo.
    """
    values = [float(v) for v in rms]
    if not values or win_secs <= 0:
        return None
    ref = max(values)
    if ref <= 0:
        return None
    threshold = ref * frac
    run = 0
    for i in range(len(values) - 1, -1, -1):
        if values[i] < threshold:
            run += 1
        else:
            if run >= hold:
                return tail_start + (i + 1) * win_secs
            run = 0
    return None


def _rms_windows(raw, sr, hop):
    import numpy as np
    y = np.frombuffer(raw, dtype=np.float32)
    frames = y.size // hop
    if frames < 4:
        return None, None
    rms = np.sqrt(np.mean(y[:frames * hop].reshape(frames, hop) ** 2, axis=1)
                  + 1e-12)
    return rms, hop / float(sr)


def _decode(path, start, secs, sr=8000):
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error",
           "-ss", "%.2f" % max(0.0, start), "-t", "%.2f" % secs, "-i", path,
           "-ac", "1", "-ar", str(sr), "-f", "f32le", "-acodec", "pcm_f32le", "-"]
    try:
        return subprocess.run(cmd, capture_output=True, timeout=45).stdout
    except Exception:
        return None


def _structure(path, duration, head=45.0, tail=150.0):
    """(intro_end, outro_start) aproximados por energia. (None, None) sin numpy."""
    try:
        import numpy as np  # noqa: F401
    except Exception:
        return None, None
    if not duration or duration < 20 or not shutil.which("ffmpeg"):
        return None, None
    sr, hop = 8000, 4000   # ventanas de 0.5 s

    intro_end = None
    raw = _decode(path, 0.0, min(head, duration))
    if raw:
        rms, win = _rms_windows(raw, sr, hop)
        if rms is not None:
            intro_end = find_intro_end(rms, win)

    outro_start = None
    # Hasta 150 s: hay que ver la parte fuerte posterior al outro para
    # ubicar donde empieza (si solo se decodifica lo bajo, no hay corte que
    # marcar). Antes eran 45 s y los outros largos quedaban fuera.
    tail_len = min(tail, duration)
    tail_start = max(0.0, duration - tail_len)
    raw = _decode(path, tail_start, tail_len)
    if raw:
        rms, win = _rms_windows(raw, sr, hop)
        if rms is not None:
            outro_start = find_outro_start(rms, win, tail_start)
            if outro_start is None:
                # Fade final de menos de 3 s: se reintenta con racha de 1.5 s.
                outro_start = find_outro_start(rms, win, tail_start, hold=3)
    # Un outro en la primera mitad no es un outro: seria un puente tranquilo
    # y adelantaria el avance automatico a media cancion.
    if outro_start is not None and outro_start < duration * 0.5:
        outro_start = None

    return intro_end, outro_start


def _structure_fields(path, duration):
    """intro_end / outro_start normalizados (o None) para la cache."""
    try:
        intro_end, outro_start = _structure(path, duration)
    except Exception:
        intro_end, outro_start = None, None
    if intro_end is not None and intro_end >= 1.0:
        intro_end = round(intro_end, 2)
    else:
        intro_end = None
    if outro_start is not None:
        outro_start = round(outro_start, 2)
    return {"intro_end": intro_end, "outro_start": outro_start}


def analyze(path):
    """Analiza una pista (bloquea 1-3 s). Devuelve dict o None."""
    if not path or not os.path.isfile(path):
        return None
    duration = _duration(path)
    offset = _sample_offset(duration)
    result = _analyze_librosa(path, offset)
    if result is None:
        result = _analyze_fast(path, offset)
    if result is None:
        return None
    # La duracion se guarda para poder recalcular solo la estructura sin
    # pasar otra vez por ffprobe.
    if duration:
        result["duration"] = round(duration, 2)
    # Estructura aparte: la muestra de BPM arranca al 30% y no ve intro/outro.
    result.update(_structure_fields(path, duration))
    return result


def _entry_valid(entry, path):
    """Entrada usable por su stamp y BPM. v2 sigue sirviendo: su estructura
    es mas conservadora, pero el BPM y el offset son los mismos."""
    return isinstance(entry, dict) and entry.get("stamp") == _stamp(path) \
        and entry.get("bpm") and entry.get("version") in (2, CACHE_VERSION)


def _struct_fresh(entry):
    return (entry or {}).get("struct_version") == STRUCT_VERSION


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
    if hit is not None and _struct_fresh(hit):
        return hit
    with _analysis_lock:
        hit = peek(path)
        if hit is not None and _struct_fresh(hit):
            return hit
        if hit is not None:
            # Entrada de una version anterior: el BPM y el offset sirven,
            # solo se recalculan intro/outro (mucho mas barato que reanalizar).
            duration = hit.get("duration") or _duration(path)
            entry = dict(hit)
            entry.update(_structure_fields(path, duration))
            if duration:
                entry["duration"] = round(duration, 2)
            entry["version"] = CACHE_VERSION
            entry["struct_version"] = STRUCT_VERSION
        else:
            result = analyze(path)
            if result is None:
                return None
            entry = dict(result, stamp=_stamp(path), version=CACHE_VERSION,
                         struct_version=STRUCT_VERSION)
        with _lock:
            cache = _load_cache()
            cache[path] = entry
            _save_cache(cache)
        return entry


def prefetch(path):
    """Analiza en segundo plano (una sola vez por ruta)."""
    if not path:
        return
    hit = peek(path)
    if hit is not None and _struct_fresh(hit):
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
