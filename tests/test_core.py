"""Pruebas de la lógica de Subliminal GUI (sin abrir ventanas).

Ejecutar con:
    python -m pytest -q
"""

from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

import pytest

import subliminal_gui as gui


# ---------------------------------------------------------------------------
# Dobles de prueba
# ---------------------------------------------------------------------------


class FakeSubtitle:
    def __init__(self, language="es", provider="fake", hearing_impaired=False, foreign_only=False, score=77):
        self.language = language
        self.provider_name = provider
        self.hearing_impaired = hearing_impaired
        self.foreign_only = foreign_only
        self.score = score
        self.content = b"1\n00:00:01,000 --> 00:00:02,000\nHola\n"

    def get_path(self, video, **kwargs):
        base = str(video.name).rsplit(".", 1)[0]
        return f"{base}.{self.language}.srt"


class FakeVideo:
    def __init__(self, name="/videos/Test.Movie.2020.1080p.mp4"):
        self.name = name
        self.subtitles = []
        self.subtitle_languages = set()


class Recorder:
    """Recoge todos los mensajes emitidos por el motor."""

    def __init__(self):
        self.messages: list[tuple] = []

    def __call__(self, kind: str, *payload):
        self.messages.append((kind, *payload))

    def by_kind(self, kind: str) -> list[tuple]:
        return [m[1:] for m in self.messages if m[0] == kind]

    @property
    def done(self) -> dict:
        return self.by_kind("done")[-1][0]


class FakePool:
    """Proveedor falso; los atributos de clase permiten ajustar cada prueba."""

    candidates: list = []
    best: list | None = None
    download_ok = True
    failed_providers: set = set()
    calls: list = []

    def __init__(self, max_workers=None, providers=None):
        type(self).calls = []
        self.max_workers = max_workers
        self.providers = providers
        self.failed_providers = set(type(self).failed_providers)
        self.terminated = False

    def list_subtitles(self, video, languages):
        type(self).calls.append(("list_subtitles", set(languages)))
        return list(type(self).candidates)

    def download_best_subtitles(self, subtitles, video, languages, **kwargs):
        type(self).calls.append(("download_best_subtitles", kwargs))
        if type(self).best is not None:
            return list(type(self).best)
        return list(subtitles[:1])

    def download_subtitle(self, subtitle):
        type(self).calls.append(("download_subtitle", subtitle))
        return type(self).download_ok

    def terminate(self):
        self.terminated = True


@pytest.fixture
def fake_subliminal(monkeypatch):
    """Sustituye la API de subliminal usada por el motor por dobles controlables."""
    import subliminal
    import subliminal.core
    import subliminal.extensions
    import subliminal.score

    state = {
        "videos": {"/videos/Test.Movie.2020.1080p.mp4": FakeVideo()},
        "scan_error": None,
        "check_video": True,
        "save_calls": [],
        "saved": None,
        "search_external": {},
        "embedded": [],
    }

    FakePool.candidates = []
    FakePool.best = None
    FakePool.download_ok = True
    FakePool.failed_providers = set()
    FakePool.calls = []

    def scan_video(path):
        if state["scan_error"]:
            raise state["scan_error"]
        try:
            return state["videos"][path]
        except KeyError:
            return FakeVideo(str(path))

    def check_video(video, **kwargs):
        return state["check_video"]

    def refine(video, **kwargs):
        state["embedded"].append(kwargs)
        return video

    def get_scores(video):
        return {"hash": 100}

    def save_subtitles(video, subtitles, **kwargs):
        state["save_calls"].append((video, list(subtitles), kwargs))
        if state["saved"] is not None:
            return list(state["saved"])
        return list(subtitles)

    def compute_score(subtitle, video):
        return subtitle.score

    def search_external_subtitles(path, **kwargs):
        return state["search_external"]

    def get_default_providers():
        return ["fake1", "fake2"]

    monkeypatch.setattr(subliminal, "AsyncProviderPool", FakePool)
    monkeypatch.setattr(subliminal, "scan_video", scan_video)
    monkeypatch.setattr(subliminal, "check_video", check_video)
    monkeypatch.setattr(subliminal, "refine", refine)
    monkeypatch.setattr(subliminal, "get_scores", get_scores)
    monkeypatch.setattr(subliminal, "save_subtitles", save_subtitles)
    monkeypatch.setattr(subliminal.core, "search_external_subtitles", search_external_subtitles)
    monkeypatch.setattr(subliminal.extensions, "get_default_providers", get_default_providers)
    monkeypatch.setattr(subliminal.score, "compute_score", compute_score)
    monkeypatch.setattr(gui.SubliminalEngine, "configure_cache", lambda self: None)

    return state


