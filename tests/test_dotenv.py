"""Tests de la carga de .env y de los alias de variables."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dotenv_lite  # noqa: E402


def test_parse_ignora_comentarios_y_export():
    data = dotenv_lite.parse(
        "# comentario\n"
        "\n"
        "GOOGLE_API_KEY=abc123\n"
        "export DJ_LLM_PROVIDER=google\n"
        "CON_ESPACIOS = valor con espacios  \n"
        'ENTRE_COMILLAS="hola"\n'
        "SIN_VALOR=\n"
        "basura sin igual\n"
    )
    assert data["GOOGLE_API_KEY"] == "abc123"
    assert data["DJ_LLM_PROVIDER"] == "google"
    assert data["CON_ESPACIOS"] == "valor con espacios"
    assert data["ENTRE_COMILLAS"] == "hola"
    assert data["SIN_VALOR"] == ""
    assert "basura sin igual" not in data


def test_parse_comentarios_en_linea():
    data = dotenv_lite.parse(
        "GOOGLE_API_KEY=abc123 # mi clave\n"
        "TAB=valor\t# comentario\n"
        'CON_HASH="abc # 123"\n'
        'MIXTA="xyz" # afuera\n'
    )
    assert data["GOOGLE_API_KEY"] == "abc123"
    assert data["TAB"] == "valor"
    assert data["CON_HASH"] == "abc # 123"
    assert data["MIXTA"] == "xyz"


def test_load_no_pisa_el_entorno(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("VIOLETA_TEST_KEY=del_archivo\nOTRA=uno\n", encoding="utf-8")
    monkeypatch.setenv("VIOLETA_TEST_KEY", "de_la_shell")
    monkeypatch.delenv("OTRA", raising=False)

    dotenv_lite.load(str(env))

    assert os.environ["VIOLETA_TEST_KEY"] == "de_la_shell"
    assert os.environ["OTRA"] == "uno"


def test_load_acepta_override(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("VIOLETA_TEST_FORCE=archivo\n", encoding="utf-8")
    monkeypatch.setenv("VIOLETA_TEST_FORCE", "shell")
    dotenv_lite.load(str(env), override=True)
    assert os.environ["VIOLETA_TEST_FORCE"] == "archivo"


def test_brain_acepta_alias_viollieta(monkeypatch):
    import dj_brain

    monkeypatch.delenv("DJ_LLM_PROVIDER", raising=False)
    monkeypatch.setenv("VIOLETA_LLM_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "clave-de-prueba")
    brain = dj_brain.DJBrain()
    assert brain.provider == "groq"
    assert brain.enabled is (dj_brain.requests is not None)

    monkeypatch.setenv("VIOLETA_LLM_MODEL", "modelo-custom")
    assert dj_brain.DJBrain().model == "modelo-custom"
