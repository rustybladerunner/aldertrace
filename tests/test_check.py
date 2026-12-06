"""The README "Start here" commands and check.py's gate must stay identical."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

import check

ROOT = Path(__file__).resolve().parents[1]


def readme_start_here_commands() -> list[str]:
    """The `python -B` lines in Start here's sh blocks, before the Windows replay."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("## Start here", 1)[1].split("On Windows", 1)[0]
    blocks = re.findall(r"```sh\r?\n(.*?)```", section, re.DOTALL)
    return [
        line for block in blocks for line in block.splitlines()
        if line.startswith("python -B ")
    ]


class CheckMatchesReadme(unittest.TestCase):
    def test_runner_commands_are_the_readme_commands(self) -> None:
        self.assertEqual(list(check.COMMANDS), readme_start_here_commands())


if __name__ == "__main__":
    unittest.main()
