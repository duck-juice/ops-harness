#!/usr/bin/env python3
"""The record of a session is saved even when old text cannot be moved to the archive, and nothing written is lost."""
import concurrent.futures
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from sm_support import (hub, registry, unit, run, run_many, ops, child_env, hub_doc, registry_path, write_config,
                        days_ago, CONTEXT, LOG)

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 200000  # bytes one document may have to be read (ops_runtime_core.MAX_BODY_BYTES)
DEFAULT_DOCS = ['CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md']  # what add-unit is given in v0.3.0
ARCHIVES = ['CONTEXT.archive.md', 'SESSION_LOG.archive.md']
# A record as the closing skill writes it: six fields, about 670 bytes with its header.
RECORD = ('**목표:** 주문 화면에서 배송지를 바꾸면 배송비가 다시 계산되게 고친다\n'
          '**완료:** 배송지 변경 때 배송비를 다시 부르게 하고, 도서 산간 요금표를 새 표로 바꿈. 문구 두 곳 수정\n'
          '**미완료:** 여러 배송지로 나눠 보내는 주문은 아직 옛 요금을 씀\n'
          '**결정:** 배송비는 화면이 아니라 서버가 계산한 값만 보여 준다\n'
          '**검증:** 단위 시험 42개 통과, 시험 서버에서 주문 세 건을 직접 넣어 금액 확인함\n'
          '**요약:** 배송비 다시 계산은 끝났고 나눠 보내기가 남음 tag-%03d-\n')


def tag(number):
    return 'tag-%03d-' % number


def closing(log, number):
    return 'sm-logblock', [log, '--agent', 'claude'], RECORD % number


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = hub(Path(self.tmp.name) / 'hub', units=[unit('alpha', handoff_docs=DEFAULT_DOCS)])
        self.log = self.root / 'alpha/SESSION_LOG.md'
        self.context = self.root / 'alpha/CONTEXT.md'

    def tearDown(self):
        self.tmp.cleanup()

    def declare(self, *more):
        registry(self.root, [unit('alpha', handoff_docs=DEFAULT_DOCS + list(more))])

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def warning(self, result):
        """The one line that says old text stayed."""
        lines = [line for line in result.stderr.splitlines() if 'old text stays' in line]
        self.assertEqual(len(lines), 1, result.stderr)
        return lines[0]


class HundredClosings(Base):
    def close(self, count):
        self.log.write_text('# SESSION LOG\n')
        size = len((RECORD % 0).encode()) + len('---\n### 2031-01-01 10:00 | claude\n\n\n')
        self.assertTrue(640 <= size <= 700, size)
        return run_many(self.root, [closing(self.log, n) for n in range(count)])

    def test_default_registration_keeps_all_hundred(self):
        results = self.close(100)
        self.assertEqual([r.returncode for r in results], [0] * 100,
                         next((r.stderr for r in results if r.returncode), ''))
        text = json.loads(ops(self.root, 'read', 'alpha', 'SESSION_LOG.md', '--json').stdout)['data']['content']
        self.assertEqual([text.count(tag(n)) for n in range(100)], [1] * 100)
        self.assertFalse(self.log.with_name('SESSION_LOG.archive.md').exists())
        # The limit is 300 lines: before it nothing is said, after it every closing says what to register.
        self.assertNotIn('old text stays', results[0].stderr)
        self.assertIn('add "SESSION_LOG.archive.md" to handoff_docs of unit "alpha"', self.warning(results[-1]))

    def test_the_line_in_the_warning_is_enough_to_move_everything_that_waited(self):
        self.close(60)
        self.declare('SESSION_LOG.archive.md')
        result = self.ok(run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % 60))
        self.assertNotIn('old text stays', result.stderr)
        text, archived = self.log.read_text(), self.log.with_name('SESSION_LOG.archive.md').read_text()
        self.assertLessEqual(len(text.splitlines()), 300)
        self.assertEqual([(text + archived).count(tag(n)) for n in range(61)], [1] * 61)

    def test_registered_archive_takes_the_old_ones(self):
        self.declare('SESSION_LOG.archive.md')
        results = self.close(100)
        self.assertEqual([r.returncode for r in results], [0] * 100)
        self.assertNotIn('old text stays', ''.join(r.stderr for r in results))
        text, archived = self.log.read_text(), self.log.with_name('SESSION_LOG.archive.md').read_text()
        self.assertLessEqual(len(text.splitlines()), 300)
        self.assertEqual([(text + archived).count(tag(n)) for n in range(100)], [1] * 100)


