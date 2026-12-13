"""Runs the taste guard (scripts/taste_guard.py) as part of the test suite.

The guard fails when anything under taste/ is tracked by git, or when the
local taste/banned.txt exists and a tracked file mentions one of its names.
Without that local file (CI, fresh clone) only the first check runs.
"""
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / 'scripts' / 'taste_guard.py'


class TasteGuardTests(unittest.TestCase):
    def test_taste_guard_passes(self):
        result = subprocess.run(
            [sys.executable, '-B', str(GUARD)], cwd=ROOT,
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
