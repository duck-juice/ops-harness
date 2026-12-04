"""Acceptance tracking must report missing execution and failed subtests honestly."""
import copy
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lib'))
import harness_verify as verify
from test_v2_observations import Fixture
from ops_runtime_core import RuntimeFailure

class AcceptanceTraceTests(unittest.TestCase):
    def test_missing_execution_evidence_is_failure(self):
        with patch.dict(os.environ,{'OPS_CORE_CHILD':'0'}):
            data,_,code=verify.core(suites=['does-not-exist.py'])
        self.assertEqual(code,1)
        self.assertTrue(all(r['status']=='fail' for r in data['results']))
        self.assertEqual({r['id'] for r in data['results']},{'AT-%02d'%i for i,parts in verify.AT_PARTS.items() if parts})
    def test_subtest_failure_never_becomes_pass(self):
        class Sample(unittest.TestCase):
            @verify.at(('AT-01','context'))
            def test_false(self):
                with self.subTest(boundary='fixture'):self.assertEqual(1,2)
        result=unittest.TextTestRunner(stream=io.StringIO(),resultclass=verify.TraceResult).run(unittest.defaultTestLoader.loadTestsFromTestCase(Sample))
        self.assertEqual([r['status'] for r in result.traces],['fail'])
    def test_skip_only_explicit_filesystem_conditions(self):
        class Sample(unittest.TestCase):
            @verify.at(('AT-04','context'))
            def test_fs(self):self.skipTest('FS_CONDITION: AT04 variant requires a case-insensitive filesystem')
            @verify.at(('AT-13','scan'))
            def test_unavailable(self):self.skipTest('dependency unavailable')
        result=unittest.TextTestRunner(stream=io.StringIO(),resultclass=verify.TraceResult).run(unittest.defaultTestLoader.loadTestsFromTestCase(Sample))
        values={r['id']:r['status'] for r in result.traces}
        self.assertEqual(values,{'AT-04':'not_run','AT-13':'fail'})

class LimitsAndConfigTests(Fixture):
    @verify.at(('AT-25','status'),('AT-25','scan'),('AT-25','gen-deny'),('AT-25','self-check'),('AT-25','verify'))
    def test_exact_load_limit_not_bounds_and_selfcheck_warning(self):
        # Exact value and +1 for every load-bound pair; all B command parts run.
        from ops_runtime_core import MAX_PURPOSE_CHARS,MAX_RESTRICTION_CHARS,MAX_MANIFEST,MAX_UNITS,MAX_REGISTRY_BYTES
        from test_v2_observations import unit
        import yaml
        commands=[('status','--json'),('scan','--json'),('gen-deny','--json'),('self-check','--json'),('verify','--json','--project','alpha','--confirmed','synthetic alpha tests')]
        for field,limit in [('purpose',MAX_PURPOSE_CHARS),('restrictions',MAX_RESTRICTION_CHARS),('handoff_docs',MAX_MANIFEST),('units',MAX_UNITS),('raw',MAX_REGISTRY_BYTES)]:
            for delta in [0,1]:
                units=[unit()]
                if field=='purpose':units[0][field]='x'*(limit+delta)
                if field=='restrictions':units[0][field]=['x'*(limit+delta)]
                if field=='handoff_docs':units[0][field]=['doc%d.md'%n for n in range(limit+delta)]
                if field=='units':units=[unit('alpha' if n==0 else 'u%d'%n,handoff_docs=[]) for n in range(limit+delta)]
                raw=yaml.safe_dump(dict(meta=self.meta,units=units),allow_unicode=True).encode()
                if field=='raw':raw+=b'#'+b'x'*(limit+delta-len(raw)-1)
                self.path.write_bytes(raw)
                for argv in commands:
                    with self.subTest(field=field,delta=delta,command=argv[0]):
                        before=self.snapshot()
                        code,value=self.cli(*argv)
                        if delta:
                            self.assertEqual(code,5,value)
                            self.assertEqual(value['error']['code'],'E_BOUNDS_EXCEEDED')
                            self.assertEqual(before,self.snapshot())
                        else:
                            self.assertNotEqual(code,5,value)
                            self.assertIn('data',value)
                            if argv[0]=='self-check':
                                self.assertTrue(any(c['id']=='R-5.6.8' for c in value['data']['checks']))

    def test_readonly_commands_load_registry_source_once(self):
        import ops_runtime_core as runtime
        original=runtime.read_regular_bytes
        for command in ['status','self-check']:
            reads=[]
            def count(path,*args,**kwargs):
                if Path(path)==self.path:reads.append(str(path))
                return original(path,*args,**kwargs)
            with patch.object(runtime,'read_regular_bytes',side_effect=count):
                code,value=self.cli(command,'--json')
            self.assertIn('data',value)
            self.assertEqual(len(reads),1)

    @verify.at(('AT-48','status'),('AT-48','self-check'),('AT-48','bootstrap'))
    def test_missing_valid_and_invalid_config_cli(self):
        self.assertEqual(self.cli('status','--json')[0],0)
        data=self.cli('self-check','--json')[1]['data']
        self.assertTrue(any(c['id']=='R-5.6.16' for c in data['checks']))
        for raw in ['bad: [unclosed','unknown: true']:
            self.layout.path('config').write_text(raw)
            for command in ['status','self-check']:
                code,value=self.cli(command,'--json')
                self.assertEqual(code,4)
                self.assertEqual(value['error']['code'],'E_CONFIG_INVALID')
            self.assertEqual(self.cli('bootstrap','--json')[0],0)

