"""Controls using the registered public development generator and previous shape only."""
from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import development_chain as d
import truth


class Chain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as temp, redirect_stdout(StringIO()):
            lab = Path(temp)/'development'
            truth.freeze(lab, 20261229)
            packets, labels, _ = d.freeze_check(lab)
            cls.packet = packets[2]
            cls.label = labels[2]
        cls.historical = d.fixed('chain18.json', d.CHAIN)

    def test_exact_original_and_two_currencies(self):
        actual, proof = d.original(self.packet, self.label)
        self.assertEqual(len(actual['rows']), 3)
        self.assertEqual(len(set(v['observation'] for v in actual['rows'])), 3)
        self.assertEqual(len(set(v['source_cell'] for v in actual['rows'])), 3)
        self.assertEqual(actual['totals_scaled'], {'CNY': '24689', 'EUR': '12345'})
        self.assertEqual(actual['counts'], {'CNY': 2, 'EUR': 1})
        self.assertEqual(proof['exact'], 'unknown')

    def test_refuse_precision_scope_and_duplicate(self):
        original = d.decode(self.packet)
        source = d.decode(original['state'])
        for edit in (lambda s: s['rows'][0].update(amount='123.450'),
                     lambda s: s['rows'].append(s['rows'][0]),
                     lambda s: s['rows'].pop(),
                     lambda s: s['rows'][0].update(ccy='USD'),
                     lambda s: s['rows'].reverse()):
            trial = deepcopy(source)
            edit(trial)
            body = d.encode({**original, 'state': d.encode(trial)})
            with self.assertRaises(ValueError):
                d.original(body, self.label)
        with self.assertRaises(ValueError):
            d.original(self.packet, {**self.label, 'totals': {'CNY': '246.89'}})

    def stage(self, kind):
        old = self.historical[kind]
        return dict(stage=kind, result=dict(answer='sample', delivered=kind == 'investigation',
                                          events=deepcopy(old['native']), tools=deepcopy(old['tools']),
                                          methods=old['methods'], ms=old['elapsed_ms'],
                                          first_upstream_ms=old['first_upstream_ms']))

    def test_one_investigation_delivery_only(self):
        worker = self.historical['workers']['3']
        audit = self.stage('investigation')
        digest = audit['result']['tools'][0]['facts_sha256']
        blind = d.stage(self.stage('blind'), 'blind', worker, None)
        self.assertEqual(blind['tools'], [])
        item = d.stage(audit, 'investigation', worker, digest)
        self.assertEqual(len(item['native']), 2)
        self.assertTrue(item['native'][1]['catalog_withdrawn'])
        for f in (lambda v: v['tools'].append(v['tools'][0]), lambda v: v.update(delivered=False),
                  lambda v: v['events'][1].update(withdrawn=False), lambda v: v.update(ms=360001),
                  lambda v: v['events'][1]['timings'].update(cache_n=2),
                  lambda v: v['events'][0].update(pid=-1)):
            target = deepcopy(audit)
            f(target['result'])
            with self.assertRaises(ValueError):
                d.stage(target, 'investigation', worker, digest)

    def test_unresolved_is_not_a_write(self):
        arm = dict(final_consistent=True, meter=dict(arm_wall_ms=40000., cpu_s=13., sampled_tree_kib=51))
        result = d.aggregate([arm, {**arm, 'final_consistent': False}])
        self.assertEqual([result['source_consistent'], result['unresolved'], result['recorded_adoptions']],
                         [1, 2, 0])
        self.assertIsNone(result['seconds_per_settlement'])
        self.assertIsNone(result['measured_financial_write'])


if __name__ == '__main__':
    unittest.main()
