"""Registration controls. No affinity or model change."""
from copy import deepcopy
import unittest
import pin_plan as p


class Plan(unittest.TestCase):
    def test_direction_was_unstable(self):
        x=p.sources()
        self.assertEqual(x['reference'],[3.436965,3.495545])
        self.assertEqual(x['variable'],[3.117812,4.132522])

    def test_mirrors(self):
        x=p.contract()
        self.assertEqual(x['positions'][7:],[k.replace('_a','_b') for k in reversed(x['positions'][:7])])
        self.assertEqual(len(set(x['positions'])),14)
        for j in ('0','1'):
            a,b=x['policy']['near'+j],x['policy']['far'+j]
            self.assertEqual(a[:2],b[:2])
            self.assertIn(sorted(a[1]+a[2]),p.GROUPS)
            self.assertNotIn(sorted(b[1]+b[2]),p.GROUPS)
            for v in (a,b):
                self.assertEqual(v[0],[4])
                self.assertEqual(len(set(sum(v,[]))),3)
        for side in ('near','far'):
            self.assertEqual(sorted(sum((p.MASKS[side+i][1]+p.MASKS[side+i][2]
                                         for i in ('0','1')),[])),[0,1,2,3])

    def test_comparisons(self):
        pairs=p.comparisons()
        self.assertEqual(len({frozenset(pair) for pair in pairs}),len(pairs))
        for k in p.MODES:
            self.assertIn((k+'_a',k+'_b'),pairs)
        for v in ('a','b'):
            for i in ('0','1'):
                self.assertIn(('near'+i+'_'+v,'far'+i+'_'+v),pairs)
        for schedule in p.contract()['waves'].values():
            self.assertEqual(sorted(sum(schedule,[])),list(range(24)))

    def test_no_one_visit_claim(self):
        base=dict(rates_per_visit=[1,1],offered=48,completed=48,both_correct=1,pressure_events=0,
                  host_verified_ms=dict(n=48,p95=45),cpu_s_per_both_correct=15)
        modes={k:deepcopy(base) for k in p.MODES}
        same={k:True for k in p.MODES}
        for name in ('far0','far1'):
            modes[name].update(rates_per_visit=[2,2],cpu_s_per_both_correct=14)
        self.assertEqual(p.qualifies(modes,same),['far'])
        for change in (dict(rates_per_visit=[2,1]),dict(rates_per_visit=[.9999,2]),
                       dict(host_verified_ms=dict(n=48,p95=45.1)),dict(cpu_s_per_both_correct=15),
                       dict(pressure_events=1),dict(both_correct=0)):
            other=deepcopy(modes)
            other['far0'].update(change)
            self.assertEqual(p.qualifies(other,same),[])
        for k in p.MODES:
            self.assertEqual(p.qualifies(modes,{**same,k:None}),[])
        with self.assertRaises(ValueError):
            p.qualifies(modes,{})


if __name__=='__main__':
    unittest.main()
