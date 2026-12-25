#!/usr/bin/env python3
"""kill -9 at every step while a full archive is put aside: nothing is lost and nothing archived is there twice."""
import unittest
from kill_support import every_step


class EveryStep(unittest.TestCase):
    def test_log(self):
        every_step(self, 'kill', True, ['sm-logblock'])

    def test_context(self):
        every_step(self, 'kill', True, ['sm-context-write'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
