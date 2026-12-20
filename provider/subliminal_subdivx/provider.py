"""Proveedor Subdivx (subdivx.com) para subliminal.

Subdivx es un sitio argentino de subtítulos, mayoritariamente en español.
Este proveedor:

* busca por el título (y año / temporada-episodio) del vídeo,
* primero intenta la API interna actual (``inc/gt.php`` + ``inc/ajax.php``),
* y si no está disponible, usa la búsqueda HTML clásica (``index.php?buscar2=…``),
* descarga el archivo (directo, .zip o página de detalle con ``bajar.php``).

El sitio está protegido por Cloudflare. Si la petición recibe un desafío anti-bots se
lanza un :class:`~subliminal.exceptions.ProviderError` explicando cómo reutilizar las
cookies del navegador mediante la variable de entorno ``SUBDIVX_COOKIE``.
"""

from __future__ import annotations

import html as html_lib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from typing import Any, ClassVar
from urllib.parse import parse_qs, unquote, urljoin, urlparse
from zipfile import BadZipFile, ZipFile

from babelfish import Language
from requests import RequestException, Response, Session
from subliminal.exceptions import ProviderError
from subliminal.matches import guess_matches
from subliminal.providers import Provider
from subliminal.subtitle import Subtitle
from subliminal.utils import safely_guessit
from subliminal.video import Episode, Movie, Video

logger = logging.getLogger(__name__)

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

SERVER_URL = os.environ.get("SUBDIVX_URL", "https://subdivx.com/").rstrip("/") + "/"
SEARCH_URL = SERVER_URL + "index.php"
AJAX_URL = SERVER_URL + "inc/ajax.php"
TOKEN_URL = SERVER_URL + "inc/gt.php?gt=1"

SUBTITLE_EXTENSIONS = (".srt", ".ssa", ".ass", ".sub", ".vtt", ".smi")

CLOUDFLARE_MESSAGE = (
    "Subdivx está protegido por Cloudflare y rechazó la petición (HTTP {code}). "
    "Abre https://subdivx.com/ en tu navegador, supera la verificación y copia la "
    "cabecera Cookie de la petición a la variable de entorno SUBDIVX_COOKIE o al archivo "
    "~/.config/subliminal-gui/subdivx_cookie.txt "
    "(por ejemplo: cf_clearance=...; sdx=...). "
    "También puedes definir SUBDIVX_USER_AGENT (o ~/.config/subliminal-gui/subdivx_user_agent.txt) "
    "con el User-Agent del navegador."
)

CHALLENGE_MARKERS = (
    "just a moment",
    "cf-chl",
    "challenge-platform",
    "enable javascript and cookies",
    "attention required",
    "sorry, you have been blocked",
    "cloudflare ray id",
    "error 1020",
)

_CHALLENGE_MSG = CLOUDFLARE_MESSAGE


# ---------------------------------------------------------------------------
# Utilidades de texto / HTML
# ---------------------------------------------------------------------------


def _strip_html(value: str | None) -> str:
    if not value:
        return ""
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", str(value))
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _normalize(text: str) -> str:
    """Minúsculas y sin acentos, para comparar títulos."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    ascii_text = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", ascii_text.lower()).strip()


def _to_int(value: Any) -> int:
    if isinstance(value, int):
        return value
    if value is None:
        return 0
    digits = re.sub(r"[^\d]", "", str(value))
    return int(digits) if digits else 0


def _read_user_config(filename: str) -> str | None:
    """Lee un valor de ``~/.config/subliminal-gui/<filename>`` si existe."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config"
    )
    path = os.path.join(base, "subliminal-gui", filename)
    try:
        with open(path, encoding="utf-8") as handle:
            value = handle.read().strip()
    except OSError:
        return None
    return value or None