class ArchiveUnavailable(Base):
    """Every reason an archive cannot take text, for both writers that move text."""

    def setUp(self):
        super().setUp()
        write_config(self.root, 'handoff:\n  session_log_max_lines: 15\n  context_soft_bytes: 100\n  context_hard_bytes: 600\n')
        self.log.write_text(LOG + ''.join('\n---\n### %s 08:15 | codex\n\n**목표:** OLD-%d\n**요약:** old\n' % (days_ago(20 + n), n)
                                          for n in range(3)))
        self.writers = [
            (self.log, 'OLD-2', lambda mark: ('sm-logblock', [self.log, '--agent', 'claude'], RECORD.replace('tag-%03d-', mark))),
            (self.context, 'old done', lambda mark: ('sm-context-write', [self.context, '--agent', 'claude'],
                                                     json.dumps({'append': {'next': ['- [ ] ' + mark]}}))),
        ]

    def each(self, prepare, expect, declared=True):
        """prepare(archive) breaks it; two records in a row are saved, old text stays, the archive is as it was."""
        self.declare(*(ARCHIVES if declared else []))
        for path, old, write in self.writers:
            with self.subTest(document=path.name):
                archive = path.with_name(path.stem + '.archive.md')
                state = prepare(archive)
                for result in run_many(self.root, [write('FIRST-RECORD'), write('SECOND-RECORD')]):
                    line = self.warning(self.ok(result))
                    self.assertIn(archive.name, line)
                    for part in expect:
                        self.assertIn(part, line)
                text = path.read_text()
                self.assertEqual([text.count(mark) for mark in ('FIRST-RECORD', 'SECOND-RECORD', old)], [1, 1, 1])
                self.assertEqual(state(), state.before)
                self.assertFalse(path.with_name('.' + path.name + '.lock').exists())

    @staticmethod
    def watch(path):
        def state():
            return (os.readlink(path) if path.is_symlink() else None, path.read_bytes()) if os.path.lexists(path) else None
        state.before = state()
        return state

    def test_not_registered(self):
        name = registry_path(self.root).relative_to(self.root).as_posix()
        self.each(self.watch, ['not registered', 'add "', '" to handoff_docs of unit "alpha" in ' + name], declared=False)

    def test_not_registered_but_there(self):
        def prepare(archive):
            archive.write_text('KEPT BY HAND\n')
            return self.watch(archive)
        self.each(prepare, ['not registered'], declared=False)

    def test_full(self):
        def prepare(archive):
            archive.write_text('x' * (LIMIT + 1))
            return self.watch(archive)
        self.each(prepare, ['no room', 'mv -n ', 'too long for ops read'])
        # Nothing makes such an archive readable again, so registering its new name is not offered as if it did.
        result = self.ok(run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % 1))
        self.assertNotIn('handoff_docs', self.warning(result))

    def test_would_become_too_long_to_read(self):
        def prepare(archive):
            archive.write_text('x' * (LIMIT - 20) + '\n')
            return self.watch(archive)
        self.each(prepare, ['no room', 'mv -n ', 'to handoff_docs of unit "alpha"'])
        for name in ARCHIVES:
            self.assertEqual(ops(self.root, 'read', 'alpha', name, '--json').returncode, 0)

    def test_lock_left_by_another_computer(self):
        def prepare(archive):
            lock = archive.with_name('.' + archive.name + '.lock')
            lock.write_text('{"pid": 1, "host": "elsewhere", "ts": "2031-03-30T00:00:00+00:00"}\n')
            return self.watch(lock)
        self.each(prepare, ['.lock', 'delete'])

    def test_link_in_its_place(self):
        # A declared document that links out of the project closes the whole project (ops context); one inside is
        # readable, and still never written through.
        other = self.root / 'alpha/other.md'
        other.write_text('OTHER\n')
        def prepare(archive):
            archive.symlink_to(other)
            return self.watch(archive)
        self.each(prepare, ['cannot be used', 'symlink'])
        self.assertEqual(other.read_text(), 'OTHER\n')

    def test_not_text(self):
        def prepare(archive):
            archive.write_bytes(b'\xff\xfe\x00')
            return self.watch(archive)
        self.each(prepare, ['cannot be used'])

    def test_denied_archive_is_not_opened(self):
        # Registering a denied document would close the whole project, so that is not the advice here.
        self.declare = lambda *_: registry(self.root, [unit('alpha', handoff_docs=DEFAULT_DOCS, do_not_read=['alpha/*.archive.md'])])
        def prepare(archive):
            archive.write_text('DENIED-CANARY\n')
            return self.watch(archive)
        self.each(prepare, ['must not be read', 'E_POLICY_BLOCKED', 'Do not open, rename or move it', 'ask the user'])
        line = self.warning(self.ok(run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % 1)))
        for told in ('Repair', 'move it away', 'mv ', 'handoff_docs'):
            self.assertNotIn(told, line)
        self.assertNotIn('DENIED-CANARY', self.log.read_text() + self.context.read_text())

    def test_hub_archive_full(self):
        log = hub_doc(self.root, 'SESSION_LOG.md')
        log.write_text(self.log.read_text())
        archive = log.with_name('SESSION_LOG.archive.md')
        archive.write_text('x' * (LIMIT + 1))
        result = self.ok(run(self.root, 'sm-logblock', log, '--agent', 'claude', stdin=RECORD % 1))
        self.assertIn('no room', self.warning(result))
        self.assertIn(tag(1), log.read_text())
        self.assertIn('OLD-2', log.read_text())

    def test_left_archive_lock_does_not_use_up_the_time_of_other_sessions(self):
        # The default wait for a lock is 10 seconds: whoever holds the document must not spend it on the archive.
        self.declare(*ARCHIVES)
        self.log.with_name('.SESSION_LOG.archive.md.lock').write_text('FOREIGN')
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda n: run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % n), range(2)))
        for number, result in enumerate(results):
            self.ok(result)
            self.assertIn(tag(number), self.log.read_text())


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


