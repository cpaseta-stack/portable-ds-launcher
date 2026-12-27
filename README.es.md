# Portable DS Launcher

**Español** | [English](README.md)

Lanzador CLI/TUI portable sin dependencias externas y sincronizador multiplataforma de partidas para Nintendo DS (DeSmuME) y Game Boy Advance (mGBA) en una tarjeta microSD, USB o carpeta local.

> **Aviso legal:** Este repositorio contiene **únicamente** el código Python del lanzador, scripts envoltorios, documentación y datos sintéticos para pruebas. **No** incluye, enlaza ni redistribuye ROMs, BIOS, firmware, partidas guardadas, cheats ni binarios de emuladores de terceros. El usuario debe aportar sus propios archivos obtenidos legalmente y los emuladores externos.

## Características

- **Cero dependencias externas de ejecución:** únicamente biblioteca estándar de Python 3.10+.
- **Estructura portable** (`01_ROMS/`, `02_SAVES/`, `03_STATES/`, `06_DESMUME_HOME/`, `06_CHEATS/`).
- **Diseño de aislamiento y sincronización multiplataforma:**
  - **Linux (DeSmuME GTK):** aísla el proceso hijo mediante `XDG_CONFIG_HOME=<root>/06_DESMUME_HOME`, copia binarios sin `+x` (p. ej. `vfat`/`noexec`) a un directorio temporal ejecutable y sincroniza `.dsv` / `.ds0`–`.ds9` al cerrar.
  - **Windows (DeSmuME):** actualiza `[PathSettings]` en `desmume.ini` (UTF-8 con BOM) junto al ejecutable y cierra el subárbol de procesos desde los hijos hacia el padre (`CreateToolhelp32Snapshot` + `taskkill /PID`).
  - **macOS (DeSmuME Cocoa):** sincroniza `.dsv` / `.ds0`–`.ds9` junto a la ROM antes de lanzar y de vuelta al cerrar.
  - **GBA (mGBA):** enlaza (o copia) cada ROM a `02_SAVES/<slug>/save.gba` para aislar `save.sav` en `02_SAVES/<slug>/`, y enlaza cheats compatibles desde `06_CHEATS/<slug>/`.
- **Migración automática de partidas legadas** desde `01_ROMS/` y `App/DeSmuME/Battery/` (prevalece el `mtime` más reciente).
- **Slugs determinísticos** con sufijo CRC16 (`__XXXX`) ante colisiones de título limpio.
- **Cierre seguro en Linux:** usa `killpg` sobre el grupo del proceso hijo más un barrido acotado en `/proc` identificado por un token único `MICRODS_SESSION_ID` por sesión, excluyendo procesos ancestros y binarios del sistema.
- **Submenú opcional de energía en Linux** mediante `powerprofilesctl` (`balanced`, `performance`, `power-saver`) sin `sudo`.
- **Rutas de emuladores configurables** sin tocar código vía `MICRODS_DESMUME` y `MICRODS_MGBA`.

## Plataformas probadas y limitaciones

| Plataforma | Estado en `0.1.1` | Notas |
| --- | --- | --- |
| **Windows 11 (`x86_64`), Python 3.12.10** | **Probada y verificada (sintética)** | Pruebas unitarias, integración, wrapper `DS_CARD.bat`, `desmume.ini` UTF-8 BOM y E2E de cierre de subárbolo Win32 con stubs sintéticos; emuladores reales no probados. |
| **Linux Mint 22.3 (`x86_64`), Python 3.12.3** | **Verificada en `0.1.0`; `0.1.1` pendiente de reproducción en Liris** | Pruebas unitarias, integración y E2E con procesos reales y stubs sintéticos acreditadas en `v0.1.0`. |
| **Ubuntu 24.04 / Windows Server 2022, Python 3.12** | **CI configurado** | GitHub Actions ejecuta pruebas unitarias, integración, E2E y smoke checks en ambos SO (`ubuntu-24.04`, `windows-2022`). |
| **macOS** | **Rutas de código conservadas, no probada nativamente** | Validar con sus builds locales de DeSmuME/mGBA antes de depender de la sincronización. |

