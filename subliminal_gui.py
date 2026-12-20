#!/usr/bin/env python3
"""Subliminal GUI: descarga subtítulos para tus vídeos desde el escritorio.

Una interfaz GTK3 sencilla sobre `subliminal <https://github.com/Diaoul/subliminal>`_,
pensada para Linux Mint / Cinnamon / Nemo, pero funcional en cualquier escritorio GTK.

Uso:
    subliminal-gui [opciones] [VÍDEO | CARPETA ...]

Opciones:
    --lang CÓDIGO    Idioma (IETF, repetible). Ej.: --lang es --lang en
    --download       Empieza a descargar automáticamente al abrir.
    --search         Solo busca subtítulos, no descarga.
    --force          Sobrescribe subtítulos existentes.
    --version        Muestra la versión.
"""

from __future__ import annotations

import argparse
import configparser
import html as html_lib
import json
import logging
import os
import platform
import queue
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import warnings
from dataclasses import dataclass, field, asdict
from datetime import timedelta
from pathlib import Path
from typing import Any

APP_ID = "io.github.diaoul.SubliminalGui"
APP_NAME = "Subliminal GUI"
APP_VERSION = "1.2.0"
SUBDIVX_PROVIDER = "subdivx"
SUBDIVX_CHECK_LABEL = "Incluir Subdivx (subtítulos en español · subdivx.com)"

XDG_CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
XDG_CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
CONFIG_DIR = XDG_CONFIG / "subliminal-gui"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
CACHE_FILE = XDG_CACHE / "subliminal-gui" / "cache.dbm"

VIDEO_EXTS = {
    ".3g2", ".3gp", ".avi", ".divx", ".flv", ".m2ts", ".m4v", ".mkv", ".mov",
    ".mp4", ".mpeg", ".mpg", ".mts", ".ogm", ".ogv", ".rm", ".rmvb", ".ts",
    ".vob", ".webm", ".wmv",
}

#: (etiqueta visible, código IETF)
COMMON_LANGUAGES: list[tuple[str, str]] = [
    ("Español", "es"),
    ("Español ES", "es-ES"),
    ("Latinoamérica", "es-419"),
    ("Inglés", "en"),
    ("Portugués BR", "pt-BR"),
    ("Portugués PT", "pt-PT"),
    ("Francés", "fr"),
    ("Alemán", "de"),
    ("Italiano", "it"),
    ("Catalán", "ca"),
    ("Gallego", "gl"),
    ("Euskera", "eu"),
    ("Ruso", "ru"),
    ("Japonés", "ja"),
    ("Chino", "zh"),
    ("Coreano", "ko"),
    ("Árabe", "ar"),
    ("Turco", "tr"),
    ("Polaco", "pl"),
    ("Holandés", "nl"),
    ("Sueco", "sv"),
    ("Hindi", "hi"),
]

# Descripción larga para tooltips (los códigos son la clave)
LANGUAGE_DESCRIPTIONS = {
    "es": "Español (es)",
    "es-ES": "Español de España (es-ES)",
    "es-419": "Español latinoamericano (es-419)",
    "en": "Inglés (en)",
    "pt-BR": "Portugués de Brasil (pt-BR)",
    "pt-PT": "Portugués de Portugal (pt-PT)",
    "fr": "Francés (fr)",
    "de": "Alemán (de)",
    "it": "Italiano (it)",
    "ca": "Catalán (ca)",
    "gl": "Gallego (gl)",
    "eu": "Euskera (eu)",
    "ru": "Ruso (ru)",
    "ja": "Japonés (ja)",
    "zh": "Chino (zh)",
    "ko": "Coreano (ko)",
    "ar": "Árabe (ar)",
    "tr": "Turco (tr)",
    "pl": "Polaco (pl)",
    "nl": "Neerlandés (nl)",
    "sv": "Sueco (sv)",
    "hi": "Hindi (hi)",
}

# Alias cómodos en español y códigos problemáticos.
LANGUAGE_ALIASES = {
    "espanol": "es", "español": "es", "castellano": "es", "latino": "es",
    "latinoamerica": "es", "latinoamérica": "es", "es-419": "es", "es_419": "es",
    "ingles": "en", "inglés": "en", "portugues": "pt", "português": "pt",
    "brasil": "pt-BR", "frances": "fr", "francés": "fr", "aleman": "de",
    "alemán": "de", "italiano": "it", "catalan": "ca", "catalán": "ca",
    "gallego": "gl", "euskera": "eu", "ruso": "ru", "japones": "ja",
    "japonés": "ja", "chino": "zh", "coreano": "ko", "arabe": "ar",
    "árabe": "ar", "turco": "tr", "polaco": "pl", "holandes": "nl",
    "neerlandes": "nl", "sueco": "sv", "hindi": "hi",
}

CATEGORY_CHOICES: list[tuple[str, str]] = [
    ("Cualquiera", ""),
    ("Preferir para sordos (HI)", "hi,n,fo"),
    ("Preferir sin HI", "n,fo,hi"),
    ("Solo para sordos (HI)", "hi"),
    ("Solo estándar (sin HI ni solo extranjeros)", "n,fo"),
]

FORMAT_CHOICES: list[tuple[str, str | None]] = [
    ("Original del proveedor", None),
    ("SubRip (.srt)", "srt"),
    ("Advanced SubStation (.ass)", "ass"),
    ("WebVTT (.vtt)", "vtt"),
]


# ---------------------------------------------------------------------------
# Configuración persistente
# ---------------------------------------------------------------------------


@dataclass
class Settings:
    languages: list[str] = field(default_factory=lambda: ["es"])
    categories: str = ""
    min_score: int = 0
    skip_wrong_fps: bool = True
    single: bool = False
    force: bool = False
    providers: str = ""
    use_subdivx: bool = True
    workers: int = 8
    output_dir: str = ""
    save_next_to_video: bool = True
    subtitle_format: str = ""
    encoding: str = ""
    window_width: int = 1000
    window_height: int = 800

    @classmethod
    def load(cls) -> Settings:
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return cls()
        if not isinstance(raw, dict):
            return cls()

        # Se ignoran claves desconocidas y valores con tipo inválido (se usa el
        # valor por defecto de ese campo) para no romper la app con un archivo
        # de configuración editado a mano o de una versión futura.
        defaults = cls()
        values: dict[str, Any] = {}
        for name in cls.__dataclass_fields__:  # type: ignore[attr-defined]
            if name not in raw:
                continue
            value = raw[name]
            default = getattr(defaults, name)
            if isinstance(default, bool):
                if isinstance(value, bool):
                    values[name] = value
            elif isinstance(default, int):
                if isinstance(value, int) and not isinstance(value, bool):
                    values[name] = value
            elif isinstance(default, str):
                if isinstance(value, str):
                    values[name] = value
            elif isinstance(default, list):
                if isinstance(value, list) and all(isinstance(item, str) for item in value):
                    values[name] = list(value)
            else:
                values[name] = value
        return cls(**values)

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(SETTINGS_FILE)


# ---------------------------------------------------------------------------
# Motor: búsqueda y descarga con subliminal
# ---------------------------------------------------------------------------


def ensure_bundled_providers() -> bool:
    """Registra el proveedor Subdivx incluido en ``provider/`` si no está instalado.

    El instalador deja el paquete ``subliminal-subdivx`` instalado en el venv (con su
    entry point), pero al ejecutar la app directamente desde el código fuente también
    se puede cargar el proveedor incluido. Devuelve ``True`` si ``subdivx`` está
    disponible en subliminal.
    """
    try:
        from subliminal.extensions import get_default_providers, provider_manager
    except Exception:  # noqa: BLE001
        return False

    try:
        if SUBDIVX_PROVIDER in get_default_providers():
            return True
    except Exception:  # noqa: BLE001
        return False

    bundled = Path(__file__).resolve().parent / "provider"
    if bundled.is_dir() and str(bundled) not in sys.path:
        sys.path.insert(0, str(bundled))
    try:
        provider_manager.register(
            f"{SUBDIVX_PROVIDER} = subliminal_subdivx.provider:SubdivxProvider"
        )
    except Exception:  # noqa: BLE001
        pass
    try:
        return SUBDIVX_PROVIDER in get_default_providers()
    except Exception:  # noqa: BLE001
        return False


#: Proveedores de subliminal que la app no ofrece por defecto: requieren cuenta y
#: sin credenciales tardan mucho y devuelven resultados poco fiables.
PROVIDERS_EXCLUDED_BY_DEFAULT = {"opensubtitlescom"}


def available_providers(use_subdivx: bool = True) -> list[str]:
    """Lista de proveedores habilitados por defecto, con o sin Subdivx."""
    ensure_bundled_providers()
    try:
        from subliminal.extensions import get_default_providers

        providers = [
            p for p in get_default_providers() if p not in PROVIDERS_EXCLUDED_BY_DEFAULT
        ]
    except Exception:  # noqa: BLE001
        return []
    if not use_subdivx:
        providers = [p for p in providers if p != SUBDIVX_PROVIDER]
    return providers


def resolve_providers(providers_raw: str, use_subdivx: bool = True) -> list[str] | None:
    """Convierte el texto de proveedores y la casilla de Subdivx en la lista final.

    * Texto vacío + Subdivx marcado -> ``None`` (todos los disponibles, incluido Subdivx).
    * Texto vacío + Subdivx desmarcado -> todos los disponibles menos Subdivx.
    * Texto con nombres -> esa lista, añadiendo o quitando ``subdivx`` según la casilla.
    """
    raw = (providers_raw or "").strip()
    if raw:
        providers = [p.strip() for p in re.split(r"[,\s]+", raw) if p.strip()]
    else:
        if use_subdivx:
            return None
        return available_providers(use_subdivx=False)

    if use_subdivx:
        if SUBDIVX_PROVIDER not in providers:
            providers.append(SUBDIVX_PROVIDER)
        return providers
    providers = [p for p in providers if p != SUBDIVX_PROVIDER]
    if not providers:
        # Solo se había escrito "subdivx" y se desmarcó: usar todos menos Subdivx.
        return available_providers(use_subdivx=False)
    return providers


def subdivx_cookie_path() -> Path:
    return CONFIG_DIR / "subdivx_cookie.txt"


def subdivx_user_agent_path() -> Path:
    return CONFIG_DIR / "subdivx_user_agent.txt"


def _read_text_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _write_text_file(path: Path, value: str) -> None:
    value = value.strip()
    if not value:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value + "\n", encoding="utf-8")


def parse_subdivx_request(text: str) -> tuple[str, str]:
    """Extrae ``(cookie, user_agent)`` de lo pegado por el usuario.

    Acepta el valor directo de la cookie, una cabecera ``Cookie: ...``, un bloque de
    cabeceras de petición o el comando completo de «Copiar como cURL» (Firefox/Chrome).
    """
    raw = (text or "").strip()
    if not raw:
        return "", ""

    def clean(value: str) -> str:
        return " ".join(value.replace("\\\n", " ").split())

    cookie = ""
    user_agent = ""

    # 1) Argumentos de cURL: -H/--header 'Nombre: valor', -b/--cookie y -A/--user-agent.
    for match in re.finditer(r"""(?:-H|--header)\s+(['"])(.*?)\1""", raw, re.DOTALL):
        header = match.group(2).replace("\\\n", " ")
        if ":" not in header:
            continue
        name, value = header.split(":", 1)
        name_lower = name.strip().lower()
        if name_lower == "cookie" and not cookie:
            cookie = clean(value)
        elif name_lower == "user-agent" and not user_agent:
            user_agent = clean(value)
    if not cookie:
        match = re.search(r"""(?:-b|--cookie)\s+(['"])(.*?)\1""", raw, re.DOTALL)
        if match:
            cookie = clean(match.group(2))
    if not user_agent:
        match = re.search(r"""(?:-A|--user-agent)\s+(['"])(.*?)\1""", raw, re.DOTALL)
        if match:
            user_agent = clean(match.group(2))

    # 2) Líneas de cabecera: «Cookie: ...» y «User-Agent: ...» (con posibles continuaciones).
    lines = raw.replace("\\\n", "\n").splitlines()
    cookie_parts: list[str] = []
    collecting = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            collecting = False
            continue
        lower = stripped.lower()
        if lower.startswith("cookie:"):
            cookie_parts = [stripped.split(":", 1)[1].strip()]
            collecting = True
        elif collecting and line[:1] in (" ", "\t"):
            cookie_parts.append(stripped)
        else:
            collecting = False
        if lower.startswith("user-agent:") and not user_agent:
            user_agent = clean(stripped.split(":", 1)[1])
    if cookie_parts and not cookie:
        cookie = clean(" ".join(cookie_parts))

    # 3) Valor directo de la cookie: «cf_clearance=...; sdx=...».
    if not cookie:
        candidate = clean(raw)
        if "=" in candidate and "\n" not in raw and not candidate.lower().startswith(("curl ", "http")):
            cookie = candidate

    if cookie.lower().startswith("cookie:"):
        cookie = cookie.split(":", 1)[1].strip()
    return cookie, user_agent


