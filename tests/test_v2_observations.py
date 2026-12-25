"""Synthetic, executable B requirements; no live hub, platform, or settings."""
import contextlib
import copy
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
from harness_config import defaults_for, load_config
from harness_verify import at
from ops_runtime_core import load_hub_registry, RuntimeFailure, UsageError
import portfolio_status as status
import scan_registry as scan
import gen_deny
import harness_checks as checks
from harness_decisions import HubDecisions
from hub_observations import observe_git, observe_platform


def unit(name='alpha', **kwargs):
    return dict(dict(name=name, primary_path=name, purpose='synthetic fixture', kind='project',
        lifecycle='active', sensitivity='low', git={'repo': False},
        handoff_docs=['CONTEXT.md', 'SESSION_LOG.md'], do_not_read=[]), **kwargs)


class Fixture(unittest.TestCase):
    """A synthetic hub in the OPS_TEST_LAYOUT layout; every hub path comes from that layout."""
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='ops-observation-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'hub'
        self.layout = lf.prepare_hub(self.root)
        self.path = self.layout.path('registry')
        self.config = defaults_for(self.layout)
        self.units = [unit()]
        self.meta = dict(version=1, kinds=['project', 'runtime-state'], lifecycles=['active','reference','archived','maintenance','inbox','hazardous'],
            sensitivity_levels=['low','med','high'], default_deny=['**/*.bak','**/*.bak-*'], scan_boundary=dict(include=['*'], exclude=[]))
        self.write()
        self.context('alpha')
        (self.root / 'alpha/SESSION_LOG.md').write_text('### ' + datetime.date.today().isoformat() + '\n**요약:** summary\n')
        (self.root / 'AGENTS.md').write_text('fixture policy\n')
        self.hub_doc('CONTEXT.md').write_text('마지막 업데이트: ' + datetime.date.today().isoformat())
        self.hub_doc('SESSION_LOG.md').write_text('### ' + datetime.date.today().isoformat() + '\n**요약:** hub fixture\n')
        self.hub_doc('DECISIONS.md').write_text('## D-0001 · 2031-01-01 · fixture\n**상태:** 유효\n')

    def hub_doc(self, name):
        return self.root / self.layout.hub_doc_rel(name)

    def output(self, kind):
        return self.root / self.layout.output_rel(kind)

    def write(self):
        self.path.write_text(yaml.safe_dump(dict(meta=self.meta, units=self.units), allow_unicode=True, sort_keys=False))
        self.registry = load_hub_registry(self.root)

    def context(self, name, date=None, items='- [ ] first\n- [ ] second', goal='fixture goal'):
        path = self.root / name / 'CONTEXT.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('마지막 업데이트: ' + (date or datetime.date.today().isoformat()) + '\n## 현재 목표\n' + goal + '\n## 다음 할 일\n' + items + '\n')

    def invoke(self, module=status, **options):
        return module.run(self.root, self.registry, self.config, options)

    def record(self, name='alpha'):
        return next(r for r in self.invoke(all=True)[0]['units'] if r['name']==name)

    def codes(self, name='alpha'):
        return {s['code'] for s in self.record(name)['signals']}

    def cli(self, *argv):
        from ops_runtime_cli import main
        with patch.dict(os.environ, {'OPS_HUB_ROOT': str(self.root)}), contextlib.redirect_stdout(io.StringIO()) as out:
            code = main(argv)
        return code, json.loads(out.getvalue())

    def snapshot(self):
        return {str(p.relative_to(self.root)):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}