class NotSaved(Base):
    """What cannot be called saved still fails and leaves the document as it was."""

    def refuse(self, tool='sm-logblock', path=None, stdin=RECORD % 1):
        path = path or self.log
        before = path.read_bytes()
        result = run(self.root, tool, path, '--agent', 'claude', stdin=stdin)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertEqual(path.read_bytes(), before)
        return result

    def test_document_itself_locked(self):
        write_config(self.root, 'handoff:\n  lock_timeout_seconds: 1\n')
        for path, tool, stdin in ((self.log, 'sm-logblock', RECORD % 1), (self.context, 'sm-context-write', '{}')):
            path.with_name('.' + path.name + '.lock').write_text('FOREIGN')
            self.assertIn('LockTimeout', self.refuse(tool, path, stdin).stderr)

    @unittest.skipIf(os.geteuid() == 0, 'root writes anywhere')
    def test_folder_not_writable(self):
        self.log.parent.chmod(0o500)
        try:
            self.refuse()
        finally:
            self.log.parent.chmod(0o700)

    def test_document_that_would_become_too_long_to_read(self):
        # Past the reading limit nothing can open the document again, the archiving step included.
        old = ''.join('---\n### %s 08:15 | codex\n\n**목표:** g\n**요약:** OLD-%03d %s\n\n' % (days_ago(9), n, 'x' * 1900) for n in range(100))
        self.log.write_text('# SESSION LOG\n' + 'x' * (LIMIT - 300 - len(old.encode())) + '\n\n' + old[:-1])
        write_config(self.root, 'handoff:\n  session_log_max_lines: 100\n')
        self.assertTrue(LIMIT - 700 < self.log.stat().st_size <= LIMIT, self.log.stat().st_size)
        result = self.refuse()
        self.assertIn('E_BOUNDS_EXCEEDED', result.stderr)
        self.assertIn('add "SESSION_LOG.archive.md" to handoff_docs', result.stderr)
        # The advice works: once the archive is registered the same record is saved and the log is short again.
        self.declare('SESSION_LOG.archive.md')
        self.ok(run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % 1))
        text, archived = self.log.read_text(), self.log.with_name('SESSION_LOG.archive.md').read_text()
        self.assertIn(tag(1), text)
        self.assertEqual([(text + archived).count('OLD-%03d ' % n) for n in range(100)], [1] * 100)
        self.assertLessEqual(len(archived.encode()), LIMIT)


# Runs one tool and stops it the way kill -9 does (no cleanup) at the numbered replace, before or after it happens.
_KILLED = r'''
import os, runpy, sys
sys.dont_write_bytecode = True
tool, when, number = sys.argv[1], sys.argv[2], int(sys.argv[3]); sys.argv = sys.argv[4:]
real, seen = os.replace, []
def replace(a, b):
    seen.append(b)
    if when == 'before' and len(seen) == number: os._exit(9)
    real(a, b)
    if when == 'after' and len(seen) == number: os._exit(9)
os.replace = replace
runpy.run_path(tool, run_name='__main__')
'''


