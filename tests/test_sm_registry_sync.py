#!/usr/bin/env python3
"""SM-V03: readonly v2 declaration/report and lock-free Git observation (paths from the test layout)."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from sm_support import hub, unit, registry, run, snapshot, hub_layout, output_path


class RegistrySync(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = hub(Path(self.tmp.name) / 'hub')
        self.alpha = self.root / 'alpha'
        self.layout = hub_layout(self.root)
        self.reg = self.layout.path('registry')
        self.report = output_path(self.root, 'registry_report')
        self.header = self.layout.report_header_prefix()
        self.revision = 'sha256:' + hashlib.sha256(self.reg.read_bytes()).hexdigest()
        self.report.write_text(self.header + self.revision + ' -->\n\n## Units\n\n## Drift\n- 없음\n')
        # ops scan appends to the layout's scan log; a readonly observer never runs a scan.
        self.marker = output_path(self.root, 'scan_log')

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        r = subprocess.run(['/usr/bin/git','--no-optional-locks','-C',str(self.alpha),*args], capture_output=True,text=True, env=dict(os.environ, GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL='/dev/null'))
        self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def test_readonly_registry_report_and_foreign_lock_legacy_options(self):
        self.git('init','-q')
        marker = self.reg.with_name('.registry.yaml.lock')
        marker.write_text('other owner\n')
        (self.alpha/'wip.txt').write_text('untracked')
        before = snapshot([self.reg, self.report, marker])
        for extra in ([], ['--dry-run'], ['--lock-timeout','0']):
            r = run(self.root, 'sm-registry-sync', self.alpha, '--registry',self.reg,*extra)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn('git.dirty=true', r.stdout)
            self.assertIn('registry 쓰기 없음', r.stdout)
            self.assertEqual(snapshot([self.reg,self.report,marker]), before)
            self.assertFalse(self.marker.exists())
        (self.alpha/'wip.txt').unlink()
        for name in ('AGENTS.md','CONTEXT.md','DECISIONS.md','SESSION_LOG.md'):
            self.git('add',name)
        self.git('-c','user.name=fixture','-c','user.email=fixture@example.com','commit','-qm','fixture')
        r = run(self.root,'sm-registry-sync',self.alpha)
        self.assertIn('git.dirty=false',r.stdout)

    def test_stale_index_bytes_mtime_and_foreign_index_lock_unchanged(self):
        self.git('init','-q')
        self.git('add','CONTEXT.md')
        self.git('-c','user.name=fixture','-c','user.email=fixture@example.com','commit','-qm','fixture')
        tracked = self.alpha/'CONTEXT.md'
        stat = tracked.stat()
        os.utime(tracked, ns=(stat.st_atime_ns,stat.st_mtime_ns+2000000000))
        index = self.alpha/'.git/index'
        before = snapshot([index,self.reg,self.report])
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(snapshot([index,self.reg,self.report]),before)
        lock=index.with_name('index.lock')
        self.assertFalse(lock.exists())
        lock.write_text('foreign index lock')
        locked=snapshot([lock])
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(snapshot([index,self.reg,self.report]),before)
        self.assertEqual(snapshot([lock]),locked)

    def test_v2_cached_registration_and_unknown_provenance(self):
        prefix=self.report.read_text().split('## Drift')[0]
        self.report.write_text(prefix+'## Drift\n- registration | - | new-path | undeclared_present\n\n## 루트 이물\n- item\n')
        before=snapshot([self.reg,self.report])
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertEqual(r.returncode,3,r.stderr)
        self.assertIn('현재 실측 아님',r.stdout)
        self.assertIn('registration',r.stdout)
        self.assertEqual(snapshot([self.reg,self.report]),before)
        r=run(self.root,'sm-registry-sync',self.alpha,'--dry-run')
        self.assertEqual(r.returncode,0,r.stderr)
        self.report.write_text(self.report.read_text().replace(self.revision,'sha256:'+'0'*64))
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertIn('stale/unknown',r.stdout)
        self.report.write_text('legacy generated output\n')
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertIn('unknown',r.stdout)
        self.assertNotIn('git.dirty=unknown',r.stdout)

    def test_invalid_registry_and_git_failure_are_explicit_unknown(self):
        before=self.reg.read_bytes()
        self.reg.write_text(before.decode().replace('repo: false','repo: false\n    dirty: false'))
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertNotEqual(r.returncode,0)
        self.assertIn('E_REGISTRY_INVALID',r.stderr)
        self.assertIn('unknown',r.stderr)
        self.reg.write_bytes(before)
        (self.alpha/'.git').write_text('gitdir: /nonexistent/synthetic-git\n')
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertEqual(r.returncode,2,r.stderr)
        self.assertIn('git.repo=unknown',r.stdout)
        self.assertIn('git 관측 실패',r.stderr)

    def test_generated_report_missing_symlink_hardlink_and_parent_alias(self):
        self.report.unlink()
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn('unknown (기존 스캔 기록 없음)',r.stdout)
        outside=Path(self.tmp.name)/'synthetic-protected-report.md'
        canary='SYNTHETIC_REGISTRY_ALIAS_CANARY'
        outside.write_text(self.header + self.revision + ' -->\n## Drift\n- registration | - | %s | undeclared_present\n' % canary)
        self.report.symlink_to(outside)
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertNotEqual(r.returncode,0)
        self.assertIn('E_POLICY_BLOCKED',r.stderr)
        self.assertNotIn(canary,r.stdout+r.stderr)
        self.report.unlink()
        os.link(outside,self.report)
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertNotEqual(r.returncode,0)
        self.assertIn('E_POLICY_BLOCKED',r.stderr)
        self.assertNotIn(canary,r.stdout+r.stderr)
        self.report.unlink()
        self.report.write_bytes(outside.read_bytes())
        # The report's parent directory (the state directory) becomes a symlink alias.
        parent=self.report.parent
        moved=Path(self.tmp.name)/'synthetic-state'
        parent.rename(moved)
        parent.symlink_to(moved,target_is_directory=True)
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertNotEqual(r.returncode,0)
        self.assertNotIn(canary,r.stdout+r.stderr)

    def test_ancestor_unit_repo_mismatch_and_unknown_target(self):
        registry(self.root,[unit('alpha',git={'repo':True})])
        r=run(self.root,'sm-registry-sync',self.alpha)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn('선언 불일치',r.stdout)
        sub=self.alpha/'src/deep'
        sub.mkdir(parents=True)
        r=run(self.root,'sm-registry-sync',sub)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn('alpha',r.stdout)
        outside=Path(self.tmp.name)/'outside'
        outside.mkdir()
        r=run(self.root,'sm-registry-sync',outside)
        self.assertNotEqual(r.returncode,0)
        link=self.reg.with_name('registry-link.yaml')
        link.symlink_to(self.reg)
        r=run(self.root,'sm-registry-sync',self.alpha,'--registry',link)
        self.assertNotEqual(r.returncode,0)


if __name__=='__main__':
    unittest.main(verbosity=2)
