"""Integrity tests with synthetic metadata only. No generated review scores."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).parent))
import readback_v1 as report


class Audit(unittest.TestCase):
    def setUp(self):
        self.packet=dict(path=report.POST,sent_s=1.125,bytes=6,sha256='a'*64)
        self.record=dict(posts=[self.packet])
        self.transmit=dict(event='send',path=report.POST,t=1.1249,seq=8,role=report.Q,cli={'pid':7},
                size=6,sha256='a'*64,overall_left_s=1741,stage_left_s=295,stream=True,
                cache_prompt=False,has_tools=False,schema=True)
        self.reply=dict(event='response',t=2,seq=8,chunk_bytes=99,size=99,chunk_digest='b'*64,sha256='b'*64,
                done=True,deltas={'text':2},error=None,usage=dict(prompt_tokens=200,cached_tokens=0,
                completion_tokens=7),timings=dict(cache_n=0,prompt_n=200,predicted_n=7))
        self.events=[dict(event='decision',offset=0),self.transmit,dict(event='headers',seq=8),self.reply]

    def audit(self):
        return report.traffic(self.events,self.record,self.record)

    def test_observation(self):
        match,=self.audit()
        self.assertTrue(match['archive_post_equal'])
        self.assertEqual(match['response']['usage']['completion_tokens'],7)

    def test_changed_spans(self):
        self.transmit['size']=5
        with self.assertRaises(ValueError):
            self.audit()

    def test_foreign_prefix(self):
        self.reply['usage']['cached_tokens']=60
        self.reply['timings'].update(cache_n=60,prompt_n=140)
        with self.assertRaises(ValueError):
            self.audit()

    def test_withdrawal(self):
        self.transmit['cache_prompt']=True
        with self.assertRaises(ValueError):
            self.audit()

    def test_changed_deadline(self):
        self.transmit['stage_left_s']=1801
        with self.assertRaises(ValueError):
            self.audit()

    def test_truncated_stream(self):
        self.reply['done']=False
        with self.assertRaises(ValueError):
            self.audit()

    def test_clock_does_not_grant_extra_time(self):
        self.transmit['overall_left_s']=-1
        with self.assertRaises(ValueError):
            self.audit()

    def test_name_rejected(self):
        with self.assertRaises(ValueError):
            report.safe_label('output text')

    def test_missing_worker_exit(self):
        with self.assertRaises(ValueError):
            report.lifecycle([{'event':'start','role':'d1-2b'}])


if __name__=='__main__':
    unittest.main()
