"""Configuración de pytest para Subliminal GUI.

- Permite importar ``subliminal_gui`` y el proveedor ``subliminal_subdivx``
  desde la raíz del proyecto.
- Si pytest se lanza con el Python del sistema (sin ``subliminal``/``babelfish``
  instalados), añade el ``site-packages`` del venv de la app para que las
  pruebas funcionen igualmente con ``python3 -m pytest``.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for candidate in (ROOT, ROOT / "provider"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))


def _add_app_venv_site_packages() -> None:
    try:
        if importlib.util.find_spec("subliminal") and importlib.util.find_spec("babelfish"):
            return
    except Exception:  # noqa: BLE001
        pass

    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    venv_roots = [
        Path.home() / ".local/share/subliminal-gui/venv",
        ROOT / ".venv",
        ROOT / "venv",
    ]
    for venv_root in venv_roots:
        for site_packages in (
            venv_root / "lib" / version / "site-packages",
            venv_root / "lib64" / version / "site-packages",
        ):
            if (site_packages / "subliminal").is_dir() and (site_packages / "babelfish").is_dir():
                path = str(site_packages)
                if path not in sys.path:
                    sys.path.insert(0, path)
                return


_add_app_venv_site_packages()


def pytest_addoption(parser):
    parser.addoption(
        "--live",
        action="store_true",
        default=False,
        help="Ejecuta también las pruebas funcionales en vivo (red real y cookie de Subdivx)",
    )


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "live: prueba funcional en vivo (requiere red real)"
    )


def pytest_collection_modifyitems(config, items):
    if config.getoption("--live") or os.environ.get("SUBLIMINAL_LIVE_TESTS") == "1":
        return
    skip_live = pytest.mark.skip(
        reason="prueba en vivo: usa --live (o SUBLIMINAL_LIVE_TESTS=1) para ejecutarla"
    )
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)
