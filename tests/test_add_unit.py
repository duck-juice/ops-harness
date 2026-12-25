"""ops add-unit: text splice, closed validation, locked atomic write, scaffold safety. Synthetic hubs only."""
import datetime
import errno
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import layout_fixture as lf  # noqa: E402
import lock_support  # noqa: E402
from v2_fixture import HARNESS, child_env, run_ops  # noqa: E402
import harness_layout  # noqa: E402
import registry_add  # noqa: E402
from ops_runtime_core import (BoundsExceeded, MAX_BOOTSTRAP_BYTES, PolicyBlocked, PolicyGuard, RegistryInvalid,  # noqa: E402
    RoutingProjection, RuntimeFailure, UsageError, load_hub_registry)
from registry_schema import closed_yaml  # noqa: E402

TODAY = '2030-01-02'
META = (
    'meta:\n'
    '  version: 1\n'
    '  # 종류 목록\n'
    '  kinds: [project, reference]\n'
    '  lifecycles: [inbox, active, maintenance, reference, archived, hazardous]\n'
    '  sensitivity_levels: [low, med, high]\n'
    '  default_deny: []\n'
)
COMMENTED = (
    '# 등록부 머리 주석\n'
    + META +
    '\n'
    'units:\n'
    '  # 첫 unit\n'
    '  - name: alpha\n'
    '    primary_path: alpha\n'
    '    purpose: 합성 예시   # 끝 주석\n'
    '    kind: project\n'
    '    lifecycle: active\n'
    '    sensitivity: low\n'
    '    handoff_docs:\n'
    '      - CONTEXT.md\n'
    '\n'
    '  # 목록 끝 주석\n'
    '\n'
    '# 파일 끝 주석\n'
)


def new_unit(name='beta', primary_path=None, **overrides):
    value = dict(name=name, primary_path=primary_path or name, purpose='합성 등록 시험', kind='project',
                 lifecycle='active', sensitivity='low',
                 handoff_docs=['CONTEXT.md', 'SESSION_LOG.md', 'CONTEXT.archive.md', 'SESSION_LOG.archive.md'])
    value.update(overrides)
    return value


def as_stdin(value):
    return value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode('utf-8')


class AddUnitBase(unittest.TestCase):
    registry_text = COMMENTED

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'hub'
        self.layout = lf.prepare_hub(self.root, registry_text=self.registry_text)
        self.registry_path = self.layout.path('registry')
        self.lock_path = lf.output_path(self.root, 'registry_lock')
        self.backup_path = lf.output_path(self.root, 'registry_backup')
        self.changes_path = lf.output_path(self.root, 'registry_changes')

    def tearDown(self):
        self.temp.cleanup()

    def add(self, value, **options):
        options.setdefault('confirmed', 'beta 등록 확인')
        options.setdefault('_today', TODAY)
        options['_stdin'] = as_stdin(value)
        return registry_add.run(self.root, load_hub_registry(self.root), None, options)

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): (p.read_bytes() if p.is_file() and not p.is_symlink() else None)
                for p in self.root.rglob('*')}

    def leftovers(self):
        """Temporary files of an atomic replace left anywhere in the hub."""
        names = [self.registry_path.name, self.backup_path.name]
        return [p for p in self.root.rglob('.*') if any(p.name.startswith('.' + n + '.') for n in names)]

    def assert_untouched(self, before):
        after = self.snapshot()
        lock = self.lock_path.relative_to(self.root).as_posix()
        if lock not in before and lock in after:
            # A run that reached the lock leaves its empty lock file behind, nothing else.
            self.assertEqual(after.pop(lock), b'')
        self.assertEqual(after, before)
        self.assertEqual(self.leftovers(), [])
        self.assert_lock_released()

    def assert_lock_released(self):
        """No lock is left held: the lock file, when present, is a plain file another process can lock now."""
        if os.path.lexists(self.lock_path):
            self.assertTrue(stat.S_ISREG(os.lstat(self.lock_path).st_mode))
            self.assertTrue(lock_support.is_free(self.lock_path))


class SpliceTests(AddUnitBase):
    def test_comments_and_entries_keep_their_bytes(self):
        before = self.registry_path.read_bytes()
        data, warnings, code = self.add(new_unit())
        after = self.registry_path.read_bytes()
        entry = data['entry'].encode('utf-8')
        self.assertEqual(code, 0)
        self.assertTrue(data['written'])
        self.assertEqual(after.count(entry), 1)
        index = after.index(entry)
        self.assertEqual(after[:index] + after[index + len(entry):], before)
        # The entry follows the last content line of the list, ahead of the trailing comments.
        self.assertTrue(after[:index].endswith(b'      - CONTEXT.md\n'))
        self.assertTrue(after[index + len(entry):].startswith(b'\n  # '))
        registry = load_hub_registry(self.root)
        self.assertEqual([u.name for u in registry.units], ['alpha', 'beta'])
        self.assertEqual(data['registry_revision_after'], registry.revision)
        self.assertEqual(data['unit'], new_unit())

    def test_two_additions_in_a_row(self):
        self.add(new_unit())
        first = self.registry_path.read_bytes()
        data, _, _ = self.add(new_unit('gamma'))
        after = self.registry_path.read_bytes()
        entry = data['entry'].encode('utf-8')
        index = after.index(entry)
        self.assertEqual(after[:index] + after[index + len(entry):], first)
        self.assertEqual([u.name for u in load_hub_registry(self.root).units], ['alpha', 'beta', 'gamma'])
        self.assertEqual(len(self.changes_path.read_text().splitlines()), 2)

    def test_registry_shapes(self):
        unit_lines = '- name: alpha\n{k}primary_path: alpha\n{k}purpose: p\n{k}kind: project\n{k}lifecycle: active\n{k}sensitivity: low'
        shapes = {
            'empty-flow': META + 'units: []  # 아직 없음\n',
            'empty-flow-no-eol': META + 'units: []',
            'units-first': 'units:\n  ' + unit_lines.format(k='    ') + '\n# 사이 주석\n' + META,
            'no-eol': META + 'units:\n  ' + unit_lines.format(k='    '),
            'four-spaces': META.replace('\n  ', '\n    ') + 'units:\n    ' + unit_lines.replace('- ', '-   ').format(k='        ') + '\n',
            'indentless': META + 'units:\n' + unit_lines.format(k='  ') + '\n',
            'flow-items': META + 'units:\n  - {name: alpha, primary_path: alpha, purpose: p, kind: project, lifecycle: active, sensitivity: low}\n',
            'block-scalar': META + 'units:\n  ' + unit_lines.format(k='    ').replace('purpose: p', 'purpose: |-\n      긴 설명\n      둘째 줄') + '\n\n',
        }
        for label, text in shapes.items():
            with self.subTest(shape=label):
                lf.write_registry_text(self.root, text)
                old = closed_yaml(text.encode('utf-8'))
                data, _, _ = self.add(new_unit())
                after = self.registry_path.read_text(encoding='utf-8')
                parsed = closed_yaml(after.encode('utf-8'))
                self.assertEqual(parsed['meta'], old['meta'])
                self.assertEqual(parsed['units'], old['units'] + [new_unit()])
                self.assertIn(data['entry'], after)
                # Lines outside the entry and the emptied flow list survive as they were.
                kept = after.replace(data['entry'], '', 1)
                if label.startswith('empty-flow'):
                    self.assertEqual(kept.replace('units:', 'units: []', 1).rstrip('\n'), text.rstrip('\n'))
                    if label == 'empty-flow':
                        self.assertIn('units:  # 아직 없음\n', after)
                else:
                    self.assertEqual(kept.rstrip('\n'), text.rstrip('\n'))
                self.assertEqual([u.name for u in load_hub_registry(self.root).units][-1], 'beta')

    def test_meta_updated_takes_today_and_keeps_quotes(self):
        for quote in ("'", '"'):
            with self.subTest(quote=quote):
                lf.write_registry_text(self.root, COMMENTED.replace('  default_deny: []\n', '  default_deny: []\n  updated: %s2030-01-01%s\n' % (quote, quote)))
                self.add(new_unit())
                text = self.registry_path.read_text(encoding='utf-8')
                self.assertIn('  updated: %s%s%s\n' % (quote, TODAY, quote), text)
                self.assertEqual(load_hub_registry(self.root).source['meta']['updated'], TODAY)

    def test_unhandled_shapes_are_refused(self):
        shapes = (
            META + 'units: [{name: alpha, primary_path: alpha, purpose: p, kind: project, lifecycle: active, sensitivity: low}]\n',
            META + 'units:\n  []\n',
            META.replace('\n', '\r\n') + 'units: []\r\n',
        )
        for text in shapes:
            with self.subTest(text=text[-40:]):
                lf.write_registry_text(self.root, text)
                before = self.snapshot()
                with self.assertRaises(RegistryInvalid) as caught:
                    self.add(new_unit())
                self.assert_untouched(before)
                # CD3: a text-shape refusal says so, apart from value errors.
                self.assertTrue(str(caught.exception).startswith(registry_add.SHAPE_PREFIX), str(caught.exception))

    def test_shape_messages_are_apart_from_value_messages(self):
        self.assertEqual(registry_add.SHAPE_PREFIX, 'registry text shape is not editable: ')
        shapes = {
            'cr': META.replace('\n', '\r\n') + 'units: []\r\n',
            'flow-list': META + 'units: [{name: alpha, primary_path: alpha, purpose: p, kind: project, lifecycle: active, sensitivity: low}]\n',
            'empty-list-below': META + 'units:\n  []\n',
        }
        for label, text in shapes.items():
            with self.subTest(shape=label):
                lf.write_registry_text(self.root, text)
                with self.assertRaises(RegistryInvalid) as caught:
                    self.add(new_unit(), dry_run=True)
                self.assertTrue(str(caught.exception).startswith(registry_add.SHAPE_PREFIX), str(caught.exception))
        lf.write_registry_text(self.root, COMMENTED)
        for value in (new_unit('alpha'), new_unit(kind='spaceship')):
            with self.subTest(value=value['name'] + '/' + value['kind']):
                with self.assertRaises(RegistryInvalid) as caught:
                    self.add(value, dry_run=True)
                self.assertFalse(str(caught.exception).startswith(registry_add.SHAPE_PREFIX), str(caught.exception))

    def test_special_characters_round_trip(self):
        values = ['따옴표 "두" \'홑\' 역슬래시 \\ 콜론: 해시 # 끝', 'yes', 'null', '2030-01-01', '- 대시', '& * ! | > % @ `',
                  '{x: 1}', '[a]', '탭\t제어\x01\x7f', chr(0xA0) + '앞 공백', chr(0xFEFF) + '표식', '이모지 ' + chr(0x1F600),
                  'e' + chr(0x301), chr(0xFFFE) + '비문자', '  둘레 공백  ']
        for index, purpose in enumerate(values):
            with self.subTest(purpose=purpose):
                self.add(new_unit('u%d' % index, purpose=purpose))
                registry = load_hub_registry(self.root)
                self.assertEqual(registry.unit('u%d' % index).purpose, purpose)
                self.assertTrue(all(chr(c) not in self.registry_path.read_text(encoding='utf-8') for c in (0x01, 0x7F, 0xFEFF, 0xFFFE)))

    def test_values_beyond_strings_use_schema_shapes(self):
        value = new_unit(handoff_docs=[], do_not_read=['beta/secret/**'], keywords=['합성', 'k:v'], git={'repo': True},
                         state_path='beta/state', needs_review=False, owner='example-user', audience=['team'],
                         aliases=['b'], judgment_ref='HUB-D-0001', restrictions=['읽기만'], instructions='owner')
        data, _, _ = self.add(value)
        self.assertEqual(load_hub_registry(self.root).source['units'][-1], value)
        self.assertIn('git: {"repo": true}', data['entry'])
        self.assertIn('needs_review: false', data['entry'])


