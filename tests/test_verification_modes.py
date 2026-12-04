"""Explicit modes, fixture guard, argv/cwd and failure semantics."""
import copy
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from test_v2_observations import Fixture
import harness_verify as verify
from ops_runtime_core import UsageError,PolicyBlocked,RuntimeFailure

class VerificationModes(Fixture):
    def test_default_and_all_only_core_without_recursive_execution(self):
        with patch.object(verify,'core',return_value=({'mode':'core','results':[]},[],0)) as core:
            self.invoke(verify)
            self.invoke(verify,mode='all')
            self.assertEqual(core.call_count,2)
        with patch.dict(os.environ,{'OPS_CORE_CHILD':'1'}):
            with self.assertRaises(RuntimeFailure):verify.core()

    def test_scan_and_project_need_explicit_confirmation(self):
        for mode in ['scan','project']:
            with self.assertRaises(UsageError):self.invoke(verify,mode=mode,project='alpha')
        self.assertFalse(self.output('registry_report').exists())
    def test_project_argv_and_cwd_from_config_no_shell(self):
        self.config['verify']['projects']['alpha']=['fixture-python','-m','pytest','tests/']
        with patch.object(verify.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'','')) as child:
            data,_,code=self.invoke(verify,mode='project',project='alpha',confirmed='synthetic alpha test')
        self.assertEqual(code,0)
        self.assertEqual(child.call_args.args[0],self.config['verify']['projects']['alpha'])
        self.assertTrue(callable(child.call_args.kwargs['preexec_fn']))
        self.assertNotIn('cwd',child.call_args.kwargs)
        self.assertEqual(len(child.call_args.kwargs['pass_fds']),1)
        self.assertNotIn('shell',child.call_args.kwargs)
    def test_unavailable_project_and_command_failure_are_fail(self):
        data,_,code=self.invoke(verify,mode='project',project='alpha',confirmed='synthetic alpha test')
        self.assertEqual(code,1)
        self.assertEqual(data['results'][0]['status'],'fail')
        self.config['verify']['projects']['alpha']=['missing-binary']
        with patch.object(verify.subprocess,'run',side_effect=FileNotFoundError('missing')):
            self.assertEqual(self.invoke(verify,mode='project',project='alpha',confirmed='synthetic alpha test')[2],1)
        with patch.object(verify.subprocess,'run',return_value=subprocess.CompletedProcess([],5,'','')):
            self.assertEqual(self.invoke(verify,mode='project',project='alpha',confirmed='synthetic alpha test')[2],1)
    def test_high_project_blocked_before_process(self):
        self.units[0]['sensitivity']='high';self.write()
        with patch.object(verify.subprocess,'run') as child:
            with self.assertRaises(PolicyBlocked):self.invoke(verify,mode='project',project='alpha',confirmed='synthetic permission')
            child.assert_not_called()
    def project_fixture(self, target='alpha'):
        self.config['verify']['projects'][target]=[sys.executable,'-c',"from pathlib import Path; Path('marker').write_text('owned fixture')"]

    def test_project_shared_guard_rejects_alias_high_other_outside_and_default_deny(self):
        from test_v2_observations import unit
        import shutil
        self.units += [unit('high',sensitivity='high',handoff_docs=[]),unit('other',handoff_docs=[])]
        (self.root/'high').mkdir();(self.root/'other').mkdir()
        outside=self.root.parent/'outside';outside.mkdir()
        self.write();self.project_fixture()
        original=self.root/'alpha'
        shutil.rmtree(original)
        for destination in [self.root/'high',self.root/'other',outside]:
            original.symlink_to(destination,target_is_directory=True)
            with self.subTest(destination=destination),patch.object(verify.subprocess,'run') as child:
                with self.assertRaises(PolicyBlocked):
                    self.invoke(verify,mode='project',project='alpha',confirmed='synthetic alpha tests')
                child.assert_not_called()
            self.assertFalse((destination/'marker').exists())
            original.unlink()
        original.mkdir()
        denied=self.root/'denied';denied.mkdir()
        original.rmdir();original.symlink_to(denied,target_is_directory=True)
        self.meta['default_deny'].append('denied');self.write()
        with patch.object(verify.subprocess,'run') as child:
            with self.assertRaises(PolicyBlocked):self.invoke(verify,mode='project',project='alpha',confirmed='synthetic alpha tests')
            child.assert_not_called()
        self.assertFalse((original/'marker').exists())

    def test_project_revalidates_swap_before_spawn_and_normal_canonical_cwd_succeeds(self):
        from test_v2_observations import unit
        self.units += [unit('high',sensitivity='high',handoff_docs=[])]
        (self.root/'high').mkdir();self.write();self.project_fixture()
        original=self.root/'alpha';preserved=self.root/'alpha-preserved'
        def swap():
            original.rename(preserved);original.symlink_to(self.root/'high',target_is_directory=True)
        with patch.object(verify.subprocess,'run') as child:
            with self.assertRaises(PolicyBlocked):
                self.invoke(verify,mode='project',project='alpha',confirmed='synthetic alpha tests',_before_project_exec=swap)
            child.assert_not_called()
        self.assertFalse((self.root/'high/marker').exists())
        self.assertFalse((preserved/'marker').exists())
        original.unlink();preserved.rename(original)
        self.assertEqual(self.invoke(verify,mode='project',project='alpha',confirmed='synthetic alpha tests')[2],0)
        self.assertEqual((original/'marker').read_text(),'owned fixture')

    def test_actual_cli_project_alias_to_high_is_policy_blocked_without_writes(self):
        from v2_fixture import run_ops
        from test_v2_observations import unit
        import shutil,yaml,json
        self.units += [unit('high',sensitivity='high',handoff_docs=[])]
        (self.root/'high').mkdir();self.write();self.project_fixture()
        self.layout.path('config').write_text(yaml.safe_dump({'version':1,'verify':self.config['verify']}))
        shutil.rmtree(self.root/'alpha')
        (self.root/'alpha').symlink_to(self.root/'high',target_is_directory=True)
        before=self.snapshot()
        result=run_ops(self.root,'verify','--json','--project','alpha','--confirmed','synthetic alpha test')
        self.assertEqual(result.returncode,3,result.stdout+result.stderr)
        value=json.loads(result.stdout)
        self.assertEqual(value['error']['code'],'E_POLICY_BLOCKED')
        self.assertEqual(value['registry_revision'],self.registry.revision)
        self.assertEqual(value['data']['unit']['name'],'alpha')
        self.assertEqual(value['data']['block_reason'],'policy_blocked')
        self.assertNotIn('unit_root',value['data'])
        self.assertEqual(before,self.snapshot())
        self.assertFalse((self.root/'high/marker').exists())

    def test_fixture_policy_mode_does_not_probe_other_environment(self):
        good='\n'.join(token for tokens in self.config['policy']['required_tokens'].values() for token in tokens)
        (self.root/'AGENTS.good.md').write_text(good)
        self.config['policy']['pointers']=['AGENTS.good.md']
        with patch.object(verify.subprocess,'run') as child:
            self.assertEqual(self.invoke(verify,mode='env-contract-policy',policy_file='AGENTS.good.md')[2],0)
            child.assert_not_called()
        # E11: an invalid hub layout is E_REGISTRY_INVALID on both env-contract paths, dispatcher or not.
        from v2_fixture import run_ops
        import json
        override=self.root/'.ops-layout'
        override.write_bytes((override.read_bytes() if override.exists() else b'')+b'unknown_key=x\n')
        for flags in (['--env-contract'],['--env-contract','--policy-file','AGENTS.good.md']):
            for dispatcher in (True,False):
                with self.subTest(flags=flags,dispatcher=dispatcher):
                    result=run_ops(self.root,'verify','--json',*flags,dispatcher=dispatcher)
                    self.assertEqual(result.returncode,4,result.stdout+result.stderr)
                    self.assertEqual(json.loads(result.stdout)['error'],{'code':'E_REGISTRY_INVALID','message':'hub layout is invalid'})
    def test_scan_two_runs_and_registry_immutable(self):
        before=self.path.read_bytes()
        data,_,code=self.invoke(verify,mode='scan',confirmed='synthetic scan twice')
        self.assertEqual(code,0)
        self.assertEqual(data['results'][0]['status'],'pass')
        self.assertEqual(before,self.path.read_bytes())
    def test_missing_dependency_is_actionable_failure(self):
        missing=self.root/'python-missing-yaml'
        missing.write_text('#!/bin/sh\nexit 1\n');missing.chmod(0o755)
        result=subprocess.run(['bash',str(Path(__file__).resolve().parents[1]/'bin/check-dev-deps.sh')],
            env={**os.environ,'PYTHON':str(missing)},capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('PyYAML is required',result.stderr)

if __name__=='__main__':unittest.main()
