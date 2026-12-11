#!/usr/bin/env python
"""Build the standalone Ayla CLI with PyInstaller.

Produces a self-contained onedir bundle (dist/ayla/) so npm users never need
Python. Onefile was rejected: its 60 MB self-extraction takes ~16 s per start.

Usage:
    python scripts/build-binary.py [--output dist/ayla]
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_NAME = "ayla.exe" if sys.platform == "win32" else "ayla"

# Plugin modules are imported lazily from page registries, so PyInstaller's
# static analysis cannot see them.
HIDDEN_IMPORTS = [
    "ayla_cli.api.auth",
    "ayla_cli.api.chat",
    "ayla_cli.api.favorites",
    "ayla_cli.api.games",
    "ayla_cli.api.live",
    "ayla_cli.api.media",
    "ayla_cli.api.posts",
    "ayla_cli.api.search",
    "ayla_cli.api.users",
    "ayla_cli.api.voice",
    "ayla_cli.api.ws",
    "ayla_cli.pages.chat",
    "ayla_cli.pages.favorites",
    "ayla_cli.pages.games",
    "ayla_cli.pages.group",
    "ayla_cli.pages.home",
    "ayla_cli.pages.live",
    "ayla_cli.pages.messages",
    "ayla_cli.pages.posts",
    "ayla_cli.pages.profile",
    "ayla_cli.pages.search",
    "ayla_cli.pages.voice",
    "ayla_cli.render.screen",
    "ayla_cli.render.text",
    "ayla_cli.runtime.watch",
    # setuptools' pkg_resources runtime hook imports jaraco.* dynamically;
    # PyInstaller's static analysis misses it and the frozen app dies at boot.
    "jaraco",
    "jaraco.text",
    "jaraco.context",
    "jaraco.functools",
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(ROOT / "dist" / DEFAULT_NAME))
    args = parser.parse_args()

    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",
        "--noconfirm",
        "--clean",
        "--name",
        "ayla",
        "--distpath",
        str(output.parent),
        "--workpath",
        str(ROOT / ".pyinstaller" / "work"),
        "--specpath",
        str(ROOT / ".pyinstaller"),
        # Pillow imports its codecs dynamically.
        "--collect-all",
        "PIL",
        # pkg_resources is pulled in by transitive dependencies; its runtime
        # hook needs the jaraco namespace package present in the bundle.
        "--collect-all",
        "jaraco",
    ]
    for module in HIDDEN_IMPORTS:
        command.extend(["--hidden-import", module])
    # PyInstaller treats its entry as a top-level script; a launcher keeps the
    # package imports relative to ayla_cli.
    command.append(str(ROOT / "scripts" / "entrypoint.py"))

    print(" ".join(command))
    completed = subprocess.run(command, cwd=ROOT)
    if completed.returncode != 0:
        return completed.returncode

    # --onedir emits a directory: dist/ayla/ayla[.exe] plus its libraries.
    # A onefile build was measured at ~16 s per start (60 MB self-extraction),
    # which exceeds the plugin's CLI probe budget and stalls every DSH boot.
    built = output.parent / "ayla"
    if built != output:
        if output.exists():
            shutil.rmtree(output)
        shutil.move(str(built), str(output))
    executable = output / DEFAULT_NAME
    if not executable.exists():
        raise SystemExit(f"expected {executable} after build")
    print(f"built: {executable}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())