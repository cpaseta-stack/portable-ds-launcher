"""Regression tests for Linux remnant-sweep process safety."""

from __future__ import annotations

import os
import signal
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from portable_ds_launcher import launcher


@pytest.mark.skipif(sys.platform != "linux", reason="Linux /proc safety tests")
def test_linux_ancestor_pids_contains_self_and_parent() -> None:
    ancestors = launcher._linux_ancestor_pids()
    assert os.getpid() in ancestors
    assert os.getppid() in ancestors


@pytest.mark.skipif(sys.platform != "linux", reason="Linux /proc safety tests")
def test_collect_session_markers_never_includes_system_interpreters(tmp_path: Path) -> None:
    launcher.configure_root(tmp_path)
    stub = Path("/usr/bin/python3")
    mock_proc = MagicMock(pid=os.getpid())
    session_marker = launcher._new_session_marker()

    with tempfile.TemporaryDirectory(prefix="pdl_test_") as td_name:
        td = MagicMock()
        td.name = td_name
        markers = launcher._linux_collect_session_markers(
            mock_proc,
            stub,
            td,
            include_desmume_workspace=True,
            session_marker=session_marker,
        )

    assert session_marker in markers
    assert f"XDG_CONFIG_HOME={launcher.PORTABLE_DESMUME_HOME.resolve()}" in markers
    for m in markers:
        assert not m.startswith(("/bin/", "/usr/bin/", "/sbin/", "/usr/sbin/", "/lib/", "/usr/lib/"))


@pytest.mark.skipif(sys.platform != "linux", reason="Linux /proc safety tests")
def test_list_pids_matching_markers_never_returns_self_or_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sentinel = str(tmp_path / "unique_sentinel_marker_value")
    monkeypatch.setenv(launcher.ENV_DESMUME, sentinel)
    matched = launcher._linux_list_pids_matching_markers(frozenset({sentinel}))
    assert os.getpid() not in matched
    assert os.getppid() not in matched


def test_linux_signal_pids_ignores_eperm_and_esrch(monkeypatch: pytest.MonkeyPatch) -> None:
    def _raise_perm(_pid: int, _sig: int) -> None:
        raise PermissionError("operation not permitted")

    monkeypatch.setattr(launcher.os, "kill", _raise_perm)
    launcher._linux_signal_pids([999999], signal.SIGTERM)

    def _raise_missing(_pid: int, _sig: int) -> None:
        raise ProcessLookupError("no such process")

    monkeypatch.setattr(launcher.os, "kill", _raise_missing)
    launcher._linux_signal_pids([999999], signal.SIGTERM)
