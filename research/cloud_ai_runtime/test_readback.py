from contextlib import closing
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

from driver import scope
from readback import Evidence, reconcile, unchanged_rows, units
from truth import fixtures
from worker import encode, sha


class Sources(unittest.TestCase):
    def setUp(self):
        self.src,self.answer=next(fixtures(37))
        self.s=scope(1)
        self.options={r['id']:r['cell'] for r in self.src['rows']}|{'unknown':'none'}
        self.replies=['a'*64,'b'*64]
        self.ledger=Evidence()
        self.addCleanup(self.ledger.close)
        self.ledger.bind(self.s,encode(self.src))

    def invoke(self,proposal=None,handle=None):
        packet=encode(dict(state=encode(self.src),questions=dict(choice=dict(criteria=self.options))))
        return (handle or self.ledger).record(self.s,packet,proposal or self.answer,sha(packet.encode()),self.replies)

    def test_duplicate_after_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            file=Path(folder)/'synthetic.sqlite'
            with closing(Evidence(file)) as ledger:
                ledger.bind(self.s,encode(self.src))
                a=self.invoke(handle=ledger)
                self.assertTrue(a['inserted'])
            with closing(Evidence(file)) as ledger:
                self.assertFalse(self.invoke(handle=ledger)['inserted'])
                with self.assertRaisesRegex(ValueError,'conflict'):
                    self.invoke('unknown',ledger)
                self.assertTrue(ledger.read(self.s,a['identity'])['consistent'])
                self.assertEqual(ledger.db.execute('SELECT COUNT(*) FROM receipts').fetchone(),(1,))

    def test_preserve_every_rival(self):
        rows=self.src['rows']
        self.assertTrue(unchanged_rows(rows,rows[::-1]))
        for altered in [rows[:-1],rows+[rows[0]],rows[1:]+[rows[1]],
                        [dict(rows[0],amount='0.010'),*rows[1:]],
                        [dict(rows[0],ccy=''),*rows[1:]]]:
            self.assertFalse(unchanged_rows(rows,altered))
        self.options.pop(rows[1]['id'])
        with self.assertRaisesRegex(ValueError,'rival'):
            self.invoke()
        rows[1]['cell']='replaced'
        with self.assertRaisesRegex(ValueError,'changed'):
            self.invoke()

    def test_aba_rollback(self):
        a=self.invoke()
        for s in [scope(1,case=2,epoch=2),scope(1,epoch=3)]:
            self.ledger.bind(s,encode(self.src))
            with self.assertRaisesRegex(ValueError,'stale'):
                self.invoke()
            with self.assertRaisesRegex(ValueError,'stale'):
                self.ledger.read(self.s,a['identity'])
            with self.assertRaisesRegex(ValueError,'stale'):
                self.ledger.revoke(self.s)
        self.ledger.revoke(s)
        with self.assertRaisesRegex(ValueError,'stale'):
            self.ledger.bind(s,encode(self.src))

    def test_scale_and_currency(self):
        self.assertEqual(units('9999999999999999.99'),999999999999999999)
        self.assertEqual(units('-0.01'),-1)
        for v in [0.1,True,'0.001','0.1','1e3','NaN','10000000000000000.00']:
            with self.assertRaises(ValueError):
                units(v)
        src=deepcopy(self.src)
        for row,value in zip(src['rows'],[None,'','USD']):
            row['ccy']=value
        self.assertEqual(reconcile(encode(src))['counts'],{'':2,'USD':1})
        self.assertEqual(reconcile(encode(src))['exact'],'unknown')

    def test_abstain_and_refute(self):
        r=self.invoke('unknown')
        self.assertFalse(r['consistent'])
        self.assertEqual(r['status'],'unresolved')
        self.assertFalse(self.ledger.read(self.s,r['identity'])['adopted'])


if __name__=='__main__':
    unittest.main()
