"""Fixed expected launch outcomes. These tests launch no CLI or model."""
import unittest

import qcpu_clock as clock


class Clock(unittest.TestCase):
    def test_no_round_up_or_extension(self):
        for n in (1,2,999,1000,1001,1003,239999,240000,359999):
            for delta in (0,1,999999):
                self.assertEqual(clock.whole(n*10**6+delta),n)
        self.assertEqual(clock.whole(360000000000),360000)
        for value in (0,1,-1,999999,True,1e6,360000000001,2**64):
            with self.assertRaises(ValueError):
                clock.whole(value)

    def test_full_range(self):
        # Some integral values would regain a fractional tail if converted
        # to seconds in binary64 and multiplied by 1000 again.
        count=0
        for i in range(1,360001):
            result=clock.whole(i*10**6)
            self.assertIs(type(result),int)
            self.assertEqual(result,i)
            count+=i/1000*1000!=i
        self.assertGreater(count,0)

    def test_controls(self):
        data=clock.read()
        self.assertEqual(clock.check_startup(data)['offers'],8)
        for edit in (lambda d:d['controls'].pop(),lambda d:d['controls'][2].update(exit=0),
                     lambda d:d['controls'][0].update(exit=False),
                     lambda d:d['controls'][1].update(ms='359000.5'),
                     lambda d:d.update(model_calls=False),lambda d:d.update(authority=True)):
            data=clock.read()
            edit(data)
            with self.assertRaises(ValueError):
                clock.check_startup(data)

    def test_disjoint(self):
        case=clock.registration()
        self.assertEqual((case['retries'],case['offers'],case['replace']),(0,16,False))
        self.assertNotEqual(case['parent'],case['startup'])
        self.assertEqual(clock.pin(case),'2db428b83733a1b69144e28b4aa3b8dfb1d409b6460eb29927344422006a9181')


if __name__=='__main__':
    unittest.main()
