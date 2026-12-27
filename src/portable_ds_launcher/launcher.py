#!/usr/bin/env python3
from __future__ import annotations

import argparse
import configparser
import errno
import os
import platform
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import zlib

__version__ = "0.1.1"

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

# Raíz de la microSD = carpeta donde está launcher.py.
ROOT = Path(__file__).resolve().parent
ROMS_DIR = ROOT / "01_ROMS"
# Progreso portable: guardado en cartucho (.dsv) y save states (.ds0–.ds9), fuera de AppData/Home.
SAVES_DIR = ROOT / "02_SAVES"
STATES_DIR = ROOT / "03_STATES"
# Linux (GTK): path.cpp usa $XDG_CONFIG_HOME/desmume/ para battery y states; hijo aislado con esta raíz.
PORTABLE_DESMUME_HOME = ROOT / "06_DESMUME_HOME"
# Cheats y material auxiliar por juego (misma convención de carpeta que saves GBA; ver README_SAVES).
CHEATS_DIR = ROOT / "06_CHEATS"

# Rutas por defecto; sobreescribibles sin tocar código:
#   MICRODS_DESMUME  → ejecutable DeSmuME
#   MICRODS_MGBA     → ejecutable mGBA (p. ej. AppImage en Linux)
ENV_ROOT = "MICRODS_ROOT"
ENV_DESMUME = "MICRODS_DESMUME"
ENV_MGBA = "MICRODS_MGBA"
ENV_SESSION_MARKER = "MICRODS_SESSION_ID"

EMULATOR_PATHS = {
    "Windows": ROOT / "03_WINDOWS" / "desmume" / "DeSmuMEPortable.exe",
    "Linux": ROOT / "04_LINUX" / "desmume" / "desmume",
    "Darwin": ROOT / "05_MACOS" / "desmume" / "DeSmuME.app" / "Contents" / "MacOS" / "DeSmuME",
}

MGBA_EMULATOR_PATHS = {
    "Windows": ROOT / "03_WINDOWS" / "mgba" / "mgba.exe",
    "Linux": ROOT / "04_LINUX" / "mgba" / "mGBA-0.10.5-appimage-x64.appimage",
    "Darwin": ROOT / "05_MACOS" / "mgba" / "mGBA.app" / "Contents" / "MacOS" / "mGBA",
}


def configure_root(root: Path) -> Path:
    """Actualiza la raíz portable del kit y todas las rutas derivadas."""
    global ROOT, ROMS_DIR, SAVES_DIR, STATES_DIR, PORTABLE_DESMUME_HOME, CHEATS_DIR
    resolved = Path(root).expanduser().resolve()
    ROOT = resolved
    ROMS_DIR = resolved / "01_ROMS"
    SAVES_DIR = resolved / "02_SAVES"
    STATES_DIR = resolved / "03_STATES"
    PORTABLE_DESMUME_HOME = resolved / "06_DESMUME_HOME"
    CHEATS_DIR = resolved / "06_CHEATS"
    EMULATOR_PATHS["Windows"] = resolved / "03_WINDOWS" / "desmume" / "DeSmuMEPortable.exe"
    EMULATOR_PATHS["Linux"] = resolved / "04_LINUX" / "desmume" / "desmume"
    EMULATOR_PATHS["Darwin"] = (
        resolved / "05_MACOS" / "desmume" / "DeSmuME.app" / "Contents" / "MacOS" / "DeSmuME"
    )
    MGBA_EMULATOR_PATHS["Windows"] = resolved / "03_WINDOWS" / "mgba" / "mgba.exe"
    MGBA_EMULATOR_PATHS["Linux"] = (
        resolved / "04_LINUX" / "mgba" / "mGBA-0.10.5-appimage-x64.appimage"
    )
    MGBA_EMULATOR_PATHS["Darwin"] = (
        resolved / "05_MACOS" / "mgba" / "mGBA.app" / "Contents" / "MacOS" / "mGBA"
    )
    return resolved


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parsea argumentos CLI opcionales (--root, --version)."""
    parser = argparse.ArgumentParser(
        prog="portable-ds-launcher",
        description="Portable NDS/GBA launcher and save synchronizer (external emulators required).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Portable kit root containing 01_ROMS/, 02_SAVES/, etc. (overrides MICRODS_ROOT).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser.parse_args(argv)

# Extensiones listadas en 01_ROMS (comparación siempre en minúsculas).
ROM_EXTENSIONS = frozenset({".nds", ".gba"})

# Espera tras terminate() antes de kill (segundos).
SESSION_TERMINATE_TIMEOUT = 8.0

# Perfiles permitidos para powerprofilesctl (Linux / power-profiles-daemon).
_ALLOWED_POWER_PROFILES = frozenset({"performance", "balanced", "power-saver"})
# powerprofilesctl set/get: timeout razonable (sin shell).
_POWERPROFILECTL_TIMEOUT_SEC = 60
# Tras killpg, fase de barrido de remanentes AppImage (p. ej. dwarfs con PGID propio).
LINUX_REMNANT_SIGTERM_WAIT = 2.5
LINUX_REMNANT_SIGKILL_WAIT = 2.0

# --- Presentación / nombres visibles (no renombran archivos reales) ---

# Prefijo tipo "001 - " al inicio del nombre de archivo (solo presentación / slug).
_RE_FILE_LEADING_TRIPLE = re.compile(r"^\d{3}\s*[-–—]\s*", re.UNICODE)
# Orden: número opcional al inicio del nombre de archivo.
_RE_FILE_ORDER_PREFIX = re.compile(r"^(\d+)\s*[-–—]\s*")
_RE_REGION_IN_PARENS = re.compile(
    r"\s*[\(\[]\s*("
    r"Esp|Eng|Eur|USA|US|Eu|Ja|Jp|Jpn|Jap|Ger|Deu|Fra|Fre|Ita|Ita|Spa|"
    r"World|Unl|Und|Unknown"
    r")\s*[\)\]]\s*$",
    re.IGNORECASE,
)
_RE_REGION_TAIL_WORD = re.compile(
    r"\s+(Esp|Eng|Eur|USA|US|Eu|Ja|Jp|Jpn|Jap|Ger|Deu|Fra|Fre|Ita|Spa|World|Unl)\s*$",
    re.IGNORECASE,
)


def _term_columns() -> int:
    try:
        return max(40, shutil.get_terminal_size(fallback=(80, 24)).columns)
    except OSError:
        return 80


def _ui_frame_width() -> int:
    """Ancho interior del marco ASCII (+--+), acotado al ancho de terminal."""
    c = _term_columns()
    return max(52, min(c, 78))


def ui_rule() -> str:
    w = _ui_frame_width()
    return "+" + "-" * (w - 2) + "+"


def ui_line(text: str = "") -> str:
    """Línea dentro del marco; normaliza espacios (texto libre)."""
    w = _ui_frame_width() - 4
    s = " ".join(text.split())
    if len(s) > w:
        s = s[: max(1, w - 1)] + "…"
    return "| " + s.ljust(w) + " |"


def ui_line_loose(text: str) -> str:
    """Línea dentro del marco sin colapsar espacios (p. ej. columnas de listado ROM)."""
    w = _ui_frame_width() - 4
    s = text.rstrip("\n\r")
    if len(s) > w:
        s = s[: max(1, w - 1)] + "…"
    return "| " + s.ljust(w) + " |"


def ui_line_help(text: str) -> str:
    """Línea de marco para ayuda del menú: sin reticencias; no colapsa espacios (alineación)."""
    w = _ui_frame_width() - 4
    s = text.rstrip("\n\r")
    if len(s) > w:
        s = s[:w]
    return "| " + s.ljust(w) + " |"


def _iter_rom_files() -> list[Path]:
    if not ROMS_DIR.is_dir():
        return []
    out: list[Path] = []
    for p in ROMS_DIR.iterdir():
        if p.is_file() and p.suffix.lower() in ROM_EXTENSIONS:
            out.append(p)
    return out


def _rom_numeric_sort_key(p: Path) -> tuple[int, str]:
    """
    Orden estable: prefijo numérico al inicio (001 -, 201 -, …) y luego nombre.
    Sin prefijo: va después (clave alta) y orden alfabético por nombre.
    """
    m = _RE_FILE_ORDER_PREFIX.match(p.name)
    if m:
        try:
            return (int(m.group(1)), p.name.lower())
        except ValueError:
            pass
    return (10**9, p.name.lower())


def visually_clean_rom_title(rom: Path) -> str:
    """
    Título solo para menú: quita prefijo NNN -, extensión (vía stem), y sufijos de región.
    No modifica el archivo en disco.
    """
    stem = rom.stem
    stem = _RE_FILE_LEADING_TRIPLE.sub("", stem)
    while True:
        s2 = _RE_REGION_IN_PARENS.sub("", stem)
        if s2 == stem:
            break
        stem = s2
    while True:
        s2 = _RE_REGION_TAIL_WORD.sub("", stem)
        if s2 == stem:
            break
        stem = s2
    stem = re.sub(r"\s+", " ", stem).strip(" -–—")
    return stem or rom.stem


def filesystem_slug(title: str, max_len: int = 72) -> str:
    """Nombre de carpeta seguro en Windows/Linux/macOS."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title)
    s = s.strip(" .")
    if not s:
        s = "rom"
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .")
    return s


def assign_rom_slugs(roms: Iterable[Path]) -> dict[Path, str]:
    """
    Una carpeta estable por ROM bajo 02_SAVES / 06_CHEATS.
    Colisiones de título limpio → sufijo __XXXX (CRC16 del stem original).
    """
    rom_list = list(roms)
    bases: dict[Path, str] = {}
    for p in rom_list:
        bases[p] = filesystem_slug(visually_clean_rom_title(p))

    rev: dict[str, list[Path]] = {}
    for p, s in bases.items():
        rev.setdefault(s, []).append(p)

    out: dict[Path, str] = {}
    for s, paths in rev.items():
        if len(paths) == 1:
            out[paths[0]] = s
            continue
        for p in paths:
            crc = zlib.crc32(p.stem.encode("utf-8", errors="replace")) & 0xFFFF
            out[p] = f"{s}__{crc:04x}"
    return out


def rom_system_tag(rom: Path) -> str:
    ext = rom.suffix.lower()
    if ext == ".nds":
        return "DS"
    if ext == ".gba":
        return "GBA"
    return "???"


def rom_system_tag_cell(rom: Path) -> str:
    """Etiqueta de plataforma con ancho fijo (3) para alinear la columna DS / GBA."""
    t = rom_system_tag(rom)
    if t == "DS":
        return " DS"
    if t == "GBA":
        return "GBA"
    return t.rjust(3)[:3]


def _menu_index_width(n: int) -> int:
    return max(2, len(str(n)))


def format_rom_menu_line(
    index: int,
    total: int,
    rom: Path,
    *,
    columns: int | None = None,
) -> str:
    """Línea de menú: '01.  DS  |  Título limpio' (truncado si no cabe)."""
    cols = columns if columns is not None else _term_columns()
    w = _menu_index_width(total)
    num = f"{index:0{w}d}"
    tag = rom_system_tag_cell(rom)
    sep = "  |  "
    title = visually_clean_rom_title(rom)
    prefix = f"{num}.  {tag}{sep}"
    budget = cols - len(prefix) - 1
    if budget < 12:
        budget = 12
    if len(title) > budget:
        title = title[: max(1, budget - 1)] + "…"
    return prefix + title


