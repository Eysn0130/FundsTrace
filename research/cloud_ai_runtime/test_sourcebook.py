import unittest

from sourcebook import audit,make
from worker import decode,encode

class Book(unittest.TestCase):
    def test_reveal(self):
        p,l=make(47)
        self.assertEqual((p,l),make(47))
        r=audit(p,l)
        self.assertEqual(r['tasks'],dict(trace=4,mirror=4,column=4))
        self.assertEqual(r['original_records'],52)
        self.assertEqual(r['unknown_required'],12)
        self.assertEqual(sum(r['counts'].values()),52)
        for i in range(0,len(p),2):
            self.assertEqual(l[i]['source_sha'],l[i+1]['source_sha'])
            self.assertNotEqual(l[i]['request'],l[i+1]['request'])

    def test_every_rival_and_exact_precision(self):
        packets,oracle=make(81)
        for i in range(0,len(packets),2):
            question=decode(packets[i])
            src=decode(question['state'])
            if src['kind']=='column':
                src['columns'][0]['cells'][-1]['text']='0.000'
            else:
                src['rivals'][0]['cell']='other'
            question['state']=encode(src)
            changed=packets.copy()
            changed[i]=encode(question)
            with self.assertRaises(ValueError):
                audit(changed,oracle)

    def test_dropped_scope(self):
        p,l=make(15)
        for q in (p[:-1],p+p[:2],p[::-1]):
            with self.assertRaises(ValueError):
                audit(q,l)
        with self.assertRaises(ValueError):
            audit(p+p,l+l)


if __name__=='__main__':
    unittest.main()