def _decode_html(response: Response) -> str:
    """El sitio mezcla UTF-8 y latin-1 según la página; probar UTF-8 primero."""
    raw = response.content or b""
    for encoding in ("utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def _extract_rar_subtitle(content: bytes) -> bytes:
    """Extrae el primer subtítulo de un RAR usando unrar, 7z o bsdtar."""
    tools: list[tuple[str, str]] = []
    for name in ("unrar", "7z", "7za", "7zz", "bsdtar"):
        executable = shutil.which(name)
        if executable:
            tools.append((name, executable))
    if not tools:
        raise ProviderError(
            "El subtítulo de Subdivx viene en un archivo RAR y no hay herramienta para "
            "extraerlo. Instala 'unrar' o 'p7zip-full' (7z) y vuelve a intentarlo."
        )

    with tempfile.TemporaryDirectory(prefix="subdivx-rar-") as tmpdir:
        archive = os.path.join(tmpdir, "subdivx.rar")
        with open(archive, "wb") as handle:
            handle.write(content)
        outdir = os.path.join(tmpdir, "out")
        failed: list[str] = []

        for name, executable in tools:
            shutil.rmtree(outdir, ignore_errors=True)
            os.makedirs(outdir, exist_ok=True)
            if name == "bsdtar":
                commands = [[executable, "-xf", archive, "-C", outdir]]
            elif name.startswith("7z"):
                commands = [[executable, "x", "-y", f"-o{outdir}", archive]]
            else:
                commands = [
                    [executable, "x", "-o+", "-y", archive, outdir + os.sep],
                    [executable, "x", "-y", archive, outdir + os.sep],
                ]

            extracted = False
            for command in commands:
                try:
                    result = subprocess.run(command, capture_output=True, timeout=30)
                except Exception as exc:  # noqa: BLE001
                    failed.append(f"{name}: {exc}")
                    break
                if result.returncode == 0:
                    extracted = True
                    break
                stderr = result.stderr.decode("utf-8", "ignore").strip()[:120]
                failed.append(f"{name}: {stderr or 'error ' + str(result.returncode)}")
            if not extracted:
                continue

            candidates: list[str] = []
            for root, _dirs, files in os.walk(outdir):
                if "__MACOSX" in root:
                    continue
                for filename in files:
                    if filename.startswith("."):
                        continue
                    if filename.lower().endswith(SUBTITLE_EXTENSIONS):
                        candidates.append(os.path.join(root, filename))
            if not candidates:
                candidates = [
                    os.path.join(root, filename)
                    for root, _dirs, files in os.walk(outdir)
                    if "__MACOSX" not in root
                    for filename in files
                    if not filename.startswith(".")
                ]
            if not candidates:
                failed.append(f"{name}: el RAR no contiene subtítulos")
                continue
            candidates.sort(
                key=lambda path: (
                    not path.lower().endswith(".srt"),
                    len(os.path.basename(path)),
                    path,
                )
            )
            with open(candidates[0], "rb") as handle:
                data = handle.read()
            if data:
                return data

    detail = f" ({'; '.join(failed[:2])})" if failed else ""
    raise ProviderError(
        "No se pudo extraer el subtítulo del archivo RAR de Subdivx"
        f"{detail}. Instala 'unrar' o 'p7zip-full' (7z)."
    )


# ---------------------------------------------------------------------------
# Subtítulo
# ---------------------------------------------------------------------------


class SubdivxSubtitle(Subtitle):
    """Un subtítulo de Subdivx."""

    provider_name: ClassVar[str] = "subdivx"

    def __init__(
        self,
        language: Language,
        subtitle_id: str,
        *,
        page_id: str | None = None,
        description: str = "",
        title: str = "",
        uploader: str = "",
        downloads: int = 0,
        calification: int | None = None,
        page_link: str | None = None,
        hearing_impaired: bool = False,
    ) -> None:
        super().__init__(
            language,
            subtitle_id,
            hearing_impaired=hearing_impaired,
            page_link=page_link,
        )
        self.page_id = page_id or subtitle_id
        self.description = description
        self.title = title
        self.uploader = uploader
        self.downloads = int(downloads or 0)
        self.calification = calification

    @property
    def info(self) -> str:
        """Texto visible del resultado (descripción o título)."""
        return self.description or self.title or str(self.id)

    def get_matches(self, video: Video) -> set[str]:
        """Coincidencias con el vídeo para calcular la puntuación de subliminal."""
        matches: set[str] = set()
        raw_text = f"{self.title} {self.description}"
        text = _normalize(raw_text)

        video_type = "episode" if isinstance(video, Episode) else "movie"
        guessed: dict[str, Any] = {}
        try:
            guessed = safely_guessit(self.description or self.title, {"type": video_type}) or {}
        except Exception:  # noqa: BLE001
            guessed = {}

        if guessed:
            try:
                matches |= guess_matches(video, guessed)
            except Exception:  # noqa: BLE001
                logger.debug("No se pudieron calcular coincidencias de guessit", exc_info=True)

        if isinstance(video, Episode):
            if video.series and _normalize(video.series) in text:
                matches.add("series")
            if video.season is not None and video.episode is not None:
                s, e = int(video.season), int(video.episode)
                tokens = {
                    f"s{s:02d}e{e:02d}",
                    f"s{s}e{e}",
                    f"s{s:02d} e{e:02d}",
                    f"{s}x{e:02d}",
                    f"{s}x{e}",
                }
                flat = text.replace(" ", "")
                if any(tok.replace(" ", "") in flat for tok in tokens):
                    matches |= {"season", "episode"}
                if re.search(rf"temporada\s*0*{s}\b", text) and re.search(
                    rf"episodio\s*0*{e}\b", text
                ):
                    matches |= {"season", "episode"}
            if video.title and _normalize(video.title) in text:
                matches.add("title")
        else:
            if video.title and _normalize(video.title) in text:
                matches.add("title")
            if video.year and re.search(rf"\b{video.year}\b", raw_text):
                matches.add("year")

        if video.release_group and _normalize(video.release_group) in text:
            matches.add("release_group")

        return matches


# ---------------------------------------------------------------------------
# Análisis del HTML de búsqueda (clásico)
# ---------------------------------------------------------------------------

_OPEN_ANCHOR_RE = re.compile(r"<a\b([^>]*)>", re.IGNORECASE)
_HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_DESC_RE = re.compile(
    r"""id\s*=\s*["']buscador_detalle_sub["'][^>]*>(.*?)</div>""",
    re.IGNORECASE | re.DOTALL,
)
_CALIF_RE = re.compile(r"calif(?:icacion)?[^\d]{0,12}(\d)", re.IGNORECASE)
_DOWNLOADS_RE = re.compile(
    r"Downloads\s*:?\s*(?:</b>)?\s*:?\s*([\d.,]+)", re.IGNORECASE
)
_UPLOADER_RE = re.compile(
    r"Subido\s+por\s*:?\s*(?:</b>)?\s*(?:<a[^>]*>)?\s*([^<]+)", re.IGNORECASE
)


def parse_search_results(html: str, base_url: str = SERVER_URL) -> list[dict[str, Any]]:
    """Extrae los resultados de la página HTML de búsqueda de Subdivx.

    Devuelve una lista de diccionarios con ``id``, ``title``, ``description``,
    ``calification``, ``downloads``, ``uploader`` y ``page_link``.
    """
    if not html:
        return []

    anchors = list(_OPEN_ANCHOR_RE.finditer(html))
    title_anchors: list[tuple[re.Match[str], str]] = []
    for match in anchors:
        attrs = match.group(1)
        if "titulo_menu_izq" not in attrs.lower():
            continue
        href_match = _HREF_RE.search(attrs)
        if not href_match:
            continue
        href = html_lib.unescape(href_match.group(1)).strip()
        if not href.lower().endswith(".html"):
            continue
        title_anchors.append((match, href))

    results: list[dict[str, Any]] = []
    for index, (match, href) in enumerate(title_anchors):
        next_start = (
            title_anchors[index + 1][0].start()
            if index + 1 < len(title_anchors)
            else len(html)
        )
        block = html[match.end() : min(next_start, match.end() + 12000)]

        page_link = urljoin(base_url, href)
        path = urlparse(page_link).path.rstrip("/")
        page_id = unquote(path.rsplit("/", 1)[-1])
        if page_id.lower().endswith(".html"):
            page_id = page_id[:-5]
        if not page_id:
            continue

        # título: texto del propio enlace (antes del cierre </a> o de la imagen)
        inner = block.split("</a>", 1)[0]
        if "<img" in inner.lower():
            inner = inner.split("<img", 1)[0] if "<img" in inner else inner
            # el título suele estar antes de la imagen; si no, se ignora
        title = _strip_html(inner)[:300]

        desc_match = _DESC_RE.search(block)
        description = _strip_html(desc_match.group(1)) if desc_match else title

        calif_match = _CALIF_RE.search(block)
        calification = int(calif_match.group(1)) if calif_match else None

        downloads_match = _DOWNLOADS_RE.search(block)
        downloads = _to_int(downloads_match.group(1)) if downloads_match else 0

        uploader_match = _UPLOADER_RE.search(block)
        uploader = _strip_html(uploader_match.group(1)) if uploader_match else ""

        results.append(
            {
                "id": page_id,
                "page_id": page_id,
                "title": title,
                "description": description or title,
                "calification": calification,
                "downloads": downloads,
                "uploader": uploader,
                "page_link": page_link,
            }
        )
    return results


# ---------------------------------------------------------------------------
# Proveedor
# ---------------------------------------------------------------------------


class SubdivxProvider(Provider):
    """Proveedor Subdivx (subtítulos en español)."""

    languages: ClassVar[set[Language]] = {Language("spa")}
    video_types: ClassVar[tuple[type[Video], ...]] = (Episode, Movie)
    subtitle_class: ClassVar[type[SubdivxSubtitle]] = SubdivxSubtitle

    server_url: ClassVar[str] = SERVER_URL
    search_url: ClassVar[str] = SEARCH_URL
    ajax_url: ClassVar[str] = AJAX_URL
    token_url: ClassVar[str] = TOKEN_URL

    timeout: int
    session: Session | None
    cookie: str | None
    max_results: int

    def __init__(
        self,
        *,
        timeout: int = 15,
        cookie: str | None = None,
        user_agent: str | None = None,
        max_results: int = 40,
    ) -> None:
        self.timeout = max(1, int(timeout))
        self.cookie = cookie
        self._custom_user_agent = user_agent
        self.max_results = max(1, int(max_results))
        self.session = None

    # -- ciclo de vida ---------------------------------------------------

    def initialize(self) -> None:
        self.session = Session()
        ua = (
            self._custom_user_agent
            or os.environ.get("SUBDIVX_USER_AGENT")
            or _read_user_config("subdivx_user_agent.txt")
            or BROWSER_USER_AGENT
        )
        self.session.headers.update(
            {
                "User-Agent": ua,
                "Accept-Language": "es-AR,es;q=0.9,en;q=0.6",
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
            }
        )
        cookie = (
            self.cookie
            or os.environ.get("SUBDIVX_COOKIE")
            or _read_user_config("subdivx_cookie.txt")
        )
        if cookie:
            # Acepta tanto "cf_clearance=...; sdx=..." como "Cookie: cf_clearance=...; sdx=..."
            if cookie.lower().startswith("cookie:"):
                cookie = cookie.split(":", 1)[1].strip()
            self.session.headers["Cookie"] = " ".join(cookie.split())

    def terminate(self) -> None:
        if self.session is None:
            return
        try:
            self.session.close()
        finally:
            self.session = None

    # -- peticiones ------------------------------------------------------

    @staticmethod
    def _looks_challenged(response: Response) -> bool:
        if response.headers.get("cf-mitigated"):
            return True
        snippet = (response.content or b"")[:6000].decode("utf-8", "ignore").lower()
        if any(marker in snippet for marker in CHALLENGE_MARKERS):
            return True
        # Un 403 normal del servidor detrás de Cloudflare (p. ej. Apache) no es un reto.
        return False

    def _request(self, method: str, url: str, **kwargs: Any) -> Response:
        if self.session is None:
            raise RuntimeError("El proveedor no está inicializado")
        kwargs.setdefault("timeout", self.timeout)
        try:
            response = self.session.request(method, url, **kwargs)
        except RequestException as exc:
            raise ProviderError(f"No se pudo conectar con Subdivx: {exc}") from exc
        if response.status_code in (403, 429, 503) and self._looks_challenged(response):
            raise ProviderError(_CHALLENGE_MSG.format(code=response.status_code))
        return response

    def _get_json(self, url: str, **kwargs: Any) -> Any:
        response = self._request("GET", url, **kwargs)
        if response.status_code != 200:
            return None
        try:
            return response.json()
        except ValueError:
            return None

    # -- búsqueda --------------------------------------------------------

    @staticmethod
    def build_query(video: Video) -> str:
        """Construye el texto de búsqueda a partir del vídeo."""
        if isinstance(video, Episode):
            if not video.series:
                return ""
            season = video.season if video.season is not None else 1
            episode = video.episode if video.episode is not None else 1
            return f"{video.series} S{int(season):02d}E{int(episode):02d}"
        if isinstance(video, Movie):
            if not video.title:
                return ""
            if video.year:
                return f"{video.title} ({video.year})"
            return video.title
        return ""

    def _query_ajax(self, keyword: str, language: Language) -> list[SubdivxSubtitle] | None:
        """API interna actual. Devuelve ``None`` si no está disponible."""
        home = self._request("GET", self.server_url)
        if home.status_code != 200:
            return None
        page = _decode_html(home)
        version_match = re.search(
            r"(?:index-min\.js|sdx-min\.css)\?v=([0-9.]+)", page, re.IGNORECASE
        )
        if not version_match:
            return None
        web_version = version_match.group(1).replace(".", "")

        token_data = self._get_json(self.token_url)
        token = token_data.get("token") if isinstance(token_data, dict) else None
        if not token:
            return None

        payload = {
            "tabla": "resultados",
            "filtros": "",
            f"buscar{web_version}": keyword,
            "token": token,
        }
        try:
            response = self._request(
                "POST",
                self.ajax_url,
                data=payload,
                headers={
                    "X-Requested-With": "XMLHttpRequest",
                    "Referer": self.server_url,
                    "Origin": self.server_url.rstrip("/"),
                },
            )
        except ProviderError:
            raise
        if response.status_code != 200:
            return None
        try:
            data = response.json()
        except ValueError:
            return None
        if not isinstance(data, dict):
            return None
        rows = data.get("aaData")
        if not isinstance(rows, list):
            return None

        subtitles: list[SubdivxSubtitle] = []
        for row in rows[: self.max_results]:
            if not isinstance(row, dict):
                continue
            sub_id = str(row.get("id") or "").strip()
            if not sub_id:
                continue
            title = _strip_html(str(row.get("titulo") or ""))
            description = _strip_html(str(row.get("descripcion") or "")) or title
            subtitles.append(
                SubdivxSubtitle(
                    language,
                    sub_id,
                    page_id=sub_id,
                    description=description,
                    title=title,
                    uploader=str(row.get("nick") or ""),
                    downloads=_to_int(row.get("descargas")),
                    page_link=f"{self.server_url}{sub_id}",
                )
            )
        return subtitles

    def _query_legacy(self, keyword: str, language: Language) -> list[SubdivxSubtitle]:
        response = self._request(
            "GET",
            self.search_url,
            params={
                "buscar2": keyword,
                "accion": "5",
                "masdesc": "",
                "oxdown": "1",
            },
        )
        if response.status_code != 200:
            raise ProviderError(
                f"Subdivx respondió HTTP {response.status_code} en la búsqueda"
            )
        page = _decode_html(response)
        items = parse_search_results(page, self.server_url)
        subtitles: list[SubdivxSubtitle] = []
        for item in items[: self.max_results]:
            subtitles.append(
                SubdivxSubtitle(
                    language,
                    item["id"],
                    page_id=item["page_id"],
                    description=item["description"],
                    title=item["title"],
                    uploader=item["uploader"],
                    downloads=item["downloads"],
                    calification=item.get("calification"),
                    page_link=item["page_link"],
                )
            )
        return subtitles

    def query(self, keyword: str, language: Language | None = None) -> list[SubdivxSubtitle]:
        """Busca subtítulos en Subdivx."""
        language = language or Language("spa")
        try:
            ajax_results = self._query_ajax(keyword, language)
        except ProviderError:
            raise
        except Exception:  # noqa: BLE001
            logger.debug("La API interna de Subdivx falló; se usa la búsqueda HTML", exc_info=True)
            ajax_results = None
        if ajax_results is not None:
            return ajax_results
        return self._query_legacy(keyword, language)

    def list_subtitles(
        self, video: Video, languages: set[Language]
    ) -> list[SubdivxSubtitle]:
        supported = self.check_languages(languages)
        if not supported:
            return []
        language = next(iter(supported))
        keyword = self.build_query(video)
        if not keyword:
            return []
        logger.info("Buscando en Subdivx: %r", keyword)
        results = self.query(keyword, language)
        for subtitle in results:
            subtitle.language = language
        return results

    # -- descarga --------------------------------------------------------

    def _find_download_link(self, page: str) -> str | None:
        # enlace clásico bajar.php?id=...&u=...
        match = re.search(
            r"""bajar\.php\?id=([^&"'\s]+)&(?:amp;)?u=([^"'&\s]+)""",
            page,
            re.IGNORECASE,
        )
        if match:
            return f"bajar.php?id={match.group(1)}&u={match.group(2)}"

        # enlaces directos a servidores/subidas
        match = re.search(
            r"""href\s*=\s*["']([^"']*sub\d+/[^"']+)["']""", page, re.IGNORECASE
        )
        if match:
            return html_lib.unescape(match.group(1))

        match = re.search(
            r"""href\s*=\s*["']([^"']+\.(?:zip|rar|srt|ssa|sub))["']""",
            page,
            re.IGNORECASE,
        )
        if match:
            return html_lib.unescape(match.group(1))
        return None

    @staticmethod
    def _extract_subtitle_bytes(content: bytes) -> bytes | None:
        """Extrae el subtítulo de un .zip o devuelve el propio contenido si ya es texto."""
        if not content:
            return None
        if content[:4] == b"PK\x03\x04":
            try:
                with ZipFile(io.BytesIO(content)) as archive:
                    def is_junk(name: str) -> bool:
                        base = name.rsplit("/", 1)[-1]
                        return (
                            name.endswith("/")
                            or "__MACOSX" in name
                            or base.startswith("._")
                            or base.startswith(".")
                        )

                    names = [
                        name
                        for name in archive.namelist()
                        if not is_junk(name) and name.lower().endswith(SUBTITLE_EXTENSIONS)
                    ]
                    if not names:
                        names = [
                            name for name in archive.namelist() if not is_junk(name)
                        ]
                    if not names:
                        return None
                    names.sort(key=lambda n: (not n.lower().endswith(".srt"), len(n)))
                    return archive.read(names[0])
            except BadZipFile:
                return None
        if content[:4] == b"Rar!":
            return _extract_rar_subtitle(content)
        head = content[:8000].lower()
        if b"<html" in head or b"<!doctype" in head:
            return None
        if b"-->" in content[:20000] or content[:200].lstrip().isdigit():
            return content
        if len(content) > 40:
            try:
                content[:2000].decode("utf-8")
            except UnicodeDecodeError:
                return None
            return content
        return None

    def download_subtitle(self, subtitle: SubdivxSubtitle) -> None:
        if self.session is None:
            raise RuntimeError("El proveedor no está inicializado")

        content: bytes | None = None
        attempts: list[str] = []
        last_problem = ""

        def try_extract(raw: bytes) -> bytes | None:
            nonlocal last_problem
            if not raw:
                return None
            extracted = self._extract_subtitle_bytes(raw)
            if extracted is None:
                head = raw.lstrip()[:200].lower()
                if head.startswith((b"<!doctype", b"<html")):
                    last_problem = "el servidor devolvió una página HTML en lugar del subtítulo"
                else:
                    last_problem = "el contenido descargado no parece un subtítulo"
            return extracted

        # 1) API actual de descarga directa (Subdivx 4.x):
        #    GET /descargar.php?f=1&id=<id>  ->  archivo .rar/.zip/.srt (attachment)
        sub_id = str(subtitle.subtitle_id or "").strip()
        if sub_id:
            download_url = f"{self.server_url}descargar.php"
            attempts.append(f"{download_url}?f=1&id={sub_id}")
            response = self._request(
                "GET",
                download_url,
                params={"f": "1", "id": sub_id},
                headers={"Referer": subtitle.page_link or f"{self.server_url}{sub_id}"},
            )
            if response.status_code == 200 and response.content:
                content = try_extract(response.content)
            else:
                last_problem = f"HTTP {response.status_code} al descargar"

        # 2) Respaldo para el sitio antiguo: página de detalle -> bajar.php / enlace directo
        if content is None:
            page_ids = [
                pid for pid in dict.fromkeys([subtitle.page_id, subtitle.subtitle_id]) if pid
            ]
            page_urls = []
            if subtitle.page_link:
                page_urls.append(subtitle.page_link)
            for page_id in page_ids:
                if page_id.lower().endswith(".html"):
                    page_urls.append(urljoin(self.server_url, page_id))
                else:
                    page_urls.append(f"{self.server_url}{page_id}.html")

            for page_url in dict.fromkeys(page_urls):
                if content is not None:
                    break
                attempts.append(page_url)
                page_response = self._request("GET", page_url)
                if page_response.status_code != 200 or not page_response.content:
                    continue
                page = _decode_html(page_response)
                link = self._find_download_link(page)
                if not link:
                    continue
                legacy_url = urljoin(self.server_url, link)
                attempts.append(legacy_url)
                legacy_response = self._request("GET", legacy_url)
                if legacy_response.status_code == 200 and legacy_response.content:
                    content = try_extract(legacy_response.content)
                    if content is not None:
                        break

        if content is None:
            detail = f" ({last_problem})" if last_problem else ""
            raise ProviderError(
                "No se pudo descargar el subtítulo de Subdivx"
                f"{detail} (se intentaron {len(attempts)} URL)."
            )
        subtitle.set_content(content)


# Permitir uso directo desde la CLI de subliminal si se registra a mano
__all__ = ["SubdivxProvider", "SubdivxSubtitle", "parse_search_results"]
