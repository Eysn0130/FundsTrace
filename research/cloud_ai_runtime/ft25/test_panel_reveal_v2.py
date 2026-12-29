"""Synthetic controls. Never open measurement stores or answers."""
import inspect
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import panel_reveal_v2 as r


class Readback(unittest.TestCase):
    def test_single_name_only(self):
        r.verify_source()
        old = inspect.getsource(r.holdout.reveal)
        new = inspect.getsource(r.reveal)
        self.assertEqual(len(new)-len(old), len('holdout.'))
        for extra in (old, new+' ', new.replace('gate(a,b)', 'gate(b,a)'),
                      new.replace('attested=True', 'attested=False'),
                      new.replace('sum(readback)', '0'), new.replace('verified[kind]', 'wrong[kind]')):
            with self.assertRaises(ValueError):
                r.same_reader(old, extra)

    def test_original_failure_precedes_label(self):
        with TemporaryDirectory() as path:
            d = Path(path)
            with patch.object(r.holdout, 'validate', return_value={'arms': [{'mode': 'control'}]}), \
                    self.assertRaises(UnboundLocalError):
                r.holdout.reveal(d, d)

    def test_checks_first_stamp_before_label(self):
        with TemporaryDirectory() as path:
            d = Path(path)
            with patch.object(r, 'validate', return_value={'arms': [{'mode': 'control'}]}), \
                    self.assertRaises(FileNotFoundError) as raised:
                r.reveal(d, d)
            self.assertEqual(Path(raised.exception.filename).name, '00_control.pinned')

    def test_excess_or_missing_or_failed(self):
        with TemporaryDirectory() as path:
            d = Path(path)
            out = d/'arm'
            out.mkdir()
            f = out/'spec'
            f.write_text('fixed')
            with patch.object(r.panel_public, 'commitment', return_value=({'arms': [{'mode': 'control'}]}, '')), \
                    patch.object(r.panel_public, 'stamp_chain', side_effect=AssertionError):
                for name in ('', 'extra.pinned', '00_control.failed'):
                    if name:
                        (out/'00_control.pinned').touch()
                        (out/name).touch()
                    with self.assertRaisesRegex(ValueError, 'incomplete'):
                        r.closed(d, out, f)
                    if name:
                        (out/name).unlink()


if __name__ == '__main__':
    unittest.main()
