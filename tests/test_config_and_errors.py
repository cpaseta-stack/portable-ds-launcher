"""Unit tests for configuration, CLI flags, error handling, and power profiles."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from portable_ds_launcher import launcher


def test_configure_root_updates_all_derived_paths(tmp_path: Path) -> None:
    root = tmp_path / "custom_kit"
    resolved = launcher.configure_root(root)
    assert resolved == root.resolve()
    assert launcher.ROOT == resolved
    assert launcher.ROMS_DIR == resolved / "01_ROMS"
    assert launcher.SAVES_DIR == resolved / "02_SAVES"
    assert launcher.STATES_DIR == resolved / "03_STATES"
    assert launcher.PORTABLE_DESMUME_HOME == resolved / "06_DESMUME_HOME"
    assert launcher.CHEATS_DIR == resolved / "06_CHEATS"
    assert launcher.EMULATOR_PATHS["Linux"] == resolved / "04_LINUX" / "desmume" / "desmume"
    assert (
        launcher.MGBA_EMULATOR_PATHS["Linux"]
        == resolved / "04_LINUX" / "mgba" / "mGBA-0.10.5-appimage-x64.appimage"
    )


def test_env_overrides_emulator_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launcher.configure_root(tmp_path)
    custom_ds = tmp_path / "my-desmume"
    custom_gba = tmp_path / "my-mgba"
    monkeypatch.setenv(launcher.ENV_DESMUME, str(custom_ds))
    monkeypatch.setenv(launcher.ENV_MGBA, str(custom_gba))
    assert launcher.emulator_for_current_os() == custom_ds
    assert launcher.mgba_emulator_for_current_os() == custom_gba


def test_cli_version_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        launcher.parse_args(["--version"])
    assert exc.value.code == 0
    assert launcher.__version__ in capsys.readouterr().out


def test_main_root_precedence_uses_env_var(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    env_root = tmp_path / "env_root"
    env_root.mkdir()
    monkeypatch.setenv(launcher.ENV_ROOT, str(env_root))
    rc = launcher.main([])
    assert rc == 1
    assert launcher.ROOT == env_root.resolve()
    assert "01_ROMS" in capsys.readouterr().out


def test_main_missing_roms_dir_and_empty_roms_dir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing_root = tmp_path / "missing_roms"
    missing_root.mkdir()
    assert launcher.main(["--root", str(missing_root)]) == 1
    assert "No existe la carpeta de ROMs" in capsys.readouterr().out

    (missing_root / "01_ROMS").mkdir()
    assert launcher.main(["--root", str(missing_root)]) == 1
    assert "No hay archivos .nds ni .gba" in capsys.readouterr().out


def test_main_missing_emulator_exits_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "kit"
    roms = root / "01_ROMS"
    roms.mkdir(parents=True)
    (roms / "001 - Demo.nds").write_bytes(b"SYNTHETIC")
    monkeypatch.delenv(launcher.ENV_DESMUME, raising=False)
    monkeypatch.delenv(launcher.ENV_ROOT, raising=False)

    assert launcher.main(["--root", str(root)]) == 1
    assert "No existe el ejecutable de DeSmuME" in capsys.readouterr().err


def test_start_game_session_errors_for_missing_and_unsupported_rom(tmp_path: Path) -> None:
    launcher.configure_root(tmp_path)
    fake_emu = tmp_path / "emu"
    fake_emu.write_bytes(b"STUB")

    missing = tmp_path / "missing.nds"
    res_missing = launcher.start_game_session(fake_emu, fake_emu, missing)
    assert isinstance(res_missing, tuple) and res_missing[0] is None
    assert "ROM no encontrada" in res_missing[1]

    unsupported = tmp_path / "demo.zip"
    unsupported.write_bytes(b"ZIP")
    res_unsup = launcher.start_game_session(fake_emu, fake_emu, unsupported)
    assert isinstance(res_unsup, tuple) and res_unsup[0] is None
    assert "Extensión no soportada" in res_unsup[1]


def test_power_profile_validation_and_error_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    ok, err = launcher.set_power_profile("turbo; rm -rf /")
    assert not ok
    assert "Perfil no permitido" in err

    monkeypatch.setattr(launcher.platform, "system", lambda: "Windows")
    assert launcher.set_power_profile("balanced") == (True, "")
    assert launcher.read_power_profile_active_name() is None

    monkeypatch.setattr(launcher.platform, "system", lambda: "Linux")
    monkeypatch.setattr(launcher.shutil, "which", lambda _name: "/usr/bin/powerprofilesctl")

    def _timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="powerprofilesctl", timeout=5)

    monkeypatch.setattr(launcher.subprocess, "run", _timeout)
    ok_t, err_t = launcher.set_power_profile("balanced")
    assert not ok_t and "Timeout" in err_t
    assert launcher.read_power_profile_active_name() is None

    completed = MagicMock(returncode=1, stdout="", stderr="permission denied")
    monkeypatch.setattr(launcher.subprocess, "run", lambda *_a, **_k: completed)
    ok_f, err_f = launcher.set_power_profile("performance")
    assert not ok_f and "permission denied" in err_f
    assert launcher.power_saver_profile_available() is False