def _firefox_profile_dirs() -> list[Path]:
    """Devuelve los perfiles de Firefox (debian, snap y flatpak), priorizando default-release."""
    home = Path.home()
    bases = [
        home / ".mozilla" / "firefox",
        home / "snap" / "firefox" / "common" / ".mozilla" / "firefox",
        home / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox",
    ]
    profiles: list[Path] = []
    seen: set[str] = set()

    def add(path: Path) -> None:
        try:
            resolved = path.expanduser().resolve()
        except OSError:
            return
        key = str(resolved)
        if key not in seen and (resolved / "cookies.sqlite").is_file():
            seen.add(key)
            profiles.append(resolved)

    for base in bases:
        if not base.is_dir():
            continue
        candidates: list[Path] = []
        ini = base / "profiles.ini"
        if ini.is_file():
            parser = configparser.ConfigParser(interpolation=None)
            try:
                parser.read(ini, encoding="utf-8")
            except Exception:  # noqa: BLE001
                parser = configparser.ConfigParser(interpolation=None)
            for section in parser.sections():
                if not section.startswith("Profile"):
                    continue
                raw_path = parser.get(section, "Path", fallback="").strip()
                if not raw_path:
                    continue
                is_relative = parser.get(section, "IsRelative", fallback="1").strip() != "0"
                profile_path = (base / raw_path) if is_relative else Path(raw_path)
                name = parser.get(section, "Name", fallback="")
                if "default-release" in name or section == "Profile0":
                    candidates.insert(0, profile_path)
                else:
                    candidates.append(profile_path)
            for section in parser.sections():
                if section.startswith("Install"):
                    default_path = parser.get(section, "Default", fallback="").strip()
                    if default_path:
                        candidates.insert(0, base / default_path)
        # Respaldo: cualquier carpeta que contenga cookies.sqlite
        candidates.extend(sorted(p for p in base.iterdir() if p.is_dir() and (p / "cookies.sqlite").is_file()))
        for candidate in candidates:
            add(candidate)
    return profiles


def read_firefox_subdivx_cookies(domain: str = "subdivx.com") -> tuple[str, str]:
    """Lee solo las cookies de ``domain`` desde el perfil de Firefox.

    Devuelve ``(cabecera_cookie, ruta_del_perfil)`` o ``("", "")`` si no hay
    cookies válidas. Copia la base de datos a un directorio temporal para no
    interferir con Firefox abierto (WAL) y no lee cookies de otros dominios.
    """
    for profile in _firefox_profile_dirs():
        tmpdir = tempfile.mkdtemp(prefix="subliminal-ff-")
        rows: list[tuple] = []
        try:
            for source in profile.glob("cookies.sqlite*"):
                try:
                    shutil.copy2(source, tmpdir)
                except OSError:
                    pass
            database = os.path.join(tmpdir, "cookies.sqlite")
            if not os.path.isfile(database):
                continue
            connection = sqlite3.connect(database)
            try:
                rows = connection.execute(
                    "SELECT host, name, value, expiry FROM moz_cookies WHERE host LIKE ?",
                    (f"%{domain}",),
                ).fetchall()
            finally:
                connection.close()
        except (sqlite3.Error, OSError):
            rows = []
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

        now = time.time()
        cookies: dict[str, str] = {}
        for host, name, value, expiry in rows:
            clean_host = str(host or "").lower().lstrip(".")
            if clean_host != domain and not clean_host.endswith("." + domain):
                continue
            if not name or value is None:
                continue
            try:
                expires = float(expiry or 0)
            except (TypeError, ValueError):
                expires = 0.0
            if expires > 10**11:  # algunos perfiles guardan milisegundos
                expires /= 1000.0
            if expires and expires < now:
                continue
            cookies[str(name)] = str(value)
        if cookies:
            names = sorted(cookies, key=lambda item: (item != "cf_clearance", item))
            header = "; ".join(f"{name}={cookies[name]}" for name in names)
            return header, str(profile)
    return "", ""


def detect_firefox_user_agent() -> str:
    """Construye el User-Agent de Firefox instalado (para que coincida con la cookie)."""
    for command in (["firefox", "--version"], ["firefox-esr", "--version"]):
        try:
            output = subprocess.run(command, capture_output=True, text=True, timeout=4).stdout
        except Exception:  # noqa: BLE001
            continue
        match = re.search(r"(\d+)", output or "")
        if match:
            major = match.group(1)
            machine = platform.machine() or "x86_64"
            if machine in ("AMD64", "amd64"):
                machine = "x86_64"
            return (
                f"Mozilla/5.0 (X11; Linux {machine}; rv:{major}.0) "
                f"Gecko/20100101 Firefox/{major}.0"
            )
    return ""


def import_subdivx_from_firefox() -> tuple[str, str, str]:
    """Importa cookie y User-Agent de subdivx.com desde Firefox.

    Devuelve ``(cookie, user_agent, perfil)``; ``cookie`` es cadena vacía si no
    se encontraron cookies de Subdivx en ningún perfil.
    """
    cookie, profile = read_firefox_subdivx_cookies()
    if not cookie:
        return "", "", ""
    return cookie, detect_firefox_user_agent(), profile


def save_subdivx_config(cookie: str, user_agent: str = "") -> None:
    """Guarda cookie/User-Agent de Subdivx y los aplica al proceso actual."""
    cookie = (cookie or "").strip()
    user_agent = (user_agent or "").strip()
    _write_text_file(subdivx_cookie_path(), cookie)
    _write_text_file(subdivx_user_agent_path(), user_agent)
    if cookie:
        os.environ["SUBDIVX_COOKIE"] = cookie
    else:
        os.environ.pop("SUBDIVX_COOKIE", None)
    if user_agent:
        os.environ["SUBDIVX_USER_AGENT"] = user_agent
    else:
        os.environ.pop("SUBDIVX_USER_AGENT", None)


def test_subdivx_connection(cookie: str = "", user_agent: str = "", timeout: int = 15) -> int:
    """Comprueba la conexión con Subdivx usando la cookie indicada.

    Devuelve el número de resultados de una búsqueda de prueba; lanza una
    excepción (normalmente ``ProviderError``) si la conexión falla.
    """
    ensure_bundled_providers()
    from babelfish import Language
    from subliminal.video import Movie
    from subliminal_subdivx import SubdivxProvider

    provider = SubdivxProvider(
        timeout=timeout,
        cookie=(cookie or "").strip() or None,
        user_agent=(user_agent or "").strip() or None,
    )
    provider.initialize()
    try:
        subtitles = provider.list_subtitles(
            Movie("Inception.2010.1080p.mp4", "Inception", year=2010), {Language("spa")}
        )
    finally:
        provider.terminate()
    return len(subtitles)


def refresh_subdivx_cookie_if_needed() -> str:
    """Comprueba la cookie guardada de Subdivx y la renueva desde Firefox si caducó.

    Si la cookie guardada es rechazada por Cloudflare, intenta importar una nueva
    del perfil de Firefox activo, la prueba y la guarda. Devuelve un mensaje para
    el registro si se renovó, o cadena vacía si no hizo falta o no había forma.
    """
    ensure_bundled_providers()
    from subliminal_subdivx import SubdivxProvider

    saved_cookie = _read_text_file(subdivx_cookie_path())
    saved_ua = _read_text_file(subdivx_user_agent_path())
    current_cookie = saved_cookie or os.environ.get("SUBDIVX_COOKIE", "")
    current_ua = saved_ua or os.environ.get("SUBDIVX_USER_AGENT", "")

    def works(cookie: str, user_agent: str) -> bool:
        provider = SubdivxProvider(
            timeout=10,
            cookie=cookie or None,
            user_agent=user_agent or None,
        )
        provider.initialize()
        try:
            provider._request("GET", provider.server_url)
            return True
        except Exception:  # noqa: BLE001
            return False
        finally:
            provider.terminate()

    if current_cookie and works(current_cookie, current_ua):
        # Si había una cookie válida en el archivo pero el entorno tenía otra
        # antigua, sincronizamos el entorno con la del archivo.
        if saved_cookie and os.environ.get("SUBDIVX_COOKIE") not in (None, saved_cookie):
            os.environ["SUBDIVX_COOKIE"] = saved_cookie
            if saved_ua:
                os.environ["SUBDIVX_USER_AGENT"] = saved_ua
        return ""

    try:
        ff_cookie, ff_ua, profile = import_subdivx_from_firefox()
    except Exception:  # noqa: BLE001
        ff_cookie, ff_ua, profile = "", "", ""
    if ff_cookie and works(ff_cookie, ff_ua):
        save_subdivx_config(ff_cookie, ff_ua)
        return (
            "Cookie de Subdivx renovada automáticamente desde Firefox "
            f"({Path(profile).name})."
        )
    return ""


@dataclass
class Options:
    paths: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=lambda: ["es"])
    categories: str = ""
    min_score: int = 0
    skip_wrong_fps: bool = True
    single: bool = False
    force: bool = False
    providers: list[str] | None = None
    workers: int = 8
    output_dir: str | None = None
    subtitle_format: str | None = None
    encoding: str | None = None
    search_only: bool = False


