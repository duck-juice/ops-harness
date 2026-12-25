"""`ops doctor`: one broken part is reported, the others are still checked, and nothing is written."""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / 'lib'))
import layout_fixture as lf  # noqa: E402
import hub_doctor  # noqa: E402
import hub_init  # noqa: E402
from v2_fixture import child_env, run_ops, unit, write_registry  # noqa: E402
from test_v031_guide import POLICY_LINE  # noqa: E402


def tree(root):
    """Every path under root with its type, target or hash, and modification time."""
    out = {}
    for path in sorted(root.rglob('*')):
        info = path.lstat()
        body = os.readlink(path) if path.is_symlink() else hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ''
        out[str(path.relative_to(root))] = (info.st_mode, info.st_mtime_ns, body)
    return out


class DoctorTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / 'hub'
        # The core stays outside the hub: a copy per test would make macOS check every new program again.
        self.layout = lf.prepare_hub(self.root)
        (self.root / 'ops').symlink_to(REPO / 'bin' / 'ops')
        for key in hub_doctor.STATE_KEYS:
            self.layout.path(key).mkdir(parents=True, exist_ok=True)
        write_registry(self.root, [unit()])
        (self.root / unit()['primary_path']).mkdir(parents=True, exist_ok=True)
        for name in lf.harness_layout.HUB_HANDOFF_DOCS:
            (self.root / self.layout.hub_doc_rel(name)).write_text('# x\n', encoding='utf-8')
        policy = (REPO / 'templates' / 'hub' / 'AGENTS.md').read_text(encoding='utf-8')
        policy = policy.replace(lf.harness_layout.default_values()['hub_handoff_dir'] + '/',
                                self.layout.rel('hub_handoff_dir') + '/')
        (self.root / 'AGENTS.md').write_text(policy, encoding='utf-8')
        (self.root / 'CLAUDE.md').symlink_to('AGENTS.md')
        done = subprocess.run([sys.executable, '-B', str(REPO / 'bin' / 'gen-skill-links')], capture_output=True,
                              text=True, env=child_env(self.root))
        self.assertEqual(done.returncode, 0, done.stderr)

    def doctor(self, code, **kw):
        before = tree(self.root)
        done = run_ops(self.root, 'doctor', '--json', **kw)
        self.assertEqual(tree(self.root), before)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        value = json.loads(done.stdout)
        self.assertEqual((value['schema_version'], value['command'], value['warnings']), ('2.0', 'doctor', []))
        results = value['data']['results']
        self.assertEqual(tuple(r['id'] for r in results), hub_doctor.ITEMS)
        self.assertTrue(all(set(r) == {'id', 'status', 'reason'} for r in results))
        return {r['id']: (r['status'], r['reason']) for r in results}

    def only(self, found, name, status):
        """name has the status and every other item still passes."""
        self.assertEqual({k: v[0] for k, v in found.items() if v[0] != 'pass'}, {name: status}, found)

    def test_healthy_hub_passes_every_item(self):
        found = self.doctor(0)
        self.assertEqual({v[0] for v in found.values()}, {'pass'}, found)
        self.assertEqual(found['version'][1], (REPO / 'VERSION').read_text().strip())

    def test_a_lock_a_person_has_to_delete_is_named(self):
        hub = self.layout.hub_doc_rel('CONTEXT.md')
        lock = (self.root / hub).with_name('.CONTEXT.md.lock')
        lock.write_text(json.dumps({'pid': 1, 'host': 'other', 'computer': '0' * 16, 'kernel_lock': True}))
        found = self.doctor(0)
        self.only(found, 'locks', 'warn')
        self.assertIn(hub.replace('CONTEXT.md', '.CONTEXT.md.lock'), found['locks'][1])
        self.assertIn('another computer', found['locks'][1])
        self.assertTrue(lock.exists())

    def test_a_left_lock_of_a_project_document_is_only_mentioned(self):
        import handoff_io
        done = subprocess.Popen([sys.executable, '-c', 'pass'])
        done.wait()
        lock = self.root / unit()['primary_path'] / '.SESSION_LOG.md.lock'
        lock.write_text(json.dumps({'pid': done.pid, 'host': 'x', 'computer': handoff_io._computer(),
                                    'kernel_lock': True}))
        found = self.doctor(0)
        self.assertEqual(found['locks'][0], 'pass', found['locks'])
        self.assertIn('.SESSION_LOG.md.lock', found['locks'][1])
        self.assertTrue(lock.exists())

    def test_the_lock_of_gen_deny_is_looked_at_too(self):
        lock = self.layout.path('ledger_dir') / 'gen-deny.lock'
        lock.write_text('not a lock')
        self.only(self.doctor(0), 'locks', 'warn')

    def test_shell_and_python_name_the_same_items(self):
        text = (REPO / 'bin' / 'ops').read_text(encoding='utf-8')
        self.assertEqual(tuple(re.search(r'for id in ([a-z -]+); do', text).group(1).split()), hub_doctor.ITEMS)

    def test_options_are_closed(self):
        for args in (['doctor', '--all'], ['doctor', 'alpha'], ['doctor', '--json', '--json']):
            for dispatcher in (True, False):
                with self.subTest(args=args, dispatcher=dispatcher):
                    done = run_ops(self.root, *args, dispatcher=dispatcher)
                    self.assertEqual(done.returncode, 2, done.stdout)

    def test_broken_executor_is_reported_without_python(self):
        path = self.layout.path('executor')
        good = path.read_bytes()
        for body in (b'/nonexistent/python\n', b'a\nb\n', b'', b'/usr/bin/true\n', b'/bin/echo\n'):
            with self.subTest(body=body):
                path.write_bytes(body)
                found = self.doctor(1)
                self.assertEqual(found['executor'][0], 'fail')
                self.assertEqual({v[0] for k, v in found.items() if k != 'executor'}, {'not_run'})
        path.unlink()
        self.assertEqual(self.doctor(1)['executor'][0], 'fail')
        path.write_bytes(good)

    def test_broken_layout_from_the_shell_and_from_python(self):
        override = self.root / '.ops-layout'
        before = override.read_bytes() if override.exists() else b''
        override.write_bytes(before + b'unknown_key=x\n')
        self.assertEqual(self.doctor(1)['layout'][0], 'fail')
        # Only Python sees this overlap: tmp_dir above the hub handoff folder.
        above = self.layout.rel('hub_handoff_dir')
        override.write_bytes(before + b'tmp_dir=' + above.encode() + b'\n')
        found = self.doctor(1)
        self.assertEqual(found['layout'][0], 'fail')
        self.assertIn('tmp_dir', found['layout'][1])
        if self.layout.rel('state_dir') != above:  # the shell sees the overlap when both are one folder
            self.assertEqual((found['registry'][0], found['entry'][0], found['version'][0]), ('not_run', 'pass', 'pass'))

    def registry_only(self, found):
        self.assertEqual({k: v[0] for k, v in found.items() if v[0] != 'pass'},
                         {'registry': 'fail', 'projects': 'not_run', 'deny-rules': 'not_run'}, found)

    def test_broken_registry_does_not_hide_the_rest_or_quote_the_file(self):
        write_registry(self.root, [unit(primary_path='../CANARY')])
        self.registry_only(self.doctor(1))
        self.layout.path('registry').write_text('meta: [CANARY\n')
        found = self.doctor(1)
        self.registry_only(found)
        self.assertNotIn('CANARY', str(found))
        self.layout.path('registry').unlink()
        self.registry_only(self.doctor(1))

    def test_config_and_policy(self):
        self.layout.path('config').write_text('version: 9\n')
        found = self.doctor(1)
        self.assertEqual((found['config'][0], found['policy'][0], found['registry'][0]), ('fail', 'not_run', 'pass'))
        self.layout.path('config').unlink()
        (self.root / 'AGENTS.md').write_text('empty\n')
        self.only(self.doctor(1), 'policy', 'fail')
        (self.root / 'AGENTS.md').unlink()
        found = self.doctor(1)
        self.assertEqual((found['policy'][0], found['entry'][0]), ('fail', 'warn'))

    def test_state_folders(self):
        logs = self.layout.path('logs_dir')
        logs.rmdir()
        self.only(self.doctor(0), 'state', 'warn')
        logs.symlink_to(self.root)
        self.only(self.doctor(1), 'state', 'fail')

    @unittest.skipIf(os.geteuid() == 0, 'root may write anywhere')
    def test_folder_that_cannot_be_written(self):
        for key, status in (('ledger_dir', 'fail'), ('projects_dir', 'warn')):
            path = self.layout.path(key)
            path.chmod(0o555)
            try:
                with self.subTest(key=key):
                    found = self.doctor(int(status == 'fail'))
                    self.only(found, 'state', status)
                    self.assertIn(self.layout.rel(key), found['state'][1])
            finally:
                path.chmod(0o755)

    def test_setup_state(self):
        path = lf.output_path(self.root, 'setup_state')
        for state, status in (('pending', 'warn'), ('deferred', 'pass'), ('done', 'pass')):
            with self.subTest(state=state):
                path.write_text('{"version":1,"state":"%s"}\n' % state)
                self.assertEqual(self.doctor(0)['setup'][0], status)
        for text in ('{"state":"CANARY', '', '{"version":1,"state":"CANARY"}'):
            with self.subTest(text=text):
                path.write_text(text)
                found = self.doctor(1)
                self.only(found, 'setup', 'fail')
                self.assertNotIn('CANARY', str(found))
        # What the reason advises does replace the file.
        self.assertEqual(run_ops(self.root, 'setup', '--complete', '--confirmed', 'x').returncode, 0)
        self.assertEqual(self.doctor(0)['setup'][0], 'pass')

    def test_registered_project_without_a_folder(self):
        write_registry(self.root, [unit(), unit('gone "x"', self.layout.rel('projects_dir') + '/gone')])
        found = self.doctor(0)
        self.only(found, 'projects', 'warn')
        self.assertTrue(found['projects'][1].endswith(': "gone \\"x\\""'), found['projects'])

    def test_hub_handoff_documents(self):
        path = self.root / self.layout.hub_doc_rel('DECISIONS.md')
        path.unlink()
        self.only(self.doctor(0), 'handoff', 'warn')
        path.symlink_to('CONTEXT.md')
        self.assertIn('DECISIONS.md', self.doctor(0)['handoff'][1])

    def test_deny_rules_that_were_never_written(self):
        kept = unit(do_not_read=[unit()['primary_path'] + '/secret/**'])
        write_registry(self.root, [kept])
        found = self.doctor(0)
        self.only(found, 'deny-rules', 'warn')
        self.assertIn('deny_targets', found['deny-rules'][1])
        self.layout.path('config').write_text('version: 1\ndeny_targets:\n  - {runtime: claude, adapter: claude-read, '
                                              'settings_path: .claude/settings.json}\n')
        found = self.doctor(0)
        self.only(found, 'deny-rules', 'warn')
        self.assertNotIn('deny_targets', found['deny-rules'][1])
        self.assertEqual(run_ops(self.root, 'gen-deny').returncode, 0)
        found = self.doctor(0)
        self.assertEqual({v[0] for v in found.values()}, {'pass'}, found)
        self.assertIn('valid JSON', found['settings'][1])

    def test_settings_that_claude_code_cannot_read(self):
        path = self.root / '.claude' / 'settings.json'
        path.parent.mkdir(exist_ok=True)
        for body in (b'{"permissions": CANARY', b'["CANARY"]', b'\xff', b''):
            with self.subTest(body=body):
                path.write_bytes(body)
                found = self.doctor(1)
                self.only(found, 'settings', 'fail')
                self.assertNotIn('CANARY', str(found))
        path.unlink()
        path.symlink_to('missing.json')
        self.only(self.doctor(1), 'settings', 'fail')

    def test_entry_link(self):
        entry = self.root / 'ops'
        entry.unlink()
        self.only(self.doctor(1), 'entry', 'fail')
        entry.symlink_to('/usr/bin/true')
        self.only(self.doctor(1), 'entry', 'fail')
        entry.unlink()
        entry.symlink_to(REPO / 'bin' / 'ops')
        (self.root / 'CLAUDE.md').unlink()
        self.only(self.doctor(0), 'entry', 'warn')

    def test_skill_links(self):
        folder = self.layout.path('claude_skills_dir')
        link = sorted(folder.iterdir())[0]
        target = os.readlink(link)
        link.unlink()
        self.assertIn('missing', self.doctor(0)['skill-links'][1])
        link.symlink_to('nowhere')
        self.assertIn('broken', self.doctor(0)['skill-links'][1])
        link.unlink()
        link.symlink_to(target)
        lf.output_path(self.root, 'skill_links').write_text('{')
        self.only(self.doctor(1), 'skill-links', 'fail')

    def test_unfinished_deny_run_and_missing_version(self):
        lf.output_path(self.root, 'deny_pending').write_text('{}')
        self.only(self.doctor(1), 'deny-journal', 'fail')
        # The reason must not send anyone to gen-deny: it refuses while the journal is there.
        self.layout.path('config').write_text('version: 1\ndeny_targets:\n  - {runtime: claude, adapter: claude-read, '
                                              'settings_path: .claude/settings.json}\n')
        self.assertNotEqual(run_ops(self.root, 'gen-deny').returncode, 0)
        self.layout.path('config').unlink()
        lf.output_path(self.root, 'deny_pending').unlink()
        with patch.object(hub_doctor, 'core_version', return_value=None):
            data, code = hub_doctor.diagnose(self.root)
        self.assertEqual((code, data['results'][-1]['status']), (0, 'warn'))

    def test_version_file_is_one_release_number(self):
        self.assertRegex((REPO / 'VERSION').read_text(encoding='ascii'), r'\A[0-9]+\.[0-9]+\.[0-9]+\n\Z')
        self.assertEqual(hub_init.MIN_PYTHON, (3, 9))

    def policy(self):
        return self.root / 'AGENTS.md'

    def test_missing_closing_line_is_a_warning_with_the_line(self):
        self.policy().write_text(''.join(l for l in self.policy().read_text(encoding='utf-8').splitlines(True) if 'sm-decision-write' not in l), encoding='utf-8')
        found = self.doctor(0)
        self.only(found, 'policy', 'warn')
        self.assertIn(POLICY_LINE, found['policy'][1])
        self.assertIn('word for word', found['policy'][1])
        self.policy().write_text(self.policy().read_text(encoding='utf-8') + '\n' + POLICY_LINE + '\n', encoding='utf-8')
        self.assertEqual(self.doctor(0)['policy'][0], 'pass')

    def big(self, relative, size):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'x' * size)

    def test_documents_over_80_percent_are_named(self):
        primary = unit()['primary_path']
        write_registry(self.root, [unit(handoff_docs=['CONTEXT.md', 'DECISIONS.md', 'SESSION_LOG.md'])])
        for name in ('CONTEXT.md', 'SESSION_LOG.md'):
            self.big(primary + '/' + name, 160_000)
        self.assertEqual(self.doctor(0)['doc-size'][0], 'pass')  # exactly 80%
        self.big(primary + '/CONTEXT.md', 160_001)
        status, reason = self.doctor(0)['doc-size']
        self.assertEqual(status, 'warn')
        self.assertIn('CONTEXT.md', reason)
        self.assertNotIn('SESSION_LOG.md', reason)
        self.assertNotIn('no more decisions', reason)

    def test_a_decisions_document_has_its_own_limit_and_archives_are_not_counted(self):
        primary = unit()['primary_path']
        docs = ['CONTEXT.md', 'DECISIONS.md', 'CONTEXT.archive.md', 'SESSION_LOG-archive-1.md', 'DECISIONS.archive.md']
        write_registry(self.root, [unit(handoff_docs=docs)])
        for name in docs[2:]:
            self.big(primary + '/' + name, 199_000)
        self.big(self.layout.hub_doc_rel('SESSION_LOG.archive.md'), 199_000)
        self.big(primary + '/DECISIONS.md', 3_355_443)  # 80% of 4 MiB
        self.assertEqual(self.doctor(0)['doc-size'][0], 'pass')
        self.big(primary + '/DECISIONS.md', 3_600_000)
        status, reason = self.doctor(0)['doc-size']
        self.assertEqual(status, 'warn')
        self.assertIn('DECISIONS.md (85%)', reason)
        self.assertNotIn('archive', reason)

    def test_the_lock_of_an_archive_that_is_not_registered_is_looked_at(self):
        primary = unit()['primary_path']
        write_registry(self.root, [unit(handoff_docs=['CONTEXT.md', 'SESSION_LOG.md'])])
        for name in ('.CONTEXT.archive.md.lock', '.SESSION_LOG.archive.md.lock'):
            (self.root / primary / name).write_text('not a lock')
        found = self.doctor(0)
        self.only(found, 'locks', 'warn')
        self.assertIn(primary + '/.CONTEXT.archive.md.lock', found['locks'][1])
        self.assertIn(primary + '/.SESSION_LOG.archive.md.lock', found['locks'][1])

    def test_a_large_decisions_document_says_no_more_can_be_written(self):
        primary = unit()['primary_path']
        write_registry(self.root, [unit(handoff_docs=['DECISIONS.md'])])
        self.big(primary + '/DECISIONS.md', 3_600_000)
        status, reason = self.doctor(0)['doc-size']
        self.assertEqual(status, 'warn')
        self.assertIn('Once a decisions document is full no more decisions can be written', reason)
        self.assertTrue(reason.isascii(), reason)  # English like the other reasons; the skill passes it on in the user's language

    def many(self, count, *documents):
        """Projects with folder names so long that a reason naming them all is cut off."""
        folders = ['units/%02d-%s' % (i, 'long-folder-name-' * 5) for i in range(count)]
        write_registry(self.root, [unit('p%02d' % i, folder, handoff_docs=list(documents)) for i, folder in enumerate(folders)])
        return folders

    def test_what_a_full_decisions_document_means_survives_a_cut_reason(self):
        for folder in self.many(9, 'CONTEXT.md', 'DECISIONS.md'):
            self.big(folder + '/CONTEXT.md', 190_000)
            self.big(folder + '/DECISIONS.md', 3_600_000)
        status, reason = self.doctor(0)['doc-size']
        self.assertEqual(status, 'warn')
        self.assertTrue(reason.endswith('...'), reason)
        self.assertTrue(reason.startswith('Once a decisions document is full no more decisions can be written'), reason)
        self.assertIn('DECISIONS.md (85%)', reason)

    def test_locks_say_how_many_there_are_when_not_all_are_named(self):
        folders = self.many(12, 'CONTEXT.md')
        for folder in folders:
            (self.root / folder).mkdir(parents=True, exist_ok=True)
            (self.root / folder / '.CONTEXT.md.lock').write_text('not a lock')
        status, reason = self.doctor(0)['locks']
        self.assertEqual(status, 'warn')
        self.assertTrue(reason.startswith('12 lock files need a person: '), reason)
        self.assertTrue(reason.endswith('...'), reason)
        for folder in folders[1:]:
            (self.root / folder / '.CONTEXT.md.lock').unlink()
        self.assertTrue(self.doctor(0)['locks'][1].startswith('1 lock file needs a person: '), self.doctor(0)['locks'][1])

    def test_hub_documents_count_and_denied_documents_are_left_alone(self):
        primary = unit()['primary_path']
        self.big(self.layout.hub_doc_rel('SESSION_LOG.md'), 190_000)
        write_registry(self.root, [unit(handoff_docs=['CONTEXT.md'], do_not_read=[primary + '/CONTEXT.md'])])
        self.big(primary + '/CONTEXT.md', 190_000)
        status, reason = self.doctor(0)['doc-size']
        self.assertEqual(status, 'warn')
        self.assertIn(self.layout.hub_doc_rel('SESSION_LOG.md'), reason)
        self.assertNotIn(primary + '/CONTEXT.md', reason)

    def test_a_high_project_is_not_looked_at(self):
        write_registry(self.root, [unit(sensitivity='high', handoff_docs=['CONTEXT.md', 'DECISIONS.md'])])
        primary = unit()['primary_path']
        for name in ('CONTEXT.md', 'DECISIONS.md'):
            self.big(primary + '/' + name, 190_000)
        status, reason = self.doctor(0)['doc-size']
        self.assertEqual(status, 'pass', reason)
        self.assertNotIn(primary, reason)
        self.assertNotIn('95%', reason)

    def test_a_folder_linked_into_a_high_project_is_not_looked_at(self):
        inner, plain = unit()['primary_path'], 'units/plain'
        write_registry(self.root, [unit(handoff_docs=['CONTEXT.md']),
                                   unit('vault', 'units/vault', sensitivity='high', handoff_docs=['CONTEXT.md']),
                                   unit('plain', plain, handoff_docs=['CONTEXT.md'])])
        (self.root / 'units/vault/sub').mkdir(parents=True)
        self.big('units/vault/sub/CONTEXT.md', 190_000)
        (self.root / inner).rmdir()
        (self.root / inner).symlink_to(self.root / 'units/vault/sub')
        (self.root / plain).mkdir(parents=True)
        self.big(plain + '/CONTEXT.md', 170_000)
        status, reason = self.doctor(0)['doc-size']
        self.assertEqual(status, 'warn', reason)
        self.assertIn(plain + '/CONTEXT.md (85%)', reason)
        self.assertNotIn(inner, reason)
        self.assertNotIn('95%', reason)

    def deny_reason(self, adapters):
        primary = unit()['primary_path']
        write_registry(self.root, [unit(do_not_read=[primary + '/private/**'])])
        self.layout.path('config').write_text('version: 1\ndeny_targets:\n' + ''.join(
            '  - {runtime: %s, adapter: %s, settings_path: %s.json}\n' % (name, name, name) for name in adapters))
        return self.doctor(0)['deny-rules']

    def test_a_supported_target_without_rules_says_to_make_them(self):
        status, reason = self.deny_reason(['claude'])
        self.assertEqual(status, 'warn')
        self.assertIn('run ops gen-deny', reason)
        self.assertNotIn('not supported', reason)

    def test_an_unsupported_target_alone_says_both_things(self):
        status, reason = self.deny_reason(['codex'])
        self.assertEqual(status, 'warn')
        self.assertIn('no deny rules were ever written', reason)
        self.assertIn('name a Claude Code deny_targets entry', reason)
        self.assertIn('not supported', reason)

    def test_a_supported_and_an_unsupported_target_say_both_things(self):
        status, reason = self.deny_reason(['claude', 'codex'])
        self.assertEqual(status, 'warn')
        self.assertIn('no deny rules were ever written', reason)
        self.assertIn('run ops gen-deny', reason)
        self.assertNotIn('name a Claude Code', reason)
        self.assertIn('codex (codex)', reason)

    def test_a_target_without_deny_support_is_a_warning(self):
        self.layout.path('config').write_text(
            'version: 1\ndeny_targets:\n  - {runtime: codex, adapter: codex, settings_path: .codex/config.toml}\n')
        status, reason = self.doctor(0)['deny-rules']
        self.assertEqual(status, 'warn')
        self.assertIn('codex', reason)


if __name__ == '__main__':
    unittest.main()