class PolicyCliTests(Fixture):
    def policy(self):
        return '\n'.join(token for tokens in self.config['policy']['required_tokens'].values() for token in tokens)

    @verify.at(('AT-32','verify'))
    def test_actual_policy_cli_good_bad_revision_and_input_mode(self):
        from v2_fixture import run_ops
        for filename,body,expected in [('AGENTS.good.md',self.policy(),0),('AGENTS.bad.md','registry.yaml 읽기\ncat CONTEXT.md\n',1)]:
            (self.root/filename).write_text(body)
            before=self.snapshot()
            result=run_ops(self.root,'verify','--json','--env-contract','--policy-file',filename)
            self.assertEqual(result.returncode,expected,result.stdout+result.stderr)
            self.assertEqual(result.stderr,'')
            value=json.loads(result.stdout)
            self.assertEqual(value['registry_revision'],self.registry.revision)
            self.assertEqual(value['data']['mode'],'env-contract-policy')
            self.assertEqual(value['data']['results'][0]['status'],'pass' if expected==0 else 'fail')
            self.assertNotIn('error',value)
            self.assertEqual(before,self.snapshot())

    @verify.at(('AT-32','verify'))
    def test_actual_policy_cli_nonpolicy_middle_symlink_hardlink_denied_and_unit(self):
        from v2_fixture import run_ops
        from test_v2_observations import unit
        import os
        candidate=self.root/'AGENTS.good.md'
        secret=self.root/'alpha/CONTEXT.md'
        secret.write_text('CANARY-policy-disallowed')
        def blocked(name):
            before=self.snapshot()
            result=run_ops(self.root,'verify','--json','--env-contract','--policy-file',name)
            self.assertEqual(result.returncode,3,result.stdout+result.stderr)
            self.assertEqual(json.loads(result.stdout)['error']['code'],'E_POLICY_BLOCKED')
            self.assertNotIn('CANARY',result.stdout+result.stderr)
            self.assertEqual(before,self.snapshot())
        for name in ['CONTEXT.md','alpha/CONTEXT.md','nested/AGENTS.good.md','AGENTS.candidate.md','../AGENTS.good.md']:
            blocked(name)
        candidate.symlink_to(secret)
        blocked(candidate.name)
        candidate.unlink()
        os.link(secret,candidate)
        blocked(candidate.name)
        candidate.unlink()
        candidate.write_text(self.policy())
        self.meta['default_deny'].append('AGENTS.good.md');self.write()
        blocked(candidate.name)
        self.meta['default_deny'].remove('AGENTS.good.md')
        self.units.append(unit('policy-owner',primary_path='AGENTS.good.md',sensitivity='high',handoff_docs=[]));self.write()
        blocked(candidate.name)

    def test_full_environment_contract_canonical_policy_has_no_registry_read(self):
        from v2_fixture import create_hub,unit,run_ops,registry_path,core_path
        root=create_hub(self.root/'full-env',[unit(handoff_docs=[])],copy_code=True)
        registry_path(root).write_text('intentionally invalid: [')
        (root/'AGENTS.md').write_text(self.policy())
        result=run_ops(root,'verify','--json','--env-contract',source=core_path(root))
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        value=json.loads(result.stdout)
        self.assertEqual(value['data']['mode'],'env-contract')
        self.assertNotIn('registry_revision',value)
        self.assertTrue(all(r['status']=='pass' for r in value['data']['results']))

    def test_full_environment_contract_detects_entrypoint_root_mismatch(self):
        from v2_fixture import create_hub,unit,run_ops,core_path
        root=create_hub(self.root/'full-env',[unit(handoff_docs=[])],copy_code=True)
        other=create_hub(self.root/'other-env',[unit(handoff_docs=[])])
        (other/'AGENTS.md').write_text(self.policy())
        result=run_ops(other,'verify','--json','--env-contract',source=core_path(root))
        self.assertEqual(result.returncode,1,result.stdout+result.stderr)
        value=json.loads(result.stdout)
        self.assertTrue(any(r['id']=='AT-31' and r['status']=='fail' for r in value['data']['results']))
        self.assertNotIn('registry_revision',value)

    def test_policy_shared_reader_swap_and_utf8_never_outputs_partial_content(self):
        from ops_runtime_core import PolicyGuard,BodyReadFailure
        candidate=self.root/'AGENTS.good.md'
        candidate.write_text(self.policy())
        def swap(path):
            candidate.unlink();candidate.symlink_to(self.root/'alpha/CONTEXT.md')
        guard=PolicyGuard(self.root,self.registry,after_validate=swap)
        with self.assertRaises(BodyReadFailure):
            guard.read_hub('AGENTS.good.md',policy=True,policy_paths=verify.POLICY_INPUT_NAMES)
        candidate.unlink();candidate.write_bytes(b'prefix\xffCANARY-invalid-utf8')
        with self.assertRaises(BodyReadFailure):
            PolicyGuard(self.root,self.registry).read_hub('AGENTS.good.md',policy=True,policy_paths=verify.POLICY_INPUT_NAMES)

