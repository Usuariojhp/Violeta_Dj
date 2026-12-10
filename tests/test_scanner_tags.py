"""Tests del escaneo: los tags embebidos mandan sobre el nombre del archivo."""
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import music_scanner  # noqa: E402


def _ffmpeg(args):
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + args, check=True)


def test_tags_corrijen_el_orden_del_nombre(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("sin ffmpeg")
    audio = tmp_path / "Baptism - Crystal Castles.flac"
    _ffmpeg(["-f", "lavfi", "-i", "sine=frequency=440:duration=0.3",
             "-metadata", "artist=Crystal Castles",
             "-metadata", "title=Baptism", str(audio)])

    # El nombre se parsea al reves: artista='Baptism', titulo='Crystal Castles'.
    parsed = music_scanner.clean_title_for_speech(audio.name)
    assert parsed == ("Baptism", "Crystal Castles")

    artist, title = music_scanner._read_real_tags(str(audio), *parsed)
    assert artist == "Crystal Castles"
    assert title == "Baptism"


def test_sin_tags_usa_el_nombre(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("sin ffmpeg")
    audio = tmp_path / "Artista - Tema.wav"
    _ffmpeg(["-f", "lavfi", "-i", "sine=frequency=440:duration=0.3", str(audio)])
    parsed = music_scanner.clean_title_for_speech(audio.name)
    assert music_scanner._read_real_tags(str(audio), *parsed) == parsed


def test_tags_placeholder_se_ignoran(tmp_path):
    if not shutil.which("ffmpeg"):
        pytest.skip("sin ffmpeg")
    audio = tmp_path / "Artista - Tema.flac"
    _ffmpeg(["-f", "lavfi", "-i", "sine=frequency=440:duration=0.3",
             "-metadata", "artist=Unknown", "-metadata", "title=Tema",
             str(audio)])
    artist, title = music_scanner._read_real_tags(
        str(audio), "Artista", "Tema")
    assert artist == "Artista"   # 'Unknown' no sirve como artista
    assert title == "Tema"


def test_archivo_inexistente_no_rompe():
    assert music_scanner._read_real_tags("/no/existe.mp3", "A", "B") == ("A", "B")
