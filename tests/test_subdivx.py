"""Pruebas del proveedor Subdivx (subdivx.com) y de su integración en la GUI."""

from __future__ import annotations

import io
import json
import os
import sqlite3
import time
from zipfile import ZipFile

import pytest
from babelfish import Language

import subliminal_gui as gui
from subliminal_subdivx import SubdivxProvider, SubdivxSubtitle
from subliminal_subdivx.provider import (
    SERVER_URL,
    parse_search_results,
)


# ---------------------------------------------------------------------------
# Dobles HTTP
# ---------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code=200, content=b"", headers=None, payload=None):
        self.status_code = status_code
        self.content = content if isinstance(content, bytes) else str(content).encode("utf-8")
        self.headers = headers or {"Server": "cloudflare"}
        self._payload = payload

    def json(self):
        if self._payload is None:
            return json.loads(self.content.decode("utf-8"))
        return self._payload


class FakeSession:
    """Sesión de requests falsa: responde según el prefijo/URL exacta."""

    def __init__(self, routes):
        self.routes = routes
        self.calls = []
        self.headers = {}
        self.closed = False

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        for key, response in self.routes.items():
            if url == key or url.startswith(key):
                if callable(response):
                    return response(method, url, kwargs)
                return response
        return FakeResponse(404, b"not found")

    def close(self):
        self.closed = True


HTML_BUSQUEDA = """
<html><body>
<div id="buscador_detalle">
  <a class="titulo_menu_izq" href="/12345.html">Inception (2010) [1080p]</a>
  <div id="buscador_detalle_sub">Inception 2010 1080p BluRay x264 - Subtítulo en español</div>
  <span class="calif">Calificación: 9</span>
  <span>Downloads: 1.234</span>
  <span>Subido por: <a href="/u/ana">ana</a></span>
  <a class="titulo_menu_izq" href="/67890.html">Otra película</a>
  <div id="buscador_detalle_sub">Otra descripción</div>
</div>
</body></html>
"""

HTML_DETALLE = """
<html><body>
<a href="bajar.php?id=12345&amp;u=abc">Bajar</a>
</body></html>
"""


def make_provider(routes=None):
    provider = SubdivxProvider(timeout=5)
    provider.initialize()
    provider.session = FakeSession(routes or {})
    return provider


# ---------------------------------------------------------------------------
# Parseo y utilidades
# ---------------------------------------------------------------------------


def test_server_url_es_subdivx():
    assert SERVER_URL.startswith("https://subdivx.com")


def test_parse_search_results_extrae_campos():
    items = parse_search_results(HTML_BUSQUEDA, "https://subdivx.com/")
    assert len(items) == 2
    primero = items[0]
    assert primero["id"] == "12345"
    assert primero["page_id"] == "12345"
    assert "Inception" in primero["title"]
    assert "Subtítulo en español" in primero["description"]
    assert primero["downloads"] == 1234
    assert primero["uploader"] == "ana"
    assert primero["page_link"].endswith("/12345.html")
    assert items[1]["id"] == "67890"


def test_parse_search_results_html_vacio():
    assert parse_search_results("") == []
    assert parse_search_results("<html>sin resultados</html>") == []


def test_build_query_pelicula_y_episodio():
    from subliminal.video import Episode, Movie

    peli = Movie("Inception.2010.1080p.mp4", "Inception", year=2010)
    assert SubdivxProvider.build_query(peli) == "Inception (2010)"

    peli_sin_anio = Movie("Inception.mp4", "Inception")
    assert SubdivxProvider.build_query(peli_sin_anio) == "Inception"

    ep = Episode("The.Big.Bang.Theory.S05E18.mp4", "The Big Bang Theory", 5, 18, title="Ep")
    assert SubdivxProvider.build_query(ep) == "The Big Bang Theory S05E18"

    sin_datos = Movie("x.mp4", "")
    assert SubdivxProvider.build_query(sin_datos) == ""