class RejectionTests(AddUnitBase):
    def check(self, value, error, **options):
        before = self.snapshot()
        with self.assertRaises(error) as caught:
            self.add(value, **options)
        self.assert_untouched(before)
        return caught.exception

    def test_input_errors(self):
        broken = {
            'empty': b'',
            'blank': b' \n\t',
            'not-json': b'{name: beta}',
            'trailing': as_stdin(new_unit()) + b'x',
            'array': b'[]',
            'string': b'"beta"',
            'duplicate-key': b'{"name":"beta","name":"gamma"}',
            'nan': as_stdin(new_unit())[:-1] + b',"owner":NaN}',
            'not-utf8': b'{"name":"\xff"}',
            'lone-surrogate': as_stdin(new_unit())[:-1] + b',"owner":"\\ud800"}',
        }
        for label, raw in broken.items():
            with self.subTest(input=label):
                self.check(raw, UsageError)
        missing = new_unit()
        del missing['kind']
        for label, value in (('missing', missing), ('unknown', new_unit(colour='red')), ('newline', new_unit(purpose='한 줄\n둘째 줄')),
                             ('carriage', new_unit(purpose='a\rb')), ('line-separator', new_unit(purpose='a' + chr(0x2028) + 'b'))):
            with self.subTest(input=label):
                self.check(value, UsageError)

    def test_input_size_limit(self):
        padding = registry_add.MAX_INPUT_BYTES - len(as_stdin(new_unit(owner='')))
        self.check(as_stdin(new_unit(owner='x' * (padding + 1))), BoundsExceeded)
        exact = as_stdin(new_unit(owner='x' * padding))
        self.assertEqual(len(exact), registry_add.MAX_INPUT_BYTES)
        self.assertTrue(self.add(exact)[0]['written'])

    def test_schema_errors(self):
        cases = {
            'duplicate-name': new_unit('ALPHA'),
            'duplicate-path': new_unit(primary_path='Alpha'),
            'kind-not-in-meta': new_unit(kind='mcp-server'),
            'kind-unknown': new_unit(kind='spaceship'),
            'empty-name': new_unit(name=''),
            'bad-path': new_unit(primary_path='../beta'),
            'null-value': new_unit(state_path=None),
            'number-value': new_unit(owner=7),
            'wrong-type': new_unit(needs_review='yes'),
            'git-shape': new_unit(git={'repo': 'yes'}),
            'external-agents': new_unit(instructions='external', handoff_docs=['AGENTS.md']),
        }
        for label, value in cases.items():
            with self.subTest(case=label):
                self.check(value, RegistryInvalid)

    def test_reserved_paths(self):
        for path in lf.reserved_samples(self.layout):
            with self.subTest(path=path):
                self.check(new_unit(primary_path=path), RegistryInvalid)

    def test_bounds(self):
        self.check(new_unit(purpose='x' * 513), BoundsExceeded)
        self.check(new_unit(handoff_docs=['d%d.md' % i for i in range(33)]), BoundsExceeded)

    def test_confirmation_is_required_to_write(self):
        self.check(new_unit(), UsageError, confirmed='  ')


class WriteTests(AddUnitBase):
    def test_dry_run_writes_nothing(self):
        before = self.snapshot()
        data, warnings, code = self.add(new_unit(), dry_run=True, confirmed=None)
        self.assertEqual(code, 0)
        self.assertFalse(data['written'])
        self.assertIsNone(data['registry_revision_after'])
        self.assertIsNone(data['backup'])
        self.assertEqual(data['unit'], new_unit())
        self.assertEqual(warnings, [{'code': 'W_MISSING_ROOT', 'message': 'unit root is missing'}])
        self.assert_untouched(before)
        before = self.snapshot()
        self.add(new_unit(), dry_run=True, scaffold=True)
        self.assert_untouched(before)

    def test_backup_and_one_change_line(self):
        original = self.registry_path.read_bytes()
        data, _, _ = self.add(new_unit(), confirmed='beta: 합성 시험 등록')
        self.assertEqual(data['backup'], self.layout.output_rel('registry_backup'))
        self.assertEqual(self.backup_path.read_bytes(), original)
        lines = self.changes_path.read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(set(row), {'ts', 'action', 'name', 'primary_path', 'confirmed', 'before_sha256', 'after_sha256'})
        self.assertEqual((row['action'], row['name'], row['primary_path'], row['confirmed']), ('add-unit', 'beta', 'beta', 'beta: 합성 시험 등록'))
        self.assertEqual(row['before_sha256'], hashlib.sha256(original).hexdigest())
        self.assertEqual('sha256:' + row['after_sha256'], data['registry_revision_after'])
        self.assertIsNotNone(datetime.datetime.fromisoformat(row['ts']).tzinfo)
        # The lock file stays (empty, owner only) and is no longer held.
        self.assertEqual(self.lock_path.read_bytes(), b'')
        self.assertEqual(stat.S_IMODE(self.lock_path.stat().st_mode), 0o600)
        self.assert_lock_released()
        self.assertEqual(self.leftovers(), [])

    def test_mode_is_kept(self):
        os.chmod(self.registry_path, 0o640)
        self.add(new_unit())
        self.assertEqual(stat.S_IMODE(self.registry_path.stat().st_mode), 0o640)

    def test_registry_changed_before_lock(self):
        changed = COMMENTED + '# 다른 작성자\n'
        before_hook = lambda: lf.write_registry_text(self.root, changed)  # noqa: E731
        with self.assertRaises(RuntimeFailure):
            self.add(new_unit(), _before_lock=before_hook)
        self.assertEqual(self.registry_path.read_text(encoding='utf-8'), changed)
        self.assertFalse(self.backup_path.exists())
        self.assertFalse(self.changes_path.exists())
        self.assert_lock_released()
        self.assertEqual(self.leftovers(), [])

    def test_registry_changed_during_write(self):
        changed = COMMENTED + '# 다른 작성자\n'
        for label, hook in (('rewritten', lambda: lf.write_registry_text(self.root, changed)),
                            ('replaced', lambda: (self.registry_path.with_name('other').write_text(changed),
                                                  os.replace(self.registry_path.with_name('other'), self.registry_path)))):
            with self.subTest(change=label):
                lf.write_registry_text(self.root, COMMENTED)
                with self.assertRaises(RuntimeFailure):
                    self.add(new_unit(), _before_replace=hook)
                self.assertEqual(self.registry_path.read_text(encoding='utf-8'), changed)
                self.assertFalse(self.changes_path.exists())
                self.assert_lock_released()
                self.assertEqual(self.leftovers(), [])

    def test_left_lock_file_does_not_block(self):
        # A lock file left by an earlier run (here with the old format's pid line) is reused as it is.
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path.write_text('{"pid":1}\n')
        data, _, _ = self.add(new_unit())
        self.assertTrue(data['written'])
        self.assertEqual(self.lock_path.read_text(), '{"pid":1}\n')
        self.assert_lock_released()

    def test_failed_reread_restores_previous_registry(self):
        original = self.registry_path.read_bytes()
        with patch('registry_add.load_hub_registry', side_effect=RegistryInvalid('synthetic reread failure')):
            with self.assertRaises(RuntimeFailure) as caught:
                self.add(new_unit())
        self.assertIn('restored', str(caught.exception))
        self.assertEqual(self.registry_path.read_bytes(), original)
        self.assertFalse(self.changes_path.exists())
        self.assert_lock_released()
        self.assertEqual(self.leftovers(), [])

    def test_failed_change_log_restores_previous_registry(self):
        original = self.registry_path.read_bytes()
        self.changes_path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(self.root / 'elsewhere.log', self.changes_path)
        with self.assertRaises(RuntimeFailure):
            self.add(new_unit())
        self.assertEqual(self.registry_path.read_bytes(), original)
        self.assertFalse((self.root / 'elsewhere.log').exists())

    def test_missing_root_warning(self):
        _, warnings, _ = self.add(new_unit())
        self.assertEqual(warnings, [{'code': 'W_MISSING_ROOT', 'message': 'unit root is missing'}])
        (self.root / 'gamma').mkdir()
        _, warnings, _ = self.add(new_unit('gamma'))
        self.assertEqual(warnings, [])
        self.assertFalse((self.root / 'beta').exists())


