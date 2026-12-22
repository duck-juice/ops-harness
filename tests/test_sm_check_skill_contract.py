#!/usr/bin/env python3
"""Runs tests/sm_check_skill_contract.py (a direct-run check) in a child process and requires exit 0.

One wrapper per file keeps each test file under the per-file time budget. The child inherits
OPS_TEST_LAYOUT and never reads the caller's git configuration.
"""
import os
from pathlib import Path
import subprocess
import sys
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
SCRIPT = HERE / 'sm_check_skill_contract.py'
TIMEOUT = 280  # below the suite limit in harness_verify.py


class SmCheckSkillContract(unittest.TestCase):
    def test_sm_check_skill_contract_exits_zero(self):
        env = dict(os.environ, GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1', PYTHONDONTWRITEBYTECODE='1')
        result = subprocess.run([sys.executable, '-B', str(SCRIPT)], cwd=str(HERE), env=env,
                                capture_output=True, text=True, timeout=TIMEOUT, check=False)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-4000:])
        self.assertIn('FAIL 0', result.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
