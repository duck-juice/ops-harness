"""AT-46 synthetic definition. Live scheduler inspection is env-contract only."""
import sys
import tempfile
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
from harness_layout import load_layout
from harness_verify import at,schedule_result

class ScheduleTests(unittest.TestCase):
    @at(('AT-46','schedule'))
    def test_synthetic_schedule_same_entrypoint_root_path_executor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'hub'
            lf.prepare_hub(root,executor=False)
            # The schedule runs the core entrypoint the hub's layout names (no scheduler is executed).
            entry=load_layout(root).core_entry()
            payload=dict(ProgramArguments=[str(entry),'scan','--log'],
                         EnvironmentVariables=dict(OPS_HUB_ROOT=str(root),PATH='/usr/bin:/bin'))
            self.assertEqual(schedule_result(root,payload,sys.executable)['status'],'pass')
            # An explicit entry (the core inside the hub) replaces the layout's own answer.
            inside=lf.core_path(root)/'bin'/'ops'
            payload['ProgramArguments']=[str(inside),'scan','--log']
            self.assertEqual(schedule_result(root,payload,sys.executable,entry=inside)['status'],'pass')
            for argv in [['python3','scan_registry.py',str(root)],[str(inside),'scan'],[str(entry),'scan','--log']]:
                with self.subTest(argv=argv):
                    payload['ProgramArguments']=argv
                    self.assertEqual(schedule_result(root,payload,sys.executable,entry=inside)['status'],'fail')
            payload['ProgramArguments']=[str(inside),'scan','--log']
            for environment,executor in [(dict(OPS_HUB_ROOT=str(root),PATH=''),sys.executable),
                                         (dict(OPS_HUB_ROOT=str(root.parent),PATH='/usr/bin'),sys.executable),
                                         (dict(OPS_HUB_ROOT=str(root),PATH='/usr/bin'),'relative-python')]:
                with self.subTest(environment=environment,executor=executor):
                    payload['EnvironmentVariables']=environment
                    self.assertEqual(schedule_result(root,payload,executor,entry=inside)['status'],'fail')

if __name__=='__main__':unittest.main()
