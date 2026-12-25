#!/usr/bin/env python3
"""What the tools tell people to do about a document that is too long works and loses nothing."""
import json
import re
import unittest
from record_support import ARCHIVES, Base, closing, LIMIT, RECORD, tag
from sm_support import CONTEXT, days_ago, ops, run, run_many, write_config
from ops_runtime_core import MAX_DECISIONS_BYTES


class EarlierAdvice(Base):
    """v0.3.1 told people to put a full archive aside by hand, under another name, and to register that."""

    def test_a_hub_that_followed_it_goes_on(self):
        write_config(self.root, 'handoff:\n  session_log_max_lines: 15\n')
        self.declare(*ARCHIVES, 'SESSION_LOG-archive-1.md')
        aside, archive = self.log.with_name('SESSION_LOG-archive-1.md'), self.log.with_name('SESSION_LOG.archive.md')
        aside.write_text('PUT ASIDE BY HAND\n')
        archive.write_text('FIRST ' + 'x' * (LIMIT - 20) + '\n')
        self.log.write_text('# SESSION LOG\n')
        for result in run_many(self.root, [closing(self.log, n) for n in range(6)]):
            self.assertNotIn('old text stays', self.ok(result).stderr)
        self.assertEqual(aside.read_text(), 'PUT ASIDE BY HAND\n')
        self.assertTrue(self.log.with_name('SESSION_LOG.archive.001.md').read_text().startswith('FIRST '))
        kept = self.log.read_text() + archive.read_text()
        self.assertEqual([kept.count(tag(n)) for n in range(6)], [1] * 6)
        self.assertEqual(ops(self.root, 'read', 'alpha', aside.name, '--json').returncode, 0)


class TooLong(Base):
    """No tool writes a document it could not read again. The advice in the refusal gets the record saved."""

    def refused(self, tool, path, text, *options):
        folder = path.parent
        before = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
        for extra in (['--dry-run'], []) if tool != 'sm-rollover' else ([],):
            result = run(self.root, tool, path, *options, *extra, stdin=text)
            self.assertNotEqual(result.returncode, 0, result.stdout[-300:])
            self.assertEqual(result.stdout, '')
            self.assertIn('E_BOUNDS_EXCEEDED: nothing was saved, %s would be too long' % path.name, result.stderr)
            self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}, before)
        part = ['--section', 'D-0001'] if path.name == 'DECISIONS.md' else []
        self.assertEqual(ops(self.root, 'read', 'alpha', path.name, '--json', *part).returncode, 0)
        return result.stderr

    def test_log_of_few_long_records(self):
        self.declare(*ARCHIVES)
        self.log.write_text('# SESSION LOG\n')
        text = lambda n: RECORD % n + 'x' * 18000
        saved = 0
        for result in run_many(self.root, [('sm-logblock', [self.log, '--agent', 'claude'], text(n)) for n in range(12)]):
            saved += result.returncode == 0
        self.assertTrue(9 <= saved < 12, saved)
        error = self.refused('sm-logblock', self.log, text(saved), '--agent', 'claude')
        lines = int(re.search(r'set handoff.session_log_max_lines to (\d+) or less in (\S+)', error).group(1))
        write_config(self.root, 'handoff:\n  session_log_max_lines: %d\n' % lines)
        self.ok(run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=text(saved)))
        kept = self.log.read_text() + self.log.with_name('SESSION_LOG.archive.md').read_text()
        self.assertEqual([kept.count(tag(n)) for n in range(saved + 1)], [1] * (saved + 1))

    def test_log_too_long_even_after_moving_leaves_the_archive_alone(self):
        self.declare(*ARCHIVES)
        write_config(self.root, 'handoff:\n  session_log_max_lines: 15\n')
        blocks = ''.join('\n---\n### %s 08:15 | codex\n\n**목표:** g\n**요약:** OLD-%d\n' % (days_ago(9 + n), n) for n in range(4))
        self.log.write_text('# SESSION LOG\n' + 'x' * (LIMIT - 700) + '\n' + blocks)
        error = self.refused('sm-logblock', self.log, RECORD % 1 + 'y' * 600, '--agent', 'claude')
        self.assertIn('Shorten it by hand after asking the user', error)
        self.assertFalse(self.log.with_name('SESSION_LOG.archive.md').exists())

    def test_context(self):
        self.declare(*ARCHIVES)
        text = CONTEXT.replace('- [ ] pending\n', '- [ ] pending\n- [ ] long %s\n' % ('x' * (LIMIT - 1000)))
        self.context.write_text(text)
        patch = {'append': {'next': ['- [ ] ' + 'y' * 1500]}}
        error = self.refused('sm-context-write', self.context, json.dumps(patch), '--agent', 'claude')
        self.assertIn('finished', error)
        self.assertFalse(self.context.with_name('CONTEXT.archive.md').exists())
        self.context.write_text(text.replace('- [ ] long', '- [x] long'))
        self.ok(run(self.root, 'sm-context-write', self.context, '--agent', 'claude', stdin=json.dumps(patch)))
        self.assertLess(self.context.stat().st_size, 5000)

    def test_rollover_that_would_make_it_longer(self):
        # The line that says where the items went can be longer than the items.
        self.declare(*ARCHIVES)
        body = CONTEXT.replace('- [x] completed\n', '').replace('- [x] old done\n', '- [x] a\n')
        self.context.write_text(body.replace('summary\n', 'x' * (LIMIT - 5 - len(body.encode())) + 'summary\n'))
        self.assertLessEqual(self.context.stat().st_size, LIMIT)
        self.refused('sm-rollover', self.context, None, '--apply')

    def test_decisions(self):
        path = self.root / 'alpha/DECISIONS.md'
        old = path.read_text()
        replaced = '## D-0002 · 2031-03-29 · superseded\n- **상태:** 대체됨(→D-0003)\n'
        self.assertIn(replaced, old)
        path.write_text(old.replace(replaced, replaced + 'x' * (MAX_DECISIONS_BYTES - 100 - len(old.encode())) + '\n'))
        payload = json.dumps(dict(title='t', agreement='a', decision='d', rejected='없음', reason='r'))
        error = self.refused('sm-decision-write', path, payload)
        name = re.search(r'move by hand to (\S+?\.md)', error).group(1)
        self.assertIn('add "%s" to handoff_docs of unit "alpha"' % name, error)
        # As it says: a replaced decision goes to that document, which is registered.
        text = path.read_text()
        start, end = text.index('## D-0002'), text.index('## D-0001')
        path.with_name(name).write_text('# DECISIONS ARCHIVE\n\n' + replaced)
        path.write_text(text[:start] + text[end:])
        self.declare(name)
        self.assertEqual(self.ok(run(self.root, 'sm-decision-write', path, stdin=payload)).stdout.strip(), 'D-0004')


if __name__ == '__main__':
    unittest.main(verbosity=2)
