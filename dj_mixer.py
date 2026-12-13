#!/usr/bin/env python3
"""
dj_mixer.py - Motor de mezcla en tiempo real con doble deck (Deck A / Deck B),
ducking para la voz del DJ y crossfade fluido usando MPV IPC.

Mejoras: volumen maestro, lock de crossfade (evita peleas de volumen) y
timeout de seguridad en el ducking de la voz.
"""
import os
import math
import time
import json
import socket
import tempfile
import subprocess
import threading

import beatdetect
import loudness


def crossfade_gains(pct):
    """Curvas equal-power: la suma de potencias se mantiene constante.

    Evita el hueco de ~3 dB que produce un fundido lineal al 50%.
    """
    pct = max(0.0, min(1.0, float(pct)))
    return math.cos(pct * math.pi / 2), math.sin(pct * math.pi / 2)


def mix_due(status, crossfade_sec, outro_start=None):
    """True cuando conviene disparar el crossfade automatico.

    Dos disparadores: quedar poco tiempo (lookahead) o haber llegado al
    inicio del outro detectado (asi el fundido ocurre en la cola musical,
    no encima del final abrupto).
    """
    dur = float(status.get('dur') or 0.0)
    pos = float(status.get('pos') or 0.0)
    if not status.get('playing') or dur <= 8:
        return False
    # El lookahead debe cubrir el crossfade real: si el fundido dura 8 s y
    # se dispara a 4 s del final, la saliente se queda sin musica a mitad.
    lookahead = min(max(float(crossfade_sec or 0.0), 1.0) + 1.0, 12.0)
    if dur - pos <= lookahead:
        return True
    try:
        outro = float(outro_start)
    except (TypeError, ValueError):
        return False
    return outro > 0 and pos >= outro and dur - pos > lookahead


def beat_phase_offset(old_pos, old_offset, old_interval, new_pos, new_offset, new_interval):
    """Segundos a mover la entrante para alinear su beat con el de la saliente.

    La fase es periodica: el error se lleva al rango [-medio beat, +medio
    beat], que es la correccion mas corta posible.
    """
    try:
        old_interval = float(old_interval)
        new_interval = float(new_interval)
        if old_interval <= 0 or new_interval <= 0:
            return 0.0
        old_phase = ((float(old_pos) - float(old_offset)) / old_interval) % 1.0
        new_phase = ((float(new_pos) - float(new_offset)) / new_interval) % 1.0
    except (TypeError, ValueError):
        return 0.0
    error = (old_phase - new_phase) % 1.0
    if error > 0.5:
        error -= 1.0
    return error * new_interval


def harmonic_crossfade(old_track, new_track, requested):
    """Acorta el fundido si las tonalidades chocan (rueda Camelot).

    Mezclar dos claves incompatibles durante 8 s suena a choque; con 3 s el
    roce queda tapado por el ritmo. Si falta la clave, no se toca nada.
    """
    requested = float(requested or 0.0)
    if requested <= 0:
        return requested
    a = (old_track or {}).get('camelot')
    b = (new_track or {}).get('camelot')
    if not a or not b:
        return requested
    try:
        from track_intel import camelot_compatible
        compatible = camelot_compatible(a, b)
    except Exception:
        return requested
    return requested if compatible else min(requested, 3.0)