def test_subtitle_matches_pelicula():
    from subliminal.video import Movie

    peli = Movie("Inception.2010.1080p.BluRay.x264-GROUP.mp4", "Inception", year=2010, release_group="GROUP")
    sub = SubdivxSubtitle(
        Language("spa"),
        "12345",
        description="Inception 2010 1080p BluRay x264 GROUP español",
        title="Inception (2010)",
    )
    matches = sub.get_matches(peli)
    assert "title" in matches
    assert "year" in matches


def test_subtitle_matches_episodio():
    from subliminal.video import Episode

    ep = Episode("The.Big.Bang.Theory.S05E18.HDTV.x264-LOL.mkv", "The Big Bang Theory", 5, 18)
    sub = SubdivxSubtitle(
        Language("spa"),
        "1",
        description="The Big Bang Theory S05E18 HDTV x264 LOL",
        title="The Big Bang Theory 5x18",
    )
    matches = sub.get_matches(ep)
    assert {"season", "episode"} <= matches


def test_subtitle_get_path():
    from subliminal.video import Movie

    peli = Movie("/videos/Inception.2010.mp4", "Inception", year=2010)
    sub = SubdivxSubtitle(Language("spa"), "12345")
    ruta = sub.get_path(peli)
    assert ruta.endswith("Inception.2010.es.srt")


# ---------------------------------------------------------------------------
# Extracción de contenido descargado
# ---------------------------------------------------------------------------


def test_extract_subtitle_bytes_srt_directo():
    srt = b"1\n00:00:01,000 --> 00:00:02,000\nHola\n"
    assert SubdivxProvider._extract_subtitle_bytes(srt) == srt


def test_extract_subtitle_bytes_zip():
    srt = b"1\n00:00:01,000 --> 00:00:02,000\nHola\n"
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as zf:
        zf.writestr("__MACOSX/._x.srt", b"basura")
        zf.writestr("Inception.es.srt", srt)
    assert SubdivxProvider._extract_subtitle_bytes(buffer.getvalue()) == srt


def test_extract_subtitle_bytes_html_o_vacio():
    assert SubdivxProvider._extract_subtitle_bytes(b"") is None
    assert SubdivxProvider._extract_subtitle_bytes(b"<html><body>error</body></html>") is None


def test_extract_subtitle_bytes_rar_avisa():
    with pytest.raises(Exception, match="RAR"):
        SubdivxProvider._extract_subtitle_bytes(b"Rar!\x1a\x07\x00resto")


def test_find_download_link():
    provider = make_provider()
    assert provider._find_download_link(HTML_DETALLE) == "bajar.php?id=12345&u=abc"
    assert provider._find_download_link('<a href="https://cdn/sub9/Inception.srt">x</a>') == "https://cdn/sub9/Inception.srt"
    assert provider._find_download_link("<html>nada</html>") is None


# ---------------------------------------------------------------------------
# Búsqueda y descarga con HTTP simulado
# ---------------------------------------------------------------------------


def test_query_legacy_lista_subtitulos():
    page = HTML_BUSQUEDA.encode("utf-8")
    provider = make_provider({"https://subdivx.com/index.php": FakeResponse(200, page)})

    subtitles = provider.list_subtitles(
        __import__("subliminal.video", fromlist=["Movie"]).Movie("Inception.2010.mp4", "Inception", year=2010),
        {Language("spa"), Language("eng")},
    )
    assert [s.subtitle_id for s in subtitles] == ["12345", "67890"]
    assert all(s.language == Language("spa") for s in subtitles)
    assert all(s.provider_name == "subdivx" for s in subtitles)
    # primero intenta la API interna (inc/gt.php); al no estar disponible usa el HTML
    method, url, kwargs = next(c for c in provider.session.calls if c[1].endswith("index.php"))
    assert (method, url) == ("GET", "https://subdivx.com/index.php")
    assert kwargs["params"]["buscar2"] == "Inception (2010)"