class ScaffoldTests(AddUnitBase):
    def templates(self):
        return HARNESS / 'templates' / 'project-handoff'

    def test_creates_folder_and_declared_templates(self):
        value = new_unit(primary_path='nest/beta', handoff_docs=['CONTEXT.md', 'SESSION_LOG.md', 'NOTES.md'])
        data, warnings, _ = self.add(value, scaffold=True)
        self.assertEqual(warnings, [])
        self.assertEqual(data['scaffold'], {'created': ['nest/beta', 'nest/beta/CONTEXT.md', 'nest/beta/SESSION_LOG.md'],
                                            'skipped': ['nest/beta/NOTES.md']})
        for name in ('CONTEXT.md', 'SESSION_LOG.md'):
            self.assertEqual((self.root / 'nest/beta' / name).read_bytes(), (self.templates() / name).read_bytes())
        self.assertFalse((self.root / 'nest/beta/NOTES.md').exists())
        self.assertFalse((self.root / 'nest/beta/DECISIONS.md').exists())

    def test_documents_take_the_configured_section_labels(self):
        # A hub that renames handoff.labels gets template documents its writers can find sections in.
        import harness_config
        config = harness_config.validate_config({'handoff': {'labels': {'goal': '지금 목표', 'updated': '고친 때:'}}})
        options = {'confirmed': 'beta 등록 확인', '_today': TODAY, '_stdin': as_stdin(new_unit()), 'scaffold': True}
        data, _, _ = registry_add.run(self.root, load_hub_registry(self.root), config, options)
        self.assertEqual(data['scaffold']['created'], ['beta', 'beta/CONTEXT.md', 'beta/SESSION_LOG.md'])
        text = (self.root / 'beta/CONTEXT.md').read_text(encoding='utf-8')
        template = (self.templates() / 'CONTEXT.md').read_text(encoding='utf-8')
        self.assertIn('\n## 지금 목표\n', text)
        self.assertNotIn('## 현재 목표', text)
        self.assertTrue(text.splitlines()[1].startswith('> 고친 때: '), text.splitlines()[1])
        self.assertIn('\n## 다음 할 일\n', text)          # a label left alone keeps the default
        self.assertEqual(text.replace('## 지금 목표', '## 현재 목표').replace('> 고친 때:', '> 마지막 업데이트:'), template)
        self.assertEqual((self.root / 'beta/SESSION_LOG.md').read_bytes(), (self.templates() / 'SESSION_LOG.md').read_bytes())

    def test_existing_files_are_skipped_not_overwritten(self):
        (self.root / 'beta').mkdir()
        (self.root / 'beta/CONTEXT.md').write_text('내 문서\n', encoding='utf-8')
        data, _, _ = self.add(new_unit(), scaffold=True)
        self.assertEqual(data['scaffold'], {'created': ['beta/SESSION_LOG.md'], 'skipped': ['beta', 'beta/CONTEXT.md']})
        self.assertEqual((self.root / 'beta/CONTEXT.md').read_text(encoding='utf-8'), '내 문서\n')

    def test_high_unit_gets_folder_only(self):
        data, _, _ = self.add(new_unit(sensitivity='high'), scaffold=True)
        self.assertEqual(data['scaffold'], {'created': ['beta'], 'skipped': ['beta/CONTEXT.md', 'beta/SESSION_LOG.md']})
        self.assertEqual(list((self.root / 'beta').iterdir()), [])
        (self.root / 'alpha').mkdir()
        data, _, _ = self.add(new_unit('gamma', primary_path='alpha/gamma'), scaffold=False)
        self.assertTrue(data['written'])

    def test_symlinks_out_of_bounds_are_refused(self):
        outside = Path(self.temp.name) / 'outside'
        outside.mkdir()
        (self.root / 'alpha').mkdir()
        reserved = self.layout.rel('state_dir')
        targets = {'outside': outside, 'reserved': self.root / reserved, 'other-unit': self.root / 'alpha',
                   'hub-docs': self.layout.path('hub_handoff_dir')}
        for label, target in targets.items():
            for depth in ('parent', 'self'):
                with self.subTest(target=label, link=depth):
                    link = self.root / ('link-' + label + '-' + depth)
                    os.symlink(target, link)
                    primary = link.name + '/beta' if depth == 'parent' else link.name
                    before = self.snapshot()
                    outside_before = sorted(p.name for p in outside.iterdir())
                    with self.assertRaises(PolicyBlocked):
                        self.add(new_unit(primary_path=primary), scaffold=True)
                    self.assert_untouched(before)
                    self.assertEqual(sorted(p.name for p in outside.iterdir()), outside_before)

    def test_doc_symlink_is_refused_before_anything_is_made(self):
        outside = Path(self.temp.name) / 'outside.md'
        (self.root / 'beta').mkdir()
        os.symlink(outside, self.root / 'beta/CONTEXT.md')
        before = self.snapshot()
        with self.assertRaises(PolicyBlocked):
            self.add(new_unit(), scaffold=True)
        self.assert_untouched(before)
        self.assertFalse(outside.exists())

    def test_dry_run_checks_what_the_write_checks(self):
        # C7: a declared document that cannot become a regular file, or a root that cannot become a folder.
        beta = self.root / 'beta'
        cases = (
            ('doc-is-directory', 'beta', lambda: (beta / 'SESSION_LOG.md').mkdir(parents=True)),
            ('root-is-file', 'beta', lambda: beta.write_text('파일\n', encoding='utf-8')),
            ('parent-is-file', 'beta/inner', lambda: beta.write_text('파일\n', encoding='utf-8')),
        )
        for label, primary, make in cases:
            with self.subTest(case=label):
                make()
                try:
                    before = self.snapshot()
                    for options in ({'dry_run': True, 'scaffold': True}, {'scaffold': True}):
                        with self.assertRaises(PolicyBlocked, msg=repr(options)):
                            self.add(new_unit(primary_path=primary), **options)
                        self.assert_untouched(before)
                    # Without --scaffold nothing is made, but a declared document that is a folder and a root
                    # that is (or sits under) a file are refused all the same (A3: the unit could not be used).
                    for options in ({'dry_run': True}, {}):
                        with self.assertRaises(PolicyBlocked, msg=repr(options)):
                            self.add(new_unit(primary_path=primary), **options)
                        self.assert_untouched(before)
                finally:
                    if beta.is_dir():
                        shutil.rmtree(beta)
                    else:
                        beta.unlink()

    def fail_template(self, name):
        real = registry_add.read_regular_bytes

        def read(path, *args):
            if Path(path).name == name and Path(path).parent.name == 'project-handoff':
                raise OSError(errno.EIO, 'synthetic template failure')
            return real(path, *args)
        return patch.object(registry_add, 'read_regular_bytes', read)

    def test_failed_scaffold_removes_what_this_run_made(self):
        # C7: made folders and files go, newest first; what was there before stays. (The lock's own folder
        # is the harness's, made before scaffold runs.)
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        (self.root / 'nest').mkdir()
        (self.root / 'nest/keep.md').write_text('내 문서\n', encoding='utf-8')
        before = self.snapshot()
        with self.fail_template('SESSION_LOG.md'):
            with self.assertRaises(PolicyBlocked):
                self.add(new_unit(primary_path='nest/beta/deep'), scaffold=True)
        self.assert_untouched(before)
        self.assertEqual(sorted(p.name for p in (self.root / 'nest').iterdir()), ['keep.md'])
        # An existing unit folder keeps its own files; only the document this run made is removed.
        (self.root / 'beta').mkdir()
        (self.root / 'beta/NOTES.md').write_text('메모\n', encoding='utf-8')
        before = self.snapshot()
        with self.fail_template('SESSION_LOG.md'):
            with self.assertRaises(PolicyBlocked):
                self.add(new_unit(handoff_docs=['CONTEXT.md', 'NOTES.md', 'SESSION_LOG.md']), scaffold=True)
        self.assert_untouched(before)
        self.assertEqual(sorted(p.name for p in (self.root / 'beta').iterdir()), ['NOTES.md'])


