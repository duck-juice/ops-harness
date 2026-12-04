"""Smoke hub C: hub-style .ops-layout with the core, registry, executor and state inside the core directory."""
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_fixture as lf  # noqa: E402
from smoke_support import SmokeChecks  # noqa: E402


class SmokeHubC(SmokeChecks, unittest.TestCase):
    MODE = 'legacy'
    CORE_NAME = lf.LEGACY_CORE_NAME


if __name__ == '__main__':
    unittest.main()
