"""End-to-end tests using 100% synthetic placeholder ROMs and stub emulators."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from portable_ds_launcher import launcher

pytestmark = pytest.mark.e2e


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        stat_text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        rp = stat_text.rfind(")")
        if rp != -1 and rp + 2 < len(stat_text) and stat_text[rp + 2] == "Z":
            return False
    except OSError:
        pass
    return True


def _wait_for_file(path: Path, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file() and path.stat().st_size > 0:
            return
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for file: {path}")


@pytest.mark.skipif(sys.platform != "linux", reason="Linux E2E stub process lifecycle test")
def test_e2e_nds_non_exec_temp_copy_save_sync_and_detached_remnant_cleanup(tmp_path: Path) -> None:
    root = tmp_path / "nds_card"
    roms = root / "01_ROMS"
    roms.mkdir(parents=True)
    rom = roms / "001 - Synthetic DS (World).nds"
    rom.write_bytes(b"SYNTHETIC_NDS_ROM")

    grandchild_pid_file = tmp_path / "grandchild.pid"
    stub_dir = root / "04_LINUX" / "desmume"
    stub_dir.mkdir(parents=True)
    stub_emu = stub_dir / "desmume"
    stub_emu.write_text(
        f"""#!/usr/bin/env python3
import os, signal, subprocess, sys, time
from pathlib import Path

running = True
def _stop(_s, _f):
    global running
    running = False
signal.signal(signal.SIGTERM, _stop)

rom = Path(sys.argv[1])
xdg = os.environ["XDG_CONFIG_HOME"]
ws = Path(xdg) / "desmume"
ws.mkdir(parents=True, exist_ok=True)
(ws / f"{{rom.stem}}.dsv").write_bytes(b"E2E_DSV_DATA")
(ws / f"{{rom.stem}}.ds1").write_bytes(b"E2E_DS1_STATE")

# Spawn a detached helper in a separate PGID inheriting MICRODS_SESSION_ID.
helper = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(60)"],
    start_new_session=True,
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)
Path({str(grandchild_pid_file)!r}).write_text(str(helper.pid), encoding="utf-8")

while running:
    time.sleep(0.05)
""",
        encoding="utf-8",
    )
    stub_emu.chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)

    launcher.configure_root(root)
    started = launcher.start_game_session(stub_emu, stub_emu, rom)
    assert isinstance(started, launcher.GameSession)
    assert started.linux_temp is not None
    temp_dir = Path(started.linux_temp.name)
    assert temp_dir.is_dir()

    _wait_for_file(grandchild_pid_file)
    grandchild_pid = int(grandchild_pid_file.read_text(encoding="utf-8").strip())
    assert _pid_alive(grandchild_pid)

    closed = launcher.close_game_session(started)
    assert closed is True
    assert not temp_dir.exists()
    assert not _pid_alive(started.proc.pid)
    assert not _pid_alive(grandchild_pid)

    assert (root / "02_SAVES" / f"{rom.stem}.dsv").read_bytes() == b"E2E_DSV_DATA"
    assert (root / "03_STATES" / f"{rom.stem}.ds1").read_bytes() == b"E2E_DS1_STATE"


@pytest.mark.skipif(sys.platform != "linux", reason="Linux E2E GBA stub test")
def test_e2e_gba_symlink_isolation_cheat_link_and_clean_close(tmp_path: Path) -> None:
    root = tmp_path / "gba_card"
    roms = root / "01_ROMS"
    roms.mkdir(parents=True)
    rom = roms / "001 - Synthetic GBA (World).gba"
    rom.write_bytes(b"SYNTHETIC_GBA_ROM")

    cheat_dir = root / "06_CHEATS" / "Synthetic GBA"
    cheat_dir.mkdir(parents=True)
    (cheat_dir / "cheats.cht").write_text("# synthetic cheat\n", encoding="utf-8")

    seen_arg_file = tmp_path / "seen_arg.txt"
    stub_dir = root / "04_LINUX" / "mgba"
    stub_dir.mkdir(parents=True)
    stub_mgba = stub_dir / "mGBA-0.10.5-appimage-x64.appimage"
    stub_mgba.write_text(
        f"""#!/usr/bin/env python3
