# Portable Save Architecture (`portable-ds-launcher`)

## Canonical save vs. save states

- **In-game battery save (canonical progress):**
  - Nintendo DS (DeSmuME): `.dsv` files stored in `02_SAVES/<rom_stem>.dsv`.
  - Game Boy Advance (mGBA): `save.sav` inside `02_SAVES/<game_slug>/save.sav`.
- **Emulator save states (transient):**
  - DeSmuME `.ds0`–`.ds9` files stored in `03_STATES/`. Save states may break across emulator versions; always keep in-game battery saves as the primary source of truth.

## Portable directory layout

| Directory | Purpose |
| --- | --- |
| `01_ROMS/` | User-supplied `.nds` and `.gba` files (read-only during normal GBA launching; legacy loose saves are migrated out on startup). |
| `02_SAVES/` | Canonical battery saves: `.dsv` at root for NDS, and `<game_slug>/save.sav` subdirectories for GBA. |
| `03_STATES/` | NDS save states (`.ds0`–`.ds9`). |
| `06_DESMUME_HOME/` | Linux GTK isolation root (`XDG_CONFIG_HOME` → `06_DESMUME_HOME/desmume/`). Saves and states sync to/from `02_SAVES/` and `03_STATES/`. |
| `06_CHEATS/` | Per-game cheat files under `06_CHEATS/<game_slug>/` (`save.cht`, `<rom_stem>.cht`, or `cheats.cht` linked for mGBA; `.dct` etc. archived for manual import in DeSmuME). |
| `03_WINDOWS/`, `04_LINUX/`, `05_MACOS/` | Default locations for **user-supplied** external emulator binaries (not included in this repository). Can be overridden via `MICRODS_DESMUME` and `MICRODS_MGBA`. |

### Game folder slugging and collisions

`<game_slug>` is derived from the cleaned display title (leading `NNN -` prefix and trailing region tag removed, filesystem-unsafe characters replaced). If two ROMs produce the same slug, a deterministic 16-bit CRC suffix (`__XXXX`, computed from the original filename stem) is appended to prevent save collisions.

## Cross-platform synchronization strategy

1. **Windows (DeSmuME):** rewrites `[PathSettings]` (`Battery`, `States`, `StateSlots`, `Roms`) in `desmume.ini` beside the launched executable (UTF-8 with BOM) to absolute paths inside the portable root. Existing INI sections are preserved. *(Code path preserved; not natively executed on Windows in v0.1.0.)*
2. **Linux (DeSmuME GTK):** sets `XDG_CONFIG_HOME=<root>/06_DESMUME_HOME` exclusively for the child process. Copies saves/states into `06_DESMUME_HOME/desmume/` before launch and copies them back to `02_SAVES/` and `03_STATES/` on session close. Copies non-executable binaries (e.g., on `vfat`/`noexec` cards) to a temporary directory with `+x`. *(Tested on Linux Mint 22.3 x86_64.)*
3. **macOS (DeSmuME Cocoa):** copies `.dsv` and `.ds0`–`.ds9` next to the ROM before launch and copies them back to `02_SAVES/` and `03_STATES/` after closing. *(Code path preserved; not natively executed on macOS in v0.1.0.)*
4. **GBA (mGBA, all OSes):** creates `02_SAVES/<game_slug>/save.gba` as a symlink (or copy if symlinks fail) pointing to the ROM in `01_ROMS/`, and launches mGBA against that path so `save.sav` lands inside `02_SAVES/<game_slug>/`. If a matching `.cht` exists in `06_CHEATS/<game_slug>/`, it is linked/copied as `save.cht` beside `save.gba`.

## Automatic legacy migration on startup

- Loose `.dsv` files in `01_ROMS/` → moved to `02_SAVES/` (newest `mtime` wins on duplicate).
- Loose `.ds0`–`.ds9` files in `01_ROMS/` → moved to `03_STATES/` (newest `mtime` wins).
- Loose `.sav` files in `01_ROMS/` matching a `.gba` ROM → moved to `02_SAVES/<game_slug>/save.sav` (newest `mtime` wins).
- Legacy `03_WINDOWS/desmume/App/DeSmuME/Battery/*.dsv` → copied to `02_SAVES/` if missing or newer.

## Limitations

- Synchronization depends on DeSmuME respecting `desmume.ini` `[PathSettings]` on Windows, `XDG_CONFIG_HOME` on Linux GTK, and ROM-adjacent storage on macOS Cocoa. Custom emulator builds may differ.
- `.dst` ("Save state as…") files are not automatically synchronized.
- No ROMs, BIOS, firmware, cheats, saves, or third-party emulator binaries are distributed with this tool.
