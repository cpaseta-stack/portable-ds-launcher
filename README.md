# Portable DS Launcher

[Español](README.es.md) | **English**

Zero-dependency portable CLI/TUI launcher and cross-platform save synchronizer for Nintendo DS (DeSmuME) and Game Boy Advance (mGBA) games stored on a removable microSD card, USB drive, or local directory.

> **Legal notice:** This repository contains **only** the Python launcher source code, portable wrapper scripts, documentation, and synthetic test fixtures. It does **not** include, link to, or redistribute any ROMs, BIOS files, firmware, game saves, cheats, or third-party emulator binaries. You must supply your own lawfully obtained files and external emulators.

## Features

- **Zero external runtime dependencies** — pure Python 3.10+ standard library.
- **Portable directory layout** (`01_ROMS/`, `02_SAVES/`, `03_STATES/`, `06_DESMUME_HOME/`, `06_CHEATS/`).
- **Cross-platform save isolation & sync design:**
  - **Linux (DeSmuME GTK):** isolates child process via `XDG_CONFIG_HOME=<root>/06_DESMUME_HOME`, copies non-executable binaries (e.g., `vfat`/`noexec`) into a temporary executable directory, and syncs `.dsv` / `.ds0`–`.ds9` back on close.
  - **Windows (DeSmuME):** updates `[PathSettings]` in `desmume.ini` (UTF-8 BOM) beside the executable and terminates the spawned subtree bottom-up (`CreateToolhelp32Snapshot` + `taskkill /PID`).
  - **macOS (DeSmuME Cocoa):** syncs `.dsv` / `.ds0`–`.ds9` beside the ROM before launch and back after close.
  - **GBA (mGBA):** links (or copies) each ROM to `02_SAVES/<slug>/save.gba` so battery saves stay in `02_SAVES/<slug>/save.sav`, and links matching cheat files from `06_CHEATS/<slug>/`.
- **Automatic legacy save migration** from `01_ROMS/` and legacy Windows `App/DeSmuME/Battery/` (newest `mtime` wins).
- **Deterministic slugging** with CRC16 (`__XXXX`) collision disambiguation for display-name collisions.
- **Safe process cleanup on Linux:** uses process-group shutdown (`killpg`) plus a scoped `/proc` remnant sweep keyed to a unique per-session `MICRODS_SESSION_ID` token, never targeting ancestor processes or system executables.
- **Optional Linux power profile menu** via `powerprofilesctl` (`balanced`, `performance`, `power-saver`) without `sudo`.
- **Override emulator paths** without editing code via `MICRODS_DESMUME` and `MICRODS_MGBA`.

## Tested Platforms & Limitations

| Platform | Status in `0.1.1` | Notes |
| --- | --- | --- |
| **Windows 11 (`x86_64`), Python 3.12.10** | **Tested & verified (synthetic)** | Unit, integration, `DS_CARD.bat` wrapper, `desmume.ini` UTF-8 BOM, and Win32 subtree E2E tests verified with synthetic stubs; real emulators not tested. |
| **Linux Mint 22.3 (`x86_64`), Python 3.12.3** | **Verified in `0.1.0`; `0.1.1` pending re-verification on Liris** | Unit, integration, and real-process E2E tests verified in `v0.1.0` with synthetic stub emulators. |
| **Ubuntu 24.04 / Windows Server 2022, Python 3.12** | **CI configured** | GitHub Actions runs unit, integration, E2E, and smoke checks on both OSes (`ubuntu-24.04`, `windows-2022`). |
| **macOS** | **Code paths preserved, not natively tested** | Verify with your local DeSmuME/mGBA builds before relying on save sync. |

Additional limitations:
- Tested against synthetic stub executables; behavior with future or custom builds of DeSmuME / mGBA may vary (see [docs/portable-saves.md](docs/portable-saves.md)).
- `.dst` ("Save state as…") files are not automatically synchronized.
- `powerprofilesctl` is optional and Linux-only.

## External Requirements

- **Python** `>=3.10` (no third-party runtime packages).
- **DeSmuME** (for `.nds` files, supplied by the user — GPL-2.0) placed at:
  - Linux: `04_LINUX/desmume/desmume`
  - Windows: `03_WINDOWS/desmume/DeSmuMEPortable.exe`
  - macOS: `05_MACOS/desmume/DeSmuME.app/Contents/MacOS/DeSmuME`
- **mGBA** (for `.gba` files, supplied by the user — MPL-2.0) placed at:
  - Linux: `04_LINUX/mgba/mGBA-0.10.5-appimage-x64.appimage`
  - Windows: `03_WINDOWS/mgba/mgba.exe`
  - macOS: `05_MACOS/mgba/mGBA.app/Contents/MacOS/mGBA`
- Or override either executable path with `MICRODS_DESMUME` / `MICRODS_MGBA`.

## Installation

From a local wheel or checkout:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --no-deps .
```

To install test/build tools with pinned versions:

```bash
python -m pip install -r requirements-dev.txt
python -m pip install --no-deps .
```

## Usage

```bash
# Show version
portable-ds-launcher --version

# Launch targeting a portable card directory
portable-ds-launcher --root /path/to/portable-card

# Or via environment variable
MICRODS_ROOT=/path/to/portable-card portable-ds-launcher

# Or run as a module
python3 -m portable_ds_launcher --root /path/to/portable-card

# Or override external emulator executables
MICRODS_DESMUME=/usr/bin/desmume-cli MICRODS_MGBA=/path/to/mGBA.AppImage \
  portable-ds-launcher --root /path/to/portable-card
```

Portable double-click/shell wrapper scripts (`DS_CARD.sh`, `DS_CARD.bat`, `DS_CARD.command`) are provided in `wrappers/`. You can also copy `src/portable_ds_launcher/launcher.py` standalone onto a removable drive; when run directly (`python3 launcher.py`), it uses its own parent directory as the root.

### Quick synthetic demo (no ROMs or emulators required)

```bash
python3 examples/create_synthetic_card.py /tmp/pdl-demo --non-executable
portable-ds-launcher --root /tmp/pdl-demo
```

This creates placeholder `.nds`/`.gba` files and harmless Python stub executables that simulate save creation on Linux so you can explore every menu safely.

## Running Tests

```bash
pytest -v
```

Run unit/integration tests only or E2E tests only:

```bash
pytest -v -m "not e2e"
pytest -v -m e2e
```

## Documentation

- [Portable Save Architecture (`docs/portable-saves.md`)](docs/portable-saves.md)
- [Changelog (`CHANGELOG.md`)](CHANGELOG.md)

## Authorship & Acknowledgments

- **Original author:** Carlos Paseta.
- **Preparation assistance:** Packaging, configurable root/CLI arguments, Linux remnant-sweep safety hardening, missing-ROM guard, synthetic fixtures, automated/E2E tests, CI workflow, and bilingual documentation were assisted by Google Antigravity (Gemini) under Carlos Paseta's review and supervision.

## License

Proposed license: **GNU General Public License v3.0 or later (`GPL-3.0-or-later`)** — see [LICENSE](LICENSE) and [NOTICE](NOTICE). *(External emulators DeSmuME and mGBA are separate programs not bundled or linked into this repository.)*
