#!/usr/bin/env python3
"""Thin wrapper so `python check_humblebundle_vs_manning.py <bundle-url>` works
from the repo root without installing the package. The implementation lives
in src/check_humblebundle_vs_manning/cli.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from check_humblebundle_vs_manning.cli import main

if __name__ == "__main__":
    main()