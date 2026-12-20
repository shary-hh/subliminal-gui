# subliminal-subdivx

Proveedor no oficial de [Subdivx](https://subdivx.com/) para
[subliminal](https://github.com/Diaoul/subliminal). Aporta el proveedor `subdivx`
(subtítulos en español) a la biblioteca y a la CLI.

## Instalación

```bash
pip install ./provider
# o, dentro del venv de la app:
~/.local/share/subliminal-gui/venv/bin/pip install ./provider
```

El instalador principal (`./install.sh` del proyecto) ya lo hace por ti.

## Uso

```bash
subliminal download -p subdivx -l es Pelicula.2010.1080p.mp4
```

En Subliminal GUI aparece como casilla **«Incluir Subdivx (subtítulos en español · subdivx.com)»**
en la pestaña Opciones (marcada por defecto), o escribiendo `subdivx` en la lista de proveedores.

## Descarga

La descarga usa la API actual de Subdivx (`descargar.php?f=1&id=<id>`), que suele entregar el
subtítulo dentro de un archivo `.rar` o `.zip`. Para los `.rar` el proveedor extrae el primer
subtítulo con la primera herramienta disponible: `unrar`, `7z`, `7za` o `bsdtar`
(en Linux Mint: `sudo apt install unrar-free` o `p7zip-full`).

## Cloudflare

Subdivx está detrás de Cloudflare y puede responder con una verificación anti-bots
(HTTP 403). El proveedor lo detecta y avisa. Si abres `https://subdivx.com/` en tu
navegador y superas la verificación, puedes reutilizar tu sesión copiando la cabecera
`Cookie` en un archivo o variable de entorno:

```bash
mkdir -p ~/.config/subliminal-gui
printf '%s\n' 'cf_clearance=...; sdx=...' > ~/.config/subliminal-gui/subdivx_cookie.txt
# opcional, el User-Agent del navegador
printf '%s\n' 'Mozilla/5.0 ...' > ~/.config/subliminal-gui/subdivx_user_agent.txt
```

También se aceptan las variables `SUBDIVX_COOKIE` y `SUBDIVX_USER_AGENT`, o los argumentos
`cookie`, `user_agent` y `timeout` al instanciar el proveedor. La URL base se puede cambiar con
`SUBDIVX_URL` (por defecto `https://subdivx.com/`).
