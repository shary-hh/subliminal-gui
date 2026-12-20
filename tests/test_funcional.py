"""Pruebas funcionales locales (sin red) de Subliminal GUI.

Usan el motor real, el escaneo real de vídeos, la caché real, el proveedor
Subdivx real (solo se simula su capa HTTP) y el guardado real de subtítulos
en disco. No requieren conexión ni cookie de Subdivx.

Ejecutar:
    ~/.local/share/subliminal-gui/venv/bin/python -m pytest -v tests/test_funcional.py
    ./tests/run_functional.sh
"""

from __future__ import annotations

import threading

import pytest

import subliminal
import subliminal_gui as gui
from babelfish import Language
from subliminal_subdivx import SubdivxProvider, SubdivxSubtitle

pytestmark = pytest.mark.functional

SAMPLE_SRT = (
    b"1\n"
    b"00:00:01,000 --> 00:00:03,000\n"
    b"Hola desde la prueba funcional\n\n"
    b"2\n"
    b"00:00:04,000 --> 00:00:06,000\n"
    b"Segunda linea\n"
)
SUBTITLE_STEM = "Test.Movie.2020.1080p.BluRay.x264-GROUP"


def _run_engine(options) -> list[tuple]:
    messages: list[tuple] = []
    engine = gui.SubliminalEngine(
        options, lambda kind, *payload: messages.append((kind, *payload)), threading.Event()
    )
    engine.run()
    return messages


def _messages(messages: list[tuple], kind: str) -> list[tuple]:
    return [message[1:] for message in messages if message[0] == kind]


@pytest.fixture
def entorno_funcional(tmp_path, monkeypatch):
    """Prepara vídeo, caché aislada y proveedor Subdivx sin red."""
    video = tmp_path / f"{SUBTITLE_STEM}.mp4"
    video.write_bytes(b"\x00" * 2048)

    monkeypatch.setattr(gui, "CACHE_FILE", tmp_path / "cache.dbm")
    monkeypatch.setattr(gui, "refresh_subdivx_cookie_if_needed", lambda: "")
    # Evita que el refinador de metadatos consulte OMDb/TMDb en las pruebas sin red
    monkeypatch.setattr(subliminal, "refine", lambda video, **kwargs: video)

    calls = {"download": 0}

    def fake_query_ajax(self, keyword, language):
        return [
            SubdivxSubtitle(
                language or Language("spa"),
                "12345",
                title="Test Movie (2020)",
                description=f"{SUBTITLE_STEM} español",
            )
        ]

    def fake_download(self, subtitle):
        calls["download"] += 1
        subtitle.set_content(SAMPLE_SRT)

    monkeypatch.setattr(SubdivxProvider, "_query_ajax", fake_query_ajax)
    monkeypatch.setattr(SubdivxProvider, "download_subtitle", fake_download)
    assert gui.ensure_bundled_providers() is True
    return {"video": video, "calls": calls}


def _options(video, **kwargs) -> gui.Options:
    base = dict(
        paths=[str(video)],
        languages=["es"],
        providers=["subdivx"],
        categories="",
        min_score=0,
        skip_wrong_fps=True,
        single=False,
        force=False,
        workers=2,
    )
    base.update(kwargs)
    return gui.Options(**base)


def test_motor_descarga_y_escribe_srt_real_en_disco(entorno_funcional):
    video = entorno_funcional["video"]
    messages = _run_engine(_options(video, search_only=False))

    subtitle_file = video.with_suffix(".es.srt")
    assert subtitle_file.is_file(), "El motor debería crear el .srt junto al vídeo"
    assert subtitle_file.read_bytes() == SAMPLE_SRT
    saved = _messages(messages, "saved")
    assert saved == [(str(subtitle_file), "es")]
    assert _messages(messages, "done")[-1][0] == {
        "cancelled": False,
        "saved": 1,
        "videos": 1,
        "errors": 0,
        "search": False,
    }
    assert entorno_funcional["calls"]["download"] == 1


def test_motor_omite_descarga_si_ya_existe_srt_externo(entorno_funcional):
    video = entorno_funcional["video"]
    existing = video.with_suffix(".es.srt")
    existing.write_text("subtítulo existente\n", encoding="utf-8")

    messages = _run_engine(_options(video, search_only=False))

    assert _messages(messages, "saved") == []
    assert any(
        "omitido" in text and "ya tiene subtítulos" in text
        for _level, text in _messages(messages, "log")
    )
    assert entorno_funcional["calls"]["download"] == 0
    # El archivo existente no se toca
    assert existing.read_text(encoding="utf-8") == "subtítulo existente\n"


def test_motor_buscar_no_omite_aunque_exista_srt_externo(entorno_funcional):
    video = entorno_funcional["video"]
    video.with_suffix(".es.srt").write_text("subtítulo existente\n", encoding="utf-8")

    messages = _run_engine(_options(video, search_only=True))

    assert _messages(messages, "saved") == []
    found = _messages(messages, "found")
    assert len(found) == 1
    assert found[0][0] == video.name  # nombre del vídeo
    assert found[0][2] > 0  # puntuación
    assert found[0][1].provider_name == "subdivx"
    assert not any("omitido" in text for _level, text in _messages(messages, "log"))
    assert _messages(messages, "done")[-1][0]["search"] is True
    assert entorno_funcional["calls"]["download"] == 0


def test_motor_sobrescribir_reemplaza_srt_existente(entorno_funcional):
    video = entorno_funcional["video"]
    existing = video.with_suffix(".es.srt")
    existing.write_text("subtítulo viejo\n", encoding="utf-8")

    messages = _run_engine(_options(video, search_only=False, force=True))

    assert existing.read_bytes() == SAMPLE_SRT
    assert len(_messages(messages, "saved")) == 1


def test_motor_sin_resultados_muestra_pista_de_proveedores(entorno_funcional, monkeypatch):
    video = entorno_funcional["video"]
    monkeypatch.setattr(SubdivxProvider, "_query_ajax", lambda self, keyword, language: [])

    messages = _run_engine(_options(video, search_only=True))
    dim_logs = [text for level, text in _messages(messages, "log") if level == "dim"]
    assert any("Sin resultados" in text for text in dim_logs)
    assert any("Elegir proveedores" in text for text in dim_logs)