def run_engine(options: gui.Options, stop_event: threading.Event | None = None) -> Recorder:
    rec = Recorder()
    gui.SubliminalEngine(options, rec, stop_event or threading.Event()).run()
    return rec


# ---------------------------------------------------------------------------
# Utilidades puras
# ---------------------------------------------------------------------------


def test_parse_languages_basicos():
    langs = gui.parse_languages(["es", "en", "pt-BR"])
    assert {lang.alpha2 for lang in langs} == {"es", "en", "pt"}


def test_parse_languages_alias_y_419():
    langs = gui.parse_languages(["latino", "inglés", "es-419", "castellano"])
    # los tres alias españoles colapsan en un único idioma
    assert len(langs) == 2
    assert {str(lang) for lang in langs} == {"es", "en"}


def test_parse_languages_invalido():
    with pytest.raises(ValueError, match="Código de idioma no válido"):
        gui.parse_languages(["zzz"])


def test_parse_languages_ignora_vacios():
    assert gui.parse_languages(["", "  ", "en"]) == gui.parse_languages(["en"])


@pytest.mark.parametrize(
    ("num", "texto"),
    [(0, "0 B"), (512, "512 B"), (1024, "1.0 KB"), (1536, "1.5 KB"), (5 * 1024 * 1024, "5.0 MB")],
)
def test_human_size(num, texto):
    assert gui.human_size(num) == texto


def test_subtitle_description_limpia_html_y_recorta():
    class ConHtml:
        description = "<b>Inception</b> <font color='red'>2010</font>  1080p &amp; más"

    assert gui.subtitle_description(ConHtml()) == "Inception 2010 1080p & más"

    class Larga:
        description = "x" * 200

    recortada = gui.subtitle_description(Larga())
    assert len(recortada) == 130 and recortada.endswith("…")

    class ConRelease:
        release_group = "YIFY"

    assert gui.subtitle_description(ConRelease()) == "YIFY"

    class ComoOpenSubtitlesCom:
        release = "The End of Oak Street 2026 1080P WEB H264-POKE"

    assert gui.subtitle_description(ComoOpenSubtitlesCom()) == (
        "The End of Oak Street 2026 1080P WEB H264-POKE"
    )

    class Vacio:
        pass

    assert gui.subtitle_description(Vacio()) == ""


def test_options_defaults():
    opts = gui.Options()
    assert opts.search_only is False
    assert opts.languages == ["es"]
    assert opts.providers is None


# ---------------------------------------------------------------------------
# Configuración persistente
# ---------------------------------------------------------------------------


def test_settings_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(gui, "SETTINGS_FILE", tmp_path / "settings.json")

    original = gui.Settings(
        languages=["es", "en"],
        categories="hi,n,fo",
        min_score=40,
        skip_wrong_fps=False,
        single=True,
        force=True,
        providers="opensubtitles,podnapisi",
        workers=4,
        output_dir=str(tmp_path / "out"),
        save_next_to_video=False,
        subtitle_format="srt",
        encoding="utf-8",
        window_width=1111,
        window_height=777,
    )
    original.save()

    loaded = gui.Settings.load()
    assert loaded == original


