"""Synthetic body boundary regression tests; never inspect operational units."""
import datetime
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import layout_fixture as lf
import portfolio_status as portfolio
from ops_runtime_core import PolicyGuard, PolicyBlocked, BoundsExceeded, RegistryInvalid, BodyReadFailure, UnitNotFound, load_hub_registry
from harness_config import load_config
import yaml

CANARY = 'SYNTHETIC_PROTECTED_CANARY'
# Status dates are judged against the real clock, so fixture dates are relative to today.
RECENT = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()


class SafetyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'ops'
        self.layout = lf.prepare_hub(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def unit(self, name, **kw):
        return dict(name=name, primary_path=kw.pop('primary_path', name), purpose='fixture',
                    kind='project', lifecycle='active', sensitivity=kw.pop('sensitivity', 'low'),
                    handoff_docs=kw.pop('handoff_docs', ['CONTEXT.md']), do_not_read=kw.pop('do_not_read', []), **kw)

    def registry(self, units):
        path = self.layout.path('registry')
        path.write_text(yaml.safe_dump(dict(meta=dict(version=1, default_deny=[], kinds=['project'], lifecycles=['active'],
                            sensitivity_levels=['low', 'high']), units=units)))
        return PolicyGuard(self.root, load_hub_registry(self.root))

    def body(self, name, text=CANARY):
        path = self.root / name / 'CONTEXT.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('> 마지막 업데이트: ' + RECENT + '\n## 현재 목표\n' + text)
        return path

    def status(self, **options):
        registry = load_hub_registry(self.root)
        data, warnings, code = portfolio.run(self.root, registry, load_config(self.root), options)
        self.assertEqual(code, 0)
        return data

    def test_global_deny_blocks_status_show_and_context_without_body_open(self):
        self.body('alpha')
        guard = self.registry([self.unit('alpha'), self.unit('other', do_not_read=['alpha/**'])])
        with self.assertRaises(PolicyBlocked):
            guard.context('alpha')
        with patch('ops_runtime_core.os.open', wraps=os.open) as opened:
            payload = self.status(view='list', all=True)
            shown = self.status(view='show', unit='alpha')
        self.assertNotIn(CANARY, str(payload) + str(shown))
        self.assertFalse(any(str(call.args[0]).endswith('CONTEXT.md') for call in opened.call_args_list))
        self.assertIsNone(shown['body']['CONTEXT.md'])
        self.assertIn('body-blocked', [s['code'] for s in shown['signals']])

    def test_root_alias_and_nested_high_blocked(self):
        self.body('protected')
        (self.root / 'alias').symlink_to('protected', target_is_directory=True)
        guard = self.registry([self.unit('alias'), self.unit('protected', sensitivity='high')])
        with self.assertRaises(PolicyBlocked):
            guard.context('alias')
        self.body('parent/private')
        (self.root / 'parent/CONTEXT.md').symlink_to('private/CONTEXT.md')
        guard = self.registry([self.unit('parent'), self.unit('child', primary_path='parent/private', sensitivity='high')])
        with self.assertRaises(PolicyBlocked):
            guard.context('parent')

    def test_other_unit_file_symlink_blocked_but_local_symlink_allowed(self):
        target = self.body('alpha')
        target.rename(target.with_name('actual.md'))
        target.symlink_to('actual.md')
        guard = self.registry([self.unit('alpha')])
        self.assertIn(CANARY, guard.read_text('alpha', 'CONTEXT.md'))
        self.body('beta')
        target.unlink()
        target.symlink_to('../beta/CONTEXT.md')
        guard = self.registry([self.unit('alpha'), self.unit('beta')])
        with self.assertRaises(PolicyBlocked):
            guard.read_text('alpha', 'CONTEXT.md')

    def test_force_high_never_overrides_deny(self):
        self.body('high')
        guard = self.registry([self.unit('high', sensitivity='high', do_not_read=['high/**'])])
        with self.assertRaises(PolicyBlocked):
            guard.read_text('high', 'CONTEXT.md', force_high=True)

    def test_fifo_and_oversize_are_rejected_before_open(self):
        (self.root / 'alpha').mkdir()
        path = self.root / 'alpha/CONTEXT.md'
        os.mkfifo(path)
        guard = self.registry([self.unit('alpha')])
        with patch('ops_runtime_core.os.open', wraps=os.open) as opened:
            with self.assertRaises(PolicyBlocked):
                guard.read_text('alpha', 'CONTEXT.md')
            self.assertFalse(opened.called)
        path.unlink()
        path.write_bytes(b'x' * 200001)
        with self.assertRaises(BoundsExceeded):
            guard.read_text('alpha', 'CONTEXT.md')

    def test_path_swap_after_validation_never_opens_protected_target(self):
        path = self.body('alpha', 'safe')
        protected = self.body('protected')
        guard = self.registry([self.unit('alpha'), self.unit('protected', sensitivity='high')])
        real_open = os.open
        def swap(name, flags, *args, **kwargs):
            if str(name) == 'CONTEXT.md':
                path.unlink()
                path.symlink_to(protected)
            return real_open(name, flags, *args, **kwargs)
        with patch('ops_runtime_core.os.open', side_effect=swap):
            with self.assertRaises(BodyReadFailure):
                guard.read_text('alpha', 'CONTEXT.md')

    def test_unknown_sensitivity_and_schema_fail_closed(self):
        path = self.layout.path('registry')
        self.registry([self.unit('alpha')])
        value = yaml.safe_load(path.read_text())
        value['units'][0]['sensitivity'] = 'hgh'
        path.write_text(yaml.safe_dump(value))
        with self.assertRaises(RegistryInvalid):
            load_hub_registry(self.root)
        value['units'][0]['sensitivity'] = 'low'
        value['meta']['schema_version'] = 999
        path.write_text(yaml.safe_dump(value))
        with self.assertRaises(RegistryInvalid):
            load_hub_registry(self.root)

    def test_alias_deny_and_literal_directory_deny_apply_globally(self):
        self.body('parent/private')
        (self.root / 'alias').symlink_to('parent', target_is_directory=True)
        for deny in ('alias/private/**', 'parent/private'):
            guard = self.registry([self.unit('parent', handoff_docs=['private/CONTEXT.md']),
                self.unit('alias', do_not_read=[deny])])
            with self.subTest(deny=deny), self.assertRaises(PolicyBlocked):
                guard.context('parent')

    def test_directory_swap_and_regular_replacement_do_not_read(self):
        self.body('alpha', 'safe')
        self.body('protected')
        guard = self.registry([self.unit('alpha'), self.unit('protected', sensitivity='high')])
        real_open = os.open
        def swap_directory(name, flags, *args, **kwargs):
            if str(name) == 'alpha':
                (self.root / 'alpha').rename(self.root / 'saved')
                (self.root / 'alpha').symlink_to('protected', target_is_directory=True)
            return real_open(name, flags, *args, **kwargs)
        with patch('ops_runtime_core.os.open', side_effect=swap_directory), \
                patch('ops_runtime_core.os.read', wraps=os.read) as read:
            with self.assertRaises(BodyReadFailure):
                guard.read_text('alpha', 'CONTEXT.md')
            self.assertFalse(read.called)
        (self.root / 'alpha').unlink()
        (self.root / 'saved').rename(self.root / 'alpha')
        def replace_file(name, flags, *args, **kwargs):
            if str(name) == 'CONTEXT.md':
                (self.root / 'alpha/CONTEXT.md').rename(self.root / 'alpha/old.md')
                (self.root / 'alpha/CONTEXT.md').write_text('replacement')
            return real_open(name, flags, *args, **kwargs)
        with patch('ops_runtime_core.os.open', side_effect=replace_file), \
                patch('ops_runtime_core.os.read', wraps=os.read) as read:
            with self.assertRaises(BodyReadFailure):
                guard.read_text('alpha', 'CONTEXT.md')
            self.assertFalse(read.called)

    def test_content_mutation_and_growth_during_read_discard_result(self):
        path = self.body('alpha', 'safe')
        guard = self.registry([self.unit('alpha')])
        real_read = os.read
        calls = []
        def mutate(fd, count):
            if not calls:
                calls.append(1)
                path.write_text(CANARY)
            return real_read(fd, count)
        with patch('ops_runtime_core.os.read', side_effect=mutate):
            with self.assertRaises(BodyReadFailure):
                guard.read_text('alpha', 'CONTEXT.md')
        path.write_text('safe')
        calls.clear()
        def grow(fd, count):
            if not calls:
                calls.append(1)
                path.write_bytes(b'x' * 200001)
            return real_read(fd, count)
        with patch('ops_runtime_core.os.read', side_effect=grow):
            with self.assertRaises(BodyReadFailure):
                guard.read_text('alpha', 'CONTEXT.md')

    def test_missing_file_manifest_and_high_positive_control(self):
        (self.root / 'alpha').mkdir()
        guard = self.registry([self.unit('alpha')])
        self.assertFalse(guard.context('alpha').manifest[0]['exists'])
        self.assertIsNone(guard.read_text('alpha', 'CONTEXT.md'))
        self.body('high', 'explicitly approved synthetic body')
        guard = self.registry([self.unit('high', sensitivity='high')])
        self.assertEqual(guard.context('high').context_status, 'blocked')
        self.assertIn('explicitly approved', guard.read_text('high', 'CONTEXT.md', force_high=True))

    def test_show_requires_exact_name_without_reading_body(self):
        self.body('alpha')
        guard = self.registry([self.unit('alpha')])
        with patch('ops_runtime_core.os.open', wraps=os.open) as opened:
            with self.assertRaises(UnitNotFound):
                guard.read_many('alp', ['CONTEXT.md'])
            self.assertFalse(opened.called)

    def test_registry_fifo_and_unknown_version_fail_closed(self):
        os.mkfifo(self.layout.path('registry'))
        with self.assertRaises(RegistryInvalid):
            load_hub_registry(self.root)

    def test_status_date_and_exact_drift_contracts(self):
        for name in ('a', 'alpha', 'invalid', 'future', 'missing-date'):
            self.body(name, 'safe')
        (self.root / 'invalid/CONTEXT.md').write_text('마지막 업데이트: 2031-99-99')
        (self.root / 'invalid/SESSION_LOG.md').write_text('### ' + RECENT + '\nvalid session')
        (self.root / 'future/CONTEXT.md').write_text('마지막 업데이트: 2999-01-01')
        (self.root / 'missing-date/CONTEXT.md').write_text('no date')
        self.registry([self.unit(n, git={'repo': n == 'alpha'})
                       for n in ('a', 'alpha', 'invalid', 'future', 'missing-date')])
        payload = self.status(view='list', all=True)
        shown = self.status(view='show', unit='alpha')
        rows = {r['name']: r for r in payload['units']}
        codes = lambda n: {s['code'] for s in rows[n]['signals']}
        self.assertNotIn('drift', codes('a'))
        self.assertIn('drift', codes('alpha'))
        self.assertTrue(all(d['unit'] == 'alpha' for d in shown['drift']))
        self.assertIn('invalid-date', codes('invalid'))
        self.assertIn('future-date', codes('future'))
        self.assertIn('missing-date', codes('missing-date'))

    def test_status_read_error_explicit_and_unknown_visible(self):
        self.body('alpha', 'safe')
        self.registry([self.unit('alpha')])
        with patch.object(PolicyGuard, 'read_text', side_effect=BodyReadFailure('synthetic read error')):
            payload = self.status(view='list', all=True)
        self.assertIn('read-error', {s['code'] for s in payload['units'][0]['signals']})

    def test_public_parsers_require_authorized_reader_and_keep_positive_guard_call(self):
        path = self.body('alpha')
        session = path.with_name('SESSION_LOG.md')
        session.write_text('### ' + RECENT + '\n**요약:** ' + CANARY)
        guard = self.registry([self.unit('alpha')])
        for parser, file in ((portfolio.parse_context, path), (portfolio.parse_session_log, session)):
            with self.subTest(parser=parser.__name__), patch('ops_runtime_core.os.open', wraps=os.open) as opened:
                with self.assertRaises(PolicyBlocked):
                    parser(file)
                self.assertFalse(opened.called)
        self.assertEqual(portfolio.parse_context(path, reader=lambda: guard.read_text('alpha', 'CONTEXT.md'))['goal'], CANARY)
        self.assertEqual(portfolio.parse_session_log(session, reader=lambda: guard.read_text('alpha', 'SESSION_LOG.md'))['summary'], CANARY)


if __name__ == '__main__':
    unittest.main(verbosity=2)
