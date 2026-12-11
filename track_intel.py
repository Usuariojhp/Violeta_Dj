#!/usr/bin/env python3
"""
track_intel.py - Enriquece las pistas con metadatos reales (mutagen) y,
si se pide, BPM (librosa opcional) y tonalidad por croma con numpy + ffmpeg
(sin dependencias nuevas).

Todo se cachea en ~/.cache/ai_dj/intel.json (por ruta + mtime + tamano),
asi que el segundo escaneo es instantaneo. En Android/Termux donde librosa
pesa demasiado, el modo heuristico deduce energia por nombre/carpeta/genero.
"""
import os
import json
import shutil
import subprocess
import threading

CACHE_PATH = os.path.join(os.path.expanduser("~/.cache/ai_dj"), "intel.json")

# Rueda de Camelot: clase de tono -> (numero, letra) segun modo
PITCH_CLASS = {"C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5,
               "F#": 6, "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11}

GENRE_ENERGY = {
    "reggaeton": 0.95, "electro": 0.9, "techno": 0.92, "house": 0.88,
    "pop": 0.75, "rock": 0.8, "metal": 0.88, "punk": 0.85, "trap": 0.85,
    "hip hop": 0.8, "rap": 0.8, "cumbia": 0.85, "salsa": 0.88,
    "jazz": 0.4, "blues": 0.35, "clasica": 0.3, "clásico": 0.3,
    "ambient": 0.15, "lofi": 0.3, "acustico": 0.4, "acústico": 0.4,
    "balada": 0.35, "romantico": 0.35, "romántico": 0.35, "infantil": 0.5,
    "bailable": 0.9, "dance": 0.9, "edm": 0.92, "trance": 0.9,
}

KEY_ALIAS = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"}

# Perfiles de Krumhansl-Kessler para estimar tonalidad por croma.
KK_MAJOR = [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66,
            2.29, 2.88]
KK_MINOR = [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69,
            3.34, 3.17]
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#",
              "B"]

# Etiquetas donde suele venir la tonalidad (ID3 / Vorbis / MP4).
KEY_TAGS = ("TKEY", "key", "KEY", "initialkey", "INITIALKEY",
            "----:com.apple.iTunes:initialkey", "----:com.apple.iTunes:KEY")

KEY_SAMPLE_SECS = 30.0
KEY_MIN_HZ = 55.0        # A1
KEY_MAX_HZ = 2093.0      # C7
# Margen minimo frente a la mejor tonalidad incompatible. Mas bajo = se
# aceptan claves dudosas y el fundido se acorta sin motivo.
KEY_MIN_MARGIN = 0.02
# Contrastre minimo del croma (picos vs mediana). El ruido queda en ~1.0.
KEY_MIN_CONTRAST = 1.25

_key_lock = threading.Lock()
_key_inflight = set()


def _load_cache():
    try:
        with open(CACHE_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cache(cache):
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    try:
        tmp = CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cache, f, ensure_ascii=False)
        os.replace(tmp, CACHE_PATH)
    except Exception:
        pass


def _stamp(path):
    try:
        st = os.stat(path)
        return "%d-%d" % (int(st.st_mtime), int(st.st_size))
    except OSError:
        return None


def _major_number(pc):
    """Numero Camelot de una tonalidad mayor (C major = 8)."""
    return ((pc * 7 + 7) % 12) + 1


def camelot_from_key(key_str):
    """'A minor' -> '8A', 'C major' -> '8B'. None si no se puede mapear."""
    if not key_str:
        return None
    parts = key_str.strip().split()
    if len(parts) < 2:
        return None
    tonic, mode = parts[0], parts[1].lower()
    tonic = KEY_ALIAS.get(tonic, tonic)
    if tonic not in PITCH_CLASS:
        return None
    pc = PITCH_CLASS[tonic]
    if mode.startswith("minor") or mode in ("min", "m"):
        # la relativa mayor esta 3 semitonos arriba: A minor -> C major
        pc = (pc + 3) % 12
        return "%dA" % _major_number(pc)
    return "%dB" % _major_number(pc)


