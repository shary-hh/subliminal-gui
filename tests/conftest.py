"""Configuración de pytest: permite importar subliminal_gui desde la raíz del proyecto."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
for candidate in (ROOT, ROOT / "provider"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))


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
