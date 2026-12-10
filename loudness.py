"""Normalizacion de volumen por pista.

Mide el nivel medio (RMS) de varias ventanas con ffmpeg y calcula un gain
estatico para acercar todas las pistas a un mismo nivel percibido. No toca
el archivo: el gain se aplica al volumen del deck.

Cache: ~/.cache/violeta/gain.json (por ruta + mtime + tamano).
"""
import json
import os
import re
import shutil
import statistics
import subprocess
import threading

CACHE_PATH = os.path.join(os.path.expanduser("~/.cache/violeta"), "gain.json")
TARGET_DB = -13.0
MIN_GAIN = -12.0
MAX_GAIN = 3.0
WINDOWS = (0.2, 0.4, 0.6, 0.8)
WINDOW_SECS = 12.0

_MEAN_RE = re.compile(r"mean_volume:\s*(-?\d+(?:\.\d+)?) dB")
_lock = threading.Lock()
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


def gain_from_means(means, target=TARGET_DB):
    """Gain (dB) para llevar el nivel medido al objetivo, con topes."""
    values = [float(v) for v in means if v is not None]
    if not values:
        return None
    gain = target - statistics.median(values)
    return round(max(MIN_GAIN, min(MAX_GAIN, gain)), 2)


def _duration(path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            capture_output=True, text=True, timeout=15).stdout.strip()
        return float(out) if out else None
    except Exception:
        return None


def _mean_db(path, start, secs=WINDOW_SECS):
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "info",
           "-ss", "%.2f" % max(0.0, start), "-t", "%.2f" % secs,
           "-i", path, "-af", "volumedetect", "-f", "null", "-"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    except Exception:
        return None
    match = _MEAN_RE.search(res.stderr or "")
    return float(match.group(1)) if match else None


def measure_gain_db(path):
    """Calcula el gain midiendo 4 ventanas (mediana). None si no se puede."""
    if not path or not os.path.isfile(path):
        return None
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return None
    duration = _duration(path)
    if not duration or duration <= 0:
        return None
    means = []
    for frac in WINDOWS:
        start = max(0.0, duration * frac - WINDOW_SECS / 2.0)
        val = _mean_db(path, start)
        if val is not None:
            means.append(val)
    return gain_from_means(means)


def cached_gain_db(path):
    """Gain ya medido para esa ruta (rapido, sin subprocess)."""
    if not path:
        return None
    with _lock:
        entry = _load_cache().get(path)
    if isinstance(entry, dict) and entry.get("stamp") == _stamp(path):
        return entry.get("gain_db")
    return None


def gain_db(path):
    """Gain para la pista: cache o medicion nueva (bloquea ~0.3-0.6 s)."""
    hit = cached_gain_db(path)
    if hit is not None:
        return hit
    measured = measure_gain_db(path)
    if measured is None:
        return None
    with _lock:
        cache = _load_cache()
        cache[path] = {"stamp": _stamp(path), "gain_db": measured}
        _save_cache(cache)
    return measured
