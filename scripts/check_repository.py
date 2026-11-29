#!/usr/bin/env python3
"""Fail on sensitive/generated tracked files and recognizable secret formats.

This is an offline guardrail, not a guarantee that arbitrary secrets are detected.
Review staged changes before publishing.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN_PARTS = {
    "private",
    "CadenceSyncData",
    ".venv",
    "venv",
    "__pycache__",
    "build",
    "dist",
    "garmin",
}
FORBIDDEN_EXTENSIONS = {".fit", ".gpx", ".tcx", ".har", ".log", ".pem", ".key", ".zip"}
FORBIDDEN_NAMES = {
    "whoosh.json",
    "strava.json",
    "settings.json",
    "history.json",
    "oauth.json",
    "CadenceSync",
    "MyWhooshLogin",
}
PATTERNS = [
    re.compile(rb"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(rb"github_pat_[A-Za-z0-9_]{40,}"),
    re.compile(rb"AKIA[A-Z0-9]{16}"),
    re.compile(rb"eyJ[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"),
    re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(rb"/" + rb"Users/" + rb"[^/\s]+/"),
]


def main():
    tracked = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).split(b"\0")
    paths = [Path(p.decode()) for p in tracked if p]
    if not paths:
        print("No tracked files to audit.", file=sys.stderr)
        return 1
    failures = []
    for path in paths:
        reason = None
        if any(part in FORBIDDEN_PARTS or part.endswith(".app") for part in path.parts):
            reason = "private or generated directory"
        if path.name in FORBIDDEN_NAMES or path.suffix.lower() in FORBIDDEN_EXTENSIONS:
            reason = "private or generated file"
        if path.name.startswith(".env") and path.name != ".env.example":
            reason = "populated environment file"
        content = (ROOT / path).read_bytes()
        if any(pattern.search(content) for pattern in PATTERNS):
            reason = "possible secret or personal path"
        if b"\0" in content:
            reason = "unexpected binary file"
        if reason:
            failures.append((str(path), reason))
    for path, reason in failures:
        print(f"BLOCKED {path}: {reason}", file=sys.stderr)
    if failures:
        return 1
    print(f"Audited {len(paths)} tracked files: no blocked files or known secret formats.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
