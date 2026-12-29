"""Synthetic negative controls for readback. No model timings or product qualification."""
from copy import deepcopy
from itertools import permutations
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import lookup_readback as rd

BUILD = rd.sha(b'synthetic control')
MATERIAL = rd.material()


def call(items, number, offset=0):
    encoded = rd.body(items).encode()
    fixture = [dict(ordinal=i, input_sha256=rd.sha(x.encode()), vector_sha256=rd.seal([x]), tokens=2)
               for i, x in enumerate(items, offset)]
    return dict(sequence=number, request=rd.sha(encoded), response=rd.seal(fixture), rows=fixture,
                request_bytes=len(encoded), response_bytes=40000, peak_kib=3, preflight_ms=1,
                elapsed_ms=4, queue_ms=1, ms=2, remaining_ns=(240000-number*10)*10**6)


def arm(name):
    inputs = rd.box.inputs(name, BUILD)
    n = 1
    rows = []
    for j in inputs['order']:
        batch = MATERIAL[j-1]
        chunks = [batch] if inputs['mode'] == 'packed' else [[t] for t in batch]
        requests = []
        for i, items in enumerate(chunks):
            n += 1
            requests.append(call(items, n, i))
        if j == 25:
            result = dict(released=False, citations=None, ranks=None, code='stale_owner')
        else:
            winners = list(permutations(range(3)))[(j-1) % 6]
            ranks = [[winner, (winner+1) % 3, (winner+2) % 3] for winner in winners]
            result = dict(released=True, code=None, ranks=ranks,
                          citations=[rd.sha(rd.DOCS[w].encode()) for w in winners])
        rows.append(dict(group=j, requests=requests, result=result, ms=800, readback_ms=2,
                         remaining_ns=239200000000, budget_ns=240000000000))
    m = {k: 3 for k in rd.METER}
    m.update(cpu_s=8, arm_wall_ms=22000, survivors=0, exit=0)
    return dict(name=name, observations=rd.seal([name]), material=rd.sha((rd.encode(inputs)+'\n').encode()),
                index=call(rd.DOCS, 1), launches=1, worker={k: 1 for k in rd.WORKER},
                setup_ms=1000, process_ms=21500, meter=m, groups=rows,
                pressure={k: 0 for k in rd.PRESSURE})


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.arms = list(map(arm, rd.ORDERS))

    def test_coverage(self):
        for a in self.arms:
            rd.validate_arm(a, BUILD)
        summary = rd.summarize(self.arms)
        self.assertTrue(summary['identical'] and summary['citations_exact'])
        self.assertFalse(summary['adopted'])
        self.assertIsNone(summary['measured_financial_write'])
        for mode in ('single', 'packed'):
            m = summary['modes'][mode]
            self.assertEqual((m['groups'], m['correct'], m['withheld']), (48, 144, 6))
            self.assertEqual(m['calls'], 152 if mode == 'single' else 52)
            self.assertEqual(m['input_tokens'], 312)

    def test_unknown_fields_and_metrics(self):
        for mutate in (lambda a: a.update(unrecognized=True), lambda a: a['meter'].update(survivors=1),
                       lambda a: a['worker'].update(identity='extra'), lambda a: a.update(launches=True),
                       lambda a: a['pressure'].update(oom_kill=1),
                       lambda a: a['meter'].update(cpu_s=float('nan'))):
            a = deepcopy(self.arms[1])
            mutate(a)
            with self.assertRaises(ValueError):
                rd.validate_arm(a, BUILD)

    def test_cross_arm_binding(self):
        with self.assertRaisesRegex(ValueError, 'identity'):
            rd.validate_arm(self.arms[1], rd.sha(b'another'))
        for invalid in [self.arms[:-1], self.arms[::-1], self.arms[:3]+[self.arms[0]]]:
            with self.assertRaisesRegex(ValueError, 'order'):
                rd.summarize(invalid)

    def test_gate_after_dispatch(self):
        for edit in [dict(code='ok'), dict(released=0), dict(released=True),
                     dict(citations=[]), dict(ranks=[[0, 1, 2]])]:
            a = deepcopy(self.arms[1])
            a['groups'][-1]['result'].update(edit)
            with self.assertRaisesRegex(ValueError, 'stale'):
                rd.validate_arm(a, BUILD)

    def test_lost_or_duplicate_request(self):
        for mutate in (lambda xs: xs.pop(), lambda xs: xs.reverse(),
                       lambda xs: xs.__setitem__(1, xs[0])):
            for key in ('requests', 'rows'):
                a = deepcopy(self.arms[key == 'rows'])
                g = a['groups'][0]
                mutate(g['requests'] if key == 'requests' else g['requests'][0]['rows'])
                with self.assertRaises(ValueError):
                    rd.validate_arm(a, BUILD)

    def test_late_or_double_charged(self):
        for patch in [dict(remaining_ns=0), dict(remaining_ns=240000000001), dict(elapsed_ms=15),
                      dict(queue_ms=5), dict(preflight_ms=6), dict(request_bytes=1)]:
            a = deepcopy(self.arms[2])
            a['index'].update(patch)
            with self.assertRaises(ValueError):
                rd.validate_arm(a, BUILD)
        for patch in [dict(budget_ns=240000000001), dict(ms=0), dict(readback_ms=1000)]:
            a = deepcopy(self.arms[3])
            a['groups'][1].update(patch)
            with self.assertRaises(ValueError):
                rd.validate_arm(a, BUILD)

    def test_drift_is_retained(self):
        for key, val in [('vector_sha256', BUILD), ('tokens', 7)]:
            arms = deepcopy(self.arms)
            arms[1]['groups'][-1]['requests'][0]['rows'][2][key] = val
            rd.validate_arm(arms[1], BUILD)
            summary = rd.summarize(arms)
            self.assertFalse(summary['identical'])
            self.assertTrue(summary['citations_exact'])
            self.assertEqual(summary['comparisons'][0]['rows_equal'][key], 74)

    def test_lose_rival_or_change_winner(self):
        arms = deepcopy(self.arms)
        observed = arms[1]['groups'][0]['result']
        observed['ranks'][0] = [0, 2, 1]
        rd.validate_arm(arms[1], BUILD)
        result = rd.summarize(arms)
        self.assertFalse(result['identical'])
        self.assertTrue(result['citations_exact'])
        observed['ranks'][0] = [1, 2, 0]
        with self.assertRaisesRegex(ValueError, 'rank'):
            rd.validate_arm(arms[1], BUILD)
        observed['citations'][0] = rd.sha(rd.DOCS[1].encode())
        rd.validate_arm(arms[1], BUILD)
        result = rd.summarize(arms)
        self.assertFalse(result['citations_exact'])
        self.assertEqual(result['modes']['packed']['correct'], 143)


if __name__ == '__main__':
    unittest.main()
