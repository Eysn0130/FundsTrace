"""Cross-position checks on the four closed V4 trials. Read public data only."""
from copy import deepcopy
from pathlib import Path
import unittest

import paired_trials as trials
import reader_cost

ROOT = Path(__file__).resolve().parents[1]/'evidence'


class Series(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.packed, cls.spread, cls.reverse, cls.last = [
            trials.read(ROOT, name)[0] for name in trials.TOPOLOGY
        ]

    def test_byte_aligned_work_only(self):
        for left, right in ((self.packed, self.spread), (self.last, self.reverse)):
            for case in trials.match(left, right)['cases']:
                self.assertIs(case['first_equal'], True)
                self.assertEqual(case['posts']['matched'], 7)
                self.assertEqual(case['common_chat_requests'], 2)
                self.assertEqual(case['matched_responses']['matched'], 0)
                self.assertEqual(case['tools']['matched'], 0)
                self.assertEqual(case['evidence']['matched'], 1)
                self.assertIs(case['exact_final_request'], False)
                self.assertEqual(case['left_common']['prompt_n'], case['right_common']['prompt_n'])
                self.assertEqual(case['left_common']['generated'], case['right_common']['generated'])
                for burst in (case['left_common'], case['right_common']):
                    self.assertEqual((burst['timed'], burst['reused']), (2, 0))

    def test_no_cross_order_join(self):
        for a, b in ((self.packed, self.reverse), (self.last, self.spread),
                     (self.spread, self.packed), (self.last, self.last)):
            with self.assertRaises(ValueError):
                trials.match(a, b)
        for name in ('weights', 'procedure', 'code', 'pins', 'server'):
            other = deepcopy(self.reverse)
            other[name] = None
            with self.assertRaises(ValueError):
                trials.match(self.last, other)

    def test_independent_failures(self):
        events = {v['kind']: v for v in trials.match(self.last, self.reverse)['cases']}
        self.assertIsNone(events['window']['exact_final_response'])
        self.assertIs(events['issuer']['exact_final_response'], False)
        for doc, elapsed in ((self.reverse, 758570), (self.last, 991879)):
            issuer = reader_cost.case(doc, 'issuer')
            window = reader_cost.case(doc, 'window')
            self.assertEqual((issuer['final']['branch'], issuer['final']['measured_parser_ns']),
                             ('mixed_other_tool', elapsed))
            self.assertEqual(window['native_reads'], 8)
            self.assertEqual(window['final']['branch'], 'bounded_prefix')
            for key in ('measured_parser_ns', 'server', 'native_response'):
                self.assertIsNone(window['final'][key])
            for case in (issuer, window):
                for key in ('gateway', 'verified', 'measured_financial_write'):
                    self.assertIsNone(case[key])

    def test_four_separate_cuts_for_same_input(self):
        raw = (ROOT/'ft25_pinned_ab_cut.json').read_bytes()
        self.assertEqual(trials.sha(raw), '355ffd673fd9a07fe84989e8c91e6e54bbef83d24450d5ee9c662dc849cc5b1a')
        mixed, _ = trials.read(ROOT, 'mix_resident_ab')
        inputs, calls, prefixes = set(), set(), set()
        for doc in (trials.decode(raw), mixed, self.reverse, self.last):
            row = doc['cases']['window']
            inputs.add(row['request_sha256'])
            call = row['two']['posts'][-1]
            calls.add(call['sha256'])
            cutoff = row['cutoff']
            self.assertEqual((cutoff['limit_bytes'], cutoff['observed_bytes']), (131072, 131073))
            self.assertEqual(call['response']['prefix_sha256'], cutoff['prefix_sha256'])
            self.assertIs(cutoff['complete_body'], False)
            self.assertIs(row['two']['review']['terminal_match'], False)
            prefixes.add(cutoff['prefix_sha256'])
        self.assertEqual((len(inputs), len(calls), len(prefixes)), (1, 4, 4))


if __name__ == '__main__':
    unittest.main()
