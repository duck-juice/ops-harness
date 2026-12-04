"""Smoke hub B: default layout, core copied under an arbitrary name (nothing may assume the core's name)."""
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from smoke_support import SmokeChecks  # noqa: E402


class SmokeHubB(SmokeChecks, unittest.TestCase):
    MODE = 'default'
    CORE_NAME = 'engine-7'


if __name__ == '__main__':
    unittest.main()