class MPVDeck:
    def __init__(self, name, socket_path):
        self.name = name
        self.socket_path = socket_path
        self.proc = None
        self.sock = None
        self.lock = threading.Lock()
        self.current_file = None
        self.target_volume = 100
        self.gain_db = 0.0          # normalizacion LUFS de la pista
        self.master_db = 0.0        # volumen maestro expresado en dB
        self.bass_db = 0.0          # atenuacion de graves (bass swap)
        self.pct = 0.0
        self.speed = 1.0
        self.track_info = None
        self.last_pos = 0.0          # ultima posicion conocida (sin IPC extra)
        self.last_dur = 0.0
        self._rid = 0
        self._buf = b""

    def start(self):
        if os.path.exists(self.socket_path):
            try:
                os.remove(self.socket_path)
            except OSError:
                pass

        cmd = [
            'mpv',
            '--idle=yes',
            '--no-video',
            '--no-terminal',
            '--volume=100',
            '--volume-max=150',
            f'--input-ipc-server={self.socket_path}'
        ]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # Conectar al socket
        for _ in range(25):
            time.sleep(0.1)
            if os.path.exists(self.socket_path):
                try:
                    self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    self.sock.connect(self.socket_path)
                    self.sock.settimeout(2.0)
                    return True
                except (socket.error, OSError):
                    pass
        raise RuntimeError(f"No se pudo conectar al IPC de {self.name} en {self.socket_path}")

    def send_command(self, cmd_list):
        """Envia un comando y espera su respuesta.

        mpv puede intercalar eventos (audio-reconfig, etc.); se descartan
        leyendo por request_id para no desincronizar el socket.
        """
        with self.lock:
            if not self.sock:
                return None
            try:
                self._rid += 1
                rid = self._rid
                msg = (json.dumps({"command": cmd_list, "request_id": rid})
                       + "\n").encode("utf-8")
                self.sock.sendall(msg)
                while True:
                    while b"\n" not in self._buf:
                        chunk = self.sock.recv(65536)
                        if not chunk:
                            return None
                        self._buf += chunk
                    line, self._buf = self._buf.split(b"\n", 1)
                    if not line.strip():
                        continue
                    try:
                        payload = json.loads(line)
                    except ValueError:
                        continue
                    if payload.get("request_id") == rid:
                        return payload
                    # Evento o respuesta vieja: ignorar.
            except Exception:
                return None
        return None

    def get_property(self, prop_name):
        res = self.send_command(["get_property", prop_name])
        if res and isinstance(res, dict) and "data" in res:
            return res["data"]
        return None

    def set_property(self, prop_name, value):
        return self.send_command(["set_property", prop_name, value])

    def load(self, filepath, start_paused=False, start=0.0):
        self.current_file = filepath
        opts = []
        if start and start > 0.05:
            opts.append("start=%.3f" % float(start))
        if start_paused:
            opts.append("pause=yes")
        cmd = ["loadfile", filepath, "replace", "-1"]
        if opts:
            cmd.append(",".join(opts))
        self.send_command(cmd)
        # `loadfile` no limpia el pause de la pista anterior: se fija siempre.
        self.set_property("pause", bool(start_paused))

    def stop(self):
        self.send_command(["stop"])
        self.current_file = None

    def pause(self, state=True):
        self.set_property("pause", state)

    def is_paused(self):
        return bool(self.get_property("pause"))

    def is_idle(self):
        return bool(self.get_property("idle-active"))

    def get_time_pos(self):
        val = self.get_property("time-pos")
        return float(val) if val is not None else 0.0

    def get_audio_pts(self):
        """Posicion audible estimada (mpv le descuenta el buffer del driver).

        `time-pos` avanza a saltos de ~50 ms; `audio-pts` lo hace de forma
        continua, asi que sirve como regla para alinear el beat.
        """
        val = self.get_property("audio-pts")
        return float(val) if isinstance(val, (int, float)) else None

    def get_duration(self):
        val = self.get_property("duration")
        return float(val) if val is not None else 0.0

    def seek(self, seconds):
        """Adelanta o retrocede la posición actual en segundos."""
        self.send_command(["seek", seconds, "relative"])

    def set_volume(self, vol):
        vol = max(0.0, min(150.0, float(vol)))
        self.set_property("volume", vol)

    def set_speed(self, value):
        """Velocidad de reproduccion (1.0 = normal). Para beatmatch."""
        with self.lock:
            if not self.sock:
                self.speed = float(value)
                return None
        try:
            value = max(0.5, min(2.0, float(value)))
        except (TypeError, ValueError):
            return None
        self.speed = value
        return self.set_property("speed", value)

    # Proteccion de picos cuando el maestro pasa de 100 (evita clipping duro).
    LIMITER = "alimiter=limit=0.98:attack=5:release=50"

    def _af_graph(self):
        """Cadena de filtros: ganancia, bass swap y limitador al final.

        La ganancia de normalizacion y el volumen maestro se aplican aca
        (no en la propiedad `volume`), asi el limitador ve la senal final:
        subir el maestro a 150 empuja la sonoridad sin recortar de golpe.
        """
        parts = []
        try:
            total_db = float(self.gain_db) + float(self.master_db)
        except (TypeError, ValueError):
            total_db = 0.0
        if abs(total_db) >= 0.05:
            parts.append("volume=%.2fdB" % total_db)
        if self.bass_db < -0.1:
            parts.append("bass=g=%.1f" % self.bass_db)
        parts.append(self.LIMITER)
        return "lavfi=[" + ",".join(parts) + "]"

    def refresh_af(self):
        return self.send_command(["af", "set", self._af_graph()])

    def set_bass_cut(self, db=0.0):
        """Atenua los graves del deck (bass swap). db>=0 limpia el filtro."""
        try:
            self.bass_db = float(db) if db is not None else 0.0
        except (TypeError, ValueError):
            self.bass_db = 0.0
        return self.refresh_af()

    def ramp_volume(self, target_vol, duration_sec=1.5, steps=15):
        """Sube o baja suavemente el volumen."""
        current_vol = self.get_property("volume")
        if current_vol is None:
            current_vol = 100.0
        else:
            current_vol = float(current_vol)

        step_delay = max(0.02, duration_sec / steps)
        vol_diff = target_vol - current_vol

        for i in range(1, steps + 1):
            new_v = current_vol + (vol_diff * (i / steps))
            self.set_volume(new_v)
            time.sleep(step_delay)

    def quit(self):
        try:
            self.send_command(["quit"])
        except Exception:
            pass
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=1.0)
            except Exception:
                pass

    def is_alive(self):
        """True si el proceso de mpv sigue vivo."""
        return self.proc is not None and self.proc.poll() is None

    def restart(self):
        """Relanza mpv y reanuda donde iba, con su tempo y filtros.

        Si mpv muere (OOM, kill, crash) el deck quedaba mudo para siempre;
        asi la musica sigue sola en la ultima posicion conocida.
        """
        filepath = self.current_file
        pos = float(self.last_pos or 0.0)
        speed = float(self.speed or 1.0)
        bass = float(self.bass_db or 0.0)
        pct = float(self.pct or 0.0)
        paused = False
        try:
            paused = bool(self.is_paused())
        except Exception:
            pass
        self.quit()
        self.sock = None
        self._buf = b""
        self.start()
        if not filepath:
            return False
        self.load(filepath, start_paused=paused, start=pos)
        self.set_speed(speed)
        self.set_bass_cut(bass)
        self.refresh_af()
        self.set_volume(pct * 100.0)
        return True


