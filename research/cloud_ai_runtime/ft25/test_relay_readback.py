"""Relay handoff unit tests without any inference or retrieval credit."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).parent))
from relay_box import MODELS,RELAY,sha
from relay_v5 import STEPS,Upstream,authority,binding,parse,payload


class Contract(unittest.TestCase):
    def test_no_duplicate_or_stale_release(self):
        state=[True]
        first=Upstream(b'body',lambda:state[0])
        self.assertEqual(first.read(),b'body')
        with self.assertRaises(OSError):
            first.read()
        second=Upstream(b'body',lambda:state[0])
        state[0]=False
        with self.assertRaises(OSError):
            second.read()
        state[0]=True
        with self.assertRaises(OSError):
            second.read()

    def test_independent_grants_and_source_change(self):
        scopes=[binding(authority(p,k)['scope']) for p in STEPS for k in ('source','query')]
        self.assertEqual(len(scopes),len(set(scopes)))
        a,b,c,d,_=STEPS
        self.assertEqual(payload(a,'source'),payload(b,'source'))
        self.assertEqual(payload(a,'source'),payload(c,'source'))
        self.assertNotEqual(payload(c,'source'),payload(d,'source'))
        self.assertEqual(payload(c,'query'),payload(d,'query'))
        self.assertNotEqual(authority(c,'query')['source'],authority(d,'query')['source'])

    def test_pinned_production_boundary(self):
        for name,value in (('relay',RELAY),('models',MODELS)):
            self.assertEqual(sha((Path('app/services/knowledge')/(name+'.py')).read_bytes()),value)

    def test_foreign_response(self):
        with self.assertRaises(ValueError):
            parse(b'{"model":"unrecognized"}',[1,2,3])
