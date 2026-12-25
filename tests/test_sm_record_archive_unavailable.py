#!/usr/bin/env python3
"""The record is saved when old text cannot be moved to the archive, and what cannot be called saved fails."""
import concurrent.futures
import json
import os
import unittest
from record_support import ARCHIVES, Base, DEFAULT_DOCS, LIMIT, RECORD, tag
from sm_support import days_ago, hub_doc, LOG, ops, registry, registry_path, run, run_many, unit, write_config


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


if __name__ == '__main__':
    unittest.main(verbosity=2)