class SubliminalEngine:
    """Ejecuta una petición completa (buscar o descargar) en un hilo."""

    def __init__(self, options: Options, emit, stop_event: threading.Event):
        self.options = options
        self.emit = emit
        self.stop = stop_event

    # -- utilidades ---------------------------------------------------------

    def log(self, level: str, text: str) -> None:
        self.emit("log", level, text)

    def progress(self, fraction: float | None, text: str = "") -> None:
        self.emit("progress", fraction, text)

    def configure_cache(self) -> None:
        from subliminal import region

        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        region.configure(
            "dogpile.cache.dbm",
            arguments={"filename": str(CACHE_FILE)},
            replace_existing_backend=True,
        )

    def collect(self) -> list[str]:
        files: list[str] = []
        seen: set[str] = set()
        for raw in self.options.paths:
            path = os.path.abspath(os.path.expanduser(raw))
            if os.path.isdir(path):
                for root, dirs, names in os.walk(path):
                    dirs[:] = [d for d in sorted(dirs) if not d.startswith(".")]
                    for name in sorted(names):
                        if name.startswith("."):
                            continue
                        if os.path.splitext(name)[1].lower() in VIDEO_EXTS:
                            full = os.path.join(root, name)
                            if full not in seen:
                                seen.add(full)
                                files.append(full)
            elif os.path.isfile(path):
                if path not in seen:
                    seen.add(path)
                    files.append(path)
            else:
                self.log("warn", f"No existe: {path}")
        return files

    # -- API ----------------------------------------------------------------

    def run(self) -> None:
        try:
            self._run()
        except InterruptedError:
            self.log("warn", "Operación detenida por el usuario.")
            self.emit("done", {"cancelled": True, "saved": 0, "videos": 0, "errors": 0})
        except Exception as exc:  # noqa: BLE001
            self.log("error", f"Error inesperado: {exc}")
            for line in traceback.format_exc().splitlines():
                self.log("debug", line)
            self.emit("done", {"failed": True, "saved": 0, "videos": 0, "errors": 1})

    def _run(self) -> None:
        from babelfish import Language
        from subliminal import (
            AsyncProviderPool,
            check_video,
            get_scores,
            refine,
            save_subtitles,
            scan_video,
        )
        from subliminal.core import search_external_subtitles
        opts = self.options
        self.configure_cache()
        ensure_bundled_providers()

        languages = parse_languages(opts.languages)
        if not languages:
            self.log("error", "Selecciona al menos un idioma.")
            self.emit("done", {"failed": True, "saved": 0, "videos": 0, "errors": 1})
            return

        providers = opts.providers or available_providers()
        if not providers:
            self.log("error", "No hay proveedores de subtítulos disponibles.")
            self.emit("done", {"failed": True, "saved": 0, "videos": 0, "errors": 1})
            return

        if SUBDIVX_PROVIDER in providers:
            try:
                renewed = refresh_subdivx_cookie_if_needed()
            except Exception:  # noqa: BLE001
                renewed = ""
            if renewed:
                self.log("info", renewed)

        self.log(
            "info",
            f"Idiomas: {', '.join(str(lang) for lang in sorted(languages, key=str))} · "
            f"proveedores: {len(providers)}",
        )

        self.progress(0.02, "Recopilando vídeos…")
        files = self.collect()
        if not files:
            self.log("error", "No se encontró ningún vídeo en las rutas indicadas.")
            self.emit("done", {"failed": True, "saved": 0, "videos": 0, "errors": 1})
            return

        total = len(files)
        self.log("ok", f"{total} vídeo(s) a procesar.")

        saved_count = 0
        errors = 0
        processed = 0

        pool = AsyncProviderPool(max_workers=max(1, min(opts.workers, 32)), providers=providers)
        try:
            for index, path in enumerate(files, start=1):
                if self.stop.is_set():
                    raise InterruptedError
                self.progress(
                    (index - 1) / total,
                    f"[{index}/{total}] {os.path.basename(path)}",
                )
                processed += 1

                try:
                    video = scan_video(path)
                except Exception as exc:  # noqa: BLE001
                    errors += 1
                    self.log("warn", f"No se pudo identificar «{os.path.basename(path)}»: {exc}")
                    continue

                # Subtítulos que ya están junto al vídeo.
                try:
                    video.subtitles.extend(
                        search_external_subtitles(video.name).values()
                    )
                except Exception:
                    pass

                # Buscar siempre consulta todos los idiomas pedidos, aunque el vídeo
                # ya tenga subtítulos: el usuario puede querer otra versión.
                # «Sobrescribir» (force) también evita saltarse el vídeo.
                if not opts.search_only and not opts.force:
                    try:
                        if not check_video(video, languages=languages, undefined=opts.single):
                            present = ", ".join(sorted(str(s) for s in video.subtitle_languages)) or "ninguno"
                            self.log(
                                "dim",
                                f"«{os.path.basename(path)}» omitido: ya tiene subtítulos ({present}).",
                            )
                            continue
                    except Exception:
                        pass

                try:
                    # Los subtítulos incrustados (embebidos) en el vídeo no deben impedir
                    # descargar un .srt externo: solo se omiten los que ya existen junto
                    # al vídeo (comprobado antes con check_video).
                    refine(
                        video,
                        languages=languages,
                        providers=providers,
                        embedded_subtitles=False,
                    )
                except Exception as exc:  # noqa: BLE001
                    self.log("debug", f"Refinado parcial para «{os.path.basename(path)}»: {exc}")

                if opts.search_only:
                    saved_count += self._search_one(pool, video, languages)
                    continue

                # Con «Sobrescribir» se vuelven a buscar todos los idiomas pedidos
                # aunque ya existan subtítulos externos junto al vídeo.
                missing = languages if opts.force else (languages - video.subtitle_languages)
                if not missing:
                    self.log("dim", f"«{os.path.basename(path)}» ya tiene todos los idiomas pedidos.")
                    continue

                saved_count += self._download_one(
                    pool, video, languages, missing, save_subtitles, get_scores
                )

        finally:
            failed = sorted(getattr(pool, "failed_providers", set()) or ())
            try:
                pool.terminate()
            except Exception:  # noqa: BLE001
                pass
            if failed:
                self.log(
                    "dim",
                    "Proveedores que fallaron o no respondieron: " + ", ".join(failed),
                )
            if SUBDIVX_PROVIDER in failed:
                self.log(
                    "warn",
                    "Subdivx (subdivx.com) no respondió: el sitio está protegido por Cloudflare "
                    "y puede pedir una cookie de sesión del navegador. En la app: pestaña "
                    "Opciones → «Configurar cookie…» → «Importar desde Firefox» "
                    "(o menú ☰ → «Configurar Subdivx»). "
                    "También puedes copiar la cabecera Cookie en "
                    "~/.config/subliminal-gui/subdivx_cookie.txt o en la variable SUBDIVX_COOKIE "
                    "(ver README, sección Subdivx).",
                )

        self.progress(1.0, "Terminado")
        self.emit(
            "done",
            {
                "cancelled": False,
                "saved": saved_count,
                "videos": processed,
                "errors": errors,
                "search": opts.search_only,
            },
        )

    def _search_one(self, pool, video, missing) -> int:
        from subliminal.score import compute_score

        name = os.path.basename(video.name)
        try:
            subtitles = pool.list_subtitles(video, missing)
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"Error buscando subtítulos para «{name}»: {exc}")
            return 0

        if not subtitles:
            self.log("dim", f"Sin resultados para «{name}».{self._no_results_hint()}")
            return 0

        scored = []
        for subtitle in subtitles:
            try:
                score = compute_score(subtitle, video)
            except Exception:  # noqa: BLE001
                score = 0
            scored.append((score, subtitle))
        scored.sort(key=lambda item: item[0], reverse=True)

        for score, subtitle in scored:
            self.emit("found", name, subtitle, score, video)
        self.log("ok", f"«{name}»: {len(scored)} resultado(s) encontrados.")
        return len(scored)

    def _no_results_hint(self) -> str:
        """Sugerencia cuando se buscó con un único proveedor y no hubo resultados."""
        providers = self.options.providers
        if providers and len(providers) == 1:
            otro = "opensubtitles" if providers[0] != "opensubtitles" else "subdivx"
            return (
                " Prueba a añadir más proveedores en Opciones → «Elegir proveedores…» "
                f"(p. ej. {otro})."
            )
        return ""

    def _download_one(self, pool, video, languages, missing, save_subtitles, get_scores) -> int:
        from subliminal.score import compute_score

        name = os.path.basename(video.name)
        try:
            candidates = pool.list_subtitles(video, missing)
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"Error buscando subtítulos para «{name}»: {exc}")
            return 0

        if not candidates:
            self.log("dim", f"Sin subtítulos para «{name}».{self._no_results_hint()}")
            return 0

        try:
            scores = get_scores(video)
            min_score = int(scores.get("hash", 0) * self.options.min_score // 100)
        except Exception:
            min_score = 0

        try:
            best = pool.download_best_subtitles(
                candidates,
                video,
                languages,
                min_score=min_score,
                subtitle_categories=self.options.categories,
                skip_wrong_fps=self.options.skip_wrong_fps,
                only_one=self.options.single,
                compute_score=compute_score,
            )
        except Exception as exc:  # noqa: BLE001
            self.log("warn", f"Error descargando subtítulos para «{name}»: {exc}")
            return 0

        if not best:
            self.log("dim", f"«{name}»: ningún subtítulo superó los filtros.")
            return 0

        try:
            saved = save_subtitles(
                video,
                best,
                single=self.options.single,
                directory=self.options.output_dir,
                encoding=self.options.encoding,
                subtitle_format=self.options.subtitle_format,
                language_format="alpha2",
            )
        except Exception as exc:  # noqa: BLE001
            self.log("error", f"No se pudieron guardar los subtítulos de «{name}»: {exc}")
            return 0

        for subtitle in saved:
            try:
                out = subtitle.get_path(
                    video, single=self.options.single, language_format="alpha2"
                )
                if self.options.output_dir:
                    out = os.path.join(self.options.output_dir, os.path.basename(out))
            except Exception:
                out = name
            self.emit("saved", out, str(subtitle.language))
            self.log(
                "ok",
                f"✔ {os.path.basename(out)}  "
                f"({subtitle.provider_name or '?'}, {str(subtitle.language)})",
            )
        return len(saved)


def download_selected(selections, emit, stop_event: threading.Event) -> None:
    """Descarga una lista de resultados elegidos a mano en la pestaña de resultados."""
    from subliminal import AsyncProviderPool, save_subtitles

    engine = SubliminalEngine(Options(), emit, stop_event)
    engine.configure_cache()
    ensure_bundled_providers()

    if any(
        getattr(item.get("subtitle"), "provider_name", "") == SUBDIVX_PROVIDER
        for item in selections
    ):
        try:
            renewed = refresh_subdivx_cookie_if_needed()
        except Exception:  # noqa: BLE001
            renewed = ""
        if renewed:
            emit("log", "info", renewed)

    # se agrupa por vídeo para guardar todos sus subtítulos de una vez
    by_video: dict[int, tuple[Any, list[Any], list[str]]] = {}
    for item in selections:
        key = id(item["video"])
        if key not in by_video:
            by_video[key] = (item["video"], [], [])
        by_video[key][1].append(item["subtitle"])
        by_video[key][2].append(item["options"].subtitle_format or "")

    saved_total = 0
    providers = available_providers()
    pool = AsyncProviderPool(max_workers=6, providers=providers)
    try:
        for video, subtitles, _formats in by_video.values():
            name = os.path.basename(video.name)
            engine.progress(None, f"Descargando {name}…")
            downloaded = []
            for subtitle in subtitles:
                try:
                    ok = pool.download_subtitle(subtitle)
                except Exception as exc:  # noqa: BLE001
                    emit("log", "warn", f"Error descargando de {subtitle.provider_name}: {exc}")
                    ok = False
                if ok:
                    downloaded.append(subtitle)
                else:
                    emit("log", "warn", f"No se pudo descargar el subtítulo {subtitle.language} de «{name}».")
            if not downloaded:
                continue
            opts = next(
                (s["options"] for s in selections if s["video"] is video), Options()
            )
            try:
                saved = save_subtitles(
                    video,
                    downloaded,
                    single=opts.single,
                    directory=opts.output_dir,
                    encoding=opts.encoding,
                    subtitle_format=opts.subtitle_format,
                    language_format="alpha2",
                )
            except Exception as exc:  # noqa: BLE001
                emit("log", "error", f"No se pudieron guardar los subtítulos de «{name}»: {exc}")
                continue
            for subtitle in saved:
                try:
                    out = subtitle.get_path(
                        video, single=opts.single, language_format="alpha2"
                    )
                    if opts.output_dir:
                        out = os.path.join(opts.output_dir, os.path.basename(out))
                except Exception:
                    out = name
                emit("saved", out, str(subtitle.language))
                emit(
                    "log",
                    "ok",
                    f"✔ {os.path.basename(out)}  ({subtitle.provider_name or '?'}, {subtitle.language})",
                )
            saved_total += len(saved)
    finally:
        try:
            pool.terminate()
        except Exception:  # noqa: BLE001
            pass

    emit("done", {"saved": saved_total, "videos": len(by_video), "errors": 0})


def parse_languages(tags) -> set:
    """Convierte códigos/alias a objetos babelfish.Language."""
    from babelfish import Language

    result = set()
    for raw in tags:
        tag = str(raw).strip()
        if not tag:
            continue
        tag = LANGUAGE_ALIASES.get(tag.lower(), tag)
        try:
            result.add(Language.fromietf(tag))
        except Exception:
            raise ValueError(f"Código de idioma no válido: «{tag}»")
    return result


# ---------------------------------------------------------------------------
# Interfaz GTK
# ---------------------------------------------------------------------------

try:
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    # PyGObject del sistema avisa de un alias interno obsoleto de GLib que no
    # usamos; se silencia para no ensuciar la salida de la app ni de pytest.
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message="GLib\\.unix_signal_add_full is deprecated.*",
            category=DeprecationWarning,
        )
        from gi.repository import Gdk, Gio, GLib, Gtk, Pango
except (ImportError, ValueError) as exc:  # pragma: no cover
    sys.stderr.write(
        "Subliminal GUI necesita PyGObject y GTK3.\n"
        "Instálalos con:  sudo apt install python3-gi gir1.2-gtk-3.0\n"
        f"Detalle: {exc}\n"
    )
    raise SystemExit(1)

DEFAULT_PROVIDERS = None

#: Hoja de estilo de la app. Usa los colores nombrados del tema GTK activo
#: (Adwaita, Mint-Y, etc.) para respetar modo claro, oscuro y alto contraste.
APP_CSS = b"""
.app-section {
    border-radius: 10px;
}
.section-label {
    font-weight: 700;
}
.section-icon {
    opacity: 0.65;
}
.lang-toggle {
    padding: 5px 10px;
    min-height: 0;
    border-radius: 6px;
}
.lang-toggle:checked,
.lang-toggle:checked:hover {
    background-image: none;
    background-color: @theme_selected_bg_color;
    border-color: @theme_selected_bg_color;
    color: @theme_selected_fg_color;
    font-weight: 700;
    box-shadow: none;
    text-shadow: none;
}
.lang-toggle:checked:hover {
    background-color: shade(@theme_selected_bg_color, 1.08);
    border-color: shade(@theme_selected_bg_color, 1.08);
}
.empty-state {
    color: alpha(@theme_fg_color, 0.55);
}
.status-label {
    font-weight: 600;
}
"""

EMPTY_FILES_MARKUP = (
    "<span size='large' weight='bold'>Arrastra vídeos o carpetas aquí</span>\n"
    "<small>o usa los botones de abajo</small>"
)
DROP_FILES_MARKUP = "<span size='large' weight='bold'>Suelta para añadir</span>"

#: Colores de las etiquetas del registro para tema claro y oscuro.
LOG_COLORS_LIGHT = {
    "ok": "#1b7f37",
    "warn": "#a05a00",
    "error": "#c01c28",
    "dim": "#6c757d",
    "debug": "#8a8f98",
    "time": "#7a7f87",
}
LOG_COLORS_DARK = {
    "ok": "#57d977",
    "warn": "#f5c211",
    "error": "#ff7b72",
    "dim": "#a0a6ad",
    "debug": "#8b949e",
    "time": "#9aa0a6",
}


PROVIDER_INFO: dict[str, str] = {
    "addic7ed": "series y películas, varios idiomas",
    "gestdown": "subtítulos de series",
    "napiprojekt": "catálogo polaco",
    "opensubtitles": "gran catálogo internacional",
    "podnapisi": "catálogo internacional",
    "subtis": "subtítulos en español",
    "subtitulamos": "series en español",
    "tvsubtitles": "series",
    "bsplayer": "catálogo internacional",
    "subdivx": "subtítulos en español (subdivx.com)",
}

NO_MOVIES_STATUS = "Añade un vídeo o carpeta para empezar"


