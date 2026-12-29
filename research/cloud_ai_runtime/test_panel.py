"""Structural corruption and pairing tests. No model credit or calibration."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from holdout import COHORT_SIZES,STRATEGIES,cohorts,digest,panel,schedule,verified,write
from paired_summary import intervals
from sourcebook import audit,make
from worker import decode,encode,sha


class Panel(unittest.TestCase):
    def test_coverage(self):
        plan=schedule()
        self.assertEqual(len(plan),80)
        self.assertEqual(sum(COHORT_SIZES),72)
        for arm in STRATEGIES:
            group=[a for a in plan if a['mode']==arm]
            self.assertEqual(len(group),20)
            self.assertEqual(sum(x['length']-1 for x in group),124)
            for v in [0,1]:
                offered=Counter(i for r in group if r['visit']==v
                                for i in range(r['start'],r['start']+r['length']))
                self.assertEqual(offered,Counter(range(72)))
        for one,two in zip(plan[:40],reversed(plan[40:])):
            self.assertEqual(dict(one,visit=1),two)
        for sizes in ([0,24],[5,19],[2.0],[]):
            with self.assertRaises(ValueError):
                schedule(sizes)

    def test_public_pilot_is_separate(self):
        p,l=panel(44,0)
        self.assertEqual(cohorts(0),[6])
        self.assertEqual(set(audit(p,l)['tasks']),{'trace','column','mirror'})
        self.assertEqual(len(schedule(cohorts(0))),8)
        with self.assertRaises(ValueError):
            panel(45,0)

    def test_independent_totals_and_wrong_display(self):
        p,l=make(418,3)
        t=audit(p,l)
        self.assertEqual((t['original_records'],t['unknown_required']),(156,36))
        self.assertEqual(sum(t['counts'].values()),156)
        self.assertTrue(any(abs(v)>2**53 for v in t['minor_units'].values()))
        x=decode(p[1])
        q=x['questions']['choice']['criteria']
        original=next(k for k in q if k!='unknown')
        q[original]='wrong source'
        p[1]=encode(x)
        l[1]['request']=sha(p[1].encode())
        with self.assertRaisesRegex(ValueError,'incomplete input'):
            audit(p,l)

    def test_stamp_integrity(self):
        # Test only the hash chain, with deliberately non-inference text.
        arm=schedule()[0]
        with TemporaryDirectory() as t:
            folder=Path(t)
            run=folder/'00_control'
            run.mkdir()
            artifact=run/'receipts'
            artifact.write_bytes(b'structural integrity check')
            stats=dict(exit=0,samples=3,survivors=0,sampled_tree_kib=4000000,sampled_servers_kib=3000000)
            link=digest(['parent'])
            stamp=dict(arm=arm,parent=link,file=sha(artifact.read_bytes()),tree=stats,
                       memory_events=dict(oom=0,oom_kill=0))
            write(run/'meter',stats)
            with self.assertRaises(FileNotFoundError):
                verified(folder,0,arm,link)
            write(folder/'00_control.pinned',stamp)
            self.assertEqual(verified(folder,0,arm,link),(artifact,stamp))
            for spec,previous in [(dict(arm,group=1),link),(arm,'changed')]:
                with self.assertRaises(ValueError):
                    verified(folder,0,spec,previous)
            artifact.write_bytes(b'dropped bytes')
            with self.assertRaises(ValueError):
                verified(folder,0,arm,link)

    def test_bootstrap_keeps_cohorts_paired(self):
        def rows(offset):
            return [dict(arm=dict(group=g,visit=v),pair_trace_ms=[10+g+offset,3+v+offset],
                         analysis_ms=20+g+offset,capsule_ms=19+g+offset,cpu_s=2+offset,both_correct=1)
                    for g in range(5) for v in (0,1)]
        result=intervals(rows(0),rows(1),100)
        self.assertEqual(result['warm_p95_ms'],dict(lo95=1,delta=1,hi95=1))
        self.assertEqual(result['cpu_s'],dict(lo95=10,delta=10,hi95=10))
        self.assertLess(result['correct_per_min']['hi95'],0)
        with self.assertRaises(ValueError):
            intervals(rows(0),rows(1)[:-1],100)


if __name__=='__main__':
    unittest.main()