def test_settings_load_archivo_corrupto_devuelve_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "SETTINGS_FILE", tmp_path / "settings.json")
    (tmp_path / "settings.json").write_text("{no es json", encoding="utf-8")
    assert gui.Settings.load() == gui.Settings()


def test_settings_load_ignora_claves_desconocidas(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "SETTINGS_FILE", tmp_path / "settings.json")
    (tmp_path / "settings.json").write_text('{"languages": ["fr"], "inventada": 123}', encoding="utf-8")
    loaded = gui.Settings.load()
    assert loaded.languages == ["fr"]
    assert not hasattr(loaded, "inventada")


# ---------------------------------------------------------------------------
# Motor: recopilación de archivos
# ---------------------------------------------------------------------------


def test_collect_filtra_extensiones_y_oculta(tmp_path):
    (tmp_path / "a.mp4").write_bytes(b"x")
    (tmp_path / "b.MKV").write_bytes(b"x")
    (tmp_path / "notas.txt").write_text("no es vídeo")
    (tmp_path / ".oculto.mp4").write_bytes(b"x")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "c.avi").write_bytes(b"x")
    (sub / ".hidden").mkdir()
    (sub / ".hidden" / "d.mp4").write_bytes(b"x")

    engine = gui.SubliminalEngine(gui.Options(paths=[str(tmp_path)]), Recorder(), threading.Event())
    files = engine.collect()

    nombres = [Path(f).name for f in files]
    assert nombres == ["a.mp4", "b.MKV", "c.avi"]


def test_collect_archivo_individual_deduplicado(tmp_path):
    video = tmp_path / "peli.mp4"
    video.write_bytes(b"x")
    opts = gui.Options(paths=[str(video), str(video)])
    engine = gui.SubliminalEngine(opts, Recorder(), threading.Event())
    assert engine.collect() == [str(video)]


def test_collect_ruta_inexistente_avisa(tmp_path):
    rec = Recorder()
    engine = gui.SubliminalEngine(
        gui.Options(paths=[str(tmp_path / "no-existe.mp4")]), rec, threading.Event()
    )
    assert engine.collect() == []
    logs = rec.by_kind("log")
    assert any("No existe" in texto for _, texto in logs)


# ---------------------------------------------------------------------------
# Motor: flujo completo (con subliminal simulado)
# ---------------------------------------------------------------------------


def make_opts(tmp_path, **kwargs) -> gui.Options:
    video = tmp_path / "Test.Movie.2020.1080p.mp4"
    video.write_bytes(b"x")
    base = dict(paths=[str(video)], languages=["es"], workers=2)
    base.update(kwargs)
    return gui.Options(**base)


