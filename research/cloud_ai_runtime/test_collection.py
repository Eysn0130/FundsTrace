"""Receipt corruption tests. No inference performance is inferred here."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from checked import result
from holdout import tree
from worker import encode, sha


class Collection(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.stats=dict(samples=1,exit=0,survivors=0,sampled_tree_kib=3000000,sampled_servers_kib=2900000)
        self.data=b'receipt integrity test'
        (self.path/'meter').write_text(encode(self.stats))
        (self.path/'receipts').write_bytes(self.data)
        (self.path/'pin').write_text(encode(dict(program='test',meter=self.stats,receipts=sha(self.data))))

    def test_receipts(self):
        self.assertEqual(result(self.path,'test')[0],self.data)
        with self.assertRaises(ValueError):
            result(self.path,'other')
        (self.path/'receipts').write_bytes(self.data[:-1])
        with self.assertRaises(ValueError):
            result(self.path,'test')

    def test_failed_pin_and_memory_events(self):
        pin=dict(program='test',meter=self.stats,receipts=sha(self.data),returncode=0)
        for oom,killed in ((1,0),(0,1),(0,0)):
            pin['memory_events']=dict(oom=oom,oom_kill=killed)
            (self.path/'pin').write_text(encode(pin))
            if not (oom or killed):
                self.assertEqual(result(self.path,'test')[0],self.data)
                (self.path/'failed').write_text('failed')
            with self.assertRaises(ValueError):
                result(self.path,'test')

    def test_meter(self):
        self.assertEqual(tree(self.path),self.stats)
        for key,value in [('survivors',1),('exit',1),('samples',0),('sampled_servers_kib',3000001),
                          ('sampled_tree_kib',2500000)]:
            (self.path/'meter').write_text(encode({**self.stats,key:value}))
            with self.assertRaises(ValueError):
                result(self.path,'test')
            with self.assertRaises(ValueError):
                tree(self.path)


if __name__=='__main__':
    unittest.main()
