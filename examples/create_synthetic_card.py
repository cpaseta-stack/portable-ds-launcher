#!/usr/bin/env python3
"""Create a 100% synthetic portable card layout with dummy ROMs and stub emulators.

For testing and demonstrations only. Never uses real ROMs, BIOS, firmware,
saves, or third-party emulator binaries.
"""

from __future__ import annotations

import argparse
import stat
from pathlib import Path

STUB_DESMUME = """\
#!/usr/bin/env python3
import os
import signal
import sys
import time
from pathlib import Path

running = True

def _stop(_sig, _frame):
    global running
    running = False

signal.signal(signal.SIGTERM, _stop)
signal.signal(signal.SIGINT, _stop)

rom = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("unknown.nds")
xdg = os.environ.get("XDG_CONFIG_HOME")
save_dir = Path(xdg) / "desmume" if xdg else rom.parent
save_dir.mkdir(parents=True, exist_ok=True)
(save_dir / f"{rom.stem}.dsv").write_bytes(b"SYNTHETIC_DSV_SAVE")
(save_dir / f"{rom.stem}.ds1").write_bytes(b"SYNTHETIC_DS_STATE")

deadline = time.monotonic() + 30.0
while running and time.monotonic() < deadline:
    time.sleep(0.05)
"""

STUB_MGBA = """\
#!/usr/bin/env python3
import signal
import sys
import time
from pathlib import Path

running = True

def _stop(_sig, _frame):
    global running
    running = False

signal.signal(signal.SIGTERM, _stop)
signal.signal(signal.SIGINT, _stop)

work_rom = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("save.gba")
(work_rom.parent / "save.sav").write_bytes(b"SYNTHETIC_GBA_SAVE")

deadline = time.monotonic() + 30.0
while running and time.monotonic() < deadline:
    time.sleep(0.05)
"""


def create_synthetic_card(target: Path, *, make_executable: bool = True) -> dict[str, Path]:
    """Populate `target` with dummy `.nds`/`.gba` fixtures and synthetic stub emulators."""
    root = target.resolve()
    roms = root / "01_ROMS"
    linux_desmume = root / "04_LINUX" / "desmume" / "desmume"
    linux_mgba = root / "04_LINUX" / "mgba" / "mGBA-0.10.5-appimage-x64.appimage"
    cheats = root / "06_CHEATS" / "Sample GBA Quest"

    for directory in (roms, linux_desmume.parent, linux_mgba.parent, cheats):
        directory.mkdir(parents=True, exist_ok=True)

    nds_rom = roms / "001 - Sample DS Adventure (World).nds"
    gba_rom = roms / "002 - Sample GBA Quest (World).gba"
    nds_rom.write_bytes(b"SYNTHETIC_NDS_PLACEHOLDER")
    gba_rom.write_bytes(b"SYNTHETIC_GBA_PLACEHOLDER")
    (cheats / "cheats.cht").write_text("# Synthetic placeholder cheat file\n", encoding="utf-8")

    linux_desmume.write_text(STUB_DESMUME, encoding="utf-8")
    linux_mgba.write_text(STUB_MGBA, encoding="utf-8")
    if make_executable:
        for script in (linux_desmume, linux_mgba):
            script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    return {
        "root": root,
        "nds_rom": nds_rom,
        "gba_rom": gba_rom,
        "desmume_stub": linux_desmume,
        "mgba_stub": linux_mgba,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a synthetic portable-ds-launcher card.")
    parser.add_argument("target", type=Path, help="Output directory to populate.")
    parser.add_argument(
        "--non-executable",
        action="store_true",
        help="Leave stub emulators non-executable (0644) to test temp-copy launch on Linux.",
    )
    args = parser.parse_args()
    paths = create_synthetic_card(args.target, make_executable=not args.non_executable)
    print(f"Synthetic card created at: {paths['root']}")
    print(f"Run with: portable-ds-launcher --root {paths['root']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