def camelot_compatible(a, b):
    """Mezcla armonica: mismo numero, +-1 numero misma letra, o relativo."""
    if not a or not b or a == b:
        return True
    try:
        na, la = int(a[:-1]), a[-1].upper()
        nb, lb = int(b[:-1]), b[-1].upper()
    except Exception:
        return True
    if la == lb and abs((na - nb) % 12) in (0, 1):
        return True
    if na == nb and la != lb:
        return True  # relativa mayor/menor
    return (na - nb) % 12 in (1, 11) and la == lb


def normalize_key_name(text):
    """'Am' / 'Amin' / 'F#m' / 'Bb major' -> 'A minor' / 'F# minor' / 'Bb major'."""
    if not text:
        return None
    value = str(text).strip().replace("♯", "#").replace("♭", "b")
    if not value:
        return None
    parts = value.split()
    head = parts[0]
    rest = " ".join(parts[1:]).strip().lower()

    # Nota y modo: vienen pegados en "Am", "Amin7" o "F#m", separados en
    # "A minor", o sin modo en "C#".
    tonic = head[:1].upper()
    tail = head[1:]
    if tail[:1] in ("#", "b"):
        tonic += tail[0]
        tail = tail[1:]
    mode = tail.lower()
    if tail == "M":          # "A#M": la M mayuscula es mayor
        mode = "major"
    if rest:
        mode = rest
    tonic = KEY_ALIAS.get(tonic, tonic)
    if tonic not in PITCH_CLASS:
        return None
    if not mode:
        return "%s major" % tonic
    if mode.startswith("min") or mode in ("m", "-"):
        return "%s minor" % tonic
    if mode.startswith("maj"):
        return "%s major" % tonic
    return None


def key_to_camelot(raw):
    """'A minor', 'Am', '8A'... -> Camelot ('8A'). None si no se entiende."""
    if not raw:
        return None
    text = str(raw).strip()
    if text and text[:-1].isdigit() and text[-1] in ("A", "B", "a", "b"):
        number = int(text[:-1])
        if 1 <= number <= 12:
            return "%d%s" % (number, text[-1].upper())
    return camelot_from_key(normalize_key_name(text))


