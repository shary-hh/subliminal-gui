#!/usr/bin/env bash
#
# Ejecuta las pruebas funcionales de Subliminal GUI con pytest.
#
# Uso:
#   tests/run_functional.sh              # funcionales locales (sin red)
#   tests/run_functional.sh --live       # + pruebas en vivo (red real y cookie de Subdivx)
#   tests/run_functional.sh --live -k subdivx   # pasar opciones extra a pytest
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$ROOT_DIR"

PYTHON=""
for candidate in \
    "$HOME/.local/share/subliminal-gui/venv/bin/python" \
    "$ROOT_DIR/.venv/bin/python" \
    "$ROOT_DIR/venv/bin/python"; do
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
    echo "Ejecuta ./install.sh o usa el Python del venv de la app." >&2
    exit 1
fi

LIVE=0
ARGS=()
for arg in "$@"; do
    if [ "$arg" = "--live" ]; then
        LIVE=1
    else
        ARGS+=("$arg")
    fi
done

if [ "$LIVE" -eq 1 ]; then
    echo "==> Pruebas funcionales + en vivo (red real)"
    exec "$PYTHON" -m pytest -v --live tests/test_funcional.py tests/test_funcional_live.py ${ARGS[@]+"${ARGS[@]}"}
else
    echo "==> Pruebas funcionales locales (sin red)"
    exec "$PYTHON" -m pytest -v tests/test_funcional.py ${ARGS[@]+"${ARGS[@]}"}
fi