def test_list_subtitles_ignora_idiomas_no_soportados():
    from subliminal.video import Movie

    provider = make_provider({})
    assert provider.list_subtitles(Movie("Inception.2010.mp4", "Inception", year=2010), {Language("eng")}) == []
    assert provider.session.calls == []


def test_query_ajax_usa_token_y_version(monkeypatch):
    from subliminal.video import Movie

    home = FakeResponse(200, b'<script src="index-min.js?v=2.3.1"></script>')
    token = FakeResponse(200, payload={"token": "tok123"})
    ajax = FakeResponse(
        200,
        payload={
            "aaData": [
                {
                    "id": "555",
                    "titulo": "Inception (2010)",
                    "descripcion": "<b>Inception</b> 1080p español",
                    "nick": "ana",
                    "descargas": "1.234",
                }
            ]
        },
    )
    provider = make_provider(
        {
            "https://subdivx.com/inc/gt.php": token,
            "https://subdivx.com/inc/ajax.php": ajax,
            "https://subdivx.com/": home,
        }
    )
    subtitles = provider.list_subtitles(Movie("Inception.2010.mp4", "Inception", year=2010), {Language("spa")})
    assert len(subtitles) == 1
    sub = subtitles[0]
    assert sub.subtitle_id == "555"
    assert sub.description == "Inception 1080p español"
    assert sub.uploader == "ana"
    assert sub.downloads == 1234

    ajax_call = next(c for c in provider.session.calls if c[1].endswith("inc/ajax.php"))
    assert ajax_call[0] == "POST"
    assert ajax_call[2]["data"]["buscar231"] == "Inception (2010)"
    assert ajax_call[2]["data"]["token"] == "tok123"


def test_looks_challenged_distingue_forbidden_normal():
    reto = FakeResponse(403, b"<html><title>Just a moment...</title>cf-chl</html>", {"cf-mitigated": "challenge"})
    assert SubdivxProvider._looks_challenged(reto) is True
    cf_block = FakeResponse(403, b"<html><title>Attention Required! | Cloudflare</title></html>", {"Server": "cloudflare"})
    assert SubdivxProvider._looks_challenged(cf_block) is True
    # 403 normal del servidor (Apache) detrás de Cloudflare: no es un reto
    normal = FakeResponse(403, b"<html><head><title>403 Forbidden</title></head></html>", {"Server": "cloudflare"})
    assert SubdivxProvider._looks_challenged(normal) is False


def test_download_subtitle_usa_descargar_php_primero():
    srt = b"1\n00:00:01,000 --> 00:00:02,000\nHola\n"
    provider = make_provider({"https://subdivx.com/descargar.php": FakeResponse(200, srt)})
    sub = SubdivxSubtitle(Language("spa"), "295712", page_link="https://subdivx.com/295712")
    provider.download_subtitle(sub)
    assert sub.content == srt
    method, url, kwargs = provider.session.calls[0]
    assert (method, url) == ("GET", "https://subdivx.com/descargar.php")
    assert kwargs["params"] == {"f": "1", "id": "295712"}
    assert kwargs["headers"]["Referer"] == "https://subdivx.com/295712"
    # no necesita la página de detalle antigua
    assert all("295712.html" not in c[1] for c in provider.session.calls)


def test_download_subtitle_descargar_php_zip():
    srt = b"1\n00:00:01,000 --> 00:00:02,000\nHola\n"
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as zf:
        zf.writestr("Inception.es.srt", srt)
    provider = make_provider({"https://subdivx.com/descargar.php": FakeResponse(200, buffer.getvalue())})
    sub = SubdivxSubtitle(Language("spa"), "12345")
    provider.download_subtitle(sub)
    assert sub.content == srt


