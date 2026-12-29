"""Refuse mismatched timers and preserve uncertainty in the comparison."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).parent))
from crosscheck import account,compare,equal,ordered


def row(t,event,**kv):
    return dict(t=t,event=event,**kv)


def arm(path='/tokenize',end=4):
    return [row(0,'arm'),row(1,'tool_start',name='read'),
            row(2,'send',path=path,seq=1),row(3,'response',seq=1),
            row(end,'tool_end',name='read'),row(5,'arm_end')]


class Accounting(unittest.TestCase):
    def test_nested_tokenizer_once(self):
        a=account(arm())
        self.assertEqual(a['unassigned'],2)
        self.assertEqual(a['tokenize'],1)
        self.assertEqual(a['tool_excl_tokenize'],2)
        self.assertEqual(a['full'],sum(v for k,v in a.items() if k!='full'))

    def test_multiplex_and_partial_overlap_refused(self):
        for stream in (arm('/v1/chat/completions'),arm(end=2.5),arm()[:3]+arm()[4:]):
            with self.assertRaises(ValueError):
                account(stream)

    def test_absence_never_inferred_equal(self):
        self.assertIsNone(equal({},{},'missing'))
        self.assertIsNone(equal({'x':None},{'x':None},'x'))
        self.assertFalse(equal({'x':1},{'x':True},'x'))
        self.assertFalse(ordered([{'x':1}],[{'x':1},{'x':1}],('x',)))
        self.assertFalse(ordered([{'x':1},{'x':2}],[{'x':2},{'x':1}],('x',)))

    def test_reference_material_change_stops_comparison(self):
        with self.assertRaises(ValueError):
            compare({'request_json':'a'},{'request_json':'b'})
