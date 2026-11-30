# SPDX-License-Identifier: GPL-3.0-only
"""Developer convenience launcher; the packaged app uses its native launcher."""

import json
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    url = "http://127.0.0.1:" + os.environ.get("CADENCE_PORT", "18765")
    data = Path(
        os.environ.get("CADENCE_DATA", str(Path.home() / "Library/Application Support/CadenceSync"))
    )
    data.mkdir(mode=0o700, parents=True, exist_ok=True)

    def alive():
        try:
            with urllib.request.urlopen(url + "/health", timeout=1) as response:
                return json.load(response).get("app") == "cadence-sync"
        except (OSError, ValueError):
            return False

    if not alive():
        with (data / "startup.log").open("ab") as log:
            subprocess.Popen(
                [sys.executable, str(root / "server.py")],
                cwd=root,
                stdout=log,
                stderr=log,
                start_new_session=True,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )
        for _ in range(80):
            if alive():
                break
            time.sleep(0.15)
    if not alive():
        raise RuntimeError("Could not start the local panel. Check startup.log in CADENCE_DATA.")
    webbrowser.open(url)


if __name__ == "__main__":
    main()
