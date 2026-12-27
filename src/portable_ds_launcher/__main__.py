"""Module entry point for `python -m portable_ds_launcher`."""

from __future__ import annotations

from .launcher import cli_main

if __name__ == "__main__":
    raise SystemExit(cli_main())