import signal, sys, time
from pathlib import Path

running = True
def _stop(_s, _f):
    global running
    running = False
signal.signal(signal.SIGTERM, _stop)

work_rom = Path(sys.argv[1])
Path({str(seen_arg_file)!r}).write_text(str(work_rom), encoding="utf-8")
(work_rom.parent / "save.sav").write_bytes(b"E2E_GBA_SAV")
while running:
    time.sleep(0.05)
""",
        encoding="utf-8",
    )
    stub_mgba.chmod(stub_mgba.stat().st_mode | stat.S_IXUSR)

    launcher.configure_root(root)
    started = launcher.start_game_session(stub_mgba, stub_mgba, rom)
    assert isinstance(started, launcher.GameSession)
    _wait_for_file(seen_arg_file)
    passed_path = Path(seen_arg_file.read_text(encoding="utf-8").strip())
    assert passed_path.name == "save.gba"
    assert passed_path.is_symlink()
    assert passed_path.resolve() == rom.resolve()
    assert (passed_path.parent / "save.cht").is_symlink()

    assert launcher.close_game_session(started) is True
    assert not _pid_alive(started.proc.pid)
    assert (passed_path.parent / "save.sav").read_bytes() == b"E2E_GBA_SAV"
    assert not (roms / f"{rom.stem}.sav").exists()


@pytest.mark.skipif(sys.platform != "linux", reason="Linux interactive CLI E2E test")
def test_e2e_interactive_cli_full_menu_flow(tmp_path: Path) -> None:
    root = tmp_path / "cli_card"
    roms = root / "01_ROMS"
    roms.mkdir(parents=True)
    nds_rom = roms / "001 - Menu Test DS (World).nds"
    nds_rom.write_bytes(b"SYNTHETIC_NDS")

    emu_dir = root / "04_LINUX" / "desmume"
    emu_dir.mkdir(parents=True)
    emu = emu_dir / "desmume"
    pid_file = tmp_path / "cli_emu.pid"
    emu.write_text(
        f"""#!/usr/bin/env python3
import os, signal, sys, time
from pathlib import Path

running = True
def _stop(_s, _f):
    global running
    running = False
signal.signal(signal.SIGTERM, _stop)

rom = Path(sys.argv[1])
ws = Path(os.environ["XDG_CONFIG_HOME"]) / "desmume"
ws.mkdir(parents=True, exist_ok=True)
(ws / f"{{rom.stem}}.dsv").write_bytes(b"CLI_E2E_DSV")
Path({str(pid_file)!r}).write_text(str(os.getpid()), encoding="utf-8")
while running:
    time.sleep(0.05)
""",
        encoding="utf-8",
    )
    emu.chmod(emu.stat().st_mode | stat.S_IXUSR)

    # Interactive sequence driven via pipes so the stub deterministically writes .dsv
    # before we request diagnostics (8) and session close (3).
    proc = subprocess.Popen(
        [sys.executable, "-m", "portable_ds_launcher", "--root", str(root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdin is not None
    proc.stdin.write("1\n2\n1\ns\n")
    proc.stdin.flush()
    _wait_for_file(pid_file)
    _wait_for_file(root / "06_DESMUME_HOME" / "desmume" / f"{nds_rom.stem}.dsv")
    stdout, stderr = proc.communicate("8\n\n3\n4\n2\n3\n4\n5\n2\n4\n9\n", timeout=25)

    assert proc.returncode == 0, stderr
    assert "Catálogo (01_ROMS)" in stdout
    assert "DeSmuME en marcha." in stdout
    assert "Diagnóstico (solo lectura)" in stdout
    assert "Sesión cerrada." in stdout
    assert f"{nds_rom.stem}.dsv" in stdout
    assert "Hasta luego." in stdout
    assert (root / "02_SAVES" / f"{nds_rom.stem}.dsv").read_bytes() == b"CLI_E2E_DSV"
    emu_pid = int(pid_file.read_text(encoding="utf-8").strip())
    assert not _pid_alive(emu_pid)
