"""Unit tests for ROM discovery, title cleaning, slugging, and counters."""

from __future__ import annotations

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


def test_list_roms_case_insensitive_and_numeric_order(card_root: Path) -> None:
    roms = card_root / "01_ROMS"
    (roms / "010 - Beta Game (USA).NDS").write_bytes(b"SYNTHETIC")
    (roms / "002 - Alpha Game (World).gba").write_bytes(b"SYNTHETIC")
    (roms / "Unnumbered Zeta.nds").write_bytes(b"SYNTHETIC")
    (roms / "notes.txt").write_text("ignored", encoding="utf-8")

    found = launcher.list_roms()
    assert [p.name for p in found] == [
        "002 - Alpha Game (World).gba",
        "010 - Beta Game (USA).NDS",
        "Unnumbered Zeta.nds",
    ]


def test_visually_clean_rom_title_strips_prefix_and_region_without_renaming(card_root: Path) -> None:
    rom = card_root / "01_ROMS" / "001 - Synthetic Quest (Eng) (USA).nds"
    rom.write_bytes(b"SYNTHETIC")

    assert launcher.visually_clean_rom_title(rom) == "Synthetic Quest"
    assert rom.exists()

    rom_tail = card_root / "01_ROMS" / "002 - Star Runner Eur.gba"
    rom_tail.write_bytes(b"SYNTHETIC")
    assert launcher.visually_clean_rom_title(rom_tail) == "Star Runner"


def test_filesystem_slug_sanitizes_unsafe_chars_and_truncates() -> None:
    slug = launcher.filesystem_slug('Bad:Name/With*Chars?<>|."  ')
    assert all(ch not in slug for ch in '<>:"/\\|?*')
    assert not slug.endswith((" ", "."))
    assert launcher.filesystem_slug("   ...   ") == "rom"
    assert len(launcher.filesystem_slug("A" * 120, max_len=32)) == 32


def test_assign_rom_slugs_disambiguates_collisions_with_crc16(card_root: Path) -> None:
    r1 = card_root / "01_ROMS" / "001 - Duplicate Title (Eng).gba"
    r2 = card_root / "01_ROMS" / "002 - Duplicate Title (Esp).gba"
    r3 = card_root / "01_ROMS" / "003 - Unique Title (World).nds"
    for r in (r1, r2, r3):
        r.write_bytes(b"SYNTHETIC")

    slugs = launcher.assign_rom_slugs([r1, r2, r3])
    assert slugs[r3] == "Unique Title"
    assert slugs[r1].startswith("Duplicate Title__")
    assert slugs[r2].startswith("Duplicate Title__")
    assert slugs[r1] != slugs[r2]
    assert len(slugs[r1].split("__", 1)[1]) == 4


def test_format_rom_menu_line_and_truncation(card_root: Path) -> None:
    rom = card_root / "01_ROMS" / "001 - Very Long Synthetic Game Title For Narrow Terminals.nds"
    rom.write_bytes(b"SYNTHETIC")

    line = launcher.format_rom_menu_line(1, 12, rom, columns=36)
    assert line.startswith("01.   DS  |  ")
    assert line.endswith("…")


def test_count_detected_saves_and_cheats(card_root: Path) -> None:
    (card_root / "02_SAVES" / "sample.dsv").write_bytes(b"DSV")
    gba_dir = card_root / "02_SAVES" / "Sample GBA"
    gba_dir.mkdir(parents=True)
    (gba_dir / "save.sav").write_bytes(b"SAV")
    (gba_dir / "ignored.bin").write_bytes(b"BIN")

    cheat_with = card_root / "06_CHEATS" / "Sample GBA"
    cheat_with.mkdir(parents=True)
    (cheat_with / "cheats.cht").write_text("cheat", encoding="utf-8")
    (card_root / "06_CHEATS" / "Empty Game").mkdir(parents=True)

    assert launcher.count_detected_save_files() == 2
    assert launcher.count_cheat_folders_with_files() == 1