class ReviewBoundaryRegressions(Fixture):
    def high_source(self):
        from test_v2_observations import unit
        self.units.append(unit('high',sensitivity='high',handoff_docs=[]))
        path=self.root/'high/payload'
        path.parent.mkdir();path.write_text('CANARY-protected-high-source')
        self.write()
        return path

    def test_F2_all_fixed_state_hardlinks_reject_before_descriptor_read(self):
        import ops_runtime_core as runtime
        import harness_checks as checks
        source=self.high_source();before=source.read_bytes();identity=source.stat()
        original=runtime._read_verified_regular
        for kind,expected_id in [('registry_report','R-5.6.4'),('deny_ledger','R-5.6.3'),('policy_snapshot','R-5.6.12')]:
            relative=self.layout.output_rel(kind)
            target=self.root/relative;target.parent.mkdir(parents=True,exist_ok=True)
            os.link(source,target)
            reads=[]
            def reader(path,*args,**kwargs):
                info=Path(path).stat()
                if (info.st_dev,info.st_ino)==(identity.st_dev,identity.st_ino):reads.append(str(path))
                return original(path,*args,**kwargs)
            with self.subTest(relative=relative),patch.object(runtime,'_read_verified_regular',side_effect=reader):
                data,_,_=self.invoke(checks)
            self.assertEqual(reads,[])
            self.assertTrue(any(r['id']==expected_id for r in data['checks']))
            self.assertNotIn('CANARY',str(data))
            self.assertEqual(before,source.read_bytes())
            target.unlink()

    def test_F3_unsafe_aliases_never_add_a_git_subprocess(self):
        import shutil
        import scan_registry as scan
        import portfolio_status as status
        from test_v2_observations import unit
        from unittest.mock import patch
        self.high_source()
        self.units.append(unit('other',handoff_docs=[]));(self.root/'other/.git').mkdir(parents=True)
        (self.root/'high/.git').mkdir()
        denied=self.root/'denied';(denied/'.git').mkdir(parents=True)
        outside=self.root.parent/'outside';(outside/'.git').mkdir(parents=True)
        self.meta['default_deny'].append('denied');self.write()
        shutil.rmtree(self.root/'alpha')
        for destination in [self.root/'high',self.root/'other',denied,outside]:
            (self.root/'alpha').symlink_to(destination,target_is_directory=True)
            for module in [status,scan]:
                with self.subTest(destination=destination,module=module.__name__),patch('hub_observations.subprocess.run',return_value=__import__('subprocess').CompletedProcess([],0,'?? fixture\n','')) as child:
                    data,_,_=self.invoke(module,all=True)
                # An alias onto 'other' makes that resolved root ambiguous too.
                # Otherwise only the independent safe 'other' repo is observed.
                self.assertEqual(child.call_count,0 if destination==self.root/'other' else 1)
                if module is status:
                    row=next(r for r in data['units'] if r['name']=='alpha')
                    self.assertIn('vcs-unknown',{s['code'] for s in row['signals']})
                else:self.assertTrue(data['observation_incomplete'])
            (self.root/'alpha').unlink()

    def test_F3_separate_valid_low_control_git_once_index_unchanged(self):
        import subprocess
        import scan_registry as scan
        import portfolio_status as status
        directory=self.root/'alpha'
        subprocess.run(['git','init',str(directory)],check=True,capture_output=True)
        subprocess.run(['git','-C',str(directory),'add','CONTEXT.md'],check=True,capture_output=True)
        index=directory/'.git/index';before=index.read_bytes(),index.stat().st_mtime_ns
        original=subprocess.run
        for module in [status,scan]:
            with patch('hub_observations.subprocess.run',wraps=original) as recorder:
                self.invoke(module,all=True)
            self.assertEqual(recorder.call_count,1)
            self.assertIn('--no-optional-locks',recorder.call_args.args[0])
            self.assertEqual(before,(index.read_bytes(),index.stat().st_mtime_ns))
            self.assertFalse((directory/'.git/index.lock').exists())

    def test_F3_swap_between_pin_and_observation_never_spawns_git(self):
        import scan_registry as scan
        from ops_runtime_core import PolicyGuard
        source=self.high_source();(self.root/'alpha/.git').mkdir()
        original=PolicyGuard.revalidate_unit_directory;calls=[]
        def revalidate(guard,name,path,fd,**kwargs):
            if name=='alpha':
                calls.append(name)
                if len(calls)==2:
                    (self.root/'alpha').rename(self.root/'alpha-preserved')
                    (self.root/'alpha').symlink_to(source.parent,target_is_directory=True)
            return original(guard,name,path,fd,**kwargs)
        with patch.object(PolicyGuard,'revalidate_unit_directory',new=revalidate),patch('hub_observations.subprocess.run') as child:
            data,_,_=self.invoke(scan)
            child.assert_not_called()
        self.assertEqual(len(calls),2)
        self.assertTrue(data['observation_incomplete'])
        self.assertEqual(source.read_text(),'CANARY-protected-high-source')

    def test_F4_high_confirmation_hardlink_no_append_and_no_body(self):
        source=self.high_source();self.units[0]['sensitivity']='high';self.write()
        target=self.output('high_confirm');target.parent.mkdir()
        os.link(source,target)
        before=self.snapshot()
        code,data=self.cli('context','alpha','--json','--confirm-high','synthetic permission')
        self.assertEqual(code,70)
        self.assertEqual(data['error']['code'],'E_INTERNAL')
        self.assertNotIn('data',data)
        self.assertNotIn('CANARY',str(data))
        self.assertEqual(before,self.snapshot())

    def test_F4_scan_log_hardlink_rejected_before_any_artifact_write(self):
        import scan_registry as scan
        source=self.high_source()
        target=self.output('scan_log');target.parent.mkdir()
        os.link(source,target)
        before=self.snapshot()
        with self.assertRaises(RuntimeFailure):self.invoke(scan,log=True)
        self.assertEqual(before,self.snapshot())
        self.assertFalse(self.output('registry_report').exists())

    def test_F4_scan_log_parent_symlink_rejected_before_any_artifact_write(self):
        import scan_registry as scan
        source=self.high_source()
        self.output('scan_log').parent.symlink_to(source.parent,target_is_directory=True)
        before=source.read_bytes()
        with self.assertRaises(RuntimeFailure):self.invoke(scan,log=True)
        self.assertEqual(before,source.read_bytes())
        self.assertFalse((source.parent/'scan.log').exists())
        self.assertFalse(self.output('registry_report').exists())

    def test_F4_snapshot_parent_symlink_cannot_write_high(self):
        import harness_checks as checks
        source=self.high_source()
        self.output('policy_snapshot').parent.symlink_to(source.parent,target_is_directory=True)
        before=source.read_bytes()
        with self.assertRaises(RuntimeFailure):self.invoke(checks,record_policy_snapshot='HUB-D-0001')
        self.assertEqual(before,source.read_bytes())
        self.assertFalse((source.parent/'snapshot.json').exists())

    def test_F4_generated_registry_hardlink_and_gen_ledger_symlink_rejected(self):
        import scan_registry as scan
        import gen_deny
        source=self.high_source()
        target=self.output('registry_report');os.link(source,target)
        before=source.read_bytes()
        with self.assertRaises(RuntimeFailure):self.invoke(scan)
        self.assertEqual(before,source.read_bytes())
        target.unlink()
        self.output('deny_ledger').parent.symlink_to(source.parent,target_is_directory=True)
        self.config['deny_targets']=[dict(runtime='fixture',settings_path='settings.json',adapter='claude-read')]
        with self.assertRaises(RuntimeFailure):self.invoke(gen_deny)
        self.assertEqual(before,source.read_bytes())
        self.assertFalse((self.root/'settings.json').exists())
        self.assertFalse((source.parent/'gen-deny.lock').exists())

    def test_F4_append_rechecks_single_link_after_lock_before_write(self):
        import ops_runtime_core as runtime
        source=self.high_source()
        target=self.output('scan_log');target.parent.mkdir();target.write_bytes(b'owned-old-ledger\n')
        original=runtime.fcntl.flock
        def lock_then_link(fd,operation):
            original(fd,operation)
            os.link(target,source.parent/'linked-log')
        with runtime.FixedHarnessOutput(self.root,'scan_log') as output,patch.object(runtime.fcntl,'flock',side_effect=lock_then_link):
            with self.assertRaises(RuntimeFailure):output.append(b'new record\n')
        self.assertEqual(target.read_bytes(),b'owned-old-ledger\n')
        self.assertEqual(source.read_text(),'CANARY-protected-high-source')

    def test_F4_parent_replacement_before_atomic_commit_is_blocked(self):
        from ops_runtime_core import FixedHarnessOutput
        source=self.high_source();parent=self.output('policy_snapshot').parent;parent.mkdir()
        preserved=parent.with_name('preserved-policy-dir')
        def swap():
            parent.rename(preserved)
            parent.symlink_to(source.parent,target_is_directory=True)
        with FixedHarnessOutput(self.root,'policy_snapshot') as output:
            with self.assertRaises(RuntimeFailure):output.atomic(b'owned snapshot',before_replace=swap)
        self.assertFalse((source.parent/'snapshot.json').exists())
        self.assertEqual(source.read_text(),'CANARY-protected-high-source')
        self.assertEqual(list(preserved.iterdir()),[])

if __name__=='__main__':unittest.main(verbosity=2)