class StatusTests(Fixture):
    @at(('AT-17','status'), ('AT-18','status'))
    def test_dates_order_invalid_mixed_fallback_and_stale_boundary(self):
        today = datetime.date.today()
        log = self.root / 'alpha/SESSION_LOG.md'
        for days, stale in [(14,False), (15,True)]:
            value = (today-datetime.timedelta(days=days)).isoformat()
            log.write_text('### 2000-01-01\n**요약:** old\n### 2031-99-99\n**요약:** invalid\n### ' + value + '\n**목표:** fallback\n**요약:** newest\n### ' + value + '\n**요약:** duplicate later\n')
            row = self.record()
            self.assertEqual('stale' in self.codes(), stale)
            self.assertIn('invalid-date', self.codes())
            self.assertEqual(row['excerpt']['session_summary'], 'newest')
            log.write_text('### ' + value + '\n**요약:** newest\n### 2000-01-01\n**요약:** old\n')
            self.assertEqual('stale' in self.codes(), stale)
        for content, code in [('### 2999-01-01\n', 'future-date'), ('### 2031-99-99\n','invalid-date')]:
            log.write_text(content)
            self.context('alpha', date='2031-99-99')
            self.assertIn(code, self.codes())
            self.assertNotIn('stale', self.codes())
        log.write_text('no date')
        (self.root / 'alpha/CONTEXT.md').write_text('## 다음 할 일\n')
        self.assertIn('missing-date', self.codes())
        self.context('alpha', date=(today-datetime.timedelta(days=15)).isoformat())
        self.assertIn('stale', self.codes())

    @at(('AT-18','status'), ('AT-41','status'))
    def test_holding_exact_syntax_and_nonactionable_lifecycles(self):
        self.context('alpha', items='  * [ ] ' + '가'*90 + '\n- [  ] invalid\n+ [ ] invalid\n1. [ ] invalid\n- [x] done')
        self.assertEqual(self.record()['holding'], '가'*80)
        self.context('alpha', items='- [x] done\n- [  ] invalid\n+ [ ] invalid')
        self.assertEqual(self.record()['holding'], 'none')
        (self.root / 'alpha/CONTEXT.md').write_text('## Other\n- [ ] no section')
        self.assertEqual(self.record()['holding'], 'unrecognized')
        for lifecycle in ['reference','archived']:
            self.units[0]['lifecycle'] = lifecycle
            self.context('alpha', date='2020-01-01')
            (self.root / 'alpha/SESSION_LOG.md').write_text('### 2020-01-01\n')
            self.write()
            self.assertIsNone(self.record()['holding'])
            self.assertNotIn('stale', self.codes())

    @at(('AT-26','status'), ('AT-41','status'), ('AT-34','status'))
    def test_status_signals_strict_e2_and_no_write(self):
        before = self.snapshot()
        data, warnings, code = self.invoke(all=True)
        self.assertEqual(code, 0)
        self.assertEqual(warnings, [])
        self.assertEqual(set(data), {'view','units'})
        self.assertEqual(set(data['units'][0]), {'name','kind','lifecycle','sensitivity','signals','holding','excerpt'})
        self.assertEqual(before, self.snapshot())
        self.units[0].update(needs_review=True, lifecycle='inbox', do_not_read=['alpha/CONTEXT.md'])
        self.write()
        data, _, _ = self.invoke(view='show', unit='alpha')
        self.assertIsNone(data['body']['CONTEXT.md'])
        self.assertTrue({'body-blocked','review','inbox'} <= self.codes())
        self.context('alpha', goal='⚠ fixture warning')
        self.units[0]['do_not_read']=[]
        self.write()
        self.assertIn('warn-mark', self.codes())
        (self.root / 'alpha/CONTEXT.md').write_bytes(b'x'*200001)
        self.assertIn('read-error', self.codes())
        (self.root / 'alpha/CONTEXT.md').unlink()
        self.assertIn('no-context', self.codes())
        (self.root / 'alpha/SESSION_LOG.md').unlink()
        (self.root / 'alpha').rmdir()
        self.assertIn('missing', self.codes())

    @at(('AT-28','status'), ('AT-36','status'))
    def test_high_batch_ledger_and_denied_body(self):
        self.units[0].update(sensitivity='high', do_not_read=['alpha/SESSION_LOG.md'])
        self.write()
        (self.root / 'alpha/SESSION_LOG.md').write_text('CANARY-high-denied')
        data, _, _ = self.invoke(all=True)
        self.assertIsNone(data['units'][0]['excerpt'])
        self.assertIsNone(data['units'][0]['holding'])
        self.assertNotIn('unit_root', self.invoke(view='show', unit='alpha')[0])
        data, _, _ = self.invoke(view='show', unit='alpha', confirm_high='synthetic permission')
        self.assertEqual(set(data), {'view','unit','signals','drift','unit_root','body'})
        self.assertIsNone(data['body']['SESSION_LOG.md'])
        self.assertNotIn('CANARY', json.dumps(data))
        self.assertIn('body-blocked', {s['code'] for s in data['signals']})
        ledger = self.output('high_confirm')
        rows = [json.loads(s) for s in ledger.read_text().splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['paths'], ['CONTEXT.md'])
        ledger.unlink()
        ledger.mkdir()
        with self.assertRaises(RuntimeFailure):
            self.invoke(view='show', unit='alpha', confirm_high='fixture')
        code, data = self.cli('status','--json','--confirm-high','x')
        self.assertEqual(code, 2)
        self.assertNotIn('data', data)

    @at(('AT-28','status'), ('AT-36','status'))
    def test_high_all_blocked_no_confirmation_ledger(self):
        self.units[0].update(sensitivity='high',do_not_read=['alpha'])
        self.write()
        data,warnings,_=self.invoke(view='show',unit='alpha',confirm_high='fixture')
        self.assertEqual(data['body'],{'CONTEXT.md':None,'SESSION_LOG.md':None})
        self.assertIn('body-blocked',{s['code'] for s in data['signals']})
        self.assertEqual(warnings,[])
        self.assertFalse(self.output('high_confirm').exists())

    @at(('AT-16','status'), ('AT-16','scan'), ('AT-45','status'), ('AT-45','scan'))
    def test_unknown_optin_platform_and_applied_high_vcs_zero(self):
        (self.root / 'alpha/.git').mkdir()
        for module in [status, scan]:
            for outcome in [FileNotFoundError('git'), subprocess.TimeoutExpired('git', 1), subprocess.CompletedProcess([],128,'',''), subprocess.CompletedProcess([],0,'malformed output','')]:
                with patch('hub_observations.subprocess.run', side_effect=outcome if isinstance(outcome,Exception) else None,
                           return_value=outcome if not isinstance(outcome,Exception) else None):
                    data, _, _ = self.invoke(module, all=True)
                if module is status:
                    self.assertIn('vcs-unknown', {s['code'] for s in data['units'][0]['signals']})
                else:
                    self.assertTrue(data['observation_incomplete'])
        self.units += [unit('child', primary_path='alpha/child')]
        self.units[0]['sensitivity']='high'
        self.context('alpha/child')
        (self.root / 'alpha/child/.git').mkdir()
        self.write()
        for module in [status,scan]:
            with patch('hub_observations.subprocess.run') as child:
                self.invoke(module, all=True)
                child.assert_not_called()
            self.config['observe']['high_dirty']=True
            with patch('hub_observations.subprocess.run', return_value=subprocess.CompletedProcess([],0,'?? secret-name\n','')) as child:
                data,_,_=self.invoke(module, all=True)
                self.assertEqual(child.call_count,2)
                self.assertNotIn('secret-name',str(data))
                self.assertIn('--no-optional-locks',child.call_args.args[0])
            self.config['observe']['high_dirty']=False
        self.meta['observe_platform']=True
        self.config['observe']['platform_command']=['synthetic-observer','--fixture']
        self.write()
        for module in [status,scan]:
            with patch('hub_observations.subprocess.run', return_value=subprocess.CompletedProcess([],0,'{"registered":[]}','')) as child:
                data,_,_=self.invoke(module, all=True)
                self.assertEqual(child.call_args.args[0], ['synthetic-observer','--fixture'])
                self.assertIs(child.call_args.kwargs['stdin'],subprocess.DEVNULL)
            for output in ['oops','{"registered":[3]}','{"ok":true}']:
                with patch('hub_observations.subprocess.run', return_value=subprocess.CompletedProcess([],0,output,'')):
                    data,_,_=self.invoke(module, all=True)
                if module is status:
                    self.assertIn('platform-unknown', {s['code'] for s in data['units'][0]['signals']})
                else:
                    self.assertTrue(data['observation_incomplete'])

    @at(('AT-16','status'), ('AT-16','scan'))
    def test_platform_fail_timeout_missing_all_are_unknown(self):
        self.meta['observe_platform']=True
        self.config['observe']['platform_command']=['synthetic-observer']
        self.write()
        for module in [status,scan]:
            for outcome in [FileNotFoundError('observer'),subprocess.TimeoutExpired('observer',1),subprocess.CompletedProcess([],1,'{"registered":[]}','')]:
                kw={'side_effect':outcome} if isinstance(outcome,Exception) else {'return_value':outcome}
                with self.subTest(module=module.__name__,outcome=outcome),patch('hub_observations.subprocess.run',**kw):
                    data,_,_=self.invoke(module,all=True)
                if module is status:
                    self.assertIn('platform-unknown',{s['code'] for s in data['units'][0]['signals']})
                else:self.assertTrue(data['observation_incomplete'])
        self.config['observe']['platform_command']=[]
        self.assertIn('platform-unknown',self.codes())

    @at(('AT-20','status'), ('AT-20','scan'), ('AT-41','status'))
    def test_real_git_index_unchanged_and_untracked_dirty(self):
        directory = self.root / 'alpha'
        def git(*args):
            subprocess.run(['git','-C',str(directory),*args],check=True,capture_output=True)
        git('init')
        git('add','CONTEXT.md')
        index = directory / '.git/index'
        before = (index.read_bytes(),index.stat().st_mtime_ns)
        self.assertIn('dirty', self.codes())
        self.invoke(scan)
        self.assertEqual(before,(index.read_bytes(),index.stat().st_mtime_ns))
        self.assertFalse((directory / '.git/index.lock').exists())


