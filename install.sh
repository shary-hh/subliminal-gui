#!/usr/bin/env bash
#
# Instalador completo de Subliminal GUI para Linux Mint (Cinnamon / Nemo / GTK)
#
# Hace todo lo necesario:
#   1. Instala las dependencias del sistema con apt si faltan
#      (python3-venv, python3-gi, gir1.2-gtk-3.0, xdg-utils, python3-pip)
#      y extras recomendados: mediainfo y unrar-free (Subdivx descarga RAR)
#   2. Crea un entorno virtual aislado en ~/.local/share/subliminal-gui/venv
#   3. Instala subliminal y sus dependencias de Python (babelfish, guessit, etc.)
#   4. Instala el proveedor Subdivx (https://subdivx.com/) para subtítulos en español
#   5. Instala la aplicación, el lanzador ~/.local/bin/subliminal-gui, el icono
#      y la entrada del menú de aplicaciones
#   6. Instala las acciones de Nemo (clic derecho sobre una película):
#        · Traducir al español (subtítulos)      -> descarga subtítulos en español
#        · Traducir al inglés (subtítulos)       -> descarga subtítulos en inglés
#        · Subliminal: abrir para elegir idioma  -> abre la ventana con la película
#
# Uso:
#   ./install.sh [--no-nemo-restart]
#
set -euo pipefail

APP_NAME="Subliminal GUI"
APP_ID="subliminal-gui"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RESTART_NEMO=1

for arg in "$@"; do
    case "$arg" in
        --no-nemo-restart) RESTART_NEMO=0 ;;
        -h|--help) sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Opción desconocida: $arg" >&2; exit 2 ;;
    esac
done

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DATA_HOME/subliminal-gui"
VENV_DIR="$APP_DIR/venv"
BIN_DIR="$HOME/.local/bin"
LAUNCHER="$BIN_DIR/$APP_ID"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
APPS_DIR="$DATA_HOME/applications"
NEMO_DIR="$DATA_HOME/nemo/actions"

