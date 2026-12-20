"""Pruebas de persistencia: configuración (settings.json) y cookie de Subdivx.

Comprueban que los ajustes sobreviven a un «reinicio» de la app, que los archivos
corruptos o con tipos inválidos no rompen la carga, que el guardado es atómico y
que la cookie/User-Agent de Subdivx se conservan entre ejecuciones.
"""

from __future__ import annotations

import json

import pytest

import subliminal_gui as gui
from subliminal_subdivx import SubdivxProvider


@pytest.fixture
def config_aislada(tmp_path, monkeypatch):
    """Aísla CONFIG_DIR/SETTINGS_FILE y XDG_CONFIG_HOME en un directorio temporal."""
    config_dir = tmp_path / "config" / "subliminal-gui"
    monkeypatch.setattr(gui, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(gui, "SETTINGS_FILE", config_dir / "settings.json")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("SUBDIVX_COOKIE", raising=False)
    monkeypatch.delenv("SUBDIVX_USER_AGENT", raising=False)
    return config_dir


def _settings_completos(tmp_path) -> gui.Settings:
    return gui.Settings(
        languages=["es", "es-419", "en", "pt-BR"],
        categories="hi,n,fo",
        min_score=45,
        skip_wrong_fps=False,
        single=True,
        force=True,
        providers="opensubtitles, subdivx",
        use_subdivx=False,
        workers=4,
        output_dir=str(tmp_path / "Películas" / "ñandú"),
        save_next_to_video=False,
        subtitle_format="srt",
        encoding="utf-8",
        window_width=1280,
        window_height=900,
    )


def test_guardar_y_recargar_todos_los_ajustes(tmp_path, config_aislada):
    original = _settings_completos(tmp_path)
    original.save()
    assert config_aislada.joinpath("settings.json").is_file()

    # Simula reinicio: sin variables de entorno y con otra instancia
    cargado = gui.Settings.load()
    assert cargado == original
    assert cargado.languages == ["es", "es-419", "en", "pt-BR"]
    assert cargado.use_subdivx is False
    assert cargado.output_dir.endswith("Películas/ñandú")
    assert (cargado.window_width, cargado.window_height) == (1280, 900)


def test_archivo_se_guarda_en_utf8_legible(tmp_path, config_aislada):
    _settings_completos(tmp_path).save()
    raw = config_aislada.joinpath("settings.json").read_text(encoding="utf-8")
    assert "Películas" in raw and "ñandú" in raw  # ensure_ascii=False
    data = json.loads(raw)
    assert data["languages"] == ["es", "es-419", "en", "pt-BR"]
    assert data["providers"] == "opensubtitles, subdivx"


def test_guardar_crea_directorios_y_no_deja_temporales(tmp_path, config_aislada):
    assert not config_aislada.exists()
    gui.Settings().save()
    assert config_aislada.joinpath("settings.json").is_file()
    assert list(config_aislada.glob("*.tmp")) == []


def test_segundo_guardado_reemplaza_al_anterior(config_aislada):
    gui.Settings(languages=["es"], workers=8).save()
    gui.Settings(languages=["fr"], workers=2, providers="opensubtitles").save()
    cargado = gui.Settings.load()
    assert cargado.languages == ["fr"]
    assert cargado.workers == 2
    assert cargado.providers == "opensubtitles"


def test_sin_archivo_devuelve_valores_por_defecto(config_aislada):
    assert gui.Settings.load() == gui.Settings()


def test_archivo_json_corrupto_devuelve_defaults_y_se_puede_recuperar(config_aislada):
    config_aislada.mkdir(parents=True, exist_ok=True)
    config_aislada.joinpath("settings.json").write_text("{esto no es json", encoding="utf-8")
    assert gui.Settings.load() == gui.Settings()

    # Guardar de nuevo reemplaza el archivo corrupto
    gui.Settings(languages=["en"], workers=3).save()
    assert gui.Settings.load().languages == ["en"]
    assert gui.Settings.load().workers == 3


def test_archivo_vacio_devuelve_defaults(config_aislada):
    config_aislada.mkdir(parents=True, exist_ok=True)
    config_aislada.joinpath("settings.json").write_text("", encoding="utf-8")
    assert gui.Settings.load() == gui.Settings()


@pytest.mark.parametrize("contenido", ["[]", '"texto"', "123", "null", "true"])
def test_json_que_no_es_objeto_devuelve_defaults(config_aislada, contenido):
    config_aislada.mkdir(parents=True, exist_ok=True)
    config_aislada.joinpath("settings.json").write_text(contenido, encoding="utf-8")
    assert gui.Settings.load() == gui.Settings()


def test_claves_parciales_completan_con_defaults(config_aislada):
    config_aislada.mkdir(parents=True, exist_ok=True)
    config_aislada.joinpath("settings.json").write_text(
        json.dumps({"workers": 5, "languages": ["en"], "min_score": 30}),
        encoding="utf-8",
    )
    cargado = gui.Settings.load()
    assert cargado.workers == 5
    assert cargado.languages == ["en"]
    assert cargado.min_score == 30
    # el resto, por defecto
    assert cargado.skip_wrong_fps is True
    assert cargado.use_subdivx is True
    assert cargado.window_width == 1000
    assert cargado.output_dir == ""


def test_claves_desconocidas_se_ignoran(config_aislada):
    config_aislada.mkdir(parents=True, exist_ok=True)
    config_aislada.joinpath("settings.json").write_text(
        json.dumps({"languages": ["fr"], "campo_futuro": {"x": 1}, "otra": True}),
        encoding="utf-8",
    )
    cargado = gui.Settings.load()
    assert cargado.languages == ["fr"]
    assert not hasattr(cargado, "campo_futuro")


def test_tipos_invalidos_usan_default_por_campo(config_aislada):
    config_aislada.mkdir(parents=True, exist_ok=True)
    config_aislada.joinpath("settings.json").write_text(
        json.dumps(
            {
                "languages": "es",  # debe ser lista
                "min_score": "50",  # debe ser entero
                "workers": True,  # bool no vale como entero
                "skip_wrong_fps": 0,  # debe ser bool
                "providers": 123,  # debe ser texto
                "output_dir": ["x"],  # debe ser texto
                "window_width": "1000",  # debe ser entero
                "languages_extra": ["a"],
                "categories": "hi",  # válido: se conserva
                "workers_ok": 4,
            }
        ),
        encoding="utf-8",
    )
    cargado = gui.Settings.load()
    defaults = gui.Settings()
    assert cargado.languages == defaults.languages
    assert cargado.min_score == defaults.min_score
    assert cargado.workers == defaults.workers
    assert cargado.skip_wrong_fps == defaults.skip_wrong_fps
    assert cargado.providers == defaults.providers
    assert cargado.output_dir == defaults.output_dir
    assert cargado.window_width == defaults.window_width
    assert cargado.categories == "hi"  # el campo válido sí se carga


def test_listas_de_idiomas_no_son_listas_invalidas_parcialmente(config_aislada):
    config_aislada.mkdir(parents=True, exist_ok=True)
    config_aislada.joinpath("settings.json").write_text(
        json.dumps({"languages": ["es", 123, None]}), encoding="utf-8"
    )
    assert gui.Settings.load().languages == ["es"]


def test_temporal_huerfano_no_afecta_a_la_carga(config_aislada):
    config_aislada.mkdir(parents=True, exist_ok=True)
    gui.Settings(languages=["it"]).save()
    config_aislada.joinpath("settings.tmp").write_text("{basura", encoding="utf-8")
    assert gui.Settings.load().languages == ["it"]
    gui.Settings(languages=["de"]).save()
    assert gui.Settings.load().languages == ["de"]


def test_objetos_por_defecto_no_comparten_listas(config_aislada):
    a = gui.Settings()
    b = gui.Settings()
    a.languages.append("en")
    assert b.languages == ["es"]


# ---------------------------------------------------------------------------
# Persistencia de la cookie / User-Agent de Subdivx entre ejecuciones
# ---------------------------------------------------------------------------


def test_cookie_y_ua_persisten_tras_reinicio(config_aislada, monkeypatch):
    gui.save_subdivx_config("cf_clearance=persistente; sdx=abc", "Navegador/1.0")
    assert gui.subdivx_cookie_path().is_file()
    assert gui.subdivx_user_agent_path().is_file()

    # Simula reinicio del proceso: sin variables de entorno, solo archivos
    monkeypatch.delenv("SUBDIVX_COOKIE", raising=False)
    monkeypatch.delenv("SUBDIVX_USER_AGENT", raising=False)

    provider = SubdivxProvider()
    provider.initialize()
    try:
        assert provider.session.headers["Cookie"] == "cf_clearance=persistente; sdx=abc"
        assert provider.session.headers["User-Agent"] == "Navegador/1.0"
    finally:
        provider.terminate()


def test_borrar_cookie_persiste_tras_reinicio(config_aislada, monkeypatch):
    gui.save_subdivx_config("cf_clearance=vieja; sdx=abc", "Navegador/1.0")
    gui.save_subdivx_config("", "")
    monkeypatch.delenv("SUBDIVX_COOKIE", raising=False)
    monkeypatch.delenv("SUBDIVX_USER_AGENT", raising=False)

    assert not gui.subdivx_cookie_path().exists()
    assert not gui.subdivx_user_agent_path().exists()

    provider = SubdivxProvider()
    provider.initialize()
    try:
        assert "Cookie" not in provider.session.headers
        assert provider.session.headers["User-Agent"] != "Navegador/1.0"
    finally:
        provider.terminate()


def test_sobrescribir_cookie_actualiza_la_persistida(config_aislada, monkeypatch):
    gui.save_subdivx_config("cf_clearance=primera", "UA/1")
    gui.save_subdivx_config("cf_clearance=segunda", "UA/2")
    monkeypatch.delenv("SUBDIVX_COOKIE", raising=False)
    monkeypatch.delenv("SUBDIVX_USER_AGENT", raising=False)

    assert gui._read_text_file(gui.subdivx_cookie_path()) == "cf_clearance=segunda"
    assert gui._read_text_file(gui.subdivx_user_agent_path()) == "UA/2"
    provider = SubdivxProvider()
    provider.initialize()
    try:
        assert provider.session.headers["Cookie"] == "cf_clearance=segunda"
        assert provider.session.headers["User-Agent"] == "UA/2"
    finally:
        provider.terminate()
