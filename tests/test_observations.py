"""Isolated observation and freshness contracts; no live platform or ops probes."""
import datetime
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent))
import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
import scan_registry as scan
from hub_observations import observe_date, observe_git, observe_header


class ObservationTests(unittest.TestCase):
    def test_git_errors_are_unknown_not_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, '.git').mkdir()
            outcomes = [subprocess.CompletedProcess([], 128, '', 'synthetic error'),
                        subprocess.TimeoutExpired('git', 30), FileNotFoundError('missing')]
            for result in outcomes:
                kwargs = {'side_effect': result} if isinstance(result, Exception) else {'return_value': result}
                with self.subTest(result=result), patch.object(scan.subprocess, 'run', **kwargs):
                    repo, dirty, err = scan.git_state(tmp)
                    self.assertTrue(err)
                    self.assertEqual((repo, dirty), (True, False))
                    observation = observe_git(tmp)
                    self.assertIsNone(observation.dirty)
                    self.assertIsNone(observation.repo)
                    self.assertEqual(observation.status, 'unknown')

    def test_real_linked_worktree_clean_dirty(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo, work = Path(tmp, 'repo'), Path(tmp, 'linked')
            env = dict(os.environ, GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1')
            def git(*args):
                return subprocess.run(['/usr/bin/git', *map(str, args)], check=True,
                                      capture_output=True, text=True, env=env)
            git('init', repo)
            git('-C', repo, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                'commit', '--allow-empty', '-m', 'synthetic fixture')
            git('-C', repo, 'worktree', 'add', work, '-b', 'fixture')
            self.assertTrue((work / '.git').is_file())
            self.assertEqual(scan.git_state(str(work)), (True, False, None))
            (work / 'dirty').write_text('fixture')
            self.assertEqual(scan.git_state(str(work)), (True, True, None))

    def test_unknown_is_explicit_and_drift_uses_exact_unit(self):
        import yaml
        from harness_config import load_config
        from ops_runtime_core import load_hub_registry
        from hub_observations import GitObservation
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            lf.prepare_hub(root)
            units=[]
            for name in ('a','alpha'):
                (root/name).mkdir()
                units.append(dict(name=name,primary_path=name,purpose='fixture',kind='project',
                    lifecycle='active',sensitivity='high',git={'repo':name=='alpha'}))
            lf.write_registry_text(root,yaml.safe_dump(dict(meta=dict(version=1,default_deny=[],kinds=['project'],
                lifecycles=['active'],sensitivity_levels=['high']),units=units)))
            registry=load_hub_registry(root)
            config=load_config(root)
            with patch.object(scan,'observe_git',return_value=GitObservation(None,None,'error')):
                data,rows,_,_=scan.collect(root,registry,config)
            self.assertTrue(data['observation_incomplete'])
            self.assertEqual(data['drift'],[])
            with patch.object(scan,'observe_git',return_value=GitObservation(False,False)):
                data,rows,_,_=scan.collect(root,registry,config)
            hit=next(d for d in data['drift'] if d['kind']=='git.repo')
            self.assertEqual(hit['unit'],'alpha')

    def test_invalid_future_missing_read_error_symlink_loop_and_boundary_dates(self):
        pattern = r'(\d{4}-\d{2}-\d{2})'
        today = datetime.date.today()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'CONTEXT.md')
            for date, status, age in [('2031-99-99', 'invalid-date', None), ('2999-01-01', 'future-date', None),
                                      (today.isoformat(), 'observed', 0),
                                      ((today-datetime.timedelta(days=14)).isoformat(), 'observed', 14),
                                      ((today-datetime.timedelta(days=15)).isoformat(), 'observed', 15)]:
                path.write_text(date)
                with self.subTest(date=date):
                    observed = observe_header(path, pattern)
                    self.assertEqual(observed.status, status)
                    if age is not None:
                        self.assertEqual(observed.age_days, age)
            path.write_text('no date here')
            self.assertEqual(observe_header(path, pattern).status, 'missing-date')
            path.unlink()
            self.assertEqual(observe_header(path, pattern).status, 'missing-file')
            path.mkdir()
            self.assertEqual(observe_header(path, pattern).status, 'read-error')
            loop = Path(tmp, 'SESSION_LOG.md')
            loop.symlink_to('SESSION_LOG.md')
            self.assertEqual(observe_header(loop, r'###\s+(\d{4}-\d{2}-\d{2})').status, 'read-error')
            self.assertEqual(observe_date(None).status, 'missing-date')


if __name__ == '__main__':
    unittest.main(verbosity=2)