info()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
ok()    { printf '\033[1;32m ✓\033[0m %s\n' "$*"; }
warn()  { printf '\033[1;33m !\033[0m %s\n' "$*"; }
fail()  { printf '\033[1;31m ✗\033[0m %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------------------
# 0. Dependencias del script
# ---------------------------------------------------------------------------
command -v python3 >/dev/null || fail "No se encontró python3."
[ -f "$SRC_DIR/subliminal_gui.py" ] || fail "No se encontró $SRC_DIR/subliminal_gui.py"

# ---------------------------------------------------------------------------
# 1. Dependencias del sistema (apt)
# ---------------------------------------------------------------------------
info "Comprobando dependencias del sistema"

# Paquetes imprescindibles
APT_REQUIRED=(
    python3
    python3-venv
    python3-pip
    python3-gi
    gir1.2-gtk-3.0
    xdg-utils
)
# Opcionales: mejoran el reconocimiento de vídeos (no son imprescindibles)
APT_OPTIONAL=(
    mediainfo
    unrar-free
)

missing_apt() {
    local pkg
    for pkg in "$@"; do
        if command -v dpkg-query >/dev/null 2>&1; then
            dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q "install ok installed" || printf '%s\n' "$pkg"
        fi
    done
}

apt_install() {
    local pkgs=("$@") sudo_cmd=()
    if [ "$(id -u)" -ne 0 ]; then
        command -v sudo >/dev/null 2>&1 || return 1
        sudo -v >/dev/null 2>&1 || return 1
        sudo_cmd=(sudo)
    fi
    DEBIAN_FRONTEND=noninteractive "${sudo_cmd[@]}" apt-get install -y --no-install-recommends "${pkgs[@]}" >/dev/null 2>&1 \
        && return 0
    info "Actualizando la lista de paquetes e intentando de nuevo"
    "${sudo_cmd[@]}" apt-get update >/dev/null 2>&1 || true
    DEBIAN_FRONTEND=noninteractive "${sudo_cmd[@]}" apt-get install -y --no-install-recommends "${pkgs[@]}"
}

if command -v dpkg-query >/dev/null 2>&1; then
    mapfile -t missing_req < <(missing_apt "${APT_REQUIRED[@]}")
    mapfile -t missing_opt < <(missing_apt "${APT_OPTIONAL[@]}")
else
    missing_req=()
    missing_opt=()
    warn "No se detectó dpkg/apt; se asume que las dependencias están instaladas."
fi

if [ "${#missing_req[@]}" -gt 0 ]; then
    info "Instalando dependencias del sistema: ${missing_req[*]}"
    command -v apt-get >/dev/null 2>&1 || fail "Instala manualmente estos paquetes: ${missing_req[*]}"
    apt_install "${missing_req[@]}" \
        || fail "No se pudieron instalar: ${missing_req[*]}. Ejecuta: sudo apt install ${missing_req[*]}"
    ok "Dependencias del sistema instaladas"
else
    ok "Dependencias del sistema ya presentes"
fi

if [ "${#missing_opt[@]}" -gt 0 ]; then
    info "Instalando extras recomendados: ${missing_opt[*]}"
    if apt_install "${missing_opt[@]}"; then
        ok "Extras instalados"
    else
        warn "No se pudo instalar ${missing_opt[*]} (opcional); se continúa sin ello."
        warn "Puedes instalarlo luego con: sudo apt install ${missing_opt[*]}"
    fi
fi

# Verificar que GTK3 + PyGObject funcionan con el python3 del sistema
if ! python3 - <<'PY'
import sys
try:
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk  # noqa: F401
except Exception as exc:
    print(f"  {exc}", file=sys.stderr)
    sys.exit(1)
PY
then
    fail "PyGObject/GTK3 no funcionan. Prueba: sudo apt install python3-gi gir1.2-gtk-3.0"
fi
ok "Python $(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:3])))') + GTK3 operativos"

# ---------------------------------------------------------------------------
# 2. Entorno virtual con acceso a PyGObject del sistema
# ---------------------------------------------------------------------------
info "Preparando entorno virtual en $VENV_DIR"
mkdir -p "$APP_DIR"

if [ ! -x "$VENV_DIR/bin/python" ]; then
    # --system-site-packages permite reutilizar python3-gi (GTK) del sistema
    python3 -m venv --system-site-packages "$VENV_DIR" \
        || fail "No se pudo crear el entorno virtual (¿falta python3-venv?)"
fi

"$VENV_DIR/bin/python" -m pip install --quiet --upgrade pip
info "Instalando subliminal y sus dependencias de Python (puede tardar un poco)"
"$VENV_DIR/bin/python" -m pip install --quiet --upgrade subliminal

# Proveedor Subdivx (https://subdivx.com/): subtítulos en español.
PROVIDER_DIR="$SRC_DIR/provider"
SUBDIVX_PKG_OK=0
if [ -d "$PROVIDER_DIR/subliminal_subdivx" ]; then
    info "Instalando el proveedor Subdivx (subdivx.com)"
    if "$VENV_DIR/bin/python" -m pip install --quiet --upgrade "$PROVIDER_DIR"; then
        SUBDIVX_PKG_OK=1
        ok "Proveedor Subdivx instalado en el entorno virtual"
    else
        warn "No se pudo instalar el paquete del proveedor Subdivx con pip."
        warn "Se usará la copia incluida junto a la aplicación (solo para la GUI)."
    fi
else
    warn "No se encontró $PROVIDER_DIR/subliminal_subdivx; se continúa sin Subdivx."
fi

"$VENV_DIR/bin/python" - <<'PY' || fail "La instalación de subliminal no quedó funcional"
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: F401
import subliminal
from subliminal.extensions import get_default_providers
providers = get_default_providers()
assert providers, "No hay proveedores de subtítulos"
print(f" ✓ subliminal {subliminal.__version__} · GTK {Gtk.get_major_version()}.{Gtk.get_minor_version()} · {len(providers)} proveedores")
PY

# ---------------------------------------------------------------------------
# 3. Aplicación y lanzador
# ---------------------------------------------------------------------------
info "Instalando la aplicación"
install -m 644 "$SRC_DIR/subliminal_gui.py" "$APP_DIR/subliminal_gui.py"

# Copia del proveedor junto a la app: permite cargarlo aunque el entry point
# del paquete no esté registrado (por ejemplo si se reinstaló el venv a mano).
if [ -d "$PROVIDER_DIR/subliminal_subdivx" ]; then
    rm -rf "$APP_DIR/provider"
    mkdir -p "$APP_DIR/provider"
    cp -R "$PROVIDER_DIR/subliminal_subdivx" "$APP_DIR/provider/"
    find "$APP_DIR/provider" -type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true
fi
# Si pip no pudo registrar el proveedor, se limpia la caché de entry points de
# stevedore para que la app lo descubra al registrar la copia incluida.
if [ "$SUBDIVX_PKG_OK" -eq 0 ] && command -v rm >/dev/null 2>&1; then
    rm -f "${XDG_CACHE_HOME:-$HOME/.cache}/python-entrypoints/"* 2>/dev/null || true
fi

mkdir -p "$BIN_DIR"
cat > "$LAUNCHER" <<EOF
#!/bin/sh
# Lanzador de $APP_NAME (generado por install.sh)
exec "$VENV_DIR/bin/python" "$APP_DIR/subliminal_gui.py" "\$@"
EOF
chmod 755 "$LAUNCHER"
ok "Lanzador: $LAUNCHER"

# ---------------------------------------------------------------------------
# 4. Icono y entrada de menú
# ---------------------------------------------------------------------------
info "Instalando icono y entrada de menú"
mkdir -p "$ICON_DIR" "$APPS_DIR"
install -m 644 "$SRC_DIR/data/subliminal-gui.svg" "$ICON_DIR/subliminal-gui.svg"

cat > "$APPS_DIR/subliminal-gui.desktop" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=Subliminal GUI
GenericName=Descargador de subtítulos
Comment=Busca y descarga subtítulos para tus vídeos con subliminal
Exec=$LAUNCHER %F
Icon=subliminal-gui
Terminal=false
Categories=AudioVideo;Video;Utility;
Keywords=subtitulos;subtitles;srt;subliminal;traducir;traduccion;
StartupNotify=true
Actions=search;

[Desktop Action search]
Name=Buscar subtítulos (sin descargar)
Exec=$LAUNCHER --search %F
EOF
chmod 644 "$APPS_DIR/subliminal-gui.desktop"

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true
ok "Entrada de menú instalada"

# ---------------------------------------------------------------------------
# 5. Acciones de Nemo (clic derecho)
# ---------------------------------------------------------------------------
info "Instalando acciones de Nemo"
mkdir -p "$NEMO_DIR"

# Extensiones de vídeo reconocidas + "dir" (carpetas)
NEMO_EXTS="mp4;mkv;avi;mov;m4v;webm;wmv;flv;ts;m2ts;mpg;mpeg;vob;ogv;ogm;divx;rmvb;3gp;mts;asf;dir;"

write_action() {
    local file="$1" name="$2" comment="$3" exec_args="$4"
    cat > "$NEMO_DIR/$file" <<EOF
[Nemo Action]
Active=true
Name=$name
Comment=$comment
Exec=$LAUNCHER $exec_args
Icon-Name=subliminal-gui
Selection=any
Extensions=$NEMO_EXTS
Quote=double
Terminal=false
EOF
}

# Clic derecho → Traducir al español (descarga subtítulos en español)
write_action "subliminal-gui-traducir-es.nemo_action" \
    "Traducir al español (subtítulos)" \
    "Busca y descarga subtítulos en español para esta película con Subliminal (no es traducción automática)" \
    "--lang es --download %F"

# Clic derecho → Traducir al inglés
write_action "subliminal-gui-traducir-en.nemo_action" \
    "Traducir al inglés (subtítulos)" \
    "Busca y descarga subtítulos en inglés para esta película con Subliminal" \
    "--lang en --download %F"

# Clic derecho → abrir la GUI con la película cargada para elegir idioma
write_action "subliminal-gui-open.nemo_action" \
    "Subliminal: elegir idioma de subtítulos" \
    "Abre Subliminal GUI con la película seleccionada para elegir el idioma" \
    "%F"

ok "3 acciones instaladas en $NEMO_DIR"
ok "  · Traducir al español (subtítulos)"
ok "  · Traducir al inglés (subtítulos)"
ok "  · Subliminal: elegir idioma de subtítulos"

# ---------------------------------------------------------------------------
# 6. Comprobación final
# ---------------------------------------------------------------------------
info "Comprobando la instalación"
"$VENV_DIR/bin/python" -c "import ast; ast.parse(open('$APP_DIR/subliminal_gui.py', encoding='utf-8').read())" \
    || fail "El archivo instalado no es Python válido."
"$LAUNCHER" --version >/dev/null || fail "El lanzador no responde."

# El proveedor Subdivx debe quedar disponible en la app (paquete instalado o copia local)
python3 - "$APP_DIR" "$VENV_DIR/bin/python" <<'PY' || fail "El proveedor Subdivx no quedó disponible"
import subprocess, sys
app_dir, venv_python = sys.argv[1], sys.argv[2]
code = f"""
import sys
sys.path.insert(0, {app_dir!r})
import subliminal_gui
assert subliminal_gui.ensure_bundled_providers(), "subdivx no está registrado"
assert "subdivx" in subliminal_gui.available_providers(), "subdivx no aparece en la lista"
print(" ✓ proveedor Subdivx (subdivx.com) disponible")
"""
raise SystemExit(subprocess.call([venv_python, "-c", code]))
PY
ok "Proveedor Subdivx verificado"

# Subdivx suele entregar los subtítulos en archivos .rar
if command -v unrar >/dev/null 2>&1 || command -v unrar-free >/dev/null 2>&1 \
    || command -v 7z >/dev/null 2>&1 || command -v 7za >/dev/null 2>&1 \
    || command -v bsdtar >/dev/null 2>&1; then
    ok "Extractor de RAR disponible para los subtítulos de Subdivx"
else
    warn "No hay extractor de RAR (unrar, unrar-free, 7z o bsdtar)."
    warn "Subdivx descarga los subtítulos en .rar; instala uno con:"
    warn "  sudo apt install unrar-free   (o p7zip-full)"
fi

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) warn "$BIN_DIR no está en tu PATH; usa el menú de aplicaciones o la ruta completa $LAUNCHER" ;;
esac

# Reiniciar Nemo para que cargue las acciones nuevas
if [ "$RESTART_NEMO" -eq 1 ] && pgrep -x nemo >/dev/null 2>&1; then
    info "Reiniciando Nemo para activar el menú contextual"
    nemo -q >/dev/null 2>&1 || true
    sleep 1
fi

echo
ok "$APP_NAME instalado correctamente."
echo
echo "Cómo usarlo:"
echo "  · Clic derecho en una película (Nemo) → «Traducir al español (subtítulos)»"
echo "  · Menú de aplicaciones → Subliminal GUI"
echo "  · Terminal:  $LAUNCHER --lang es ruta/de/la/pelicula.mp4"
echo
echo "Proveedor Subdivx (subdivx.com) incluido: casilla «Incluir Subdivx» en"
echo "la pestaña Opciones. Si Cloudflare lo bloquea, consulta el README."
echo
echo "Nota: Subliminal descarga subtítulos ya existentes en el idioma elegido;"
echo "      no traduce el texto automáticamente."
echo "Si el menú contextual no aparece, reinicia Nemo:  nemo -q"
echo
