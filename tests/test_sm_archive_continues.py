#!/usr/bin/env python3
"""A full archive is put aside under a number and closing goes on: nobody registers, renames or moves anything."""
import concurrent.futures
import json
import unittest
from archive_support import Archives
from kill_support import block, files
from record_support import ARCHIVES, closing, DEFAULT_DOCS, LIMIT, RECORD, tag
from sm_support import days_ago, hub_doc, ops, run, run_many, write_config


class Continues(Archives):
    def test_full_archive_goes_on_for_both_documents_in_a_project_and_in_the_hub(self):
        hub_log, hub_context = hub_doc(self.root, 'SESSION_LOG.md'), hub_doc(self.root, 'CONTEXT.md')
        hub_log.write_text(self.log.read_text())
        hub_context.write_text(self.context.read_text())
        for path in (self.log, self.context, hub_log, hub_context):
            with self.subTest(document=path.relative_to(self.root).as_posix()):
                archive = path.with_name(path.stem + '.archive.md')
                self.fill(archive, LIMIT - 50)
                old = archive.read_text()
                if path.name == 'SESSION_LOG.md':
                    result = self.close(1, path)
                else:
                    result = self.ok(run(self.root, 'sm-context-write', path, '--agent', 'claude', stdin=json.dumps({'append': {'next': ['- [ ] ' + tag(1)]}})))
                self.assertNotIn('old text stays', result.stderr)
                self.assertEqual(self.aside(1, path).read_text(), old)
                self.assertTrue(archive.read_text().startswith('# %s\n\n> 앞선 보관: %s\n' % (archive.stem, self.aside(1, path).name)))
                kept = self.kept(path)
                self.assertEqual([kept.count(mark) for mark in [tag(1)] + ['OLD-%d-' % n for n in range(6)] + ['ARCHIVED-%d-' % n for n in range(9)]], [1] * 16)
        # What was put aside is read by its name, and a project lists it.
        listed = [entry['relative_path'] for entry in json.loads(ops(self.root, 'context', 'alpha', '--json').stdout)['data']['handoff_manifest']]
        self.assertEqual(listed, DEFAULT_DOCS + ['CONTEXT.archive.md', 'CONTEXT.archive.001.md', 'SESSION_LOG.archive.md', 'SESSION_LOG.archive.001.md'])
        for source in (['alpha'], ['--hub']):
            for name in ('SESSION_LOG.archive.001.md', 'CONTEXT.archive.001.md'):
                self.assertIn('ARCHIVED-8-', self.ok(run(self.root, 'sm-read', *source, '--path', name)).stdout)

    def test_real_records_for_a_long_time(self):
        """Long records, so that several archives fill up in a test. Registered or not makes no difference."""
        write_config(self.root, 'handoff:\n  session_log_max_lines: 60\n')
        for registered in (False, True):
            with self.subTest(registered=registered):
                for path in files(self.log):
                    path.unlink()
                self.declare(*(ARCHIVES if registered else ()))
                self.log.write_text('# SESSION LOG\n')
                runs = [(tool, args, text + '자세한 기록 ' * 1100) for tool, args, text in (closing(self.log, n) for n in range(45))]
                results = run_many(self.root, runs)
                self.assertEqual([r.returncode for r in results], [0] * 45, results[-1].stderr)
                self.assertNotIn('old text stays', ''.join(r.stderr for r in results))
                found = files(self.log)
                self.assertGreaterEqual(len(found), 5, found)
                kept = self.kept(self.log)
                self.assertEqual([kept.count(tag(n)) for n in range(45)], [1] * 45)
                self.assertLessEqual(max(p.stat().st_size for p in found), LIMIT)
                # From any archive the line at its top leads to the one before, down to the first.
                steps, name = [], self.archive.name
                while name:
                    text = json.loads(ops(self.root, 'read', 'alpha', name, '--json').stdout)['data']['content']
                    steps.append(name)
                    line = text.split('\n')[2]
                    name = line[len('> 앞선 보관: '):] if line.startswith('> 앞선 보관: ') else None
                self.assertEqual(steps[::-1], [p.name for p in found if p not in (self.log, self.archive)] + [self.archive.name])
                self.assertIn('**마지막 세션 요약:**', self.ok(run(self.root, 'sm-brief', 'alpha')).stdout)

    def test_up_to_the_last_byte(self):
        # How much one closing adds is measured, then the archive is made to fit exactly, and one byte short of it.
        start = self.log.read_text()
        self.fill(self.archive, 5000)
        at = '%s 09:00' % days_ago(1)
        write = lambda: self.ok(run(self.root, 'sm-logblock', self.log, '--agent', 'claude', '--at', at, stdin=RECORD % 1))
        write()
        added = self.archive.stat().st_size - 5000
        for size, aside in ((LIMIT - added, False), (LIMIT - added + 1, True)):
            with self.subTest(size=size):
                self.log.write_text(start)
                self.fill(self.archive, size)
                write()
                self.assertEqual(self.aside(1).exists(), aside)
                self.assertEqual(self.archive.stat().st_size == LIMIT, not aside)
                for path in files(self.log):
                    self.assertEqual(ops(self.root, 'read', 'alpha', path.name, '--json').returncode, 0)

    def test_archive_an_earlier_version_made_too_long(self):
        # v0.3.0 could write past the limit once; after that nothing could read or add to the file.
        for size in (LIMIT + 1, LIMIT + 20000, 3 * LIMIT + 5):
            with self.subTest(size=size):
                for path in files(self.log)[1:]:
                    path.unlink()
                self.log.write_text('# SESSION LOG\n' + ''.join(block(20 + n, 'OLD-%d-' % n) for n in range(6)))
                text = '# SESSION LOG ARCHIVE\n' + ''.join(block(90, 'ARCHIVED-%04d-' % n + 'x' * 900) for n in range(size // 980))
                self.archive.write_text(text + 'y' * (size - len(text.encode()) - 1) + '\n')
                count = text.count('ARCHIVED-')
                self.assertNotIn('old text stays', self.close(1).stderr)
                kept = self.kept(self.log)
                self.assertEqual([kept.count('ARCHIVED-%04d-' % n) for n in range(count)], [1] * count)
                self.assertLessEqual(max(p.stat().st_size for p in files(self.log)), LIMIT)
                for path in files(self.log):
                    self.assertEqual(ops(self.root, 'read', 'alpha', path.name, '--json').returncode, 0, path.name)

    def test_more_moves_at_once_than_one_archive_holds(self):
        # A log that waited for its archive since v0.3.0, close to the limit itself.
        write_config(self.root, 'handoff:\n  session_log_max_lines: 15\n')
        blocks = ''.join('---\n### %s 08:15 | codex\n\n**목표:** g\n**요약:** WAITED-%03d %s\n\n' % (days_ago(9), n, 'x' * 900) for n in range(203))
        self.log.write_text('# SESSION LOG\n\n' + blocks + '---\n### %s 08:15 | codex\n\n**목표:** ' % days_ago(12) + 'x' * (LIMIT - 65 - len(blocks.encode())) + '\n')
        self.assertTrue(LIMIT - 60 < self.log.stat().st_size <= LIMIT, self.log.stat().st_size)
        self.assertNotIn('old text stays', self.close(1).stderr)
        self.assertLess(self.log.stat().st_size, 3000)
        kept = self.kept(self.log)
        self.assertEqual([kept.count('WAITED-%03d ' % n) for n in range(203)] + [kept.count(tag(1))], [1] * 204)
        self.assertLessEqual(max(p.stat().st_size for p in files(self.log)), LIMIT)

    def test_sessions_closing_at_once(self):
        write_config(self.root, 'handoff:\n  session_log_max_lines: 30\n  lock_timeout_seconds: 120\n')
        self.fill(self.archive, LIMIT - 1500)
        with concurrent.futures.ThreadPoolExecutor(6) as pool:
            for result in pool.map(self.close, range(12)):
                self.assertNotIn('old text stays', result.stderr)
        kept = self.kept(self.log)
        marks = [tag(n) for n in range(12)] + ['OLD-%d-' % n for n in range(6)] + ['ARCHIVED-%d-' % n for n in range(9)]
        self.assertEqual([kept.count(mark) for mark in marks], [1] * len(marks))
        self.assertTrue(self.aside(1).exists())

    def test_a_file_made_by_hand_under_that_name_is_gone_on_with(self):
        self.archive.write_text('KEPT BY HAND')
        self.assertNotIn('old text stays', self.close(1).stderr)
        self.assertTrue(self.archive.read_text().startswith('KEPT BY HAND\n'))
        self.assertIn('OLD-5-', self.archive.read_text())

    def test_rollover_tool(self):
        self.fill(self.archive, LIMIT - 50)
        self.assertIn('applied=True', self.ok(run(self.root, 'sm-rollover', self.log, '--apply')).stdout)
        self.assertTrue(self.aside(1).exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
