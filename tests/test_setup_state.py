"""Setup state bundle: the state file, the bootstrap signal and `ops setup`, end to end through bin/ops.

Hubs are synthetic and follow OPS_TEST_LAYOUT=default|legacy; paths come from the layout, never from names.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import sm_support  # noqa: E402
from v2_fixture import HARNESS, child_env, create_hub, run_ops, unit  # noqa: E402
import setup_state  # noqa: E402
from ops_runtime_core import MAX_BOOTSTRAP_BYTES  # noqa: E402

SIGNAL_SKILL = 'session-manager-setup'
INVALID_WARNING = [{'code': 'W_SETUP_STATE_INVALID', 'message': 'setup state is unreadable'}]
TIME = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})\Z')
GOOD_TIME = '2030-01-01T09:00:00+00:00'
NOTE = '프로젝트 alpha, beta 등록 확인'


def record(state='pending', **extra):
    value = {'version': 1, 'state': state, 'updated': GOOD_TIME, 'note': 'synthetic'}
    value.update(extra)
    return (json.dumps(value, ensure_ascii=False) + '\n').encode('utf-8')


class SetupBase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = create_hub(Path(self.temp.name) / 'hub', [unit()])
        self.layout = lf.hub_layout(self.root)
        self.state_file = lf.output_path(self.root, 'setup_state')
        self.state_file.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.temp.cleanup()

    def put(self, raw):
        self.state_file.write_bytes(raw if isinstance(raw, bytes) else raw.encode('utf-8'))

    def call(self, *args, dispatcher=True):
        r = run_ops(self.root, *args, dispatcher=dispatcher)
        self.assertEqual(r.stderr, '')
        self.assertEqual(r.stdout.count('\n'), 1, r.stdout)
        return r.returncode, json.loads(r.stdout)

    def ok(self, *args, dispatcher=True):
        code, value = self.call(*args, dispatcher=dispatcher)
        self.assertEqual(code, 0, value)
        self.assertEqual(value['warnings'], [])
        return value['data']

    def refuse(self, args, error, exit_code, dispatcher=True):
        code, value = self.call(*args, dispatcher=dispatcher)
        self.assertEqual((code, value['error']['code']), (exit_code, error), value)
        self.assertNotIn('data', value)
        return value

    def bootstrap(self):
        code, value = self.call('bootstrap', '--json')
        self.assertEqual(code, 0, value)
        return value

    def tree(self):
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*'))


class StateReadTests(SetupBase):
    def test_absent_gives_no_signal_and_no_warning(self):
        value = self.bootstrap()
        self.assertNotIn('setup', value['data'])
        self.assertEqual(value['warnings'], [])
        data = self.ok('setup')
        self.assertEqual(data['state'], 'absent')
        self.assertNotIn('updated', data)
        self.assertNotIn('note', data)

    def test_pending_and_deferred_carry_the_skill(self):
        for state in ('pending', 'deferred'):
            with self.subTest(state=state):
                self.put(record(state))
                value = self.bootstrap()
                self.assertEqual(value['data']['setup'], {'state': state, 'skill': SIGNAL_SKILL})
                self.assertEqual(value['warnings'], [])
                data = self.ok('setup', '--json')
                self.assertEqual((data['state'], data['updated'], data['note']), (state, GOOD_TIME, 'synthetic'))

    def test_done_gives_no_signal(self):
        self.put(record('done'))
        value = self.bootstrap()
        self.assertNotIn('setup', value['data'])
        self.assertEqual(value['warnings'], [])
        self.assertEqual(self.ok('setup')['state'], 'done')

    def test_optional_keys_may_be_missing(self):
        self.put('{"version":1,"state":"pending"}\n')
        self.assertEqual(self.bootstrap()['data']['setup']['state'], 'pending')
        data = self.ok('setup')
        self.assertEqual(data['state'], 'pending')
        self.assertNotIn('updated', data)

    def test_query_carries_hub_root_and_projects_dir(self):
        for args in (('setup',), ('setup', '--json')):
            data = self.ok(*args)
            self.assertEqual(data['hub_root'], str(self.root))
            self.assertTrue(os.path.isabs(data['hub_root']))
            self.assertEqual(data['projects_dir'], self.layout.rel('projects_dir'))
        self.put(record('pending'))
        data = self.ok('setup')
        self.assertEqual((data['hub_root'], data['projects_dir']), (str(self.root), self.layout.rel('projects_dir')))

    def test_query_is_read_only(self):
        self.put(record('pending'))
        before = (self.tree(), self.state_file.read_bytes(), self.state_file.stat().st_mtime_ns)
        self.ok('setup')
        self.bootstrap()
        self.assertEqual((self.tree(), self.state_file.read_bytes(), self.state_file.stat().st_mtime_ns), before)

    def test_envelope_shape(self):
        code, value = self.call('setup')
        self.assertEqual((code, value['command'], value['schema_version']), (0, 'setup', '2.0'))
        self.assertRegex(value['registry_revision'], r'sha256:[0-9a-f]{64}')


class UnreadableTests(SetupBase):
    BAD = {
        'empty': b'',
        'garbage': b'not json at all',
        'array': b'[]\n',
        'string': b'"pending"\n',
        'bom': b'\xef\xbb\xbf' + record(),
        'not utf8': b'\xff\xfe{"version":1,"state":"pending"}',
        'unknown key': record(extra=1),
        'missing state': b'{"version":1}\n',
        'missing version': b'{"state":"pending"}\n',
        'unknown state': record('later'),
        'state not a string': record(['pending']),
        'version 2': record(version=2),
        'version true': record(version=True),
        'version float': record(version=1.0),
        'duplicate key': b'{"version":1,"state":"done","state":"pending"}\n',
        'nan': b'{"version":1,"state":"pending","note":NaN}\n',
        'time without offset': record(updated='2030-01-01T09:00:00'),
        'time not iso': record(updated='yesterday'),
        'time out of range': record(updated='2030-13-01T09:00:00+00:00'),
        'time not a string': record(updated=5),
        'note with newline': record(note='one\ntwo'),
        'note with control': record(note='a\x07b'),
        'note not a string': record(note=['x']),
        'note too long': record(note='x' * 501),
        'too large': b'{"version":1,"state":"pending","note":"' + b'x' * 20000 + b'"}\n',
        'deeply nested': b'[' * 5000 + b']' * 5000,
    }

    def assert_unreadable_reported(self):
        value = self.bootstrap()
        self.assertNotIn('setup', value['data'])
        self.assertEqual(value['warnings'], INVALID_WARNING)
        data = self.ok('setup')
        self.assertEqual(data['state'], 'invalid')
        self.assertNotIn('updated', data)
        self.assertNotIn('note', data)
        self.assertEqual(data['hub_root'], str(self.root))

    def test_bad_content_warns_on_bootstrap_and_is_invalid_on_query(self):
        for name, raw in self.BAD.items():
            with self.subTest(name):
                self.put(raw)
                self.assert_unreadable_reported()

    def test_complete_replaces_bad_content(self):
        for name in ('garbage', 'unknown key', 'version 2', 'too large'):
            with self.subTest(name):
                self.put(self.BAD[name])
                data = self.ok('setup', '--complete', '--confirmed', NOTE)
                self.assertEqual((data['state'], data['note']), ('done', NOTE))
                self.assertEqual(self.ok('setup')['state'], 'done')
                self.assertNotIn('setup', self.bootstrap()['data'])

    def test_later_replaces_bad_content(self):
        self.put(self.BAD['garbage'])
        data = self.ok('setup', '--later', '--confirmed', 'not now')
        self.assertEqual(data['state'], 'deferred')
        self.assertEqual(self.bootstrap()['data']['setup']['state'], 'deferred')

    def test_symlink_is_not_read_and_not_written_through(self):
        target = self.state_file.parent / 'elsewhere.json'
        target.write_bytes(record('pending'))
        self.state_file.symlink_to(target.name)
        self.assert_unreadable_reported()
        before = target.read_bytes()
        self.refuse(('setup', '--complete', '--confirmed', NOTE), 'E_INTERNAL', 70)
        self.assertTrue(self.state_file.is_symlink())
        self.assertEqual(target.read_bytes(), before)

    def test_symlink_to_outside_the_hub_is_not_read(self):
        outside = Path(self.temp.name) / 'outside.json'
        outside.write_bytes(record('pending'))
        self.state_file.symlink_to(outside)
        self.assert_unreadable_reported()

    def test_hardlink_is_not_read_and_not_written_through(self):
        other = self.state_file.parent / 'other.json'
        other.write_bytes(record('pending'))
        os.link(other, self.state_file)
        self.assert_unreadable_reported()
        self.refuse(('setup', '--complete', '--confirmed', NOTE), 'E_INTERNAL', 70)
        self.assertEqual(other.read_bytes(), record('pending'))
        self.assertEqual(self.state_file.read_bytes(), record('pending'))

    def test_special_file_is_not_read(self):
        os.mkfifo(self.state_file)
        self.assert_unreadable_reported()

    def test_directory_in_place_of_the_file_is_not_read(self):
        self.state_file.mkdir()
        self.assert_unreadable_reported()

    def test_symlinked_ledger_folder_is_not_read(self):
        ledger = self.state_file.parent
        real = ledger.with_name(ledger.name + '-real')
        ledger.rename(real)
        (real / self.state_file.name).write_bytes(record('pending'))
        ledger.symlink_to(real.name)
        self.assert_unreadable_reported()

    def test_in_process_signal_for_unreadable_state(self):
        self.put(self.BAD['garbage'])
        self.assertEqual(setup_state.bootstrap_signal(self.root), (None, INVALID_WARNING))


class WriteTests(SetupBase):
    def assert_file(self, state, note):
        raw = self.state_file.read_bytes()
        self.assertTrue(raw.endswith(b'\n'))
        self.assertEqual(raw.count(b'\n'), 1)
        value = json.loads(raw.decode('utf-8'))
        self.assertEqual(list(value), ['version', 'state', 'updated', 'note'])
        self.assertEqual((value['version'], value['state'], value['note']), (1, state, note))
        self.assertRegex(value['updated'], TIME)
        return value

    def test_complete_from_every_state(self):
        for before in (None, 'pending', 'deferred', 'done'):
            with self.subTest(before=before):
                if before is None:
                    if self.state_file.exists():
                        self.state_file.unlink()
                else:
                    self.put(record(before))
                data = self.ok('setup', '--complete', '--confirmed', NOTE)
                self.assertEqual((data['state'], data['note']), ('done', NOTE))
                self.assertRegex(data['updated'], TIME)
                self.assertEqual(data['hub_root'], str(self.root))
                self.assertEqual(data['projects_dir'], self.layout.rel('projects_dir'))
                value = self.assert_file('done', NOTE)
                self.assertEqual(value['updated'], data['updated'])
                self.assertNotIn('setup', self.bootstrap()['data'])

    def test_later_from_absent_pending_deferred(self):
        for before in (None, 'pending', 'deferred'):
            with self.subTest(before=before):
                if before is None:
                    if self.state_file.exists():
                        self.state_file.unlink()
                else:
                    self.put(record(before))
                data = self.ok('setup', '--later', '--confirmed', 'not today')
                self.assertEqual((data['state'], data['note']), ('deferred', 'not today'))
                self.assertEqual(data['projects_dir'], self.layout.rel('projects_dir'))
                self.assert_file('deferred', 'not today')
                self.assertEqual(self.bootstrap()['data']['setup'], {'state': 'deferred', 'skill': SIGNAL_SKILL})

    def test_later_is_rejected_when_done(self):
        self.put(record('done'))
        before = self.state_file.read_bytes()
        self.refuse(('setup', '--later', '--confirmed', 'not today'), 'E_USAGE', 2)
        self.assertEqual(self.state_file.read_bytes(), before)
        self.assertEqual(self.ok('setup')['state'], 'done')

    def test_full_sequence(self):
        self.put(record('pending'))
        self.assertEqual(self.bootstrap()['data']['setup']['state'], 'pending')
        self.ok('setup', '--later', '--confirmed', 'ask me tomorrow')
        self.assertEqual(self.bootstrap()['data']['setup']['state'], 'deferred')
        self.ok('setup', '--complete', '--confirmed', NOTE)
        self.assertNotIn('setup', self.bootstrap()['data'])
        self.refuse(('setup', '--later', '--confirmed', 'again'), 'E_USAGE', 2)
        self.ok('setup', '--complete', '--confirmed', 'checked again')
        self.assert_file('done', 'checked again')

    def test_note_is_the_confirmed_value(self):
        data = self.ok('setup', '--complete', '--confirmed', '  ' + NOTE + '  ')
        self.assertEqual(data['note'], NOTE)
        self.assertEqual(self.ok('setup')['note'], NOTE)
        self.assertIn(NOTE.encode('utf-8'), self.state_file.read_bytes())

    def test_confirmed_bounds_and_shape(self):
        self.put(record('pending'))
        before = self.state_file.read_bytes()
        self.ok('setup', '--complete', '--confirmed', 'x' * 200)
        self.put(before)
        for value in ('x' * 201, 'two\nlines', 'bell\x07'):
            with self.subTest(value=value[:12]):
                self.refuse(('setup', '--complete', '--confirmed', value), 'E_USAGE', 2)
                self.refuse(('setup', '--later', '--confirmed', value), 'E_USAGE', 2)
                self.assertEqual(self.state_file.read_bytes(), before)

    def test_usage_errors_leave_the_file_alone(self):
        self.put(record('pending'))
        before = self.state_file.read_bytes()
        for args in (('setup', '--complete'), ('setup', '--later'), ('setup', '--complete', '--confirmed', '  '),
                     ('setup', '--complete', '--later', '--confirmed', 'x'), ('setup', '--confirmed', 'x'),
                     ('setup', '--bogus')):
            with self.subTest(args=args):
                self.refuse(args, 'E_USAGE', 2)
                self.assertEqual(self.state_file.read_bytes(), before)

    def test_write_keeps_the_hub_otherwise_unchanged(self):
        self.put(record('pending'))
        before = self.tree()
        self.ok('setup', '--complete', '--confirmed', NOTE)
        self.assertEqual(self.tree(), before)


class MissingFolderTests(SetupBase):
    def test_missing_ledger_folder(self):
        shutil.rmtree(self.state_file.parent)
        value = self.bootstrap()
        self.assertNotIn('setup', value['data'])
        self.assertEqual(value['warnings'], [])
        self.assertEqual(setup_state.bootstrap_signal(self.root), (None, []))
        self.assertEqual(self.ok('setup')['state'], 'absent')
        for args in (('setup', '--complete', '--confirmed', NOTE), ('setup', '--later', '--confirmed', 'x')):
            self.refuse(args, 'E_INTERNAL', 70)
        self.assertFalse(self.state_file.parent.exists())

    def state_dir_removable(self):
        state = self.layout.rel('state_dir')
        inside = [k for k in ('registry', 'config', 'hub_handoff_dir', 'projects_dir') if self.layout.rel(k).startswith(state + '/')]
        if inside:
            self.skipTest('this layout keeps the registry inside the state folder')
        return self.layout.path('state_dir')

    def test_missing_state_folder(self):
        # The executor lives in the state folder, so the module runs directly without the dispatcher.
        shutil.rmtree(self.state_dir_removable())
        value = self.call('bootstrap', '--json', dispatcher=False)[1]
        self.assertNotIn('setup', value['data'])
        self.assertEqual(value['warnings'], [])
        self.assertEqual(setup_state.bootstrap_signal(self.root), (None, []))
        self.assertEqual(self.ok('setup', dispatcher=False)['state'], 'absent')
        for args in (('setup', '--complete', '--confirmed', NOTE), ('setup', '--later', '--confirmed', 'x')):
            self.refuse(args, 'E_INTERNAL', 70, dispatcher=False)
        self.assertFalse(self.layout.path('state_dir').exists())

    def test_symlinked_state_folder_is_never_followed(self):
        state = self.state_dir_removable()
        real = state.with_name(state.name + '-real')
        state.rename(real)
        (real / self.layout.rel('ledger_dir').split('/', 1)[1] / self.state_file.name).write_bytes(record('pending'))
        state.symlink_to(real.name)
        value = self.call('bootstrap', '--json', dispatcher=False)[1]
        self.assertNotIn('setup', value['data'])
        self.assertEqual(value['warnings'], INVALID_WARNING)
        self.assertEqual(self.ok('setup', dispatcher=False)['state'], 'invalid')


class BootstrapSizeTests(SetupBase):
    def bootstrap_size(self, name_length, code=0):
        """JSON bytes of a bootstrap response for one unit whose name has name_length characters."""
        create_hub(self.root, [unit(name='a' * name_length)])
        r = run_ops(self.root, 'bootstrap', '--json')
        self.assertEqual(r.returncode, code, r.stdout[:200] + r.stderr)
        return len(r.stdout.rstrip('\n').encode('utf-8')), r.stdout

    def test_signal_and_warning_are_small(self):
        base, _ = self.bootstrap_size(1000)
        for raw in (record('pending'), record('deferred'), b'garbage'):
            self.put(raw)
            size, _ = self.bootstrap_size(1000)
            self.assertTrue(0 < size - base <= 256, (raw, size - base))

    def test_response_just_under_the_cap_still_fits_with_the_signal(self):
        base, _ = self.bootstrap_size(1000)
        margin = 512
        length = 1000 + MAX_BOOTSTRAP_BYTES - margin - base
        for raw in (None, record('pending'), record('deferred'), b'garbage'):
            with self.subTest(state=raw if raw is None else raw[:30]):
                if raw is None:
                    if self.state_file.exists():
                        self.state_file.unlink()
                else:
                    self.put(raw)
                size, _ = self.bootstrap_size(length)
                self.assertLessEqual(size, MAX_BOOTSTRAP_BYTES)
                self.assertGreaterEqual(size, MAX_BOOTSTRAP_BYTES - margin)

    def test_signal_does_not_count_toward_the_cap(self):
        # The cap applies to the response without the setup signal and its warning, so the marker never
        # makes bootstrap fail (the signal contract); a registry over the cap still fails on its own.
        base, _ = self.bootstrap_size(1000)
        length = 1000 + MAX_BOOTSTRAP_BYTES - base - 8
        size, _ = self.bootstrap_size(length)
        self.assertLessEqual(size, MAX_BOOTSTRAP_BYTES)
        for raw, state, warnings in ((record('pending'), 'pending', []), (record('deferred'), 'deferred', []),
                                     (b'garbage', None, INVALID_WARNING)):
            with self.subTest(state=state):
                self.put(raw)
                code, value = self.call('bootstrap', '--json')
                self.assertEqual(code, 0, str(value)[:200])
                self.assertEqual(value['data'].get('setup', {}).get('state'), state)
                self.assertEqual(value['warnings'], warnings)
                self.assertGreater(len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')),
                                   MAX_BOOTSTRAP_BYTES - 8)
        create_hub(self.root, [unit(name='a' * (length + 16))])
        self.refuse(('bootstrap', '--json'), 'E_BOUNDS_EXCEEDED', 5)
        self.state_file.unlink()
        self.refuse(('bootstrap', '--json'), 'E_BOUNDS_EXCEEDED', 5)


class ConfirmedParityTests(SetupBase):
    """bin/ops and the Python parser judge a blank --confirmed by the same rule (ASCII whitespace only)."""

    VALUES = (' ', '\t', ' \t ', '\xa0', '　', ' ', '\xa0\xa0', ' \xa0 ')
    ARGS = (('setup', '--complete', '--confirmed'), ('setup', '--later', '--confirmed'),
            ('add-unit', '--json', '--confirmed'), ('verify', '--project', 'alpha', '--confirmed'))

    @staticmethod
    def run_entry(root, args, dispatcher, env=None):
        # stdin is closed: add-unit reads its unit from stdin once the parser lets it through.
        argv = (['bash', str(HARNESS / 'bin' / 'ops')] if dispatcher
                else [sys.executable, '-B', str(HARNESS / 'lib' / 'ops_runtime_cli.py')])
        return subprocess.run(argv + list(args), env=child_env(root, env), stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=60, check=False)

    def outcome(self, args, dispatcher, env=None):
        r = self.run_entry(self.root, args, dispatcher, env)
        value = json.loads(r.stdout)
        return r.returncode, (value.get('error') or {}).get('code')

    def test_same_error_kind_from_both_entries(self):
        self.put(record('pending'))
        for args in self.ARGS:
            for blank in self.VALUES:
                with self.subTest(args=args[0:2], value=blank):
                    full = args + (blank,)
                    expected = self.outcome(full, False)
                    if blank.strip(' \t\n\v\f\r') == '':
                        self.assertEqual(expected, (2, 'E_USAGE'))
                    for locale in ('C', 'en_US.UTF-8'):
                        self.assertEqual(self.outcome(full, True, {'LC_ALL': locale}), expected, locale)

    def test_same_error_kind_without_a_hub(self):
        missing = Path(self.temp.name) / 'no-hub'
        missing.mkdir()
        for blank, expected in ((' ', (2, 'E_USAGE')), ('\xa0', (4, 'E_REGISTRY_INVALID'))):
            for dispatcher in (False, True):
                with self.subTest(value=blank, dispatcher=dispatcher):
                    r = self.run_entry(missing, ('setup', '--complete', '--confirmed', blank), dispatcher,
                                       {'LC_ALL': 'en_US.UTF-8'})
                    value = json.loads(r.stdout)
                    self.assertEqual((r.returncode, value['error']['code']), expected)


class SharedConfirmedRuleTests(SetupBase):
    """A5: setup and add-unit refuse the same --confirmed values, before anything is written."""

    BAD = (b'x' * 201, b'two\nlines', b'bell\x07', b'ok\xff')

    def run_bytes(self, args, stdin=b''):
        argv = [b'bash', str(HARNESS / 'bin' / 'ops').encode()] + list(args)
        r = subprocess.run(argv, env=child_env(self.root), input=stdin, capture_output=True, timeout=60, check=False)
        return r.returncode, json.loads(r.stdout)

    def test_both_commands_refuse_the_same_values(self):
        self.put(record('pending'))
        beta = json.dumps({'name': 'beta', 'primary_path': self.layout.rel('projects_dir') + '/beta', 'purpose': '합성',
                           'kind': 'project', 'lifecycle': 'active', 'sensitivity': 'low',
                           'handoff_docs': ['CONTEXT.md']}).encode('utf-8')
        before = self.tree()
        state = self.state_file.read_bytes()
        registry = lf.registry_path(self.root).read_bytes()
        for value in self.BAD:
            for args, stdin in (((b'setup', b'--json', b'--complete', b'--confirmed', value), b''),
                                ((b'setup', b'--json', b'--later', b'--confirmed', value), b''),
                                ((b'add-unit', b'--json', b'--scaffold', b'--confirmed', value), beta)):
                with self.subTest(command=args[0:2], value=value[:12]):
                    code, result = self.run_bytes(args, stdin)
                    self.assertEqual((code, result['error']['code']), (2, 'E_USAGE'), result)
                    self.assertEqual(self.tree(), before)
                    self.assertEqual(self.state_file.read_bytes(), state)
                    self.assertEqual(lf.registry_path(self.root).read_bytes(), registry)
        self.assertEqual(setup_state.check_confirmed.__module__, 'setup_state')
        with self.assertRaises(Exception) as caught:
            setup_state.check_confirmed('ok\udcff')
        self.assertEqual(type(caught.exception).__name__, 'UsageError')


class ConsumerTests(unittest.TestCase):
    """The sm-* tools read bootstrap through lib/harness_bridge.py and must not notice the setup signal."""

    STATES = {'absent': None, 'pending': record('pending'), 'deferred': record('deferred'), 'done': record('done'),
              'unreadable': b'garbage'}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = sm_support.hub(Path(self.temp.name) / 'hub')
        self.state_file = lf.output_path(self.root, 'setup_state')
        self.state_file.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.temp.cleanup()

    def test_session_manager_tools_work_with_every_state(self):
        outputs = {}
        for name, raw in self.STATES.items():
            if raw is None:
                if self.state_file.exists():
                    self.state_file.unlink()
            else:
                self.state_file.write_bytes(raw)
            for tool, args in (('sm-ctx4', ('alpha',)), ('sm-decisions', ('alpha',)), ('sm-brief', ('alpha',)),
                               ('sm-hub-signals', ())):
                with self.subTest(state=name, tool=tool):
                    r = sm_support.run(self.root, tool, *args)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertNotIn('setup', r.stderr.lower())
                    outputs.setdefault(tool, set()).add(r.stdout)
        # Same bytes for every state: the setup signal never reaches a consumer's output.
        for tool, values in outputs.items():
            self.assertEqual(len(values), 1, tool)

    def test_ops_client_accepts_the_signal_response(self):
        import harness_bridge
        for name, raw in self.STATES.items():
            if raw is not None:
                self.state_file.write_bytes(raw)
            with self.subTest(state=name):
                old = os.environ.get('OPS_HUB_ROOT')
                os.environ['OPS_HUB_ROOT'] = str(self.root)
                try:
                    client = harness_bridge.OpsClient(self.root)
                    data = client.call('bootstrap')
                finally:
                    if old is None:
                        os.environ.pop('OPS_HUB_ROOT', None)
                    else:
                        os.environ['OPS_HUB_ROOT'] = old
                self.assertEqual([u['name'] for u in data['units']], ['alpha'])
                self.assertEqual('setup' in data, name in ('pending', 'deferred'))
                self.assertEqual(client.warnings, INVALID_WARNING if name == 'unreadable' else [])


if __name__ == '__main__':
    unittest.main()
