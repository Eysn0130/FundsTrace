"""Negative observer controls. Artificial clock data has no performance meaning."""
from copy import deepcopy
import unittest

import deadline_compare as reader
from deadline_observe import MS, SUPERVISOR
from deadline_live import RUNTIME
from driver import binding
from worker import FIRST, encode, sha

audit = reader.audit
spec = reader.spec


def digest(v):
    return sha(v.encode())


def at(n):
    return (1000+n)*MS


def example(mode='signal', n=3):
    approved = 'a'*64
    workers = 'b'*64
    ctx = dict(mode=mode, controller=approved, boot='c'*64, workers=workers)
    short = n == 3
    budget = 50 if short else 180000
    owner = binding(spec.owner())
    issued = digest(encode([spec.SCHEMA, SUPERVISOR, ctx, owner, spec.SOURCE, spec.REQUEST, n, budget, RUNTIME]))
    logical = digest('|'.join(('pair', owner, spec.SOURCE, issued, RUNTIME)))
    key = digest(encode([spec.SCHEMA, SUPERVISOR, ctx, logical, n, budget, spec.REQUEST, at(-4)]))
    signal = short and mode == 'signal'
    native = (dict(id=3, status='timeout', elapsed_ms=115, completed_legs=0) if short else
              dict(legs={r: dict(result=dict(response=digest(r))) for r in FIRST}))
    observed = dict(id=n, challenge=key, until_ns=at(budget), outcome='expired' if short else 'observed',
                    checked_ns=at(50 if signal else 120), responses=None if short else [digest(r) for r in FIRST])
    return dict(job=n, context=ctx, minted=dict(challenge=key, minted_ns=at(-4)), begin=at(-5),
                native=native, origin=at(0), end=at(budget), submitted=at(1), written=at(2), native_ns=at(116),
                reaped_ns=at(117) if short else None, notice=observed, notice_ns=at(51 if signal else 121),
                callback_ns=None if signal else at(118), finished=at(123), released=at(125),
                broken=False, eligible_comparison=not short)


def inspect(v, boots=None):
    mode = v['context']['mode']
    stamp = audit.challenge(v, mode, 'a'*64, 'b'*64, set() if boots is None else boots)
    return audit.short(v, mode, stamp) if v['job'] == 3 else stamp


def healthy(n):
    ans = [dict(role=role, response=digest(role), choice='d'*64, probabilities='e'*64,
                confidence=0.5, correct=(role == FIRST[0]), equal=True,
                start_ns=10*MS, duration_ns=80*MS, input_tokens=59, output_tokens=0) for role in FIRST]
    observed = dict(replies=ans, both_correct=False, queue_ms=2.0, overlap_ns=80*MS,
                    submitted_to_return_ns=116*MS, through_check_ns=123*MS, route='disagree')
    return {**observed, **(inspect(example(n=2)) if n == 2 else {})}


def group(mode):
    job = dict(short=inspect(example(mode)), warm=healthy(2), cold=healthy(1),
               workers=[dict(generation=i, load_ms=1, verify_ms=1) for i in (1, 2)])
    return [dict(cycles=[dict(deepcopy(job), ordinal=i) for i in range(1, 11)],
                 meter=dict(arm_wall_ms=30000.0, cpu_s=60.0, sampled_tree_kib=999),
                 pressure=dict(max=0)) for _ in range(2)]


class Observation(unittest.TestCase):
    def test_two_clocks(self):
        a = inspect(example('observe'))
        b = inspect(example())
        self.assertEqual((a['denial_ns'], b['denial_ns']), (116*MS, 51*MS))
        self.assertEqual((a['over_ns'], b['over_ns']), (66*MS, MS))
        self.assertEqual(a['gone_ns'], b['gone_ns'])
        self.assertTrue(b['before_native'])
        self.assertFalse(a['before_native'])

    def test_denial_has_no_legs(self):
        for key, value in [('legs', {}), ('status', 'ok'), ('id', True), ('completed_legs', 2),
                           ('elapsed_ms', 117)]:
            v = example()
            v['native'][key] = value
            with self.assertRaises(ValueError):
                inspect(v)

    def test_no_reusable_monitor(self):
        boots = set()
        inspect(example(), boots)
        with self.assertRaises(ValueError):
            inspect(example(), boots)
        for key in ('controller', 'boot', 'workers'):
            v = example()
            v['context'][key] = 'd'*64
            with self.assertRaises(ValueError):
                inspect(v)

    def test_partial_or_early_notice(self):
        for key, value in [('checked_ns', at(49)), ('until_ns', at(51)), ('responses', []),
                           ('outcome', 'observed'), ('challenge', 'c'*64), ('id', 2)]:
            v = example()
            v['notice'][key] = value
            with self.assertRaises(ValueError):
                inspect(v)

    def test_reap_and_issue_order(self):
        for key, value in [('written', at(50)), ('finished', at(116)), ('reaped_ns', at(115)),
                           ('callback_ns', at(15)), ('broken', True), ('eligible_comparison', True)]:
            v = example()
            v[key] = value
            with self.assertRaises(ValueError):
                inspect(v)

    def test_success_before_cutoff(self):
        v = example(n=2)
        self.assertEqual(inspect(v)['notice_ns'], 121*MS)
        for key, value in [('finished', at(180000)), ('eligible_comparison', False), ('reaped_ns', at(117))]:
            bad = dict(v)
            bad[key] = value
            with self.assertRaises(ValueError):
                inspect(bad)
        v['notice']['responses'].reverse()
        with self.assertRaises(ValueError):
            inspect(v)

    def test_full_denominator(self):
        a = reader.results(group('observe'), 'observe')
        b = reader.results(group('signal'), 'signal')
        for v in (a, b):
            self.assertEqual((v['offered'], v['healthy'], v['timeouts']), (60, 40, 20))
            self.assertEqual(v['both_correct'], 0)
            self.assertIsNone(v['cpu_s_per_correct'])
            self.assertEqual(v['correct_per_min'], 0)
            self.assertEqual(v['reaped_ms']['p95'], 117)
        self.assertEqual(a['denied_before_native'], 0)
        self.assertEqual(b['denied_before_native'], 20)
        self.assertEqual(b['past_cutoff_ms']['p50'], 1)
        self.assertEqual(b['native_ms'], a['native_ms'])

    def test_do_not_move_misses(self):
        for field, value in [('early', True), ('over_ns', 0), ('denial_ns', MS), ('before_native', False)]:
            v = group('signal')
            v[1]['cycles'][0]['short'][field] = value
            with self.assertRaises(ValueError):
                reader.results(v, 'signal')
        v = group('signal')
        v[0]['cycles'].pop()
        with self.assertRaises(ValueError):
            reader.results(v, 'signal')

    def test_changed_completion(self):
        for field, value in [('both_correct', True), ('overlap_ns', 0), ('through_check_ns', 180000*MS)]:
            v = group('observe')
            v[1]['cycles'][3]['cold'][field] = value
            with self.assertRaises(ValueError):
                reader.results(v, 'observe')
        v = group('observe')
        v[0]['cycles'][0]['warm']['replies'].reverse()
        with self.assertRaises(ValueError):
            reader.results(v, 'observe')

    def test_unchanged_recovery(self):
        original = reader.reference()
        self.assertEqual(original['minor'], {'CNY': '3', 'EUR': '1'})
        self.assertEqual(original['rivals'], 3)
        self.assertEqual(set(original['responses']), set(FIRST))


if __name__ == '__main__':
    unittest.main()