def subtitle_description(subtitle) -> str:
    """Texto corto y legible para identificar un resultado en la tabla."""
    text = ""
    for attribute in (
        "description",
        "title",
        "release",
        "filename",
        "file_name",
        "release_group",
        "info",
    ):
        value = getattr(subtitle, attribute, None)
        if value:
            text = str(value)
            break
    if not text:
        return ""
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    text = " ".join(text.split())
    if len(text) > 130:
        text = text[:129].rstrip() + "…"
    return text


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            return f"{num:.0f} {unit}" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} TB"


class SubliminalWindow(Gtk.ApplicationWindow):
    def __init__(self, application: Gtk.Application, settings: Settings, args: argparse.Namespace):
        super().__init__(application=application, title=APP_NAME)
        self.settings = settings
        self.args = args
        self.paths: list[str] = []
        self.results: list[dict[str, Any]] = []
        self._queue: queue.Queue = queue.Queue()
        self._worker: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._busy = False
        self._last_dir: str | None = None
        self._lang_buttons: dict[str, Gtk.ToggleButton] = {}

        self.set_default_size(settings.window_width, settings.window_height)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon_name("subliminal-gui")

        self._build_ui()
        self._load_settings_into_ui()
        if args.paths:
            self.add_paths(args.paths)

        self.connect("destroy", self._on_destroy)
        GLib.timeout_add(100, self._drain_queue)

        if args.lang:
            self._set_languages(args.lang)
        if args.download or args.search:
            GLib.timeout_add(400, self._auto_start)

    # -- construcción de la interfaz ---------------------------------------

    def _build_ui(self) -> None:
        self._install_css()

        header = Gtk.HeaderBar()
        header.set_show_close_button(True)
        header.set_title(APP_NAME)
        header.set_subtitle("Subtítulos para tus vídeos")
        self.set_titlebar(header)

        menu_button = Gtk.MenuButton()
        menu_button.set_image(Gtk.Image.new_from_icon_name("open-menu-symbolic", Gtk.IconSize.BUTTON))
        menu_button.set_tooltip_text("Menú principal")
        menu_button.get_accessible().set_name("Menú principal")
        menu = Gtk.Menu()
        item_options = Gtk.MenuItem(label="Opciones avanzadas")
        item_options.connect("activate", lambda *_: self._show_options_tab())
        item_subdivx = Gtk.MenuItem(label="Configurar Subdivx (cookie)…")
        item_subdivx.connect("activate", lambda *_: self._show_subdivx_config())
        item_help = Gtk.MenuItem(label="Cómo se usa")
        item_help.connect("activate", self._show_help)
        item_cache = Gtk.MenuItem(label="Abrir carpeta de configuración")
        item_cache.connect("activate", self._open_config_dir)
        item_about = Gtk.MenuItem(label="Acerca de")
        item_about.connect("activate", self._show_about)
        for widget in (
            item_options,
            item_subdivx,
            Gtk.SeparatorMenuItem(),
            item_help,
            item_cache,
            Gtk.SeparatorMenuItem(),
            item_about,
        ):
            menu.append(widget)
        menu.show_all()
        menu_button.set_popup(menu)
        header.pack_end(menu_button)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        outer.set_margin_top(8)
        outer.set_margin_bottom(8)
        outer.set_margin_start(12)
        outer.set_margin_end(12)
        self.add(outer)

        outer.pack_start(self._build_files_frame(), False, False, 0)
        outer.pack_start(self._build_languages_frame(), False, False, 0)
        outer.pack_start(self._build_notebook(), True, True, 0)
        outer.pack_start(self._build_action_bar(), False, False, 0)

        self._setup_dnd()
        self._setup_accels()

        self.show_all()
        self._update_files_controls()
        self._apply_log_colors()

    def _apply_log_colors(self) -> None:
        """Elige colores legibles para el registro según el fondo del tema (claro/oscuro)."""
        dark = False
        try:
            ok, rgba = self.get_style_context().lookup_color("theme_base_color")
            if ok and rgba is not None:
                luminance = 0.2126 * rgba.red + 0.7152 * rgba.green + 0.0722 * rgba.blue
                dark = luminance < 0.5
        except Exception:  # noqa: BLE001
            pass
        palette = LOG_COLORS_DARK if dark else LOG_COLORS_LIGHT
        self._status_palette = palette
        table = self.log_view.get_buffer().get_tag_table()
        for name, color in palette.items():
            tag = table.lookup(name)
            if tag is not None:
                tag.set_property("foreground", color)

    def _install_css(self) -> None:
        self._css_provider = Gtk.CssProvider()
        self._css_provider.load_from_data(APP_CSS)
        screen = self.get_screen()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, self._css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

    def _setup_accels(self) -> None:
        group = Gtk.AccelGroup()
        self.add_accel_group(group)

        def bind(key, mods, callback) -> None:
            def on_accel(*_args):
                callback()
                return True

            group.connect(key, mods, Gtk.AccelFlags.VISIBLE, on_accel)

        bind(Gdk.KEY_o, Gdk.ModifierType.CONTROL_MASK, self._choose_files)
        bind(
            Gdk.KEY_o,
            Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK,
            self._choose_folder,
        )
        bind(Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK, self._on_download)
        bind(Gdk.KEY_KP_Enter, Gdk.ModifierType.CONTROL_MASK, self._on_download)
        bind(Gdk.KEY_f, Gdk.ModifierType.CONTROL_MASK, self._on_search)
        bind(Gdk.KEY_F1, Gdk.ModifierType(0), self._show_help)
        bind(Gdk.KEY_q, Gdk.ModifierType.CONTROL_MASK, self.close)

    @staticmethod
    def _make_section_frame(title: str, icon_name: str) -> Gtk.Frame:
        frame = Gtk.Frame()
        frame.set_shadow_type(Gtk.ShadowType.NONE)
        frame.get_style_context().add_class("app-section")

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        icon = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU)
        icon.get_style_context().add_class("section-icon")
        label = Gtk.Label(label=title)
        label.get_style_context().add_class("section-label")
        header.pack_start(icon, False, False, 0)
        header.pack_start(label, False, False, 0)
        header.show_all()
        frame.set_label_widget(header)
        return frame

    @staticmethod
    def _make_empty_state(markup: str) -> Gtk.Label:
        """Etiqueta centrada para mostrar cuando una lista o el registro están vacíos."""
        label = Gtk.Label()
        label.set_markup(markup)
        label.set_justify(Gtk.Justification.CENTER)
        label.set_halign(Gtk.Align.CENTER)
        label.set_valign(Gtk.Align.CENTER)
        label.set_margin_start(12)
        label.set_margin_end(12)
        label.get_style_context().add_class("empty-state")
        return label

    @staticmethod
    def _overlay_empty(scroller: Gtk.Widget, empty_label: Gtk.Widget) -> Gtk.Overlay:
        overlay = Gtk.Overlay()
        overlay.add(scroller)
        overlay.add_overlay(empty_label)
        overlay.set_overlay_pass_through(empty_label, True)
        return overlay

    def _build_files_frame(self) -> Gtk.Widget:
        frame = self._make_section_frame("Vídeos", "video-x-generic-symbolic")

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_start(8)
        box.set_margin_end(8)
        box.set_margin_top(4)
        box.set_margin_bottom(8)
        frame.add(box)

        self.files_store = Gtk.ListStore(str, str, str, str)
        self.files_view = Gtk.TreeView(model=self.files_store)
        self.files_view.set_headers_visible(True)
        self.files_view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        self.files_view.get_accessible().set_name("Lista de vídeos y carpetas")

        for index, (title, expand) in enumerate((("Archivo", True), ("Carpeta", True), ("Tamaño", False))):
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
            column = Gtk.TreeViewColumn(title, renderer, text=index)
            column.set_expand(expand)
            column.set_resizable(True)
            self.files_view.append_column(column)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(96)
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        scroller.add(self.files_view)

        self.drop_hint = self._make_empty_state(EMPTY_FILES_MARKUP)
        files_overlay = self._overlay_empty(scroller, self.drop_hint)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.add_files_button = self._button(
            "Añadir vídeos…", "video-x-generic-symbolic", self._choose_files,
            tooltip="Añadir vídeos (Ctrl+O)",
        )
        self.add_folder_button = self._button(
            "Añadir carpeta…", "folder-open-symbolic", self._choose_folder,
            tooltip="Añadir una carpeta con vídeos (Ctrl+Mayús+O)",
        )
        self.remove_files_button = self._button(
            "Quitar", "list-remove-symbolic", self._remove_selected,
            tooltip="Quitar los elementos seleccionados (Supr)",
        )
        self.clear_files_button = self._button(
            "Limpiar", "edit-clear-symbolic", self._clear_paths,
            tooltip="Vaciar la lista de vídeos",
        )
        for widget in (self.add_files_button, self.add_folder_button):
            buttons.pack_start(widget, False, False, 0)
        buttons.pack_end(self.clear_files_button, False, False, 0)
        buttons.pack_end(self.remove_files_button, False, False, 0)

        box.pack_start(files_overlay, True, True, 0)
        box.pack_start(buttons, False, False, 0)

        self.files_view.connect("key-press-event", self._on_files_key)
        self.files_view.get_selection().connect("changed", lambda *_: self._update_files_controls())
        return frame

    def _build_languages_frame(self) -> Gtk.Widget:
        frame = self._make_section_frame(
            "Idiomas de los subtítulos", "preferences-desktop-locale-symbolic"
        )

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_start(8)
        box.set_margin_end(8)
        box.set_margin_top(4)
        box.set_margin_bottom(8)
        frame.add(box)

        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_max_children_per_line(8)
        flow.set_min_children_per_line(4)
        flow.set_column_spacing(4)
        flow.set_row_spacing(4)
        flow.set_homogeneous(False)

        for label, code in COMMON_LANGUAGES:
            button = Gtk.ToggleButton(label=label)
            description = LANGUAGE_DESCRIPTIONS.get(code, code)
            button.set_tooltip_text(description)
            button.get_style_context().add_class("lang-toggle")
            button.get_accessible().set_name(f"Idioma: {label} ({code})")
            self._lang_buttons[code] = button
            flow.add(button)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_min_content_height(116)
        scroller.set_max_content_height(170)
        scroller.add(flow)

        custom_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        custom_label = Gtk.Label(label="Otros idiomas:")
        custom_label.set_xalign(0)
        self.custom_langs = Gtk.Entry()
        self.custom_langs.set_placeholder_text("códigos IETF separados por comas, ej.: pt-BR, da, no")
        self.custom_langs.set_tooltip_text(
            "Añade idiomas que no estén en la lista. Se suman a los botones marcados."
        )
        self.custom_langs.get_accessible().set_name("Otros idiomas (códigos IETF)")
        custom_label.set_mnemonic_widget(self.custom_langs)
        custom_row.pack_start(custom_label, False, False, 0)
        custom_row.pack_start(self.custom_langs, True, True, 0)

        box.pack_start(scroller, False, False, 0)
        box.pack_start(custom_row, False, False, 0)
        return frame

    def _build_options_page(self) -> Gtk.Widget:
        """Pestaña «Opciones»: ajustes avanzados sin recortar el resto de la ventana."""
        def field_label(text: str) -> Gtk.Label:
            label = Gtk.Label(label=text)
            label.set_xalign(0)
            label.set_valign(Gtk.Align.CENTER)
            return label

        grid = Gtk.Grid()
        grid.set_column_spacing(10)
        grid.set_row_spacing(8)
        grid.set_margin_start(12)
        grid.set_margin_end(8)
        grid.set_margin_top(6)
        grid.set_margin_bottom(8)

        # Fila 0: proveedores
        self.providers_entry = Gtk.Entry()
        self.providers_entry.set_placeholder_text("vacío = todos los disponibles")
        self.providers_entry.set_hexpand(True)
        self.providers_entry.set_tooltip_text(
            "Nombres separados por comas: addic7ed, gestdown, napiprojekt, opensubtitles, "
            "podnapisi, subdivx, subtis, subtitulamos, tvsubtitles. "
            "Déjalo vacío para usar todos los disponibles."
        )
        self.providers_entry.get_accessible().set_name("Proveedores")
        self.providers_button = Gtk.Button(label="Elegir proveedores…")
        self.providers_button.set_tooltip_text(
            "Elegir de una lista los proveedores que quieres consultar"
        )
        self.providers_button.get_accessible().set_name("Elegir proveedores de una lista")
        self.providers_button.connect("clicked", lambda *_: self._show_providers_dialog())
        providers_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        providers_row.pack_start(self.providers_entry, True, True, 0)
        providers_row.pack_end(self.providers_button, False, False, 0)
        grid.attach(field_label("Proveedores"), 0, 0, 1, 1)
        grid.attach(providers_row, 1, 0, 3, 1)

        # Fila 1: casilla de Subdivx
        self.subdivx_available = ensure_bundled_providers()
        self.subdivx_check = Gtk.CheckButton(label=SUBDIVX_CHECK_LABEL)
        self.subdivx_check.set_active(True)
        if self.subdivx_available:
            self.subdivx_check.set_tooltip_text(
                "Proveedor Subdivx (subdivx.com), especializado en subtítulos en español. "
                "Se suma a los proveedores escritos arriba; con la lista vacía se usan "
                "todos los disponibles (incluido Subdivx)."
            )
        else:
            self.subdivx_check.set_active(False)
            self.subdivx_check.set_sensitive(False)
            self.subdivx_check.set_tooltip_text(
                "El proveedor Subdivx no está instalado. Ejecuta ./install.sh en la carpeta "
                "del proyecto para instalarlo."
            )
        self.subdivx_config_button = Gtk.Button(label="Configurar cookie…")
        self.subdivx_config_button.set_tooltip_text(
            "Pegar la cookie de sesión de subdivx.com (Cloudflare), probar la conexión "
            "y guardarla para próximas descargas"
        )
        self.subdivx_config_button.get_accessible().set_name("Configurar cookie de Subdivx")
        self.subdivx_config_button.connect("clicked", lambda *_: self._show_subdivx_config())
        if not self.subdivx_available:
            self.subdivx_config_button.set_sensitive(False)
        subdivx_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        subdivx_row.pack_start(self.subdivx_check, True, True, 0)
        subdivx_row.pack_end(self.subdivx_config_button, False, False, 0)
        grid.attach(subdivx_row, 0, 1, 4, 1)

        # Fila 2: puntuación mínima | categoría
        self.min_score_spin = Gtk.SpinButton.new_with_range(0, 100, 5)
        self.min_score_spin.set_tooltip_text("Porcentaje mínimo de coincidencia (0 = sin filtro).")
        self.min_score_spin.get_accessible().set_name("Puntuación mínima")
        self.category_combo = Gtk.ComboBoxText()
        for text, value in CATEGORY_CHOICES:
            self.category_combo.append(value, text)
        self.category_combo.set_active_id("")
        self.category_combo.set_hexpand(True)
        self.category_combo.set_tooltip_text("Preferencia sobre subtítulos HI o solo extranjeros.")
        grid.attach(field_label("Puntuación mínima"), 0, 2, 1, 1)
        grid.attach(self.min_score_spin, 1, 2, 1, 1)
        grid.attach(field_label("Categoría"), 2, 2, 1, 1)
        grid.attach(self.category_combo, 3, 2, 1, 1)

        # Fila 3: filtros de coincidencia
        self.skip_fps_check = Gtk.CheckButton(label="Evitar subtítulos con FPS distinto al del vídeo")
        self.skip_fps_check.set_tooltip_text(
            "Descarta subtítulos pensados para otra velocidad de fotogramas."
        )
        self.single_check = Gtk.CheckButton(label="Guardar un solo subtítulo por vídeo")
        self.single_check.set_tooltip_text("Si hay varios resultados, guarda solo el mejor por vídeo.")
        grid.attach(self.skip_fps_check, 0, 3, 2, 1)
        grid.attach(self.single_check, 2, 3, 2, 1)

        # Fila 4: sobrescribir | hilos
        self.force_check = Gtk.CheckButton(label="Sobrescribir subtítulos que ya existan")
        self.force_check.set_tooltip_text("Reemplaza un subtítulo existente del mismo idioma.")
        workers_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.workers_spin = Gtk.SpinButton.new_with_range(1, 32, 1)
        self.workers_spin.set_tooltip_text("Número de proveedores consultados a la vez.")
        self.workers_spin.get_accessible().set_name("Hilos simultáneos")
        workers_box.pack_start(field_label("Hilos simultáneos"), False, False, 0)
        workers_box.pack_start(self.workers_spin, False, False, 0)
        grid.attach(self.force_check, 0, 4, 2, 1)
        grid.attach(workers_box, 2, 4, 2, 1)

        # Fila 5: destino
        self.next_to_video_check = Gtk.CheckButton(label="Guardar junto al vídeo")
        self.next_to_video_check.set_tooltip_text("Guarda cada subtítulo en la carpeta de su vídeo.")
        self.next_to_video_check.connect("toggled", self._on_next_to_video_toggled)
        self.output_button = Gtk.FileChooserButton(title="Carpeta de salida")
        self.output_button.set_action(Gtk.FileChooserAction.SELECT_FOLDER)
        self.output_button.set_width_chars(18)
        self.output_button.set_hexpand(True)
        self.output_button.set_tooltip_text("Carpeta donde guardar los subtítulos.")
        grid.attach(self.next_to_video_check, 0, 5, 2, 1)
        grid.attach(self.output_button, 2, 5, 2, 1)

        # Fila 6: formato | codificación
        format_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.format_combo = Gtk.ComboBoxText()
        for text, value in FORMAT_CHOICES:
            self.format_combo.append(value or "original", text)
        self.format_combo.set_active_id("original")
        self.format_combo.set_hexpand(True)
        format_box.pack_start(field_label("Formato"), False, False, 0)
        format_box.pack_start(self.format_combo, True, True, 0)

        encoding_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.encoding_entry = Gtk.Entry()
        self.encoding_entry.set_placeholder_text("original")
        self.encoding_entry.set_tooltip_text("Ej.: utf-8, latin-1. Vacío = conservar la original.")
        self.encoding_entry.set_width_chars(8)
        self.encoding_entry.set_hexpand(True)
        self.encoding_entry.get_accessible().set_name("Codificación")
        encoding_box.pack_start(field_label("Codificación"), False, False, 0)
        encoding_box.pack_start(self.encoding_entry, True, True, 0)
        grid.attach(format_box, 0, 6, 2, 1)
        grid.attach(encoding_box, 2, 6, 2, 1)

        # Las opciones viven en su propia pestaña; si la ventana es pequeña o
        # las fuentes son grandes, la página se desplaza verticalmente sin
        # recortar la barra de acciones ni el resto de pestañas.
        options_scroller = Gtk.ScrolledWindow()
        options_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        options_scroller.set_shadow_type(Gtk.ShadowType.IN)
        options_scroller.set_min_content_height(120)
        options_scroller.add(grid)
        return options_scroller

    def _show_options_tab(self) -> None:
        if hasattr(self, "options_page_index"):
            self.notebook.set_current_page(self.options_page_index)

    def _build_notebook(self) -> Gtk.Widget:
        notebook = Gtk.Notebook()
        notebook.set_scrollable(True)

        # Registro
        log_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_view.set_left_margin(8)
        self.log_view.set_right_margin(8)
        self.log_view.set_top_margin(6)
        self.log_view.set_bottom_margin(6)
        self.log_view.set_monospace(True)
        self.log_style = Gtk.CssProvider()
        self.log_style.load_from_data(b"textview { font-size: 9pt; }")
        self.log_view.get_style_context().add_provider(
            self.log_style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        buffer = self.log_view.get_buffer()
        buffer.create_tag("info", foreground=None)
        buffer.create_tag("ok", foreground=LOG_COLORS_LIGHT["ok"], weight=Pango.Weight.BOLD)
        buffer.create_tag("warn", foreground=LOG_COLORS_LIGHT["warn"], weight=Pango.Weight.BOLD)
        buffer.create_tag("error", foreground=LOG_COLORS_LIGHT["error"], weight=Pango.Weight.BOLD)
        buffer.create_tag("dim", foreground=LOG_COLORS_LIGHT["dim"])
        buffer.create_tag("debug", foreground=LOG_COLORS_LIGHT["debug"], style=Pango.Style.ITALIC)
        buffer.create_tag("time", foreground=LOG_COLORS_LIGHT["time"])
        self.log_view.get_accessible().set_name("Registro de actividad")
        self.log_view.set_tooltip_text("Registro de actividad con la hora de cada mensaje")

        log_scroller = Gtk.ScrolledWindow()
        log_scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        log_scroller.set_shadow_type(Gtk.ShadowType.IN)
        log_scroller.set_min_content_height(88)
        log_scroller.add(self.log_view)

        self.log_empty_label = self._make_empty_state(
            "<span size='large' weight='bold'>Sin actividad todavía</span>\n"
            "<small>Añade vídeos y pulsa «Descargar subtítulos»</small>"
        )
        log_overlay = self._overlay_empty(log_scroller, self.log_empty_label)

        log_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        clear_log = self._button(
            "Vaciar registro", "edit-clear-symbolic", self._clear_log,
            tooltip="Borrar el contenido del registro",
        )
        copy_log = self._button(
            "Copiar registro", "edit-copy-symbolic", self._copy_log,
            tooltip="Copiar el registro al portapapeles",
        )
        log_buttons.pack_end(copy_log, False, False, 0)
        log_buttons.pack_end(clear_log, False, False, 0)

        log_box.pack_start(log_overlay, True, True, 0)
        log_box.pack_start(log_buttons, False, False, 0)
        self.log_page_index = notebook.append_page(log_box, Gtk.Label(label="Registro"))

        # Resultados
        results_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.results_store = Gtk.ListStore(str, str, str, int, str, str, object)
        self.results_view = Gtk.TreeView(model=self.results_store)
        self.results_view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        columns = (
            ("Vídeo", 0, True),
            ("Idioma", 1, False),
            ("Proveedor", 2, False),
            ("Puntos", 3, False),
            ("HI", 4, False),
            ("Descripción", 5, True),
        )
        for title, index, expand in columns:
            renderer = Gtk.CellRendererText()
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END if title == "Descripción" else Pango.EllipsizeMode.MIDDLE)
            column = Gtk.TreeViewColumn(title, renderer, text=index)
            column.set_resizable(True)
            column.set_expand(expand)
            if title in ("Puntos", "HI"):
                column.set_alignment(0.5)
                renderer.set_property("xalign", 0.5)
            elif title == "Descripción":
                renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
            self.results_view.append_column(column)

        self.results_view.get_accessible().set_name("Resultados de la búsqueda")
        self.results_view.set_tooltip_text(
            "Doble clic en una fila para descargar ese subtítulo; o selecciona varias y pulsa "
            "«Descargar seleccionados»"
        )
        result_scroller = Gtk.ScrolledWindow()
        result_scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        result_scroller.set_shadow_type(Gtk.ShadowType.IN)
        result_scroller.add(self.results_view)

        self.results_empty_label = self._make_empty_state(
            "<span size='large' weight='bold'>Aún no hay resultados</span>\n"
            "<small>Pulsa «Buscar» para consultar los proveedores sin descargar nada</small>"
        )
        result_overlay = self._overlay_empty(result_scroller, self.results_empty_label)

        result_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.download_selected_button = self._button(
            "Descargar seleccionados", "document-save-symbolic", self._download_selected,
            tooltip="Descargar los subtítulos marcados en la lista (Intro)",
        )
        self.download_selected_button.set_sensitive(False)
        self.results_view.get_selection().connect("changed", self._on_result_selection_changed)
        result_buttons.pack_end(self.download_selected_button, False, False, 0)

        results_box.pack_start(result_overlay, True, True, 0)
        results_box.pack_start(result_buttons, False, False, 0)
        self.results_page_index = notebook.append_page(results_box, Gtk.Label(label="Resultados (0)"))

        options_tab = Gtk.Label(label="Opciones")
        options_tab.set_tooltip_text(
            "Proveedores, puntuación mínima, categoría, carpeta de salida, formato e hilos"
        )
        self.options_page_index = notebook.append_page(self._build_options_page(), options_tab)
        self.notebook = notebook

        self.results_view.connect("row-activated", lambda *_: self._download_selected())
        return notebook

    def _build_action_bar(self) -> Gtk.Widget:
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        status_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        status_box.set_hexpand(True)
        self.status_label = Gtk.Label(label=NO_MOVIES_STATUS)
        self.status_label.set_xalign(0)
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.status_label.get_style_context().add_class("status-label")
        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.set_show_text(False)
        self.progress_bar.set_no_show_all(True)
        status_box.pack_start(self.status_label, False, False, 0)
        status_box.pack_start(self.progress_bar, False, False, 0)

        self.search_button = self._button(
            "Buscar", "edit-find-symbolic", self._on_search,
            tooltip="Buscar subtítulos sin descargarlos (Ctrl+F)",
        )
        self.download_button = self._button(
            "Descargar subtítulos", "document-save-symbolic", self._on_download,
            tooltip="Buscar y descargar los mejores subtítulos (Ctrl+Intro)",
        )
        self.download_button.get_style_context().add_class("suggested-action")
        self.download_button.set_can_default(True)
        self.set_default(self.download_button)
        self.stop_button = self._button(
            "Detener", "process-stop-symbolic", self._on_stop,
            tooltip="Detener la operación en curso",
        )
        self.stop_button.set_sensitive(False)
        self.open_folder_button = self._button(
            "Abrir carpeta", "folder-open-symbolic", self._open_last_folder,
            tooltip="Abrir la carpeta del vídeo o de los últimos subtítulos guardados",
        )
        self.open_folder_button.set_sensitive(False)

        bar.pack_start(status_box, True, True, 0)
        bar.pack_end(self.download_button, False, False, 0)
        bar.pack_end(self.search_button, False, False, 0)
        bar.pack_end(self.stop_button, False, False, 0)
        bar.pack_end(self.open_folder_button, False, False, 0)
        return bar

    def _button(
        self, label: str, icon: str | None, callback, tooltip: str | None = None
    ) -> Gtk.Button:
        button = Gtk.Button()
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        if icon:
            content.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON), False, False, 0)
        content.pack_start(Gtk.Label(label=label), False, False, 0)
        button.add(content)
        button.set_tooltip_text(tooltip or label)
        button.get_accessible().set_name(label)
        button.connect("clicked", lambda *_: callback())
        return button

    # -- ajustes en la interfaz --------------------------------------------

    def _load_settings_into_ui(self) -> None:
        self._set_languages(self.settings.languages)
        self.custom_langs.set_text("")
        self.category_combo.set_active_id(self.settings.categories)
        self.min_score_spin.set_value(self.settings.min_score)
        self.skip_fps_check.set_active(self.settings.skip_wrong_fps)
        self.single_check.set_active(self.settings.single)
        self.force_check.set_active(self.settings.force)
        self.providers_entry.set_text(self.settings.providers)
        if self.subdivx_available:
            self.subdivx_check.set_active(bool(self.settings.use_subdivx))
        self.workers_spin.set_value(self.settings.workers)
        self.next_to_video_check.set_active(self.settings.save_next_to_video)
        if self.settings.output_dir and os.path.isdir(self.settings.output_dir):
            self.output_button.set_filename(self.settings.output_dir)
            self.output_button.set_sensitive(not self.settings.save_next_to_video)
        encoding = self.settings.encoding or ""
        self.encoding_entry.set_text(encoding)
        format_id = self.settings.subtitle_format or "original"
        self.format_combo.set_active_id(format_id)
        if self.args.force:
            self.force_check.set_active(True)

    def _set_languages(self, codes: list[str]) -> None:
        wanted = {str(c) for c in codes}
        for code, button in self._lang_buttons.items():
            button.set_active(code in wanted)
        custom = [c for c in codes if c not in self._lang_buttons]
        self.custom_langs.set_text(", ".join(custom))

    def _on_next_to_video_toggled(self, _check) -> None:
        save_next = self.next_to_video_check.get_active()
        self.output_button.set_sensitive(not save_next)

    def _selected_languages(self) -> list[str]:
        langs = [code for code, button in self._lang_buttons.items() if button.get_active()]
        for part in re.split(r"[,\s]+", self.custom_langs.get_text()):
            if part and part not in langs:
                langs.append(part)
        return langs

    def _collect_options(self, search_only: bool = False) -> Options | None:
        paths = list(self.paths)
        if not paths:
            self._alert("Añade al menos un vídeo o una carpeta.")
            return None

        languages = self._selected_languages()
        if not languages:
            self._alert("Selecciona al menos un idioma.")
            return None
        try:
            parse_languages(languages)
        except ValueError as exc:
            self._alert(str(exc))
            return None

        providers = resolve_providers(
            self.providers_entry.get_text(),
            use_subdivx=self.subdivx_available and self.subdivx_check.get_active(),
        )

        save_next = self.next_to_video_check.get_active()
        output_dir = None
        if not save_next:
            output_dir = self.output_button.get_filename()
            if not output_dir:
                self._alert("Elige una carpeta de salida o marca «Guardar junto al vídeo».")
                return None

        format_value = self.format_combo.get_active_id()
        if format_value == "original":
            format_value = None

        return Options(
            paths=paths,
            languages=languages,
            categories=self.category_combo.get_active_id() or "",
            min_score=int(self.min_score_spin.get_value()),
            skip_wrong_fps=self.skip_fps_check.get_active(),
            single=self.single_check.get_active(),
            force=self.force_check.get_active(),
            providers=providers,
            workers=int(self.workers_spin.get_value()),
            output_dir=output_dir,
            subtitle_format=format_value,
            encoding=self.encoding_entry.get_text().strip() or None,
            search_only=search_only,
        )

    # -- rutas --------------------------------------------------------------

    def add_paths(self, paths) -> None:
        """Reemplaza la lista actual por los vídeos/carpetas indicados.

        Al añadir películas nuevas se limpia el historial anterior (la lista de
        vídeos y los resultados de búsquedas previas) en lugar de acumularlas.
        """
        normalized: list[str] = []
        for raw in paths:
            path = os.path.abspath(os.path.expanduser(str(raw)))
            if os.path.exists(path) and path not in normalized:
                normalized.append(path)
        if not normalized:
            return

        self.paths.clear()
        self.files_store.clear()
        self._clear_results()
        for path in normalized:
            self._append_path(path)
        self.drop_hint.set_markup(EMPTY_FILES_MARKUP)
        self.drop_hint.set_visible(False)
        self._update_files_controls()
        self._update_paths_status()

    def add_path(self, path: str) -> None:
        """Añade una ruta sin borrar las existentes (se conserva por compatibilidad)."""
        self._append_path(os.path.abspath(os.path.expanduser(path)))

    def _append_path(self, path: str) -> None:
        if not os.path.exists(path):
            return
        if path in self.paths:
            return
        self.paths.append(path)
        if os.path.isdir(path):
            name = os.path.basename(path.rstrip(os.sep)) or path
            folder = os.path.dirname(path)
            size = "carpeta"
        else:
            name = os.path.basename(path)
            folder = os.path.dirname(path)
            try:
                size = human_size(os.path.getsize(path))
            except OSError:
                size = "?"
        self.files_store.append([name, folder, size, path])
        self.drop_hint.set_markup(EMPTY_FILES_MARKUP)
        self.drop_hint.set_visible(False)
        self._update_files_controls()
        self._update_paths_status()

    def _clear_results(self) -> None:
        """Vacía los resultados de búsquedas anteriores (p. ej. de otra película)."""
        if not hasattr(self, "results_store"):
            return
        self.results.clear()
        self.results_store.clear()
        self._update_results_tab()

    def apply_cli_args(self, args: argparse.Namespace) -> None:
        """Aplica una nueva invocación (p. ej. desde Nemo) a la ventana ya abierta.

        Si la invocación trae vídeos, se reemplaza el historial anterior.
        """
        self.args = args
        if args.paths:
            self.add_paths(args.paths)
        if args.lang:
            self._set_languages(args.lang)
        if args.force:
            self.force_check.set_active(True)
        if args.download or args.search:
            GLib.timeout_add(400, self._auto_start)

    def _update_paths_status(self) -> None:
        count = len(self.paths)
        if count == 0:
            self._update_status(NO_MOVIES_STATUS)
        elif count == 1:
            self._update_status("1 elemento")
        else:
            self._update_status(f"{count} elementos")

    def _update_files_controls(self) -> None:
        if not hasattr(self, "remove_files_button"):
            return
        idle = not self._busy
        has_paths = bool(self.paths)
        _model, rows = self.files_view.get_selection().get_selected_rows()
        self.add_files_button.set_sensitive(idle)
        self.add_folder_button.set_sensitive(idle)
        self.remove_files_button.set_sensitive(idle and bool(rows))
        self.clear_files_button.set_sensitive(idle and has_paths)
        if hasattr(self, "open_folder_button"):
            self.open_folder_button.set_sensitive(has_paths or bool(self._last_dir))
        if hasattr(self, "download_button"):
            self.download_button.set_sensitive(idle and has_paths)
        if hasattr(self, "search_button"):
            self.search_button.set_sensitive(idle and has_paths)

    def _chooser_start_dir(self) -> str:
        """Carpeta inicial para los diálogos de archivo (última usada o la del vídeo)."""
        if self._last_dir and os.path.isdir(self._last_dir):
            return self._last_dir
        for path in reversed(self.paths):
            folder = path if os.path.isdir(path) else os.path.dirname(path)
            if os.path.isdir(folder):
                return folder
        return os.path.expanduser("~")

    def _choose_files(self) -> None:
        if self._busy:
            return
        dialog = Gtk.FileChooserDialog(
            title="Elegir vídeos",
            transient_for=self,
            action=Gtk.FileChooserAction.OPEN,
        )
        dialog.add_buttons(
            "Cancelar", Gtk.ResponseType.CANCEL, "Añadir", Gtk.ResponseType.ACCEPT
        )
        dialog.set_select_multiple(True)
        dialog.set_current_folder(self._chooser_start_dir())
        filter_video = Gtk.FileFilter()
        filter_video.set_name("Vídeos")
        for ext in sorted(VIDEO_EXTS):
            filter_video.add_pattern(f"*{ext}")
            filter_video.add_pattern(f"*{ext.upper()}")
        dialog.add_filter(filter_video)
        filter_all = Gtk.FileFilter()
        filter_all.set_name("Todos los archivos")
        filter_all.add_pattern("*")
        dialog.add_filter(filter_all)
        if dialog.run() == Gtk.ResponseType.ACCEPT:
            filenames = dialog.get_filenames()
            if filenames:
                self.add_paths(filenames)
        dialog.destroy()

    def _choose_folder(self) -> None:
        if self._busy:
            return
        dialog = Gtk.FileChooserDialog(
            title="Elegir carpeta con vídeos",
            transient_for=self,
            action=Gtk.FileChooserAction.SELECT_FOLDER,
        )
        dialog.add_buttons(
            "Cancelar", Gtk.ResponseType.CANCEL, "Añadir", Gtk.ResponseType.ACCEPT
        )
        dialog.set_current_folder(self._chooser_start_dir())
        if dialog.run() == Gtk.ResponseType.ACCEPT:
            folder = dialog.get_filename()
            if folder:
                self.add_paths([folder])
        dialog.destroy()

    def _remove_selected(self) -> None:
        model, rows = self.files_view.get_selection().get_selected_rows()
        indices = sorted((row.get_indices()[0] for row in rows), reverse=True)
        for index in indices:
            del self.paths[index]
            model.remove(model.get_iter(Gtk.TreePath.new_from_indices([index])))
        if not self.paths:
            self.drop_hint.set_markup(EMPTY_FILES_MARKUP)
            self.drop_hint.set_visible(True)
        self._update_files_controls()
        self._update_paths_status()

    def _clear_paths(self) -> None:
        if self._busy or not self.paths:
            return
        count = len(self.paths)
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text="¿Vaciar la lista de vídeos?",
        )
        word = "elemento" if count == 1 else "elementos"
        dialog.format_secondary_text(
            f"Se quitarán {count} {word} de la lista y los resultados de búsquedas previas. "
            "No se borra ningún archivo."
        )
        dialog.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Vaciar lista", Gtk.ResponseType.ACCEPT)
        accept = dialog.get_widget_for_response(Gtk.ResponseType.ACCEPT)
        if accept is not None:
            accept.get_style_context().add_class("destructive-action")
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.ACCEPT:
            return
        self.paths.clear()
        self.files_store.clear()
        self._clear_results()
        self.drop_hint.set_markup(EMPTY_FILES_MARKUP)
        self.drop_hint.set_visible(True)
        self._update_files_controls()
        self._update_paths_status()

    def _on_files_key(self, _widget, event) -> bool:
        if event.keyval in (Gdk.KEY_Delete, Gdk.KEY_BackSpace):
            self._remove_selected()
            return True
        return False

    # -- drag & drop --------------------------------------------------------

    def _setup_dnd(self) -> None:
        targets = Gtk.TargetList.new([])
        targets.add_uri_targets(0)
        self.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        self.drag_dest_set_target_list(targets)
        self.connect("drag-data-received", self._on_drag_data)
        self.connect("drag-motion", self._on_drag_motion)
        self.connect("drag-leave", self._on_drag_leave)

    def _on_drag_motion(self, _widget, _context, _x, _y, _time) -> bool:
        self.drop_hint.set_markup(DROP_FILES_MARKUP)
        self.drop_hint.set_visible(True)
        return True

    def _on_drag_leave(self, _widget, _context, _time) -> None:
        self.drop_hint.set_markup(EMPTY_FILES_MARKUP)
        self.drop_hint.set_visible(not self.paths)

    def _on_drag_data(self, _widget, _context, _x, _y, data, _info, _time) -> None:
        dropped = []
        for uri in data.get_uris():
            try:
                dropped.append(GLib.filename_from_uri(uri)[0])
            except Exception:  # noqa: BLE001
                continue
        if dropped:
            self.add_paths(dropped)
        self.drop_hint.set_markup(EMPTY_FILES_MARKUP)
        self.drop_hint.set_visible(not self.paths)

    # -- acciones -----------------------------------------------------------

    def _on_search(self) -> None:
        self._start(search_only=True)

    def _on_download(self) -> None:
        self._start(search_only=False)

    def _auto_start(self) -> bool:
        if self.args.search:
            self._start(search_only=True)
        elif self.args.download:
            self._start(search_only=False)
        return False

    def _start(self, search_only: bool) -> None:
        if self._busy:
            return
        options = self._collect_options(search_only=search_only)
        if options is None:
            return

        if search_only:
            self.results_store.clear()
            self.results.clear()
            self._update_results_tab()
            self.notebook.set_current_page(self.results_page_index)
        else:
            # Mostrar el registro mientras se descarga
            self.notebook.set_current_page(self.log_page_index)

        self.settings = self._settings_from_ui()
        try:
            self.settings.save()
        except Exception:
            pass

        self._busy = True
        self._stop_event.clear()
        self._set_controls_running(True)
        self._clear_log()
        self.progress_bar.set_no_show_all(False)
        self.progress_bar.set_fraction(0.0)
        self.progress_bar.show()
        self._update_status("Buscando subtítulos…" if search_only else "Descargando subtítulos…")

        engine = SubliminalEngine(options, self._emit, self._stop_event)
        self._worker = threading.Thread(target=engine.run, daemon=True)
        self._worker.start()

    def _download_selected(self) -> None:
        if self._busy:
            return
        model, rows = self.results_view.get_selection().get_selected_rows()
        selections = []
        for row in rows:
            item = self.results_store[row][6]
            if item:
                selections.append(item)
        if not selections:
            return
        self._busy = True
        self._stop_event.clear()
        self._set_controls_running(True)
        self.notebook.set_current_page(self.log_page_index)
        self.progress_bar.set_no_show_all(False)
        self.progress_bar.set_fraction(0.0)
        self.progress_bar.show()
        self._update_status("Descargando los subtítulos seleccionados…")
        options = self._collect_options() or Options()
        for item in selections:
            item["options"] = options
        worker = threading.Thread(
            target=download_selected, args=(selections, self._emit, self._stop_event), daemon=True
        )
        self._worker = worker
        worker.start()

    def _on_stop(self) -> None:
        self._stop_event.set()
        self._update_status("Deteniendo…", tone="warn")
        self.stop_button.set_sensitive(False)

    def _settings_from_ui(self) -> Settings:
        save_next = self.next_to_video_check.get_active()
        width, height = self.get_size()
        return Settings(
            languages=self._selected_languages(),
            categories=self.category_combo.get_active_id() or "",
            min_score=int(self.min_score_spin.get_value()),
            skip_wrong_fps=self.skip_fps_check.get_active(),
            single=self.single_check.get_active(),
            force=self.force_check.get_active(),
            providers=self.providers_entry.get_text().strip(),
            use_subdivx=bool(self.subdivx_available and self.subdivx_check.get_active()),
            workers=int(self.workers_spin.get_value()),
            output_dir="" if save_next else (self.output_button.get_filename() or ""),
            save_next_to_video=save_next,
            subtitle_format=(
                "" if self.format_combo.get_active_id() in (None, "original")
                else self.format_combo.get_active_id()
            ),
            encoding=self.encoding_entry.get_text().strip(),
            window_width=width,
            window_height=height,
        )

    # -- cola de mensajes ---------------------------------------------------

    def _emit(self, kind: str, *payload) -> None:
        self._queue.put((kind, payload))

    def _drain_queue(self) -> bool:
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                self._handle(kind, payload)
        except queue.Empty:
            pass
        return True

    def _handle(self, kind: str, payload: tuple) -> None:
        if kind == "log":
            level, text = payload
            self._append_log(level, text)
        elif kind == "progress":
            fraction, text = payload
            if fraction is None:
                self.progress_bar.pulse()
            else:
                self.progress_bar.set_fraction(max(0.0, min(1.0, fraction)))
            if text:
                self._update_status(text)
        elif kind == "found":
            name, subtitle, score, video = payload
            self._add_result(name, subtitle, score, video)
        elif kind == "saved":
            path, _lang = payload
            self._last_dir = os.path.dirname(path)
            self.open_folder_button.set_sensitive(True)
        elif kind == "done":
            self._finish(payload[0] if payload else {})

    def _finish(self, stats: dict) -> None:
        self._busy = False
        self._set_controls_running(False)
        self._update_files_controls()
        self.progress_bar.hide()
        if stats.get("failed"):
            self._update_status("Terminado con errores", tone="error")
            return
        if stats.get("cancelled"):
            self._update_status("Detenido", tone="warn")
            return
        if stats.get("search"):
            count = stats.get("saved", 0)
            self._update_status(
                "1 subtítulo encontrado" if count == 1 else f"{count} subtítulos encontrados",
                tone="ok" if count else "warn",
            )
        else:
            saved = stats.get("saved", 0)
            videos = stats.get("videos", 0)
            errors = stats.get("errors", 0)
            sub_word = "subtítulo guardado" if saved == 1 else "subtítulos guardados"
            vid_word = "vídeo" if videos == 1 else "vídeos"
            message = f"{saved} {sub_word} en {videos} {vid_word}"
            if errors:
                message += " · 1 vídeo con error" if errors == 1 else f" · {errors} vídeos con error"
            self._update_status(message, tone="ok" if saved and not errors else "warn")

    # -- registro y resultados ---------------------------------------------

    def _append_log(self, level: str, text: str) -> None:
        buffer = self.log_view.get_buffer()
        if buffer.get_char_count() > 400_000:
            buffer.set_text("")
        end = buffer.get_end_iter()
        if level != "debug":
            buffer.insert_with_tags_by_name(end, time.strftime("%H:%M:%S") + "  ", "time")
        buffer.insert_with_tags_by_name(end, text + "\n", level)
        mark = buffer.create_mark(None, buffer.get_end_iter(), False)
        self.log_view.scroll_to_mark(mark, 0.0, True, 0.0, 1.0)
        self.log_empty_label.set_visible(False)

    def _clear_log(self) -> None:
        self.log_view.get_buffer().set_text("")
        self.log_empty_label.set_visible(True)

    def _copy_log(self) -> None:
        buffer = self.log_view.get_buffer()
        text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(text, -1)

    def _add_result(self, name: str, subtitle, score: int, video) -> None:
        try:
            language = str(subtitle.language)
        except Exception:
            language = "?"
        provider = subtitle.provider_name or "?"
        hi = "sí" if subtitle.hearing_impaired else "no"
        description = subtitle_description(subtitle)
        item = {"video": video, "subtitle": subtitle, "options": Options()}
        self.results.append(item)
        self.results_store.append([name, language, provider, int(score), hi, description, item])
        self._update_results_tab()

    def _update_results_tab(self) -> None:
        label = Gtk.Label(label=f"Resultados ({len(self.results)})")
        self.notebook.set_tab_label(self.notebook.get_nth_page(self.results_page_index), label)
        label.show()
        self.results_empty_label.set_visible(not self.results)

    def _on_result_selection_changed(self, selection) -> None:
        _model, rows = selection.get_selected_rows()
        count = len(rows)
        self.download_selected_button.set_sensitive(bool(rows) and not self._busy)
        if count:
            word = "subtítulo seleccionado" if count == 1 else "subtítulos seleccionados"
            self.download_selected_button.set_tooltip_text(
                f"Descargar {count} {word} (Intro)"
            )
        else:
            self.download_selected_button.set_tooltip_text(
                "Marca una o varias filas de resultados para descargarlas"
            )

    def _set_controls_running(self, running: bool) -> None:
        self.stop_button.set_sensitive(running)
        self.download_selected_button.set_sensitive(False if running else self._has_result_selection())
        self._update_files_controls()

    def _has_result_selection(self) -> bool:
        _model, rows = self.results_view.get_selection().get_selected_rows()
        return bool(rows)

    def _update_status(self, text: str, tone: str | None = None) -> None:
        palette = getattr(self, "_status_palette", LOG_COLORS_LIGHT)
        color = palette.get(tone or "") if tone else None
        if color:
            self.status_label.set_markup(
                f'<span foreground="{color}">{GLib.markup_escape_text(text)}</span>'
            )
        else:
            self.status_label.set_text(text)

    # -- misc ---------------------------------------------------------------

    def _open_last_folder(self) -> None:
        folder = self._last_dir
        if not folder and self.paths:
            first = self.paths[0]
            folder = first if os.path.isdir(first) else os.path.dirname(first)
        if folder and os.path.isdir(folder):
            try:
                Gtk.show_uri_on_window(self, Path(folder).as_uri(), Gtk.get_current_event_time())
            except Exception:
                subprocess.Popen(["xdg-open", folder])
        else:
            self._alert("Todavía no hay ninguna carpeta de subtítulos.")

    def _open_config_dir(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["xdg-open", str(CONFIG_DIR)])

    def _alert(self, message: str) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.OK,
            text=message,
        )
        dialog.run()
        dialog.destroy()

    def _show_providers_dialog(self) -> None:
        """Diálogo con casillas para elegir proveedores sin memorizar nombres."""
        all_available = available_providers()
        has_subdivx = SUBDIVX_PROVIDER in all_available
        others_available = [p for p in all_available if p != SUBDIVX_PROVIDER]
        raw = self.providers_entry.get_text().strip()
        current = [p.strip() for p in re.split(r"[,\s]+", raw) if p.strip()]
        subdivx_active = (
            bool(self.subdivx_available and self.subdivx_check.get_active())
            or SUBDIVX_PROVIDER in current
        )
        current_other = [p for p in current if p != SUBDIVX_PROVIDER]
        # Lista vacía = todos los proveedores disponibles (salvo que Subdivx esté desmarcado)
        all_others = not raw or (
            raw == SUBDIVX_PROVIDER and not subdivx_active
        )
        extra = [p for p in current_other if p not in others_available]
        names = ([SUBDIVX_PROVIDER] if has_subdivx else []) + others_available + extra

        dialog = Gtk.Dialog(title="Elegir proveedores", transient_for=self, modal=True)
        dialog.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Aplicar", Gtk.ResponseType.OK)
        dialog.set_default_size(560, 500)
        dialog.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        dialog.set_default_response(Gtk.ResponseType.OK)

        area = dialog.get_content_area()
        area.set_spacing(8)
        area.set_margin_top(14)
        area.set_margin_bottom(10)
        area.set_margin_start(16)
        area.set_margin_end(16)

        intro = Gtk.Label()
        intro.set_markup(
            "<b>Marca los proveedores que quieres consultar.</b>\n"
            "Si los marcas todos se usarán todos los disponibles. Para usar solo Subdivx, "
            "pulsa «Quitar todos» y marca únicamente subdivx."
        )
        intro.set_line_wrap(True)
        intro.set_xalign(0)
        intro.set_max_width_chars(74)
        area.pack_start(intro, False, False, 0)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_shadow_type(Gtk.ShadowType.IN)
        scroller.set_min_content_height(270)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inner.set_margin_top(8)
        inner.set_margin_bottom(8)
        inner.set_margin_start(10)
        inner.set_margin_end(10)
        checks: dict[str, Gtk.CheckButton] = {}
        for name in names:
            description = PROVIDER_INFO.get(name, "")
            label = f"{name} — {description}" if description else name
            check = Gtk.CheckButton(label=label)
            if name == SUBDIVX_PROVIDER:
                check.set_active(subdivx_active)
            else:
                check.set_active(all_others or name in current_other)
            checks[name] = check
            inner.pack_start(check, False, False, 0)
        scroller.add(inner)
        area.pack_start(scroller, True, True, 0)

        quick_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        select_all = Gtk.Button(label="Seleccionar todos")
        select_none = Gtk.Button(label="Quitar todos")
        select_all.connect("clicked", lambda *_: [c.set_active(True) for c in checks.values()])
        select_none.connect("clicked", lambda *_: [c.set_active(False) for c in checks.values()])
        quick_row.pack_start(select_all, False, False, 0)
        quick_row.pack_start(select_none, False, False, 0)
        hint = Gtk.Label(
            label="Subdivx se sincroniza con la casilla «Incluir Subdivx» de Opciones."
        )
        hint.set_xalign(0)
        hint.set_line_wrap(True)
        hint.get_style_context().add_class("empty-state")
        quick_row.pack_start(hint, True, True, 0)
        area.pack_start(quick_row, False, False, 0)

        area.show_all()
        while True:
            if dialog.run() != Gtk.ResponseType.OK:
                dialog.destroy()
                return
            selected = [name for name, check in checks.items() if check.get_active()]
            if not selected:
                dialog.destroy()
                self._alert("Selecciona al menos un proveedor.")
                return
            selected_subdivx = SUBDIVX_PROVIDER in selected
            selected_other = [name for name in selected if name != SUBDIVX_PROVIDER]
            if has_subdivx and self.subdivx_available:
                self.subdivx_check.set_active(selected_subdivx)
            if selected_other == others_available:
                # todos los proveedores generales: lista vacía (y la casilla decide Subdivx)
                self.providers_entry.set_text("")
            elif not selected_other:
                self.providers_entry.set_text(SUBDIVX_PROVIDER)
            else:
                self.providers_entry.set_text(", ".join(selected_other))
            dialog.destroy()
            return

    def _show_subdivx_config(self) -> None:
        """Diálogo para pegar la cookie de Subdivx (Cloudflare), probarla y guardarla."""
        cookie_path = subdivx_cookie_path()
        ua_path = subdivx_user_agent_path()

        dialog = Gtk.Dialog(title="Configurar Subdivx (subdivx.com)", transient_for=self, modal=True)
        dialog.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Guardar", Gtk.ResponseType.OK)
        dialog.set_default_size(660, 450)
        dialog.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        dialog.set_default_response(Gtk.ResponseType.OK)
        save_button = dialog.get_widget_for_response(Gtk.ResponseType.OK)
        if save_button is not None:
            save_button.get_style_context().add_class("suggested-action")

        area = dialog.get_content_area()
        area.set_spacing(10)
        area.set_margin_top(14)
        area.set_margin_bottom(12)
        area.set_margin_start(16)
        area.set_margin_end(16)

        intro = Gtk.Label()
        intro.set_markup(
            "<b>Subdivx está protegido por Cloudflare.</b> Lo más fácil:\n"
            "1. Abre <a href=\"https://subdivx.com/\">https://subdivx.com/</a> en Firefox "
            "y supera la verificación.\n"
            "2. Pulsa <b>Importar desde Firefox</b> aquí abajo: la app lee solo las cookies "
            "de <tt>subdivx.com</tt> de tu perfil de Firefox y rellena cookie y User-Agent.\n"
            "3. Pulsa «Probar conexión» y, si va bien, «Guardar».\n"
            "Si prefieres hacerlo a mano: F12 → <b>Red</b> → F5 → clic en la petición "
            "<tt>subdivx.com</tt> → clic derecho → <b>Copiar → Copiar como cURL</b> → pega "
            "todo en «Cookie o cURL». También acepta <tt>cf_clearance=…; sdx=…</tt>."
        )
        intro.set_line_wrap(True)
        intro.set_xalign(0)
        intro.set_max_width_chars(80)
        intro.set_selectable(True)
        area.pack_start(intro, False, False, 0)

        grid = Gtk.Grid()
        grid.set_column_spacing(10)
        grid.set_row_spacing(8)

        cookie_label = Gtk.Label(label="Cookie o cURL:")
        cookie_label.set_xalign(0)
        cookie_label.set_valign(Gtk.Align.START)
        cookie_scroller = Gtk.ScrolledWindow()
        cookie_scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        cookie_scroller.set_shadow_type(Gtk.ShadowType.IN)
        cookie_scroller.set_min_content_height(76)
        cookie_scroller.set_max_content_height(110)
        cookie_scroller.set_hexpand(True)
        cookie_view = Gtk.TextView()
        cookie_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        cookie_view.set_left_margin(8)
        cookie_view.set_right_margin(8)
        cookie_view.set_top_margin(6)
        cookie_view.set_bottom_margin(6)
        cookie_view.set_accepts_tab(False)
        cookie_view.get_accessible().set_name("Cookie de Subdivx")
        cookie_view.get_buffer().set_text(_read_text_file(cookie_path))
        cookie_scroller.add(cookie_view)
        cookie_label.set_mnemonic_widget(cookie_view)
        grid.attach(cookie_label, 0, 0, 1, 1)
        grid.attach(cookie_scroller, 1, 0, 1, 1)

        ua_label = Gtk.Label(label="User-Agent del navegador (recomendado):")
        ua_label.set_xalign(0)
        ua_entry = Gtk.Entry()
        ua_entry.set_placeholder_text("Mozilla/5.0 … (el mismo del navegador)")
        ua_entry.set_hexpand(True)
        ua_entry.set_text(_read_text_file(ua_path))
        ua_entry.get_accessible().set_name("User-Agent del navegador")
        ua_label.set_mnemonic_widget(ua_entry)
        grid.attach(ua_label, 0, 1, 1, 1)
        grid.attach(ua_entry, 1, 1, 1, 1)
        area.pack_start(grid, False, False, 0)

        path_note = Gtk.Label()
        path_note.set_markup(
            "<small>Se guardará en <tt>"
            + GLib.markup_escape_text(str(cookie_path))
            + "</tt></small>"
        )
        path_note.set_xalign(0)
        path_note.set_line_wrap(True)
        path_note.get_style_context().add_class("empty-state")
        area.pack_start(path_note, False, False, 0)

        test_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        import_button = Gtk.Button(label="Importar desde Firefox")
        import_button.set_tooltip_text(
            "Lee solo las cookies de subdivx.com del perfil de Firefox y rellena la cookie "
            "y el User-Agent automáticamente"
        )
        import_button.get_accessible().set_name("Importar cookies de Subdivx desde Firefox")
        test_button = Gtk.Button(label="Probar conexión")
        test_button.set_tooltip_text("Consulta subdivx.com con esta cookie sin cerrar el diálogo")
        status_label = Gtk.Label(label="")
        status_label.set_xalign(0)
        status_label.set_hexpand(True)
        status_label.set_line_wrap(True)
        status_label.set_max_width_chars(46)
        test_row.pack_start(import_button, False, False, 0)
        test_row.pack_start(test_button, False, False, 0)
        test_row.pack_start(status_label, True, True, 0)
        area.pack_start(test_row, False, False, 0)

        alive = {"value": True}

        def current_values() -> tuple[str, str]:
            buffer = cookie_view.get_buffer()
            pasted = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
            cookie, detected_ua = parse_subdivx_request(pasted)
            user_agent = ua_entry.get_text().strip()
            if detected_ua:
                if user_agent != detected_ua:
                    ua_entry.set_text(detected_ua)
                user_agent = detected_ua
            return cookie, user_agent

        def on_test_done(_ok, message: str) -> bool:
            if not alive["value"]:
                return False
            status_label.set_text(message)
            test_button.set_sensitive(True)
            return False

        def run_test(*_args) -> None:
            cookie, user_agent = current_values()
            if not cookie:
                status_label.set_text("Pega primero la cabecera Cookie de tu navegador.")
                return
            status_label.set_text("Probando conexión con subdivx.com…")
            test_button.set_sensitive(False)

            def worker() -> None:
                try:
                    count = test_subdivx_connection(cookie, user_agent)
                    message = f"Conexión correcta: {count} resultado(s) de prueba en Subdivx."
                except Exception as exc:  # noqa: BLE001
                    text = str(exc)
                    if "Cloudflare" in text or "403" in text:
                        message = (
                            "Cloudflare rechazó la cookie (HTTP 403). Copia una cookie nueva "
                            "del navegador y revisa que el User-Agent sea el mismo."
                        )
                    else:
                        message = f"No se pudo conectar: {text}"
                GLib.idle_add(on_test_done, True, message)

            threading.Thread(target=worker, daemon=True).start()

        def apply_firefox_import(report_missing: bool = True) -> bool:
            try:
                cookie, user_agent, profile = import_subdivx_from_firefox()
            except Exception as exc:  # noqa: BLE001
                if report_missing:
                    status_label.set_text(f"No se pudo leer el perfil de Firefox: {exc}")
                return False
            if not cookie:
                if report_missing:
                    status_label.set_text(
                        "No se encontraron cookies de subdivx.com en Firefox. Abre "
                        "https://subdivx.com/ en Firefox, supera la verificación y pulsa de nuevo."
                    )
                return False
            cookie_view.get_buffer().set_text(cookie)
            if user_agent:
                ua_entry.set_text(user_agent)
            status_label.set_text(
                f"Cookies de subdivx.com importadas de Firefox ({Path(profile).name}). "
                "Pulsa «Probar conexión»."
            )
            return True

        def run_import(*_args) -> None:
            status_label.set_text("Buscando cookies de subdivx.com en Firefox…")
            apply_firefox_import(report_missing=True)

        import_button.connect("clicked", run_import)
        test_button.connect("clicked", run_test)

        # Al abrir el diálogo, si no hay una cookie válida guardada, se intenta leer
        # automáticamente la sesión de Firefox (solo cookies de subdivx.com).
        buffer = cookie_view.get_buffer()
        initial_cookie = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        if "cf_clearance=" not in initial_cookie:
            try:
                ff_cookie, ff_ua, ff_profile = import_subdivx_from_firefox()
            except Exception:  # noqa: BLE001
                ff_cookie, ff_ua, ff_profile = "", "", ""
            if ff_cookie:
                buffer.set_text(ff_cookie)
                if ff_ua:
                    ua_entry.set_text(ff_ua)
                status_label.set_text(
                    f"Cookie de subdivx.com detectada en Firefox ({Path(ff_profile).name}). "
                    "Pulsa «Probar conexión» y luego «Guardar»."
                )
        elif not _read_text_file(ua_path):
            try:
                _ff_cookie, ff_ua, _ff_profile = import_subdivx_from_firefox()
            except Exception:  # noqa: BLE001
                ff_ua = ""
            if ff_ua:
                ua_entry.set_text(ff_ua)

        area.show_all()

        while True:
            response = dialog.run()
            if response == Gtk.ResponseType.OK:
                cookie, user_agent = current_values()
                try:
                    save_subdivx_config(cookie, user_agent)
                except OSError as exc:
                    self._alert(f"No se pudo guardar la configuración de Subdivx: {exc}")
                    continue
                alive["value"] = False
                dialog.destroy()
                self._update_status("Cookie de Subdivx guardada", tone="ok")
                self._append_log(
                    "info",
                    "Configuración de Subdivx guardada. Vuelve a intentar la descarga.",
                )
                return
            alive["value"] = False
            dialog.destroy()
            return

    def _show_help(self) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.CLOSE,
            text="Cómo se usa Subliminal GUI",
        )
        dialog.format_secondary_markup(
            "1. Añade vídeos o carpetas (o arrástralos a la ventana).\n"
            "2. Marca uno o varios idiomas.\n"
            "3. Pulsa <b>Descargar subtítulos</b>.\n\n"
            "Los subtítulos se guardan junto al vídeo como <tt>pelicula.es.srt</tt>.\n"
            "Si ya existe un subtítulo en ese idioma, el vídeo se omite "
            "(salvo que marques «Sobrescribir»).\n\n"
            "El botón <b>Buscar</b> solo consulta los proveedores y muestra los "
            "resultados con su puntuación; desde esa pestaña puedes descargar "
            "los que elijas.\n\n"
            "El nombre del archivo debe ser reconocible (título, año, "
            "Temporada/Episodio) para que las búsquedas acierten.\n\n"
            "Atajos: <b>Ctrl+O</b> añadir vídeos, <b>Ctrl+Mayús+O</b> añadir carpeta, "
            "<b>Ctrl+Intro</b> descargar, <b>Ctrl+F</b> buscar, <b>Supr</b> quitar "
            "seleccionados, <b>F1</b> esta ayuda y <b>Ctrl+Q</b> cerrar."
        )
        dialog.run()
        dialog.destroy()

    def _show_about(self) -> None:
        import subliminal

        dialog = Gtk.AboutDialog(transient_for=self, modal=True)
        dialog.set_program_name(APP_NAME)
        dialog.set_version(APP_VERSION)
        dialog.set_comments(
            "Interfaz gráfica para subliminal: subtítulos, más rápido que tus pensamientos."
        )
        dialog.set_website("https://github.com/Diaoul/subliminal")
        dialog.set_website_label("Subliminal en GitHub")
        dialog.set_logo_icon_name("subliminal-gui")
        dialog.set_license_type(Gtk.License.MIT_X11)
        dialog.set_authors(["Hecho con subliminal " + getattr(subliminal, "__version__", "")])
        dialog.run()
        dialog.destroy()

    def _on_destroy(self, _widget) -> None:
        try:
            self._settings_from_ui().save()
        except Exception:
            pass


