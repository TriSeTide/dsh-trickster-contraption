"""PyInstaller entry point.

PyInstaller executes the script it is given as a top-level module, so pointing
it at ayla_cli/__main__.py breaks the package relative imports. This launcher
imports the package normally and forwards the exit code.
"""
from __future__ import annotations

import sys

from ayla_cli.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
