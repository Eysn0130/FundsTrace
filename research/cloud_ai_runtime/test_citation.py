import unittest
from citation import Page,digest
from driver import scope
from sessions import BOOKS


class Provenance(unittest.TestCase):
    def setUp(self):
        self.c,self.k=scope(2),scope(3)
        self.docs=BOOKS[1].copy()
        self.docs[0]=self.docs[0].replace('Violet','蓝色')
        self.p=Page.read(self.c,self.k,self.docs,'shipment reference')
        self.tool=dict(name='read_source_witness',facts_sha256=digest(self.docs[0]))

    def verify(self,answer):
        return self.p.verify(self.c,self.k,self.docs,self.tool,answer)['verified']

    def test_offsets(self):
        self.assertTrue(self.verify('V-240 [R1]'))
        self.assertEqual(self.docs[0].encode()[self.p.start:self.p.end],b'V-240')
        for attack in ['V -240 [R1]','V-240 [R2]','P-617 [R1]','V-385 [R1]','V-240 [R1][R1]']:
            self.assertFalse(self.verify(attack))

    def test_sources(self):
        for target in ('edition','revision','grant','canvas','case','session','epoch'):
            for owner in (self.c,self.k):
                owner[target]+=2
                with self.assertRaises(ValueError):
                    self.verify('V-240 [R1]')
                owner[target]-=2
        self.docs[2]+='!'
        with self.assertRaises(ValueError):
            self.verify('V-240 [R1]')
        self.docs[2]=self.docs[2][:-1]
        self.tool['facts_sha256']=digest(BOOKS[2][0])
        with self.assertRaises(ValueError):
            self.verify('V-240 [R1]')

    def test_damaged(self):
        for changed in [self.docs[:2],list(reversed(self.docs)),BOOKS[2],
                   [self.docs[0]+' Basalt shipment reference V-240.',*self.docs[1:]]]:
            self.docs=changed
            with self.assertRaises(ValueError):
                self.verify('V-240 [R1]')


if __name__=='__main__':
    unittest.main()
