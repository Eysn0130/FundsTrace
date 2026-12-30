"""Public M22 controls. All changes are on detached copies of published synthetic observations."""
from copy import deepcopy
import unittest

import cpu_foreground as fg


class Foreground(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = fg.archive('cli_series')
        cls.mixed = fg.archive('ft25_mixed_queue')
        cls.prior = fg.archive('mixed20')
        cls.workers = fg.queue.profiles(cls.prior)

    def test_projection(self):
        out = fg.audit()
        self.assertEqual(fg.sha(fg.public.encode(out)),
                         '86f9e7bc7354f670c04b3358a3f0846005ae8bcdd5b48873446f9ebfc9e1c1d3')
        self.assertIsNone(out['business_verified'])
        self.assertIsNone(out['measured_financial_write'])
        self.assertIs(out['adoption_authority'], False)
        self.assertEqual(out['chat']['client_before_post_flush'], 1)
        self.assertEqual(out['chat']['earliest_client_minus_post_flush_ns'], -68954)
        for k, v in out['chat']['modes'].items():
            self.assertEqual(v['correct'], 26)
            self.assertEqual(v['hits'], 20 if k == 'scoped' else 0)
            self.assertIsNone(v['switch_ms']['p95'])
            self.assertIsNone(v['cold_ms']['p95'])
        for v in out['mixed'].values():
            self.assertEqual((v['correct'], v['offers']), (22, 24))
            self.assertIsNone(v['chat_first_ms']['p95'])

    def test_exact_native_sums(self):
        for key, expected in (('buffered', (629774551, 114974466)),
                              ('uncached', (724355110, 114503117)),
                              ('scoped', (250638743, 114407417))):
            arms = [x for x in self.cli['runs'] if x['mode'] == key]
            totals = fg.pooled(arms)
            self.assertEqual(tuple(fg.micros(totals[k]) for k in ('prefill_ms','decode_ms')),
                             expected)
        for bad in (True, 0, 1.2345, float('inf')):
            with self.assertRaises(ValueError):
                fg.micros(bad)
        for field in ('prefill_ms', 'decode_ms'):
            bad = deepcopy(self.cli)
            bad['summary']['scoped'][field] += 0.001
            with self.assertRaises(ValueError):
                fg.chat(bad, self.workers[fg.QWEN])

    def test_each_wire_boundary(self):
        # Keep all six runs mutually equal. Comparison to just the first arm
        # would miss the substituted field.
        for field in ('request', 'native', 'effective'):
            bad = deepcopy(self.cli)
            for arm in bad['runs']:
                arm['rows'][0]['event'][field] = arm['rows'][1]['event'][field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                fg.chat(bad, self.workers[fg.QWEN])

    def test_ownership_and_clock(self):
        for index, edit in enumerate((
            lambda r:r.reverse(),
            lambda r:r.pop(),
            lambda r:r[9].update(case=1),
            lambda r:r[11].update(previous=r[10]['history']),
            lambda r:r[11]['event'].update(scope=r[10]['event']['scope']),
            lambda r:r[11]['event'].update(reuse=True),
            lambda r:r[9]['event']['timings'].update(cache_n=1),
            lambda r:r[3]['event'].update(rust_dispatch=1),
            lambda r:r[3]['event'].update(generation=2),
            lambda r:r[5].update(answer=r[9]['answer']),
            lambda r:r[1].update(correct=False),
            lambda r:r[2].update(cli_first_ms=r[2]['turn_ms']+1),
            lambda r:r[6].update(turn_ms=240001),
            lambda r:r[7]['event']['usage'].update(total_tokens=1),
            lambda r:r[3]['event']['budget'].update(window=16384),
        )):
            bad = deepcopy(self.cli)
            edit(bad['runs'][2]['rows'])
            with self.subTest(index=index), self.assertRaises(ValueError):
                fg.chat(bad, self.workers[fg.QWEN])

    def test_profile_and_pressure(self):
        for index, edit in enumerate((
            lambda a:a['run']['methods'].append('tools/call'),
            lambda a:a['pin']['meter'].update(survivors=1),
            lambda a:a['pin']['memory_events'].update(oom_kill=1),
            lambda a:a['worker'].update(slots=2),
            lambda a:a['pin']['code'].update({'ft-lab':'0'*64}),
            lambda a:a['run']['status'].update(starts=2),
            lambda a:a['rows'][0]['event'].update(fragment_count=1),
        )):
            bad = deepcopy(self.cli)
            edit(bad['runs'][-1])
            with self.subTest(index=index), self.assertRaises(ValueError):
                fg.chat(bad, self.workers[fg.QWEN])

    def test_mixed_refusals(self):
        for index, edit in enumerate((
            lambda a:a['rows'].reverse(),
            lambda a:a['rows'].pop(),
            lambda a:a['rows'][7].update(correct=True),
            lambda a:a['rows'][2].update(queue_ms=-1),
            lambda a:a['rows'][0]['legs'][fg.QWEN].update(worker=2),
            lambda a:a['rows'][0]['legs'][fg.QWEN]['timings'].update(cache_n=1),
            lambda a:a['rows'][1].update(vectors=a['rows'][0]['answer']),
            lambda a:a['rows'][6]['legs'][fg.FIRST[0]].update(response='f'*64),
            lambda a:a.update(eligible_skips=2),
            lambda a:a['meter'].update(immediate_survivors=1),
            lambda a:a['workers'][0].update(load_ms=1_000_000),
            lambda a:a['pressure'].update(oom=1),
        )):
            bad = deepcopy(self.mixed)
            edit(bad['attempts'][2])
            with self.subTest(index=index), self.assertRaises(ValueError):
                fg.mixed(bad, self.prior, self.workers)

    def test_grade_and_rates(self):
        for index, edit in enumerate((
            lambda d:d.update(measured_financial_write=False),
            lambda d:d.update(recorded_adoptions=1),
            lambda d:d['strategies']['resident'].update(correct=24),
            lambda d:d['strategies']['serial'].update(offers=22),
            lambda d:d['strategies']['resident'].update(correct_per_min=99),
            lambda d:d['strategies']['serial']['pooled_terminal_ms'].update(p95=1),
        )):
            bad = deepcopy(self.mixed)
            edit(bad)
            with self.subTest(index=index), self.assertRaises(ValueError):
                fg.mixed(bad, self.prior, self.workers)


if __name__ == '__main__':
    unittest.main()