class DJMixer:
    # Beatmatch: mas de +-4% mete artefactos de time-stretch (scaletempo2).
    BEAT_RATIO_MIN = 0.96
    BEAT_RATIO_MAX = 1.04
    # Vuelta al tempo natural: pitch bend lento, no un salto audible.
    SETTLE_SECS = 10.0
    SETTLE_STEP = 0.25
    # Cada cuanto se revisa si mpv sigue vivo (sin IPC, solo poll()).
    ALIVE_CHECK_SECS = 2.0
    # Alineacion fina: se mide la fase ya sonando (audio-pts) y se cierra el
    # residuo del buffer con un micro pitch bend, sin seeks ni audio-delay.
    # Tras despausar, `audio-pts` pasa por un transitorio (empieza en la
    # posicion de carga, cae por el buffer del driver y recien ahi avanza).
    # Hay que dejar pasar ese hueco antes de medir o la muestra no vale.
    ALIGN_WARMUP = 0.20
    ALIGN_READY_SECS = 0.6   # margen para que audio-pts deje el transitorio
    ALIGN_SAMPLES = 8
    ALIGN_SAMPLE_SECS = 0.04
    ALIGN_MIN_ERR = 0.005    # menos de 5 ms no se toca
    ALIGN_MAX_ERR = 0.250    # mas de eso no es un residuo fino
    ALIGN_SECS = 4.0         # tiempo para cerrar el error
    ALIGN_MAX_EXTRA = 0.03   # +-3 % de velocidad extra como tope
    # Retardo audible al despausar: se dispara el unpause antes del beat para
    # que el primer sonido caiga en el beat. El residuo que quede lo cierra
    # la alineacion fina.
    ENTRY_LEAD_DEFAULT = 0.20

    def __init__(self):
        tmp = tempfile.gettempdir()
        self.deck_a = MPVDeck("Deck A", os.path.join(tmp, "livi_deck_a.sock"))
        self.deck_b = MPVDeck("Deck B", os.path.join(tmp, "livi_deck_b.sock"))
        self.deck_voice = MPVDeck("Voice Deck", os.path.join(tmp, "livi_voice.sock"))
        self.active_deck = None
        self.current_track = None
        self.ducking_active = False
        self.master_volume = 100.0
        self.music_duck = 1.0
        self.voice_token = 0
        self.voice_lock = threading.Lock()
        self.fade_token = 0
        self.fade_lock = threading.Lock()
        # Anticipacion del unpause (segundos). El residuo fino que quede se
        # corrige despues con `_measure_phase_error`.
        self._entry_lead = self.ENTRY_LEAD_DEFAULT
        self._alive_lock = threading.Lock()
        self._alive_checked = 0.0
        # fade: solo equal-power | bass: fade + bass swap | beat: + beatmatch
        self.mix_mode = 'beat'

    def start(self):
        self.deck_a.start()
        self.deck_b.start()
        self.deck_voice.start()
        self.active_deck = self.deck_a

    def stop(self):
        self.deck_a.quit()
        self.deck_b.quit()
        self.deck_voice.quit()

    def get_next_deck(self):
        return self.deck_b if self.active_deck == self.deck_a else self.deck_a

    @property
    def bass_enabled(self):
        return self.mix_mode in ('bass', 'beat')

    @property
    def beat_enabled(self):
        return self.mix_mode == 'beat'

    def _level(self, pct, deck=None):
        """Nivel de reproduccion del deck en % (0-100).

        Solo el crossfade y el ducking: la normalizacion LUFS y el volumen
        maestro viven en la cadena de filtros, antes del limitador.
        """
        pct = max(0.0, min(1.0, pct))
        return pct * 100.0

    def _master_db(self):
        try:
            return 20.0 * math.log10(max(float(self.master_volume), 1.0) / 100.0)
        except (TypeError, ValueError):
            return 0.0

    def _apply(self, deck, pct):
        if deck is None:
            return
        deck.pct = max(0.0, min(1.0, pct))
        # music_duck < 1 mientras habla Violeta: sin esto, cada paso del
        # crossfade devolvia la musica a volumen pleno y tapaba la voz.
        deck.set_volume(self._level(deck.pct * self.music_duck))

    def set_master_volume(self, vol):
        self.master_volume = max(0.0, min(150.0, float(vol)))
        db = self._master_db()
        for deck in (self.deck_a, self.deck_b):
            deck.master_db = db
            if deck.is_idle():
                continue
            deck.refresh_af()
            self._apply(deck, deck.pct)

    def set_volume(self, vol):
        """Compatibilidad con comandos de voz: volumen maestro absoluto."""
        self.set_master_volume(vol)

    def _attach_gain(self, deck, filepath):
        """Aplica la normalizacion cacheada; si falta, la mide en segundo plano."""
        cached = loudness.cached_gain_db(filepath)
        deck.gain_db = cached if cached is not None else 0.0
        deck.refresh_af()
        if cached is not None:
            return

        def work():
            measured = loudness.gain_db(filepath)
            if measured is None:
                return
            with self.fade_lock:
                if deck.current_file != filepath:
                    return
                try:
                    pos = deck.get_time_pos()
                except Exception:
                    pos = 0.0
                if pos > 1.5:
                    # La medicion llego con la pista ya avanzada: cambiar la
                    # ganancia aqui se oye como un salto de volumen a mitad
                    # de cancion. Queda cacheada para la proxima.
                    return
                deck.gain_db = measured
                # Cambia la ganancia en la cadena de filtros (antes del
                # limitador); el nivel de fade del deck no se toca.
                deck.refresh_af()

        threading.Thread(target=work, daemon=True).start()

    def prefetch(self, path):
        """Preanaliza BPM, sonoridad y tonalidad en segundo plano (no bloquea)."""
        beatdetect.prefetch(path)
        loudness.prefetch(path)
        try:
            from track_intel import prefetch_key
            prefetch_key(path)
        except Exception:
            pass

    @staticmethod
    def _fill_key(track_info):
        """Completa key/camelot con lo ya analizado en segundo plano."""
        if not track_info or track_info.get("camelot"):
            return
        path = track_info.get("path")
        if not path:
            return
        try:
            from track_intel import cached_key
            data = cached_key(path)
        except Exception:
            return
        if data:
            track_info.update(data)

    @staticmethod
    def _audible_pos(deck, fallback=True):
        """Posicion que se esta oyendo: `audio-pts` y, si falta, `time-pos`.

        Con `fallback=False` exige `audio-pts`: la alineacion fina no puede
        medirse con `time-pos` (avanza a saltos de ~50 ms).
        """
        getter = getattr(deck, 'get_audio_pts', None)
        if getter is not None:
            try:
                pos = getter()
            except Exception:
                pos = None
            if isinstance(pos, (int, float)) and pos > 0:
                return float(pos)
        if not fallback:
            return None
        try:
            return float(deck.get_time_pos())
        except Exception:
            return None

    def _start_on_beat(self, old_deck, new_deck, new_path, start, token):
        """Espera al beat de la saliente y arranca ahi la entrante.

        La entrante se carga pausada en la fase que calculo `sync_plan`; se
        despausa cuando la saliente llega a esa misma fase. Evita seeks
        (mpv los aplica al demuxer y la posicion audible va con buffer).
        Devuelve False si otro crossfade invalido este.
        """
        target = None
        old_interval = None
        old_off = 0.0
        old_speed = 1.0
        try:
            old_path = (getattr(old_deck, 'track_info', None) or {}).get('path')
            old_beat = beatdetect.peek(old_path) if old_path else None
            new_beat = beatdetect.peek(new_path) if new_path else None
            old_bpm = float(old_beat.get('bpm'))
            new_bpm = float(new_beat.get('bpm'))
            old_speed = float(getattr(old_deck, 'speed', 1.0) or 1.0)
            if old_bpm > 0 and new_bpm > 0:
                old_off = float(old_beat.get('offset') or 0.0)
                new_off = float(new_beat.get('offset') or 0.0)
                # La fase se mide en tiempo de pista: `audio-pts` y `time-pos`
                # avanzan con la velocidad, pero el grid es el natural.
                old_interval = 60.0 / old_bpm
                new_interval = 60.0 / new_bpm
                target = ((float(start) - new_off) / new_interval) % 1.0
        except (TypeError, ValueError, AttributeError):
            target = None
        if target is not None and old_interval:
            beat_real = old_interval / max(0.5, old_speed)
            # El audio tarda ~L en salir tras el unpause: se dispara antes.
            # El limite de 0.45 beat evita que a BPM alto el disparo caiga en
            # el beat anterior.
            lead = getattr(self, '_entry_lead', 0.0) or 0.0
            lead = min(lead, beat_real * 0.45)
            trigger = (target - (lead / beat_real)) % 1.0
            deadline = time.monotonic() + beat_real * 1.05
            while time.monotonic() < deadline:
                with self.fade_lock:
                    if token != self.fade_token:
                        new_deck.pause(False)
                        return False
                pos = self._audible_pos(old_deck)
                if pos is None:
                    break
                phase = ((pos - old_off) / old_interval) % 1.0
                distance = (trigger - phase) % 1.0
                if distance <= 0.02 or distance >= 0.98:
                    break
                time.sleep(0.01)
        new_deck.pause(False)
        return True

    def _ensure_decks_alive(self):
        """Reinicia mpv si murio. Throttled: poll() es barato, no IPC."""
        now = time.monotonic()
        last = getattr(self, '_alive_checked', 0.0)
        if now - last < self.ALIVE_CHECK_SECS:
            return
        lock = getattr(self, '_alive_lock', None)
        if lock is None or not lock.acquire(False):
            return
        try:
            self._alive_checked = now
            for deck in (self.deck_a, self.deck_b):
                proc = getattr(deck, 'proc', None)
                if proc is None or proc.poll() is None:
                    continue
                try:
                    deck.restart()
                except Exception:
                    pass
        finally:
            lock.release()

    def _measure_phase_error(self, old_deck, new_deck, new_path):
        """Residuo de alineacion medido con las dos pistas ya sonando.

        `audio-pts` es la unica regla fina: `time-pos` avanza a saltos de
        ~50 ms y su diferencia entre decks varia 100+ ms. Se toma la mediana
        de varias muestras para ignorar el transitorio del buffer.

        Devuelve la velocidad extra a aplicar (dimensionless, con tope) o 0.0
        si no hay nada que corregir o falta informacion de beat.
        """
        if not self.beat_enabled:
            return 0.0
        old_path = (getattr(old_deck, 'track_info', None) or {}).get('path')
        old_beat = beatdetect.peek(old_path) if old_path else None
        new_beat = beatdetect.peek(new_path) if new_path else None
        if not old_beat or not new_beat:
            return 0.0
        try:
            old_bpm = float(old_beat.get('bpm'))
            new_bpm = float(new_beat.get('bpm'))
            old_off = float(old_beat.get('offset') or 0.0)
            new_off = float(new_beat.get('offset') or 0.0)
        except (TypeError, ValueError):
            return 0.0
        if old_bpm <= 0 or new_bpm <= 0:
            return 0.0
        # `audio-pts` es imprescindible y no existe en los decks de prueba:
        # sin el, `time-pos` no tiene resolucion para esto.
        if not (hasattr(old_deck, 'get_audio_pts')
                and hasattr(new_deck, 'get_audio_pts')):
            return 0.0

        old_interval = 60.0 / old_bpm
        new_interval = 60.0 / new_bpm
        time.sleep(self.ALIGN_WARMUP)

        # Tras despausar, audio-pts puede quedar en la posicion de carga o
        # negativo mientras el driver vacia su buffer. Se espera a que los
        # dos decks reporten una posicion audible positiva.
        deadline = time.monotonic() + self.ALIGN_READY_SECS
        while True:
            old_pos = self._audible_pos(old_deck, fallback=False)
            new_pos = self._audible_pos(new_deck, fallback=False)
            if old_pos is not None and new_pos is not None and new_pos > 0:
                break
            if time.monotonic() >= deadline:
                return 0.0
            time.sleep(0.02)

        samples = []
        for _ in range(self.ALIGN_SAMPLES):
            old_pos = self._audible_pos(old_deck, fallback=False)
            new_pos = self._audible_pos(new_deck, fallback=False)
            if old_pos is None or new_pos is None or new_pos <= 0:
                if not samples:
                    return 0.0
                break
            samples.append(beat_phase_offset(old_pos, old_off, old_interval,
                                             new_pos, new_off, new_interval))
            time.sleep(self.ALIGN_SAMPLE_SECS)
        if len(samples) < 3:
            return 0.0

        samples.sort()
        err = samples[len(samples) // 2]
        # Un error de medio beat no es un residuo fino: fallo el plan grueso.
        if abs(err) > min(self.ALIGN_MAX_ERR, new_interval * 0.45):
            return 0.0
        if abs(err) < self.ALIGN_MIN_ERR:
            return 0.0
        extra = err / self.ALIGN_SECS
        return max(-self.ALIGN_MAX_EXTRA, min(self.ALIGN_MAX_EXTRA, extra))

    def _settle_speed(self, deck, from_ratio, token):
        """Devuelve el tempo natural con un pitch bend de ~10 s.

        Se hace despues del fundido (la saliente ya esta muda) y en pasos
        de ~0.1%, para que no se perciba el cambio. Un salto seco a 1.0
        con la pista a volumen pleno sonaba a tiron.
        """
        steps = max(8, int(self.SETTLE_SECS / self.SETTLE_STEP))
        for i in range(1, steps + 1):
            with self.fade_lock:
                if token != self.fade_token:
                    return
                deck.set_speed(from_ratio + (1.0 - from_ratio) * i / steps)
            time.sleep(self.SETTLE_STEP)

    def sync_plan(self, old_deck, new_path):
        """Ratio de velocidad y segundo de entrada para beatmatch.

        Si falta BPM o el ratio se va de +-4%, devuelve (1.0, 0.0) y se hace
        un fade normal.
        """
        if not self.beat_enabled or old_deck is None or not old_deck.track_info:
            return 1.0, 0.0
        old_path = old_deck.track_info.get('path')
        old_beat = beatdetect.peek(old_path) if old_path else None
        new_beat = beatdetect.peek(new_path) if new_path else None
        if not old_beat or not new_beat:
            return 1.0, 0.0
        try:
            old_bpm = float(old_beat.get('bpm'))
            new_bpm = float(new_beat.get('bpm'))
        except (TypeError, ValueError):
            return 1.0, 0.0
        if old_bpm <= 0 or new_bpm <= 0:
            return 1.0, 0.0
        old_speed = float(getattr(old_deck, 'speed', 1.0) or 1.0)
        ratio = (old_bpm * old_speed) / new_bpm
        # +-4%: mas alla, scaletempo2 mete artefactos sobre todo en voces.
        if ratio < self.BEAT_RATIO_MIN or ratio > self.BEAT_RATIO_MAX:
            return 1.0, 0.0
        if abs(ratio - 1.0) < 0.003:
            ratio = 1.0
        start = 0.0
        try:
            old_pos = self._audible_pos(old_deck)
            old_off = float(old_beat.get('offset') or 0.0)
            new_off = float(new_beat.get('offset') or 0.0)
            # La fase vive en tiempo de pista: el intervalo es el natural.
            old_interval = 60.0 / old_bpm
            new_interval = 60.0 / new_bpm
            # Referencia de fase cerca del inicio: cualquier beat sirve, el
            # grid es periodico. Asi no saltamos 30 s de intro.
            old_ref = old_off % old_interval
            new_ref = new_off % new_interval
            phase = ((old_pos - old_ref) % old_interval) / old_interval
            start = new_ref + phase * new_interval
            # Si la entrante tiene intro, entrar despues de ella manteniendo
            # la fase (se avanza en multiplos de beat, no se rompe el grid).
            intro_end = float(new_beat.get('intro_end') or 0.0)
            if intro_end > start and intro_end <= 20.0:
                beats_in = math.ceil((intro_end - start) / new_interval)
                start += beats_in * new_interval
            if start > 20.0:
                start = 0.0
        except Exception:
            start = 0.0
        return ratio, start

    def mix_due(self, status, crossfade_sec=None):
        """True cuando toca disparar el crossfade automatico."""
        path = (self.current_track or {}).get('path')
        outro_start = None
        if path:
            data = beatdetect.peek(path) or {}
            outro_start = data.get('outro_start')
        xf = 3.0 if crossfade_sec is None else crossfade_sec
        return mix_due(status, xf, outro_start)

    def harmonic_crossfade(self, old_track, new_track, requested):
        """Acorta el fundido si las tonalidades chocan (Camelot)."""
        return harmonic_crossfade(old_track, new_track, requested)

    def play_track(self, track_info, crossfade_sec=4.0):
        """Reproduce una pista. Si ya hay una sonando, hace crossfade suave."""
        self._ensure_decks_alive()
        filepath = track_info['path']
        self.current_track = track_info
        self._fill_key(track_info)
        self.prefetch(filepath)

        # Si no hay musica sonando, arrancar directo
        if not self.active_deck or self.active_deck.is_idle():
            deck = self.deck_a
            self.active_deck = deck
            deck.track_info = track_info
            deck.set_speed(1.0)
            deck.set_bass_cut(0.0)
            self._attach_gain(deck, filepath)
            self._apply(deck, 1.0)
            deck.load(filepath)
            return

        old_deck = self.active_deck
        new_deck = self.get_next_deck()
        self._fill_key(old_deck.track_info)

        # Claves incompatibles (Camelot): fundido mas corto para que no roce.
        crossfade_sec = harmonic_crossfade(old_deck.track_info, track_info,
                                           crossfade_sec)

        # Si queda menos musica que el fundido pedido, se acorta: la saliente
        # llegaria al final y el fundido seguiria sobre silencio (bache).
        remaining = max(0.0, getattr(old_deck, 'last_dur', 0.0)
                        - getattr(old_deck, 'last_pos', 0.0))
        if remaining > 0:
            crossfade_sec = min(crossfade_sec, max(1.5, remaining - 0.5))

        # Invalidar cualquier crossfade anterior en curso
        with self.fade_lock:
            self.fade_token += 1
            token = self.fade_token

        ratio, start = (1.0, 0.0)
        if crossfade_sec > 0:
            ratio, start = self.sync_plan(old_deck, filepath)

        new_deck.track_info = track_info
        new_deck.set_speed(ratio)
        new_deck.set_bass_cut(-18.0 if self.bass_enabled else 0.0)
        old_deck.set_bass_cut(0.0)
        self._attach_gain(new_deck, filepath)
        self._apply(new_deck, 0.0)
        new_deck.load(filepath, start_paused=crossfade_sec > 0, start=start)
        self.active_deck = new_deck

        # Sin crossfade: cambio instantaneo (el atajo X puede dejarlo en 0 s).
        if crossfade_sec <= 0:
            self._apply(new_deck, 1.0)
            with self.fade_lock:
                if token == self.fade_token:
                    old_deck.stop()
                    old_deck.set_speed(1.0)
                    old_deck.set_bass_cut(0.0)
            return

        # Crossfade en hilo para no bloquear el loop principal
        old_start = max(0.0, min(1.0, getattr(old_deck, 'pct', 1.0)))

        def do_crossfade():
            # La entrante se despausa en el beat de la saliente: la mezcla
            # arranca alineada aunque la carga haya tardado.
            if not self._start_on_beat(old_deck, new_deck, filepath, start,
                                       token):
                return
            # Residuo del buffer de mpv: se mide ya sonando y se cierra con
            # un micro pitch bend mientras la entrante sigue casi muda.
            try:
                extra = self._measure_phase_error(old_deck, new_deck, filepath)
            except Exception:
                extra = 0.0
            align_until = time.monotonic() + self.ALIGN_SECS
            with self.fade_lock:
                if token != self.fade_token:
                    return
                if extra:
                    new_deck.set_speed(ratio + extra)
            steps = max(10, int(crossfade_sec * 10))  # un paso cada ~100 ms
            delay = max(0.02, crossfade_sec / steps)
            swapped = False
            for i in range(1, steps + 1):
                with self.fade_lock:
                    # Si llego un nuevo crossfade, cedemos el control de los decks
                    if token != self.fade_token:
                        return
                    if extra and time.monotonic() >= align_until:
                        new_deck.set_speed(ratio)
                        extra = 0.0
                    out_pct, in_pct = crossfade_gains(i / steps)
                    self._apply(old_deck, old_start * out_pct)
                    self._apply(new_deck, in_pct)
                    if self.bass_enabled and not swapped and i * 2 >= steps:
                        # Bass swap: los graves pasan del saliente al entrante.
                        old_deck.set_bass_cut(-18.0)
                        new_deck.set_bass_cut(0.0)
                        swapped = True
                time.sleep(delay)
            with self.fade_lock:
                if token != self.fade_token:
                    return
                if extra:
                    new_deck.set_speed(ratio)
                old_deck.stop()
                old_deck.set_speed(1.0)
                old_deck.set_bass_cut(0.0)
            # El tempo de la entrante vuelve a 1.0 despues del fundido, con un
            # pitch bend lento: un salto seco a volumen pleno se oia "rayado".
            if abs(ratio - 1.0) > 0.002:
                self._settle_speed(new_deck, ratio, token)

        t = threading.Thread(target=do_crossfade, daemon=True)
        t.start()

    def _music_decks(self):
        return [d for d in (self.deck_a, self.deck_b)
                if d is not None and not d.is_idle()]

    def play_voice_with_ducking(self, voice_audio_path, duck_pct=0.15, duck_time=0.4, max_wait=30.0):
        """Baja la musica (ducking), habla Livi y la restaura.

        Se bajan los DOS decks y se mantiene `music_duck` durante la locucion:
        un crossfade en curso ya no puede subir la musica encima de la voz.
        """
        with self.voice_lock:
            self.voice_token += 1
            token = self.voice_token
        self.ducking_active = True
        self.music_duck = max(0.0, min(1.0, duck_pct))
        try:
            for deck in self._music_decks():
                deck.ramp_volume(self._level(deck.pct * self.music_duck, deck),
                                 duration_sec=duck_time, steps=8)

            # La voz va un 10% sobre el maestro: se entiende incluso sobre
            # pistas muy comprimidas (la normalizacion puede subir el deck).
            self.deck_voice.set_volume(min(150.0, self._level(1.0) * 1.10))
            self.deck_voice.load(voice_audio_path)

            waited = 0.0
            while waited < max_wait:
                if token != self.voice_token:
                    return
                if self.deck_voice.is_idle():
                    break
                time.sleep(0.1)
                waited += 0.1
        finally:
            with self.voice_lock:
                vigente = token == self.voice_token
            if vigente:
                self.music_duck = 1.0
                for deck in self._music_decks():
                    deck.ramp_volume(self._level(deck.pct, deck),
                                     duration_sec=duck_time, steps=8)
                self.deck_voice.stop()
                self.ducking_active = False

    def seek(self, seconds):
        """Adelanta o retrocede segundos en la pista activa."""
        if self.active_deck and not self.active_deck.is_idle():
            self.active_deck.seek(seconds)

    def toggle_pause(self):
        if self.active_deck:
            new_state = not self.active_deck.is_paused()
            self.active_deck.pause(new_state)
            return new_state
        return False

    def get_status(self):
        self._ensure_decks_alive()
        if not self.active_deck or self.active_deck.is_idle():
            return {
                'playing': False,
                'track': None,
                'pos': 0.0,
                'dur': 0.0,
                'paused': False,
                'ducking': self.ducking_active
            }

        pos = self.active_deck.get_time_pos()
        dur = self.active_deck.get_duration()
        paused = self.active_deck.is_paused()
        # Se guarda para que play_track pueda acortar el fundido sin otra
        # consulta al socket (el hilo del mixer no debe bloquearse).
        self.active_deck.last_pos = pos
        self.active_deck.last_dur = dur

        return {
            'playing': True,
            'track': self.current_track,
            'pos': pos,
            'dur': dur,
            'paused': paused,
            'ducking': self.ducking_active
        }