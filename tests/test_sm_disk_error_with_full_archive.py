#!/usr/bin/env python3
"""A full disk at every step while a full archive is put aside: what is called saved is saved, once."""
import unittest
from kill_support import every_step


class EveryStep(unittest.TestCase):
    def test_what_is_called_saved_is_saved(self):
        every_step(self, 'error', full=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
