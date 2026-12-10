"""Tests del lector de letras .lrc."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lyrics_lrc import find_lrc, parse_lrc, load_lrc, line_at  # noqa: E402


SAMPLE = """[ar:Artista]
[ti:Cancion]
[00:00.00]Primera linea
[00:05.50]Segunda linea
[00:12.25][00:30.75]Estribillo
[01:02.30]Final
"""


def test_parse_lrc_ignora_metadatos_y_ordena():
    entries = parse_lrc(SAMPLE)
    textos = [txt for _, txt in entries]
    assert 'Artista' not in textos
    assert textos[0] == 'Primera linea'
    assert textos[-1] == 'Final'
    tiempos = [t for t, _ in entries]
    assert tiempos == sorted(tiempos)
    assert (12.25, 'Estribillo') in entries
    assert (30.75, 'Estribillo') in entries


def test_parse_lrc_acepta_dos_puntos_decimales():
    entries = parse_lrc('[00:07:50]Hola\n')
    assert entries == [(7.5, 'Hola')]


def test_line_at_busca_el_activo():
    entries = parse_lrc(SAMPLE)
    assert line_at(entries, 0) == 'Primera linea'
    assert line_at(entries, 4.9) == 'Primera linea'
    assert line_at(entries, 5.5) == 'Segunda linea'
    assert line_at(entries, 13) == 'Estribillo'
    assert line_at(entries, 90) == 'Final'


def test_line_at_vacio():
    assert line_at([], 10) == ''


def test_find_and_load_lrc(tmp_path):
    audio = tmp_path / 'tema.mp3'
    audio.write_bytes(b'')
    assert find_lrc(str(audio)) is None
    (tmp_path / 'tema.lrc').write_text(SAMPLE, encoding='utf-8')
    assert find_lrc(str(audio)) == str(tmp_path / 'tema.lrc')
    assert load_lrc(str(audio))[0] == (0.0, 'Primera linea')
    assert load_lrc('') == []
