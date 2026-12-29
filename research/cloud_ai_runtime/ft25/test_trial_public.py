"""Synthetic join checks. The measured projections require the original sealed runs."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
from trial_public import (ARCHIVE, BASE, BUDGET, FILE, FIRST, MIXED, ONE, POST, Q, TOPOLOGY,
                          bind_workers, decode, inspect, require_order, verify_parser, verify_phases)
from wave_public import numeric, source


def fixture():
    workers, cases = [], {}

    def start(kind, role, arm):
        n = 10+len(workers)
        w = dict(case=kind, role=role, arm=arm, pid=n, parent=5, port=100+n,
                 born_ticks=n+10, ready_s=1, stopped_s=2)
        workers.append(w)
        return w

    def post(w):
        p = {k: w[k] for k in ('role', 'pid', 'parent', 'port', 'born_ticks')}
        if w['role'] == Q:
            p.update(path=POST, cli=dict(pid=100+w['pid'], parent=5, born_ticks=500))
        else:
            p.update(path=ONE)
        return p

    for k in ('window', 'issuer'):
        d1 = start(k, FIRST[0], 'single')
        first = start(k, FIRST[0], 'two') if k == 'window' else d1
        pair = [post(first), post(start(k, FIRST[1], 'two')), post(start(k, Q, 'two'))]
        cases[k] = dict(single=dict(posts=[post(d1)]), two=dict(posts=pair))
    return dict(name=MIXED[0], workers=workers, order=list(cases), cases=cases)


class TrialObservation(unittest.TestCase):
    def test_alias_injection_and_lifecycle(self):
        doc = fixture()
        bind_workers(doc, project=True)
        bind_workers(doc, project=False)
        self.assertEqual([w['pid'] for w in doc['workers']], list(range(1001, 1008)))
        for field, value in [('pid', 3), ('born_ticks', 0), ('port', 99), ('parent', 2),
                             ('role', Q), ('case', 'issuer'), ('arm', 'unknown')]:
            bad = deepcopy(doc)
            bad['workers'][0][field] = value
            with self.assertRaises((KeyError, ValueError)):
                bind_workers(bad, project=False)

    def test_unclaimed_or_cross_case_process(self):
        for event in ('duplicate', 'unmapped', 'parent', 'other_case', 'other_role', 'orphan'):
            d = fixture()
            w = d['workers']
            posts = d['cases']['window']['two']['posts']
            if event == 'duplicate':
                w[1]['pid'] = w[0]['pid']
            elif event == 'unmapped':
                d['diagnostic'] = dict(pid=1)
            elif event == 'parent':
                posts[-1]['cli']['parent'] = 1
            elif event == 'other_case':
                posts[0] = d['cases']['issuer']['single']['posts'][0].copy()
            elif event == 'other_role':
                posts[0]['role'] = Q
            else:
                posts.pop()
            with self.assertRaises((ValueError, KeyError)):
                bind_workers(d, project=True)

    def test_order_and_workload_preserved(self):
        for name in MIXED+TOPOLOGY:
            family, mode, order = name.split('_')
            d = dict(name=name, mode=mode if family == 'mix' else 'reference',
                     order=['window', 'issuer'] if order == 'ab' else ['issuer', 'window'],
                     version='ft25-mixed-3' if family == 'mix' else 'ft25-topology-4',
                     cloud2=ARCHIVE, transport=FILE, overall_seconds=BUDGET)
            require_order(name, d)
            for edit in (dict(order=d['order'][::-1]), dict(mode='other'), dict(transport='0'*64),
                         dict(overall_seconds=BUDGET+1), dict(version='earlier'), dict(cloud2='1'*40)):
                with self.assertRaises(ValueError):
                    require_order(name, dict(d, **edit))

    def test_producer_vocabulary(self):
        d = decode((BASE/'ft25_reference_ab.json').read_bytes())
        self.assertGreater(inspect(d), 0)
        for change in (dict(text='unreleased'), dict(name='unknown'), dict(total_s=float('nan')),
                       dict(wait=-2**56)):
            with self.assertRaises(ValueError):
                inspect(dict(d, **change))

    def test_accounting_cannot_substitute_inference_or_a_clock(self):
        parts = dict(full=2, load=.5, tool_excl_tokenize=0, serialization=.1, lease_lock=.1,
                     chat=0, first=1, tokenize=.2, unassigned=.1)
        row = dict(total_s=6, prep_s=.8, post_lease_readback_s=.2, single=dict(full_s=2),
                   two=dict(posts=[], elapsed_s=1.1, full_s=2))
        timing = dict(case_total_s=6, paired_logged_s=1.1, paired_tail_after_last_body_s=.5,
                      measured_arm_s=dict(single=parts, two=parts.copy()), chats=[], between_arms_s=1)
        verify_phases(row, timing)
        for field in ('chat', 'tokenize', 'unassigned', 'full'):
            bad = deepcopy(timing)
            bad['measured_arm_s']['two'][field] += .1
            with self.assertRaises(ValueError):
                verify_phases(row, bad)

    def test_missing_parser_coverage(self):
        doc = dict(order=['issuer'], cases={'issuer': dict(two={
            'posts': [dict(path=POST, response={'error': None, 'sha256': 'd'*64}, seq=3)],
            'review': {'terminal_match': False}})}, parser=[])
        with self.assertRaises(ValueError):
            verify_parser(doc)
        seen = dict(case='issuer', origin='native', seq=3, closing_ns=None, elapsed_ns=0,
                    parser_result='returned', response_sha256='d'*64)
        verify_parser(dict(doc, parser=[seen]))
        for history in ([seen, seen], [dict(seen, seq=4)], [dict(seen, case='window')],
                        [dict(seen, origin='gateway')], [dict(seen, closing_ns=1)]):
            with self.assertRaises(ValueError):
                verify_parser(dict(doc, parser=history))

    def test_source_revision_and_invalid_counts(self):
        self.assertNotEqual(source(1, 'shipment reference').source,
                            source(2, 'shipment reference').source)
        for bad in (True, None, -1, float('inf'), 2**53):
            with self.assertRaises(ValueError):
                numeric([1, 2, bad])

    def test_mixed_delivery_is_not_a_new_evidence_read(self):
        from trial_public import delivered, pin
        path = BASE/'ft25_mix_serial_ab.json'
        self.assertEqual(pin(path), 'e0d696a88801310202d6ae3d5c54e98681d3a00c44762c402da87290fb9db682')
        doc = decode(path.read_bytes())
        row = doc['cases']['issuer']
        p, c = row['two'], row['outcome']['product_review_counters']
        allowed = ('case_db_drill', 'case_db_summary', 'case_db_schema')
        self.assertEqual((len(p['review']['tools']), c['review_tool_refused'],
                          c['review_tools_forwarded']), (6, 1, 5))
        self.assertEqual(delivered(p, allowed, c), doc['delivery_sha256']['issuer'])
        for k in ('review_tool_refused', 'review_tools_forwarded', 'review_tools_executed'):
            with self.assertRaises(ValueError):
                delivered(p, allowed, dict(c, **{k: c[k]+1}))
        for change in ('duplicate', 'reorder', 'missing', 'result', 'time', 'role', 'position'):
            two = deepcopy(p)
            tools = two['review']['tools']
            if change == 'duplicate':
                tools[3]['call_id_sha256'] = tools[2]['call_id_sha256']
            elif change == 'reorder':
                tools[3], tools[4] = tools[4], tools[3]
            elif change == 'missing':
                tools.pop()
            elif change == 'result':
                tools[-1]['result_sha256'] = tools[0]['result_sha256']
            elif change == 'time':
                tools[1]['delivery_sent_s'] += .1
            elif change == 'role':
                tools[2]['name'] = 'unregistered'
            else:
                tools[0]['turn'] = 2
            with self.assertRaises(ValueError, msg=change):
                delivered(two, allowed, c)

    def test_foreground_rechecks_its_own_page_and_binding(self):
        from trial_public import validate_wave
        doc = decode((BASE/'ft25_mix_serial_ab.json').read_bytes())
        validate_wave(doc)
        for change in ('citation', 'page', 'worker', 'memory', 'queue', 'tokens', 'rank'):
            bad = deepcopy(doc)
            wave = bad['wave']
            data = wave['front']
            a, b = data['turns']
            if change == 'citation':
                a['citation_verified'] = not a['citation_verified']
            elif change == 'page':
                a['page'] = b['page']
            elif change == 'worker':
                a['legs'][0]['worker'] = b['legs'][1]['worker']
            elif change == 'memory':
                data['pressure']['oom'] += 1
            elif change == 'queue':
                wave['timing']['paired_wait_s'] += 1
            elif change == 'tokens':
                a['legs'][1]['timings']['prompt_n'] += 1
            else:
                a['ranks'][0][0] = 1
            with self.assertRaises(ValueError):
                validate_wave(bad)
