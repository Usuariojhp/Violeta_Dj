"""Normalizacion de volumen por pista con LUFS (EBU R128).

Mide la sonoridad integrada real con el filtro `ebur128` de ffmpeg y calcula
un gain estatico para acercar todas las pistas a un mismo nivel percibido.
Tambien mira el pico real para no empujar una pista al clipping.

Cache: ~/.cache/violeta/gain.json (por ruta + mtime + tamano).
"""
import json
import os
import re
import shutil
import subprocess
import threading

CACHE_PATH = os.path.join(os.path.expanduser("~/.cache/violeta"), "gain.json")
# Spotify normaliza alrededor de -14 LUFS; usamos el mismo objetivo.
TARGET_LUFS = -14.0
TRUE_PEAK_CEIL = -1.0
MIN_GAIN = -14.0
MAX_GAIN = 6.0

_I_RE = re.compile(r"\bI:\s*(-?\d+(?:\.\d+)?)\s+LUFS")
_TP_RE = re.compile(r"Peak:\s*(-?\d+(?:\.\d+)?)\s+dBFS")

_lock = threading.Lock()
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


def gain_from_lufs(lufs, true_peak=None, target=TARGET_LUFS):
    """Gain (dB) para llevar la sonoridad al objetivo sin pasarse del pico."""
    try:
        lufs = float(lufs)
    except (TypeError, ValueError):
        return None
    gain = target - lufs
    if true_peak is not None:
        try:
            gain = min(gain, TRUE_PEAK_CEIL - float(true_peak))
        except (TypeError, ValueError):
            pass
    return round(max(MIN_GAIN, min(MAX_GAIN, gain)), 2)


def measure_levels(path):
    """Devuelve {'lufs': x, 'true_peak': y} o None.

    `ebur128` es mucho mas rapido que `loudnorm` (0.5-1 s por pista) y da la
    sonoridad integrada y el pico real en la misma pasada.
    """
    if not path or not os.path.isfile(path):
        return None
    if not shutil.which("ffmpeg"):
        return None
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "info", "-i", path,
           "-af", "ebur128=peak=true", "-f", "null", "-"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    except Exception:
        return None
    stderr = res.stderr or ""
    lufs = _I_RE.findall(stderr)
    peaks = _TP_RE.findall(stderr)
    if not lufs:
        return None
    try:
        data = {"lufs": round(float(lufs[-1]), 2)}
    except ValueError:
        return None
    if peaks:
        try:
            data["true_peak"] = round(float(peaks[-1]), 2)
        except ValueError:
            pass
    return data


def measure_gain_db(path):
    """Gain necesario para la pista (None si no se puede medir)."""
    levels = measure_levels(path)
    if not levels:
        return None
    return gain_from_lufs(levels.get("lufs"), levels.get("true_peak"))


def _entry_gain(entry, path):
    """Gain de una entrada de cache valida (descarta la version RMS vieja)."""
    if not isinstance(entry, dict):
        return None
    if entry.get("stamp") != _stamp(path):
        return None
    if "lufs" not in entry or "gain_db" not in entry:
        return None
    return entry.get("gain_db")


def cached_gain_db(path):
    """Gain ya medido para esa ruta (rapido, sin subprocess)."""
    if not path:
        return None
    with _lock:
        entry = _load_cache().get(path)
    return _entry_gain(entry, path)


def gain_db(path):
    """Gain para la pista: cache o medicion nueva (bloquea ~0.5-1 s)."""
    hit = cached_gain_db(path)
    if hit is not None:
        return hit
    levels = measure_levels(path)
    if not levels:
        return None
    gain = gain_from_lufs(levels.get("lufs"), levels.get("true_peak"))
    if gain is None:
        return None
    with _lock:
        cache = _load_cache()
        cache[path] = {
            "stamp": _stamp(path),
            "lufs": levels.get("lufs"),
            "true_peak": levels.get("true_peak"),
            "gain_db": gain,
        }
        _save_cache(cache)
    return gain


def prefetch(path):
    """Mide en segundo plano (una vez por ruta) para que el gain ya este
    cacheado cuando la pista suene: evita el cambio de volumen al inicio."""
    if not path or cached_gain_db(path) is not None:
        return
    with _lock:
        if path in _inflight:
            return
        _inflight.add(path)

    def work():
        try:
            gain_db(path)
        finally:
            with _lock:
                _inflight.discard(path)

    threading.Thread(target=work, daemon=True).start()
