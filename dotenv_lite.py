"""Carga `.env` sin dependencias (sustituto minimo de python-dotenv).

Se importa al inicio de los modulos que leen API keys, asi funciona igual
desde `ai_dj.py`, `web_dj.py`, `dj_mcp.py` o los tests. No sobreescribe
variables que ya existan en el entorno: exportar en la shell manda.

Formato aceptado: KEY=valor, comentarios con #, comillas simples o dobles
opcionales y `export KEY=valor`.
"""
import os

_ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
_loaded = False


def _strip_quotes(value):
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def parse(text):
    """Devuelve un dict con las claves del contenido tipo .env."""
    data = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        quoted = len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"')
        if quoted:
            # Lo entrecomillado es literal: puede contener # sin problema.
            value = _strip_quotes(value)
        else:
            # Comentario en linea solo si el # va precedido de espacio.
            for sep in (" #", "\t#"):
                pos = value.find(sep)
                if pos != -1:
                    value = value[:pos]
                    break
            value = _strip_quotes(value.rstrip())
        data[key] = value
    return data


def load(path=None, override=False):
    """Lee el .env y vuelca las claves en os.environ. Idempotente."""
    global _loaded
    if _loaded and path is None and not override:
        return {}
    target = path or _ENV_PATH
    try:
        with open(target, "r", encoding="utf-8") as fh:
            data = parse(fh.read())
    except OSError:
        data = {}
    for key, value in data.items():
        if override or not os.environ.get(key):
            os.environ[key] = value
    if path is None:
        _loaded = True
    return data


load()
