"""Protocol observer tests only. These streams provide no product or timing credit."""
import http.client
import io
import json
from pathlib import Path
import sys
from time import monotonic
import unittest

sys.path.insert(0,str(Path(__file__).parent))
from clock_v1 import FrameCounts,connections,digest,replace


class Transport:
    def __init__(self,chunks,end):
        self.raw=b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n'
        for piece in chunks:
            self.raw+=b'%x\r\n'%len(piece)+piece+b'\r\n'
        self.raw+=end
        self.sent=bytearray()

    def sendall(self,data):
        self.sent.extend(data)

    def makefile(self,*args):
        return io.BytesIO(self.raw)

    def close(self):
        pass


class Counts:
    def __init__(self):
        self.output=[]

    def identity(self,port):
        return {'role':'local-test'}

    def log(self,event,**data):
        self.output.append((event,data))

    def next_id(self):
        return 1


def packet(item):
    return b'data: '+json.dumps(item).encode()+b'\n\n'


class TestObserver(unittest.TestCase):
    def get(self,chunks,end=b'0\r\n\r\n'):
        t=Transport(chunks,end)
        marks=Counts()
        conn=connections(marks)('127.0.0.1',1)
        conn.sock=t
        body=b'{"messages":[],"stream":true,"cache_prompt":false,"max_tokens":200}'
        conn.request('POST','/v1/chat/completions',body,{'Authorization':'NeverCopyThis'})
        self.assertTrue(t.sent.endswith(body))
        reply=conn.getresponse()
        self.assertEqual(reply.status,200)
        return reply,marks

    def test_fragmented_stream_integrity(self):
        raw=b''.join([packet({'choices':[{'delta':{key:value}}]}) for key,value in (
            ('reasoning_content','privateText'),('content','answerText'),('tool_calls',[{'id':'abc'}]))])
        raw+=packet({'choices':[],'usage':{'prompt_tokens':20,'completion_tokens':7,
            'prompt_tokens_details':{'cached_tokens':11}},'timings':{'cache_n':11,'prompt_n':9,
            'predicted_n':7,'predicted_ms':12.5,'secret':'privateText'}})+b'data: [DONE]\n\n'
        reply,marks=self.get([raw[:1],raw[1:55],raw[55:300],raw[300:]])
        with reply:
            self.assertEqual(reply.read(4000),raw)
        meta=marks.output[-1][1]
        self.assertEqual(meta['usage']['cached_tokens'],11)
        self.assertEqual(meta['timings']['predicted_n'],7)
        self.assertEqual(meta['deltas'],dict(reasoning=1,text=1,tool=1))
        self.assertTrue(meta['done'])
        self.assertEqual(digest(raw),meta['chunk_digest'])
        self.assertEqual(meta['size'],len(raw))
        self.assertIsNone(meta['error'])
        for value in ('NeverCopyThis','answerText','privateText','abc\\"'):
            self.assertNotIn(value,json.dumps(marks.output))

    def test_interrupted_stream_fails_closed(self):
        one=packet({'choices':[{'delta':{'content':'test'}}]})
        reply,marks=self.get([one],b'12\r\nhalf')
        with reply,self.assertRaises(http.client.IncompleteRead):
            reply.read()
        meta=marks.output[-1][1]
        self.assertEqual(meta['chunk_digest'],digest(one))
        self.assertEqual(meta['error'],'IncompleteRead')
        self.assertFalse(meta.get('done'))
        self.assertNotIn('sha256',meta)
        self.assertNotIn('usage',meta)

    def test_no_guess_from_frame_counts(self):
        counts=FrameCounts(monotonic())
        counts.piece(b'data: something\n\ndata: [DONE]\n\n',monotonic())
        self.assertTrue(counts.flags['unparsed_frame'])
        self.assertNotIn('timings',counts.summary())
        self.assertNotIn('usage',counts.summary())

    def test_rollback_even_on_fault(self):
        marks=Counts()
        with self.assertRaises(RuntimeError),replace(marks,'next_id',lambda: 2):
            self.assertEqual(marks.next_id(),2)
            raise RuntimeError()
        self.assertNotIn('next_id',vars(marks))
        self.assertEqual(marks.next_id(),1)


if __name__=='__main__':
    unittest.main()
