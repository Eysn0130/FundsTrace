"""Protocol-only tests. No model credit for a message, measurement or synthetic lease."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).parent))
from lease_wave import WAVE_NS,accept,write
from summary_v3 import PUBLISHED,check_front,offsets,sha


def encode(obj):
    return json.dumps(obj,sort_keys=True,separators=(',',':')).encode()


class Wave(unittest.TestCase):
    def setUp(self):
        self.event=dict(arrived=500,released=1000,request=PUBLISHED['issuer'][1],case='issuer')
        self.receipt=dict(ticket=sha(encode(self.event)),completed=True,finished=3500)
        self.stamp=dict(scheduled_at=1200,foreground_complete=3500)
        self.wait=dict(arrived=500,release=1000,reenter=4000,returned=5000)

    def read(self,**changes):
        args=dict(event=self.event,stamp=self.stamp,wait=self.wait,
                  resume=encode(self.receipt),first='issuer')
        return offsets(**{**args,**changes})

    def test_charged_once(self):
        result=self.read()
        self.assertEqual(result['paired_wait_s'],3000/1e9)
        self.assertEqual(result['foreground_queue_s'],700/1e9)
        self.assertEqual(result['arrival_to_paired_return_s'],4500/1e9)

    def test_immutable(self):
        with TemporaryDirectory() as path:
            here=Path(path)/'resume'
            self.assertEqual(write(here,self.receipt),sha(encode(self.receipt)))
            with self.assertRaises(ValueError):
                write(here,{})
            self.assertEqual(here.read_bytes(),encode(self.receipt))

    def test_wrong_case_stale_lease_and_premature_handoff(self):
        for change in (dict(first='window'),dict(wait=dict(self.wait,arrived=501)),
                       dict(wait=dict(self.wait,reenter=3499)),
                       dict(stamp=dict(self.stamp,scheduled_at=999)),
                       dict(stamp=dict(self.stamp,foreground_complete=3501)),
                       dict(wait=dict(self.wait,returned=3999))):
            with self.assertRaises(ValueError):
                self.read(**change)

    def test_cannot_implicitly_renew_or_coerce_release(self):
        for change in (dict(ticket='0'*64),dict(completed=False),dict(completed=1),
                       dict(finished=3.5e3),dict(finished=1000),dict(extra=True)):
            with self.assertRaises(ValueError):
                self.read(resume=encode(dict(self.receipt,**change)))
        with self.assertRaises(ValueError):
            self.read(resume=b'{"completed":false,'+encode(self.receipt)[1:])

    def test_revocation_residency_or_expired_at_boundary(self):
        for now,active,empty in ((4000,False,True),(4000,True,False),(WAVE_NS+500,True,True)):
            with self.assertRaises(ValueError):
                accept(encode(self.receipt),self.receipt['ticket'],500,1000,now,active,empty)

    def test_unknown_binary(self):
        with self.assertRaises(ValueError):
            check_front({'ft-lab':'0'*64})
