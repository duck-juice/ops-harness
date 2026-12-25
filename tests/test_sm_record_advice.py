#!/usr/bin/env python3
"""What the tools tell people to do about a full archive or a document that is too long works and loses nothing."""
import json
import re
import subprocess
import unittest
from record_support import ARCHIVES, Base, DEFAULT_DOCS, LIMIT, RECORD, tag
from sm_support import CONTEXT, days_ago, hub_doc, LOG, ops, registry, run, run_many, unit, write_config


class AdviceFollowed(Base):
    """An agent does what the line says, word for word, and nothing is lost by it."""

    def setUp(self):
        super().setUp()
        write_config(self.root, 'handoff:\n  session_log_max_lines: 15\n')
        self.docs = DEFAULT_DOCS + ARCHIVES
        self.register()

    def register(self, *more, **limits):
        self.docs += more
        registry(self.root, [unit('alpha', handoff_docs=self.docs, **limits)])

    def advice(self, result):
        """(the command to run, the name to register or None) of a no-room warning, or None without one."""
        lines = [line for line in result.stderr.splitlines() if 'has no room' in line]
        if not lines:
            return None
        command = re.search(r'run `(mv -n .*?)`', lines[0])
        name = re.search(r'add "([^"]+)" to handoff_docs', lines[0])
        return command.group(1), name and name.group(1)

    def shell(self, command):
        return subprocess.run(['/bin/sh', '-c', command], cwd='/', capture_output=True, text=True, timeout=30)

    def big(self, number):
        return 'sm-logblock', [self.log, '--agent', 'claude'], RECORD % number + 'x' * 18000

    def test_three_times_in_a_row_with_names_already_taken(self):
        self.log.write_text('# SESSION LOG\n')
        mine = self.log.with_name('SESSION_LOG-archive-1.md')
        mine.write_text('KEPT BY HAND\n')
        self.register('SESSION_LOG-archive-2.md')  # a name of the registry whose file is not there yet
        commands, count = [], 0
        while len(commands) < 3:
            self.assertLess(count, 60)
            results = run_many(self.root, [self.big(n) for n in range(count, count + 3)])
            self.assertEqual([r.returncode for r in results], [0] * 3, results[-1].stderr)
            count += 3
            advice = self.advice(results[-1])
            if advice:
                self.assertEqual(self.shell(advice[0]).returncode, 0)
                self.register(advice[1])
                commands.append(advice[0])
                self.assertFalse(self.log.with_name('SESSION_LOG.archive.md').exists())
        results = run_many(self.root, [self.big(n) for n in range(count, count + 2)])
        self.assertIsNone(self.advice(results[-1]))
        count += 2
        files = sorted(p for p in self.log.parent.glob('SESSION_LOG*.md'))
        self.assertEqual([p.name for p in files], ['SESSION_LOG%s.md' % part for part in ('-archive-1', '-archive-3', '-archive-4', '-archive-5', '.archive', '')])
        self.assertEqual(mine.read_text(), 'KEPT BY HAND\n')
        kept = ''.join(json.loads(ops(self.root, 'read', 'alpha', p.name, '--json').stdout)['data']['content'] for p in files if p != mine)
        self.assertEqual([kept.count(tag(n)) for n in range(count)], [1] * count)
        # Another session was told the same and does it later: the archive in use now is not put over the old one.
        before = {p: p.read_bytes() for p in files}
        for command in commands:
            self.shell(command)
        self.assertEqual({p: p.read_bytes() for p in files}, before)

    def test_context_and_the_hub_and_odd_folder_names(self):
        write_config(self.root, 'handoff:\n  session_log_max_lines: 15\n  context_soft_bytes: 100\n  context_hard_bytes: 600\n')
        odd = "it's $HOME; (a) 폴더"
        registry(self.root, [unit('alpha', path=odd, handoff_docs=self.docs)])
        (self.root / 'alpha').rename(self.root / odd)
        context, log = self.root / odd / 'CONTEXT.md', hub_doc(self.root, 'SESSION_LOG.md')
        log.write_text(LOG)
        for path, tool, text in ((context, 'sm-context-write', '{"append": {"next": ["- [ ] tag-001-"]}}'), (log, 'sm-logblock', RECORD % 1)):
            with self.subTest(document=path.name):
                archive = path.with_name(path.stem + '.archive.md')
                archive.write_text('FIRST ' + 'x' * (LIMIT - 20) + '\n')
                command, name = self.advice(self.ok(run(self.root, tool, path, '--agent', 'claude', stdin=text)))
                self.assertEqual(name, None if path == log else 'CONTEXT-archive-1.md')
                self.assertEqual(self.shell(command).returncode, 0)
                self.ok(run(self.root, tool, path, '--agent', 'claude', stdin=text))
                self.assertTrue(path.with_name(path.stem + '-archive-1.md').read_text().startswith('FIRST '))
                self.assertTrue(archive.exists())
        self.ok(run(self.root, 'sm-read', '--hub', '--path', 'SESSION_LOG-archive-1.md'))

    def test_a_name_closed_to_reading_is_not_offered_and_not_told(self):
        self.log.write_text(LOG)
        self.log.with_name('SESSION_LOG.archive.md').write_text('x' * (LIMIT - 20) + '\n')
        def told():
            return self.warning(self.ok(run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % 1)))
        self.register(do_not_read=['alpha/SESSION_LOG-archive-1.md'])
        self.assertIn('SESSION_LOG-archive-2.md', told())
        self.log.with_name('SESSION_LOG-archive-1.md').write_text('DENIED')
        self.assertIn('SESSION_LOG-archive-2.md', told())
        self.register(do_not_read=['alpha/SESSION_LOG-archive-*.md'])
        line = told()
        self.assertNotIn('mv ', line)
        self.assertIn('ask the user', line)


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
        self.assertEqual(ops(self.root, 'read', 'alpha', path.name, '--json').returncode, 0)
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

    def test_more_waits_than_one_archive_can_hold(self):
        self.declare(*ARCHIVES)
        write_config(self.root, 'handoff:\n  session_log_max_lines: 15\n')
        blocks = ''.join('---\n### %s 08:15 | codex\n\n**목표:** g\n**요약:** OLD-%03d %s\n\n' % (days_ago(9), n, 'x' * 900) for n in range(203))
        self.log.write_text('# SESSION LOG\n\n' + blocks + '---\n### %s 08:15 | codex\n\n**목표:** ' % days_ago(12) + 'x' * (LIMIT - 65 - len(blocks.encode())) + '\n')
        self.assertTrue(LIMIT - 40 < self.log.stat().st_size <= LIMIT, self.log.stat().st_size)
        before = self.log.read_bytes()
        result = run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % 1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('more than one archive can hold', result.stderr)
        self.assertNotIn('mv ', result.stderr)
        self.assertEqual((self.log.read_bytes(), self.log.with_name('SESSION_LOG.archive.md').exists()), (before, False))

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
        path.write_text(old.replace(replaced, replaced + 'x' * (LIMIT - 100 - len(old.encode())) + '\n'))
        payload = json.dumps(dict(title='t', agreement='a', decision='d', rejected='없음', reason='r'))
        error = self.refused('sm-decision-write', path, payload)
        name = re.search(r'move by hand to (\S+?\.md)', error).group(1)
        self.assertIn('add "%s" to handoff_docs of unit "alpha"' % name, error)
        # As it says: a replaced decision goes to that document, which is registered.
        text = path.read_text()
        start, end = text.index('## D-0002'), text.index('## D-0001')
        path.with_name(name).write_text('# DECISIONS ARCHIVE\n\n' + text[start:end])
        path.write_text(text[:start] + text[end:])
        self.declare(name)
        self.assertEqual(self.ok(run(self.root, 'sm-decision-write', path, stdin=payload)).stdout.strip(), 'D-0004')


if __name__ == '__main__':
    unittest.main(verbosity=2)