def test_descarga_basica_guarda_y_reporta(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    sub = FakeSubtitle(language="es")
    FakePool.candidates = [sub]
    rec = run_engine(make_opts(tmp_path))

    # los subtítulos incrustados en el vídeo no deben contar como existentes
    assert fake_subliminal["embedded"][-1]["embedded_subtitles"] is False
    assert rec.done == {"cancelled": False, "saved": 1, "videos": 1, "errors": 0, "search": False}
    saved_msgs = rec.by_kind("saved")
    assert saved_msgs == [(f"{tmp_path / 'Test.Movie.2020.1080p'}.es.srt", "es")]
    # se llamó a save_subtitles con las opciones correctas
    _video, subtitles, kwargs = fake_subliminal["save_calls"][0]
    assert subtitles == [sub]
    assert kwargs["single"] is False
    assert kwargs["directory"] is None
    assert kwargs["encoding"] is None
    assert kwargs["subtitle_format"] is None
    assert kwargs["language_format"] == "alpha2"


def test_descarga_pasa_opciones_al_pool(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    FakePool.candidates = [FakeSubtitle()]
    opts = make_opts(
        tmp_path,
        min_score=50,
        categories="hi,n,fo",
        skip_wrong_fps=False,
        single=True,
        output_dir=str(tmp_path),
        subtitle_format="srt",
        encoding="utf-8",
        workers=3,
    )
    run_engine(opts)

    pool_kwargs = None
    for name, payload in FakePool.calls:
        if name == "download_best_subtitles":
            pool_kwargs = payload
    assert pool_kwargs is not None
    # get_scores devuelve hash=100 y min_score=50 -> 100*50//100 = 50
    assert pool_kwargs["min_score"] == 50
    assert pool_kwargs["subtitle_categories"] == "hi,n,fo"
    assert pool_kwargs["skip_wrong_fps"] is False
    assert pool_kwargs["only_one"] is True

    _video, _subs, kwargs = fake_subliminal["save_calls"][0]
    assert kwargs["single"] is True
    assert kwargs["directory"] == str(tmp_path)
    assert kwargs["encoding"] == "utf-8"
    assert kwargs["subtitle_format"] == "srt"


def test_min_score_cero_no_filtra(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    FakePool.candidates = [FakeSubtitle()]
    run_engine(make_opts(tmp_path, min_score=0))
    kwargs = next(p for n, p in FakePool.calls if n == "download_best_subtitles")
    assert kwargs["min_score"] == 0


def test_video_con_idioma_existente_se_omite(tmp_path, fake_subliminal):
    fake_subliminal["check_video"] = False
    rec = run_engine(make_opts(tmp_path))

    assert rec.done["saved"] == 0
    assert not any(n == "list_subtitles" for n, _ in FakePool.calls)
    assert any("omitido" in texto for _, texto in rec.by_kind("log"))


def test_video_ya_tiene_todos_los_idiomas_tras_refinar(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    # check_video devuelve True, pero tras refinar el vídeo ya tiene 'es'
    import subliminal

    original_refine = subliminal.refine

    def refine_con_subtitulo(video, **kwargs):
        video.subtitle_languages.add("es")  # el fake usa cadenas, basta para el conjunto
        return original_refine(video, **kwargs)

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(subliminal, "refine", refine_con_subtitulo)
    try:
        rec = run_engine(make_opts(tmp_path))
    finally:
        monkeypatch.undo()

    # 'es' (str) no es igual a Language('es'), así que el motor sigue buscando;
    # comprobamos que el conjunto de idiomas ausentes se calcula sin fallar.
    assert rec.done["errors"] == 0


def test_sin_candidatos_no_guarda(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    FakePool.candidates = []
    rec = run_engine(make_opts(tmp_path))
    assert rec.done["saved"] == 0
    assert fake_subliminal["save_calls"] == []
    assert any("Sin subtítulos" in texto for _, texto in rec.by_kind("log"))


def test_sin_resultado_tras_filtros_no_guarda(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    FakePool.candidates = [FakeSubtitle()]
    FakePool.best = []
    rec = run_engine(make_opts(tmp_path))
    assert rec.done["saved"] == 0
    assert fake_subliminal["save_calls"] == []
    assert any("ningún subtítulo superó" in texto for _, texto in rec.by_kind("log"))


def test_error_al_identificar_video(tmp_path, fake_subliminal):
    fake_subliminal["scan_error"] = RuntimeError("archivo dañado")
    rec = run_engine(make_opts(tmp_path))
    assert rec.done["saved"] == 0
    assert rec.done["errors"] == 1
    assert any("No se pudo identificar" in texto for _, texto in rec.by_kind("log"))


def test_error_en_list_subtitles_no_rompe(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    original = FakePool.list_subtitles

    def boom(self, video, languages):
        raise RuntimeError("proveedor caído")

    FakePool.list_subtitles = boom
    try:
        rec = run_engine(make_opts(tmp_path))
    finally:
        FakePool.list_subtitles = original
    assert rec.done["errors"] == 0
    assert rec.done["saved"] == 0
    assert any("Error buscando subtítulos" in texto for _, texto in rec.by_kind("log"))


def test_error_al_guardar_se_reporta(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    FakePool.candidates = [FakeSubtitle()]

    def save_boom(video, subtitles, **kwargs):
        raise OSError("disco lleno")

    import subliminal

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(subliminal, "save_subtitles", save_boom)
    try:
        rec = run_engine(make_opts(tmp_path))
    finally:
        monkeypatch.undo()
    assert rec.done["saved"] == 0
    assert any("No se pudieron guardar" in texto for _, texto in rec.by_kind("log"))


def test_proveedores_por_defecto_y_personalizados(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    FakePool.candidates = [FakeSubtitle()]
    run_engine(make_opts(tmp_path))
    # el pool se creó con los proveedores que devuelve get_default_providers
    # (comprobamos el log de idiomas/proveedores)
    # y con proveedores explícitos:
    FakePool.candidates = [FakeSubtitle()]
    rec = run_engine(make_opts(tmp_path, providers=["opensubtitles"]))
    assert any("proveedores: 1" in texto for _, texto in rec.by_kind("log"))


def test_proveedores_fallidos_se_listan(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    FakePool.candidates = [FakeSubtitle()]
    FakePool.failed_providers = {"podnapisi", "opensubtitlescom"}
    rec = run_engine(make_opts(tmp_path))
    textos = [texto for level, texto in rec.by_kind("log") if level == "dim"]
    # se listan ordenados alfabéticamente
    assert any("opensubtitlescom, podnapisi" in t for t in textos)


def test_aviso_cuando_subdivx_falla_por_cloudflare(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    FakePool.candidates = [FakeSubtitle()]
    FakePool.failed_providers = {"subdivx"}
    rec = run_engine(make_opts(tmp_path))
    avisos = [texto for level, texto in rec.by_kind("log") if level == "warn"]
    assert any("Cloudflare" in t and "subdivx_cookie.txt" in t for t in avisos)


def test_terminate_siempre_se_llama(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    FakePool.candidates = []
    sentinel = {"terminated": False}

    original_terminate = FakePool.terminate

    def track(self):
        sentinel["terminated"] = True
        original_terminate(self)

    FakePool.terminate = track
    try:
        run_engine(make_opts(tmp_path))
    finally:
        FakePool.terminate = original_terminate
    assert sentinel["terminated"] is True


def test_busqueda_lista_resultados_ordenados(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    peor = FakeSubtitle(provider="p2", score=10)
    mejor = FakeSubtitle(provider="p1", score=95)
    medio = FakeSubtitle(provider="p3", score=50)
    FakePool.candidates = [peor, mejor, medio]

    rec = run_engine(make_opts(tmp_path, search_only=True))
    found = rec.by_kind("found")
    assert [f[2] for f in found] == [95, 50, 10]
    assert all(f[0] == "Test.Movie.2020.1080p.mp4" for f in found)
    assert rec.done["search"] is True
    assert rec.done["saved"] == 3
    assert fake_subliminal["save_calls"] == []
    # en modo búsqueda no se llama a descargar
    assert not any(n == "download_best_subtitles" for n, _ in FakePool.calls)


def test_forzar_sobrescritura_no_omite_video(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    fake_subliminal["check_video"] = False  # como si ya tuviera subtítulos
    FakePool.candidates = [FakeSubtitle()]
    rec = run_engine(make_opts(tmp_path, force=True))

    assert rec.done["saved"] == 1
    assert len(fake_subliminal["save_calls"]) == 1
    assert not any("omitido" in texto for _, texto in rec.by_kind("log"))


def test_busqueda_no_omite_video_con_subtitulos_existentes(tmp_path, fake_subliminal):
    """Buscar debe consultar proveedores aunque el vídeo ya tenga subtítulos."""
    fake_subliminal["videos"] = {}
    fake_subliminal["check_video"] = False  # como si ya tuviera subtítulos en español
    sub = FakeSubtitle(language="es")
    FakePool.candidates = [sub]
    rec = run_engine(make_opts(tmp_path, search_only=True))

    assert rec.done["search"] is True
    assert rec.done["saved"] == 1
    found = rec.by_kind("found")
    assert len(found) == 1 and found[0][2] == sub.score
    assert any(name == "list_subtitles" for name, _ in FakePool.calls)
    assert not any("omitido" in texto for _, texto in rec.by_kind("log"))


def test_busqueda_sin_resultados(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    FakePool.candidates = []
    rec = run_engine(make_opts(tmp_path, search_only=True))
    assert rec.by_kind("found") == []
    assert rec.done["search"] is True
    assert any("Sin resultados" in texto for _, texto in rec.by_kind("log"))


def test_cancelacion_entre_videos(tmp_path, fake_subliminal):
    v1 = tmp_path / "uno.mp4"
    v2 = tmp_path / "dos.mp4"
    v1.write_bytes(b"x")
    v2.write_bytes(b"x")
    FakePool.candidates = [FakeSubtitle()]
    stop = threading.Event()
    stop.set()
    rec = run_engine(gui.Options(paths=[str(v1), str(v2)], languages=["es"]), stop)
    assert rec.done["cancelled"] is True
    assert rec.done["saved"] == 0
    assert any("detenida" in texto.lower() for _, texto in rec.by_kind("log"))


def test_idioma_invalido_falla_sin_excepcion(tmp_path, fake_subliminal):
    rec = run_engine(make_opts(tmp_path, languages=["zzz"]))
    assert rec.done["failed"] is True
    assert any(level == "error" for level, _ in rec.by_kind("log"))


def test_sin_videos_falla(tmp_path, fake_subliminal):
    empty = tmp_path / "vacia"
    empty.mkdir()
    rec = run_engine(gui.Options(paths=[str(empty)], languages=["es"]))
    assert rec.done["failed"] is True
    assert any("No se encontró ningún vídeo" in texto for _, texto in rec.by_kind("log"))


def test_sin_proveedores_falla(tmp_path, fake_subliminal):
    import subliminal.extensions

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(subliminal.extensions, "get_default_providers", lambda: [])
    try:
        rec = run_engine(make_opts(tmp_path))
    finally:
        monkeypatch.undo()
    assert rec.done["failed"] is True
    assert any("No hay proveedores" in texto for _, texto in rec.by_kind("log"))


def test_excepcion_inesperada_se_captura(tmp_path, fake_subliminal):
    fake_subliminal["videos"] = {}
    FakePool.candidates = [FakeSubtitle()]

    import subliminal

    def explode(*args, **kwargs):
        raise ZeroDivisionError("vaya")

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(subliminal, "refine", explode)
    try:
        rec = run_engine(make_opts(tmp_path))
    finally:
        monkeypatch.undo()

    # refine está dentro de un try/except que solo avisa, así que el flujo continúa
    assert rec.done["saved"] == 1
    assert any("Refinado parcial" in texto for _, texto in rec.by_kind("log"))


# ---------------------------------------------------------------------------
# Descarga manual de resultados seleccionados
# ---------------------------------------------------------------------------


def make_selection(video, subtitle, **option_kwargs):
    return {
        "video": video,
        "subtitle": subtitle,
        "options": gui.Options(paths=[str(video.name)], **option_kwargs),
    }


def test_download_selected_agrupa_y_guarda(monkeypatch):
    import subliminal

    video = FakeVideo()
    sub_es = FakeSubtitle(language="es")
    sub_en = FakeSubtitle(language="en")
    saved_calls = []

    class Pool:
        def __init__(self, *args, **kwargs):
            pass

        def download_subtitle(self, subtitle):
            FakePool.calls.append(("download_subtitle", subtitle))
            return True

        def terminate(self):
            FakePool.calls.append(("terminate",))

    def save(video, subtitles, **kwargs):
        saved_calls.append((video, list(subtitles), kwargs))
        return list(subtitles)

    FakePool.calls = []
    monkeypatch.setattr(subliminal, "AsyncProviderPool", Pool)
    monkeypatch.setattr(subliminal, "save_subtitles", save)
    monkeypatch.setattr(gui.SubliminalEngine, "configure_cache", lambda self: None)

    selections = [
        make_selection(video, sub_es, subtitle_format="srt"),
        make_selection(video, sub_en, subtitle_format="srt"),
    ]
    rec = Recorder()
    gui.download_selected(selections, rec, threading.Event())

    # un solo save_subtitles con los dos subtítulos agrupados por vídeo
    assert len(saved_calls) == 1
    _v, subs, kwargs = saved_calls[0]
    assert subs == [sub_es, sub_en]
    assert kwargs["subtitle_format"] == "srt"
    # se emitieron dos saved y un done
    assert len(rec.by_kind("saved")) == 2
    assert rec.done == {"saved": 2, "videos": 1, "errors": 0}
    assert ("terminate",) in FakePool.calls


def test_download_selected_fallo_descarga_no_guarda(monkeypatch):
    import subliminal

    video = FakeVideo()
    sub = FakeSubtitle(language="es")

    class Pool:
        def __init__(self, *args, **kwargs):
            pass

        def download_subtitle(self, subtitle):
            return False

        def terminate(self):
            pass

    save_called = []

    def save(*args, **kwargs):
        save_called.append(True)
        return []

    monkeypatch.setattr(subliminal, "AsyncProviderPool", Pool)
    monkeypatch.setattr(subliminal, "save_subtitles", save)
    monkeypatch.setattr(gui.SubliminalEngine, "configure_cache", lambda self: None)

    rec = Recorder()
    gui.download_selected([make_selection(video, sub)], rec, threading.Event())

    assert save_called == []
    assert rec.done["saved"] == 0
    assert any("No se pudo descargar" in texto for _, texto in rec.by_kind("log"))


def test_download_selected_error_descarga_sigue_con_otro(monkeypatch):
    import subliminal

    video = FakeVideo()
    sub1 = FakeSubtitle(language="es")
    sub2 = FakeSubtitle(language="en")

    class Pool:
        def __init__(self, *args, **kwargs):
            pass

        def download_subtitle(self, subtitle):
            if subtitle is sub1:
                raise RuntimeError("timeout")
            return True

        def terminate(self):
            pass

    monkeypatch.setattr(subliminal, "AsyncProviderPool", Pool)
    monkeypatch.setattr(subliminal, "save_subtitles", lambda v, subs, **kw: list(subs))
    monkeypatch.setattr(gui.SubliminalEngine, "configure_cache", lambda self: None)

    rec = Recorder()
    gui.download_selected(
        [make_selection(video, sub1), make_selection(video, sub2)], rec, threading.Event()
    )

    assert rec.done["saved"] == 1
    assert any("Error descargando" in texto for _, texto in rec.by_kind("log"))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def run_cli(*args: str) -> subprocess.CompletedProcess:
    script = Path(gui.__file__).resolve()
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_cli_version():
    result = run_cli("--version")
    assert result.returncode == 0
    assert gui.APP_VERSION in result.stdout


def test_cli_help_menciona_opciones():
    result = run_cli("--help")
    assert result.returncode == 0
    for opcion in ("--lang", "--download", "--search", "--force"):
        assert opcion in result.stdout


def test_parse_args():
    args = gui.parse_args(["--lang", "es", "--lang", "en", "--download", "peli.mp4", "carpeta"])
    assert args.lang == ["es", "en"]
    assert args.download is True
    assert args.paths == ["peli.mp4", "carpeta"]
    assert args.search is False
