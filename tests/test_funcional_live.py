"""Pruebas funcionales en vivo (red real) de Subliminal GUI.

Requieren conexión a Internet. Las de Subdivx necesitan una cookie válida
(guardada con «Configurar cookie…» o en Firefox). Se omiten por defecto; para
ejecutarlas:

    ./tests/run_functional.sh --live
    # o:
    ~/.local/share/subliminal-gui/venv/bin/python -m pytest -v --live tests/test_funcional_live.py
"""

from __future__ import annotations

import os
import threading
import time

import pytest

import subliminal_gui as gui
from babelfish import Language
from subliminal_subdivx import SubdivxProvider

pytestmark = pytest.mark.live

MOVIE_NAME = "Inception.2010.1080p.BluRay.x264-GROUP.mp4"
SAMPLE_EXISTING_SRT = "1\n00:00:01,000 --> 00:00:02,000\nSubtítulo existente\n"


def _run_engine(options) -> tuple[list[tuple], float]:
    messages: list[tuple] = []
    engine = gui.SubliminalEngine(
        options, lambda kind, *payload: messages.append((kind, *payload)), threading.Event()
    )
    start = time.monotonic()
    engine.run()
    return messages, time.monotonic() - start


def _messages(messages: list[tuple], kind: str) -> list[tuple]:
    return [message[1:] for message in messages if message[0] == kind]


def _make_video(tmp_path) -> str:
    video = tmp_path / MOVIE_NAME
    video.write_bytes(b"\x00" * 2048)
    return str(video)


def _options(video, **kwargs) -> gui.Options:
    base = dict(
        paths=[video],
        languages=["es", "es-419"],
        providers=["opensubtitles", "subdivx"],
        categories="",
        min_score=0,
        skip_wrong_fps=True,
        single=False,
        force=False,
        workers=8,
        search_only=False,
    )
    base.update(kwargs)
    return gui.Options(**base)


def _subdivx_cookie_available() -> bool:
    if gui.subdivx_cookie_path().is_file() or os.environ.get("SUBDIVX_COOKIE"):
        return True
    try:
        cookie, _profile = gui.read_firefox_subdivx_cookies()
        return bool(cookie)
    except Exception:  # noqa: BLE001
        return False


def test_live_proveedores_por_defecto():
    providers = gui.available_providers()
    assert "opensubtitles" in providers
    assert "subdivx" in providers
    assert "opensubtitlescom" not in providers


def test_live_buscar_inception_en_opensubtitles_y_subdivx(tmp_path):
    video = _make_video(tmp_path)
    messages, elapsed = _run_engine(_options(video, search_only=True))
    found = _messages(messages, "found")
    providers = {item[1].provider_name for item in found}

    assert len(found) >= 1, f"Sin resultados en {elapsed:.1f}s"
    assert "opensubtitles" in providers
    # Subdivx solo se exige si hay cookie configurada
    if _subdivx_cookie_available():
        assert "subdivx" in providers, "Subdivx no devolvió resultados (¿cookie caducada?)"
    assert _messages(messages, "done")[-1][0]["search"] is True


def test_live_descargar_subtitulo_a_carpeta_temporal(tmp_path):
    video = _make_video(tmp_path)
    out = tmp_path / "out"
    out.mkdir()
    messages, elapsed = _run_engine(
        _options(video, providers=["opensubtitles"], output_dir=str(out), search_only=False)
    )
    saved = _messages(messages, "saved")
    assert saved, f"No se guardó ningún subtítulo en {elapsed:.1f}s"

    files = list(out.glob("*.srt"))
    assert files, "No apareció ningún .srt en la carpeta de salida"
    content = files[0].read_text(encoding="utf-8", errors="ignore")
    assert "-->" in content
    assert len(content) > 500


def test_live_buscar_funciona_aunque_exista_srt(tmp_path):
    video = _make_video(tmp_path)
    srt = tmp_path / (MOVIE_NAME.rsplit(".", 1)[0] + ".es.srt")
    srt.write_text(SAMPLE_EXISTING_SRT, encoding="utf-8")

    messages, elapsed = _run_engine(
        _options(video, providers=["opensubtitles"], search_only=True)
    )
    found = _messages(messages, "found")
    assert len(found) >= 1, f"Buscar omitió el vídeo con .es.srt existente ({elapsed:.1f}s)"
    assert not any(
        "omitido" in text for level, text in _messages(messages, "log") if level == "dim"
    )


@pytest.mark.skipif(not _subdivx_cookie_available(), reason="sin cookie de Subdivx")
def test_live_subdivx_responde(tmp_path):
    video = _make_video(tmp_path)
    messages, elapsed = _run_engine(
        _options(video, providers=["subdivx"], search_only=True)
    )
    found = _messages(messages, "found")
    dim = [text for level, text in _messages(messages, "log") if level == "dim"]
    assert len(found) >= 1, f"Subdivx no devolvió resultados ({elapsed:.1f}s): {dim}"
    assert all(item[1].provider_name == "subdivx" for item in found)
    assert all(item[1].language == Language("spa") for item in found)
    assert SubdivxProvider is not None
