"""Public V11 preconditions. No model or private input."""
import unittest
from copy import deepcopy

import ground_plan as p


class Design(unittest.TestCase):
    def test_exact_program(self):
        self.assertEqual(p.sha(p.encode(p.script())),
                         '8b3fbefd59464ea4a3073c560c629216eb5d2435bf551b59d22797bbfecd9ca3')
        self.assertEqual(p.previous()['summary']['correct'],10)
        self.assertEqual([s['case'] for s in p.script()['turns']],[1,2]*5)
        self.assertEqual([s['source'] for s in p.script()['turns']],[True]*2+[False]*8)

    def test_owner_change(self):
        a,b=(p.signature(c) for c in (1,2))
        for key in a:
            self.assertNotEqual(a[key],b[key])
        for value in (True,0,3.0,None):
            with self.assertRaises(ValueError):
                p.roles(value)

    def test_published_follow_up(self):
        from qcpu_ms_verify import verify
        raw=(p.P/'evidence/ft25_qcpu_ms.json').read_bytes()
        self.assertEqual(p.digest(raw),'f5cc7433db6a459cc5363a33a93f2ab07dee8092c8d160a33457e238307162b1')
        d=p.decode(raw)
        self.assertEqual(verify(d,'f8c2d600e32835c6e606b35cf65ba2e1816845cf')['completed'],16)
        spec=p.selection(d)
        self.assertEqual(spec['profiles'],['resident','stock','flash','read'])
        self.assertEqual(p.pin(spec),'d6d777fbbce91184dcc6eb1be3628feac348063b18e871b51c6ba5a2dd3194cd')

    def test_prior_selection(self):
        data={'follow_up':{'profiles':['q8','read']}}
        original=deepcopy(data)
        spec=p.selection(data)
        self.assertEqual(data,original)
        self.assertEqual(spec['positions'],
                         ['resident_a','stock_a','q8_a','read_a','read_b','q8_b','stock_b','resident_b'])
        self.assertEqual(spec['deadline_s'],240)
        self.assertFalse(spec['cache'] or spec['retries'] or spec['adoption_authority'])
        for bad in ([],['stock'],['ik','ik'],['other'],['read','q8','ik']):
            with self.assertRaises(ValueError):
                p.selection({'follow_up':{'profiles':bad}})


if __name__=='__main__':
    unittest.main()
