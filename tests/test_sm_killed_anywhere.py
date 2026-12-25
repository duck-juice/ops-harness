#!/usr/bin/env python3
"""kill -9 at every single step a closing tool takes on the disk: nothing old is lost and the next closing gets through."""
import unittest
from kill_support import every_step


class EveryStep(unittest.TestCase):
    def test_nothing_is_lost_and_the_next_closing_gets_through(self):
        every_step(self, 'kill', full=False)


if __name__ == '__main__':
    unittest.main(verbosity=2)
