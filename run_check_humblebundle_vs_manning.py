#!/usr/bin/env python3
"""Thin wrapper so `python run_check_humblebundle_vs_manning.py <bundle-url>`
works from the repo root without installing the package. The implementation
lives in src/check_humblebundle_vs_manning/cli.py."""

import sys
from pathlib import Path


def _bootstrap() -> None:
    src = str(Path(__file__).resolve().parent / "src")
    if src not in sys.path:
        sys.path.insert(0, src)


if __name__ == "__main__":
    _bootstrap()
    from check_humblebundle_vs_manning.cli import main
    main()
