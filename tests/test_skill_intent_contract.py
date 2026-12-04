"""Policy fixture checks. Actual root/skill text belongs to env-contract approval."""
import sys
from pathlib import Path
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
import layout_fixture as lf  # noqa: E402  (also puts lib/ on sys.path)
from harness_config import defaults_for
from harness_verify import at,policy_content_results

class SkillIntentContract(unittest.TestCase):
    @at(('AT-32','policy-content'))
    def test_fixture_required_policy_tokens_and_forbidden_direct_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            # The P7 token is the hub handoff directory of the selected layout.
            config=defaults_for(lf.prepare_hub(root/'hub'))
            self.assertEqual(config['policy']['required_tokens']['P7'],[lf.hub_layout(root/'hub').rel('hub_handoff_dir')+'/'])
            good='\n'.join(token for tokens in config['policy']['required_tokens'].values() for token in tokens)
            (root/'AGENTS.good.md').write_text(good+'\nregistry.yaml 읽지 않는다\n')
            self.assertEqual(policy_content_results((root/'AGENTS.good.md').read_text(),config)[0]['status'],'pass')
            (root/'AGENTS.bad.md').write_text('registry.yaml 읽기\n후보 본문 읽기\ncat CONTEXT.md\n')
            result=policy_content_results((root/'AGENTS.bad.md').read_text(),config)[0]
            self.assertEqual(result['status'],'fail')
            self.assertIn('P1',result['reason'])
            self.assertIn('P7',result['reason'])
            self.assertIn('forbidden',result['reason'])

if __name__=='__main__':unittest.main()
