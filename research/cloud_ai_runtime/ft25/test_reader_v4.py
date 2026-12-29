"""Parity at the original wire reader, without model, prompt or tool execution."""
from pathlib import Path
import json
import sys
import unittest

sys.path.insert(0,str(Path(__file__).parent))
from framing_v4 import observe,digest
from app.services import official_review_wire as wire


def stream(name=None,text=None,index=0):
    delta={}
    if text is not None:
        delta['content']=text
    if name is not None:
        fn=dict(name='mcp__fundstrace__'+name,arguments='{}')
        delta['tool_calls']=[dict(index=index,id='control_01',type='function',function=fn)]
    choice=dict(index=0,delta=delta,finish_reason='tool_calls' if name else 'stop')
    event=dict(model=wire._RECHECK,id='receipt_01',choices=[choice])
    return b'data: '+json.dumps(event).encode()+b'\n\ndata: [DONE]\n\n'


class Recorder:
    def __init__(self):
        self.data=[]
    def log(self,kind,**kv):
        self.data.append((kind,kv))


class WireDiagnostics(unittest.TestCase):
    def compare(self,raw,expected,position=None):
        log=Recorder()
        original=wire.terminal
        def examine():
            try:
                return wire.terminal(raw,wire.CHAT)
            except wire.TerminalFailure as e:
                return type(e).__name__,e.stage
        plain=examine()
        with observe(log):
            actual=examine()
        self.assertIs(wire.terminal,original)
        self.assertEqual(plain,actual)
        (kind,event),=log.data
        self.assertEqual(kind,'framing')
        self.assertEqual(set(event),{'body','result','line','elapsed_ns'})
        self.assertEqual(event['result'],expected)
        self.assertEqual(event['body'],digest(raw))
        self.assertNotIn('control_01',str(event))
        self.assertNotIn('nonblank',str(event))
        if position:
            self.assertEqual(event['line'],position)
        return actual

    def test_mixed_regular_instruction_refused(self):
        actual=self.compare(stream('case_db_summary','nonblank'),'TerminalFailure',721)
        self.assertEqual(actual[1],'native_stream_rejected')

    def test_distinct_submit_signal_not_consumed(self):
        actual=self.compare(stream('submit_verdict','nonblank'),'MixedSubmission',720)
        self.assertEqual(actual[1],'native_stream_rejected')

    def test_whitespace_and_plain_text(self):
        self.compare(stream('case_db_summary','  '),'returned')
        self.compare(stream(text='{}'),'returned')

    def test_nonzero_call_index_still_refused(self):
        actual=self.compare(stream('case_db_summary',None,1),'TerminalFailure')
        self.assertEqual(actual[1],'native_parallel_calls')

    def test_no_done_is_incomplete(self):
        actual=self.compare(stream(text='{}').split(b'data: [DONE]')[0],'TerminalFailure')
        self.assertEqual(actual[1],'native_stream_incomplete')

    def test_gateway_closing_has_no_model_turn(self):
        payload=dict(choice='control')
        before=wire.closing(wire.CHAT,payload)
        saved=wire.closing
        log=Recorder()
        with observe(log):
            raw=wire.closing(wire.CHAT,payload)
            self.assertEqual(raw,before)
            self.assertEqual(wire.terminal(raw,wire.CHAT),payload)
        self.assertIs(saved,wire.closing)
        (source,a),(reader,b)=log.data
        self.assertEqual((source,reader),('closing_generated','framing'))
        self.assertEqual(set(a),{'body','elapsed_ns'})
        self.assertGreaterEqual(a['elapsed_ns'],0)
        self.assertEqual((a['body'],b['body']),(digest(raw),digest(raw)))
        self.assertNotIn('control',str(log.data))
