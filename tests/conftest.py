"""Configuración de pytest: permite importar subliminal_gui desde la raíz del proyecto."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for candidate in (ROOT, ROOT / "provider"):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))