class RootCheckTests(AddUnitBase):
    """A3: the new root passes the guard's path checks with or without --scaffold."""

    def refuse(self, value, **options):
        before = self.snapshot()
        with self.assertRaises(PolicyBlocked, msg=repr(options)) as caught:
            self.add(value, **options)
        self.assert_untouched(before)
        return str(caught.exception)

    def test_root_links_out_of_bounds_are_refused_without_scaffold(self):
        outside = Path(self.temp.name) / 'outside'
        outside.mkdir()
        (outside / 'CONTEXT.md').write_text('밖\n', encoding='utf-8')
        (self.root / 'alpha').mkdir()
        targets = {'outside': outside, 'reserved': self.root / self.layout.rel('state_dir'), 'other-unit': self.root / 'alpha',
                   'hub-docs': self.layout.path('hub_handoff_dir')}
        for label, target in targets.items():
            for depth in ('parent', 'self'):
                link = self.root / ('link-' + label + '-' + depth)
                os.symlink(target, link)
                primary = link.name + '/beta' if depth == 'parent' else link.name
                for options in ({'dry_run': True}, {}):
                    with self.subTest(target=label, link=depth, **options):
                        message = self.refuse(new_unit(primary_path=primary), **options)
                        if label == 'other-unit':
                            self.assertIn('alpha', message)
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ['CONTEXT.md'])

    def test_root_that_is_a_file_is_refused_not_reported_missing(self):
        (self.root / 'beta').write_text('파일\n', encoding='utf-8')
        for primary in ('beta', 'beta/inner'):
            for options in ({'dry_run': True}, {}, {'dry_run': True, 'scaffold': True}):
                with self.subTest(primary=primary, **options):
                    self.refuse(new_unit(primary_path=primary), **options)

    def test_missing_root_warning_only_when_nothing_will_make_it(self):
        missing = [{'code': 'W_MISSING_ROOT', 'message': 'unit root is missing'}]
        self.assertEqual(self.add(new_unit(), dry_run=True)[1], missing)
        self.assertEqual(self.add(new_unit(), dry_run=True, scaffold=True)[1], [])
        self.assertEqual(self.add(new_unit(), scaffold=True)[1], [])
        self.assertTrue((self.root / 'beta').is_dir())

    def test_denied_handoff_docs_are_refused_with_or_without_scaffold(self):
        cases = {
            'unit-glob': (COMMENTED, new_unit(do_not_read=['beta/**'])),
            'unit-doc': (COMMENTED, new_unit(do_not_read=['beta/SESSION_LOG.md'])),
            'default-deny': (COMMENTED.replace('default_deny: []', 'default_deny: ["beta/CONTEXT.md"]'), new_unit()),
            'high-default-deny': (COMMENTED.replace('default_deny: []', 'default_deny: ["beta/CONTEXT.md"]'),
                                  new_unit(sensitivity='high')),
            'no-template-doc': (COMMENTED, new_unit(handoff_docs=['NOTES.md'], do_not_read=['beta/NOTES.md'])),
        }
        for label, (text, value) in cases.items():
            lf.write_registry_text(self.root, text)
            for options in ({'dry_run': True}, {}, {'dry_run': True, 'scaffold': True}, {'scaffold': True}):
                with self.subTest(case=label, **options):
                    self.assertIn('denied', self.refuse(value, **options))
        lf.write_registry_text(self.root, COMMENTED)
        self.assertTrue(self.add(new_unit(do_not_read=['beta/secrets/**']))[0]['written'])


class ExistingDocumentTests(AddUnitBase):
    """Q2: a declared document that exists must be a regular file, with or without --scaffold."""
    refuse = RootCheckTests.refuse

    def test_folder_or_fifo_in_place_of_a_document_is_refused(self):
        beta = self.root / 'beta'
        for label, make in (('folder', lambda path: path.mkdir()), ('fifo', os.mkfifo)):
            for doc in ('NOTES.md', 'CONTEXT.md'):
                beta.mkdir()
                make(beta / doc)
                try:
                    for options in ({'dry_run': True}, {}, {'dry_run': True, 'scaffold': True}, {'scaffold': True}):
                        with self.subTest(kind=label, doc=doc, **options):
                            message = self.refuse(new_unit(handoff_docs=['CONTEXT.md', 'NOTES.md']), **options)
                            self.assertIn('regular file', message)
                finally:
                    shutil.rmtree(beta)

    def test_missing_and_regular_documents_are_accepted(self):
        (self.root / 'beta').mkdir()
        (self.root / 'beta/NOTES.md').write_text('메모\n', encoding='utf-8')
        data, _, _ = self.add(new_unit(handoff_docs=['CONTEXT.md', 'NOTES.md']))
        self.assertTrue(data['written'])


class ScaffoldLinkTests(AddUnitBase):
    """Q3: --scaffold makes nothing through a symlink inside the hub; the sm-* writers would refuse the result."""
    refuse = RootCheckTests.refuse

    def test_links_on_the_scaffold_path_are_refused(self):
        real = self.root / 'real'
        cases = {
            'dangling-doc': ('beta', lambda: ((self.root / 'beta').mkdir(), os.symlink('notes.md', self.root / 'beta/CONTEXT.md'))),
            'doc-to-file': ('beta', lambda: ((self.root / 'beta').mkdir(), (self.root / 'beta/notes.md').write_text('n\n'),
                                             os.symlink('notes.md', self.root / 'beta/CONTEXT.md'))),
            'root': ('link', lambda: (real.mkdir(), os.symlink('real', self.root / 'link'))),
            'parent': ('plink/beta', lambda: (real.mkdir(), os.symlink('real', self.root / 'plink'))),
        }
        for label, (primary, make) in cases.items():
            make()
            try:
                for options in ({'dry_run': True, 'scaffold': True}, {'scaffold': True}):
                    with self.subTest(case=label, **options):
                        self.assertIn('symlink', self.refuse(new_unit(primary_path=primary), **options))
                if label == 'dangling-doc':
                    self.assertFalse(os.path.exists(self.root / 'beta/notes.md'))
            finally:
                for name in ('beta', 'real', 'link', 'plink'):
                    path = self.root / name
                    if path.is_symlink():
                        path.unlink()
                    elif path.exists():
                        shutil.rmtree(path)

    def test_root_moved_away_while_a_document_is_made_gets_nothing(self):
        # The unit root is renamed out of the hub (same file system) after the document path was checked.
        # Nothing may be written through the descriptor that still points at the moved folder.
        away = Path(self.temp.name) / 'moved-away'
        real_read = registry_add.read_regular_bytes

        def read(path, *args):
            if Path(path).parent.name == 'project-handoff' and not away.exists():
                os.rename(self.root / 'beta', away)
            return real_read(path, *args)
        (self.root / 'beta').mkdir()
        original = self.registry_path.read_bytes()
        with patch.object(registry_add, 'read_regular_bytes', read):
            with self.assertRaises(PolicyBlocked) as caught:
                self.add(new_unit(handoff_docs=['CONTEXT.md']), scaffold=True)
        self.assertIn('changed while it was made', str(caught.exception))
        self.assertEqual(self.registry_path.read_bytes(), original)
        self.assertTrue(away.is_dir())
        self.assertEqual(list(away.iterdir()), [])
        self.assertFalse((self.root / 'beta').exists())

    def swap_parent_while_writing(self, edit=None):
        """Runs add-unit --scaffold for nest/beta; while its document is written, the parent folder is moved out
        of the hub and a link to it is left in its place. Returns (exception, the moved document's path)."""
        away = Path(self.temp.name) / 'moved-parent'
        doc = self.root / 'nest/beta/CONTEXT.md'
        real_fsync = os.fsync

        def fsync(fd):
            real_fsync(fd)
            if doc.exists() and not away.exists():
                os.rename(self.root / 'nest', away)
                os.symlink(away, self.root / 'nest')
                if edit is not None:
                    edit(away / 'beta/CONTEXT.md')
        original = self.registry_path.read_bytes()
        with patch.object(registry_add.os, 'fsync', fsync):
            with self.assertRaises(PolicyBlocked) as caught:
                self.add(new_unit(primary_path='nest/beta', handoff_docs=['CONTEXT.md']), scaffold=True)
        self.assertTrue(away.is_dir(), 'the swap did not happen')
        self.assertEqual(self.registry_path.read_bytes(), original)
        return caught.exception, away / 'beta/CONTEXT.md'

    def test_parent_swapped_for_a_link_while_writing_is_not_registered(self):
        # The last path part still names the pinned folder, through the new link: only resolving every part
        # again shows that the root left the hub. The document this run wrote there is taken back.
        failure, moved = self.swap_parent_while_writing()
        self.assertIn('changed while it was made', str(failure))
        self.assertFalse(moved.exists())

    def test_document_edited_during_that_swap_is_kept(self):
        def edit(path):
            with open(path, 'ab') as stream:
                stream.write('사용자가 더한 줄\n'.encode('utf-8'))
        failure, moved = self.swap_parent_while_writing(edit)
        self.assertIn('changed while it was made', str(failure))
        self.assertTrue(moved.read_bytes().endswith('사용자가 더한 줄\n'.encode('utf-8')))

    def test_link_made_after_the_check_is_not_written_through(self):
        # Q3: a document that turns into a link between the link check and the write gets no template, before
        # or after its path is resolved.
        doc = self.root / 'beta/CONTEXT.md'

        def swap():
            if not os.path.lexists(doc):
                os.symlink('other.md', doc)
        real_refuse, real_read = registry_add._refuse_links, registry_add.read_regular_bytes
        calls = []

        def refuse(guard, relative):
            real_refuse(guard, relative)
            if relative == 'beta/CONTEXT.md':
                calls.append(relative)
                if len(calls) == 2:          # the writer's own check, after check_unit's
                    swap()

        def read(path, *args):
            if Path(path).name == 'CONTEXT.md' and Path(path).parent.name == 'project-handoff':
                swap()
            return real_read(path, *args)
        for name, hook in (('resolved', patch.object(registry_add, '_refuse_links', refuse)),
                           ('opened', patch.object(registry_add, 'read_regular_bytes', read))):
            with self.subTest(window=name):
                (self.root / 'beta').mkdir()
                try:
                    calls.clear()
                    original = self.registry_path.read_bytes()
                    with hook:
                        if name == 'resolved':
                            with self.assertRaises(PolicyBlocked) as caught:
                                self.add(new_unit(handoff_docs=['CONTEXT.md']), scaffold=True)
                            self.assertIn('changed', str(caught.exception))
                            self.assertEqual(self.registry_path.read_bytes(), original)
                        else:
                            data, _, _ = self.add(new_unit(handoff_docs=['CONTEXT.md']), scaffold=True)
                            self.assertIn('beta/CONTEXT.md', data['scaffold']['skipped'])
                            self.registry_path.write_bytes(original)
                    self.assertTrue(doc.is_symlink())
                    self.assertFalse(os.path.lexists(self.root / 'beta/other.md'))
                finally:
                    shutil.rmtree(self.root / 'beta')

    def test_without_scaffold_a_root_link_inside_the_hub_still_registers(self):
        # Nothing is made, and the read commands follow the link (writers refuse it, as before).
        (self.root / 'real').mkdir()
        (self.root / 'real/CONTEXT.md').write_text('문서\n', encoding='utf-8')
        os.symlink('real', self.root / 'link')
        self.assertTrue(self.add(new_unit(primary_path='link'))[0]['written'])
        result = PolicyGuard(self.root, load_hub_registry(self.root)).context('beta')
        self.assertEqual(result.manifest[0]['exists'], True)

    def test_high_unit_with_template_doc_link_is_not_checked_for_links(self):
        # A high unit gets its folder only, so its documents are never made and not checked for links.
        (self.root / 'beta').mkdir()
        os.symlink('notes.md', self.root / 'beta/CONTEXT.md')
        data, _, _ = self.add(new_unit(sensitivity='high'), scaffold=True)
        self.assertEqual(data['scaffold']['created'], [])
        self.assertFalse((self.root / 'beta/notes.md').exists())


