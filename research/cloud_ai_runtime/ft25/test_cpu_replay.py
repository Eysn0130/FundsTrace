"""Public, read-only CPU reproduction controls. No models or counterpart access."""
from pathlib import Path
import unittest

import cpu_replay as c


class Replay(unittest.TestCase):
    def test_bound_snapshot(self):
        summary,records=c.snapshot()
        self.assertEqual(records['ft25_interop_alias'],c.ALIAS)
        self.assertGreater(summary['files'],summary['receipts'])
        self.assertEqual(summary['receipts'],len(records))
        self.assertEqual(len(summary['catalog']),64)

    def test_fail_closed(self):
        for invalid in ('','../x','UPPER','lanes.json','X/a','two '):
            with self.assertRaises(ValueError):
                c.artifact(invalid)
        for args in (['--peer'],['--peer','one'],['bad','one','two']):
            with self.assertRaises(ValueError):
                c.replay(args)
        with self.assertRaises(ValueError):
            c.current(Path(__file__),b'changed')
        with self.assertRaises(ValueError):
            c.get('interop_alias',{'ft25_interop_alias':'0'*64})

    def test_only_published_costs(self):
        _,records=c.snapshot()
        first,_,_=c.get('lanes_fresh',records)
        old=c.observation('lanes_fresh',first)
        self.assertEqual(old['original']['minor'],first['original']['minor'])
        self.assertTrue(all(type(v) is str for v in old['original']['minor'].values()))
        k=next(iter(first['original']['minor']))
        first['original']['minor'][k]=0.0
        with self.assertRaises(ValueError):
            c.observation('lanes_fresh',first)
        with self.assertRaises(ValueError):
            c.observation('unregistered',first)

    def test_preserve_failed_and_unresolved_studies(self):
        _,records=c.snapshot()
        for name,expected in (('qcpu',(16,0)),('qcpu_ms',(0,16))):
            d,_,_=c.get(name,records)
            result=c.observation(name,d)
            entries=list(result['summary'].values())
            self.assertEqual(tuple(sum(v[k] for v in entries) for k in ('failures','unresolved')),
                             expected)
            self.assertTrue(all(v['measured_financial_write'] is None and
                                v['seconds_per_settlement'] is None for v in entries))
            d['business_verified']=False
            with self.assertRaises(ValueError):
                c.observation(name,d)
        d,_,_=c.get('ground',records)
        values=c.observation('ground',d)['summary']
        self.assertEqual(sum(v['correct'] for v in values.values()),80)
        self.assertTrue(all(v['financial_writes'] is None for v in values.values()))

    def test_project_preserves_unknowns(self):
        actual,_,_=c.get('interop_alias',{'ft25_interop_alias':c.ALIAS})
        r=c.stored_attempts(actual)
        self.assertEqual((r['joined'],r['tool_results']),(4,26))
        self.assertTrue(all(x is None for x in r['runtime_verified']))
        self.assertTrue(all(x is False for x in r['business_verified']))
        self.assertTrue(all(x is None for x in r['measured_financial_write']))
        self.assertEqual(r['recorded_adoptions'],[0]*4)
        p=r['unmatched']
        self.assertEqual((p['limit_bytes'],p['observed_bytes']),(131072,131073))
        self.assertIs(p['terminator_observed'],False)
        self.assertIs(p['eligible_for_speedup'],False)
        self.assertIsNone(p['measured_financial_write'])


if __name__=='__main__':
    unittest.main()
