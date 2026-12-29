"""Offline builder guard checks independent of a local package cache."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import rebuild_v2 as driver


class Projection(unittest.TestCase):
    def test_m32(self):
        driver.check_driver()
        self.assertEqual(driver.v1.file(
            Path(__file__).resolve().parents[1] / 'evidence/ft25_build_input.json'),
            driver.INPUT)

    def test_only_one_link(self):
        cc = Path(driver.CC)
        if not cc.is_file():
            self.skipTest('requires the pinned Debian compiler')
        sha = driver.v1.file(cc)
        old = driver.namespace(sha, repaired=False)
        new = driver.namespace(sha)
        self.assertEqual(new, old + ['--symlink', driver.CC, driver.LINK])
        self.assertIn('--unshare-all', new)
        self.assertIn('--clearenv', new)
        self.assertNotIn('/etc', new)
        with self.assertRaisesRegex(ValueError, 'compiler target'):
            driver.namespace('0' * 64)