class WouldCreateTests(AddUnitBase):
    """CF4: --dry-run --scaffold lists what the write would make."""

    def test_dry_run_lists_folder_and_documents(self):
        data, _, _ = self.add(new_unit(primary_path='nest/beta', handoff_docs=['CONTEXT.md', 'NOTES.md', 'SESSION_LOG.md']),
                              dry_run=True, scaffold=True)
        self.assertEqual(data['scaffold'], {'created': [], 'skipped': [],
                                            'would_create': ['nest/beta', 'nest/beta/CONTEXT.md', 'nest/beta/SESSION_LOG.md']})
        self.assertFalse((self.root / 'nest').exists())

    def test_existing_files_and_high_units(self):
        (self.root / 'beta').mkdir()
        (self.root / 'beta/CONTEXT.md').write_text('내 문서\n', encoding='utf-8')
        data, _, _ = self.add(new_unit(), dry_run=True, scaffold=True)
        self.assertEqual(data['scaffold']['would_create'], ['beta/SESSION_LOG.md'])
        data, _, _ = self.add(new_unit('gamma', sensitivity='high'), dry_run=True, scaffold=True)
        self.assertEqual(data['scaffold']['would_create'], ['gamma'])

    def test_real_run_keeps_created_and_skipped(self):
        dry, _, _ = self.add(new_unit(), dry_run=True, scaffold=True)
        data, _, _ = self.add(new_unit(), scaffold=True)
        self.assertEqual(data['scaffold'], {'created': ['beta', 'beta/CONTEXT.md', 'beta/SESSION_LOG.md'], 'skipped': []})
        self.assertEqual(dry['scaffold']['would_create'], data['scaffold']['created'])


class ConfirmedTests(AddUnitBase):
    """A5: --confirmed follows the setup rule and is refused before anything is written."""

    def test_rule_is_shared_with_setup(self):
        import setup_state
        self.assertIs(registry_add.check_confirmed, setup_state.check_confirmed)

    def test_bad_values_are_refused_before_writing(self):
        self.backup_path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_path.write_bytes(b'PREVIOUS-GOOD-BACKUP\n')
        for value in ('x' * 201, 'two\nlines', 'bell\x07', 'ok\udcff', '　'):
            with self.subTest(value=repr(value[:12])):
                before = self.snapshot()
                with self.assertRaises(UsageError):
                    self.add(new_unit(), scaffold=True, confirmed=value)
                self.assert_untouched(before)
        data, _, _ = self.add(new_unit(), confirmed='  ' + 'x' * 200 + '  ')
        row = json.loads(self.changes_path.read_text(encoding='utf-8').splitlines()[-1])
        self.assertEqual(row['confirmed'], 'x' * 200)

    def test_undecodable_argument_is_a_usage_error(self):
        before = self.snapshot()
        completed = subprocess.run([b'bash', str(HARNESS / 'bin/ops').encode(), b'add-unit', b'--json', b'--scaffold',
                                    b'--confirmed', b'ok\xff'], input=as_stdin(new_unit()), env=child_env(self.root),
                                   capture_output=True, timeout=30, check=False)
        self.assertEqual(completed.returncode, 2, completed.stdout + completed.stderr)
        self.assertEqual(json.loads(completed.stdout)['error']['code'], 'E_USAGE')
        self.assert_untouched(before)


class FlowCommentTests(AddUnitBase):
    """A7: a comment glued to the empty flow list stays a comment."""
    registry_text = META + 'units: []#주석\n'

    def test_glued_comment(self):
        data, _, _ = self.add(new_unit())
        text = self.registry_path.read_text(encoding='utf-8')
        self.assertIn('units: #주석\n' + data['entry'], text)
        self.assertEqual([u.name for u in load_hub_registry(self.root).units], ['beta'])

    def test_splice_refuses_what_follows_the_list_unless_a_comment(self):
        text = META + 'units: []#주석\n'
        keys = registry_add._top_level(text)
        units = keys['units'][1]
        bad = text[:units.end_mark.index] + ' x' + text[units.end_mark.index:]
        with patch.object(registry_add, '_top_level', return_value=keys):
            with self.assertRaises(RegistryInvalid) as caught:
                registry_add.splice(bad, new_unit(), TODAY)
        self.assertTrue(str(caught.exception).startswith(registry_add.SHAPE_PREFIX), str(caught.exception))


class FailedWriteSideEffectTests(AddUnitBase):
    """A9: a refused write keeps the previous backup and takes back this run's scaffold."""

    def break_change_log(self):
        self.changes_path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(self.root / 'elsewhere.log', self.changes_path)

    def test_previous_backup_and_tree_are_kept(self):
        self.backup_path.parent.mkdir(parents=True, exist_ok=True)
        self.backup_path.write_bytes(b'PREVIOUS-GOOD-BACKUP\n')
        self.break_change_log()
        before = self.snapshot()
        with self.assertRaises(RuntimeFailure) as caught:
            self.add(new_unit(primary_path='nest/beta'), scaffold=True)
        self.assertIn('restored', str(caught.exception))
        self.assert_untouched(before)
        self.assertEqual(self.backup_path.read_bytes(), b'PREVIOUS-GOOD-BACKUP\n')
        self.assertFalse((self.root / 'nest').exists())

    def test_no_previous_backup_leaves_none(self):
        self.backup_path.parent.mkdir(parents=True, exist_ok=True)
        self.break_change_log()
        with self.assertRaises(RuntimeFailure):
            self.add(new_unit(), scaffold=True)
        self.assertFalse(self.backup_path.exists())
        self.assertFalse((self.root / 'beta').exists())

    def test_existing_and_filled_folders_stay(self):
        (self.root / 'beta').mkdir()
        (self.root / 'beta/NOTES.md').write_text('메모\n', encoding='utf-8')
        self.break_change_log()

        def fill():
            (self.root / 'beta/later.md').write_text('나중\n', encoding='utf-8')
        with self.assertRaises(RuntimeFailure):
            self.add(new_unit(), scaffold=True, _after_replace=fill)
        self.assertEqual(sorted(p.name for p in (self.root / 'beta').iterdir()), ['NOTES.md', 'later.md'])
        # A made folder that was filled since stays with what it holds.
        with self.assertRaises(RuntimeFailure):
            self.add(new_unit('gamma'), scaffold=True, _after_replace=lambda: (self.root / 'gamma/later.md').write_text('x'))
        self.assertEqual(sorted(p.name for p in (self.root / 'gamma').iterdir()), ['later.md'])

    def test_failed_backup_write_takes_back_scaffold(self):
        real = registry_add.write_harness_output
        calls = []

        def write(hub_root, kind, payload, **kwargs):
            calls.append(kind)
            if len(calls) == 1:
                raise RuntimeFailure('synthetic backup failure')
            return real(hub_root, kind, payload, **kwargs)
        before = self.snapshot()
        with patch.object(registry_add, 'write_harness_output', write):
            with self.assertRaises(RuntimeFailure) as caught:
                self.add(new_unit(), scaffold=True)
        self.assertIn('unchanged', str(caught.exception))
        self.assertFalse((self.root / 'beta').exists())
        self.assertEqual({k: v for k, v in self.snapshot().items() if not k.startswith(self.layout.rel('state_dir'))},
                         {k: v for k, v in before.items() if not k.startswith(self.layout.rel('state_dir'))})


class UnrelatedUnitTests(AddUnitBase):
    """A10: another unit's broken root does not block a new unit that does not touch it."""

    def test_other_unit_root_broken(self):
        outside = Path(self.temp.name) / 'outside'
        outside.mkdir()
        for label, make in (('link-outside', lambda: os.symlink(outside, self.root / 'alpha')),
                            ('file', lambda: (self.root / 'alpha').write_text('파일\n', encoding='utf-8'))):
            with self.subTest(other=label):
                lf.write_registry_text(self.root, COMMENTED)
                make()
                try:
                    for options in ({'dry_run': True, 'scaffold': True}, {'dry_run': True}):
                        self.assertFalse(self.add(new_unit(), **options)[0]['written'])
                    self.assertTrue(self.add(new_unit(), scaffold=True)[0]['written'])
                finally:
                    (self.root / 'alpha').unlink()
                    shutil.rmtree(self.root / 'beta')

    def test_unresolvable_other_unit_blocks_reads_too_and_is_named(self):
        # Q4: the guard resolves every unit, so reads of a third unit fail on a link loop as well; add-unit
        # does the same and names the unit to fix.
        lf.write_registry_text(self.root, COMMENTED + '  - name: gamma\n    primary_path: gamma\n    purpose: 셋째\n'
                               '    kind: project\n    lifecycle: active\n    sensitivity: low\n')
        os.symlink('alpha', self.root / 'alpha')
        (self.root / 'gamma').mkdir()
        with self.assertRaises(PolicyBlocked):
            PolicyGuard(self.root, load_hub_registry(self.root)).context('gamma')
        for options in ({'dry_run': True}, {}, {'scaffold': True}):
            with self.subTest(**options):
                before = self.snapshot()
                with self.assertRaises(PolicyBlocked) as caught:
                    self.add(new_unit(), **options)
                self.assertIn('unit alpha cannot be resolved', str(caught.exception))
                self.assert_untouched(before)

    def test_real_overlap_names_the_unit(self):
        (self.root / 'alpha').mkdir()
        os.symlink(self.root / 'alpha', self.root / 'link')
        for options in ({'dry_run': True}, {'scaffold': True}):
            with self.subTest(**options):
                with self.assertRaises(PolicyBlocked) as caught:
                    self.add(new_unit(primary_path='link/beta'), **options)
                self.assertIn('alpha', str(caught.exception))


