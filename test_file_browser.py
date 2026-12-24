#!/usr/bin/env python3
"""Top-level unittest runner discovering all suites under tests/.

Keeps `python3 -m unittest test_file_browser.py` working out of the box.
"""

from __future__ import annotations

from pathlib import Path
import unittest


def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str) -> unittest.TestSuite:
    repo_root = Path(__file__).resolve().parent
    tests_dir = repo_root / "tests"
    return loader.discover(start_dir=str(tests_dir), pattern="test_*.py", top_level_dir=str(repo_root))


if __name__ == "__main__":
    unittest.main(verbosity=2)