class ScanTests(Fixture):
    @at(('AT-15','scan'), ('AT-34','scan'), ('AT-38','scan'), ('AT-35','scan'))
    def test_scan_boundaries_custom_handoff_external_copy_root_and_e4(self):
        self.meta['scan_boundary'] = dict(include=['*','nested/*','missing/*'], exclude=['scratch'])
        self.meta['default_deny'] += ['denied','.blocked-hidden']
        self.units[0]['handoff_docs'].append('HANDOFF.md')
        (self.root / 'alpha/HANDOFF.md').write_text('CANARY-not-read')
        self.units += [unit('mirror', instructions='external', handoff_docs=[])]
        for name in ['scratch','scratch2','.hidden','.blocked-hidden','denied','nested/alpha','mirror']:
            (self.root / name).mkdir(parents=True)
        (self.root / 'mirror/AGENTS.md').write_text('CANARY-external-instructions')
        (self.root / 'stray.txt').write_text('CANARY-stray')
        (self.root / '.cache').mkdir()
        # Layout structure (state, workspace, tmp, ...) is neither a registration candidate nor a root stray (E1).
        (self.root / self.layout.rel('tmp_dir')).mkdir(parents=True)
        structure={self.layout.rel(k).split('/')[0] for k in ('state_dir','registry','tmp_dir','projects_dir')}
        self.write()
        before=self.path.read_bytes()
        data,warnings,code=self.invoke(scan)
        self.assertEqual(code,0)
        self.assertEqual([w['code'] for w in warnings],['W_INCLUDE_MISSING'])
        registration=[d for d in data['drift'] if d['kind']=='registration']
        self.assertEqual([d['path'] for d in registration], ['nested','nested/alpha','scratch2'])
        self.assertEqual(registration[1]['copy_candidate_of'],'alpha')
        self.assertEqual(data['default_deny_dirs'],['.blocked-hidden','denied'])
        self.assertTrue({'stray.txt','.cache'}<=set(data['root_stray']))
        self.assertFalse(structure & set(data['root_stray']))
        self.assertFalse(any(d['kind']=='handoff_docs' for d in data['drift']))
        first=self.output('registry_report').read_bytes()
        self.invoke(scan)
        self.assertEqual(first,self.output('registry_report').read_bytes())
        self.assertEqual(before,self.path.read_bytes())
        text=first.decode()
        self.assertTrue(text.startswith(self.layout.report_header_prefix()+self.registry.revision+' -->\n'))
        self.assertEqual([line for line in text.splitlines() if line.startswith('## ')],['## Units','## Drift','## 기본 거부 영역','## 루트 이물'])
        self.assertNotIn('CANARY',text)
        self.assertNotRegex(text,r'\d{4}-\d\d-\d\d')
        self.assertTrue(text.endswith('\n') and not text.endswith('\n\n'))
        (self.root/'alpha/HANDOFF.md').unlink()
        data,_,_=self.invoke(scan)
        self.assertIn(dict(kind='handoff_docs',unit='alpha',path='HANDOFF.md',state='declared_missing'),data['drift'])

    def test_scan_replaces_only_a_generated_report(self):
        report=self.output('registry_report')
        self.assertFalse(report.exists())
        self.invoke(scan)
        first=report.read_bytes()
        self.assertTrue(first.startswith(self.layout.report_header_prefix().encode()))
        # A report an earlier scan wrote (another revision, or a registry path the layout no longer uses) is replaced.
        self.units.append(unit('beta'))
        (self.root/'beta').mkdir()
        self.write()
        for older in (first, (scan.REPORT_HEADER+'other/registry.yaml; registry_revision: sha256:0 -->\n\n- 없음\n').encode()):
            report.write_bytes(older)
            self.invoke(scan)
            self.assertTrue(report.read_bytes().startswith((self.layout.report_header_prefix()+self.registry.revision+' -->\n').encode()))
        # Anything else at the report path is never replaced, and the scan log gets no row either.
        for kept in (b'# CONTEXT ARCHIVE\nkept history\n', b'', b'<!-- generated by ops', b'\n'+first):
            with self.subTest(kept=kept[:24]):
                report.write_bytes(kept)
                for log in (False, True):
                    with self.assertRaisesRegex(RuntimeFailure,'not a generated report'):
                        self.invoke(scan,log=log)
                    self.assertEqual(report.read_bytes(),kept)
                    self.assertFalse(self.output('scan_log').exists())

    @at(('AT-21','scan'))
    def test_scan_log_minimal_path_and_missing_git(self):
        (self.root/'alpha/.git').mkdir()
        with patch.dict(os.environ,{'PATH':''}):
            data,_,_=self.invoke(scan,log=True)
        self.assertTrue(data['observation_incomplete'])
        row=json.loads(self.output('scan_log').read_text())
        self.assertEqual(row['exit'],0)
        self.assertTrue(row['observation_incomplete'])
        self.assertEqual(row['missing_observers'],['git:alpha'])
        self.assertRegex(row['ts'],r'[+-]\d\d:\d\d$')

    @at(('AT-21','scan'))
    def test_minimal_environment_real_entrypoint_matches_interactive_scan(self):
        from v2_fixture import create_hub, unit as fixture_unit, child_env, core_path, output_path
        source=create_hub(self.root/'minimal',[fixture_unit(handoff_docs=[])],copy_code=True)
        (source/'alpha').mkdir()
        subprocess.run(['git','init',str(source/'alpha')],check=True,capture_output=True,env=child_env())
        entry=core_path(source)/'bin/ops'
        for environment in [dict(os.environ,OPS_HUB_ROOT=str(source),PATH='/usr/bin:/bin:/usr/sbin:/sbin'),
                            dict(OPS_HUB_ROOT=str(source),PATH='/usr/bin:/bin:/usr/sbin:/sbin')]:
            result=subprocess.run([str(entry),'scan','--json','--log'],env=environment,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertFalse(json.loads(result.stdout)['data']['observation_incomplete'])
            payload=output_path(source,'registry_report').read_bytes()
            if 'first' in locals():self.assertEqual(first,payload)
            first=payload
        logs=[json.loads(line) for line in output_path(source,'scan_log').read_text().splitlines()]
        self.assertEqual(len(logs),2)
        self.assertTrue(all(not line['observation_incomplete'] for line in logs))

    @at(('AT-43','scan'), ('AT-43','gen-deny'))
    def test_registry_changed_before_write_has_zero_output_mutations(self):
        self.config['deny_targets']=[dict(runtime='fixture',settings_path='settings.json',adapter='claude-read')]
        for module in [scan,gen_deny]:
            self.write()
            before=self.snapshot()
            def change():
                self.path.write_bytes(self.path.read_bytes()+b'\n')
            with self.assertRaises(RuntimeFailure):
                self.invoke(module,_before_write=change)
            after=self.snapshot()
            before.pop(self.layout.rel('registry'));after.pop(self.layout.rel('registry'))
            self.assertEqual(before,after)


class DenyTests(Fixture):
    def target(self, path='settings.json', adapter='claude-read'):
        self.config['deny_targets']=[dict(runtime='synthetic',settings_path=path,adapter=adapter)]
        return self.root/path

    @at(('AT-19','gen-deny'), ('AT-07','gen-deny'))
    def test_ownership_manual_permissions_and_two_run_bytes(self):
        path=self.target()
        path.write_text(json.dumps(dict(permissions=dict(deny=['Read(manual/**)','Bash(secret:*)'],allow=['Bash(ls:*)']),other={'retain':True})))
        path.chmod(0o644)
        self.units[0]['do_not_read']=['alpha/**/secret.md']
        self.write()
        self.invoke(gen_deny)
        first=path.read_bytes()
        value=json.loads(first)
        self.assertEqual(value['permissions']['deny'][:2],['Read(manual/**)','Bash(secret:*)'])
        self.assertEqual(value['permissions']['allow'],['Bash(ls:*)'])
        self.assertEqual(value['other'],{'retain':True})
        self.assertEqual(stat.S_IMODE(path.stat().st_mode),0o644)
        self.assertIn('Read(/'+str(self.root/'alpha/secret.md')+')',value['permissions']['deny'])
        self.invoke(gen_deny)
        self.assertEqual(first,path.read_bytes())
        self.units[0]['do_not_read']=[]
        self.write()
        self.invoke(gen_deny)
        self.assertNotIn('Read(/'+str(self.root/'alpha/secret.md')+')',json.loads(path.read_text())['permissions']['deny'])
        self.assertIn('Bash(secret:*)',path.read_text())

    @at(('AT-07','gen-deny'))
    def test_generation_depth_zero_ancestor_and_invalid_vectors(self):
        from ops_runtime_core import RegistryInvalid
        vectors=[('a/**/x',['a/x','a/x/**','a/**/x','a/**/x/**']),
                 ('a/**/d/**',['a/d','a/d/**','a/**/d','a/**/d/**']),
                 ('a/*.ext',['a/*.ext','a/*.ext/**']),('a/?.md',['a/?.md','a/?.md/**']),
                 ('a/b',['a/b','a/b/**']),('a/**',['a','a/**']),
                 ('a/*/x',['a/*/x','a/*/x/**']),('**/*.bak',['*.bak','*.bak/**','**/*.bak','**/*.bak/**']),
                 ('A/b/**',['A/b','A/b/**']),('u/**/s.md',['u/s.md','u/s.md/**','u/**/s.md','u/**/s.md/**'])]
        self.meta['default_deny']=[]
        for pattern,expected in vectors:
            with self.subTest(pattern=pattern):
                self.units[0]['do_not_read']=[pattern];self.write()
                generated=gen_deny.rules_for(self.registry,self.root,'claude-read')
                self.assertEqual(generated,sorted('Read(/'+str(self.root/p)+')' for p in expected))
        for pattern in ['*.bak','/etc/**','../x','a/**b','a/[ab]','!a','a/','**','**/**','a/**/**/x']:
            self.units[0]['do_not_read']=[pattern]
            with self.subTest(invalid=pattern),self.assertRaises(RegistryInvalid):self.write()

    @at(('AT-19','gen-deny'))
    def test_no_adoption_missing_targets_and_unsupported_runtime(self):
        path=self.target()
        rule='Read(/'+str(self.root/'**/*.bak')+')'
        path.write_text(json.dumps({'permissions':{'deny':[rule]}}))
        self.invoke(gen_deny)
        ledger=json.loads(self.output('deny_ledger').read_text())
        self.assertNotIn(rule,ledger['targets'][str(path)]['owned'])
        self.meta['default_deny']=[]
        self.write()
        self.invoke(gen_deny)
        self.assertIn(rule,path.read_text())
        self.target('unsupported.json','none')
        data,_,_=self.invoke(gen_deny)
        self.assertEqual(data['targets'][0]['enforcement'],'none')
        self.assertFalse((self.root/'unsupported.json').exists())
        self.target('new-settings.json')
        self.invoke(gen_deny)
        self.assertTrue((self.root/'new-settings.json').exists())

    @at(('AT-19','gen-deny'))
    def test_partial_multifile_failure_keeps_the_journal_and_the_next_run_finishes(self):
        first=self.target('one.json')
        second=self.root/'two.json'
        self.config['deny_targets'].append(dict(runtime='two',settings_path='two.json',adapter='claude-read'))
        first.write_text('{"permissions":{"deny":["Read(manual)"]}}')
        second.write_text('{"retain":1}')
        before=second.read_bytes()
        def failure(path):
            raise OSError('injected replacement failure')
        with self.assertRaises(RuntimeFailure):
            self.invoke(gen_deny,_after_target=failure)
        self.assertEqual(before,second.read_bytes())
        self.assertTrue(self.output('deny_pending').exists())
        partial=first.read_bytes()
        # The applied file is changed by someone else: neither state, so nothing is touched.
        first.write_text(partial.decode()+' ')
        with self.assertRaises(RuntimeFailure):
            self.invoke(gen_deny,remove=True)
        self.assertEqual(partial+b' ',first.read_bytes())
        first.write_bytes(partial)
        self.invoke(gen_deny)
        self.assertFalse(self.output('deny_pending').exists())
        self.assertIn('Read(manual)',first.read_text())
        self.invoke(gen_deny,remove=True)
        self.assertEqual(json.loads(first.read_text())['permissions']['deny'],['Read(manual)'])
        self.assertEqual(json.loads(second.read_text()),{'retain':1})


class CheckTests(Fixture):
    def findings(self, **options):
        return self.invoke(checks,**options)[0]['checks']

    @at(('AT-29','self-check'), ('AT-29','verify'))
    def test_snapshot_decision_files_hashes_missing_id_and_default_no_write(self):
        before=self.snapshot()
        self.findings()
        self.assertEqual(before,self.snapshot())
        self.assertFalse(self.output('registry_report').exists())
        with self.assertRaises(UsageError):
            self.findings(record_policy_snapshot='HUB-D-9999')
        self.assertFalse(self.output('policy_snapshot').exists())
        self.findings(record_policy_snapshot='HUB-D-0001')
        snapshot=json.loads(self.output('policy_snapshot').read_text())
        self.assertEqual(set(snapshot),{'decision','files'})
        self.assertEqual(snapshot['decision'],'HUB-D-0001')
        policy=self.root/'AGENTS.md'
        policy.write_bytes(policy.read_bytes()+b'x')
        before=policy.read_bytes()
        result=self.findings()
        self.assertTrue(any(r['id']=='R-5.6.12' and '해시' in r['message'] for r in result))
        self.assertEqual(before,policy.read_bytes())

    @at(('AT-40','self-check'), ('AT-35','self-check'))
    def test_all_check_boundaries_decision_alias_archive_stub_and_thin_pointer(self):
        self.units=[unit('H1',sensitivity='high',do_not_read=['H1']),unit('H2',sensitivity='high'),
                    unit('H3',sensitivity='high',judgment_ref='HUB-D-0001')]
        self.write()
        rows=self.findings()
        self.assertEqual([r['detail'] for r in rows if r['id']=='R-5.6.5'],['H2'])
        self.assertFalse(any(r['id']=='R-5.6.6' for r in rows))
        self.hub_doc('DECISIONS.md').write_text('## HUB-D-0001 · 이동됨 → DECISIONS.archive.md\n')
        self.hub_doc('DECISIONS.archive.md').write_text('## D-0001 · 2020-01-01 · old\n**상태:** 대체됨(→HUB-D-0002)\n')
        self.assertTrue(any(r['id']=='R-5.6.15' for r in self.findings()))
        self.assertEqual(HubDecisions(self.root).resolve('HUB-D-0001').path,'DECISIONS.archive.md')
        self.units[2]['judgment_ref']='HUB-D-9999'
        self.meta['default_deny']=[]
        self.write()
        (self.root/'CONTEXT.md').write_text('## duplicate body\n')
        ids={r['id'] for r in self.findings()}
        self.assertTrue({'R-5.6.6','R-5.6.7','R-5.6.9','R-5.6.16'} <= ids)
        for name in ['CONTEXT','DECISIONS','SESSION_LOG']:
            target=self.layout.hub_doc_rel(name+'.md')
            (self.root/(name+'.md')).write_text('# '+name+' 포인터\n\n허브 정본: ['+target+']('+target+').\n')
        self.assertFalse(any(r['id']=='R-5.6.9' for r in self.findings()))
        (self.root/'CONTEXT.md').write_text('# CONTEXT 포인터\n\n허브 정본: [evil](other/CONTEXT.md).\n')
        self.assertTrue(any(r['id']=='R-5.6.9' for r in self.findings()))
        self.hub_doc('DECISIONS.md').write_text('## HUB-D-0001 · duplicate\n**상태:** 유효\n')
        self.assertIn('HUB-D-0001',HubDecisions(self.root).duplicates)

    @at(('AT-40','self-check'))
    def test_freshness_revision_stale_owned_and_external_instruction_findings(self):
        self.invoke(scan)
        self.assertFalse(any(r['id']=='R-5.6.4' for r in self.findings()))
        self.path.write_bytes(self.path.read_bytes()+b'\n')
        self.registry=load_hub_registry(self.root)
        self.assertTrue(any(r['id']=='R-5.6.4' for r in self.findings()))
        self.hub_doc('CONTEXT.md').write_text('마지막 업데이트: 2031-99-99')
        self.hub_doc('SESSION_LOG.md').write_text('### 2020-01-01\n**요약:** stale\n### 2031-99-99\n')
        finding=next(r for r in self.findings() if r['id']=='R-5.6.2')
        self.assertEqual(finding['detail']['date'],'2020-01-01')
        self.assertIn('invalid-date',finding['detail']['signals'])
        self.units[0].update(instructions='external',handoff_docs=['nested/CLAUDE.md'])
        self.config['policy']['instruction_files'].append('CLAUDE.md')
        self.write()
        self.assertTrue(any(r['id']=='R-5.6.17' for r in self.findings()))
        target=self.root/'settings.json'
        self.config['deny_targets']=[dict(runtime='fixture',settings_path='settings.json',adapter='claude-read')]
        self.invoke(gen_deny)
        ledger=self.output('deny_ledger')
        value=json.loads(ledger.read_text())
        value['targets'][str(target)]['owned'].append('Read(stale-generated)')
        ledger.write_text(json.dumps(value))
        self.assertTrue(any(r['id']=='R-5.6.3' and r['level']=='warn' for r in self.findings()))
        self.output('policy_snapshot').parent.mkdir()
        self.output('policy_snapshot').write_text(json.dumps({'source':'legacy','backup_dir':'legacy','manifest':[]}))
        self.assertTrue(any(r['id']=='R-5.6.12' and 'legacy' in r['message'] for r in self.findings()))

    def test_shared_hub_readers_block_denied_decisions_and_unit_policy_pointer(self):
        import ops_runtime_core as runtime
        from ops_runtime_core import PolicyBlocked
        decisions=self.hub_doc('DECISIONS.md')
        decisions.write_text('CANARY-denied-hub-decision')
        self.meta['default_deny'].append(self.layout.hub_doc_rel('DECISIONS.md'))
        self.write()
        original=runtime._read_verified_regular
        def observed(path,*args,**kwargs):
            self.assertNotEqual(Path(path),decisions)
            return original(path,*args,**kwargs)
        with patch.object(runtime,'_read_verified_regular',side_effect=observed):
            result=self.findings()
        self.assertTrue(any(r['id']=='R-5.6.6' for r in result))
        self.assertNotIn('CANARY',str(result))
        self.config['policy']['pointers']=['alpha/CONTEXT.md']
        with self.assertRaises(PolicyBlocked):self.findings()

    @at(('AT-47','self-check'))
    def test_record_basis_match_mismatch_and_absent(self):
        path=self.hub_doc('SESSION_LOG.md')
        heading='### '+datetime.date.today().isoformat()+'\n'
        expected='**기준:** registry_revision='+self.registry.revision+'; policy=sha256:'+hashlib.sha256((self.root/'AGENTS.md').read_bytes()).hexdigest()
        path.write_text(heading+expected+'\n')
        self.assertFalse(any(r['id']=='R-5.6.14' for r in self.findings()))
        path.write_text(heading+expected+'x\n')
        self.assertEqual(next(r['level'] for r in self.findings() if r['id']=='R-5.6.14'),'warn')
        path.write_text(heading)
        self.assertEqual(next(r['level'] for r in self.findings() if r['id']=='R-5.6.14'),'info')

    @at(('AT-37','gen-deny'), ('AT-37','self-check'), ('AT-40','self-check'))
    def test_derived_effective_rules_and_deny_missing_is_fail(self):
        self.units=[unit('origin',do_not_read=['origin/**/secret.md']),unit('copy',primary_path='checkouts/copy',derived_from='origin')]
        self.write()
        path=self.root/'settings.json'
        self.config['deny_targets']=[dict(runtime='fixture',settings_path='settings.json',adapter='claude-read')]
        self.invoke(gen_deny)
        value=json.loads(path.read_text())
        self.assertIn('Read(/'+str(self.root/'checkouts/copy/**/secret.md')+')',value['permissions']['deny'])
        self.assertFalse(any(r['level']=='fail' for r in self.findings()))
        value['permissions']['deny'].pop()
        path.write_text(json.dumps(value))
        data,_,code=self.invoke(checks)
        self.assertEqual(code,1)
        self.assertTrue(any(r['id']=='R-5.6.3' and r['level']=='fail' for r in data['checks']))


if __name__=='__main__':
    unittest.main(verbosity=2)
