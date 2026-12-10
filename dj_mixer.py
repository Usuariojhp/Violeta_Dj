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


def crossfade_gains(pct):
    """Curvas equal-power: la suma de potencias se mantiene constante.

    Evita el hueco de ~3 dB que produce un fundido lineal al 50%.
    """
    pct = max(0.0, min(1.0, float(pct)))
    return math.cos(pct * math.pi / 2), math.sin(pct * math.pi / 2)

class MPVDeck:
    def __init__(self, name, socket_path):
        self.name = name
        self.socket_path = socket_path
        self.proc = None
        self.sock = None
        self.lock = threading.Lock()
        self.current_file = None
        self.target_volume = 100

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
        with self.lock:
            if not self.sock:
                return None
            try:
                msg = (json.dumps({"command": cmd_list}) + "\n").encode('utf-8')
                self.sock.sendall(msg)

                # Leer respuesta
                data = b""
                while b"\n" not in data:
                    chunk = self.sock.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                line = data.decode('utf-8', errors='ignore').split('\n')[0]
                if line:
                    return json.loads(line)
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

    def load(self, filepath, start_paused=False):
        self.current_file = filepath
        if start_paused:
            self.send_command(["loadfile", filepath, "replace", "pause=yes"])
        else:
            self.send_command(["loadfile", filepath, "replace"])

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

    def get_duration(self):
        val = self.get_property("duration")
        return float(val) if val is not None else 0.0

    def seek(self, seconds):
        """Adelanta o retrocede la posición actual en segundos."""
        self.send_command(["seek", seconds, "relative"])

    def set_volume(self, vol):
        vol = max(0.0, min(150.0, float(vol)))
        self.set_property("volume", vol)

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


class DJMixer:
    def __init__(self):
        tmp = tempfile.gettempdir()
        self.deck_a = MPVDeck("Deck A", os.path.join(tmp, "livi_deck_a.sock"))
        self.deck_b = MPVDeck("Deck B", os.path.join(tmp, "livi_deck_b.sock"))
        self.deck_voice = MPVDeck("Voice Deck", os.path.join(tmp, "livi_voice.sock"))
        self.active_deck = None
        self.current_track = None
        self.ducking_active = False
        self.master_volume = 100.0
        self.fade_token = 0
        self.fade_lock = threading.Lock()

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

    def _level(self, pct):
        """Convierte un porcentaje (0-1) a volumen absoluto del deck según el volumen maestro."""
        return max(0.0, min(150.0, self.master_volume * max(0.0, min(1.0, pct))))

    def set_master_volume(self, vol):
        self.master_volume = max(0.0, min(150.0, float(vol)))
        if self.active_deck and not self.active_deck.is_idle():
            self.active_deck.set_volume(self.master_volume)

    def play_track(self, track_info, crossfade_sec=4.0):
        """Reproduce una pista. Si ya hay una sonando, hace crossfade suave."""
        filepath = track_info['path']
        self.current_track = track_info

        # Si no hay música sonando, arrancar directo
        if not self.active_deck or self.active_deck.is_idle():
            self.active_deck = self.deck_a
            self.active_deck.set_volume(self._level(1.0))
            self.active_deck.load(filepath)
            return

        old_deck = self.active_deck
        new_deck = self.get_next_deck()

        # Invalidar cualquier crossfade anterior en curso
        with self.fade_lock:
            self.fade_token += 1
            token = self.fade_token

        # Iniciar nueva pista con volumen 0
        new_deck.set_volume(self._level(0))
        new_deck.load(filepath)
        self.active_deck = new_deck

        # Sin crossfade: cambio instantaneo (el atajo X puede dejarlo en 0 s).
        if crossfade_sec <= 0:
            new_deck.set_volume(self._level(1.0))
            with self.fade_lock:
                if token == self.fade_token:
                    old_deck.stop()
            return

        # Crossfade en hilo para no bloquear el loop principal
        def do_crossfade():
            steps = max(10, int(crossfade_sec * 10))  # un paso cada ~100 ms
            delay = max(0.02, crossfade_sec / steps)
            for i in range(1, steps + 1):
                with self.fade_lock:
                    # Si llegó un nuevo crossfade, cedemos el control de los decks
                    if token != self.fade_token:
                        return
                    out_pct, in_pct = crossfade_gains(i / steps)
                    old_deck.set_volume(self._level(out_pct))
                    new_deck.set_volume(self._level(in_pct))
                time.sleep(delay)
            with self.fade_lock:
                if token == self.fade_token:
                    old_deck.stop()

        t = threading.Thread(target=do_crossfade, daemon=True)
        t.start()

    def play_voice_with_ducking(self, voice_audio_path, duck_pct=0.20, duck_time=0.4, max_wait=30.0):
        """Baja la música suavemente (ducking), habla Livi, y restaura la música."""
        self.ducking_active = True
        active = self.active_deck
        try:
            # 1. Ducking suave de la música activa
            if active and not active.is_idle():
                active.ramp_volume(self._level(duck_pct), duration_sec=duck_time, steps=8)

            # 2. Reproducir voz en el Voice Deck
            self.deck_voice.set_volume(self._level(1.0))
            self.deck_voice.load(voice_audio_path)

            # 3. Esperar a que termine, con timeout de seguridad
            waited = 0.0
            while waited < max_wait:
                if self.deck_voice.is_idle():
                    break
                time.sleep(0.1)
                waited += 0.1
        finally:
            # 4. Restaurar música activa a volumen pleno SIEMPRE
            if active and not active.is_idle():
                active.ramp_volume(self._level(1.0), duration_sec=duck_time, steps=8)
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

        return {
            'playing': True,
            'track': self.current_track,
            'pos': pos,
            'dur': dur,
            'paused': paused,
            'ducking': self.ducking_active
        }