class Interrupted(Base):
    def setUp(self):
        super().setUp()
        self.declare(*ARCHIVES)
        write_config(self.root, 'handoff:\n  session_log_max_lines: 30\n  context_soft_bytes: 100\n  context_hard_bytes: 600\n')

    def everything(self, path):
        archive = path.with_name(path.stem + '.archive.md')
        return path.read_text() + (archive.read_text() if archive.exists() else '')

    def test_killed_at_every_step_loses_nothing_and_the_next_one_works(self):
        log = '# SESSION LOG\n' + ''.join('\n---\n### %s 08:15 | codex\n\n**목표:** g\n**요약:** OLD-%d\n' % (days_ago(20 + n), n) for n in range(6))
        context = CONTEXT.replace('- [x] old done\n', ''.join('- [x] OLD-%d\n' % n for n in range(6)))
        for path, start, tool, text in ((self.log, log, 'sm-logblock', RECORD % 7),
                                        (self.context, context, 'sm-context-write', json.dumps({'append': {'next': ['- [ ] tag-007-']}}))):
            archive = path.with_name(path.stem + '.archive.md')
            for when, number in (('before', 1), ('after', 1), ('before', 2), ('after', 2)):
                with self.subTest(document=path.name, killed=when, replace=number):
                    path.write_text(start)
                    if archive.exists():
                        archive.unlink()
                    argv = [sys.executable, '-B', '-c', _KILLED, str(ROOT / 'bin' / tool), when, str(number), tool, str(path), '--agent', 'claude']
                    died = subprocess.run(argv, input=text, text=True, capture_output=True, timeout=45, env=child_env(self.root))
                    self.assertEqual((died.returncode, died.stdout), (9, ''), died.stderr)
                    kept = self.everything(path)
                    self.assertEqual([n for n in range(6) if 'OLD-%d' % n not in kept], [])
                    # The archive is written first, so only after both was the record itself on disk.
                    self.assertEqual((archive.exists(), 'tag-007-' in path.read_text()), ((when, number) != ('before', 1), (when, number) == ('after', 2)))
                    for lock in path.parent.glob('.*.lock'):  # a person clears these in this version
                        lock.unlink()
                    self.ok(run(self.root, tool, path, '--agent', 'claude', stdin=text.replace('tag-007-', 'tag-008-')))
                    kept = self.everything(path)
                    self.assertEqual([n for n in range(6) if 'OLD-%d' % n not in kept], [])
                    self.assertIn('tag-008-', path.read_text())

    def test_disk_error_while_moving_and_while_saving(self):
        failing = _KILLED.replace('os._exit(9)', "raise OSError(28, 'No space left on device')")
        self.log.write_text('# SESSION LOG\n' + ''.join('\n---\n### %s 08:15 | codex\n\n**목표:** g\n**요약:** OLD-%d\n' % (days_ago(20 + n), n) for n in range(6)))
        def write(number, mark):
            argv = [sys.executable, '-B', '-c', failing, str(ROOT / 'bin/sm-logblock'), 'before', str(number), 'sm-logblock', str(self.log), '--agent', 'claude']
            return subprocess.run(argv, input=RECORD % mark, text=True, capture_output=True, timeout=45, env=child_env(self.root))
        # The archive could not be written: the record is saved with everything still in the log.
        result = self.ok(write(1, 1))
        self.warning(result)
        text = self.log.read_text()
        self.assertEqual([n for n in range(6) if 'OLD-%d' % n not in text], [])
        self.assertIn(tag(1), text)
        # The log could not be written: that is not saved, and nothing old is gone.
        before = self.log.read_bytes()
        result = write(2, 2)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((result.stdout, self.log.read_bytes()), ('', before))
        self.assertEqual(sorted(p.name for p in self.log.parent.iterdir() if p.name.startswith('.')), [])

    def test_sessions_closing_at_once_with_archiving_lose_nothing(self):
        write_config(self.root, 'handoff:\n  session_log_max_lines: 30\n  lock_timeout_seconds: 120\n')
        self.log.write_text('# SESSION LOG\n')
        def write(number):
            return run(self.root, 'sm-logblock', self.log, '--agent', 'claude', stdin=RECORD % number)
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(write, range(12)))
        self.assertEqual([r.returncode for r in results], [0] * 12, [r.stderr for r in results])
        kept = self.everything(self.log)
        self.assertEqual([kept.count(tag(n)) for n in range(12)], [1] * 12)
        self.assertTrue(self.log.with_name('SESSION_LOG.archive.md').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