class OutputCollisionTests(AddUnitBase):
    """C1: the registry is never one of add-unit's own outputs (lock, change log, backup)."""
    KINDS = ('registry_lock', 'registry_changes', 'registry_backup')

    def test_layout_naming_an_output_as_registry_is_refused_before_writing(self):
        base = dict(lf.LEGACY_OVERRIDE) if lf.selected_layout() == 'legacy' else {}
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                rel = self.layout.output_rel(kind)
                target = self.root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(COMMENTED, encoding='utf-8')
                # Only a layout that skipped validation can name it; add-unit still refuses on its own.
                with patch.object(harness_layout, '_validate', lambda *args: None):
                    lf.write_override(self.root, dict(base, registry=rel))
                    lf.clear_layout_cache()
                    before = self.snapshot()
                    for options in ({'dry_run': True}, {}):
                        with self.assertRaises(PolicyBlocked):
                            self.add(new_unit(), **options)
                    self.assert_untouched(before)
                    target.unlink()
                lf.clear_layout_cache()
        if base:
            lf.write_override(self.root, base)
        else:
            (self.root / harness_layout.OVERRIDE_NAME).unlink()
        lf.clear_layout_cache()
        self.assertTrue(self.add(new_unit())[0]['written'])

    def test_same_file_by_identity_is_refused_before_writing(self):
        original = self.registry_path.read_bytes()
        for kind in self.KINDS:
            with self.subTest(kind=kind):
                target = lf.output_path(self.root, kind)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(original)
                self.registry_path.unlink()
                os.symlink(target, self.registry_path)
                before = self.snapshot()
                with self.assertRaises(PolicyBlocked):
                    self.add(new_unit())
                self.assert_untouched(before)
                self.assertEqual(target.read_bytes(), original)
                self.registry_path.unlink()
                target.unlink()
                self.registry_path.write_bytes(original)
        self.assertTrue(self.add(new_unit())[0]['written'])


class RecoveryTests(AddUnitBase):
    """C2: failures after the registry was replaced are recovered; the change log keeps whole, true lines."""

    def identity(self, path):
        info = os.stat(path)
        return info.st_dev, info.st_ino

    def is_registry_dir(self, info):
        return stat.S_ISDIR(info.st_mode) and (info.st_dev, info.st_ino) == self.identity(self.registry_path.parent)

    def is_changes(self, info):
        try:
            return stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == self.identity(self.changes_path)
        except FileNotFoundError:
            return False

    def fail_fsync(self, *predicates):
        """os.fsync fails once for each predicate, in order (later predicates wait for earlier ones)."""
        real = os.fsync
        pending = list(predicates)

        def fsync(fd):
            if pending and pending[0](os.fstat(fd)):
                pending.pop(0)
                raise OSError(errno.EIO, 'synthetic fsync failure')
            return real(fd)
        return patch.object(os, 'fsync', fsync)

    def change_lines(self):
        raw = self.changes_path.read_bytes() if self.changes_path.exists() else b''
        self.assertTrue(raw == b'' or raw.endswith(b'\n'), raw)
        return [json.loads(line) for line in raw.decode('utf-8').splitlines()]

    def assert_restored(self, original, caught):
        self.assertIn('restored', str(caught.exception))
        self.assertEqual(self.registry_path.read_bytes(), original)
        self.assertEqual([u.name for u in load_hub_registry(self.root).units], ['alpha'])
        self.assert_lock_released()
        self.assertEqual(self.leftovers(), [])

    def test_failure_after_the_replace_restores_previous_registry(self):
        original = self.registry_path.read_bytes()
        with self.fail_fsync(self.is_registry_dir):
            with self.assertRaises(RuntimeFailure) as caught:
                self.add(new_unit())
        self.assert_restored(original, caught)
        self.assertEqual(self.change_lines(), [])

    def test_unrestored_registry_is_named_in_the_error(self):
        original = self.registry_path.read_bytes()
        # The replace's directory sync fails, then the restore's temporary file cannot be synced.
        with self.fail_fsync(self.is_registry_dir, lambda info: stat.S_ISREG(info.st_mode)):
            with self.assertRaises(RuntimeFailure) as caught:
                self.add(new_unit())
        message = str(caught.exception)
        self.assertIn('registry still holds the new unit', message)
        self.assertIn(self.layout.output_rel('registry_backup'), message)
        self.assertEqual([u.name for u in load_hub_registry(self.root).units], ['alpha', 'beta'])
        self.assertEqual(self.backup_path.read_bytes(), original)
        self.assertEqual(self.change_lines(), [])
        self.assert_lock_released()
        self.assertEqual(self.leftovers(), [])

    def test_short_change_log_write_leaves_no_partial_line(self):
        original = self.registry_path.read_bytes()
        real = os.write

        def write(fd, payload):
            if b'"action":"add-unit"' in payload:
                return real(fd, payload[:20])
            return real(fd, payload)
        with patch.object(os, 'write', write):
            with self.assertRaises(RuntimeFailure) as caught:
                self.add(new_unit())
        self.assert_restored(original, caught)
        self.assertEqual(self.change_lines(), [])
        # The next run writes one whole line of its own.
        self.add(new_unit())
        self.assertEqual([row['action'] for row in self.change_lines()], ['add-unit'])

    def test_unsynced_change_line_is_taken_back(self):
        original = self.registry_path.read_bytes()
        with self.fail_fsync(self.is_changes):
            with self.assertRaises(RuntimeFailure) as caught:
                self.add(new_unit())
        self.assert_restored(original, caught)
        self.assertEqual(self.change_lines(), [])

    def test_change_line_that_stays_is_followed_by_a_revert_line(self):
        original = self.registry_path.read_bytes()
        with self.fail_fsync(self.is_changes), patch.object(os, 'ftruncate', side_effect=OSError(errno.EIO, 'synthetic')):
            with self.assertRaises(RuntimeFailure) as caught:
                self.add(new_unit(), confirmed='beta 확인')
        self.assert_restored(original, caught)
        rows = self.change_lines()
        self.assertEqual([row['action'] for row in rows], ['add-unit', 'revert-add-unit'])
        self.assertEqual(set(rows[1]), set(rows[0]))
        self.assertEqual((rows[1]['name'], rows[1]['confirmed']), ('beta', 'beta 확인'))
        self.assertEqual((rows[1]['before_sha256'], rows[1]['after_sha256']), (rows[0]['after_sha256'], rows[0]['before_sha256']))
        self.assertEqual(rows[1]['after_sha256'], hashlib.sha256(original).hexdigest())

    def test_line_never_continues_an_earlier_partial_line(self):
        self.changes_path.parent.mkdir(parents=True, exist_ok=True)
        self.changes_path.write_bytes(b'{"ts":"2030-01-01T00')
        self.add(new_unit())
        raw = self.changes_path.read_bytes()
        self.assertTrue(raw.startswith(b'{"ts":"2030-01-01T00\n{'))
        self.assertTrue(raw.endswith(b'\n'))
        self.assertEqual(json.loads(raw.splitlines()[-1])['name'], 'beta')


