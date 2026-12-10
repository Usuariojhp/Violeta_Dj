"""Tests de la voz: configuracion y fallback Edge-TTS -> Piper."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dj_commentator  # noqa: E402


class _FakePiper:
    def synthesize_wav(self, text, wav_file):
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(16000)
        wav_file.writeframes(b"\x00\x00" * 160)


def _comentador(cache_dir):
    com = dj_commentator.DJCommentator.__new__(dj_commentator.DJCommentator)
    com.voice = "voz-de-prueba"
    com.rate = "+0%"
    com.cache_dir = str(cache_dir)
    com.force_offline = False
    com.piper_voice = _FakePiper()
    return com


def test_prepare_speech_cae_a_piper_si_edge_falla(tmp_path):
    com = _comentador(tmp_path)

    async def boom(text, path):
        raise RuntimeError("403 invalid response")

    com._synthesize_edge = boom
    out = com.prepare_speech("hola gente", "prueba.mp3")
    assert out.endswith(".wav")
    assert os.path.getsize(out) > 44  # cabecera + muestras


def test_prepare_speech_sin_piper_propaga_el_error(tmp_path):
    com = _comentador(tmp_path)
    com.piper_voice = None

    async def boom(text, path):
        raise RuntimeError("sin red")

    com._synthesize_edge = boom
    try:
        com.prepare_speech("hola", "prueba.mp3")
    except RuntimeError as exc:
        assert "sin red" in str(exc)
    else:
        raise AssertionError("deberia propagar el error")


def test_timeout_de_voz_es_holgado():
    # Edge-TTS tarda 1.5-3 s; con 3.5 s caia a Piper (voz que sonaba mal).
    assert dj_commentator.TTS_TIMEOUT >= 5.0
