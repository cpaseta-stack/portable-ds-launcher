"""Unit tests for portable save layout, migration, INI rewriting, and GBA isolation."""

from __future__ import annotations

import configparser
import os
import sys
import time
from pathlib import Path

import pytest

from portable_ds_launcher import launcher


@pytest.fixture
def card_root(tmp_path: Path) -> Path:
    root = tmp_path / "card"
    (root / "01_ROMS").mkdir(parents=True)
    launcher.configure_root(root)
    launcher.ensure_portable_storage_layout()
    return root


def test_ensure_portable_storage_layout_creates_expected_dirs(card_root: Path) -> None:
    for name in ("02_SAVES", "03_STATES", "06_DESMUME_HOME", "06_CHEATS"):
        assert (card_root / name).is_dir()


def test_migrate_legacy_save_files_moves_and_resolves_mtime(card_root: Path) -> None:
    roms = card_root / "01_ROMS"
    now = time.time()

    # Loose .dsv newer than canonical copy -> loose replaces canonical
    canon_dsv = card_root / "02_SAVES" / "alpha.dsv"
    canon_dsv.write_bytes(b"OLD_DSV")
    os.utime(canon_dsv, (now - 100, now - 100))

    loose_dsv = roms / "alpha.dsv"
    loose_dsv.write_bytes(b"NEW_DSV")
    os.utime(loose_dsv, (now, now))

    # Loose .ds2 state -> moved to 03_STATES
    loose_state = roms / "alpha.ds2"
    loose_state.write_bytes(b"STATE2")

    # Legacy Windows App/DeSmuME/Battery/*.dsv -> copied to 02_SAVES
    legacy_bat = card_root / "03_WINDOWS" / "desmume" / "App" / "DeSmuME" / "Battery"
    legacy_bat.mkdir(parents=True)
    (legacy_bat.parent / "DeSmuME.exe").write_bytes(b"STUB")
    win_exe = card_root / "03_WINDOWS" / "desmume" / "DeSmuMEPortable.exe"
    win_exe.write_bytes(b"STUB")
    (legacy_bat / "legacy_win.dsv").write_bytes(b"WIN_DSV")

    # Loose GBA .sav -> moved to 02_SAVES/<slug>/save.sav
    gba_rom = roms / "001 - Demo GBA (World).gba"
    gba_rom.write_bytes(b"SYNTHETIC_GBA")
    loose_sav = roms / "001 - Demo GBA (World).sav"
    loose_sav.write_bytes(b"GBA_BATTERY")

    launcher.migrate_legacy_save_files()

    assert not loose_dsv.exists()
    assert canon_dsv.read_bytes() == b"NEW_DSV"
    assert not loose_state.exists()
    assert (card_root / "03_STATES" / "alpha.ds2").read_bytes() == b"STATE2"
    assert (card_root / "02_SAVES" / "legacy_win.dsv").read_bytes() == b"WIN_DSV"
    assert not loose_sav.exists()
    assert (card_root / "02_SAVES" / "Demo GBA" / "save.sav").read_bytes() == b"GBA_BATTERY"


@pytest.mark.parametrize("sysname", ["Linux", "Darwin", "Windows"])
def test_sync_saves_roundtrip_across_os_modes(
    card_root: Path, monkeypatch: pytest.MonkeyPatch, sysname: str
) -> None:
    monkeypatch.setattr(launcher.platform, "system", lambda: sysname)
    rom = card_root / "01_ROMS" / "001 - Sync Test.nds"
    rom.write_bytes(b"SYNTHETIC_NDS")
    (card_root / "02_SAVES" / "001 - Sync Test.dsv").write_bytes(b"CANON_DSV")
    (card_root / "03_STATES" / "001 - Sync Test.ds0").write_bytes(b"CANON_STATE0")

    launcher.sync_saves_from_canonical_to_native(rom)

    if sysname == "Linux":
        ws = card_root / "06_DESMUME_HOME" / "desmume"
        assert (ws / "001 - Sync Test.dsv").read_bytes() == b"CANON_DSV"
        assert (ws / "001 - Sync Test.ds0").read_bytes() == b"CANON_STATE0"
        (ws / "001 - Sync Test.dsv").write_bytes(b"UPDATED_LINUX")
    elif sysname == "Darwin":
        assert (rom.parent / "001 - Sync Test.dsv").read_bytes() == b"CANON_DSV"
        assert (rom.parent / "001 - Sync Test.ds0").read_bytes() == b"CANON_STATE0"
        (rom.parent / "001 - Sync Test.dsv").write_bytes(b"UPDATED_DARWIN")
    else:
        now = time.time()
        leg = rom.parent / "001 - Sync Test.dsv"
        leg.write_bytes(b"UPDATED_WINDOWS")
        os.utime(leg, (now + 50, now + 50))

    launcher.sync_saves_from_native_to_canonical(rom)
    expected = f"UPDATED_{sysname.upper()}".encode("ascii")
    assert (card_root / "02_SAVES" / "001 - Sync Test.dsv").read_bytes() == expected


