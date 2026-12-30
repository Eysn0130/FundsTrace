"""Public comparability and profile controls. No process or model launch."""
import unittest
from copy import deepcopy

import qcpu_plan as p


class Plan(unittest.TestCase):
    def test_fixed_order_and_input(self):
        actual = p.register()
        self.assertEqual(p.pin(actual),'68a00f7cf1dc9076f8cf01e4dbc7b0e8d193a314ffd2f312b71caac52c310d43')
        self.assertEqual(len(set(actual['order'])),16)
        self.assertEqual([s[:-2] for s in actual['order'][:8]],
                         [s[:-2] for s in reversed(actual['order'][8:])])
        self.assertEqual(p.prior(),dict(earlier_chain=6,profiles=8,earlier_duel=4,performance_credit=False))

    def test_no_relabelling(self):
        for name in p.PARAMS:
            row = p.identity(name)
            for alt in p.PARAMS:
                if name != alt:
                    with self.assertRaises(ValueError):
                        p.exact(row,alt)
            for changed in (dict(row,slots=True),dict(row,threads=4.0),
                            dict(row,**{('archive' if name=='ik' else 'source'):'unknown'})):
                with self.assertRaises(ValueError):
                    p.exact(changed,name)
            for key in row:
                changed = deepcopy(row)
                changed[key] = None
                with self.assertRaises(ValueError):
                    p.exact(changed,name)

    def test_one_factor(self):
        for name,ref in p.BASE.items():
            v,w = p.identity(name),p.identity(ref)
            for key in ('threads','context','slots','weight','role'):
                self.assertEqual(v[key],w[key])
            if name == 'release':
                self.assertEqual(v['params'],w['params'])
                self.assertNotEqual(v['server'],w['server'])
            elif name == 'ik':
                self.assertNotIn('archive',v)
                self.assertNotIn('source',w)
            else:
                self.assertNotEqual(v.pop('params'),w.pop('params'))
                self.assertEqual(v,w)


if __name__ == '__main__':
    unittest.main()