def print_launcher_header(
    *,
    roms: list[Path],
    saves_n: int,
    cheats_n: int,
    power_compact: str | None,
) -> None:
    n = len(roms)
    n_ds = sum(1 for p in roms if p.suffix.lower() == ".nds")
    n_gba = sum(1 for p in roms if p.suffix.lower() == ".gba")
    print(ui_rule())
    print(ui_line("MicroDS  ·  Launcher portable  ·  NDS + GBA"))
    print(ui_rule())
    print(ui_line(f"ROMs: {n} · DS: {n_ds} · GBA: {n_gba} · Saves: {saves_n} · Cheats: {cheats_n}"))
    if power_compact:
        print(ui_line(f"Energía: {power_compact}"))
    print(ui_line(f"Origen ROMs: {ROMS_DIR}"))
    print(ui_rule())


def describe_active_save_line(session: GameSession, roms: list[Path]) -> str:
    """Texto compacto de partida en disco para la ROM de la sesión (solo lectura)."""
    if session.session_kind == "nds":
        p = SAVES_DIR / f"{session.rom.stem}.dsv"
        return "Save: OK" if p.is_file() else "Save: no detectado"
    slugs = assign_rom_slugs(roms)
    slug = slugs.get(session.rom)
    if slug:
        sav = SAVES_DIR / slug / "save.sav"
        if sav.is_file():
            return "Save: OK"
    return "Save: no detectado"


def format_session_duration_line(session: GameSession) -> str:
    sec = max(0, int(time.monotonic() - session.session_started_mono))
    m, s = sec // 60, sec % 60
    return f"{m:02d}:{s:02d}"


def print_session_panel(
    session: GameSession | None,
    *,
    active: bool,
    power_compact: str | None = None,
    roms: list[Path] | None = None,
) -> None:
    """Bloque visual del estado de sesión y energía (sin lógica de negocio)."""
    print(ui_rule())
    print(ui_line("Estado"))
    print(ui_rule())
    if power_compact:
        print(ui_line(f"  Energía:  {power_compact}"))
    if active and session is not None:
        print(ui_line(f"  Sesión:  ACTIVA  ·  {session.emulator_label}"))
        print(ui_line(f"  Juego:   {visually_clean_rom_title(session.rom)}"))
        print(ui_line(f"  Archivo: {session.rom.name}"))
        if roms is not None:
            print(ui_line(f"  {describe_active_save_line(session, roms)}"))
            print(ui_line(f"  Tiempo:  {format_session_duration_line(session)}"))
    else:
        print(ui_line("  Sesión:  (ninguna)  ·  listo para el menú"))
    print(ui_rule())


def print_main_menu(*, active: bool) -> None:
    """Menú principal (panel de control); opciones 1 y 2 separadas por función."""
    print(ui_rule())
    print(ui_line("Menú principal"))
    print(ui_rule())
    print(ui_line("  1.  Listar ROMs"))
    print(ui_line("  2.  Jugar / Cambiar"))
    if active:
        print(ui_line("  3.  Cerrar sesión"))
    else:
        print(ui_line("  3.  Cerrar sesión  (no hay sesión activa)"))
    print(ui_line("  4.  Saves"))
    print(ui_line("  5.  Cheats"))
    print(ui_line("  6.  Energía"))
    print(ui_line("  7.  Herramientas"))
    print(ui_line("  8.  Diagnóstico"))
    print(ui_line("  9.  Salir"))
    print(ui_rule())
    print(ui_line_help("Ayuda: 1 listar · 2 jugar/cambiar · 3 cerrar · 4 saves"))
    print(
        ui_line_help(
            "        5 cheats · 6 energía · 7 herramientas · 8 diagnóstico · 9 salir"
        )
    )
    print(ui_rule())


def emulator_paths_hint() -> str:
    """Texto con rutas esperadas de DeSmuME y mGBA en los tres sistemas (diagnóstico)."""
    return (
        "Rutas esperadas DeSmuME:\n"
        f"  Windows: {EMULATOR_PATHS['Windows']}\n"
        f"  Linux:   {EMULATOR_PATHS['Linux']}\n"
        f"  macOS:   {EMULATOR_PATHS['Darwin']}\n"
        "Rutas esperadas mGBA:\n"
        f"  Windows: {MGBA_EMULATOR_PATHS['Windows']}\n"
        f"  Linux:   {MGBA_EMULATOR_PATHS['Linux']}\n"
        f"  macOS:   {MGBA_EMULATOR_PATHS['Darwin']}\n"
        f"Sobreescritura opcional: {ENV_DESMUME}=<ruta>  {ENV_MGBA}=<ruta>"
    )


def emulator_paths_hint_brief() -> str:
    """Una línea para errores en caliente (lanzamiento) sin saturar la terminal."""
    sysname = platform.system()
    return (
        f"DeSmuME ({sysname}): {EMULATOR_PATHS.get(sysname, 'n/a')} | "
        f"mGBA: {MGBA_EMULATOR_PATHS.get(sysname, 'n/a')} | "
        f"Env: {ENV_DESMUME}, {ENV_MGBA}"
    )


def _path_override_or_default(env_key: str, default: Path) -> Path:
    raw = os.environ.get(env_key, "").strip()
    if raw:
        return Path(raw).expanduser()
    return default


def emulator_for_current_os() -> Path | None:
    """Ruta de DeSmuME según platform.system() (y MICRODS_DESMUME si está definida)."""
    base = EMULATOR_PATHS.get(platform.system())
    if base is None:
        return None
    return _path_override_or_default(ENV_DESMUME, base)


def mgba_emulator_for_current_os() -> Path | None:
    """Ruta de mGBA según platform.system() (y MICRODS_MGBA si está definida)."""
    base = MGBA_EMULATOR_PATHS.get(platform.system())
    if base is None:
        return None
    return _path_override_or_default(ENV_MGBA, base)


def list_roms() -> list[Path]:
    """Lista archivos .nds / .gba en 01_ROMS (orden por prefijo numérico y nombre; extensión case-insensitive)."""
    return sorted(_iter_rom_files(), key=_rom_numeric_sort_key)


def count_detected_save_files() -> int:
    """Cuenta .dsv / .sav bajo 02_SAVES (recursivo, solo lectura)."""
    if not SAVES_DIR.is_dir():
        return 0
    n = 0
    try:
        for p in SAVES_DIR.rglob("*"):
            if p.is_file() and p.suffix.lower() in (".dsv", ".sav"):
                n += 1
    except OSError:
        return 0
    return n


def count_cheat_folders_with_files() -> int:
    """Carpetas bajo 06_CHEATS con al menos un archivo de interés."""
    if not CHEATS_DIR.is_dir():
        return 0
    n = 0
    try:
        for d in CHEATS_DIR.iterdir():
            if not d.is_dir():
                continue
            found = False
            for pat in ("*.cht", "*.dct", "*.dat", "*.txt", "*.xml"):
                if any(d.glob(pat)):
                    found = True
                    break
            if found:
                n += 1
    except OSError:
        return 0
    return n


def _last_modified_save_path() -> Path | None:
    """Ruta del save más reciente por mtime en 02_SAVES (.dsv/.sav)."""
    if not SAVES_DIR.is_dir():
        return None
    best: Path | None = None
    best_t = 0.0
    try:
        for p in SAVES_DIR.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in (".dsv", ".sav"):
                continue
            try:
                t = p.stat().st_mtime
            except OSError:
                continue
            if t >= best_t:
                best_t = t
                best = p
    except OSError:
        return None
    return best


