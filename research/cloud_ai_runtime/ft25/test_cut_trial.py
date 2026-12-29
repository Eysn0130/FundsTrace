"""Public M38 wire controls and independent synthetic parser, identity and timing mutations."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import cut_trial as c

CHAIN = '6f4c75fcd5cd1c170c8c5bd88ed49b368880a20ee826e540bac7a3bdff3a2860'
TOOLS = ('balance_recount', 'case_db_drill', 'case_db_query', 'case_db_schema',
         'case_db_summary', 'route_bounds', 'window_outflows')


def control():
    path = c.public.BASE/'ft25_pinned_ab_cut.json'
    c.check(c.pin(path) == c.M38, 'changed reference')
    row = c.decode(path.read_bytes())['cases']['window']
    # Exercise the projection on a fixed public receipt. The live validator
    # loads the whole pinned development archive separately by SHA-256.
    old = dict(sources=row['source'], presentation=row['presentation'])
    for a in ('single', 'two'):
        old[a] = dict(first={k: dict(response_sha256=v['sha256'])
                            for k, v in row[a]['native'].items()})
    old['two']['review'] = dict(offered=TOOLS)
    timing = dict(chats=[dict(response=None, remaining_return_s=1250.919398,
                              complete=False, server_counters_present=False)])
    return row, old, timing


class Cut(unittest.TestCase):
    def test_unchanged_public_control(self):
        row, old, timing = control()
        before = c.encode(row)
        self.assertEqual(c.check_cut('window', row, old, timing), CHAIN)
        self.assertEqual(c.encode(row), before)

    def test_never_reconstruct_completion(self):
        for field, change in [('sha256', 'a'*64), ('usage', {}), ('timings', {}), ('done', True),
                              ('finish', 'stop'), ('chunk_bytes', 131072), ('size', 131074),
                              ('error', 'timeout'), ('prefix_sha256', 'b'*64), ('after_s', 1801)]:
            row, old, timing = control()
            row['two']['posts'][-1]['response'][field] = change
            with self.assertRaises(ValueError, msg=field):
                c.check_cut('window', row, old, timing)

    def test_no_response_or_authority_from_prefix(self):
        for field, change in [('response', 'c'*64), ('complete', True),
                              ('server_counters_present', True), ('remaining_return_s', 0)]:
            row, old, timing = control()
            timing['chats'][-1][field] = change
            with self.assertRaises(ValueError, msg=field):
                c.check_cut('window', row, old, timing)
        for field in ('gate_passed', 'complete_investigation', 'score'):
            row, old, timing = control()
            row['outcome'][field] = True
            with self.assertRaises(ValueError, msg=field):
                c.check_cut('window', row, old, timing)

    def test_bind_ordered_results_and_source(self):
        for mutation in ('grant', 'duplicate', 'order', 'earlier_cut', 'judge', 'evidence', 'cap', 'clock'):
            row, old, timing = control()
            p = row['two']['posts']
            tools = row['two']['review']['tools']
            if mutation == 'grant':
                old['two']['review']['offered'] = TOOLS[:-2]
            elif mutation == 'duplicate':
                tools[2]['result_sha256'] = tools[1]['result_sha256']
            elif mutation == 'order':
                tools[2], tools[3] = tools[3], tools[2]
            elif mutation == 'earlier_cut':
                next(x for x in p if x['path'] == c.POST)['response']['done'] = False
            elif mutation == 'judge':
                p[0]['response']['usage']['output_tokens'] = 1
            elif mutation == 'evidence':
                row['request_bytes'] -= 1
            elif mutation == 'cap':
                row['cutoff']['limit_bytes'] += 1
            elif mutation == 'clock':
                p[-1]['overall_left_s'] -= 1
            with self.assertRaises(ValueError, msg=mutation):
                c.check_cut('window', row, old, timing)

    def test_only_complete_parser_inputs(self):
        def emit(event, t, **values):
            return dict(event=event, case='window', arm='two', t=t, **values)
        first, cut = 'a'*64, 'b'*64
        events = [emit('send', 1, seq=3, path=c.POST), emit('response', 2, seq=3, sha256=first),
                  emit('framing', 3, body=first, line=None, elapsed_ns=4, result='returned'),
                  emit('send', 4, seq=5, path=c.POST), emit('response', 5, seq=5, sha256=cut)]
        cases = dict(window=dict(cutoff=dict(prefix_sha256=cut), two=dict(posts=[dict(seq=5)])))
        before = deepcopy(events)
        self.assertEqual([x['seq'] for x in c.preceding(events, cases)], [3])
        self.assertEqual(events, before)
        for change in (events[:-2], events[:2]+events[3:], events+[emit('closing_generated', 6)],
                       events+[emit('framing', 6, body=cut, line=5, elapsed_ns=4, result='other')],
                       events[:2]+[dict(events[2], body=cut)]+events[3:]):
            with self.assertRaises(ValueError):
                c.preceding(change, cases)

    def test_vocabulary_and_profile(self):
        shape = dict(name='mix_resident_ab', failure_profile=c.PROFILE,
                     frozen_observer='incomplete_stream', eligible_for_speedup=False,
                     cases=[{'name': 'case_db_query'}])
        self.assertGreater(c.inspect(shape), 0)
        for key, value in [('failure_profile', 'future'), ('new_object', {}),
                           ('name', 'other_tool'), ('elapsed_s', float('inf'))]:
            with self.assertRaises(ValueError):
                c.inspect(dict(shape, cases=[{key: value}]))


if __name__ == '__main__':
    unittest.main()
