# Changelog

All notable changes to `portable-ds-launcher` are documented in this file.

## [0.1.1] - 2026-12-26

### Fixed
- Fixed `wrappers/DS_CARD.bat` on Windows where `%~dp0` includes a trailing backslash (`\`), causing `--root "%SCRIPT_DIR%"` to escape the closing quote and break CLI argument forwarding (`OSError: [WinError 123]`). Using `set "SCRIPT_DIR=%~dp0."` keeps both subdirectory and drive-root paths valid.
- Updated `tests/test_saves_and_migration.py::test_prepare_mgba_work_rom_symlink_and_cheat_link` to verify the copy fallback on unprivileged Windows environments while keeping strict symlink assertions on POSIX (and on Windows when symlinks are available).

### Added
- Added Windows-specific integration and synthetic E2E tests (`tests/test_windows_integration.py`) covering `wrappers/DS_CARD.bat --version` (with spaces in path and no `__pycache__`), UTF-8 BOM `desmume.ini` generation, and synthetic Win32 process-subtree launch/shutdown.
- Added `windows-verify` job (`windows-2022`, Python `3.12`) to `.github/workflows/ci.yml` alongside the existing `ubuntu-24.04` job.
- Added `CHANGELOG.md`.

### Notes (OSS-005 Hyperion integration review)
- Evaluated the 4 legacy standalone components (`dsroot/launcher.py`, `dsroot/DS_CARD.bat`, `dsroot/DS_CARD.sh`, `dsroot/DS_CARD.command`) against `v0.1.0`. The legacy `launcher.py`, `DS_CARD.sh`, and `DS_CARD.command` are completely superseded by `v0.1.0` and were excluded without duplication; `dsroot/DS_CARD.bat` exposed the trailing-backslash regression fixed in `wrappers/DS_CARD.bat`.

## [0.1.0] - 2026-12-26

### Added
- Initial sanitized release of `portable-ds-launcher` (zero external runtime dependencies, Python 3.10+ stdlib only).
- Cross-platform NDS (DeSmuME) and GBA (mGBA) launcher, portable save isolation/sync, legacy migration, CRC16 slugging, Linux `/proc` session hardening (`MICRODS_SESSION_ID`), optional `powerprofilesctl` menu, wrapper scripts, synthetic fixture generator, automated/E2E tests, CI workflow, and bilingual documentation.