def power_saver_profile_available() -> bool:
    """True si `powerprofilesctl list` menciona power-saver (Linux)."""
    if platform.system() != "Linux" or not shutil.which("powerprofilesctl"):
        return False
    try:
        completed = subprocess.run(
            ["powerprofilesctl", "list"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=8,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    blob = ((completed.stdout or "") + (completed.stderr or "")).lower()
    return "power-saver" in blob


def validate_emulator(path: Path) -> tuple[bool, str]:
    """
    Comprueba que el binario exista.
    En Linux no exige +x en la SD (puede resolverse con copia temporal).
    En Darwin exige ejecución; en Windows solo existencia.
    """
    system = platform.system()
    if not path.is_file():
        return False, (
            f"No existe el ejecutable de DeSmuME para este sistema ({system}).\n"
            f"Ruta esperada en este sistema:\n  {path}\n"
            f"{emulator_paths_hint()}"
        )
    if system == "Darwin" and not os.access(path, os.X_OK):
        return False, (
            f"DeSmuME no es ejecutable (falta chmod +x):\n  {path}\n"
            f"{emulator_paths_hint()}"
        )
    return True, ""


def validate_mgba(path: Path) -> tuple[bool, str]:
    """
    Comprueba que el ejecutable de mGBA exista.
    En Linux no exige +x en la SD (el launcher puede copiar a temporal con +x).
    En Darwin exige ejecución; en Windows solo existencia.
    """
    system = platform.system()
    if not path.is_file():
        return False, (
            f"No existe el ejecutable de mGBA para este sistema ({system}).\n"
            f"Ruta esperada en este sistema:\n  {path}\n"
            f"{emulator_paths_hint()}"
        )
    if system == "Darwin" and not os.access(path, os.X_OK):
        return False, (
            f"mGBA no es ejecutable (falta chmod +x):\n  {path}\n"
            f"{emulator_paths_hint()}"
        )
    return True, ""


def _linux_exec_oserror_retry(exc: OSError) -> bool:
    """True si el fallo al ejecutar sugiere problema de exec / permiso / noexec."""
    err = exc.errno
    if err is None:
        return False
    return err in (
        errno.EACCES,
        errno.EPERM,
        errno.ENOEXEC,
        errno.ETXTBSY,
    )


def _linux_copy_host_binary_to_temp(
    src: Path,
    *,
    temp_prefix: str,
    dest_name: str,
) -> tuple[Path, tempfile.TemporaryDirectory[str]]:
    """Copia un binario (DeSmuME, AppImage mGBA, …) a un temporal seguro y lo deja ejecutable."""
    td = tempfile.TemporaryDirectory(prefix=temp_prefix)
    dest = Path(td.name) / dest_name
    shutil.copy2(src, dest)
    mode = dest.stat().st_mode | 0o111
    dest.chmod(mode)
    return dest, td


def _linux_copy_emulator_to_temp(src: Path) -> tuple[Path, tempfile.TemporaryDirectory[str]]:
    """Copia DeSmuME Linux a temporal (nombre fijo 'desmume' por compatibilidad con el flujo existente)."""
    return _linux_copy_host_binary_to_temp(src, temp_prefix="ds_card_desmume_", dest_name="desmume")


def _linux_copy_mgba_to_temp(src: Path) -> tuple[Path, tempfile.TemporaryDirectory[str]]:
    """Copia mGBA (p. ej. AppImage) a temporal conservando el nombre del archivo."""
    return _linux_copy_host_binary_to_temp(
        src, temp_prefix="ds_card_mgba_", dest_name=src.name
    )


def _resolve_linux_emulator_and_temp(
    emu: Path,
) -> tuple[Path, tempfile.TemporaryDirectory[str] | None]:
    """
    Devuelve (ruta_para_Popen, TemporaryDirectory | None).
    Si no hay +x en la SD, copia a temporal.
    """
    if os.access(emu, os.X_OK):
        return emu, None
    dest, td = _linux_copy_emulator_to_temp(emu)
    return dest, td


def _resolve_linux_mgba_and_temp(
    emu: Path,
) -> tuple[Path, tempfile.TemporaryDirectory[str] | None]:
    """Igual que DeSmuME: ejecutable directo o copia temporal si falta +x (p. ej. vfat)."""
    if os.access(emu, os.X_OK):
        return emu, None
    dest, td = _linux_copy_mgba_to_temp(emu)
    return dest, td


@dataclass
class GameSession:
    """
    Proceso hijo de emulador (DeSmuME o mGBA) y, solo en Linux, directorio temporal asociado
    a una copia del binario cuando hace falta (vfat/noexec, AppImage, etc.).

    En Linux, linux_pgid es el PGID del hijo lanzado con start_new_session (setsid): el AppImage
    puede dejar hijos en el mismo grupo; cerrar con killpg evita dejar el emulador colgado.

    linux_cleanup_markers: rutas únicas de ESTA sesión (copia temporal, binario lanzado,
    prefijo /tmp/.mount_* del exe). Sirve para un segundo barrido vía /proc: procesos como
    dwarfs pueden vivir fuera del PGID principal pero seguir referenciando esas rutas.

    En Windows, windows_session_root_pid ancla el árbol de procesos (PortableApps puede dejar
    vivo DeSmuME.exe si solo se termina el wrapper).

    rom: ROM de esta sesión. session_kind == \"nds\" implica sincronizar 02_SAVES / 03_STATES
    al cerrar; \"gba\" no usa ese flujo (.dsv / DeSmuME).
    """

    proc: subprocess.Popen
    rom: Path
    session_kind: str = "nds"
    emulator_label: str = "DeSmuME"
    linux_temp: tempfile.TemporaryDirectory[str] | None = None
    linux_pgid: int | None = None
    linux_cleanup_markers: frozenset[str] = field(default_factory=frozenset)
    windows_session_root_pid: int | None = None
    # Inicio de sesión (monotonic) para panel: duración aproximada en el menú.
    session_started_mono: float = field(default_factory=time.monotonic)

    def cleanup_linux_temp(self) -> None:
        if self.linux_temp is not None:
            try:
                self.linux_temp.cleanup()
            except OSError:
                pass
            self.linux_temp = None


def ensure_portable_storage_layout() -> None:
    """Crea carpetas de guardado portables bajo ROOT (microSD/USB)."""
    for d in (SAVES_DIR, STATES_DIR, PORTABLE_DESMUME_HOME, CHEATS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _linux_desmume_workspace() -> Path:
    """Directorio efectivo de battery/states para el build GTK (path.cpp + XDG_CONFIG_HOME)."""
    return PORTABLE_DESMUME_HOME / "desmume"


def _copy_if_newer(src: Path, dest: Path) -> None:
    if not src.is_file():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.is_file() or src.stat().st_mtime >= dest.stat().st_mtime:
        shutil.copy2(src, dest)


def _copy_out_if_exists(src: Path, dest: Path) -> None:
    if src.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)


def sync_saves_from_canonical_to_native(rom: Path) -> None:
    """
    Antes de abrir DeSmuME: lleva 02_SAVES / 03_STATES al sitio donde esta build escribe.

    - Windows: desmume.ini ya apunta a 02_/03_; aquí solo migramos restos junto a la ROM.
    - Linux: copia al workspace bajo 06_DESMUME_HOME/desmume/.
    - macOS (Cocoa típico): battery/states junto al .nds en 01_ROMS (pathToModule = dir ROM).
    """
    stem = rom.stem
    canon_dsv = SAVES_DIR / f"{stem}.dsv"
    system = platform.system()

    if system == "Linux":
        ws = _linux_desmume_workspace()
        ws.mkdir(parents=True, exist_ok=True)
        if canon_dsv.is_file():
            shutil.copy2(canon_dsv, ws / canon_dsv.name)
        for n in range(10):
            p = STATES_DIR / f"{stem}.ds{n}"
            if p.is_file():
                shutil.copy2(p, ws / p.name)

    elif system == "Darwin":
        if canon_dsv.is_file():
            shutil.copy2(canon_dsv, rom.parent / canon_dsv.name)
        for n in range(10):
            p = STATES_DIR / f"{stem}.ds{n}"
            if p.is_file():
                shutil.copy2(p, rom.parent / p.name)

    elif system == "Windows":
        leg_dsv = rom.parent / f"{stem}.dsv"
        if leg_dsv.is_file():
            _copy_if_newer(leg_dsv, canon_dsv)
        for n in range(10):
            leg = rom.parent / f"{stem}.ds{n}"
            if leg.is_file():
                _copy_if_newer(leg, STATES_DIR / leg.name)


def sync_saves_from_native_to_canonical(rom: Path) -> None:
    """
    Tras cerrar el emulador: consolida en 02_SAVES (.dsv = partida real) y 03_STATES (.ds0–9).

    En Windows con PathSettings correcto los .dsv suelen estar ya en 02_SAVES; se re-copian
    si quedaron junto a la ROM (arranque sin launcher).
    """
    stem = rom.stem
    system = platform.system()

    if system == "Linux":
        ws = _linux_desmume_workspace()
        _copy_out_if_exists(ws / f"{stem}.dsv", SAVES_DIR / f"{stem}.dsv")
        for n in range(10):
            _copy_out_if_exists(ws / f"{stem}.ds{n}", STATES_DIR / f"{stem}.ds{n}")

    elif system == "Darwin":
        _copy_out_if_exists(rom.parent / f"{stem}.dsv", SAVES_DIR / f"{stem}.dsv")
        for n in range(10):
            _copy_out_if_exists(rom.parent / f"{stem}.ds{n}", STATES_DIR / f"{stem}.ds{n}")

    elif system == "Windows":
        leg_dsv = rom.parent / f"{stem}.dsv"
        if leg_dsv.is_file():
            _copy_if_newer(leg_dsv, SAVES_DIR / f"{stem}.dsv")
        for n in range(10):
            leg = rom.parent / f"{stem}.ds{n}"
            if leg.is_file():
                _copy_if_newer(leg, STATES_DIR / f"{stem}.ds{n}")


def _apply_windows_desmume_pathsettings(emu_exe: Path) -> None:
    """
    Fuerza [PathSettings] en desmume.ini junto al .exe lanzado (UTF-8 con BOM).

    DeSmuME usa Battery= y States= (path.h); sin esto Windows guardaría fuera de la microSD.
    """
    ini = emu_exe.parent / "desmume.ini"
    cp = configparser.ConfigParser(
        interpolation=None,
        delimiters=("=",),
        strict=False,
    )
    cp.optionxform = str  # type: ignore[method-assign, assignment]
    if ini.is_file() and ini.stat().st_size > 0:
        data = ini.read_bytes()
        decoded = False
        for enc in ("utf-8-sig", "utf-16", "utf-16-le", "cp1252"):
            try:
                cp.read_string(data.decode(enc))
                decoded = True
                break
            except (UnicodeDecodeError, configparser.Error):
                continue
        if not decoded:
            cp.read_string(data.decode("utf-8", errors="replace"))
    if not cp.has_section("PathSettings"):
        cp.add_section("PathSettings")
    battery = str(SAVES_DIR.resolve())
    states = str(STATES_DIR.resolve())
    roms = str(ROMS_DIR.resolve())
    cp.set("PathSettings", "Battery", battery)
    cp.set("PathSettings", "States", states)
    cp.set("PathSettings", "StateSlots", states)
    cp.set("PathSettings", "Roms", roms)
    with ini.open("w", encoding="utf-8-sig", newline="") as fh:
        cp.write(fh)


def _configure_windows_desmume_for_launch(portable_or_inner: Path) -> None:
    """Actualiza ini del ejecutable real (inner si existe, si no el portable)."""
    inner = _windows_inner_desmume_exe(portable_or_inner)
    target = inner if inner is not None else portable_or_inner
    _apply_windows_desmume_pathsettings(target)


def _popen_dsmume(
    emu: Path,
    rom: Path,
    *,
    cwd: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.Popen:
    # Desacoplar del TTY del launcher: el menú sigue leyendo stdin; el hijo no hereda la consola.
    workdir = str(ROOT) if cwd is None else cwd
    child_env = os.environ.copy()
    if platform.system() == "Linux":
        child_env["XDG_CONFIG_HOME"] = str(PORTABLE_DESMUME_HOME.resolve())
    if extra_env:
        child_env.update(extra_env)
    return subprocess.Popen(
        [str(emu), str(rom)],
        cwd=workdir,
        env=child_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _popen_mgba(
    emu: Path,
    rom: Path,
    *,
    cwd: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> subprocess.Popen:
    """Lanza mGBA sin forzar XDG_CONFIG_HOME del kit DeSmuME (evita mezclar configs)."""
    workdir = str(ROOT) if cwd is None else cwd
    child_env = os.environ.copy()
    if extra_env:
        child_env.update(extra_env)
    return subprocess.Popen(
        [str(emu), str(rom)],
        cwd=workdir,
        env=child_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _prepare_mgba_work_rom(rom: Path) -> Path | tuple[None, str]:
    """
    Prepara `02_SAVES/<slug>/save.gba` apuntando a la ROM real (symlink) o copia si hace falta.
    mGBA escribe `save.sav` junto a esa ruta → queda fuera de 01_ROMS.

    Migra `01_ROMS/<stem>.sav` suelto → `save.sav` en esa carpeta si aún no existe destino.
    """
    if rom.suffix.lower() != ".gba":
        return None, "Solo ROMs .gba usan el flujo mGBA."

    slugs = assign_rom_slugs(list_roms())
    slug = slugs.get(rom)
    if slug is None:
        slug = filesystem_slug(visually_clean_rom_title(rom))

    game_dir = (SAVES_DIR / slug).resolve()
    try:
        game_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return None, f"No se pudo crear la carpeta de partida GBA: {game_dir}\n{exc}"

    legacy_sav = rom.parent / f"{rom.stem}.sav"
    target_sav = game_dir / "save.sav"
    if legacy_sav.is_file() and not target_sav.is_file():
        try:
            shutil.move(str(legacy_sav), str(target_sav))
        except OSError:
            try:
                shutil.copy2(legacy_sav, target_sav)
            except OSError as exc:
                return None, f"No se pudo migrar el .sav suelto desde 01_ROMS: {exc}"

    launch = game_dir / "save.gba"
    try:
        if launch.is_file() or launch.is_symlink():
            launch.unlink()
    except OSError as exc:
        return None, f"No se pudo actualizar el enlace de trabajo save.gba: {exc}"

    try:
        launch.symlink_to(rom.resolve(), target_is_directory=False)
    except OSError:
        try:
            shutil.copy2(rom, launch)
        except OSError as exc:
            return None, (
                "No se pudo crear enlace ni copia de trabajo para mGBA "
                "(en Windows a veces hace falta Modo desarrollador para symlinks).\n"
                f"{exc}\n{emulator_paths_hint_brief()}"
            )

    cheat_dir = CHEATS_DIR / slug
    cheat_src: Path | None = None
    for name in ("save.cht", f"{rom.stem}.cht", "cheats.cht"):
        cand = cheat_dir / name
        if cand.is_file():
            cheat_src = cand
            break
    if cheat_src is not None:
        dest_cht = game_dir / "save.cht"
        try:
            if dest_cht.is_file() or dest_cht.is_symlink():
                dest_cht.unlink()
        except OSError:
            pass
        try:
            dest_cht.symlink_to(cheat_src.resolve(), target_is_directory=False)
        except OSError:
            try:
                shutil.copy2(cheat_src, dest_cht)
            except OSError:
                pass

    return launch


def _windows_inner_desmume_exe(portable_exe: Path) -> Path | None:
    """Ruta a App\\DeSmuME\\DeSmuME.exe junto a la distribución portable, si existe."""
    inner = portable_exe.parent / "App" / "DeSmuME" / "DeSmuME.exe"
    if inner.is_file():
        return inner
    return None


def migrate_legacy_save_files() -> None:
    """
    Una pasada: .dsv sueltos en 01_ROMS -> 02_SAVES; .ds0-9 en 01_ROMS -> 03_STATES.
    Resolución de duplicados: gana el más reciente por mtime.
    Copia desde App/DeSmuME/Battery (portable antiguo) si existe.
    """
    if not ROMS_DIR.is_dir():
        return
    ensure_portable_storage_layout()
    for p in ROMS_DIR.iterdir():
        if not p.is_file():
            continue
        suf = p.suffix.lower()
        if suf == ".dsv":
            dest = SAVES_DIR / p.name
            if not dest.exists():
                shutil.move(str(p), dest)
            elif p.stat().st_mtime > dest.stat().st_mtime:
                shutil.move(str(p), dest)
        elif len(suf) == 4 and suf.startswith(".ds") and suf[-1].isdigit():
            dest = STATES_DIR / p.name
            if not dest.exists():
                shutil.move(str(p), dest)
            elif p.stat().st_mtime > dest.stat().st_mtime:
                shutil.move(str(p), dest)

    win_emu = EMULATOR_PATHS.get("Windows")
    if win_emu is not None and win_emu.is_file():
        inner = _windows_inner_desmume_exe(win_emu)
        if inner is not None:
            legacy_bat = inner.parent / "Battery"
            if legacy_bat.is_dir():
                for p in legacy_bat.glob("*.dsv"):
                    dest = SAVES_DIR / p.name
                    if not dest.exists() or p.stat().st_mtime > dest.stat().st_mtime:
                        shutil.copy2(p, dest)

    _migrate_gba_battery_saves_from_roms_dir()


def _migrate_gba_battery_saves_from_roms_dir() -> None:
    """
    Mueve .sav sueltos junto a la ROM en 01_ROMS hacia 02_SAVES/<slug>/save.sav
    (misma convención que el lanzamiento mGBA).
    """
    gba_roms = [p for p in _iter_rom_files() if p.suffix.lower() == ".gba"]
    if not gba_roms:
        return
    ensure_portable_storage_layout()
    slugs = assign_rom_slugs(list_roms())
    for rom in gba_roms:
        loose = rom.parent / f"{rom.stem}.sav"
        if not loose.is_file():
            continue
        slug = slugs[rom]
        dest = SAVES_DIR / slug / "save.sav"
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_file():
            if loose.stat().st_mtime > dest.stat().st_mtime:
                try:
                    shutil.copy2(loose, dest)
                    loose.unlink(missing_ok=True)
                except OSError:
                    pass
            continue
        try:
            shutil.move(str(loose), str(dest))
        except OSError:
            try:
                shutil.copy2(loose, dest)
            except OSError:
                pass


def _windows_parent_to_children_map() -> dict[int, list[int]]:
    """Mapa padre -> hijos según snapshot actual (solo Windows)."""
    if sys.platform != "win32":
        return {}

    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    CreateToolhelp32Snapshot = kernel32.CreateToolhelp32Snapshot
    CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    CreateToolhelp32Snapshot.restype = wintypes.HANDLE

    Process32FirstW = kernel32.Process32FirstW
    Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    Process32FirstW.restype = wintypes.BOOL

    Process32NextW = kernel32.Process32NextW
    Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    Process32NextW.restype = wintypes.BOOL

    CloseHandle = kernel32.CloseHandle
    CloseHandle.argtypes = [wintypes.HANDLE]
    CloseHandle.restype = wintypes.BOOL

    snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap is None or snap == INVALID_HANDLE_VALUE:
        return {}

    children: dict[int, list[int]] = {}
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
    try:
        if not Process32FirstW(snap, ctypes.byref(entry)):
            return {}
        while True:
            parent = int(entry.th32ParentProcessID)
            child = int(entry.th32ProcessID)
            children.setdefault(parent, []).append(child)
            if not Process32NextW(snap, ctypes.byref(entry)):
                break
    finally:
        CloseHandle(snap)

    return children


def _windows_collect_descendant_pids(root_pid: int) -> set[int]:
    """
    PIDs del subárbolo anclado en root_pid (incluye root), según th32ParentProcessID actual.

    Si el padre ya terminó, los hijos suelen seguir referenciando su PID; el mapa hijo->padre
    permite alcanzarlos partiendo de root_pid como clave en la lista de hijos por padre.
    """
    if root_pid <= 0:
        return set()
    children = _windows_parent_to_children_map()
    stack = [root_pid]
    out: set[int] = set()
    while stack:
        p = stack.pop()
        if p in out:
            continue
        out.add(p)
        for c in children.get(p, ()):
            if c not in out:
                stack.append(c)
    return out


def _windows_subtree_kill_order(root_pid: int) -> list[int]:
    """
    Orden de terminación: primero descendientes más lejanos del root, el root al final.

    Evita matar el wrapper PortableApps antes que DeSmuME.exe (hijo).
    """
    desc = _windows_collect_descendant_pids(root_pid)
    if not desc:
        return [root_pid] if root_pid > 0 else []
    children = _windows_parent_to_children_map()
    depths: dict[int, int] = {root_pid: 0}
    stack = [root_pid]
    while stack:
        p = stack.pop()
        d = depths[p]
        for c in children.get(p, ()):
            if c in desc and c not in depths:
                depths[c] = d + 1
                stack.append(c)
    for p in desc:
        depths.setdefault(p, 0)
    return sorted(desc, key=lambda p: depths[p], reverse=True)


def _windows_pid_exists(pid: int) -> bool:
    """
    True solo si el proceso sigue ejecutándose.

    OpenProcess por sí solo no basta: un objeto proceso puede abrirse mientras el hilo
    principal ya terminó. Se usa GetExitCodeProcess; solo STILL_ACTIVE (259) indica ejecución.
    """
    if sys.platform != "win32" or pid <= 0:
        return False

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    OpenProcess = kernel32.OpenProcess
    OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    OpenProcess.restype = wintypes.HANDLE

    CloseHandle = kernel32.CloseHandle
    CloseHandle.argtypes = [wintypes.HANDLE]
    CloseHandle.restype = wintypes.BOOL

    GetExitCodeProcess = kernel32.GetExitCodeProcess
    GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    GetExitCodeProcess.restype = wintypes.BOOL

    h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return False

    exit_code = wintypes.DWORD()
    try:
        if not GetExitCodeProcess(h, ctypes.byref(exit_code)):
            return False
        return exit_code.value == STILL_ACTIVE
    finally:
        CloseHandle(h)


def _windows_subtree_has_live_process(root_pid: int | None) -> bool:
    if root_pid is None or root_pid <= 0:
        return False
    for pid in _windows_collect_descendant_pids(root_pid):
        if _windows_pid_exists(pid):
            return True
    return False


def _windows_taskkill_pid(pid: int, *, force: bool) -> None:
    if pid <= 0:
        return
    args = ["taskkill", "/PID", str(pid)]
    if force:
        args.append("/F")
    try:
        subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=45,
            creationflags=subprocess.CREATE_NO_WINDOW
            if hasattr(subprocess, "CREATE_NO_WINDOW")
            else 0,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def _windows_terminate_pid_session(pid: int) -> None:
    """Intento razonablemente ordenado y luego forzado para un PID concreto de la sesión."""
    if not _windows_pid_exists(pid):
        return
    _windows_taskkill_pid(pid, force=False)
    deadline = time.monotonic() + SESSION_TERMINATE_TIMEOUT
    while _windows_pid_exists(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    if _windows_pid_exists(pid):
        _windows_taskkill_pid(pid, force=True)
        time.sleep(0.05)


def _close_windows_game_session(session: GameSession) -> bool:
    """
    Termina el subárbolo anclado en windows_session_root_pid (hijos antes que el padre).

    No usa taskkill /IM; solo PIDs obtenidos del árbol de parentesco a partir de la sesión.
    """
    proc = session.proc
    root = session.windows_session_root_pid
    if root is None or root <= 0:
        root = proc.pid

    kill_order = _windows_subtree_kill_order(root)
    if not kill_order:
        kill_order = [root]

    for pid in kill_order:
        _windows_terminate_pid_session(pid)

    _reap_child_process(proc)

    survivors = [p for p in _windows_collect_descendant_pids(root) if _windows_pid_exists(p)]
    return len(survivors) == 0


def _linux_pgid_for_session(proc: subprocess.Popen) -> int:
    """PGID del proceso hijo (con start_new_session coincide con el grupo creado por setsid)."""
    try:
        return os.getpgid(proc.pid)
    except OSError:
        return proc.pid


def _signal_linux_process_group(pgid: int, sig: int) -> None:
    """Envía una señal al grupo; ESRCH = ya no hay miembros (caso normal tras salida)."""
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        return
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return
        raise


def _terminate_linux_process_group(pgid: int, proc: subprocess.Popen) -> None:
    """
    Termina el árbol lanzado bajo setsid (p. ej. AppImage): SIGTERM al PGID, espera, SIGKILL si sigue vivo.

    proc.terminate() solo alcanza el PID directo; el runtime puede seguir en hijos del mismo grupo.
    """
    if proc.poll() is not None:
        _reap_child_process(proc)
        return

    _signal_linux_process_group(pgid, signal.SIGTERM)

    deadline = time.monotonic() + SESSION_TERMINATE_TIMEOUT
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.1)

    if proc.poll() is None:
        _signal_linux_process_group(pgid, signal.SIGKILL)

    _reap_child_process(proc)


def _reap_child_process(proc: subprocess.Popen) -> None:
    try:
        proc.wait(timeout=5)
    except (subprocess.TimeoutExpired, OSError):
        pass


def _terminate_child_process(proc: subprocess.Popen) -> None:
    """Cierre estándar del hijo directo (Windows / macOS y fallback)."""
    if proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            pass
        deadline = time.monotonic() + SESSION_TERMINATE_TIMEOUT
        while proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.1)
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        _reap_child_process(proc)
    else:
        try:
            proc.wait(timeout=0)
        except (subprocess.TimeoutExpired, OSError):
            pass


_MIN_LINUX_MARKER_LEN = 12

_SYSTEM_EXE_PREFIXES = ("/bin/", "/usr/bin/", "/sbin/", "/usr/sbin/", "/lib/", "/usr/lib/")


def _new_session_marker() -> str:
    """Genera un marcador único por sesión exportado al entorno del proceso hijo."""
    return f"{ENV_SESSION_MARKER}={os.getpid()}-{secrets.token_hex(8)}"


def _is_path_within(path_str: str, base_dir: Path) -> bool:
    try:
        candidate = Path(path_str).resolve()
        root = base_dir.resolve()
        return candidate == root or root in candidate.parents
    except OSError:
        return False


def _linux_ancestor_pids() -> set[int]:
    """Devuelve el PID actual y todos sus ancestros en /proc para nunca señalarlos."""
    ancestors: set[int] = set()
    cur = os.getpid()
    while cur > 0 and cur not in ancestors:
        ancestors.add(cur)
        try:
            status = Path(f"/proc/{cur}/status").read_text(encoding="utf-8", errors="replace")
        except OSError:
            break
        next_pid = 0
        for line in status.splitlines():
            if line.startswith("PPid:"):
                raw = line.split(":", 1)[1].strip()
                if raw.isdigit():
                    next_pid = int(raw)
                break
        if next_pid <= 0 or next_pid == cur:
            break
        cur = next_pid
    return ancestors


def _linux_collect_session_markers(
    proc: subprocess.Popen,
    path_to_run: Path,
    linux_temp: tempfile.TemporaryDirectory[str] | None,
    *,
    include_desmume_workspace: bool = True,
    session_marker: str | None = None,
) -> frozenset[str]:
    """
    Rutas y token únicos solo de esta sesión (no PIDs): marcador MICRODS_SESSION_ID,
    dir tempfile, binario bajo ROOT/tempfile y mount AppImage.

    Nunca agrega binarios del sistema (/usr/bin/bash, /usr/bin/python3, etc.) ni
    rutas fuera del kit/temporal, evitando señalar procesos ajenos al emulador.

    include_desmume_workspace: False para sesiones mGBA (no mezclar barrido con 06_DESMUME_HOME).
    """
    out: set[str] = set()

    def _add(p: str) -> None:
        p = p.strip()
        if len(p) >= _MIN_LINUX_MARKER_LEN:
            out.add(p)

    if session_marker:
        _add(session_marker)

    temp_base: Path | None = None
    if linux_temp is not None:
        temp_base = Path(linux_temp.name)
        try:
            temp_base = temp_base.resolve()
        except OSError:
            pass
        _add(str(temp_base))
        _add(str(temp_base / path_to_run.name))
        try:
            _add(os.path.realpath(str(temp_base)))
        except OSError:
            pass

    for candidate in (path_to_run,):
        for resolved_str in (
            str(candidate.resolve()) if candidate.exists() else str(candidate),
            os.path.realpath(str(candidate)),
        ):
            if resolved_str.startswith(_SYSTEM_EXE_PREFIXES):
                continue
            if _is_path_within(resolved_str, ROOT) or (
                temp_base is not None and _is_path_within(resolved_str, temp_base)
            ):
                _add(resolved_str)

    exe_link = f"/proc/{proc.pid}/exe"
    try:
        exe = os.readlink(exe_link)
    except OSError:
        exe = ""
    if exe:
        try:
            rex = os.path.realpath(exe)
        except OSError:
            rex = exe
        m = re.match(r"^(/tmp/\.mount_[^/]+)", rex)
        if m:
            _add(m.group(1))
        elif temp_base is not None and not rex.startswith(_SYSTEM_EXE_PREFIXES):
            if _is_path_within(rex, temp_base):
                _add(rex)

    if include_desmume_workspace:
        try:
            _add(f"XDG_CONFIG_HOME={PORTABLE_DESMUME_HOME.resolve()}")
        except OSError:
            _add(f"XDG_CONFIG_HOME={PORTABLE_DESMUME_HOME}")

    return frozenset(out)


def _linux_read_proc_cmdline(pid: str) -> str:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
        return raw.replace(b"\0", b" ").decode("utf-8", errors="replace")
    except OSError:
        return ""


def _linux_read_proc_symlink(pid: str, name: str) -> str:
    try:
        return os.readlink(f"/proc/{pid}/{name}")
    except OSError:
        return ""


def _linux_read_proc_environ(pid: str, limit: int = 65536) -> str:
    try:
        with open(f"/proc/{pid}/environ", "rb") as fh:
            raw = fh.read(limit + 1)
        if len(raw) > limit:
            raw = raw[:limit]
        return raw.replace(b"\0", b" ").decode("utf-8", errors="replace")
    except OSError:
        return ""


def _linux_proc_scan_blob(pid: str) -> str:
    """Texto agregado para buscar coincidencias de marcadores (solo lectura /proc)."""
    parts = [
        _linux_read_proc_cmdline(pid),
        _linux_read_proc_symlink(pid, "cwd"),
        _linux_read_proc_symlink(pid, "exe"),
        _linux_read_proc_symlink(pid, "root"),
        _linux_read_proc_environ(pid),
    ]
    return "\n".join(parts)


def _linux_proc_is_zombie(pid: str) -> bool:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text()
        rp = raw.rfind(")")
        if rp == -1 or rp + 2 >= len(raw):
            return False
        return raw[rp + 2] == "Z"
    except (OSError, IndexError):
        return False


def _linux_text_matches_markers(text: str, markers: frozenset[str]) -> bool:
    for m in markers:
        if len(m) < _MIN_LINUX_MARKER_LEN:
            continue
        if m in text:
            return True
    return False


def _linux_list_pids_matching_markers(markers: frozenset[str]) -> list[int]:
    excluded_pids = _linux_ancestor_pids()
    found: list[int] = []
    try:
        names = os.listdir("/proc")
    except OSError as exc:
        print(
            f"No se pudo listar /proc (barrido de remanentes Linux omitido): {exc}",
            file=sys.stderr,
        )
        return []
    for name in names:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid in excluded_pids:
            continue
        if _linux_proc_is_zombie(name):
            continue
        blob = _linux_proc_scan_blob(name)
        if _linux_text_matches_markers(blob, markers):
            found.append(pid)
    return found


def _linux_signal_pids(pids: list[int], sig: int) -> None:
    for pid in pids:
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            continue
        except OSError as exc:
            if exc.errno in (errno.ESRCH, errno.EPERM):
                continue
            raise


def _linux_sweep_session_remnants(markers: frozenset[str]) -> None:
    """
    Tras killpg: remanentes AppImage (p. ej. dwarfs) pueden tener otro PGID.

    Solo se consideran procesos cuyo cmdline/cwd/exe/environ/root contiene algún marcador
    de sesión (rutas fijas de ESTE lanzamiento), nunca por nombre global tipo pkill dwarfs.
    """
    if platform.system() != "Linux" or not markers:
        return

    pids = _linux_list_pids_matching_markers(markers)
    _linux_signal_pids(pids, signal.SIGTERM)
    deadline = time.monotonic() + LINUX_REMNANT_SIGTERM_WAIT
    while time.monotonic() < deadline:
        if not _linux_list_pids_matching_markers(markers):
            break
        time.sleep(0.1)

    pids_kill = _linux_list_pids_matching_markers(markers)
    _linux_signal_pids(pids_kill, signal.SIGKILL)
    deadline_kill = time.monotonic() + LINUX_REMNANT_SIGKILL_WAIT
    while time.monotonic() < deadline_kill:
        if not _linux_list_pids_matching_markers(markers):
            break
        time.sleep(0.1)


def _linux_game_session(
    proc: subprocess.Popen,
    linux_temp: tempfile.TemporaryDirectory[str] | None,
    path_to_run: Path,
    rom: Path,
    *,
    session_kind: str,
    emulator_label: str,
    session_marker: str | None = None,
) -> GameSession:
    return GameSession(
        proc=proc,
        rom=rom,
        session_kind=session_kind,
        emulator_label=emulator_label,
        linux_temp=linux_temp,
        linux_pgid=_linux_pgid_for_session(proc),
        linux_cleanup_markers=_linux_collect_session_markers(
            proc,
            path_to_run,
            linux_temp,
            include_desmume_workspace=(session_kind == "nds"),
            session_marker=session_marker,
        ),
    )


def _start_desmume_game_session(emu: Path, rom: Path) -> GameSession | tuple[None, str]:
    """
    Lanza DeSmuME con la ROM .nds. Linux: SD ejecutable o copia temporal; reintento si noexec.
    """
    ok, err = validate_emulator(emu)
    if not ok:
        return None, err

    ensure_portable_storage_layout()
    sync_saves_from_canonical_to_native(rom)
    if platform.system() == "Windows":
        _configure_windows_desmume_for_launch(emu)

    system = platform.system()
    linux_temp: tempfile.TemporaryDirectory[str] | None = None
    path_to_run = emu

    if system == "Linux":
        session_marker = _new_session_marker()
        marker_env = {ENV_SESSION_MARKER: session_marker.split("=", 1)[1]}
        try:
            path_to_run, linux_temp = _resolve_linux_emulator_and_temp(emu)
        except OSError as exc:
            return None, (
                f"No se pudo preparar DeSmuME (copia temporal): {exc}\n"
                f"{emulator_paths_hint_brief()}"
            )

        try:
            proc = _popen_dsmume(path_to_run, rom, extra_env=marker_env)
        except OSError as exc:
            if linux_temp is None and _linux_exec_oserror_retry(exc):
                try:
                    path_to_run, linux_temp = _linux_copy_emulator_to_temp(emu)
                except OSError as exc2:
                    return None, (
                        f"No se pudo copiar DeSmuME a temporal seguro: {exc2}\n"
                        f"Fallo previo al ejecutar desde la SD: {exc}\n"
                        f"{emulator_paths_hint_brief()}"
                    )
                try:
                    proc = _popen_dsmume(path_to_run, rom, extra_env=marker_env)
                except OSError as exc3:
                    if linux_temp is not None:
                        try:
                            linux_temp.cleanup()
                        except OSError:
                            pass
                    return None, (
                        f"No se pudo lanzar DeSmuME tras copia temporal: {exc3}\n"
                        f"{emulator_paths_hint_brief()}"
                    )
                return _linux_game_session(
                    proc,
                    linux_temp,
                    path_to_run,
                    rom,
                    session_kind="nds",
                    emulator_label="DeSmuME",
                    session_marker=session_marker,
                )
            if linux_temp is not None:
                try:
                    linux_temp.cleanup()
                except OSError:
                    pass
            return None, (
                f"No se pudo lanzar DeSmuME: {exc}\n"
                f"{emulator_paths_hint_brief()}"
            )
        return _linux_game_session(
            proc,
            linux_temp,
            path_to_run,
            rom,
            session_kind="nds",
            emulator_label="DeSmuME",
            session_marker=session_marker,
        )

    if system == "Windows":
        inner = _windows_inner_desmume_exe(emu)
        if inner is not None:
            try:
                proc = _popen_dsmume(inner, rom, cwd=str(inner.parent))
            except OSError as exc:
                return None, (
                    f"No se pudo lanzar DeSmuME: {exc}\n"
                    f"{emulator_paths_hint_brief()}"
                )
            return GameSession(
                proc=proc,
                rom=rom,
                session_kind="nds",
                emulator_label="DeSmuME",
                linux_temp=None,
                windows_session_root_pid=proc.pid,
            )
        try:
            proc = _popen_dsmume(emu, rom)
        except OSError as exc:
            return None, (
                f"No se pudo lanzar DeSmuME: {exc}\n"
                f"{emulator_paths_hint_brief()}"
            )
        return GameSession(
            proc=proc,
            rom=rom,
            session_kind="nds",
            emulator_label="DeSmuME",
            linux_temp=None,
            windows_session_root_pid=proc.pid,
        )

    # Darwin: sin copia temporal.
    try:
        proc = _popen_dsmume(emu, rom)
    except OSError as exc:
        return None, (
            f"No se pudo lanzar DeSmuME: {exc}\n"
            f"{emulator_paths_hint_brief()}"
        )
    return GameSession(
        proc=proc,
        rom=rom,
        session_kind="nds",
        emulator_label="DeSmuME",
        linux_temp=None,
    )


def _start_mgba_game_session(emu: Path, rom: Path) -> GameSession | tuple[None, str]:
    """
    Lanza mGBA con la ROM .gba vía 02_SAVES/<slug>/save.gba (symlink o copia) para aislar .sav.
    Linux: mismo patrón que DeSmuME (AppImage en vfat/noexec).
    """
    ok, err = validate_mgba(emu)
    if not ok:
        return None, err

    ensure_portable_storage_layout()

    work = _prepare_mgba_work_rom(rom)
    if isinstance(work, tuple):
        return work
    work_rom = work

    system = platform.system()
    linux_temp: tempfile.TemporaryDirectory[str] | None = None
    path_to_run = emu

    if system == "Linux":
        session_marker = _new_session_marker()
        marker_env = {ENV_SESSION_MARKER: session_marker.split("=", 1)[1]}
        try:
            path_to_run, linux_temp = _resolve_linux_mgba_and_temp(emu)
        except OSError as exc:
            return None, (
                f"No se pudo preparar mGBA (copia temporal): {exc}\n{emulator_paths_hint_brief()}"
            )

        try:
            proc = _popen_mgba(path_to_run, work_rom, extra_env=marker_env)
        except OSError as exc:
            if linux_temp is None and _linux_exec_oserror_retry(exc):
                try:
                    path_to_run, linux_temp = _linux_copy_mgba_to_temp(emu)
                except OSError as exc2:
                    return None, (
                        f"No se pudo copiar mGBA a temporal seguro: {exc2}\n"
                        f"Fallo previo al ejecutar desde la SD: {exc}\n"
                        f"{emulator_paths_hint_brief()}"
                    )
                try:
                    proc = _popen_mgba(path_to_run, work_rom, extra_env=marker_env)
                except OSError as exc3:
                    if linux_temp is not None:
                        try:
                            linux_temp.cleanup()
                        except OSError:
                            pass
                    return None, (
                        f"No se pudo lanzar mGBA tras copia temporal: {exc3}\n"
                        f"{emulator_paths_hint_brief()}"
                    )
                return _linux_game_session(
                    proc,
                    linux_temp,
                    path_to_run,
                    rom,
                    session_kind="gba",
                    emulator_label="mGBA",
                    session_marker=session_marker,
                )
            if linux_temp is not None:
                try:
                    linux_temp.cleanup()
                except OSError:
                    pass
            return None, f"No se pudo lanzar mGBA: {exc}\n{emulator_paths_hint_brief()}"
        return _linux_game_session(
            proc,
            linux_temp,
            path_to_run,
            rom,
            session_kind="gba",
            emulator_label="mGBA",
            session_marker=session_marker,
        )

    if system == "Windows":
        try:
            proc = _popen_mgba(emu, work_rom)
        except OSError as exc:
            return None, f"No se pudo lanzar mGBA: {exc}\n{emulator_paths_hint_brief()}"
        return GameSession(
            proc=proc,
            rom=rom,
            session_kind="gba",
            emulator_label="mGBA",
            linux_temp=None,
            windows_session_root_pid=proc.pid,
        )

    try:
        proc = _popen_mgba(emu, work_rom)
    except OSError as exc:
        return None, f"No se pudo lanzar mGBA: {exc}\n{emulator_paths_hint_brief()}"
    return GameSession(
        proc=proc,
        rom=rom,
        session_kind="gba",
        emulator_label="mGBA",
        linux_temp=None,
    )


def start_game_session(desmume: Path, mgba: Path, rom: Path) -> GameSession | tuple[None, str]:
    """
    Enruta a DeSmuME (.nds) o mGBA (.gba) según extensión (comparación case-insensitive).
    """
    if not rom.is_file():
        return None, (
            f"ROM no encontrada: {rom}\n"
            f"{emulator_paths_hint_brief()}"
        )
    ext = rom.suffix.lower()
    if ext == ".nds":
        return _start_desmume_game_session(desmume, rom)
    if ext == ".gba":
        return _start_mgba_game_session(mgba, rom)
    return None, (
        "Extensión no soportada. Solo se admiten ROMs .nds (DeSmuME) o .gba (mGBA).\n"
        f"Archivo: {rom.name} (sufijo: {rom.suffix!r})\n"
        f"{emulator_paths_hint_brief()}"
    )


def close_game_session(session: GameSession | None) -> bool:
    """
    Cierra el proceso de la sesión; en Linux killpg + barrido de remanentes por marcadores.

    En Windows devuelve False si tras el intento de cierre siguen vivos PIDs del subárbolo
    de la sesión (no se declara éxito a la ligera).
    """
    if session is None:
        return True
    proc = session.proc
    ok = True
    if platform.system() == "Linux":
        if session.linux_pgid is not None:
            _terminate_linux_process_group(session.linux_pgid, proc)
        else:
            _terminate_child_process(proc)
        _linux_sweep_session_remnants(session.linux_cleanup_markers)
    elif platform.system() == "Windows":
        ok = _close_windows_game_session(session)
    else:
        _terminate_child_process(proc)
    if ok and session.session_kind == "nds":
        sync_saves_from_native_to_canonical(session.rom)
    session.cleanup_linux_temp()
    return ok


def session_finished(session: GameSession | None) -> bool:
    if session is None:
        return True
    if platform.system() == "Windows" and session.windows_session_root_pid is not None:
        return not _windows_subtree_has_live_process(session.windows_session_root_pid)
    return session.proc.poll() is not None


def sync_session_if_exited(session: GameSession | None) -> GameSession | None:
    """Si el hijo terminó solo, libera temporal Linux y devuelve None."""
    if session is None:
        return None
    if platform.system() == "Windows" and session.windows_session_root_pid is not None:
        if _windows_subtree_has_live_process(session.windows_session_root_pid):
            return session
        if session.session_kind == "nds":
            sync_saves_from_native_to_canonical(session.rom)
        session.cleanup_linux_temp()
        return None
    if session.proc.poll() is not None:
        if platform.system() == "Linux":
            _linux_sweep_session_remnants(session.linux_cleanup_markers)
        if session.session_kind == "nds":
            sync_saves_from_native_to_canonical(session.rom)
        session.cleanup_linux_temp()
        return None
    return session


def pick_rom(roms: list[Path], *, heading: str = "Elige ROM (01_ROMS)") -> Path | None:
    """Menú numerado: 0 = cancelar; 1..N = ROM (presentación limpia)."""
    total = len(roms)
    w = _menu_index_width(total)
    inner_cols = max(24, _ui_frame_width() - 6)
    print(ui_rule())
    print(ui_line(heading))
    print(ui_rule())
    print(ui_line_loose(f"  {0:0{w}d}.  Cancelar"))
    print(ui_rule())
    for i, rom in enumerate(roms, start=1):
        line = format_rom_menu_line(i, total, rom, columns=inner_cols)
        print(ui_line_loose("  " + line))
    print(ui_rule())
    while True:
        try:
            raw = input(f"Número [0-{total}]: ").strip()
        except EOFError:
            print()
            return None
        try:
            n = int(raw)
        except ValueError:
            print("Introduce un número entero válido.")
            continue
        if n == 0:
            return None
        if 1 <= n <= total:
            return roms[n - 1]
        print(f"Fuera de rango. Usa un número entre 0 y {total}.")


def open_path_in_file_manager(path: Path) -> tuple[bool, str]:
    """Abre una carpeta en el gestor de archivos del sistema (Linux/Windows/macOS)."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return False, f"No se pudo crear la carpeta: {path}\n{exc}"

    system = platform.system()
    try:
        if system == "Darwin":
            subprocess.Popen(
                ["open", str(path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        elif system == "Windows":
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(
                ["xdg-open", str(path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
    except OSError as exc:
        return False, f"No se pudo abrir la carpeta en el sistema: {path}\n{exc}"
    return True, ""


def list_roms_catalog_screen(roms: list[Path]) -> None:
    """Listado de catálogo solo inspección (no lanza emulador)."""
    n = len(roms)
    n_ds = sum(1 for p in roms if p.suffix.lower() == ".nds")
    n_gba = sum(1 for p in roms if p.suffix.lower() == ".gba")
    saves_n = count_detected_save_files()
    cheats_n = count_cheat_folders_with_files()
    inner_cols = max(24, _ui_frame_width() - 6)
    print()
    print(ui_rule())
    print(ui_line("Catálogo  (01_ROMS)"))
    print(ui_rule())
    print(ui_line(f"Catálogo: {n} ROMs · DS {n_ds} · GBA {n_gba}"))
    print(ui_line(f"Saves detectados: {saves_n} · Cheats (carpetas): {cheats_n}"))
    print(ui_rule())
    total = len(roms)
    for i, r in enumerate(roms, start=1):
        line = format_rom_menu_line(i, total, r, columns=inner_cols)
        print(ui_line_loose("  " + line))
    print(ui_rule())


def saves_submenu() -> None:
    """Submenú Saves: abrir carpeta, listar por juego, último mtime."""
    while True:
        print()
        print(ui_rule())
        print(ui_line("Saves"))
        print(ui_rule())
        print(ui_line("  1.  Abrir carpeta de saves (02_SAVES)"))
        print(ui_line("  2.  Ver saves por juego"))
        print(ui_line("  3.  Ver último save modificado"))
        print(ui_line("  4.  Volver"))
        print(ui_rule())
        try:
            raw = input("Saves [1-4]: ").strip()
        except EOFError:
            print()
            return
        if raw == "4":
            return
        if raw == "1":
            ok_open, msg_open = open_path_in_file_manager(SAVES_DIR)
            if ok_open:
                print(ui_line(f"Abierto: {SAVES_DIR.resolve()}"))
            else:
                print(msg_open, file=sys.stderr)
            continue
        if raw == "2":
            ensure_portable_storage_layout()
            print()
            print(ui_rule())
            print(ui_line("Saves por juego  (02_SAVES)"))
            print(ui_rule())
            if not SAVES_DIR.is_dir():
                print(ui_line("(carpeta no disponible)"))
                print(ui_rule())
                continue
            entries: list[str] = []
            try:
                for p in sorted(SAVES_DIR.iterdir(), key=lambda x: x.name.lower()):
                    if p.is_file() and p.suffix.lower() in (".dsv", ".sav"):
                        entries.append(p.name)
                    elif p.is_dir():
                        n_files = sum(1 for c in p.rglob("*") if c.is_file())
                        entries.append(f"{p.name}/  ({n_files} archivos)")
            except OSError as exc:
                print(ui_line(f"No se pudo listar: {exc}"))
                print(ui_rule())
                continue
            if not entries:
                print(ui_line("(vacío o sin entradas reconocibles)"))
            else:
                for e in entries[:40]:
                    print(ui_line(f"  · {e}"))
                if len(entries) > 40:
                    print(ui_line(f"  … y {len(entries) - 40} más"))
            print(ui_rule())
            continue
        if raw == "3":
            last = _last_modified_save_path()
            print()
            print(ui_rule())
            print(ui_line("Último save modificado"))
            print(ui_rule())
            if last is None:
                print(ui_line("(ninguno detectado bajo 02_SAVES)"))
            else:
                try:
                    mt = time.strftime("%Y-%m-%d %H:%M", time.localtime(last.stat().st_mtime))
                except OSError:
                    mt = "?"
                try:
                    rel = str(last.relative_to(SAVES_DIR))
                except ValueError:
                    rel = last.name
                print(ui_line(f"  {rel}"))
                print(ui_line(f"  mtime: {mt}"))
            print(ui_rule())
            continue
        print("Opción no válida. Usa 1–4.")


def cheats_submenu(roms: list[Path]) -> None:
    """Submenú Cheats: ver carpeta, listar juegos con cheats, crear carpeta."""
    slugs = assign_rom_slugs(roms)
    while True:
        print()
        print(ui_rule())
        print(ui_line("Cheats"))
        print(ui_rule())
        print(ui_line("  1.  Ver carpeta de cheats de un juego"))
        print(ui_line("  2.  Ver juegos con cheats detectados"))
        print(ui_line("  3.  Crear carpeta de cheats para un juego"))
        print(ui_line("  4.  Volver"))
        print(ui_rule())
        try:
            raw = input("Cheats [1-4]: ").strip()
        except EOFError:
            print()
            return
        if raw == "4":
            return
        if raw == "2":
            ensure_portable_storage_layout()
            found_slugs: list[tuple[str, Path]] = []
            if CHEATS_DIR.is_dir():
                for d in sorted(CHEATS_DIR.iterdir(), key=lambda x: x.name.lower()):
                    if not d.is_dir():
                        continue
                    has = any(d.glob(p) for p in ("*.cht", "*.dct", "*.dat", "*.txt", "*.xml"))
                    if has:
                        found_slugs.append((d.name, d))
            print()
            print(ui_rule())
            print(ui_line("Juegos con cheats detectados"))
            print(ui_rule())
            if not found_slugs:
                print(ui_line("(ninguna carpeta con archivos conocidos)"))
            else:
                for name, d in found_slugs[:50]:
                    print(ui_line(f"  · {name}"))
                if len(found_slugs) > 50:
                    print(ui_line(f"  … y {len(found_slugs) - 50} más"))
            print(ui_rule())
            continue
        if raw == "1" or raw == "3":
            chosen = pick_rom(roms, heading="Elige juego (06_CHEATS)")
            if chosen is None:
                print("Cancelado.")
                continue
            slug = slugs[chosen]
            cheat_dir = (CHEATS_DIR / slug).resolve()
            if raw == "3":
                if cheat_dir.is_dir() and any(cheat_dir.iterdir()):
                    print(ui_line(f"Ya existe: {cheat_dir}"))
                    print(ui_rule())
                    continue
                if not confirm_yes_no(f"¿Crear carpeta de cheats para «{slug}»?", default_no=True):
                    print("Cancelado.")
                    continue
                try:
                    cheat_dir.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    print(ui_line(f"No se pudo crear: {exc}"))
                    print(ui_rule())
                    continue
                print(ui_line(f"Creada: {cheat_dir}"))
                print(ui_rule())
                continue
            # raw == "1": ver carpeta
            cheat_dir.mkdir(parents=True, exist_ok=True)
            print()
            print(ui_rule())
            print(ui_line(f"Cheats · {visually_clean_rom_title(chosen)}"))
            print(ui_rule())
            print(ui_line(f"  ROM: {chosen.name}"))
            print(ui_line(f"  Ruta: {cheat_dir}"))
            found: list[Path] = []
            for pat in ("*.cht", "*.dct", "*.dat", "*.txt", "*.xml"):
                found.extend(cheat_dir.glob(pat))
            found = sorted({p.resolve() for p in found if p.is_file()}, key=lambda p: p.name.lower())
            if not found:
                print(ui_line("  (sin archivos .cht / .dct / .dat / .txt / .xml)"))
            else:
                for p in found:
                    print(ui_line(f"  - {p.name}"))
            print(ui_rule())
            continue
        print("Opción no válida. Usa 1–4.")


def energy_submenu(power_ui_tag: list[str]) -> None:
    """
    Linux: submenú energía (sin sudo). power_ui_tag es lista de un elemento: mutar a 'manual'
    tras un set exitoso para el panel.
    """
    while True:
        print()
        print(ui_rule())
        print(ui_line("Energía"))
        print(ui_rule())
        if platform.system() != "Linux":
            print(ui_line("Solo aplica en Linux (power-profiles-daemon)."))
            print(ui_rule())
            try:
                input("Enter para volver… ")
            except EOFError:
                print()
            return
        if not shutil.which("powerprofilesctl"):
            print(ui_line("powerprofilesctl: FALTA (no en PATH)."))
            print(ui_rule())
            try:
                input("Enter para volver… ")
            except EOFError:
                print()
            return
        cur = read_power_profile_active_name()
        cur_disp = _power_profile_reading_short(cur) if cur else "?"
        print(ui_line(f"  Perfil actual (get): {cur_disp}"))
        print(ui_rule())
        print(ui_line("  1.  Ver perfil actual (get)"))
        print(ui_line("  2.  Cambiar a balanced"))
        print(ui_line("  3.  Cambiar a performance"))
        if power_saver_profile_available():
            print(ui_line("  4.  Cambiar a power-saver"))
            print(ui_line("  5.  Volver"))
            max_o = 5
        else:
            print(ui_line("  4.  Volver"))
            max_o = 4
        print(ui_rule())
        try:
            raw = input(f"Energía [1-{max_o}]: ").strip()
        except EOFError:
            print()
            return
        if raw == str(max_o):
            return
        if raw == "1":
            print(ui_line(f"Perfil: {cur or '(sin lectura)'}"))
            print(ui_rule())
            continue
        profile_map: dict[str, str] = {
            "2": "balanced",
            "3": "performance",
        }
        if power_saver_profile_available():
            profile_map["4"] = "power-saver"
        tgt = profile_map.get(raw)
        if tgt is None:
            print("Opción no válida.")
            continue
        ok, err = set_power_profile(tgt)
        if ok:
            power_ui_tag[0] = "manual"
            print(ui_line(f"OK → {_power_profile_reading_short(tgt)}"))
        else:
            print(ui_line(err))
        print(ui_rule())


def tools_submenu() -> None:
    """Abrir rutas del kit (solo carpetas existentes / creación mínima ya usada en el kit)."""
    while True:
        print()
        print(ui_rule())
        print(ui_line("Herramientas"))
        print(ui_rule())
        print(ui_line("  1.  Abrir carpeta raíz del kit"))
        print(ui_line("  2.  Abrir ROMs (01_ROMS)"))
        print(ui_line("  3.  Abrir saves (02_SAVES)"))
        print(ui_line("  4.  Abrir cheats (06_CHEATS)"))
        print(ui_line("  5.  Volver"))
        print(ui_rule())
        try:
            raw = input("Herramientas [1-5]: ").strip()
        except EOFError:
            print()
            return
        if raw == "5":
            return
        paths = {
            "1": ROOT,
            "2": ROMS_DIR,
            "3": SAVES_DIR,
            "4": CHEATS_DIR,
        }
        p = paths.get(raw)
        if p is None:
            print("Opción no válida.")
            continue
        ensure_portable_storage_layout()
        ok_open, msg_open = open_path_in_file_manager(p)
        if ok_open:
            print(ui_line(f"Abierto: {p.resolve()}"))
        else:
            print(msg_open, file=sys.stderr)


def format_emulator_process_hint() -> str:
    """Pista breve de procesos emulador (Linux pgrep); otro SO: mensaje corto."""
    if platform.system() != "Linux":
        return "(listado de procesos solo en Linux)"
    seen: set[str] = set()
    lines_out: list[str] = []
    for needle in ("desmume", "mGBA", "mgba"):
        try:
            r = subprocess.run(
                ["pgrep", "-af", needle],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
                timeout=3,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        for line in (r.stdout or "").strip().splitlines():
            line = line.strip()
            if line and line not in seen:
                seen.add(line)
                lines_out.append(line)
            if len(lines_out) >= 2:
                break
        if len(lines_out) >= 2:
            break
    if not lines_out:
        return "(ninguno detectado)"
    joined = " | ".join(lines_out)
    w = _ui_frame_width() - 8
    if len(joined) > w:
        return joined[: max(1, w - 1)] + "…"
    return joined


def diagnostics_screen(
    roms: list[Path],
    desmume: Path,
    mgba: Path,
    session: GameSession | None,
    *,
    active: bool,
) -> None:
    """Pantalla de diagnóstico solo lectura."""
    n = len(roms)
    n_ds = sum(1 for p in roms if p.suffix.lower() == ".nds")
    n_gba = sum(1 for p in roms if p.suffix.lower() == ".gba")
    saves_n = count_detected_save_files()
    cheats_n = count_cheat_folders_with_files()
    ok_d, _ = validate_emulator(desmume)
    ok_m, _ = validate_mgba(mgba)
    pp = shutil.which("powerprofilesctl") is not None
    prof = read_power_profile_active_name() if pp else None
    print()
    print(ui_rule())
    print(ui_line("Diagnóstico  (solo lectura)"))
    print(ui_rule())
    print(ui_line(f"  SO: {platform.system()} {platform.release()}"))
    print(ui_line(f"  Raíz kit: {ROOT}"))
    print(ui_line(f"  ROMs: {ROMS_DIR}"))
    print(ui_line(f"  Saves: {SAVES_DIR}"))
    print(ui_line(f"  Cheats: {CHEATS_DIR}"))
    print(ui_rule())
    print(ui_line(f"  ROMs total: {n}  ·  DS: {n_ds}  ·  GBA: {n_gba}"))
    print(ui_line(f"  Saves detectados: {saves_n}  ·  Cheats (carpetas): {cheats_n}"))
    print(ui_rule())
    print(ui_line(f"  DeSmuME: {'OK' if ok_d else 'FALTA'}"))
    print(ui_line(f"  mGBA: {'OK' if ok_m else 'FALTA'}"))
    print(ui_line(f"  powerprofilesctl: {'OK' if pp else 'FALTA'}"))
    print(ui_line(f"  Perfil energía (get): {prof or '(n/a)'}"))
    print(ui_rule())
    print(ui_line(f"  Sesión activa: {'sí' if active else 'no'}"))
    if active and session is not None:
        print(ui_line(f"  Emulador: {session.emulator_label}"))
        print(ui_line(f"  Juego: {visually_clean_rom_title(session.rom)}"))
        print(ui_line(f"  Archivo: {session.rom.name}"))
    print(ui_line(f"  Procesos (pista): {format_emulator_process_hint()}"))
    print(ui_rule())
    try:
        input("Enter para volver al menú… ")
    except EOFError:
        print()


def confirm_yes_no(prompt: str, default_no: bool = True) -> bool:
    suf = " [s/N]: " if default_no else " [S/n]: "
    try:
        raw = input(prompt + suf).strip().lower()
    except EOFError:
        print()
        return not default_no
    if not raw:
        return not default_no
    return raw in ("s", "si", "sí", "y", "yes")


def set_power_profile(profile: str) -> tuple[bool, str]:
    """
    Linux: `powerprofilesctl set <perfil>` sin sudo (lista cerrada de perfiles).
    Otros SO: no-op (éxito). Errores devueltos en texto breve para submenú Energía.
    """
    if profile not in _ALLOWED_POWER_PROFILES:
        return False, f"Perfil no permitido: {profile!r}"
    if platform.system() != "Linux":
        return True, ""
    if not shutil.which("powerprofilesctl"):
        return False, "powerprofilesctl no está en PATH (FALTA)."
    cmd = ["powerprofilesctl", "set", profile]
    try:
        completed = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=_POWERPROFILECTL_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired:
        return False, "Timeout al ejecutar powerprofilesctl set."
    except OSError as exc:
        return False, f"No se pudo ejecutar powerprofilesctl: {exc}"
    if completed.returncode != 0:
        err = (completed.stderr or completed.stdout or "").strip()
        hint = err.splitlines()[0] if err else "(sin detalle)"
        if len(hint) > 100:
            hint = hint[:99] + "…"
        return (
            False,
            f"Fallo al cambiar perfil (código {completed.returncode}): {hint}",
        )
    return True, ""


def read_power_profile_active_name() -> str | None:
    """
    Linux: lectura del perfil activo vía `powerprofilesctl get` (sin sudo).
    None si no aplica, no hay binario o falla la lectura.
    """
    if platform.system() != "Linux":
        return None
    if not shutil.which("powerprofilesctl"):
        return None
    try:
        completed = subprocess.run(
            ["powerprofilesctl", "get"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0 or not (completed.stdout or "").strip():
        return None
    line = (completed.stdout or "").strip().splitlines()[0].strip()
    return line or None


def _power_profile_reading_short(name: str) -> str:
    """Etiqueta corta para lectura del sistema (get)."""
    key = name.lower().strip()
    if key == "performance":
        return "PERF"
    if key == "balanced":
        return "BAL"
    if key == "power-saver":
        return "AHO"
    if len(name) > 12:
        return name[:11] + "…"
    return name


def build_power_compact_line(power_ui_tag: str) -> str | None:
    """
    Linux: `PERF|BAL|AHO|… · sistema|manual|launcher`, o `?` si no se lee get.
    power_ui_tag: origen semántico del último cambio relevante para la UI.
    """
    if platform.system() != "Linux":
        return None
    sysn = read_power_profile_active_name()
    if not sysn:
        return "?"
    short = _power_profile_reading_short(sysn)
    return f"{short} · {power_ui_tag}"


def _shutdown_session_before_launcher_exit(session: GameSession | None) -> None:
    """
    Al salir del launcher (menú, Ctrl+C, etc.): sincroniza y cierra emulador si sigue vivo,
    reutilizando close_game_session (sin preguntas).
    """
    try:
        s = sync_session_if_exited(session)
        if s is not None and not session_finished(s):
            close_game_session(s)
    except Exception as exc:
        print(ui_line(f"Aviso: cierre de sesión al salir del launcher: {exc}"), file=sys.stderr)


def main(argv: list[str] | None = None, *, default_root: Path | None = None) -> int:
    args = parse_args(argv)
    if args.root is not None:
        resolved_root = args.root
    elif os.environ.get(ENV_ROOT, "").strip():
        resolved_root = Path(os.environ[ENV_ROOT].strip())
    elif default_root is not None:
        resolved_root = default_root
    else:
        resolved_root = Path(__file__).resolve().parent
    configure_root(resolved_root)

    desmume = emulator_for_current_os()
    mgba = mgba_emulator_for_current_os()
    if desmume is None or mgba is None:
        print(
            f"Sistema no soportado: {platform.system()!r}. "
            "Use Windows, Linux o macOS (Darwin).\n"
            f"{emulator_paths_hint()}",
            file=sys.stderr,
        )
        return 1

    ensure_portable_storage_layout()
    migrate_legacy_save_files()

    roms = list_roms()
    if not roms:
        if not ROMS_DIR.is_dir():
            print(
                f"No existe la carpeta de ROMs: {ROMS_DIR}\n"
                "Crea 01_ROMS en la raíz del kit y coloca ahí los .nds y/o .gba.\n"
                f"{emulator_paths_hint()}"
            )
        else:
            print(
                "No hay archivos .nds ni .gba en 01_ROMS.\n"
                f"{emulator_paths_hint()}"
            )
        return 1

    needs_desmume = any(p.suffix.lower() == ".nds" for p in roms)
    needs_mgba = any(p.suffix.lower() == ".gba" for p in roms)
    if needs_desmume:
        ok, err = validate_emulator(desmume)
        if not ok:
            print(err, file=sys.stderr)
            return 1
    if needs_mgba:
        ok, err = validate_mgba(mgba)
        if not ok:
            print(err, file=sys.stderr)
            return 1

    session: GameSession | None = None
    # "sistema" = solo lectura en panel; "manual" = último cambio vía submenú Energía.
    power_ui_tag = ["sistema"]

    try:
        while True:
            session = sync_session_if_exited(session)
            active = session is not None and not session_finished(session)
            saves_n = count_detected_save_files()
            cheats_n = count_cheat_folders_with_files()
            power_compact = build_power_compact_line(power_ui_tag[0])

            print()
            print_launcher_header(
                roms=roms,
                saves_n=saves_n,
                cheats_n=cheats_n,
                power_compact=power_compact,
            )
            print_session_panel(
                session,
                active=active,
                power_compact=power_compact,
                roms=roms,
            )
            print()
            print_main_menu(active=active)

            try:
                choice = input("Opción [1-9]: ").strip()
            except EOFError:
                print()
                choice = "9"

            if choice == "1":
                list_roms_catalog_screen(roms)
                continue

            if choice == "2":
                chosen = pick_rom(roms, heading="Jugar / Cambiar — elige ROM")
                if chosen is None:
                    print("Cancelado.")
                    continue
                idx = roms.index(chosen) + 1
                inner_cols = max(24, _ui_frame_width() - 6)
                print()
                print(ui_rule())
                if active and session is not None:
                    print(ui_line("Cambiar de juego"))
                    print(ui_rule())
                    print(
                        ui_line(
                            f"  Actual:  {session.emulator_label}  ·  "
                            f"{visually_clean_rom_title(session.rom)}"
                        )
                    )
                    print(ui_line(f"  Archivo: {session.rom.name}"))
                    preview_new = format_rom_menu_line(
                        idx, len(roms), chosen, columns=inner_cols
                    )
                    print(ui_line_loose("  Nuevo:    " + preview_new))
                    print(ui_rule())
                    if not confirm_yes_no(
                        "¿Cerrar la sesión actual y abrir este juego?",
                        default_no=True,
                    ):
                        print("Cancelado.")
                        continue
                    print(ui_line("Cerrando sesión…"))
                    closed_switch = close_game_session(session)
                    if not closed_switch:
                        print(
                            "No se pudo cerrar la sesión; no se abre el nuevo juego.",
                            file=sys.stderr,
                        )
                        continue
                    session = None
                    print(ui_line("Abriendo nueva sesión…"))
                    print(ui_rule())
                    preview = format_rom_menu_line(
                        idx, len(roms), chosen, columns=inner_cols
                    )
                    print(ui_line_loose("  " + preview))
                    print(ui_rule())
                else:
                    print(ui_line("Confirmar lanzamiento"))
                    print(ui_rule())
                    preview = format_rom_menu_line(
                        idx, len(roms), chosen, columns=inner_cols
                    )
                    print(ui_line_loose("  " + preview))
                    print(ui_rule())
                    if not confirm_yes_no("¿Lanzar este juego?", default_no=True):
                        print("Cancelado.")
                        continue
                started = start_game_session(desmume, mgba, chosen)
                if isinstance(started, tuple):
                    print(started[1], file=sys.stderr)
                    continue
                session = started
                print(ui_line(f"{session.emulator_label} en marcha."))
                print(ui_rule())
                continue

            if choice == "3":
                if not active or session is None:
                    print()
                    print(ui_rule())
                    print(ui_line("Cerrar sesión"))
                    print(ui_rule())
                    print(ui_line("No hay sesión activa."))
                    print(ui_rule())
                    continue
                title = visually_clean_rom_title(session.rom)
                print()
                print(ui_rule())
                print(ui_line(f"Cerrando {session.emulator_label} · {title}…"))
                print(ui_rule())
                closed_ok = close_game_session(session)
                if closed_ok:
                    session = None
                    print(ui_line("Sesión cerrada."))
                    print(ui_line("Save: OK"))
                    print(ui_rule())
                else:
                    print(
                        ui_line(
                            "No se confirmó el cierre completo (revisa procesos del emulador)."
                        ),
                        file=sys.stderr,
                    )
                    print(ui_rule())
                continue

            if choice == "4":
                saves_submenu()
                continue

            if choice == "5":
                cheats_submenu(roms)
                continue

            if choice == "6":
                energy_submenu(power_ui_tag)
                continue

            if choice == "7":
                tools_submenu()
                continue

            if choice == "8":
                diagnostics_screen(roms, desmume, mgba, session, active=active)
                continue

            if choice == "9":
                session = sync_session_if_exited(session)
                if session is not None and not session_finished(session):
                    if confirm_yes_no(
                        "Hay una sesión de juego activa. ¿Cerrarla antes de salir?",
                        default_no=False,
                    ):
                        if close_game_session(session):
                            print("Sesión cerrada. Hasta luego.")
                        else:
                            print(
                                "La sesión no se cerró por completo; saliendo de todos modos. "
                                "Comprueba procesos del emulador en el Administrador de tareas.",
                                file=sys.stderr,
                            )
                            print("Hasta luego.")
                        return 0
                    print("Salida cancelada (la sesión sigue activa).")
                    continue
                print("Hasta luego.")
                return 0

            print("Opción no válida. Elige un número del 1 al 9.")

    except KeyboardInterrupt:
        print()
        print(ui_rule())
        print(ui_line("Interrupción (Ctrl+C). Cerrando..."))
        print(ui_rule())
        return 0
    finally:
        _shutdown_session_before_launcher_exit(session)


def cli_main(argv: list[str] | None = None) -> int:
    """Entry point del paquete instalado: usa CWD como raíz por defecto."""
    return main(argv, default_root=Path.cwd())


if __name__ == "__main__":
    raise SystemExit(main())