def test_download_subtitle_descargar_php_html_avisa():
    provider = make_provider(
        {
            "https://subdivx.com/descargar.php": FakeResponse(200, b"<html><body>login</body></html>"),
            "https://subdivx.com/99999.html": FakeResponse(404, b""),
            "https://subdivx.com/99999": FakeResponse(404, b""),
        }
    )
    sub = SubdivxSubtitle(Language("spa"), "99999")
    with pytest.raises(Exception, match="página HTML"):
        provider.download_subtitle(sub)


def test_extraer_rar_con_herramienta_simulada(monkeypatch, tmp_path):
    import subliminal_subdivx.provider as provider_module

    srt = b"1\n00:00:01,000 --> 00:00:02,000\nHola\n"

    def fake_which(name):
        return "/usr/bin/unrar" if name == "unrar" else None

    def fake_run(command, capture_output=True, timeout=30):
        # unrar x -o+ -y archivo.rar outdir/
        outdir = command[-1]
        os.makedirs(outdir, exist_ok=True)
        with open(os.path.join(outdir, "Inception.es.srt"), "wb") as handle:
            handle.write(srt)

        class Result:
            returncode = 0
            stderr = b""
            stdout = b""

        return Result()

    monkeypatch.setattr(provider_module.shutil, "which", fake_which)
    monkeypatch.setattr(provider_module.subprocess, "run", fake_run)
    data = provider_module._extract_rar_subtitle(b"Rar!\x1a\x07\x00contenido")
    assert data == srt


def test_extraer_rar_sin_herramientas_avisa(monkeypatch):
    import subliminal_subdivx.provider as provider_module

    monkeypatch.setattr(provider_module.shutil, "which", lambda name: None)
    with pytest.raises(Exception, match="RAR"):
        provider_module._extract_rar_subtitle(b"Rar!\x1a\x07\x00contenido")


def test_download_subtitle_usa_pagina_y_bajar():
    srt = b"1\n00:00:01,000 --> 00:00:02,000\nHola\n"
    provider = make_provider(
        {
            "https://subdivx.com/sub9/12345": FakeResponse(404, b""),
            "https://subdivx.com/12345.html": FakeResponse(200, HTML_DETALLE),
            "https://subdivx.com/bajar.php": FakeResponse(200, srt),
        }
    )
    sub = SubdivxSubtitle(
        Language("spa"), "12345", page_id="12345", page_link="https://subdivx.com/12345.html"
    )
    provider.download_subtitle(sub)
    assert sub.content == srt


def test_download_subtitle_respuesta_rar_usa_extractor(monkeypatch):
    srt = b"1\n00:00:01,000 --> 00:00:02,000\nHola\n"
    import subliminal_subdivx.provider as provider_module

    monkeypatch.setattr(provider_module, "_extract_rar_subtitle", lambda data: srt)
    provider = make_provider(
        {"https://subdivx.com/descargar.php": FakeResponse(200, b"Rar!\x1a\x07\x00resto")}
    )
    sub = SubdivxSubtitle(Language("spa"), "295712")
    provider.download_subtitle(sub)
    assert sub.content == srt
    assert provider.session.calls[0][1] == "https://subdivx.com/descargar.php"


def test_download_subtitle_sin_fuente_avisa():
    provider = make_provider({})
    sub = SubdivxSubtitle(Language("spa"), "99999", page_link="https://subdivx.com/99999.html")
    with pytest.raises(Exception, match="No se pudo descargar"):
        provider.download_subtitle(sub)


def test_cloudflare_403_explica_cookies():
    from subliminal.exceptions import ProviderError
    from subliminal.video import Movie

    reto = FakeResponse(403, b"<html><title>Just a moment...</title>cf-chl</html>", {"cf-mitigated": "challenge"})
    provider = make_provider({"https://subdivx.com/": reto})
    with pytest.raises(ProviderError, match="SUBDIVX_COOKIE"):
        provider.list_subtitles(Movie("Inception.2010.mp4", "Inception", year=2010), {Language("spa")})


