#!/usr/bin/env python3
"""The sm-* tools read `ops` answers as one JSON line. Only LF ends that line: a handoff document may carry
U+2028, U+2029 or U+0085 in its text, and JSON strings carry them raw."""
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
from sm_support import hub, run  # noqa: E402

SEPARATORS = (' ', ' ', '\x85')


class SeparatorsInDocuments(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = hub(Path(self.tmp.name) / 'hub', config={'handoff': {'lock_timeout_seconds': 10}})
        self.log = self.root / 'alpha/SESSION_LOG.md'
        self.context = self.root / 'alpha/CONTEXT.md'

    def tearDown(self):
        self.tmp.cleanup()

    def block(self, body, stamp):
        return run(self.root, 'sm-logblock', self.log, '--agent', 'claude', '--at', stamp, stdin=body)

    def test_a_document_with_separators_stays_readable_and_writable(self):
        for index, char in enumerate(SEPARATORS):
            with self.subTest(char=hex(ord(char))):
                body = '**목표:** t\n**요약:** 앞%s뒤\n' % char
                r = self.block(body, '2030-01-01 10:0%d' % index)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(char, self.log.read_text(encoding='utf-8'))
                # Every later read of the same file goes through the bridge again.
                r = run(self.root, 'sm-logblock', self.log, '--check', '--top', '1')
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.block('**목표:** t\n**요약:** t\n', '2030-01-01 10:09')
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run(self.root, 'sm-context-write', self.context, '--agent', 'claude',
                stdin='{"append":{"next":["- [ ] 앞 뒤"]}}')
        self.assertEqual(r.returncode, 0, r.stderr)
        r = run(self.root, 'sm-context-write', self.context, '--agent', 'claude',
                stdin='{"append":{"next":["- [ ] synthetic"]}}')
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