def _tag_text(value):
    """Texto de un tag de mutagen (ID3, Vorbis, MP4) sin depender del tipo."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    text = getattr(value, "text", value)
    if isinstance(text, (list, tuple)):
        text = text[0] if text else ""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "ignore")
    return str(text).strip()


def camelot_to_key(camelot):
    """'8A' -> 'A minor', '8B' -> 'C major'. None si no es Camelot."""
    text = str(camelot or "").strip()
    if len(text) < 2 or text[-1] not in ("A", "B", "a", "b"):
        return None
    if not text[:-1].isdigit():
        return None
    number = int(text[:-1])
    if not 1 <= number <= 12:
        return None
    # inversa de _major_number: pc = ((n - 8) * 7) mod 12
    major_pc = ((number - 8) * 7) % 12
    if text[-1] in ("A", "a"):
        return "%s minor" % NOTE_NAMES[(major_pc - 3) % 12]
    return "%s major" % NOTE_NAMES[major_pc]


def _key_from_mutagen(audio):
    tags = getattr(audio, "tags", None)
    if not tags:
        return None
    for tag in KEY_TAGS:
        try:
            if tag in tags:
                raw = _tag_text(tags[tag])
                key = normalize_key_name(raw)
                if key:
                    return key
                # Algunos editores guardan la clave ya en Camelot ("8A").
                camelot = key_to_camelot(raw)
                if camelot:
                    return camelot_to_key(camelot)
        except Exception:
            continue
    return None


def key_from_tags(path):
    """Tonalidad desde tags embebidos (initialkey / TKEY). Rapido y fiable."""
    if not path or not os.path.isfile(path):
        return None
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(path)
    except Exception:
        return None
    return _key_from_mutagen(audio) if audio is not None else None


def _audio_duration(path):
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(path)
        if audio is not None and audio.info:
            return float(audio.info.length)
    except Exception:
        pass
    return None


def _decode_mono(path, start, secs, sr=11025):
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error",
           "-ss", "%.2f" % max(0.0, start), "-t", "%.2f" % secs, "-i", path,
           "-ac", "1", "-ar", str(sr), "-f", "f32le", "-acodec", "pcm_f32le",
           "-"]
    try:
        return subprocess.run(cmd, capture_output=True, timeout=45).stdout
    except Exception:
        return None


def chroma_vector(samples, sr):
    """Croma de 12 clases (0=C ... 11=B) por FFT. None sin numpy o sin senal."""
    try:
        import numpy as np
    except Exception:
        return None
    y = np.asarray(samples, dtype=np.float32)
    if y.size < sr:              # menos de 1 s: no alcanza para decidir nada
        return None
    win = 2048 if sr <= 12000 else 4096
    hop = win // 2
    frames = 1 + (y.size - win) // hop
    if frames < 8:
        return None
    idx = (np.arange(frames)[:, None] * hop + np.arange(win)[None, :])
    blocks = y[idx] * np.hanning(win)[None, :]
    # Espectro de potencia: conserva los picos armonicos. Con magnitud log el
    # croma de cualquier cosa (hasta ruido) queda casi plano y la clave es azar.
    mags = np.abs(np.fft.rfft(blocks, axis=1)) ** 2
    freqs = np.fft.rfftfreq(win, 1.0 / sr)
    usable = (freqs >= KEY_MIN_HZ) & (freqs <= KEY_MAX_HZ)
    if not usable.any():
        return None
    mags = mags[:, usable]
    classes = np.mod(np.round(69.0 + 12.0 * np.log2(freqs[usable] / 440.0)),
                     12).astype(int)
    chroma = np.zeros(12)
    for pc in range(12):
        sel = classes == pc
        if sel.any():
            # media por clase: con la suma, las clases agudas (mas bins por
            # semitono) dominan aunque no suenen.
            chroma[pc] = float(mags[:, sel].mean(axis=1).sum())
    total = float(chroma.sum())
    if total <= 0:
        return None
    return chroma / total


def chroma_contrast(chroma):
    """Picos vs mediana del croma. Ruido ~1.0; musica tonal, 2 o mas."""
    try:
        values = sorted(float(v) for v in chroma)
    except Exception:
        return 0.0
    if not values:
        return 0.0
    median = values[len(values) // 2]
    return values[-1] / median if median > 0 else 0.0


def key_from_chroma(chroma):
    """Tonalidad dominante (Krumhansl-Kessler). None si es dudosa.

    La confianza se mide contra la mejor tonalidad *incompatible* en la
    rueda Camelot: si una relativa o vecina puntua igual, la clave sirve
    igual para mezclar; si puntua igual una lejana, no se arriesga.
    """
    try:
        import numpy as np
    except Exception:
        return None
    try:
        chroma = np.asarray(chroma, dtype=float)
    except Exception:
        return None
    if chroma.size != 12 or not np.isfinite(chroma).all() or chroma.sum() <= 0:
        return None
    if float(np.std(chroma)) <= 0:
        return None      # croma plano: no hay tonalidad que elegir
    scores = {}
    for tonic in range(12):
        for mode, profile in (("major", KK_MAJOR), ("minor", KK_MINOR)):
            corr = float(np.corrcoef(chroma, np.roll(profile, tonic))[0, 1])
            if np.isfinite(corr):
                scores["%s %s" % (NOTE_NAMES[tonic], mode)] = corr
    if not scores:
        return None
    best = max(scores, key=scores.get)
    best_camelot = camelot_from_key(best)
    if not best_camelot:
        return None
    rival = None
    for name, corr in scores.items():
        candidate = camelot_from_key(name)
        if candidate and not camelot_compatible(best_camelot, candidate):
            rival = corr if rival is None else max(rival, corr)
    if rival is not None and scores[best] - rival < KEY_MIN_MARGIN:
        return None
    return best


def _key_sample_starts(path, seconds):
    duration = _audio_duration(path) or 0.0
    if duration > seconds * 2 + 5:
        # Dos tramos separados (no el inicio, que suele ser intro).
        return [duration * 0.2, duration * 0.65]
    return [0.0]


def analyze_key(path, seconds=KEY_SAMPLE_SECS):
    """Tonalidad con numpy + ffmpeg, sin librosa. None si no es fiable.

    Se analizan dos tramos de la pista y solo se acepta si coinciden en la
    rueda Camelot: una ventana sola puede salir de una seccion rara.
    """
    if not path or not os.path.isfile(path) or not shutil.which("ffmpeg"):
        return None
    try:
        import numpy as np
    except Exception:
        return None
    found = []
    for start in _key_sample_starts(path, seconds):
        raw = _decode_mono(path, start, seconds)
        if not raw:
            continue
        samples = np.frombuffer(raw, dtype=np.float32)
        chroma = chroma_vector(samples, 11025)
        if chroma is None:
            continue
        contrast = chroma_contrast(chroma)
        if contrast < KEY_MIN_CONTRAST:
            continue
        key = key_from_chroma(chroma)
        if key:
            found.append((key, contrast))
    if not found:
        return None
    if len(found) == 1:
        # Una sola ventana disponible (pista corta): se pide mas contraste.
        key, contrast = found[0]
        return key if contrast >= KEY_MIN_CONTRAST * 1.5 else None
    found.sort(key=lambda item: item[1], reverse=True)
    best = found[0][0]
    best_camelot = camelot_from_key(best)
    for key, _ in found[1:]:
        if not camelot_compatible(best_camelot, camelot_from_key(key)):
            return None
    return best


def _detect_librosa(path):
    """(bpm, key) con librosa si esta instalado; (None, None) si no."""
    try:
        import librosa
    except Exception:
        return None, None
    try:
        y, sr = librosa.load(path, sr=22050, mono=True, duration=90)
        if y.size == 0:
            return None, None
        import numpy as np
        tempo, _ = librosa.beat.beat_track(y=y, sr=sr)
        # librosa 1.x devuelve un array de 1 elemento: float(array) rompe
        # con numpy 2, y el except se comia el BPM en silencio.
        tempo = float(np.atleast_1d(tempo)[0]) if tempo is not None else 0.0
        try:
            from beatdetect import fold_bpm
            tempo = fold_bpm(tempo) or 0.0
        except Exception:
            pass
        bpm = round(tempo, 1) if tempo > 0 else None
        chroma = librosa.feature.chroma_cqt(y=y, sr=sr).mean(axis=1)
        return bpm, key_from_chroma(chroma)
    except Exception:
        return None, None


def detect_bpm_key(path):
    """Devuelve (bpm, key). El BPM usa librosa; la tonalidad no lo necesita."""
    bpm, key = _detect_librosa(path)
    if key is None:
        key = key_from_tags(path) or analyze_key(path)
    return bpm, key


def _duration_seconds(track):
    return float(track.get("duration") or 0) or 0.0


def heuristic_energy(track):
    """Energia estimada 0-1 sin analizar audio (para Termux / rapidez)."""
    blob = " ".join(str(track.get(k) or "").lower()
                    for k in ("filename", "folder", "artist", "title", "genre"))
    energy = None
    for word, val in GENRE_ENERGY.items():
        if word in blob:
            energy = val if energy is None else max(energy, val)
    if energy is None:
        energy = 0.5
    return min(1.0, max(0.05, energy))


def _read_tags(path):
    """(duration, genre, key) desde tags embebidos. Rapido y sin librosa."""
    duration = genre = tag_key = None
    if not path or not os.path.isfile(path):
        return duration, genre, tag_key
    try:
        from mutagen import File as MutagenFile
        audio = MutagenFile(path)
    except Exception:
        return duration, genre, tag_key
    if audio is None:
        return duration, genre, tag_key
    try:
        if audio.info:
            duration = float(audio.info.length)
        tags = audio.tags or {}
        for tag in ("TCON", "genre", "GENRE"):
            if tag in tags:
                genre = _tag_text(tags[tag]) or None
                break
    except Exception:
        pass
    return duration, genre, _key_from_mutagen(audio)


def _store_entry(track, cache, cache_key, stamp, duration, genre, key, bpm,
                 key_checked=False):
    """Actualiza la pista y la cache con lo resuelto para ella."""
    camelot = key_to_camelot(key) if key else None
    enriched = {"stamp": stamp, "duration": duration, "genre": genre,
                "bpm": bpm, "key": key, "camelot": camelot,
                "key_checked": bool(key_checked or key)}
    for field in ("duration", "genre", "bpm", "key", "camelot"):
        if enriched.get(field) is not None:
            track[field] = enriched[field]
    track["energy"] = heuristic_energy(track)
    cache[cache_key] = dict(enriched, energy=track["energy"])


def _analyze_many(paths, workers=4):
    """Analiza BPM/clave en paralelo (ffmpeg suelta el GIL)."""
    def one(path):
        try:
            return detect_bpm_key(path)
        except Exception:
            return (None, None)

    if len(paths) <= 1 or workers <= 1:
        return [one(path) for path in paths]
    try:
        from concurrent.futures import ThreadPoolExecutor
    except Exception:
        return [one(path) for path in paths]
    with ThreadPoolExecutor(max_workers=min(workers, len(paths))) as pool:
        return list(pool.map(one, paths))


def enrich_tracks(tracks, use_audio=False, force=False, workers=4):
    """Completa cada track con: artist, title, duration, genre, bpm, key,
    energy (0-1). Devuelve la lista de tracks modificada y el reporte.

    Los tags embebidos se leen siempre (la clave tambien); `use_audio`
    agrega el analisis de audio, ahora tambien sin librosa.
    """
    cache = _load_cache()
    updated = 0
    pending = []

    for track in tracks:
        path = track.get("path", "")
        cache_key = path or track.get("filename", "?")
        entry = cache.get(cache_key)
        stamp = _stamp(path)
        if entry and entry.get("stamp") == stamp and not force:
            for field in ("duration", "genre", "bpm", "key", "camelot",
                          "energy"):
                value = entry.get(field)
                if value is not None:
                    track[field] = value
            # Caches viejas guardaban `key` sin `camelot`: se reconstruye.
            if not track.get("camelot") and track.get("key"):
                track["camelot"] = key_to_camelot(track["key"])
            continue

        duration, genre, tag_key = _read_tags(path)
        if not duration and track.get("duration"):
            duration = track["duration"]

        if use_audio and os.path.isfile(path):
            pending.append({"track": track, "cache_key": cache_key,
                            "stamp": stamp, "duration": duration,
                            "genre": genre, "tag_key": tag_key})
            continue

        _store_entry(track, cache, cache_key, stamp, duration, genre,
                     tag_key, None, key_checked=bool(tag_key))
        updated += 1

    if pending:
        results = _analyze_many([item["track"]["path"] for item in pending],
                                workers)
        for item, (bpm, audio_key) in zip(pending, results):
            key = item["tag_key"] or audio_key
            _store_entry(item["track"], cache, item["cache_key"],
                         item["stamp"], item["duration"], item["genre"],
                         key, bpm, key_checked=True)
            updated += 1

    _save_cache(cache)
    for track in tracks:
        if track.get("energy") is None:
            track["energy"] = heuristic_energy(track)
    return tracks, {"enriched": updated, "total": len(tracks),
                    "audio_analysis": bool(use_audio)}


def cached_entry(path):
    """Entrada de cache valida por ruta + mtime, o None."""
    if not path:
        return None
    try:
        entry = _load_cache().get(path)
    except Exception:
        return None
    if entry and entry.get("stamp") == _stamp(path):
        return entry
    return None


def cached_key(path):
    """{'key', 'camelot'} si ya se analizaron, o None."""
    entry = cached_entry(path)
    if not entry:
        return None
    key = entry.get("key")
    camelot = entry.get("camelot") or (key_to_camelot(key) if key else None)
    if not camelot:
        return None
    return {"key": key, "camelot": camelot}


def prefetch_key(path):
    """Analiza la tonalidad en segundo plano y la deja en la cache.

    Asi la mezcla armonica funciona sin pasar `--enrich-audio`: la pista
    siguiente se analiza mientras suena la actual.
    """
    if not path or not os.path.isfile(path):
        return
    entry = cached_entry(path)
    if entry and (entry.get("camelot") or entry.get("key_checked")):
        return
    with _key_lock:
        if path in _key_inflight:
            return
        _key_inflight.add(path)

    def work():
        try:
            bpm, key = detect_bpm_key(path)
            with _key_lock:
                cache = _load_cache()
                current = cache.get(path)
                stamp = _stamp(path)
                if not current or current.get("stamp") != stamp:
                    current = {"stamp": stamp}
                current["key"] = key
                current["camelot"] = key_to_camelot(key) if key else None
                if bpm:
                    current["bpm"] = bpm
                current["key_checked"] = True
                cache[path] = current
                _save_cache(cache)
        except Exception:
            pass
        finally:
            with _key_lock:
                _key_inflight.discard(path)

    threading.Thread(target=work, daemon=True).start()