Limitaciones adicionales:
- Probado con ejecutables stub sintéticos; el comportamiento con builds futuras o personalizadas de DeSmuME / mGBA puede variar (ver [docs/portable-saves.md](docs/portable-saves.md)).
- Los archivos `.dst` ("Save state as…") no se sincronizan automáticamente.
- `powerprofilesctl` es opcional y exclusivo de Linux.

## Requisitos externos

- **Python** `>=3.10` (sin paquetes de terceros en ejecución).
- **DeSmuME** (para `.nds`, aportado por el usuario — GPL-2.0) en:
  - Linux: `04_LINUX/desmume/desmume`
  - Windows: `03_WINDOWS/desmume/DeSmuMEPortable.exe`
  - macOS: `05_MACOS/desmume/DeSmuME.app/Contents/MacOS/DeSmuME`
- **mGBA** (para `.gba`, aportado por el usuario — MPL-2.0) en:
  - Linux: `04_LINUX/mgba/mGBA-0.10.5-appimage-x64.appimage`
  - Windows: `03_WINDOWS/mgba/mgba.exe`
  - macOS: `05_MACOS/mgba/mGBA.app/Contents/MacOS/mGBA`
- O bien sobreescribir cualquiera de las rutas con `MICRODS_DESMUME` / `MICRODS_MGBA`.

## Instalación

Desde un wheel local o el repositorio:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --no-deps .
```

Con herramientas de prueba y empaquetado fijadas:

```bash
python -m pip install -r requirements-dev.txt
python -m pip install --no-deps .
```

## Uso

```bash
# Mostrar versión
portable-ds-launcher --version

# Ejecutar indicando la raíz de la carpeta/tarjeta portable
portable-ds-launcher --root /ruta/al/kit-portable

# O mediante variable de entorno
MICRODS_ROOT=/ruta/al/kit-portable portable-ds-launcher

# O como módulo
python3 -m portable_ds_launcher --root /ruta/al/kit-portable

# Sobreescribir ejecutables externos
MICRODS_DESMUME=/usr/bin/desmume-cli MICRODS_MGBA=/ruta/a/mGBA.AppImage \
  portable-ds-launcher --root /ruta/al/kit-portable
```

Los scripts envoltorios (`DS_CARD.sh`, `DS_CARD.bat`, `DS_CARD.command`) se encuentran en `wrappers/`. También se puede copiar `src/portable_ds_launcher/launcher.py` de forma independiente a una unidad extraíble; al ejecutarlo directamente (`python3 launcher.py`), usa su carpeta contenedora como raíz.

### Demo sintética rápida (sin ROMs ni emuladores reales)

```bash
python3 examples/create_synthetic_card.py /tmp/pdl-demo --non-executable
portable-ds-launcher --root /tmp/pdl-demo
```

Crea archivos `.nds`/`.gba` de relleno y stubs Python inofensivos que simulan el guardado en Linux para probar todos los menús de forma segura.

## Pruebas

```bash
pytest -v
```

Por separado:

```bash
pytest -v -m "not e2e"
pytest -v -m e2e
```

## Documentación

- [Arquitectura de guardado portable (`docs/portable-saves.md`)](docs/portable-saves.md)
- [Registro de cambios (`CHANGELOG.md`)](CHANGELOG.md)

## Autoría y reconocimientos

- **Autor original:** Carlos Paseta.
- **Asistencia en preparación:** Empaquetado, argumentos de raíz/CLI configurables, endurecimiento del barrido de remanentes en Linux, validación de ROM existente, fixtures sintéticos, suite automatizada y E2E, workflow CI y documentación bilingüe asistidos por Google Antigravity (Gemini) bajo revisión y supervisión de Carlos Paseta.

## Licencia

Licencia propuesta: **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)** — ver [LICENSE](LICENSE) y [NOTICE](NOTICE). *(Los emuladores externos DeSmuME y mGBA son programas independientes no incluidos ni enlazados en este repositorio.)*
