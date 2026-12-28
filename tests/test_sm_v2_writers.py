#!/usr/bin/env python3
"""SM-V02 / AT33,34,47 integration against this repository's core (paths from the test layout)."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from sm_support import (hub, registry, unit, run, snapshot, child_env, hub_doc, registry_path, output_path,
                        write_config, days_ago, CONTEXT, LOG, LOG_DATE, DECISIONS, BODY)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
from handoff_io import file_lock, LockTimeout
from handoff_transform import rollover_context, rollover_log

PAYLOAD = dict(title='new decision', agreement='사용자 "synthetic approval"', decision='new rule', rejected='없음', reason='fixture')


class Writers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = hub(Path(self.tmp.name) / 'hub', config={'handoff': {'lock_timeout_seconds': 10}})
        self.log = self.root / 'alpha/SESSION_LOG.md'

    def tearDown(self):
        self.tmp.cleanup()

    def write_log(self, path=None, body=BODY):
        return run(self.root, 'sm-logblock', path or self.log, '--agent', 'Codex', stdin=body)

    def test_AT33_hub_recording_target_and_unregistered_outside_write_zero(self):
        r = run(self.root, 'sm-handoff-target', self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        paths = json.loads(r.stdout)
        self.assertEqual(paths, {name: str(hub_doc(self.root, name)) for name in ('CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md')})
        r = self.write_log(paths['SESSION_LOG.md'])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.root / 'SESSION_LOG.md').exists())
        unknown = self.root / 'unknown'
        unknown.mkdir()
        outside = Path(self.tmp.name) / 'outside'
        outside.mkdir()
        for directory in (unknown, outside):
            before = list(directory.iterdir())
            r = self.write_log(directory / 'SESSION_LOG.md')
            self.assertNotEqual(r.returncode, 0)
            self.assertEqual(list(directory.iterdir()), before)
            r = run(self.root, 'sm-handoff-target', directory)
            self.assertNotEqual(r.returncode, 0)

    def test_deepest_resolved_unit_and_default_deny_write_zero(self):
        registry(self.root, [unit('alpha'), unit('nested', 'alpha/child')], default_deny=['blocked/**'])
        child = self.root / 'alpha/child'
        child.mkdir()
        (child / 'SESSION_LOG.md').write_text(LOG)
        (child / 'CONTEXT.md').write_text(CONTEXT)
        (child / 'DECISIONS.md').write_text(DECISIONS)
        sub = child / 'src'
        sub.mkdir()
        link = self.root / 'alias'
        link.symlink_to(sub, target_is_directory=True)
        for directory in (sub, link):
            r = run(self.root, 'sm-handoff-target', directory)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(json.loads(r.stdout)['SESSION_LOG.md'], str(child / 'SESSION_LOG.md'))
        parent = self.log.read_bytes()
        self.assertEqual(self.write_log(child / 'SESSION_LOG.md').returncode, 0)
        self.assertEqual(self.log.read_bytes(), parent)
        blocked = self.root / 'blocked'
        blocked.mkdir()
        registry(self.root, [unit('alpha'), unit('blocked')], default_deny=['blocked/SESSION_LOG.md'])
        r = self.write_log(blocked / 'SESSION_LOG.md')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('E_POLICY_BLOCKED', r.stderr)
        self.assertEqual(list(blocked.iterdir()), [])

    def test_high_write_denied_even_after_read_confirmation(self):
        registry(self.root, [unit('alpha', sensitivity='high')])
        before = snapshot([self.log])
        r = run(self.root, 'sm-ctx4', 'alpha', '--confirm-high', 'alpha synthetic handoff read')
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.write_log()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(snapshot([self.log]), before)
        self.assertFalse(self.log.with_name('.SESSION_LOG.md.lock').exists())

    def test_AT34_registry_generated_report_bytes_mtime_unchanged(self):
        report = output_path(self.root, 'registry_report')
        report.write_text('pre-existing generated report\n')
        paths = [report, registry_path(self.root)]
        before = snapshot(paths)
        r = self.write_log()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(snapshot(paths), before)

    def test_two_writers_and_timeout_foreign_lock_preserved(self):
        old = self.log.read_text()
        def insert(number):
            return self.write_log(body=BODY.replace('synthetic summary', 'writer-%d' % number))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(insert, range(2)))
        self.assertEqual([r.returncode for r in results], [0, 0], [r.stderr for r in results])
        text = self.log.read_text()
        self.assertIn('writer-0', text)
        self.assertIn('writer-1', text)
        print('2 log writers exits=' + json.dumps([r.returncode for r in results]) + '; each unique body survived=true; config_timeout=10')
        self.assertIn(old.split('---\n',1)[1], text)
        write_config(self.root, 'handoff:\n  lock_timeout_seconds: 1\n')
        lock = self.log.with_name('.SESSION_LOG.md.lock')
        lock.write_text('{"pid":999,"host":"foreign","ts":"2031-03-30T00:00:00+00:00"}\n')
        before = snapshot([self.log, lock])
        started = time.monotonic()
        r = self.write_log()
        self.assertNotEqual(r.returncode, 0)
        self.assertLess(time.monotonic()-started, 3)
        self.assertIn('LockTimeout', r.stderr)
        self.assertEqual(snapshot([self.log, lock]), before)

    def test_lock_json_and_reread_after_wait(self):
        lock = self.log.with_name('.SESSION_LOG.md.lock')
        with file_lock(self.log, 1):
            payload = json.loads(lock.read_text())
            self.assertEqual(set(payload), {'pid', 'host', 'ts', 'computer', 'kernel_lock', 'kernel'})
            self.assertEqual(payload['pid'], os.getpid())
            self.assertRegex(payload['ts'], r'[+-]\d\d:\d\d$')
            env = child_env(self.root)
            process = subprocess.Popen([sys.executable, str(ROOT/'bin/sm-logblock'), str(self.log), '--agent', 'Codex'],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
            process.stdin.write(BODY)
            process.stdin.close()
            time.sleep(.15)
            self.log.write_text(self.log.read_text() + '\nFOREIGN-EDIT-PRESERVED\n')
        process.wait(timeout=10)
        error = process.stderr.read()
        process.stderr.close()
        process.stdout.close()
        self.assertEqual(process.returncode, 0, error)
        self.assertIn('FOREIGN-EDIT-PRESERVED', self.log.read_text())
        self.assertFalse(lock.exists())

    def test_context_intent_merge_conflict_and_completed_only_rollover(self):
        context = self.root / 'alpha/CONTEXT.md'
        patch = {'append': {'next': ['- [ ] added'], 'questions': ['- [ ] foreign question']}, 'complete': ['- [ ] pending']}
        r = run(self.root, 'sm-context-write', context, '--agent', 'Codex', stdin=json.dumps(patch))
        self.assertEqual(r.returncode, 0, r.stderr)
        text = context.read_text()
        self.assertIn('- [ ] unresolved', text)
        self.assertIn('- [ ] added', text)
        self.assertIn('- [x] pending', text)
        before = context.read_bytes()
        r = run(self.root, 'sm-context-write', context, '--agent', 'Codex',
                stdin=json.dumps({'goal':'replace', 'expected': {'goal':'stale snapshot'}}))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(context.read_bytes(), before)
        registry(self.root, [unit('alpha', handoff_docs=['CONTEXT.md','CONTEXT.archive.md','SESSION_LOG.md','DECISIONS.md'])])
        write_config(self.root, 'handoff:\n  context_soft_bytes: 100\n  context_hard_bytes: 100\n')  # none of the finished fit
        legacy = context.with_name('CONTEXT-archive.md')
        legacy.write_bytes(b'LEGACY-ARCHIVE-ORIGINAL\n')
        r = run(self.root, 'sm-rollover', context, '--apply')
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('unfinished content preserved', r.stderr)
        text, archived = context.read_text(), context.with_name('CONTEXT.archive.md').read_text()
        for line in ('- [ ] added', '- [ ] unresolved', '- [ ] foreign question'):
            self.assertIn(line, text)
            self.assertNotIn(line, archived)
        for line in ('- [x] pending', '- [x] completed', '- [x] old done'):
            self.assertIn(line, archived)
            self.assertNotIn(line, text)
        self.assertEqual(legacy.read_bytes(), b'LEGACY-ARCHIVE-ORIGINAL\n')

    def test_context_soft_or_hard_gate_and_continuation_exact_bytes(self):
        cfg = {'labels': dict(goal='현재 목표', next='다음 할 일', branches='진행 중 브랜치', questions='열린 질문', done='완료된 것', last_session='마지막 세션 요약'),
               'context_soft_bytes': 1, 'context_hard_bytes': 1}
        original = CONTEXT.replace('- [x] old done\n', '- [x] exact done\n  nested code `[]`\n\n')
        kept, moved, warnings = rollover_context(original, cfg)
        self.assertIn('- [x] exact done\n  nested code `[]`\n\n', moved)
        self.assertIn('- [ ] unresolved', kept)
        self.assertTrue(warnings)
        nested = original.replace('- [x] exact done', '- [x] parent done\n  - [ ] unfinished nested')
        nested_kept, nested_moved, _ = rollover_context(nested, cfg)
        self.assertIn('unfinished nested', nested_kept)
        self.assertNotIn('unfinished nested', nested_moved)
        for soft, hard, moves in ((99999, 1, True), (1, 99999, True), (99999, 99999, False)):
            cfg.update(context_soft_bytes=soft, context_hard_bytes=hard)
            self.assertEqual(bool(rollover_context(original, cfg)[1]), moves)

    def test_log_rollover_oldest_exact_and_foreign_archive_lock(self):
        registry(self.root, [unit('alpha', handoff_docs=['CONTEXT.md','DECISIONS.md','SESSION_LOG.md','SESSION_LOG.archive.md'])])
        write_config(self.root, 'handoff:\n  session_log_max_lines: 15\n  lock_timeout_seconds: 1\n')
        oldest = '---\n### ' + days_ago(33) + ' 08:15 | codex\n\n**목표:** OLDEST\n**요약:** bytes `a`\n\n'
        middle = '---\n### ' + days_ago(24) + ' 08:15 | codex\n\n**목표:** middle\n**요약:** keep\n\n'
        self.log.write_text(LOG + '\n' + oldest + middle)
        archive = self.log.with_name('SESSION_LOG.archive.md')
        lock = archive.with_name('.SESSION_LOG.archive.md.lock')
        lock.write_text('FOREIGN')
        r = self.write_log(body=BODY.replace('synthetic summary', 'while locked'))
        self.assertEqual(r.returncode, 0, r.stderr)
        for kept in (oldest, middle.rstrip(), 'while locked'):
            self.assertIn(kept, self.log.read_text())
        self.assertFalse(archive.exists())
        self.assertEqual(lock.read_text(), 'FOREIGN')
        lock.unlink()
        r = self.write_log()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(oldest, archive.read_text())
        self.assertNotIn('OLDEST', self.log.read_text())
        self.assertIn('synthetic summary', self.log.read_text())

    def test_records_of_one_minute_move_oldest_first(self):
        # A new record goes on top, so the lowest of the same minute is the oldest.
        blocks = ['---\n### %s 08:15 | codex\n\n**목표:** %s\n\n' % (days_ago(3), name) for name in ('NEWEST', 'MIDDLE', 'OLDEST')]
        kept, moved, _ = rollover_log('# SESSION LOG\n\n' + ''.join(blocks), 13)
        self.assertEqual((kept, moved), ('# SESSION LOG\n\n' + blocks[0] + blocks[1], blocks[2]))

    def test_decision_max_plus_one_two_writers_and_body_immutability(self):
        path = self.root / 'alpha/DECISIONS.md'
        old = path.read_text()
        def insert(number):
            return run(self.root, 'sm-decision-write', path, stdin=json.dumps(dict(PAYLOAD, title='writer%d'%number)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(insert, range(2)))
        self.assertEqual([r.returncode for r in results], [0,0], [r.stderr for r in results])
        self.assertEqual({r.stdout.strip() for r in results}, {'D-0004','D-0005'})
        print('decision writer IDs=' + json.dumps([r.stdout.strip() for r in results]) + '; historical bytes preserved=true')
        self.assertIn(old.split('\n',1)[1], path.read_text())
        registry(self.root, [unit('alpha', handoff_docs=['CONTEXT.md','DECISIONS.md','DECISIONS.archive.md','SESSION_LOG.md'])])
        archive = path.with_name('DECISIONS.archive.md')
        archive.write_text('# archive\n\n## D-0008 · 2031-03-01 · historical\n**상태:** 대체됨(→D-0001)\n')
        r = run(self.root, 'sm-decision-write', path, stdin=json.dumps(PAYLOAD))
        self.assertEqual(r.stdout.strip(), 'D-0009', r.stderr)

    def test_hub_legacy_id_and_only_explicit_status_line_changes(self):
        path = hub_doc(self.root, 'DECISIONS.md')
        old = path.read_text()
        payload = dict(PAYLOAD, supersedes=[{'id':'HUB-D-0001','scope':'old range only'}])
        r = run(self.root, 'sm-decision-write', path, stdin=json.dumps(payload))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), 'HUB-D-0004')
        text = path.read_text()
        # All historical bytes except one explicitly authorized status value survive.
        expected = old.split('\n',1)[1].replace('- **상태:** 유효.', '- **상태:** 부분 대체됨(→HUB-D-0004: old range only)')
        self.assertIn(expected, text)
        self.assertIn('## D-0001 ·', text)
        r = run(self.root, 'sm-decisions', '--hub')
        self.assertIn('old range only', r.stdout)

    def test_partial_replacement_keeps_earlier_markers(self):
        path = self.root / 'alpha/DECISIONS.md'
        def write(entry):
            return run(self.root, 'sm-decision-write', path, stdin=json.dumps(dict(PAYLOAD, supersedes=[entry])))
        # D-0003 is already partially replaced (→D-0004); a second partial replacement appends.
        r = write({'id': 'D-0003', 'scope': 'second range'})
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'D-0004'), r.stderr)
        self.assertIn('**상태:** 부분 대체됨(→D-0004: only one range; →D-0004: second range)', path.read_text())
        # Full replacement of a partially replaced decision keeps the earlier markers too.
        r = write({'id': 'D-0003', 'scope': None})
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'D-0005'), r.stderr)
        self.assertIn('**상태:** 대체됨(→D-0005; 이전 부분 대체: →D-0004: only one range; →D-0004: second range)', path.read_text())
        # A fully replaced decision cannot be replaced again; nothing is written.
        before = path.read_bytes()
        r = write({'id': 'D-0002', 'scope': 'late range'})
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(path.read_bytes(), before)
        # Valid → partial is unchanged behavior (trailing period dropped with the value).
        r = write({'id': 'D-0001', 'scope': 'first range'})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('- **상태:** 부분 대체됨(→D-0006: first range)', path.read_text())

    def test_high_confirmation_record_input_and_original_preservation(self):
        registry(self.root, [unit('alpha', sensitivity='high')])
        path = hub_doc(self.root, 'SESSION_LOG.md')
        confirmation = json.dumps([{'unit':'alpha','purpose':'synthetic handoff read','scope':'CONTEXT 4 sections'}])
        r = run(self.root, 'sm-logblock', path, '--agent', 'Codex', '--high-confirmation', confirmation, stdin=BODY)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('**high 확인:** unit=alpha; 목적=synthetic handoff read; 범위=CONTEXT 4 sections', path.read_text())
        before = path.read_bytes()
        r = run(self.root, 'sm-logblock', path, '--agent', 'Codex', '--high-confirmation', '[{"unit":"alpha","scope":"missing purpose"}]', stdin=BODY)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(path.read_bytes(), before)

    def test_same_source_different_rollover_intent_does_not_drop_archive_bytes(self):
        from handoff_transform import archive_append
        archived = archive_append(None, 'original and completed A\n', 'ARCHIVE', 'intent-A')
        retried = archive_append(archived, 'original and completed A\n', 'ARCHIVE', 'intent-A')
        self.assertEqual(retried, archived)
        different = archive_append(archived, 'original and completed B\n', 'ARCHIVE', 'intent-B')
        self.assertIn('completed A', different)
        self.assertIn('completed B', different)

    def test_AT47_basis_matching_changed_and_missing(self):
        path = hub_doc(self.root, 'SESSION_LOG.md')
        r = self.write_log(path)
        self.assertEqual(r.returncode, 0, r.stderr)
        text = path.read_text()
        self.assertRegex(text, r'\*\*기준:\*\* registry_revision=sha256:[0-9a-f]{64}; policy=sha256:[0-9a-f]{64}')
        r = run(self.root, 'sm-brief', '--hub')
        self.assertIn('허브 기준:** 일치', r.stdout)
        current = path.read_text()
        path.write_text(LOG.replace(LOG_DATE, days_ago(33)) + current.split('\n',1)[1])
        r = run(self.root, 'sm-brief', '--hub')
        self.assertIn('허브 기준:** 일치', r.stdout)
        (self.root / 'AGENTS.md').write_text('changed root policy\n')
        r = run(self.root, 'sm-brief', '--hub')
        self.assertIn('허브 기준:** 불일치(경고)', r.stdout)
        path.write_text(LOG)
        r = run(self.root, 'sm-brief', '--hub')
        self.assertIn('허브 기준:** 없음(정보)', r.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
