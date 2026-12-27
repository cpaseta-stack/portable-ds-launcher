"""Windows-specific integration and synthetic E2E tests."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from portable_ds_launcher import __version__, launcher

pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="Windows-only integration checks",
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_windows_ds_card_bat_version_with_spaces(tmp_path: Path) -> None:
    wrap_dir = tmp_path / "portable card dir"
    wrap_dir.mkdir()
    bat_dst = wrap_dir / "DS_CARD.bat"
    shutil.copy2(REPO_ROOT / "wrappers" / "DS_CARD.bat", bat_dst)

    env = os.environ.copy()
    scripts_dir = str(Path(sys.executable).resolve().parent)
    env["PATH"] = scripts_dir + os.pathsep + env.get("PATH", "")

    proc = subprocess.run(
        ["cmd.exe", "/c", str(bat_dst), "--version"],
        cwd=str(wrap_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    assert __version__ in proc.stdout
    assert not (wrap_dir / "__pycache__").exists()


def test_windows_desmume_ini_utf8_bom_generation(tmp_path: Path) -> None:
    card = tmp_path / "card"
    (card / "01_ROMS").mkdir(parents=True)
    launcher.configure_root(card)
    launcher.ensure_portable_storage_layout()

    emu_dir = tmp_path / "win_desmume"
    emu_dir.mkdir()
    fake_exe = emu_dir / "DeSmuMEPortable.exe"
    fake_exe.write_bytes(b"")

    launcher._configure_windows_desmume_for_launch(fake_exe)
    ini_path = emu_dir / "desmume.ini"
    assert ini_path.is_file()
    raw = ini_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert "[PathSettings]" in raw.decode("utf-8-sig")


@pytest.mark.e2e
def test_e2e_windows_synthetic_session_and_subtree_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    card = tmp_path / "card"
    roms = card / "01_ROMS"
    roms.mkdir(parents=True)
    dummy_rom = roms / "001 - Synthetic Demo (World).nds"
    dummy_rom.write_text("import time; time.sleep(30)\n", encoding="utf-8")

    launcher.configure_root(card)
    launcher.ensure_portable_storage_layout()

    # Do not write desmume.ini next to the Python interpreter executable.
    monkeypatch.setattr(launcher, "_configure_windows_desmume_for_launch", lambda _p: None)

    fake_emu = Path(sys.executable)
    started = launcher.start_game_session(fake_emu, card / "missing_mgba.exe", dummy_rom)
    assert not isinstance(started, tuple), started

    try:
        time.sleep(0.3)
        assert launcher.session_finished(started) is False
        assert launcher.close_game_session(started) is True
        assert launcher.session_finished(started) is True
    finally:
        if not launcher.session_finished(started):
            launcher.close_game_session(started)
