import unittest
from worker import Provisional,QWEN,encode


def frame(delta,finish=None,index=0,model=QWEN,identity='fixed'):
    return ('data: '+encode(dict(id=identity,model=model,
        choices=[dict(index=index,delta=delta,finish_reason=finish)]))+'\n').encode()


class ProvisionalTest(unittest.TestCase):
    def setUp(self):
        self.events=[]
        self.pipe=Provisional(lambda text,wire:self.events.append((text,wire)))

    def test_exact_stream_prefix_and_terminal_hold(self):
        role=frame(dict(role='assistant',content=''))
        first=frame(dict(content='港'))
        second=frame(dict(content=' room'))
        for part in (role,b'\n',first,b'\n',second,b'\n',frame({},'stop'),b'\n',b'data: [DONE]\n',b'\n'):
            self.pipe.feed(part)
        self.assertEqual(self.events,[('港',(role+b'\n'+first+b'\n').decode()),
                                      (' room',(second+b'\n').decode())])
        self.assertTrue(self.pipe.sealed)

    def test_unapproved_frames_never_relay(self):
        for bad in (frame(dict(content='x'),index=1),frame(dict(role='system')),
                    frame(dict(tool_calls=[])),frame(dict(reasoning_content='y')),
                    frame(dict(content=12)),frame(dict(content='x'),model='wrong'),
                    b'event: fake\n'):
            p=Provisional(lambda *_:self.fail('invalid data relayed'))
            with self.assertRaises(ValueError):
                p.feed(bad)
                p.feed(b'\n')
        self.pipe.feed(frame(dict(role='assistant')))
        with self.assertRaises(ValueError):
            self.pipe.feed(frame(dict(content='x'),identity='other'))
        self.assertFalse(self.events)

    def test_truncated_frame_is_not_emitted(self):
        self.pipe.feed(frame(dict(content='unfinished')))
        self.assertFalse(self.events)
        with self.assertRaises(ValueError):
            self.pipe.feed(frame(dict(content='next')))


if __name__=='__main__':
    unittest.main()