def test_apply_windows_desmume_pathsettings_preserves_sections(card_root: Path) -> None:
    emu_exe = card_root / "03_WINDOWS" / "desmume" / "App" / "DeSmuME" / "DeSmuME.exe"
    emu_exe.parent.mkdir(parents=True)
    emu_exe.write_bytes(b"STUB")
    ini = emu_exe.parent / "desmume.ini"
    ini.write_text("[General]\nLanguage=1\n", encoding="utf-8-sig")

    launcher._apply_windows_desmume_pathsettings(emu_exe)

    raw = ini.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    cp = configparser.ConfigParser(interpolation=None, delimiters=("=",), strict=False)
    cp.optionxform = str  # type: ignore[assignment]
    cp.read_string(raw.decode("utf-8-sig"))
    assert cp.get("General", "Language") == "1"
    assert cp.get("PathSettings", "Battery") == str((card_root / "02_SAVES").resolve())
    assert cp.get("PathSettings", "States") == str((card_root / "03_STATES").resolve())
    assert cp.get("PathSettings", "StateSlots") == str((card_root / "03_STATES").resolve())
    assert cp.get("PathSettings", "Roms") == str((card_root / "01_ROMS").resolve())


def test_prepare_mgba_work_rom_symlink_and_cheat_link(card_root: Path) -> None:
    rom = card_root / "01_ROMS" / "001 - Sample GBA (World).gba"
    rom.write_bytes(b"SYNTHETIC_GBA")
    cheat_dir = card_root / "06_CHEATS" / "Sample GBA"
    cheat_dir.mkdir(parents=True)
    cheat_file = cheat_dir / "cheats.cht"
    cheat_file.write_text("SYNTHETIC_CHEAT", encoding="utf-8")

    launch = launcher._prepare_mgba_work_rom(rom)
    assert isinstance(launch, Path)
    assert launch == (card_root / "02_SAVES" / "Sample GBA").resolve() / "save.gba"
    dest_cht = launch.parent / "save.cht"
    if sys.platform != "win32" or launch.is_symlink():
        assert launch.is_symlink()
        assert launch.resolve() == rom.resolve()
        assert dest_cht.is_symlink()
        assert dest_cht.resolve() == cheat_file.resolve()
    else:
        # Unprivileged Windows accounts cannot create symlinks; verify copy fallback.
        assert launch.read_bytes() == b"SYNTHETIC_GBA"
        assert dest_cht.read_text(encoding="utf-8") == "SYNTHETIC_CHEAT"


def test_prepare_mgba_work_rom_falls_back_to_copy_when_symlink_fails(
    card_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rom = card_root / "01_ROMS" / "001 - Copy Fallback (World).gba"
    rom.write_bytes(b"SYNTHETIC_GBA_BYTES")

    def _fail_symlink(self: Path, target: Path, target_is_directory: bool = False) -> None:
        raise OSError("symlinks disabled")

    monkeypatch.setattr(Path, "symlink_to", _fail_symlink)
    launch = launcher._prepare_mgba_work_rom(rom)
    assert isinstance(launch, Path)
    assert not launch.is_symlink()
    assert launch.read_bytes() == b"SYNTHETIC_GBA_BYTES"
