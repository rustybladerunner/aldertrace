"""Run the checks the README "Start here" section tells a stranger to run.

Usage: python check.py

Prints one PASS/FAIL line per command with its duration and exits 1 if any
command fails. tests/test_check.py keeps COMMANDS identical to the README.
"""

from __future__ import annotations

import shlex
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent

COMMANDS: tuple[str, ...] = (
    "python -B skills/examples/demo.py",
    "python -B -m unittest discover -s skills/examples -v",
    "python -B experiments/v002/reproduce.py --hashes-only",
    "python -B -m unittest discover -s tests",
)


def run(command: str) -> tuple[bool, float, str]:
    """Run one README command with this interpreter; return (ok, seconds, output)."""
    argv = [sys.executable, *shlex.split(command)[1:]]
    start = time.monotonic()
    proc = subprocess.run(
        argv, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    return proc.returncode == 0, time.monotonic() - start, proc.stdout


def main() -> int:
    failed = 0
    for command in COMMANDS:
        ok, seconds, output = run(command)
        print(f"{'PASS' if ok else 'FAIL'} {seconds:6.2f}s  {command}", flush=True)
        if not ok:
            failed += 1
            print(output, file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
