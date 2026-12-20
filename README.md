# Subliminal GUI para Linux Mint (Nemo)

Interfaz gráfica en GTK3 sobre [`subliminal`](https://github.com/Diaoul/subliminal) para buscar y
descargar subtítulos de películas y series. Incluye acciones para el menú contextual de **Nemo**:
clic derecho sobre una película → **«Traducir al español (subtítulos)»**.

> **Nota sobre «traducir»**: Subliminal no traduce texto automáticamente; busca y descarga
> subtítulos que ya existen en el idioma elegido (español, inglés, etc.). La acción «Traducir al
> español» descarga el subtítulo en español para la película seleccionada.

![Captura de Subliminal GUI](docs/screenshot.png)

## Instalación (un solo paso)

```bash
git clone https://github.com/shary-hh/subliminal-gui.git
cd subliminal-gui
./install.sh
```

El instalador se encarga de todo:

1. Instala con `apt` las dependencias que falten:
   `python3-venv`, `python3-pip`, `python3-gi`, `gir1.2-gtk-3.0`, `xdg-utils`
   (y `mediainfo` y `unrar-free` como extras recomendados; `unrar-free` o `7z` permiten
   extraer los subtítulos `.rar` que sirve Subdivx; también funciona con `unrar` o `bsdtar`).
2. Crea un entorno virtual aislado en `~/.local/share/subliminal-gui/venv`
   (con acceso a PyGObject del sistema para poder usar GTK).
3. Instala `subliminal` y sus dependencias de Python desde PyPI.
4. Instala el proveedor **Subdivx** (`provider/`, fuente <https://subdivx.com/>) en el venv
   para poder buscar y descargar subtítulos en español desde Subdivx.
5. Instala la app, el lanzador `~/.local/bin/subliminal-gui`, el icono y la entrada del menú
   de aplicaciones.
6. Instala 3 acciones de Nemo en `~/.local/share/nemo/actions/`.
7. Reinicia Nemo (`nemo -q`) si está abierto, para activar el menú contextual.

Opciones: `./install.sh --no-nemo-restart` evita cerrar Nemo al terminar.

Requisitos: Linux Mint (Cinnamon/Nemo). En otras distros con GTK3 y Nemo es igualmente válido
(el paso de `apt` solo se aplica en Debian/Ubuntu/Mint).

## Uso desde Nemo

Clic derecho sobre una **película** (o una **carpeta** de películas):

| Opción del menú | Qué hace |
| --- | --- |
| **Traducir al español (subtítulos)** | Abre la ventana y descarga automáticamente subtítulos en español. |
| **Traducir al inglés (subtítulos)** | Igual, pero en inglés. |
| **Subliminal: elegir idioma de subtítulos** | Abre la ventana con la película cargada para elegir otros idiomas u opciones. |

Los subtítulos se guardan junto al vídeo con el nombre
`Pelicula.2010.1080p.BluRay.x264-GROUP.es.srt` (un archivo por idioma).

Funciona con archivos de vídeo (`.mp4`, `.mkv`, `.avi`, `.mov`, `.m4v`, `.webm`, `.wmv`, `.flv`,
`.ts`, `.m2ts`, `.mpg`, `.mpeg`, `.vob`, `.ogv`, `.divx`, `.rmvb`, `.3gp`, …) y con carpetas.

## Uso de la ventana

1. **Vídeos**: añade archivos o carpetas con los botones o arrástralos a la ventana. Cada vez
   que añades películas nuevas se **limpia la lista anterior** (y los resultados de búsquedas
   previas) para no mezclar títulos; si seleccionas varios archivos a la vez se añaden todos.
   También se pueden quitar seleccionándolos y pulsando `Supr` o «Quitar». **«Limpiar»** pide
   confirmación antes de vaciar la lista y los resultados (no borra archivos).
   Si la app ya está abierta y lanzas otra película desde Nemo (clic derecho), la ventana se
   reutiliza, se limpia el historial y se carga la película nueva.
2. **Idiomas**: pulsa uno o varios botones (Español, Español ES, Latinoamérica, Inglés, …) o
   escribe códigos IETF en «Otros» separados por comas (`pt-BR, da, no`, `es-419`, etc.).
   También se aceptan alias como `latino`, `inglés`, `castellano`.
3. Pulsa **Descargar subtítulos** y mira el progreso y el registro.

La interfaz sigue el tema claro u oscuro del escritorio, muestra estados vacíos en las listas y
en el registro, y adapta los colores del registro para mantener el contraste. Atajos de teclado:
`Ctrl+O` añadir vídeos, `Ctrl+Mayús+O` añadir carpeta, `Ctrl+Intro` descargar, `Ctrl+F` buscar,
`Supr` quitar seleccionados, `F1` ayuda y `Ctrl+Q` cerrar. El registro muestra la hora de cada
mensaje, el estado final se colorea (verde/amarillo/rojo) y las pestañas cambian solas: a
**Resultados** al buscar y a **Registro** al descargar.

### Buscar y elegir a mano

El botón **Buscar** consulta los proveedores sin descargar nada y rellena la pestaña
**Resultados** con el vídeo, idioma, proveedor, puntuación, si es un subtítulo para sordos (HI)
y una **descripción** del resultado para distinguir versiones. Selecciona una o varias filas y
pulsa **Descargar seleccionados** (o haz doble clic en una fila para descargarla directamente).

**Buscar** consulta siempre los proveedores, aunque el vídeo ya tenga un subtítulo en ese
idioma: así puedes ver otras versiones disponibles (p. ej. latino frente a España). Al pulsar
**Descargar subtítulos**, en cambio, los vídeos que ya tienen el idioma pedido se omiten salvo
que marques «Sobrescribir».

### Opciones avanzadas (pestaña «Opciones»)

Los ajustes avanzados están en la pestaña **Opciones** (también accesible desde el menú
☰ → «Opciones avanzadas»), separados del registro y de los resultados para que la ventana
no se desborde.

- **Proveedores**: lista separada por comas; vacío = todos los disponibles
  (`addic7ed`, `gestdown`, `napiprojekt`, `opensubtitles`, `podnapisi`, `subdivx`, `subtis`,
  `subtitulamos`, `tvsubtitles`). `opensubtitlescom` (OpenSubtitles.com) no se ofrece por
  defecto porque requiere cuenta y sin ella es lento y devuelve resultados poco fiables; en su
  lugar está `opensubtitles` (OpenSubtitles.org), que funciona sin cuenta. El botón
  **«Elegir proveedores…»** abre
  una lista con casillas y una descripción de cada uno (incluido **subdivx**), sin necesidad de
  recordar los nombres. La casilla de Subdivx de esa lista y la de **«Incluir Subdivx»** se
  mantienen sincronizadas.
- **Incluir Subdivx (subtítulos en español · subdivx.com)**: casilla marcada por defecto.
  Añade el proveedor `subdivx` a los que escribas en la lista (o a todos si la dejas vacía).
  Desmárcala para excluir Subdivx; por ejemplo, si solo quieres proveedores internacionales.
  Para usar **únicamente** Subdivx escribe `subdivx` en Proveedores.
- **Puntuación mínima** (0–100 %): descarta coincidencias malas.
- **Categoría**: cuál prefieres o si quieres excluir subtítulos para sordos (HI) o «solo
  extranjeros».
- **Evitar FPS distinto**, **un solo subtítulo por vídeo**, **sobrescribir existentes**.
- **Carpeta de salida** distinta de la del vídeo, **formato** (srt/ass/vtt) y **codificación**
  (p. ej. `utf-8`).
- **Hilos simultáneos** para ir más rápido.

La configuración se guarda en `~/.config/subliminal-gui/settings.json` y la caché de
proveedores en `~/.cache/subliminal-gui/`.

> Consejo: el nombre del archivo debe ser reconocible (título, año y, en series,
> `TemporadaEpisodio`, p. ej. `The.Big.Bang.Theory.S05E18.HDTV.x264-LOL.mp4`) para que las
> búsquedas acierten. Si un vídeo ya tiene un subtítulo externo (`.srt`, `.ass`, …) junto a él
> en el idioma pedido, se omite salvo que marques «Sobrescribir». Los subtítulos
> **incrustados dentro del vídeo** (pistas embebidas en el `.mkv`) no impiden la descarga de
> un subtítulo externo. Funciona igual en discos externos (exFAT, NTFS, etc.).

## Proveedor Subdivx (subdivx.com)

[Subdivx](https://subdivx.com/) es un sitio de subtítulos centrado en español. El proyecto
incluye el proveedor `subdivx` en `provider/` (paquete `subliminal-subdivx`), que `install.sh`
instala en el venv y registra en `subliminal`; la app también lo carga desde la copia incluida
junto a la aplicación si hiciera falta.

- En la ventana: pestaña **Opciones** → deja marcada **«Incluir Subdivx»** o escribe `subdivx`
  en Proveedores para usar solo ese proveedor.
- En la CLI de subliminal dentro del venv:
  `~/.local/share/subliminal-gui/venv/bin/subliminal download -p subdivx -l es pelicula.mp4`.

Subdivx está detrás de **Cloudflare**. Si el sitio muestra un desafío anti-bots (HTTP 403), el
proveedor no puede resolverlo por sí solo y la app avisa con «Subdivx (subdivx.com) no respondió».
La forma más fácil de reutilizar la sesión de tu navegador es desde la propia app: pestaña
**Opciones** → botón **«Configurar cookie…»** (o menú ☰ → «Configurar Subdivx (cookie)…»):

1. Abre <https://subdivx.com/> en Firefox y supera la verificación.
2. En el diálogo pulsa **«Importar desde Firefox»**. La app lee automáticamente solo las
   cookies de `subdivx.com` del perfil de Firefox activo (también funciona con Firefox de
   Snap o Flatpak), deduce el `User-Agent` de la versión de Firefox instalada y rellena ambos
   campos. Al abrir el diálogo sin una cookie válida guardada, lo intenta ya sola.
3. Pulsa **«Probar conexión»** y, si responde bien, **«Guardar»**. La app lo guarda en
   `~/.config/subliminal-gui/subdivx_cookie.txt` y
   `~/.config/subliminal-gui/subdivx_user_agent.txt` y lo aplica al momento.

Alternativa manual: **F12** → **Red** (Network) → **F5** → clic derecho en la petición del
documento `subdivx.com` → **Copiar → Copiar como cURL**, y pega todo en **«Cookie o cURL»**;
la app extrae cookie y `User-Agent`. También acepta `cf_clearance=...; sdx=...`, una cabecera
`Cookie: ...` o un bloque de cabeceras.

También puedes escribir esos archivos a mano o usar las variables de entorno `SUBDIVX_COOKIE`
y `SUBDIVX_USER_AGENT`. La cookie caduca; si vuelve a fallar, repite los pasos. Esta
limitación es del sitio, no del instalador ni de la app.

Además, antes de cada búsqueda o descarga con Subdivx la app comprueba la cookie guardada; si
Cloudflare la rechaza, **intenta renovarla automáticamente desde Firefox** (solo cookies de
`subdivx.com`) y lo indica en el registro con «Cookie de Subdivx renovada automáticamente desde
Firefox». Si no hay una sesión de Firefox válida, muestra el aviso para configurarla a mano.

## Pruebas

Las dependencias de la app (`subliminal`, `babelfish`, etc.) viven en el venv de la app
(`~/.local/share/subliminal-gui/venv`). Puedes lanzar las pruebas de cualquiera de estas formas:

```bash
# Suite completa: unitarias + persistencia + funcionales locales (las "live" se omiten)
./run_tests.sh -q
python3 -m pytest -q              # también funciona: conftest reejecuta con el venv de la app
~/.local/share/subliminal-gui/venv/bin/python -m pytest -q

# Solo pruebas funcionales locales (sin red): motor real + guardado real de .srt
./tests/run_functional.sh

# Pruebas funcionales + en vivo (red real; las de Subdivx usan la cookie configurada)
./tests/run_functional.sh --live
```

Si usas `python3 -m pytest` (o `pytest`) con el Python del sistema, `tests/conftest.py`
detecta que faltan `subliminal`/`babelfish` y añade automáticamente el `site-packages` del venv
de la app a `sys.path`, así que las pruebas funcionan sin activar el venv. Si el venv no existe,
ejecuta antes `./install.sh`.

- **`tests/test_core.py` y `tests/test_subdivx.py`**: motor, configuración, CLI, proveedores
  simulados, proveedor Subdivx (AJAX/HTML, descarga directa, ZIP/RAR, Cloudflare, cookies y
  perfiles de Firefox), etc.
- **`tests/test_persistencia.py`**: persistencia de `settings.json` (todos los ajustes,
  Unicode, guardado atómico, archivo ausente/corrupto/vacío, JSON que no es objeto, claves
  parciales o desconocidas, tipos inválidos) y de la cookie/User-Agent de Subdivx entre
  reinicios (guardar, sobrescribir y borrar).
- **`tests/test_funcional.py`** (marcador `functional`): pruebas funcionales sin red con el
  motor real, escaneo real de vídeo, caché real, proveedor Subdivx (solo se simula su capa
  HTTP) y escritura real del `.srt` en disco. Cubren descarga, omisión si ya existe `.srt`,
  «Buscar» sin omitir, «Sobrescribir» y pista cuando un solo proveedor no da resultados.
- **`tests/test_funcional_live.py`** (marcador `live`): pruebas en vivo contra OpenSubtitles
  y Subdivx con un vídeo de prueba temporal (`Inception`), sin tocar tus archivos. Se omiten
  salvo que se pase `--live` (o `SUBLIMINAL_LIVE_TESTS=1`).
- `./tests/run_functional.sh` elige automáticamente el Python del venv de la app y admite
  opciones extra de pytest (p. ej. `./tests/run_functional.sh --live -k subdivx`).

## Uso desde terminal

```bash
# Abrir la ventana con una película
subliminal-gui /ruta/a/la/pelicula.mkv

# Descargar directamente subtítulos en español (sin tocar la interfaz)
subliminal-gui --lang es --download /ruta/a/la/pelicula.mkv

# Varios idiomas de una vez
subliminal-gui --lang es --lang en --download /ruta/a/carpeta_de_peliculas

# Solo buscar y ver resultados
subliminal-gui --search /ruta/a/la/pelicula.mkv

# Sobrescribir subtítulos existentes
subliminal-gui --lang es --force --download /ruta/a/la/pelicula.mkv
```

Si `~/.local/bin` no está en tu `PATH`, usa la ruta completa `~/.local/bin/subliminal-gui` o el
menú de aplicaciones.

## Desinstalación

```bash
./uninstall.sh           # quita app, lanzador, icono, entrada de menú y acciones de Nemo
./uninstall.sh --purge   # además borra configuración y caché
```

## Estructura del proyecto

```
subliminal_gui.py            Aplicación GTK3 + motor de búsqueda/descarga
install.sh                   Instalador completo (dependencias + app + Subdivx + Nemo)
uninstall.sh                 Desinstalador
run_tests.sh                 Ejecuta toda la suite de pruebas con el venv de la app
data/subliminal-gui.svg      Icono
docs/screenshot.png          Captura de la interfaz
provider/                    Proveedor Subdivx para subliminal (subliminal-subdivx)
tests/                       Pruebas de pytest (unitarias, funcionales y en vivo)
tests/run_functional.sh      Script para ejecutar las pruebas funcionales
LICENSE                      Licencia MIT
```

## Créditos y licencia

- Hecho sobre [`subliminal`](https://github.com/Diaoul/subliminal) de Diaoul (MIT).
- Proveedor de [Subdivx](https://subdivx.com/) incluido en `provider/`.
- Código de este proyecto bajo licencia [MIT](LICENSE).

## Registro de problemas

- **No aparece el menú contextual**: reinicia Nemo con `nemo -q` y vuelve a abrir la carpeta.
  Comprueba que existan los archivos en `~/.local/share/nemo/actions/`.
- **«Proveedores que fallaron o no respondieron»**: algún proveedor bloquea o limita peticiones;
  la app sigue usando los demás. Si todos fallan, revisa tu conexión e inténtalo más tarde o
  cambia la lista de proveedores en la pestaña Opciones.
- **Subdivx no da resultados y aparece «no respondió» / Cloudflare**: Subdivx exige superar su
  verificación anti-bots. Copia la cookie de tu navegador en
  `~/.config/subliminal-gui/subdivx_cookie.txt` o en `SUBDIVX_COOKIE` (ver
  [Proveedor Subdivx](#proveedor-subdivx-subdivxcom)). Mientras tanto puedes desmarcar la
  casilla de Subdivx y usar los demás proveedores.
- **«Sin subtítulos» con un solo proveedor**: si buscas solo en Subdivx y la película o
  documental no está allí, añade `opensubtitles` en **Opciones → «Elegir proveedores…»** (o
  escribe `opensubtitles, subdivx` en Proveedores). El registro te lo recuerda cuando no hay
  resultados.
- **`opensubtitlescom` no descarga**: ese proveedor requiere usuario y contraseña, por eso la
  app no lo ofrece por defecto; `opensubtitles` (OpenSubtitles.org) sí funciona sin cuenta.
- **«No se pudo extraer el subtítulo del archivo RAR»**: Subdivx sirve muchos subtítulos
  dentro de un `.rar`. Instala una herramienta de extracción: `sudo apt install unrar-free`
  (o `p7zip-full`, o `unrar`); la app usa automáticamente `unrar`, `7z`, `7za` o `bsdtar`.
- **El registro dice «ya tiene todos los idiomas pedidos» y no descarga**: antes se contaban
  como existentes los subtítulos incrustados en el vídeo; ya no. Si ocurre con un `.srt`
  externo junto al vídeo, marca «Sobrescribir» o mueve ese archivo.
- **Subtítulos con caracteres raros**: en la pestaña Opciones elige codificación `utf-8`.
- **Error de permisos al instalar**: el instalador necesita `sudo` solo para instalar paquetes
  del sistema con `apt`; el resto se instala en tu carpeta personal.
