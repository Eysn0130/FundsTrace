"""Three measured window cuts. The V4 reader event can describe only its own attempt."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import paired_trials as paired
import reader_cost as costs

BASE = Path(__file__).resolve().parents[1]/'evidence'
HISTORICAL = '355ffd673fd9a07fe84989e8c91e6e54bbef83d24450d5ee9c662dc849cc5b1a'


class Cuts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        first = (BASE/'ft25_pinned_ab_cut.json').read_bytes()
        if paired.sha(first) != HISTORICAL:
            raise ValueError('original cut changed')
        cls.original = paired.decode(first)
        cls.mixed, _ = paired.read(BASE, 'mix_resident_ab')
        cls.observed, fingerprint = paired.read(BASE, 'topo_spread_ba')
        if fingerprint != '43cc82caec6db5e0ba37132bed8dd48ef433ac64f07bfb3fb64295d1d629732d':
            raise ValueError('V4 cut changed')

    def test_equal_length_does_not_identify_an_attempt(self):
        requests, prefixes, inputs = set(), set(), set()
        for d in (self.original, self.mixed, self.observed):
            row = d['cases']['window']
            inputs.add(row['request_sha256'])
            last = row['two']['posts'][-1]
            requests.add(last['sha256'])
            prefixes.add(last['response']['prefix_sha256'])
            cutoff = row['cutoff']
            self.assertEqual(last['response']['prefix_sha256'], cutoff['prefix_sha256'])
            self.assertEqual(last['response']['size'], cutoff['observed_bytes'])
            self.assertEqual((cutoff['limit_bytes'], cutoff['observed_bytes']), (131072, 131073))
            self.assertIs(cutoff['complete_body'], False)
            self.assertTrue({'done', 'sha256', 'timings'}.isdisjoint(last['response']))
            review = row['two']['review']
            self.assertEqual((review['stage'], review['review_reason']),
                             ('native_response_over_budget', 'input_over_budget'))
            self.assertEqual(len(review['tools']), 7)
            self.assertFalse(review['terminal_match'])
            self.assertEqual(row['adoptions'], 0)
        self.assertEqual(tuple(map(len, (inputs, requests, prefixes))), (1, 3, 3))

    def test_no_measured_parser_or_tokens_for_ninth_reply(self):
        row = costs.case(self.observed, 'window')
        self.assertEqual(row['native_reads'], 8)
        self.assertEqual(row['measured_native_parser_ns'], 3510307)
        self.assertEqual(row['final']['branch'], 'bounded_prefix')
        for k in ('measured_parser_ns', 'native_response', 'server'):
            self.assertIsNone(row['final'][k])
        for k in ('verified', 'gateway', 'measured_financial_write'):
            self.assertIsNone(row[k])
        self.assertEqual(row['final']['remaining_s'], 1199.092442)
        self.assertEqual(row['exceptions'], [])

    def test_exception_applies_to_issuer_only(self):
        self.assertNotIn('parser', self.original)
        self.assertNotIn('parser', self.mixed)
        event = costs.case(self.observed, 'issuer')['final']
        self.assertEqual((event['branch'], event['measured_parser_ns']), ('mixed_other_tool', 758570))
        for edit in ('append', 'drop', 'misplace', 'time'):
            changed = deepcopy(self.observed)
            readings = changed['parser']
            last = next(r for r in readings if r['case'] == 'window' and r['seq'] == 36)
            if edit == 'append':
                readings.append(deepcopy(last))
            elif edit == 'drop':
                readings.remove(last)
            elif edit == 'misplace':
                wrong = next(r for r in readings if r['case'] == 'issuer' and r['seq'] == 17)
                wrong['case'] = 'window'
            else:
                changed['phases']['window']['chats'][-1]['server_counters_present'] = True
            with self.assertRaises(ValueError):
                costs.case(changed, 'window')


if __name__ == '__main__':
    unittest.main()