def test_cookie_y_user_agent_desde_entorno(monkeypatch):
    monkeypatch.setenv("SUBDIVX_COOKIE", "cf_clearance=abc; sdx=xyz")
    monkeypatch.setenv("SUBDIVX_USER_AGENT", "MiNavegador/1.0")
    provider = SubdivxProvider()
    provider.initialize()
    assert provider.session.headers["Cookie"] == "cf_clearance=abc; sdx=xyz"
    assert provider.session.headers["User-Agent"] == "MiNavegador/1.0"
    provider.terminate()
    assert provider.session is None


def test_cookie_y_user_agent_desde_archivo_config(tmp_path, monkeypatch):
    monkeypatch.delenv("SUBDIVX_COOKIE", raising=False)
    monkeypatch.delenv("SUBDIVX_USER_AGENT", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config = tmp_path / "subliminal-gui"
    config.mkdir()
    (config / "subdivx_cookie.txt").write_text("Cookie: cf_clearance=abc;\n sdx=xyz\n", encoding="utf-8")
    (config / "subdivx_user_agent.txt").write_text("Navegador/2.0\n", encoding="utf-8")

    provider = SubdivxProvider()
    provider.initialize()
    try:
        assert provider.session.headers["Cookie"] == "cf_clearance=abc; sdx=xyz"
        assert provider.session.headers["User-Agent"] == "Navegador/2.0"
    finally:
        provider.terminate()


def test_parse_subdivx_request_curl_de_firefox():
    curl = (
        "curl 'https://subdivx.com/' -H 'User-Agent: Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0' "
        "-H 'Accept: text/html,application/xhtml+xml' "
        "-H 'Cookie: cf_clearance=abc123; sdx=xyz789; __cf_bm=otra' "
        "-H 'Upgrade-Insecure-Requests: 1' --compressed"
    )
    cookie, ua = gui.parse_subdivx_request(curl)
    assert cookie == "cf_clearance=abc123; sdx=xyz789; __cf_bm=otra"
    assert ua.startswith("Mozilla/5.0") and "Firefox/133.0" in ua


def test_parse_subdivx_request_cabecera_y_valor_directo():
    assert gui.parse_subdivx_request("Cookie: cf_clearance=abc; sdx=xyz") == (
        "cf_clearance=abc; sdx=xyz",
        "",
    )
    assert gui.parse_subdivx_request("Cookie: cf_clearance=abc;\n sdx=xyz\n") == (
        "cf_clearance=abc; sdx=xyz",
        "",
    )
    assert gui.parse_subdivx_request("cf_clearance=abc; sdx=xyz") == (
        "cf_clearance=abc; sdx=xyz",
        "",
    )
    assert gui.parse_subdivx_request("Cookie: cf_clearance=abc; sdx=xyz\n") == (
        "cf_clearance=abc; sdx=xyz",
        "",
    )
    headers = (
        "GET / HTTP/2\n"
        "Host: subdivx.com\n"
        "User-Agent: Firefox/140.0\n"
        "Cookie: cf_clearance=abc; sdx=xyz\n"
        "Accept-Language: es-ES\n"
    )
    assert gui.parse_subdivx_request(headers) == ("cf_clearance=abc; sdx=xyz", "Firefox/140.0")


def test_parse_subdivx_request_vacio_o_invalido():
    assert gui.parse_subdivx_request("") == ("", "")
    assert gui.parse_subdivx_request("   ") == ("", "")
    assert gui.parse_subdivx_request("https://subdivx.com/") == ("", "")


def _fake_firefox_profile(base, name, rows):
    profile = base / ".mozilla" / "firefox" / name
    profile.mkdir(parents=True)
    database = profile / "cookies.sqlite"
    connection = sqlite3.connect(database)
    connection.execute(
        "CREATE TABLE moz_cookies ("
        "id INTEGER PRIMARY KEY, name TEXT, value TEXT, host TEXT, path TEXT, "
        "expiry INTEGER, isSecure INTEGER, isHttpOnly INTEGER)"
    )
    connection.executemany(
        "INSERT INTO moz_cookies (name, value, host, path, expiry, isSecure, isHttpOnly) "
        "VALUES (?, ?, ?, '/', ?, 1, 1)",
        rows,
    )
    connection.commit()
    connection.close()
    return profile


def _fake_profiles_ini(base, profiles):
    ini = base / ".mozilla" / "firefox" / "profiles.ini"
    lines = ["[General]", "StartWithLastProfile=1", "Version=2", ""]
    for index, (name, path) in enumerate(profiles):
        lines += [f"[Profile{index}]", f"Name={name}", "IsRelative=1", f"Path={path}", ""]
    ini.write_text("\n".join(lines), encoding="utf-8")


def test_leer_cookies_subdivx_de_firefox(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    now = time.time()
    future_ms = int((now + 365 * 86400) * 1000)
    expired = int(now - 3600)
    _fake_firefox_profile(
        tmp_path,
        "abc.default-release",
        [
            ("sdx_theme", "light", "subdivx.com", future_ms),
            ("cf_clearance", "CF-VALUE", ".subdivx.com", future_ms),
            ("caducada", "x", "subdivx.com", expired),
            ("otra_web", "no", ".example.com", future_ms),
            ("subdominio", "no", "evil-subdivx.com", future_ms),
        ],
    )
    _fake_firefox_profile(tmp_path, "otro.default", [("sdx_theme", "dark", "subdivx.com", future_ms)])
    _fake_profiles_ini(
        tmp_path,
        [("default", "otro.default"), ("default-release", "abc.default-release")],
    )

    profiles = gui._firefox_profile_dirs()
    assert [p.name for p in profiles][:2] == ["abc.default-release", "otro.default"]

    header, profile = gui.read_firefox_subdivx_cookies()
    assert profile.endswith("abc.default-release")
    # cf_clearance primero; sin caducadas ni cookies de otros dominios
    assert header == "cf_clearance=CF-VALUE; sdx_theme=light"


def test_leer_cookies_firefox_sin_perfiles(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert gui._firefox_profile_dirs() == []
    assert gui.read_firefox_subdivx_cookies() == ("", "")


def test_detectar_user_agent_firefox(monkeypatch):
    class Result:
        stdout = "Mozilla Firefox 162.0.1\n"

    monkeypatch.setattr(gui.subprocess, "run", lambda *a, **k: Result())
    monkeypatch.setattr(gui.platform, "machine", lambda: "x86_64")
    assert gui.detect_firefox_user_agent() == (
        "Mozilla/5.0 (X11; Linux x86_64; rv:162.0) Gecko/20100101 Firefox/162.0"
    )


def test_importar_subdivx_desde_firefox(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    now_ms = int((time.time() + 3600) * 1000)
    _fake_firefox_profile(
        tmp_path, "abc.default-release", [("cf_clearance", "CF", ".subdivx.com", now_ms)]
    )
    _fake_profiles_ini(tmp_path, [("default-release", "abc.default-release")])
    monkeypatch.setattr(gui, "detect_firefox_user_agent", lambda: "FirefoxUA/162.0")
    cookie, ua, profile = gui.import_subdivx_from_firefox()
    assert cookie == "cf_clearance=CF"
    assert ua == "FirefoxUA/162.0"
    assert profile.endswith("abc.default-release")


def test_guardar_y_borrar_config_subdivx(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "CONFIG_DIR", tmp_path)
    monkeypatch.delenv("SUBDIVX_COOKIE", raising=False)
    monkeypatch.delenv("SUBDIVX_USER_AGENT", raising=False)

    gui.save_subdivx_config("Cookie: cf_clearance=abc; sdx=xyz\n", "Navegador/3.0")
    cookie_file = tmp_path / "subdivx_cookie.txt"
    ua_file = tmp_path / "subdivx_user_agent.txt"
    assert cookie_file.read_text(encoding="utf-8").strip() == "Cookie: cf_clearance=abc; sdx=xyz"
    assert ua_file.read_text(encoding="utf-8").strip() == "Navegador/3.0"
    assert gui.os.environ["SUBDIVX_COOKIE"] == "Cookie: cf_clearance=abc; sdx=xyz"
    assert gui.os.environ["SUBDIVX_USER_AGENT"] == "Navegador/3.0"

    gui.save_subdivx_config("", "")
    assert not cookie_file.exists()
    assert not ua_file.exists()
    assert "SUBDIVX_COOKIE" not in gui.os.environ
    assert "SUBDIVX_USER_AGENT" not in gui.os.environ


def test_renovar_cookie_subdivx_desde_firefox_si_caduco(tmp_path, monkeypatch):
    import subliminal_subdivx

    class FakeProvider:
        server_url = "https://subdivx.com/"

        def __init__(self, *, timeout=15, cookie=None, user_agent=None, max_results=40):
            self.cookie = cookie

        def initialize(self):
            pass

        def terminate(self):
            pass

        def _request(self, method, url, **kwargs):
            if self.cookie == "cookie-nueva":
                return object()
            raise RuntimeError("Cloudflare 403")

    monkeypatch.setattr(gui, "CONFIG_DIR", tmp_path)
    monkeypatch.delenv("SUBDIVX_COOKIE", raising=False)
    monkeypatch.delenv("SUBDIVX_USER_AGENT", raising=False)
    (tmp_path / "subdivx_cookie.txt").write_text("cookie-vieja\n", encoding="utf-8")
    monkeypatch.setattr(subliminal_subdivx, "SubdivxProvider", FakeProvider)
    monkeypatch.setattr(
        gui,
        "import_subdivx_from_firefox",
        lambda: ("cookie-nueva", "Firefox/162.0", "/perfiles/abc.default-release"),
    )

    message = gui.refresh_subdivx_cookie_if_needed()
    assert "renovada automáticamente desde Firefox" in message
    assert "abc.default-release" in message
    assert (tmp_path / "subdivx_cookie.txt").read_text(encoding="utf-8").strip() == "cookie-nueva"
    assert (tmp_path / "subdivx_user_agent.txt").read_text(encoding="utf-8").strip() == "Firefox/162.0"
    assert gui.os.environ["SUBDIVX_COOKIE"] == "cookie-nueva"


def test_renovar_cookie_subdivx_no_hace_nada_si_es_valida(tmp_path, monkeypatch):
    import subliminal_subdivx

    class FakeProvider:
        server_url = "https://subdivx.com/"

        def __init__(self, *, timeout=15, cookie=None, user_agent=None, max_results=40):
            self.cookie = cookie

        def initialize(self):
            pass

        def terminate(self):
            pass

        def _request(self, method, url, **kwargs):
            if self.cookie == "cookie-buena":
                return object()
            raise RuntimeError("Cloudflare 403")

    monkeypatch.setattr(gui, "CONFIG_DIR", tmp_path)
    monkeypatch.delenv("SUBDIVX_USER_AGENT", raising=False)
    # El entorno tenía una cookie antigua, pero el archivo tiene una válida
    monkeypatch.setenv("SUBDIVX_COOKIE", "cookie-vieja")
    (tmp_path / "subdivx_cookie.txt").write_text("cookie-buena\n", encoding="utf-8")
    monkeypatch.setattr(subliminal_subdivx, "SubdivxProvider", FakeProvider)

    def no_importar():
        raise AssertionError("No debería importar de Firefox si la cookie guardada sirve")

    monkeypatch.setattr(gui, "import_subdivx_from_firefox", no_importar)
    assert gui.refresh_subdivx_cookie_if_needed() == ""
    assert gui.os.environ["SUBDIVX_COOKIE"] == "cookie-buena"


def test_renovar_cookie_subdivx_sin_firefox_no_rompe(tmp_path, monkeypatch):
    import subliminal_subdivx

    class FakeProvider:
        server_url = "https://subdivx.com/"

        def __init__(self, *, timeout=15, cookie=None, user_agent=None, max_results=40):
            self.cookie = cookie

        def initialize(self):
            pass

        def terminate(self):
            pass

        def _request(self, method, url, **kwargs):
            raise RuntimeError("Cloudflare 403")

    monkeypatch.setattr(gui, "CONFIG_DIR", tmp_path)
    monkeypatch.delenv("SUBDIVX_COOKIE", raising=False)
    (tmp_path / "subdivx_cookie.txt").write_text("cookie-vieja\n", encoding="utf-8")
    monkeypatch.setattr(subliminal_subdivx, "SubdivxProvider", FakeProvider)
    monkeypatch.setattr(gui, "import_subdivx_from_firefox", lambda: ("", "", ""))
    assert gui.refresh_subdivx_cookie_if_needed() == ""


def test_probar_conexion_subdivx_usa_cookie_y_ua(monkeypatch):
    calls = {}

    class FakeProvider:
        def __init__(self, *, timeout=15, cookie=None, user_agent=None, max_results=40):
            calls["init"] = (timeout, cookie, user_agent)

        def initialize(self):
            calls["initialized"] = True

        def list_subtitles(self, video, languages):
            calls["video"] = video
            calls["languages"] = languages
            return ["a", "b"]

        def terminate(self):
            calls["terminated"] = True

    monkeypatch.setattr(gui, "ensure_bundled_providers", lambda: True)
    import subliminal_subdivx

    monkeypatch.setattr(subliminal_subdivx, "SubdivxProvider", FakeProvider)
    count = gui.test_subdivx_connection("cf_clearance=abc; sdx=xyz", "MiUA/1.0", timeout=7)
    assert count == 2
    assert calls["init"] == (7, "cf_clearance=abc; sdx=xyz", "MiUA/1.0")
    assert calls["initialized"] and calls["terminated"]
    assert "Inception" in calls["video"].title


def test_provider_se_registra_en_subliminal():
    assert gui.ensure_bundled_providers() is True
    assert "subdivx" in gui.available_providers()
    assert "subdivx" not in gui.available_providers(use_subdivx=False)


# ---------------------------------------------------------------------------
# Selección de proveedores en la GUI
# ---------------------------------------------------------------------------


def test_resolve_providers_vacio_con_y_sin_subdivx():
    assert gui.resolve_providers("", use_subdivx=True) is None

    sin_subdivx = gui.resolve_providers("", use_subdivx=False)
    assert sin_subdivx is not None
    assert "subdivx" not in sin_subdivx
    assert len(sin_subdivx) >= 1


def test_resolve_providers_texto_agrega_subdivx():
    assert gui.resolve_providers("opensubtitles, podnapisi", use_subdivx=True) == [
        "opensubtitles",
        "podnapisi",
        "subdivx",
    ]
    # no lo duplica
    assert gui.resolve_providers("subdivx", use_subdivx=True) == ["subdivx"]
    assert gui.resolve_providers("  opensubtitles   subdivx ", use_subdivx=True) == [
        "opensubtitles",
        "subdivx",
    ]


def test_resolve_providers_texto_quita_subdivx():
    assert gui.resolve_providers("subdivx, opensubtitles", use_subdivx=False) == ["opensubtitles"]
    # si solo estaba subdivx y se desmarca, se vuelve a "todos menos subdivx"
    resultado = gui.resolve_providers("subdivx", use_subdivx=False)
    assert resultado is not None and "subdivx" not in resultado


def test_settings_guarda_use_subdivx(tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(gui, "SETTINGS_FILE", tmp_path / "settings.json")
    original = gui.Settings(providers="opensubtitles", use_subdivx=False)
    original.save()
    loaded = gui.Settings.load()
    assert loaded.use_subdivx is False
    assert loaded.providers == "opensubtitles"
    assert gui.Settings().use_subdivx is True