class SubliminalApp(Gtk.Application):
    def __init__(self, args: argparse.Namespace):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE,
        )
        self.args = args
        self.window: SubliminalWindow | None = None

    def do_command_line(self, command_line) -> int:
        argv = list(command_line.get_arguments())
        try:
            self.args = parse_args(argv[1:])
        except SystemExit:
            return 0
        self.activate()
        return 0

    def do_activate(self) -> None:
        settings = Settings.load()
        if settings.window_width < 800:
            settings.window_width = 1000
        if settings.window_height < 640:
            settings.window_height = 800

        if self.window is None:
            # La ventana nueva carga self.args en su constructor.
            self.window = SubliminalWindow(self, settings, self.args)
            self.add_window(self.window)
        else:
            # Segunda invocación (p. ej. clic derecho en otra película desde Nemo):
            # se reutiliza la ventana, se limpia el historial y se aplican los args.
            self.window.apply_cli_args(self.args)
        self.window.present()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="subliminal-gui",
        description="Interfaz gráfica para descargar subtítulos con subliminal.",
    )
    parser.add_argument("paths", nargs="*", help="Vídeos o carpetas a procesar.")
    parser.add_argument(
        "--lang", action="append", default=[], metavar="CÓDIGO",
        help="Idioma de los subtítulos (IETF, repetible). Ej.: --lang es --lang en",
    )
    parser.add_argument("--download", action="store_true", help="Empieza a descargar al abrir.")
    parser.add_argument("--search", action="store_true", help="Solo busca, no descarga.")
    parser.add_argument("--force", action="store_true", help="Sobrescribe subtítulos existentes.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {APP_VERSION}")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    args = parse_args(raw_args)

    logging.getLogger("subliminal").setLevel(logging.CRITICAL)
    logging.getLogger("subliminal").addHandler(logging.NullHandler())
    GLib.set_prgname("subliminal-gui")
    GLib.set_application_name(APP_NAME)
    ensure_bundled_providers()

    app = SubliminalApp(args)
    return app.run([sys.argv[0], *raw_args])


if __name__ == "__main__":
    raise SystemExit(main())
