"""Smoke hub A: default layout, core copied as 'core' (the README's name), plus skill links."""
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_fixture as lf  # noqa: E402
from smoke_support import SkillLinkChecks, SmokeChecks  # noqa: E402


class SmokeHubA(SkillLinkChecks, SmokeChecks, unittest.TestCase):
    MODE = 'default'
    CORE_NAME = lf.DEFAULT_CORE_NAME


if __name__ == '__main__':
    unittest.main()
