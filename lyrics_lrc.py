"""Letras .lrc: busqueda del archivo vecino y parseo de tiempos.

Sin dependencias: un .lrc es texto con marcas [mm:ss.xx] por linea.
"""
import os
import re

LRC_TAG = re.compile(r'\[(\d{1,2}):(\d{2}(?:[.:]\d{1,3})?)\]')


def find_lrc(path):
    """Busca la letra .lrc junto al archivo de audio."""
    if not path:
        return None
    base = os.path.splitext(path)[0]
    for ext in ('.lrc', '.LRC'):
        cand = base + ext
        if os.path.exists(cand):
            return cand
    return None


def parse_lrc(text):
    """Convierte el texto de un .lrc en [(segundos, linea)] ordenado."""
    entries = []
    for line in (text or '').splitlines():
        stamps = LRC_TAG.findall(line)
        if not stamps:
            continue
        label = LRC_TAG.sub('', line).strip()
        label = ''.join(ch for ch in label if ch.isprintable()).strip()
        if not label:
            continue
        for mins, secs in stamps:
            entries.append((int(mins) * 60 + float(secs.replace(':', '.')), label))
    entries.sort(key=lambda item: item[0])
    return entries


def load_lrc(path):
    """Devuelve [(segundos, texto)] a partir del .lrc vecino al audio."""
    lrc = find_lrc(path)
    if not lrc:
        return []
    try:
        with open(lrc, 'r', encoding='utf-8-sig', errors='replace') as fh:
            return parse_lrc(fh.read())
    except OSError:
        return []


def line_at(entries, seconds):
    """Linea activa en un segundo dado (busqueda binaria)."""
    if not entries:
        return ''
    lo, hi, cur = 0, len(entries) - 1, ''
    seconds = float(seconds)
    while lo <= hi:
        mid = (lo + hi) // 2
        if entries[mid][0] <= seconds:
            cur = entries[mid][1]
            lo = mid + 1
        else:
            hi = mid - 1
    return cur
