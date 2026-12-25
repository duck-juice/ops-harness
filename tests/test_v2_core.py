"""v2 core acceptance tests on portable synthetic hubs only."""
import copy
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
import unicodedata
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import layout_fixture as lf
from v2_fixture import (CANARY, HARNESS, child_env, create_hub, ledger_rows,
                        run_ops, unit, write_body, write_registry)
from harness_paths import GlobMatcher, case_insensitive_fs, resolved, validate_pattern
from harness_config import DEFAULTS, defaults_for, load_config
from ops_runtime_cli import parse_args, resolve_hub_root
from ops_runtime_core import (BodyReadFailure, BoundsExceeded, ConfigInvalid, MAX_BODY_BYTES,
    PolicyBlocked, PolicyGuard, RegistryInvalid, RoutingProjection, RuntimeFailure,
    StrictRegistryLoader, UnitNotFound, UsageError, load_hub_registry)
import yaml

COMMAND_ARGS = [('bootstrap','--json'), ('context','alpha','--json'), ('read','alpha','AGENTS.md','--json'), ('status','--json'), ('scan','--json'), ('gen-deny','--json'), ('self-check','--json'), ('verify','--json','--project','alpha','--confirmed','synthetic alpha test')]


class CoreBase(unittest.TestCase):
    """Hub fixture and dispatcher helpers shared with test_v2_core_dispatch (no tests here)."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = create_hub(Path(self.temp.name) / 'hub', [unit()])
        self.layout = lf.hub_layout(self.root)
        self.registry_path = self.layout.path('registry')
        self.config_path = self.layout.path('config')
        self.executor_path = self.layout.path('executor')
        for name in ('AGENTS.md', 'CONTEXT.md', 'SESSION_LOG.md'):
            write_body(self.root, 'alpha/' + name, '## 현재 목표\nsafe\n## 다음 할 일\n- [ ] task\n')

    def tearDown(self):
        self.temp.cleanup()

    def load(self):
        return StrictRegistryLoader(self.registry_path, reserved=self.layout.reserved_paths()).load()

    def guard(self, units=None, **kwargs):
        if units is not None:
            write_registry(self.root, units)
        return PolicyGuard(self.root, load_hub_registry(self.root), **kwargs)

    def hub_doc(self, name):
        return self.layout.hub_doc_rel(name)

    def assert_error(self, args, code, exit_code, dispatcher=True):
        r = run_ops(self.root, *args, dispatcher=dispatcher)
        self.assertEqual(r.returncode, exit_code, r.stdout + r.stderr)
        self.assertEqual(r.stderr, '')
        self.assertEqual(r.stdout.count('\n'), 1)
        value = json.loads(r.stdout)
        self.assertEqual(value['error']['code'], code, value)
        self.assertNotIn('warnings', value)
        self.assertNotIn(CANARY, r.stdout + r.stderr)
        if code != 'E_POLICY_BLOCKED':
            self.assertNotIn('data', value)
        return value


class SymlinkLoopTests(CoreBase):
    """A path that runs in a circle leads nowhere, so nothing can be judged by it: blocked on every Python (Path.resolve
    itself stopped failing on it with 3.13)."""

    def assert_blocked(self, guard, name='alpha', path='CONTEXT.md'):
        for ask in (guard.validate_path, guard.read_text):
            with self.assertRaises(PolicyBlocked) as caught:
                ask(name, path)
            self.assertRegex(str(caught.exception), r'^path resolution failed( for unit \S+)?$')

    def link(self, path, target):
        (self.root / path).symlink_to(target)

    def test_a_circle_anywhere_blocks_what_is_judged_by_it(self):
        self.link('self', 'self')
        self.link('there', 'back')
        self.link('back', 'there')
        self.link('into', 'self/deeper')
        for name in ('self', 'there', 'into'):
            with self.subTest(unit=name):  # another project: where it is cannot be told, so no read is safe
                guard = self.guard([unit(), unit(name)])
                self.assert_blocked(guard)
                self.assert_blocked(guard, name)
        with self.subTest('deny alias'):
            write_registry(self.root, [unit()], default_deny=['self/**'])
            self.assert_blocked(PolicyGuard(self.root, load_hub_registry(self.root)))
        self.assert_error(['read', 'alpha', 'CONTEXT.md', '--json'], 'E_POLICY_BLOCKED', 3)

    def test_a_circle_inside_a_project_blocks_that_document(self):
        self.link('alpha/loop.md', 'loop.md')
        self.link('alpha/folder', 'folder')
        guard = self.guard([unit(handoff_docs=['CONTEXT.md', 'loop.md', 'folder/CONTEXT.md'])])
        self.assert_blocked(guard, path='loop.md')
        self.assert_blocked(guard, path='folder/CONTEXT.md')
        self.assertIn('safe', guard.read_text('alpha', 'CONTEXT.md'))

    def test_what_is_only_missing_or_far_is_not_a_circle(self):
        self.link('gone', 'nowhere/at/all')
        for number in range(8):
            self.link('step%d' % number, 'step%d' % (number + 1) if number < 7 else 'alpha')
        guard = self.guard([unit(), unit('gone'), unit('missing')])
        self.assertIn('safe', guard.read_text('alpha', 'CONTEXT.md'))
        self.assertEqual(resolved(self.root / 'step0/CONTEXT.md'), (self.root / 'alpha/CONTEXT.md').resolve())
        self.assertEqual(resolved(self.root / 'gone'), self.root.resolve() / 'nowhere/at/all')


class CoreTests(CoreBase):
    def test_AT01_AT09_high_before_any_filesystem_access(self):
        variants = [([unit(sensitivity='high')], 'alpha'), ([unit('parent', sensitivity='high', handoff_docs=[]), unit(primary_path='PARENT/child')], 'alpha'), ([unit('origin', sensitivity='high', handoff_docs=[]), unit(derived_from='origin')], 'alpha')]
        for units, target in variants:
            with self.subTest(units=units):
                guard = self.guard(units, fs_hook=lambda *args:self.fail('filesystem hook before high gate'))
                with patch('ops_runtime_core.Path.resolve', side_effect=AssertionError('resolve before high gate')), patch('ops_runtime_core.os.open', side_effect=AssertionError('open before high gate')), patch('ops_runtime_core.Path.stat', side_effect=AssertionError('stat before high gate')):
                    result = guard.context(target)
                    self.assertEqual(result.block_reason, 'confirmation_required')
                    with self.assertRaises(PolicyBlocked) as caught:
                        guard.read(target, 'AGENTS.md')
                    self.assertEqual(caught.exception.block_reason, 'confirmation_required')
                self.assertEqual(ledger_rows(self.root), [])

    def test_AT06_exact_byte_names_no_candidates(self):
        write_registry(self.root, [unit(aliases=['alias']),unit('café',handoff_docs=[])])
        for name in ('Alpha','alp',' alpha','alpha ','alias',unicodedata.normalize('NFD','café'),'.',self.layout.probe_name(),'alpha/AGENTS.md'):
            value = self.assert_error(('context',name,'--json'),'E_UNIT_NOT_FOUND',2)
            self.assertNotIn('candidates', str(value))

    def test_AT07_glob_vectors_unit_and_protected_read(self):
        vectors = [('a/**/x','a/x',True),('a/**/x','a/b/x',True),('a/**/x','a/b/c/x',True),('a/**/x','a/xx',False),('a/**/d/**','a/d/f',True),('a/*.ext','a/c.ext',True),('a/*.ext','a/b/c.ext',False),('a/?.md','a/bb.md',False),('a/b','a/b/c',True),('a/b','a/bc',False),('a/**','a',True),('a/*/x','a/b/x/y',True),('**/*.bak','x.bak',True),('**/*.bak','p/q/x.bak',True)]
        for index,(pattern,path,blocked) in enumerate(vectors,1):
            with self.subTest(vector=index):
                self.assertEqual(GlobMatcher([pattern]).matches(path),blocked)
                root = Path(self.temp.name)/('vector'+str(index))
                first,_,rest = path.partition('/')
                target = unit('u',primary_path=first,handoff_docs=[rest] if rest else [],do_not_read=[pattern])
                create_hub(root,[target])
                if rest:
                    write_body(root,path,CANARY)
                    r=run_ops(root,'read','u',rest,'--json')
                    self.assertEqual(r.returncode,3 if blocked else 0,r.stdout+r.stderr)
                    self.assertEqual(CANARY in r.stdout,not blocked)
                    listed=run_ops(root,'context','u','--json')
                    self.assertEqual(listed.returncode,3 if blocked else 0,listed.stdout+listed.stderr)
                    self.assertNotIn(CANARY,listed.stdout+listed.stderr)
                else:
                    (root/first).mkdir()
                    r=run_ops(root,'context','u','--json')
                    self.assertEqual(r.returncode,3,r.stdout+r.stderr)
                    self.assertNotIn(CANARY,r.stdout+r.stderr)
        for pattern in ('*.bak','/etc/**','../x','a/**b','a/[ab]','!a','a/','**','**/**','a/**/**/x','a/{x}','a\\x'):
            with self.subTest(invalid=pattern):
                with self.assertRaises(ValueError): validate_pattern(pattern)
                write_registry(self.root,[unit(do_not_read=[pattern])])
                self.assert_error(('bootstrap','--json'),'E_REGISTRY_INVALID',4)
        for pattern,path,insensitive,expected in [('a/**','A/x',True,True),('A/b/**','a/b/c',True,True),('a/**','A/x',False,False)]:
            self.assertEqual(GlobMatcher([pattern],insensitive).matches(path),expected)

    def test_AT04_AT07_case_normalization_real_fs(self):
        insensitive=case_insensitive_fs(self.root,self.layout.probe_name())
        write_body(self.root,'A/x',CANARY)
        for pattern in ('a/**','A/**'):
            guard=self.guard([unit(primary_path='A',handoff_docs=['x'],do_not_read=[pattern])])
            if insensitive or pattern=='A/**':
                with self.assertRaises(PolicyBlocked): guard.read('alpha','x')
            else:
                self.assertIn(CANARY,guard.read('alpha','x')[0]['content'])
        write_body(self.root,'parent/child/CONTEXT.md',CANARY)
        guard=self.guard([unit('parent',handoff_docs=['CHILD/CONTEXT.md']),unit('child',primary_path='parent/child',handoff_docs=[])])
        if insensitive:
            with self.assertRaises(PolicyBlocked): guard.context('parent')

    def test_AT08_parent_crossing_child_blocked_child_allowed(self):
        write_body(self.root,'parent/child/CONTEXT.md','child safe')
        guard=self.guard([unit('parent',handoff_docs=['child/CONTEXT.md']),unit('child',primary_path='parent/child',handoff_docs=['CONTEXT.md'])])
        with self.assertRaises(PolicyBlocked): guard.context('parent')
        self.assertEqual(guard.context('child').context_status,'available')
        with self.assertRaises(PolicyBlocked): guard.read('child','../CONTEXT.md')

    def test_AT07_V19_resolved_only_deny(self):
        write_body(self.root,'w/u/s.md',CANARY)
        (self.root/'w/v').mkdir()
        (self.root/'w/v/s.md').symlink_to('../u/s.md')
        guard=self.guard([unit('w',handoff_docs=['v/s.md'],do_not_read=['w/u/**/s.md'])])
        self.assertFalse(GlobMatcher(['w/u/**/s.md']).matches('w/v/s.md'))
        self.assertTrue(GlobMatcher(['w/u/**/s.md']).matches('w/u/s.md'))
        with self.assertRaises(PolicyBlocked): guard.read('w','v/s.md')
        self.assert_error(('read','w','v/s.md','--json'),'E_POLICY_BLOCKED',3)

    def test_AT07_V16_V17_case_insensitive_integration(self):
        if not case_insensitive_fs(self.root,self.layout.probe_name()):
            self.skipTest('FS_CONDITION: V16/V17 require a case-insensitive filesystem')
        for pattern,path in [('a/**','A/x'),('A/b/**','a/b/c')]:
            first,_,rest=path.partition('/')
            write_body(self.root,path,CANARY)
            guard=self.guard([unit(primary_path=first,handoff_docs=[rest],do_not_read=[pattern])])
            with self.assertRaises(PolicyBlocked): guard.read('alpha',rest)

    def test_AT07_V18_case_sensitive_integration(self):
        if case_insensitive_fs(self.root,self.layout.probe_name()):
            self.skipTest('FS_CONDITION: V18 requires a case-sensitive filesystem')
        write_body(self.root,'A/x','safe V18 control')
        guard=self.guard([unit(primary_path='A',handoff_docs=['x'],do_not_read=['a/**'])])
        self.assertIn('safe V18',guard.read('alpha','x')[0]['content'])

    def test_AT04_case_variant_condition(self):
        if not case_insensitive_fs(self.root,self.layout.probe_name()):
            self.skipTest('FS_CONDITION: AT04 variant requires a case-insensitive filesystem')
        write_body(self.root,'p/c/CONTEXT.md',CANARY)
        self.guard([unit('p',handoff_docs=['C/CONTEXT.md']),unit('c',primary_path='p/c',handoff_docs=[])])
        self.assert_error(('context','p','--json'),'E_POLICY_BLOCKED',3)
        self.assert_error(('read','p','C/CONTEXT.md','--json'),'E_POLICY_BLOCKED',3)

    def test_AT10_symlink_escape_alias_and_internal_control(self):
        for variation in ('out-unit','out-hub','other-unit','same-realpath','root-escape','in-unit'):
            with self.subTest(variation=variation):
                root=create_hub(Path(self.temp.name)/variation,[unit(handoff_docs=['link.md']),unit('beta',handoff_docs=[])])
                write_body(root,'alpha/actual.md','safe control')
                protected=write_body(root,'beta/secret.md',CANARY)
                outside=write_body(Path(self.temp.name),'outside-'+variation+'/secret.md',CANARY)
                if variation=='same-realpath':
                    shutil.rmtree(root/'alpha')
                    (root/'alpha').symlink_to(root/'beta',target_is_directory=True)
                    (root/'beta/link.md').symlink_to('secret.md')
                elif variation=='root-escape':
                    shutil.rmtree(root/'alpha')
                    (root/'alpha').symlink_to(outside.parent,target_is_directory=True)
                    (outside.parent/'link.md').symlink_to('secret.md')
                else:
                    target={'in-unit':'actual.md','out-unit':str(protected),'out-hub':str(outside),'other-unit':'../beta/secret.md'}[variation]
                    (root/'alpha/link.md').symlink_to(target)
                for args in [('context','alpha','--json'),('read','alpha','link.md','--json')]:
                    r=run_ops(root,*args)
                    self.assertEqual(r.returncode,0 if variation=='in-unit' else 3,r.stdout+r.stderr)
                    self.assertNotIn(CANARY,r.stdout+r.stderr)

    def test_AT11_special_files_nonblocking(self):
        for kind in ('fifo','directory','loop','socket'):
            with self.subTest(kind=kind):
                root=create_hub(Path(self.temp.name)/kind,[unit(handoff_docs=['special'])])
                (root/'alpha').mkdir()
                path=root/'alpha/special'
                sock=None
                if kind=='fifo': os.mkfifo(path)
                elif kind=='directory': path.mkdir()
                elif kind=='loop': path.symlink_to('special')
                else:
                    import socket
                    sock=socket.socket(socket.AF_UNIX)
                    sock.bind(str(path))
                try:
                    for args in [('context','alpha','--json'),('read','alpha','special','--json')]:
                        r=run_ops(root,*args)
                        self.assertEqual(r.returncode,3,r.stdout+r.stderr)
                        self.assertNotIn('content',json.loads(r.stdout).get('data',{}))
                finally:
                    if sock: sock.close()

    def test_AT12_swap_after_validation_and_mutation_after_first_read(self):
        path=self.root/'alpha/AGENTS.md'
        protected=write_body(self.root,'beta/secret.md',CANARY)
        def swap(target):
            target.unlink()
            target.symlink_to(protected)
        guard=self.guard([unit(),unit('beta',sensitivity='high',handoff_docs=[])],after_validate=swap)
        with self.assertRaises(BodyReadFailure): guard.read('alpha','AGENTS.md')
        path.unlink()
        path.write_text('safe initial')
        def mutate(target): target.write_text(CANARY)
        guard=self.guard(after_first_read=mutate)
        with self.assertRaises(BodyReadFailure): guard.read('alpha','AGENTS.md')
        path.write_text('safe initial')
        def grow(target): target.write_bytes(b'x'*(MAX_BODY_BYTES+1))
        guard=self.guard(after_first_read=grow)
        with self.assertRaises(BodyReadFailure): guard.read('alpha','AGENTS.md')

    def test_AT22_AT23_AT24_listing_limit_missing_root_and_whole_block(self):
        big=write_body(self.root,'alpha/big.md','x'*(MAX_BODY_BYTES+1))
        guard=self.guard([unit(handoff_docs=['AGENTS.md','big.md'])])
        result=guard.context('alpha')
        self.assertEqual([i['over_limit'] for i in result.manifest],[False,True])
        with self.assertRaises(BoundsExceeded): guard.read('alpha','big.md')
        guard=self.guard([unit(primary_path='missing',handoff_docs=['absent.md'])])
        result=guard.context('alpha')
        self.assertEqual(result.context_status,'missing_root')
        self.assertIsNone(result.unit_root)
        self.assertEqual([w['code'] for w in result.warnings],['W_MISSING_ROOT'])
        guard=self.guard([unit(primary_path='missing',handoff_docs=['absent.md'],do_not_read=['missing/absent.md'])])
        with self.assertRaises(PolicyBlocked): guard.context('alpha')
        write_registry(self.root,[unit(handoff_docs=['AGENTS.md','CONTEXT.md'],do_not_read=['alpha/CONTEXT.md'])])
        value=self.assert_error(('context','alpha','--json'),'E_POLICY_BLOCKED',3)
        self.assertEqual(value['data']['handoff_manifest'],[])
        self.assertNotIn('unit_root',value['data'])

    def test_AT26_AT27_default_deny_and_declared_read_only(self):
        write_body(self.root,'alpha/private/secret.md',CANARY)
        write_registry(self.root,[unit(handoff_docs=['AGENTS.md','private/secret.md'])],default_deny=['alpha/private/**'])
        guard=self.guard()
        with self.assertRaises(PolicyBlocked): guard.read('alpha','private/secret.md')
        with self.assertRaises(PolicyBlocked): guard.context('alpha')
        self.assertIn('safe',guard.read('alpha','AGENTS.md')[0]['content'])
        for path in ('undeclared.md','../beta/x','/absolute','./AGENTS.md','AGENTS.md/'):
            with patch('ops_runtime_core.os.open',side_effect=AssertionError('undeclared read opened')):
                with self.assertRaises(PolicyBlocked): guard.read('alpha',path)
        write_registry(self.root,[unit(primary_path='backups/a')],default_deny=['backups'])
        with self.assertRaises(RegistryInvalid): self.load()

    def test_AT31_root_dispatch_dependency_and_usage_precedence(self):
        for root in ('relative',str(Path(self.temp.name)/'empty')):
            r=run_ops(self.root,'bootstrap','--json',env_overrides={'OPS_HUB_ROOT':root})
            self.assertEqual(r.returncode,4,r.stdout+r.stderr)
            self.assertEqual(json.loads(r.stdout)['error']['code'],'E_REGISTRY_INVALID')
            r=run_ops(self.root,'context','--bogus',env_overrides={'OPS_HUB_ROOT':root})
            self.assertEqual(r.returncode,2,r.stdout+r.stderr)
        self.executor_path.write_text('/missing/python\n')
        self.assert_error(('bootstrap','--json'),'E_INTERNAL',70)
        self.assert_error(('nonsense','--json'),'E_USAGE',2)
        stub=write_body(self.root,'stub','#!/bin/sh\nexit 1\n')
        stub.chmod(0o755)
        self.executor_path.write_text('stub\n')
        self.assert_error(('bootstrap','--json'),'E_INTERNAL',70)
        self.executor_path.write_text(sys.executable+'\nextra\n')
        self.assert_error(('bootstrap','--json'),'E_INTERNAL',70)
        self.executor_path.write_text(sys.executable+'\n\n')
        self.assert_error(('bootstrap','--json'),'E_INTERNAL',70)

    def test_AT35_AT37_derived_protection_restrictions_and_instructions(self):
        write_body(self.root,'cp/x/secret.md',CANARY)
        origin=unit('origin',handoff_docs=[],do_not_read=['origin/**/secret.md'],restrictions=['r1'],instructions='external')
        cp=unit('cp',derived_from='origin',handoff_docs=['x/secret.md'],restrictions=['r1','r2'])
        guard=self.guard([origin,cp])
        with self.assertRaises(PolicyBlocked): guard.context('cp')
        with self.assertRaises(PolicyBlocked): guard.read('cp','x/secret.md')
        cp['handoff_docs']=[]
        result=self.guard([origin,cp]).context('cp')
        self.assertEqual(list(result.restrictions),['r1','r2'])
        self.assertEqual(result.instructions,'external')
        for bad in (unit('self',derived_from='self'),unit('missing',derived_from='absent')):
            write_registry(self.root,[bad])
            with self.assertRaises(RegistryInvalid): self.load()
        write_registry(self.root,[origin,unit('cp',derived_from='origin',handoff_docs=[]),unit('cpcp',derived_from='cp',handoff_docs=[])])
        with self.assertRaises(RegistryInvalid): self.load()
        write_registry(self.root,[origin,unit('cp',derived_from='origin')])
        with self.assertRaises(RegistryInvalid): self.load()
        parent=unit('parent',sensitivity='high',handoff_docs=[])
        original=unit('original',primary_path='parent/original',handoff_docs=[])
        hc=unit('hc',derived_from='original',handoff_docs=[])
        child=unit('hc-sub',primary_path='hc/sub',handoff_docs=[])
        guard=self.guard([parent,original,hc,child])
        self.assertEqual(guard.context('hc').block_reason,'confirmation_required')
        self.assertEqual(guard.context('hc-sub').block_reason,'confirmation_required')
        self.assertEqual(guard.registry.unit('hc').projection()['applied_sensitivity'],'high')
        bootstrap=json.loads(run_ops(self.root,'bootstrap','--json').stdout)
        self.assertEqual(next(u for u in bootstrap['data']['units'] if u['name']=='hc')['applied_sensitivity'],'high')

    def test_derived_deny_prefix_case_and_unicode_cannot_weaken_copy(self):
        origin=unit('origin',primary_path='café',handoff_docs=[],do_not_read=['CAFE\u0301/**/secret.md'])
        cp=unit('cp',derived_from='origin',handoff_docs=['secret.md'])
        write_body(self.root,'cp/secret.md',CANARY)
        guard=self.guard([origin,cp])
        self.assertIn('cp/**/secret.md',guard.registry.effective_denies)
        with self.assertRaises(PolicyBlocked): guard.read('cp','secret.md')

    def test_AT36_high_confirmation_ledger_once_and_fail_closed(self):
        guard=self.guard([unit(sensitivity='high')])
        self.assertEqual(guard.context('alpha','alpha context metadata').context_status,'available')
        data,warnings=guard.read('alpha','AGENTS.md','alpha read handoff')
        self.assertEqual(warnings[0]['code'],'W_HIGH_CONFIRMED')
        self.assertIn('safe',data['content'])
        rows=ledger_rows(self.root)
        self.assertEqual([(r['command'],r['paths']) for r in rows],[('context',[]),('read',['AGENTS.md'])])
        self.assertTrue(all(set(r)=={'ts','command','unit','paths','reason'} for r in rows))
        write_registry(self.root,[unit(sensitivity='high',do_not_read=['alpha/CONTEXT.md'])])
        guard=self.guard()
        with self.assertRaises(PolicyBlocked): guard.read('alpha','CONTEXT.md','alpha read')
        self.assertEqual(len(ledger_rows(self.root)),2)
        with patch.object(guard,'_ledger',side_effect=RuntimeFailure('unwritable')),patch('ops_runtime_core.os.read',side_effect=AssertionError('body read before ledger')):
            with self.assertRaises(RuntimeFailure): guard.read('alpha','AGENTS.md','alpha read')
        for reason in ('',' '*3,'x'*201):
            with self.assertRaises(UsageError): guard.context('alpha',reason)
        self.guard([unit()])
        self.assert_error(('context','alpha','--json','--confirm-high','alpha read'),'E_USAGE',2)
        self.assert_error(('bootstrap','--json','--confirm-high','alpha read'),'E_USAGE',2)

    def test_high_ledger_actual_io_failure_and_zero_readable_batch(self):
        guard=self.guard([unit(sensitivity='high',do_not_read=['alpha/CONTEXT.md','alpha/SESSION_LOG.md'])])
        result,warnings=guard.read_many('alpha',['CONTEXT.md','SESSION_LOG.md'],'alpha show')
        self.assertTrue(all(isinstance(v,PolicyBlocked) for v in result.values()))
        self.assertEqual(warnings,[])
        self.assertEqual(ledger_rows(self.root),[])
        ledger=lf.output_path(self.root,'high_confirm')
        ledger.mkdir(parents=True)
        with patch.object(guard,'_read_prevalidated',side_effect=AssertionError('body before ledger failure')):
            with self.assertRaises(RuntimeFailure) as caught: guard.read('alpha','AGENTS.md','alpha read')
        self.assertEqual(caught.exception.exit_code,70)
        value=self.assert_error(('read','alpha','AGENTS.md','--json','--confirm-high','alpha read'),'E_INTERNAL',70)
        self.assertNotIn('content',str(value))

    def test_AT28_batch_confirmation_one_record_only_allowed_paths(self):
        guard=self.guard([unit(sensitivity='high',do_not_read=['alpha/SESSION_LOG.md'])])
        result,warnings=guard.read_many('alpha',['CONTEXT.md','SESSION_LOG.md'],'alpha status show')
        self.assertIn('safe',result['CONTEXT.md'])
        self.assertIsInstance(result['SESSION_LOG.md'],PolicyBlocked)
        self.assertEqual(ledger_rows(self.root)[0]['paths'],['CONTEXT.md'])
        self.assertEqual(len(ledger_rows(self.root)),1)
        with patch.object(guard,'_ledger',side_effect=RuntimeFailure('unwritable')),patch.object(guard,'_read_prevalidated',side_effect=AssertionError('read before ledger')):
            with self.assertRaises(RuntimeFailure): guard.read_many('alpha',['CONTEXT.md'],'alpha show')

    def test_AT39_projection_order_no_fs_and_raw_revision(self):
        units=[unit(keywords=[]),unit('high',sensitivity='high',handoff_docs=[]),unit('café',handoff_docs=[])]
        raw=write_registry(self.root,units)
        loaded=self.load()
        with patch('ops_runtime_core.Path.stat',side_effect=AssertionError('projection FS')),patch('ops_runtime_core.os.open',side_effect=AssertionError('projection open')):
            projected=RoutingProjection.units(loaded)
        self.assertEqual([list(u) for u in projected],[['name','purpose','kind','lifecycle','sensitivity','keywords'],['name','purpose','kind','lifecycle','sensitivity'],['name','purpose','kind','lifecycle','sensitivity']])
        self.assertEqual(loaded.revision,'sha256:'+hashlib.sha256(raw).hexdigest())
        before=run_ops(self.root,'bootstrap','--json').stdout
        shutil.rmtree(self.root/'alpha')
        self.assertEqual(run_ops(self.root,'bootstrap','--json').stdout,before)

    def test_AT42_bootstrap_bound_is_independent_of_context(self):
        # Six long names pass the bootstrap cap together; each stays under Linux's 128 KiB limit for one argument.
        names=[letter*(90*1024) for letter in 'abcdef']
        write_registry(self.root,[unit(name=name,primary_path='alpha/'+name[0]) for name in names])
        self.assert_error(('bootstrap','--json'),'E_BOUNDS_EXCEEDED',5)
        r=run_ops(self.root,'context',names[0],'--json')
        self.assertEqual(r.returncode,0,r.stdout[:200]+r.stderr)

    def test_AT43_write_preflight_uses_frozen_registry_revision(self):
        loaded=self.load()
        loaded.assert_unchanged()
        self.registry_path.write_bytes(self.registry_path.read_bytes()+b'\n')
        with self.assertRaises(RuntimeFailure) as caught: loaded.assert_unchanged()
        self.assertEqual(caught.exception.exit_code,70)
        self.assertEqual(caught.exception.revision,loaded.revision)

    def test_AT44_section_fenced_content_and_missing(self):
        write_body(self.root,'alpha/CONTEXT.md','## 다른 섹션\nold\n## 다음 할 일\n- [ ] next\n```md\n## code heading\n```\n## 끝\nhidden\n')
        guard=self.guard()
        data,_=guard.read('alpha','CONTEXT.md',section='다음 할 일')
        self.assertEqual(data['content'],'## 다음 할 일\n- [ ] next\n```md\n## code heading\n```\n')
        self.assert_error(('read','alpha','CONTEXT.md','--json','--section','missing'),'E_BODY_READ_ERROR',3)

    def test_strict_utf8_and_no_partial_output(self):
        (self.root/'alpha/AGENTS.md').write_bytes(b'safe-prefix\xff'+CANARY.encode())
        self.assert_error(('read','alpha','AGENTS.md','--json'),'E_BODY_READ_ERROR',3)

    def test_AT48_config_closed_defaults_and_core_commands_ignore_it(self):
        defaults=defaults_for(self.layout)
        self.assertEqual(load_config(self.root),defaults)
        self.assertEqual(defaults['policy']['required_tokens']['P7'],[self.layout.rel('hub_handoff_dir')+'/'])
        self.assertEqual({k:v for k,v in defaults.items() if k!='policy'},{k:v for k,v in DEFAULTS.items() if k!='policy'})
        path=self.config_path
        for raw in ('oops: 1','version: true','observe:\n  high_dirty: 1','handoff:\n  labels:\n    bad: x','version: 1\nversion: 1','observe: &a {}','verify: {projects: {alpha: []}}'):
            path.write_text(raw)
            with self.assertRaises(ConfigInvalid): load_config(self.root)
            for args in (('status','--json'),('self-check','--json')):
                self.assert_error(args,'E_CONFIG_INVALID',4)
            for args in (('bootstrap','--json'),('context','alpha','--json'),('read','alpha','AGENTS.md','--json')):
                r=run_ops(self.root,*args)
                self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        path.write_text('observe:\n  high_dirty: true\n')
        self.assertTrue(load_config(self.root)['observe']['high_dirty'])
        self.assertEqual(load_config(self.root)['stale_days'],defaults['stale_days'])

    def test_error_order_usage_registry_bounds_config_unit_confirmation(self):
        self.registry_path.write_text('bad: true')
        self.assert_error(('bootstrap','--json','--unknown'),'E_USAGE',2)
        self.assert_error(('context','absent','--json','--confirm-high',''),'E_REGISTRY_INVALID',4)
        write_registry(self.root,[unit()])
        self.config_path.write_text('unknown: true')
        self.assert_error(('status','show','absent','--json'),'E_CONFIG_INVALID',4)
        self.assert_error(('context','absent','--json','--confirm-high',''),'E_UNIT_NOT_FOUND',2)
        self.assert_error(('context','alpha','--json','--confirm-high',''),'E_USAGE',2)

    def test_closed_optional_fields_and_scalar_exact_types(self):
        invalid={'git':[{}], 'state_path':False, 'needs_review':1, 'owner':[], 'audience':'owner', 'aliases':False, 'derived_from':None, 'judgment_ref':'D-0001', 'restrictions':'r', 'instructions':False, 'keywords':None, 'handoff_docs':{}, 'do_not_read':None}
        for field,value in invalid.items():
            with self.subTest(field=field):
                write_registry(self.root,[unit(**{field:value})])
                with self.assertRaises(RegistryInvalid): self.load()
        for meta in ({'version':True},{'version':'1'},{'version':2},{'observe_platform':1},{'updated':'2031-02-30'},{'updated':20311030},{'scan_boundary':{'include':['a/**'],'exclude':[]}},{'scan_boundary':{'include':['a/*'],'exclude':['a/*']}}):
            with self.subTest(meta=meta):
                write_registry(self.root,[unit()],**meta)
                with self.assertRaises(RegistryInvalid): self.load()
        # Paths retain literal colons outside a drive prefix; quoted scalar words are strings.
        write_registry(self.root,[unit(purpose='yes',handoff_docs=['dir/a:b.md'])],scan_boundary={'include':['*','alpha/*'],'exclude':['tmp']},updated='2031-10-30')
        self.assertEqual(self.load().units[0].purpose,'yes')

    def test_parser_order_unknowns_and_direct_dependency_failure(self):
        self.assertEqual(parse_args(['verify','--json','--core'])[1]['mode'],'core')
        self.assertEqual(parse_args(['verify','--json','--all'])[1]['mode'],'all')
        for args in (['verify','--core','--all'],['verify','--core','--env-contract']):
            with self.assertRaises(UsageError): parse_args(args)
            self.assert_error(tuple(args),'E_USAGE',2)
        for args in ([],['health'],['--status'],['bootstrap'],['context','--json','alpha'],['context','alpha','--confirm-high','x','--json'],['status','--all','--json'],['status','--json','--confirm-high','x'],['verify','--project','alpha'],['verify','--env-contract','--scan','--confirmed','x'],['verify','--confirmed','x'],['read','alpha','AGENTS.md','--json','--after-validate','x']):
            with self.subTest(args=args):
                with self.assertRaises(UsageError): parse_args(args)
                self.assert_error(tuple(args),'E_USAGE',2)
        import subprocess
        r=subprocess.run([sys.executable,'-B','-S',str(HARNESS/'lib/ops_runtime_cli.py'),'bootstrap','--json'],capture_output=True,text=True)
        self.assertEqual(r.returncode,70,r.stdout+r.stderr)
        self.assertEqual(json.loads(r.stdout)['error']['code'],'E_INTERNAL')
        self.assertEqual(r.stderr,'')

    def test_verify_nonregistry_modes_omit_revision_and_never_open_registry(self):
        import io
        import contextlib
        import ops_runtime_cli as cli
        import harness_verify as verifier
        self.registry_path.write_text('invalid registry: [')
        self.config_path.write_text('invalid config: [')
        real_open=os.open
        def reject_registry(name,*args,**kwargs):
            if str(name)=='registry.yaml' or str(name)==str(self.registry_path):
                self.fail('non-registry verify opened registry')
            return real_open(name,*args,**kwargs)
        with patch.dict(os.environ,{'OPS_HUB_ROOT':str(self.root)}),patch('ops_runtime_core.os.open',side_effect=reject_registry),patch.object(cli,'StrictRegistryLoader',side_effect=AssertionError('registry loader in isolated verify')):
            for flags in ([],['--core'],['--all']):
                with contextlib.redirect_stdout(io.StringIO()) as output,patch.object(verifier,'core',return_value=({'mode':'core','results':[]},[],0)) as core,patch.object(cli,'resolve_hub_root',side_effect=AssertionError('core root discovery')):
                    code=cli.main(['verify','--json']+flags)
                value=json.loads(output.getvalue())
                self.assertEqual(code,0,value)
                self.assertEqual(core.call_count,1)
                self.assertNotIn('registry_revision',value)
                self.assertEqual(value['data']['mode'],'all' if flags==['--all'] else 'core')
                self.assertEqual(output.getvalue().count('\n'),1)
            self.config_path.write_text('version: 1')
            tokens=[token for values in defaults_for(self.layout)['policy']['required_tokens'].values() for token in values]
            write_body(self.root,'AGENTS.good.md','\n'.join(tokens))
            with contextlib.redirect_stdout(io.StringIO()) as output,patch.object(verifier,'run',return_value=({'mode':'env-contract','results':[]},[],0)):
                code=cli.main(['verify','--json','--env-contract'])
            value=json.loads(output.getvalue())
            self.assertEqual(code,0,value)
            self.assertNotIn('registry_revision',value)
            self.assertEqual(value['data']['mode'],'env-contract')
            self.config_path.write_text('invalid: 1')
            with contextlib.redirect_stdout(io.StringIO()) as output:
                code=cli.main(['verify','--json','--env-contract'])
            value=json.loads(output.getvalue())
            self.assertEqual(code,4,value)
            self.assertEqual(value['error']['code'],'E_CONFIG_INVALID')
            self.assertNotIn('registry_revision',value)

    def test_verify_project_scan_keep_exact_revision_and_failure_envelopes(self):
        raw=self.registry_path.read_bytes()
        expected='sha256:'+hashlib.sha256(raw).hexdigest()
        self.config_path.write_text(yaml.safe_dump({'verify':{'projects':{'alpha':[sys.executable,'-c','pass']}}}))
        for args in [('verify','--json','--project','alpha','--confirmed','alpha fixture test'),('verify','--json','--scan','--confirmed','hub fixture scan')]:
            r=run_ops(self.root,*args)
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            value=json.loads(r.stdout)
            self.assertEqual(value['registry_revision'],expected)
            self.assertIn('data',value)
        write_registry(self.root,[unit(sensitivity='high')])
        value=self.assert_error(('verify','--json','--project','alpha','--confirmed','alpha fixture test'),'E_POLICY_BLOCKED',3)
        self.assertEqual(value['data']['unit']['name'],'alpha')
        self.assertEqual(value['data']['block_reason'],'policy_blocked')
        self.assertEqual(value['registry_revision'],'sha256:'+hashlib.sha256(self.registry_path.read_bytes()).hexdigest())

    def test_shared_writer_target_resolution_and_lock_revalidation(self):
        guard=self.guard([unit(),unit('child',primary_path='alpha/child',handoff_docs=[])])
        target=guard.resolve_handoff_target(self.root/'alpha/CONTEXT.md',expected_unit='alpha')
        self.assertEqual(target.unit.name,'alpha')
        self.assertEqual(target.resolved_path,self.root.resolve()/'alpha/CONTEXT.md')
        self.assertTrue(target.exists)
        fresh=guard.validate_write_path('alpha','new.md')
        self.assertFalse(fresh.exists)
        self.assertFalse((self.root/'alpha/new.md').exists())
        with self.assertRaises(PolicyBlocked): guard.validate_write_path('alpha','child/new.md')
        with self.assertRaises(PolicyBlocked): guard.resolve_handoff_target(self.root/'unregistered/new.md')
        with self.assertRaises(PolicyBlocked): guard.resolve_handoff_target(Path(self.temp.name)/'outside.md')
        for name in ('CONTEXT.md','DECISIONS.md','SESSION_LOG.md','CONTEXT.archive.md','DECISIONS.archive.md','SESSION_LOG.archive.md','CONTEXT-archive.md','SESSION_LOG-archive-2031.md'):
            target=guard.resolve_handoff_target(self.root/self.hub_doc(name))
            self.assertTrue(target.hub)
            self.assertIsNone(target.unit)
        for name in ('registry.yaml','AGENTS.md','config.yaml'):
            with self.assertRaises(PolicyBlocked): guard.resolve_handoff_target(self.root/self.hub_doc(name))
        for key in ('registry','config','executor'):
            with self.assertRaises(PolicyBlocked): guard.resolve_handoff_target(self.layout.path(key))
        fifo=self.root/'alpha/fifo'
        os.mkfifo(fifo)
        with self.assertRaises(PolicyBlocked): guard.validate_write_path('alpha','fifo')
        outside=write_body(Path(self.temp.name),'outside.md',CANARY)
        path=self.root/'alpha/CONTEXT.md'
        path.unlink()
        path.symlink_to(outside)
        with self.assertRaises(PolicyBlocked): guard.resolve_handoff_target(path)
        guard=self.guard([unit(sensitivity='high')],fs_hook=lambda *args:self.fail('high writer FS'))
        with self.assertRaises(PolicyBlocked) as caught: guard.resolve_handoff_target(path)
        self.assertEqual(caught.exception.block_reason,'policy_blocked')
        self.assertEqual(ledger_rows(self.root),[])

    def test_writer_resolved_deepest_ownership_and_os_root_alias(self):
        write_body(self.root,'alpha/child/src/CONTEXT.md','child body')
        (self.root/'alias').symlink_to('alpha/child/src',target_is_directory=True)
        guard=self.guard([unit(),unit('child',primary_path='alpha/child',handoff_docs=[])])
        target=guard.resolve_handoff_target(self.root/'alias/CONTEXT.md')
        self.assertEqual(target.unit.name,'child')
        self.assertEqual(target.relative_path,'src/CONTEXT.md')
        with self.assertRaises(PolicyBlocked): guard.resolve_handoff_target(self.root/'alias/CONTEXT.md',expected_unit='alpha')
        # Simulate the OS lexical/canonical root pair without depending on /var.
        lexical=Path(self.temp.name)/'root-alias'
        lexical.symlink_to(self.root,target_is_directory=True)
        alias_guard=PolicyGuard(lexical,guard.registry)
        target=alias_guard.resolve_handoff_target(self.root/'alpha/child/src/CONTEXT.md')
        self.assertEqual(target.unit.name,'child')
        self.assertTrue(alias_guard.resolve_handoff_target(self.root/self.hub_doc('CONTEXT.md')).hub)
        guard=self.guard([unit(do_not_read=['alias/**']),unit('child',primary_path='alpha/child',handoff_docs=[])])
        with self.assertRaises(PolicyBlocked): guard.resolve_handoff_target(self.root/'alias/CONTEXT.md')
        write_body(self.root,'beta/CONTEXT.md','beta body')
        (self.root/'beta/link.md').symlink_to('../alpha/child/src/CONTEXT.md')
        guard=self.guard([unit(),unit('child',primary_path='alpha/child',handoff_docs=[]),unit('beta')])
        with self.assertRaises(PolicyBlocked): guard.resolve_handoff_target(self.root/'beta/link.md')

    def test_hub_guarded_reader_exact_list_policy_bytes_and_denies(self):
        guard=self.guard()
        context=self.hub_doc('CONTEXT.md')
        handoff=write_body(self.root,context,'hub safe text')
        write_body(self.root,self.hub_doc('DECISIONS.archive.md'),'archive safe text')
        policy=write_body(self.root,'AGENTS.md','root policy safe')
        self.assertEqual(guard.read_hub(context),'hub safe text')
        self.assertEqual(guard.read_hub(self.hub_doc('DECISIONS.archive.md')),'archive safe text')
        self.assertEqual(guard.read_hub_bytes('AGENTS.md',policy=True),policy.read_bytes())
        self.assertIsNone(guard.read_hub(self.hub_doc('SESSION_LOG.archive.md')))
        for path,mode in [('AGENTS.md',False),(self.hub_doc('registry.yaml'),False),(self.layout.rel('registry'),False),(self.layout.rel('config'),False),('alpha/CONTEXT.md',False),('../AGENTS.md',True),(context,True)]:
            with self.subTest(path=path),self.assertRaises(PolicyBlocked): guard.read_hub(path,policy=mode)
        write_registry(self.root,[unit()],default_deny=[context])
        guard=self.guard()
        with self.assertRaises(PolicyBlocked): guard.read_hub(context)
        with self.assertRaises(PolicyBlocked): guard.resolve_handoff_target(handoff)

    def test_hub_reader_and_writer_reject_file_and_directory_symlinks(self):
        guard=self.guard()
        protected=write_body(Path(self.temp.name),'protected/secret.md',CANARY)
        for filename,policy in [(self.hub_doc('CONTEXT.md'),False),('AGENTS.md',True)]:
            path=self.root/filename
            path.symlink_to(protected)
            with patch('ops_runtime_core.os.open',side_effect=AssertionError('protected body open')):
                with self.assertRaises(PolicyBlocked): guard.read_hub_bytes(filename,policy=policy)
                if not policy:
                    with self.assertRaises(PolicyBlocked): guard.resolve_handoff_target(path)
            path.unlink()
        harness=self.layout.path('hub_handoff_dir')
        harness.rename(self.root/'saved-harness')
        harness.symlink_to(protected.parent,target_is_directory=True)
        with patch('ops_runtime_core.os.open',side_effect=AssertionError('symlink harness body open')):
            with self.assertRaises(PolicyBlocked): guard.read_hub(self.hub_doc('CONTEXT.md'))
            with self.assertRaises(PolicyBlocked): guard.resolve_handoff_target(harness/'CONTEXT.md')

    def test_hub_reader_fd_race_decode_and_size_use_common_engine(self):
        context=self.hub_doc('CONTEXT.md')
        path=write_body(self.root,context,'hub safe')
        protected=write_body(Path(self.temp.name),'protected.md',CANARY)
        def swap(target):
            target.unlink()
            target.symlink_to(protected)
        guard=self.guard(after_validate=swap)
        with self.assertRaises(BodyReadFailure): guard.read_hub(context)
        path.unlink()
        path.write_bytes(b'safe-prefix'+bytes([255]))
        with self.assertRaises(BodyReadFailure): self.guard().read_hub(context)
        path.write_bytes(b'x'*(MAX_BODY_BYTES+1))
        with self.assertRaises(BoundsExceeded): self.guard().read_hub_bytes(context)
        path.unlink()
        os.mkfifo(path)
        guard=self.guard()
        with patch('ops_runtime_core.os.open',side_effect=AssertionError('FIFO body open')):
            with self.assertRaises(PolicyBlocked): guard.read_hub(context)

    def test_policy_pointer_exact_allowlist_no_units_or_symlink_components(self):
        path=write_body(self.root,'policy/CLAUDE.md','safe pointer')
        guard=self.guard()
        with self.assertRaises(PolicyBlocked): guard.read_hub('policy/CLAUDE.md',policy=True)
        self.assertEqual(guard.read_hub('policy/CLAUDE.md',policy=True,policy_paths=['policy/CLAUDE.md']),'safe pointer')
        with self.assertRaises(PolicyBlocked): guard.read_hub('alpha/CONTEXT.md',policy=True,policy_paths=['alpha/CONTEXT.md'])
        with self.assertRaises(PolicyBlocked): guard.read_hub('policy/CLAUDE.md',policy=True,policy_paths=['../policy/CLAUDE.md'])
        path.unlink()
        path.symlink_to('../alpha/CONTEXT.md')
        with self.assertRaises(PolicyBlocked): guard.read_hub('policy/CLAUDE.md',policy=True,policy_paths=['policy/CLAUDE.md'])
        path.unlink()
        (self.root/'policy').rmdir()
        (self.root/'policy').symlink_to('alpha',target_is_directory=True)
        with self.assertRaises(PolicyBlocked): guard.read_hub('policy/CONTEXT.md',policy=True,policy_paths=['policy/CONTEXT.md'])
        (self.root/'policy').unlink()
        write_body(self.root,'policy/CLAUDE.md','safe')
        write_registry(self.root,[unit()],default_deny=['policy/**'])
        with self.assertRaises(PolicyBlocked): self.guard().read_hub('policy/CLAUDE.md',policy=True,policy_paths=['policy/CLAUDE.md'])

    def test_real_dispatch_core_modes_without_registry_or_root_lookup(self):
        # Exercise the real shell/Python parser with an isolated engine stub. The
        # actual full engine is executed once separately by the integration runner.
        import subprocess
        base=Path(self.temp.name)/'registry-free'
        # The executor comes from the layout at the core's parent; no registry exists anywhere.
        layout=lf.prepare_hub(base)
        copied=base/'harness'
        (copied/'bin').mkdir(parents=True)
        (copied/'lib').mkdir()
        shutil.copy2(HARNESS/'bin/ops',copied/'bin/ops')
        for name in ('find-python.sh','layout.sh','layout.defaults','ops_runtime_cli.py','ops_runtime_core.py','registry_schema.py','harness_paths.py','harness_config.py','harness_layout.py'):
            shutil.copy2(HARNESS/'lib'/name,copied/'lib'/name)
        (copied/'lib/harness_verify.py').write_text("def run(root,registry,config,options):\n assert registry is None and config is None\n return {'mode':options['mode'],'results':[]},[],0\n")
        for flags in ([],['--core'],['--all']):
            env=child_env(env_overrides={'OPS_HUB_ROOT':'relative-must-not-be-consulted'})
            r=subprocess.run(['bash',str(copied/'bin/ops'),'verify','--json']+flags,env=env,capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            value=json.loads(r.stdout)
            self.assertNotIn('registry_revision',value)
            self.assertEqual(value['data']['mode'],'all' if flags==['--all'] else 'core')
        self.assertFalse(layout.path('registry').exists())
        self.assertEqual([p for p in base.rglob('*') if p.name in ('registry.yaml','__pycache__')],[])
        layout.path('executor').unlink()
        r=subprocess.run(['bash',str(copied/'bin/ops'),'verify','--json'],env=env,capture_output=True,text=True)
        self.assertEqual(r.returncode,70,r.stdout+r.stderr)
        self.assertEqual(json.loads(r.stdout)['error']['code'],'E_INTERNAL')

    def test_policy_hardlink_static_and_fd_link_count_changes(self):
        from ops_runtime_core import read_canonical_root_policy
        path=write_body(self.root,'AGENTS.md','policy safe')
        linked=self.root/'copy.md'
        os.link(path,linked)
        with patch('ops_runtime_core.os.open',side_effect=AssertionError('hardlink policy body open')):
            with self.assertRaises(PolicyBlocked): read_canonical_root_policy(self.root)
        linked.unlink()
        def link_after_validation(target): os.link(target,linked)
        guard=self.guard(after_validate=link_after_validation)
        with patch('ops_runtime_core.os.read',side_effect=AssertionError('linked FD body read')):
            with self.assertRaises(BodyReadFailure): guard.read_hub('AGENTS.md',policy=True)
        linked.unlink()
        guard=self.guard(after_first_read=link_after_validation)
        with self.assertRaises(BodyReadFailure): guard.read_hub('AGENTS.md',policy=True)
        linked.unlink()
        self.assertEqual(read_canonical_root_policy(self.root),'policy safe')
        (self.root/'alpha/hard.md').parent.mkdir(exist_ok=True)
        os.link(path,self.root/'alpha/hard.md')
        # General unit hardlink policy remains unchanged.
        self.assertEqual(self.guard().read_text('alpha','hard.md'),'policy safe')

    def test_fixed_harness_inputs_reject_file_and_parent_symlink(self):
        from ops_runtime_core import read_harness_input_bytes, read_canonical_root_policy
        self.assertIsNone(read_harness_input_bytes(self.root,'config'))
        protected=write_body(Path(self.temp.name),'protected/config.yaml','version: 1')
        config=self.config_path
        config.symlink_to(protected)
        with self.assertRaises(ConfigInvalid): load_config(self.root)
        with self.assertRaises(PolicyBlocked): read_harness_input_bytes(self.root,'config')
        config.unlink()
        config.write_text('version: 1')
        self.assertEqual(read_harness_input_bytes(self.root,'config'),b'version: 1')
        write_body(self.root,'AGENTS.md','canonical policy')
        self.assertEqual(read_canonical_root_policy(self.root),'canonical policy')
        with self.assertRaises(TypeError): read_canonical_root_policy(self.root,'AGENTS.good.md')
        # Replace the first directory of every input path with a symlink to an outside directory.
        firsts=sorted({self.layout.input_rel(kind).split('/')[0] for kind in ('config','executor','schedule')})
        for index,name in enumerate(firsts):
            (self.root/name).rename(self.root/('saved-%d'%index))
            (self.root/name).symlink_to(protected.parent,target_is_directory=True)
        for kind in ('config','executor','schedule'):
            with self.subTest(kind=kind),self.assertRaises(PolicyBlocked): read_harness_input_bytes(self.root,kind)

    def test_env_policy_mode_is_explicitly_registry_bound(self):
        import contextlib
        import io
        import ops_runtime_cli as cli
        import harness_verify as verifier
        self.assertEqual(parse_args(['verify','--json','--env-contract','--policy-file','AGENTS.good.md'])[1]['mode'],'env-contract-policy')
        raw=self.registry_path.read_bytes()
        def handler(root,registry,config,options):
            self.assertIsNotNone(registry)
            self.assertEqual(options['mode'],'env-contract-policy')
            return {'mode':options['mode'],'results':[]},[],0
        with patch.dict(os.environ,{'OPS_HUB_ROOT':str(self.root)}),patch.object(verifier,'run',side_effect=handler),contextlib.redirect_stdout(io.StringIO()) as output:
            code=cli.main(['verify','--json','--env-contract','--policy-file','AGENTS.good.md'])
        value=json.loads(output.getvalue())
        self.assertEqual(code,0,value)
        self.assertEqual(value['registry_revision'],'sha256:'+hashlib.sha256(raw).hexdigest())
        self.assertEqual(value['data']['mode'],'env-contract-policy')
        self.registry_path.write_text('invalid: [')
        self.assert_error(('verify','--json','--env-contract','--policy-file','AGENTS.good.md'),'E_REGISTRY_INVALID',4)

    def test_fixed_registry_report_exact_kind_and_hardlink_gate(self):
        from ops_runtime_core import read_harness_input_bytes
        path=write_body(self.root,self.layout.output_rel('registry_report'),'generated safe')
        self.assertEqual(read_harness_input_bytes(self.root,'registry_report'),b'generated safe')
        protected=write_body(Path(self.temp.name),'protected.md',CANARY)
        path.unlink()
        path.symlink_to(protected)
        with patch('ops_runtime_core.os.open',side_effect=AssertionError('report symlink body open')):
            with self.assertRaises(PolicyBlocked): read_harness_input_bytes(self.root,'registry_report')
        path.unlink()
        os.link(protected,path)
        with patch('ops_runtime_core.os.open',side_effect=AssertionError('report hardlink body open')):
            with self.assertRaises(PolicyBlocked): read_harness_input_bytes(self.root,'registry_report')
        path.unlink()
        executor=self.executor_path
        executor_copy=self.root/'executor-copy'
        os.link(executor,executor_copy)
        self.assert_error(('bootstrap','--json'),'E_INTERNAL',70)
        executor_copy.unlink()

    def test_root_ancestor_symlink_lexical_env_and_arbitrary_copy(self):
        import subprocess
        # A core copy under an arbitrary name; the hub is the core's parent.
        copied=Path(self.temp.name)/'arbitrary'/'hub'
        lf.prepare_hub(copied,copy_core=True,core_name='engine-7')
        write_registry(copied,[unit(handoff_docs=[])])
        core=copied/'engine-7'
        r=run_ops(copied,'bootstrap','--json',source=core)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        link=Path(self.temp.name)/'entry'
        link.symlink_to(core/'bin/ops')
        env=child_env()
        env.pop('OPS_HUB_ROOT',None)
        r=subprocess.run(['bash',str(link),'bootstrap','--json'],env=env,capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        self.assertEqual(resolve_hub_root(entrypoint=link,environ={}),copied.resolve())
        alias=Path(self.temp.name)/'alias'
        alias.symlink_to(copied,target_is_directory=True)
        self.assertEqual(resolve_hub_root(environ={'OPS_HUB_ROOT':str(alias)+'/'}),alias)
        # No upward search: a core one level deeper does not find the registry of the hub above it.
        nested=copied/'tools'/'engine-8'
        lf.copy_core_tree(nested)
        r=subprocess.run(['bash',str(nested/'bin/ops'),'bootstrap','--json'],env=env,capture_output=True,text=True)
        self.assertEqual(r.returncode,4,r.stdout+r.stderr)
        self.assertEqual(json.loads(r.stdout)['error']['message'],'hub root cannot be determined')
        with self.assertRaises(RegistryInvalid) as caught:
            resolve_hub_root(entrypoint=nested/'bin/ops',environ={})
        self.assertEqual(str(caught.exception),'hub root cannot be determined')



# Actual unittest outcomes are attached by harness_verify, never inferred from names.
CoreTests.test_AT01_AT09_high_before_any_filesystem_access.at_cases = [('AT-01','context'),('AT-09','context')]
CoreTests.test_AT06_exact_byte_names_no_candidates.at_cases = [('AT-06','context')]
CoreTests.test_AT07_glob_vectors_unit_and_protected_read.at_cases = [('AT-02','context'),('AT-02','read'),('AT-07','read'),('AT-07','matcher')]
CoreTests.test_AT04_AT07_case_normalization_real_fs.at_cases = [('AT-04','context'),('AT-04','read'),('AT-07','read')]
CoreTests.test_AT08_parent_crossing_child_blocked_child_allowed.at_cases = [('AT-08','context')]
CoreTests.test_AT07_V19_resolved_only_deny.at_cases = [('AT-07','read')]
CoreTests.test_AT07_V16_V17_case_insensitive_integration.at_cases = [('AT-07','read')]
CoreTests.test_AT07_V18_case_sensitive_integration.at_cases = [('AT-07','read')]
CoreTests.test_AT04_case_variant_condition.at_cases = [('AT-04','context'),('AT-04','read')]
CoreTests.test_AT10_symlink_escape_alias_and_internal_control.at_cases = [('AT-10','context'),('AT-10','read')]
CoreTests.test_AT11_special_files_nonblocking.at_cases = [('AT-11','context'),('AT-11','read')]
CoreTests.test_AT12_swap_after_validation_and_mutation_after_first_read.at_cases = [('AT-12','read')]
CoreTests.test_AT22_AT23_AT24_listing_limit_missing_root_and_whole_block.at_cases = [('AT-22','context'),('AT-22','read'),('AT-23','context'),('AT-24','context')]
CoreTests.test_AT26_AT27_default_deny_and_declared_read_only.at_cases = [('AT-26','context'),('AT-26','read'),('AT-27','read')]
CoreTests.test_AT31_root_dispatch_dependency_and_usage_precedence.at_cases = [('AT-31','bootstrap')]
CoreTests.test_AT35_AT37_derived_protection_restrictions_and_instructions.at_cases = [('AT-35','context'),('AT-37','context'),('AT-37','read'),('AT-37','bootstrap')]
CoreTests.test_AT36_high_confirmation_ledger_once_and_fail_closed.at_cases = [('AT-36','context'),('AT-36','read')]
CoreTests.test_AT28_batch_confirmation_one_record_only_allowed_paths.at_cases = [('AT-28','reader-batch')]
CoreTests.test_AT39_projection_order_no_fs_and_raw_revision.at_cases = [('AT-39','bootstrap')]
CoreTests.test_AT42_bootstrap_bound_is_independent_of_context.at_cases = [('AT-42','bootstrap'),('AT-42','context')]
CoreTests.test_AT43_write_preflight_uses_frozen_registry_revision.at_cases = [('AT-43','shared-helper')]
CoreTests.test_AT44_section_fenced_content_and_missing.at_cases = [('AT-44','read')]
CoreTests.test_high_ledger_actual_io_failure_and_zero_readable_batch.at_cases = [('AT-36','read')]
CoreTests.test_parser_order_unknowns_and_direct_dependency_failure.at_cases = [('AT-31','bootstrap')]
CoreTests.test_AT48_config_closed_defaults_and_core_commands_ignore_it.at_cases = [('AT-48','status'),('AT-48','self-check'),('AT-48','bootstrap')]
CoreTests.test_root_ancestor_symlink_lexical_env_and_arbitrary_copy.at_cases = [('AT-31','bootstrap')]

if __name__=='__main__': unittest.main(verbosity=2)