class InterruptTests(AddUnitBase):
    """Q1: an interrupt (Ctrl+C, SystemExit) after the replace takes the same recovery as a failure."""
    change_lines = RecoveryTests.change_lines
    assert_restored = RecoveryTests.assert_restored

    def interrupted(self, **options):
        with self.assertRaises(RuntimeFailure) as caught:
            self.add(new_unit(primary_path='nest/beta'), scaffold=True, **options)
        self.assertIn('interrupted', str(caught.exception))
        return caught

    def test_interrupt_after_the_replace_restores_and_takes_back(self):
        for kind in (KeyboardInterrupt, SystemExit):
            with self.subTest(interrupt=kind.__name__):
                self.lock_path.parent.mkdir(parents=True, exist_ok=True)  # the harness's own folder
                self.backup_path.parent.mkdir(parents=True, exist_ok=True)
                self.backup_path.write_bytes(b'PREVIOUS-GOOD-BACKUP\n')
                original = self.registry_path.read_bytes()
                before = self.snapshot()

                def interrupt():
                    raise kind()
                caught = self.interrupted(_after_replace=interrupt)
                self.assert_restored(original, caught)
                self.assertIsInstance(caught.exception.__cause__, kind)
                self.assertEqual(self.change_lines(), [])
                self.assert_untouched(before)
                self.assertFalse((self.root / 'nest').exists())

    def test_interrupt_before_the_replace_leaves_the_registry(self):
        original = self.registry_path.read_bytes()

        def interrupt():
            raise KeyboardInterrupt()
        caught = self.interrupted(_before_replace=interrupt)
        self.assertIn('unchanged', str(caught.exception))
        self.assertEqual(self.registry_path.read_bytes(), original)
        self.assertEqual(self.change_lines(), [])
        self.assertFalse((self.root / 'nest').exists())
        self.assert_lock_released()

    def test_real_sigint_after_the_replace(self):
        if signal.getsignal(signal.SIGINT) is not signal.default_int_handler:
            self.skipTest('SIGINT is not routed to KeyboardInterrupt in this runner')
        original = self.registry_path.read_bytes()
        caught = self.interrupted(_after_replace=lambda: signal.raise_signal(signal.SIGINT))
        self.assert_restored(original, caught)
        self.assertEqual(self.change_lines(), [])

    def test_sigint_during_the_recovery_waits_for_it(self):
        # Q1: a second Ctrl+C while the recovery runs is held until the recovery ends, then handled as before.
        if signal.getsignal(signal.SIGINT) is not signal.default_int_handler:
            self.skipTest('SIGINT is not routed to KeyboardInterrupt in this runner')
        KeptScaffoldTests.break_change_log(self)
        original = self.registry_path.read_bytes()
        with self.assertRaises(KeyboardInterrupt) as caught:
            self.add(new_unit(), scaffold=True, _during_recover=lambda: signal.raise_signal(signal.SIGINT))
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)
        self.assertIsInstance(caught.exception.__context__, RuntimeFailure)
        self.assertIn('restored', str(caught.exception.__context__))
        self.assertEqual(self.registry_path.read_bytes(), original)
        self.assertEqual([u.name for u in load_hub_registry(self.root).units], ['alpha'])
        self.assertFalse((self.root / 'beta').exists())
        self.assert_lock_released()
        self.assertEqual(self.leftovers(), [])

    def test_recovery_off_the_main_thread_leaves_the_handler(self):
        import threading
        KeptScaffoldTests.break_change_log(self)
        original = self.registry_path.read_bytes()
        handler = signal.getsignal(signal.SIGINT)
        seen = []

        def work():
            try:
                self.add(new_unit(), _during_recover=lambda: seen.append(signal.getsignal(signal.SIGINT)))
            except BaseException as exc:  # noqa: B902 - the thread hands its result back
                seen.append(exc)
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
        self.assertIs(seen[0], handler)
        self.assertIsInstance(seen[1], RuntimeFailure)
        self.assertIn('restored', str(seen[1]))
        self.assertEqual(self.registry_path.read_bytes(), original)

    def test_interrupt_after_the_change_line_was_written(self):
        # The write landed but the interrupt came before its result was kept: the line is taken back.
        original = self.registry_path.read_bytes()
        real = os.write

        def write(fd, payload):
            done = real(fd, payload)
            if b'"action":"add-unit"' in payload:
                raise KeyboardInterrupt()
            return done
        with patch.object(os, 'write', write):
            caught = self.interrupted()
        self.assert_restored(original, caught)
        self.assertEqual(self.change_lines(), [])

    def test_interrupt_after_the_change_line_is_kept_adds_a_revert_line(self):
        original = self.registry_path.read_bytes()
        real = registry_add.ChangeLog.append_line

        def append_line(log, payload):
            real(log, payload)
            if b'"action":"add-unit"' in payload:
                raise KeyboardInterrupt()
        with patch.object(registry_add.ChangeLog, 'append_line', append_line):
            caught = self.interrupted()
        self.assert_restored(original, caught)
        rows = self.change_lines()
        self.assertEqual([row['action'] for row in rows], ['add-unit', 'revert-add-unit'])
        self.assertEqual(rows[1]['after_sha256'], hashlib.sha256(original).hexdigest())


class KeptScaffoldTests(AddUnitBase):
    """Q5: a rollback removes only what still holds what this run made, and names what it keeps."""

    def break_change_log(self):
        self.changes_path.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(self.root / 'elsewhere.log', self.changes_path)

    def test_document_edited_in_place_is_kept_and_named(self):
        self.break_change_log()

        def edit():
            with open(self.root / 'beta/CONTEXT.md', 'r+b') as stream:  # same inode, new content
                stream.write(b'USER EDIT\n')
                stream.truncate()
        with self.assertRaises(RuntimeFailure) as caught:
            self.add(new_unit(), scaffold=True, _after_replace=edit)
        message = str(caught.exception)
        self.assertIn('restored', message)
        self.assertIn('kept what changed since this run made it: beta/CONTEXT.md, beta', message)
        self.assertEqual((self.root / 'beta/CONTEXT.md').read_bytes(), b'USER EDIT\n')
        self.assertEqual(sorted(p.name for p in (self.root / 'beta').iterdir()), ['CONTEXT.md'])

    def test_unchanged_run_names_nothing(self):
        self.break_change_log()
        with self.assertRaises(RuntimeFailure) as caught:
            self.add(new_unit(), scaffold=True)
        self.assertNotIn('kept', str(caught.exception))
        self.assertFalse((self.root / 'beta').exists())

    def test_undo_compares_content_not_only_identity(self):
        # A write cut short may have left the start of the body; a finished write left all of it, so after one
        # only the whole body is this run's (Q5: a user who kept the start of a finished document keeps it).
        body = b'template body\n'
        cases = {'same': (body, False, False), 'cut short': (body[:5], False, False), 'empty': (b'', False, False),
                 'edited': (b'template body\nmore\n', False, True), 'other': (b'other\n', False, True),
                 'finished same': (body, True, False), 'finished cut': (body[:5], True, True),
                 'finished empty': (b'', True, True), 'finished edited': (b'template body\nmore\n', True, True)}
        for label, (content, finished, kept) in cases.items():
            with self.subTest(case=label):
                path = self.root / 'made.md'
                path.write_bytes(content)
                info = os.lstat(path)
                left = registry_add._undo([('file', path, (info.st_dev, info.st_ino), body, finished)])
                self.assertEqual(left, [path] if kept else [])
                self.assertEqual(path.exists(), kept)
                if kept:
                    path.unlink()

    def test_finished_document_cut_by_the_user_is_kept(self):
        self.break_change_log()

        def cut():
            with open(self.root / 'beta/CONTEXT.md', 'r+b') as stream:  # same inode, the start kept
                stream.truncate(10)
        with self.assertRaises(RuntimeFailure) as caught:
            self.add(new_unit(), scaffold=True, _after_replace=cut)
        message = str(caught.exception)
        self.assertIn('restored', message)
        self.assertIn('kept what changed since this run made it: beta/CONTEXT.md, beta', message)
        self.assertEqual(len((self.root / 'beta/CONTEXT.md').read_bytes()), 10)
        self.assertEqual(sorted(p.name for p in (self.root / 'beta').iterdir()), ['CONTEXT.md'])

    def test_write_cut_short_is_taken_back(self):
        # The run stops inside the write: what it left is still this run's and goes.
        real = os.fsync

        def fsync(fd):
            raise OSError(errno.EIO, 'synthetic fsync failure')
        with patch.object(registry_add.os, 'fsync', fsync):
            with self.assertRaises(PolicyBlocked):
                self.add(new_unit(), scaffold=True)
        self.assertFalse((self.root / 'beta').exists())
        self.assertIs(os.fsync, real)


class BootstrapRoomTests(AddUnitBase):
    """C8: a unit that would push bootstrap routing past its cap (less room for the setup signal) is refused."""
    registry_text = META + 'units: []\n'

    def bootstrap_bytes(self):
        import ops_runtime_cli
        registry = load_hub_registry(self.root)
        value = ops_runtime_cli._success('bootstrap', registry.revision, {'units': RoutingProjection.units(registry)})
        return len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))

    def projection_bytes(self, unit):
        keys = ('name', 'purpose', 'kind', 'lifecycle', 'sensitivity')
        return len(json.dumps({k: unit[k] for k in keys}, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))

    def test_bootstrap_room_is_kept(self):
        # One large unit (written by hand: stdin is capped) fills most of the bootstrap cap, far under the
        # registry byte limit.
        lf.write_registry_text(self.root, META + 'units:\n  - name: "%s"\n    primary_path: alpha\n    purpose: p\n'
                               '    kind: project\n    lifecycle: active\n    sensitivity: low\n' % ('a' * (MAX_BOOTSTRAP_BYTES - 40 * 1024)))
        base = self.bootstrap_bytes()
        room = MAX_BOOTSTRAP_BYTES - registry_add.BOOTSTRAP_HEADROOM - base
        self.assertEqual(registry_add.BOOTSTRAP_HEADROOM, 1024)
        filler = new_unit('b', primary_path='beta', handoff_docs=[])
        fixed = self.projection_bytes(filler) - 1 + 1  # one name byte replaced; one list comma added
        largest = new_unit('b' * (room - fixed), primary_path='beta', handoff_docs=[])
        too_large = new_unit('b' * (room - fixed + 1), primary_path='beta', handoff_docs=[])
        self.assertLess(len(as_stdin(too_large)), registry_add.MAX_INPUT_BYTES)
        before = self.snapshot()
        for options in ({'dry_run': True}, {}):
            with self.subTest(**options):
                with self.assertRaises(BoundsExceeded):
                    self.add(too_large, **options)
                self.assert_untouched(before)
        self.assertTrue(self.add(largest)[0]['written'])
        self.assertEqual(self.bootstrap_bytes(), MAX_BOOTSTRAP_BYTES - registry_add.BOOTSTRAP_HEADROOM)
        # The kept room carries a pending setup signal through the real bootstrap.
        state = lf.output_path(self.root, 'setup_state')
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text('{"version":1,"state":"pending","updated":"2030-01-01T00:00:00+00:00","note":"합성"}\n', encoding='utf-8')
        completed = ops(self.root, 'bootstrap', '--json')
        self.assertEqual(completed.returncode, 0, completed.stdout[-300:])
        self.assertEqual(json.loads(completed.stdout)['data'].get('setup', {}).get('state'), 'pending')


def ops(root, *args, stdin=b''):
    return subprocess.run(['bash', str(HARNESS / 'bin/ops')] + list(args), input=stdin, env=child_env(root),
                          capture_output=True, timeout=30, check=False)


