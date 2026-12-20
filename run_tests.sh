#!/usr/bin/env bash
#
# Ejecuta la suite completa de pruebas de Subliminal GUI con el Python del venv
# de la app (donde están subliminal, babelfish, etc.).
#
# Uso:
#   ./run_tests.sh                 # suite completa (las pruebas live se omiten)
#   ./run_tests.sh -q              # modo silencioso
#   ./run_tests.sh --live          # incluye las pruebas funcionales en vivo
#   ./run_tests.sh tests/test_persistencia.py -v
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON=""
for candidate in \
    "$HOME/.local/share/subliminal-gui/venv/bin/python" \
    "$SCRIPT_DIR/.venv/bin/python" \
    "$SCRIPT_DIR/venv/bin/python"; do
    if [ -x "$candidate" ]; then
        PYTHON="$candidate"
        break
    fi
done
if [ -z "$PYTHON" ]; then
    PYTHON="$(command -v python3 || true)"
fi
if [ -z "$PYTHON" ]; then
    echo "No se encontró Python." >&2
    exit 1
fi

if ! "$PYTHON" -c "import pytest, subliminal, babelfish" >/dev/null 2>&1; then
    echo "Faltan dependencias de pruebas (pytest, subliminal, babelfish)." >&2
    echo "Ejecuta ./install.sh para crear el entorno de la app." >&2
    exit 1
fi

exec "$PYTHON" -m pytest "$@"
