# SPDX-License-Identifier: GPL-3.0-only
"""Build a self-contained macOS .app with a bundled Python backend."""

import argparse
import platform
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION = "0.3.1"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    if platform.system() != "Darwin":
        parser.error("The native app must be built on macOS.")
    build = ROOT / "build" / "macos"
    build.mkdir(parents=True, exist_ok=True)
    for source, binary in [("Auth.swift", "MyWhooshLogin"), ("Launcher.swift", "CadenceSync")]:
        subprocess.run(
            [
                "swiftc",
                str(ROOT / source),
                "-o",
                str(build / binary),
                "-module-cache-path",
                str(build / "swift-cache"),
            ],
            check=True,
        )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onedir",
            "--name",
            "cadence-server",
            "--distpath",
            str(build / "backend"),
            "--workpath",
            str(build / "pyinstaller"),
            "--specpath",
            str(build),
            "--add-data",
            f"{ROOT / 'index.html'}:.",
            "--add-binary",
            f"{build / 'MyWhooshLogin'}:.",
            "--collect-all",
            "garminconnect",
            "--collect-all",
            "garth",
            str(ROOT / "server.py"),
        ],
        check=True,
    )
    app = args.output.resolve() / "CadenceSync.app"
    # This path is always generated output, never the user's settings directory.
    if app.exists():
        shutil.rmtree(app)
    resources = app / "Contents" / "Resources"
    macos = app / "Contents" / "MacOS"
    resources.mkdir(parents=True)
    macos.mkdir()
    shutil.copy2(build / "CadenceSync", macos / "CadenceSync")
    shutil.copytree(build / "backend" / "cadence-server", resources / "backend" / "cadence-server")
    shutil.copy2(ROOT / "LICENSE", resources / "LICENSE")
    shutil.copy2(ROOT / "THIRD_PARTY_NOTICES.md", resources / "THIRD_PARTY_NOTICES.md")
    info = {
        "CFBundleIdentifier": "local.cadence.sync.desktop",
        "CFBundleShortVersionString": VERSION,
        "CFBundleName": "CadenceSync",
        "CFBundleDisplayName": "Cadence Sync",
        "CFBundleExecutable": "CadenceSync",
        "CFBundlePackageType": "APPL",
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
    }
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info))
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    print(f"Built {app}")


if __name__ == "__main__":
    main()
