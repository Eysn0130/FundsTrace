"""Public receipt analysis must retain failed trials and unobserved phases."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).parent))
from metrics import burst,summarize,trial

SOURCE=Path(__file__).parent.parent/'evidence/ft25_registered_ab.json'


class Public(unittest.TestCase):
    def test_failure_in_denominator(self):
        d=summarize([SOURCE])['registered_ab']
        self.assertEqual((d['attempts'],d['complete'],d['adoptions']),(2,1,0))
        self.assertTrue(all(x['paired_d1_same_worker'] for x in d['cases'].values()))
        self.assertEqual(d['cases']['issuer']['stage'],'native_stream_rejected')
        self.assertEqual(d['cases']['window']['final_observed']['reused'],0)
        self.assertEqual(d['cases']['issuer']['early']['prompt_n'],4764)

    def test_missing_timing_is_not_zero(self):
        self.assertEqual(burst([dict(response={})]),dict(calls=1,timed=0))

    def test_duplicate_denominator(self):
        with self.assertRaises(ValueError):
            summarize([SOURCE,SOURCE])

    def test_missing_counter_and_wrong_evidence(self):
        doc=json.loads(SOURCE.read_bytes())
        entry=doc['cases']['window']
        entry['outcome']['product_review_counters']['review_terminal_matched']=0
        with self.assertRaises(ValueError):
            trial(doc)
        entry['outcome']['product_review_counters']['review_terminal_matched']=1
        entry['two']['posts'][0]['archive_post_equal']=False
        with self.assertRaises(ValueError):
            trial(doc)