class DispatchTests(AddUnitBase):
    def result(self, completed, code):
        self.assertEqual(completed.returncode, code, completed.stdout + completed.stderr)
        self.assertEqual(completed.stderr, b'')
        return json.loads(completed.stdout)

    def test_end_to_end_add_then_bootstrap_and_context(self):
        value = new_unit()
        dry = self.result(ops(self.root, 'add-unit', '--json', '--dry-run', stdin=as_stdin(value)), 0)
        self.assertFalse(dry['data']['written'])
        self.assertEqual([w['code'] for w in dry['warnings']], ['W_MISSING_ROOT'])
        added = self.result(ops(self.root, 'add-unit', '--json', '--scaffold', '--confirmed', 'beta 등록', stdin=as_stdin(value)), 0)
        self.assertTrue(added['data']['written'])
        self.assertEqual(added['warnings'], [])
        self.assertEqual(added['data']['scaffold']['created'], ['beta', 'beta/CONTEXT.md', 'beta/SESSION_LOG.md'])
        boot = self.result(ops(self.root, 'bootstrap', '--json'), 0)
        self.assertEqual(boot['registry_revision'], added['data']['registry_revision_after'])
        self.assertIn('beta', [u['name'] for u in boot['data']['units']])
        context = self.result(ops(self.root, 'context', 'beta', '--json'), 0)
        self.assertEqual(context['data']['context_status'], 'available')
        self.assertEqual([m['relative_path'] for m in context['data']['handoff_manifest'] if m['exists']], ['CONTEXT.md', 'SESSION_LOG.md'])

    def test_label_spanning_lines_is_a_config_error_before_anything(self):
        # A handoff label is one line: the configuration refuses every break str.splitlines() sees, so the
        # preview and the write both stop with E_CONFIG_INVALID instead of the write alone failing later.
        import harness_config
        for mark in ('\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\x85', ' ', ' '):
            for value in ('a' + mark + 'b', 'ab' + mark):
                with self.subTest(mark=hex(ord(mark)), value=value):
                    with self.assertRaises(ValueError):
                        harness_config.validate_config({'handoff': {'labels': {'summary': value}}})
        harness_config.validate_config({'handoff': {'labels': {'summary': '**한 줄\t요약:**'}}})
        config = self.layout.path('config')
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text('handoff:\n  labels:\n    summary: "**요약\\u2028:**"\n', encoding='utf-8')
        value = new_unit(handoff_docs=['AGENTS.md'])
        before = self.snapshot()
        for args in (('--dry-run', '--scaffold'), ('--scaffold', '--confirmed', 'beta 등록')):
            with self.subTest(args=args):
                failed = self.result(ops(self.root, 'add-unit', '--json', *args, stdin=as_stdin(value)), 4)
                self.assertEqual(failed['error']['code'], 'E_CONFIG_INVALID')
                self.assert_untouched(before)

    def test_dispatch_errors(self):
        before = self.snapshot()
        cases = (
            (('add-unit', '--json'), as_stdin(new_unit()), 'E_USAGE', 2),
            (('add-unit', '--json', '--confirmed', 'x'), b'', 'E_USAGE', 2),
            (('add-unit', '--json', '--confirmed', 'x'), b'{broken', 'E_USAGE', 2),
            (('add-unit', '--json', '--confirmed', 'x'), as_stdin(new_unit('alpha')), 'E_REGISTRY_INVALID', 4),
            (('add-unit', '--json', '--confirmed', 'x'), b' ' * (registry_add.MAX_INPUT_BYTES + 1), 'E_BOUNDS_EXCEEDED', 5),
        )
        for args, stdin, code, exit_code in cases:
            with self.subTest(args=args, code=code):
                value = self.result(ops(self.root, *args, stdin=stdin), exit_code)
                self.assertEqual(value['error']['code'], code)
        self.assert_untouched(before)
        # The runtime parser alone (no dispatcher) gives the same usage error.
        self.assertEqual(run_ops(self.root, 'add-unit', '--json', dispatcher=False).returncode, 2)


# Runs add-unit in this child and stops for good inside the registry lock (before anything is written),
# printing READY, so the test can SIGKILL a real writer that holds the lock.
_STOP_INSIDE_LOCK = r'''
import json, time
import registry_add
from ops_runtime_core import load_hub_registry

def stop(hub_root):
    print('ready', flush=True)
    time.sleep(600)

registry_add.read_backup = stop
root, raw = sys.argv[1], sys.argv[2].encode('utf-8')
registry_add.run(root, load_hub_registry(root), None, {'confirmed': 'killed run', '_today': '2030-01-02', '_stdin': raw})
'''


class LockTests(AddUnitBase):
    """The registry lock is a kernel lock: only a live holder blocks; a left file or a killed holder does not."""

    def setUp(self):
        super().setUp()
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)

    def add_cli(self, value=None):
        return ops(self.root, 'add-unit', '--json', '--confirmed', 'beta 등록', stdin=as_stdin(value or new_unit()))

    def assert_refused(self, completed, message=None):
        self.assertEqual(completed.returncode, 70, completed.stdout + completed.stderr)
        error = json.loads(completed.stdout)['error']
        self.assertEqual(error['code'], 'E_INTERNAL')
        if message is not None:
            self.assertIn(message, error['message'])

    def assert_added(self, completed, name='beta'):
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertTrue(json.loads(completed.stdout)['data']['written'])
        self.assertIn(name, [u.name for u in load_hub_registry(self.root).units])

    def test_live_holder_blocks_then_release_lets_it_through(self):
        with lock_support.hold(self.lock_path) as holder:
            before = self.snapshot()
            self.assert_refused(self.add_cli(), 'registry lock is held by another writer')
            self.assertEqual(self.snapshot(), before)
            self.assertEqual(self.leftovers(), [])
            self.assertFalse(lock_support.is_free(self.lock_path))
            holder.release()
        self.assert_added(self.add_cli())
        self.assert_lock_released()

    def test_left_lock_file_without_holder_lets_it_through(self):
        for content in (b'', b'{"pid":1}\n'):
            with self.subTest(content=content):
                lf.write_registry_text(self.root, COMMENTED)
                self.lock_path.write_bytes(content)
                self.assert_added(self.add_cli())
                self.assertEqual(self.lock_path.read_bytes(), content)
                self.assert_lock_released()

    def test_killed_holder_does_not_block_the_next_run(self):
        original = self.registry_path.read_bytes()
        writer = lock_support.run_holding(_STOP_INSIDE_LOCK, self.root, json.dumps(new_unit('gamma')),
                                          env=child_env(self.root))
        self.assertFalse(lock_support.is_free(self.lock_path))
        self.assertEqual(writer.kill(), -9)
        self.assertEqual(self.registry_path.read_bytes(), original)
        self.assertTrue(self.lock_path.exists())
        self.assert_lock_released()
        self.assert_added(self.add_cli())

    def test_lock_file_shapes_are_refused(self):
        outside = self.root / 'outside.lock'
        other = self.lock_path.with_name('other.lock')

        def symlink():
            outside.write_bytes(b'')
            self.lock_path.symlink_to(outside)

        def dangling():
            self.lock_path.symlink_to(self.root / 'missing.lock')

        def hardlink():
            other.write_bytes(b'')
            os.link(other, self.lock_path)

        for label, make in (('symlink', symlink), ('dangling symlink', dangling), ('hardlink', hardlink),
                            ('directory', self.lock_path.mkdir), ('fifo', lambda: os.mkfifo(self.lock_path))):
            with self.subTest(shape=label):
                make()
                before = self.snapshot()
                self.assert_refused(self.add_cli())
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.leftovers(), [])
                self.assertFalse((self.root / 'missing.lock').exists())
                self.assertEqual([u.name for u in load_hub_registry(self.root).units], ['alpha'])
                for path in (self.lock_path, outside, other):
                    if path.is_dir() and not path.is_symlink():
                        path.rmdir()
                    elif os.path.lexists(path):
                        path.unlink()


class ArchiveRegistrationTests(AddUnitBase):
    def docs(self, value=None, **options):
        data, warnings, code = self.add(value or new_unit(), **options)
        self.assertEqual(code, 0)
        return data

    def test_new_projects_declare_the_archives(self):
        data = self.docs(new_unit(handoff_docs=['CONTEXT.md', 'SESSION_LOG.md']))
        self.assertEqual(data['unit']['handoff_docs'],
                         ['CONTEXT.md', 'SESSION_LOG.md', 'CONTEXT.archive.md', 'SESSION_LOG.archive.md'])
        self.assertIn('SESSION_LOG.archive.md', data['entry'])

    def test_only_for_declared_documents_beside_them_and_once(self):
        data = self.docs(new_unit(handoff_docs=['docs/CONTEXT.md', 'DECISIONS.md', 'docs/CONTEXT.archive.md']))
        self.assertEqual(data['unit']['handoff_docs'],
                         ['docs/CONTEXT.md', 'DECISIONS.md', 'docs/CONTEXT.archive.md'])
        data = self.docs(new_unit('gamma', handoff_docs=[]))
        self.assertEqual(data['unit']['handoff_docs'], [])

    def test_a_denied_archive_is_left_out_not_a_failure(self):
        data, warnings, code = self.add(new_unit(handoff_docs=['CONTEXT.md', 'SESSION_LOG.md'],
                                             do_not_read=['beta/*.archive.md']))
        self.assertEqual(code, 0)
        self.assertEqual(data['unit']['handoff_docs'], ['CONTEXT.md', 'SESSION_LOG.md'])
        self.assertEqual([w['code'] for w in warnings if w['code'] == 'W_ARCHIVE_NOT_DECLARED'],
                         ['W_ARCHIVE_NOT_DECLARED'] * 2, warnings)

    def test_scan_is_quiet_about_an_archive_that_does_not_exist_yet(self):
        self.add(new_unit(handoff_docs=['CONTEXT.md', 'SESSION_LOG.md', 'README.md']), scaffold=True)
        done = run_ops(self.root, 'scan', '--json')
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        missing = [d['path'] for d in json.loads(done.stdout)['data']['drift']
                   if d.get('state') == 'declared_missing' and d['unit'] == 'beta']
        self.assertEqual(missing, ['README.md'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
