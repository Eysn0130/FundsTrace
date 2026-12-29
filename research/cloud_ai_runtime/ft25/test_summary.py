"""The host's last terminal match may belong solely to the blind pass."""
from pathlib import Path
import json
import sys
import unittest

sys.path.insert(0,str(Path(__file__).parent))
from box_v2 import SKILL
from summary import qualify


class Boundary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report=json.loads((Path(__file__).parent.parent/'evidence/ft25_v1_ab.json').read_bytes())

    def test_blind_http_match_is_insufficient(self):
        item=self.report['cases']['issuer']
        self.assertTrue(item['two']['review']['terminal_match'])
        self.assertEqual(item['outcome']['status'],'procedure_mismatch')
        self.assertFalse(item['outcome']['complete_investigation'])
        self.assertEqual(item['outcome']['product_review_counters']['review_terminal_matched'],0)
        self.assertFalse(item['outcome']['gate_passed'])
        self.assertIsNone(item['outcome']['score'])

    def test_window_identity_and_missing_exposure(self):
        item=self.report['cases']['window']
        result=item['outcome']
        self.assertTrue(result['complete_investigation'])
        self.assertEqual(result['matched_send_prefix'],7)
        self.assertFalse(result['gate_passed'])
        row=item['two']['review']['tools'][0]
        self.assertTrue(row['archive_name_result_args_equal'])
        self.assertFalse(row['archive_call_id_equal'])
        item=json.loads(json.dumps(item))
        item['two']['review']['disclosed_after_blind']=False
        counts=result['product_review_counters']
        fake_archive={'two':{'posts':[],'review':{'deliveries':[]}}}
        self.assertFalse(qualify(item,{'counts':counts},fake_archive)['complete_investigation'])

    def test_local_procedure_digest(self):
        import hashlib
        src=Path(__file__).resolve().parents[3]/'resources/review-skills/pair-correspondence/SKILL.md'
        self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(),SKILL)


if __name__=='__main__':
    unittest.main()
