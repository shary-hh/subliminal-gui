#!/usr/bin/env bash
#
# Desinstalador de Subliminal GUI
#   ./uninstall.sh           → quita la aplicación y las acciones de Nemo
#   ./uninstall.sh --purge   → además borra configuración y caché
#
set -euo pipefail

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
CACHE_HOME="${XDG_CACHE_HOME:-$HOME/.cache}"

APP_DIR="$DATA_HOME/subliminal-gui"
LAUNCHER="$HOME/.local/bin/subliminal-gui"
ICON="$DATA_HOME/icons/hicolor/scalable/apps/subliminal-gui.svg"
DESKTOP="$DATA_HOME/applications/subliminal-gui.desktop"
NEMO_DIR="$DATA_HOME/nemo/actions"

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }

info "Eliminando Subliminal GUI"
rm -rf "$APP_DIR"
rm -f "$LAUNCHER" "$ICON" "$DESKTOP"
rm -f "$NEMO_DIR"/subliminal-gui*.nemo_action

if command -v update-desktop-database >/dev/null; then
    update-desktop-database "$DATA_HOME/applications" >/dev/null 2>&1 || true
fi

if [ "${1:-}" = "--purge" ]; then
    info "Borrando configuración y caché"
    rm -rf "$CONFIG_HOME/subliminal-gui" "$CACHE_HOME/subliminal-gui"
fi

printf '\033[1;32m ✓\033[0m Subliminal GUI desinstalado.\n'
echo "Reinicia Nemo para actualizar el menú contextual:  nemo -q"
