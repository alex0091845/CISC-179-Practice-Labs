"""dist/cisc179.py is committed, so it must match what launcher/bundle.py builds from the current source.

If this fails, run `python launcher/bundle.py` and commit the new dist/cisc179.py.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "launcher"))
import bundle  # noqa: E402


class DistCurrent(unittest.TestCase):
    def test_dist_matches_source(self):
        built = bundle.bundle()
        have = (ROOT / "dist" / "cisc179.py").read_text(encoding="utf-8")
        self.assertEqual(have, built, "dist/cisc179.py is out of date: run python launcher/bundle.py")


if __name__ == "__main__":
    unittest.main()
