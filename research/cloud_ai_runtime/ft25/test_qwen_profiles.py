"""Qwen profile controls using published digest shapes. No inference or invocation."""
from copy import deepcopy
import unittest

import qwen_profiles as q


def front():
    # Bare public event shapes with invented clocks and a private synthetic worker alias.
    public = q.decode((q.P/'evidence/dsh-dev.json').read_bytes())['product1']['chat']
    events = deepcopy(public['native'])
    for i, event in enumerate(events):
        used = event['usage']
        total = used['prompt_tokens']
        times = dict(prompt_n=total, predicted_n=used['completion_tokens'], cache_n=0,
                     prompt_ms=3., predicted_ms=4.)
        event.update(pid=7, bytes=900, start_ns=(5+17*i)*10**6, end_ns=(14+17*i)*10**6,
                     ms=9., first_ms={'content' if i else 'tool_calls': 4.},
                     preflight_ms=1., comparison=event['request'], withdrawn=False,
                     budget=dict(window=32768, estimate=22, material=42, rendered=total,
                                 prompt_sha256='5'*64, reserved=256), timings=times)
    paths = ['/mcp']*4+[q.CALL, '/mcp', q.CALL]
    return dict(answer='V-240 [R1]', events=events, delivered=True, ms=50., first_upstream_ms=9.,
                methods=q.METHODS+['tools/call'],
                tools=[dict(name=q.TOOL, facts_sha256=q.sha(q.DOCS[0].encode()),
                            call_sha256='3'*64, tool_ms=.25)],
                exchange=[dict(path=p, elapsed_ms=10. if p == q.CALL else 1.) for p in paths]), public


class Profiles(unittest.TestCase):
    def read(self, example):
        row, old = example
        return q.turn(row, old, None, {'pid': 7}, 'front')

    def test_separate_first_content_from_tool(self):
        turn = self.read(front())
        self.assertEqual(turn['upstream_first_tool_ms'], 9.)
        self.assertEqual(turn['upstream_first_text_ms'], 26.)
        self.assertTrue(turn['correct'])
        self.assertEqual(turn['after_native_ms'], 19.)
        self.assertIsNone(turn['calls'][0]['speculation'])

    def test_packet_and_delivery(self):
        for f in (lambda row: row['events'].pop(),
                  lambda row: row['tools'][0].update(facts_sha256='8'*64),
                  lambda row: row['tools'].append(row['tools'][0]),
                  lambda row: row.update(delivered=False),
                  lambda row: row['methods'].append('tools/call'),
                  lambda row: row['exchange'].reverse(),
                  lambda row: row.update(ms=240001)):
            example = front()
            f(example[0])
            with self.assertRaises(ValueError):
                self.read(example)

    def test_worker_tokens_and_order(self):
        for f in (lambda row: row.update(pid=8),
                  lambda row: row.update(withdrawn=True),
                  lambda row: row['budget'].update(rendered=400),
                  lambda row: row['budget'].update(window=16384),
                  lambda row: row['budget'].update(reserved=255),
                  lambda row: row['timings'].update(cache_n=1),
                  lambda row: row['timings'].update(predicted_n=True),
                  lambda row: row['usage'].update(total_tokens=1),
                  lambda row: row.update(end_ns=1000)):
            example = front()
            f(example[0]['events'][0])
            with self.assertRaises(ValueError):
                self.read(example)

    def test_correlation_alias_is_not_wire_equality(self):
        a = self.read(front())
        b = deepcopy(a)
        b['calls'][-1]['request'] = '7'*64
        b['calls'][-1]['prompt'] = '6'*64
        result = q.compare(dict(front=a, blind=None), dict(front=b, blind=None))['front']
        self.assertEqual(result['comparison'], [True, True])
        self.assertEqual(result['request'], [True, False])
        self.assertEqual(result['prompt'], [True, False])
        self.assertTrue(result['same_delivery'])

    def test_memory_refusal_is_not_a_completion(self):
        event = dict(event='failed', profile='slots', role=q.QWEN, elapsed_ms=2., error=q.DENIAL)
        x = q.profile([event], {}, None, set())
        self.assertEqual(x['correct'], 0)
        self.assertIsNone(x['worker'])
        self.assertEqual(x['failure'], 'memory_guard')
        self.assertFalse(x['complete'])
        with self.assertRaises(ValueError):
            q.profile([{**event, 'profile': 'stock'}], {}, None, set())

    def test_original_contract_and_rejected_review(self):
        self.assertFalse(q.correct('blind', 'missing', 'a'))
        self.assertFalse(q.correct('blind', '{"choice":"a","choice":"b"}', 'a'))
        self.assertFalse(q.correct('front', 'V-240', None))
        self.assertTrue(q.correct('blind', '{"choice":"b"}', 'b'))
        self.assertEqual(q.launch_args('threads1')[:4], ['--threads-batch', '1', '--threads', '4'])


if __name__ == '__main__':
    unittest.main()
