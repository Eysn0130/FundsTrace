"""Controls for the optional fan-close isolation test."""

import base64
import io
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from fan_close_lab import SCRIPT, compare_draws, toggle


class FanCloseTest(unittest.TestCase):
    def test_document_contains_only_the_requested_toggle(self):
        prefix = '<html><body><script src="other.js"></script>'
        off = prefix + '</body></html>'
        on = prefix + SCRIPT + '</body></html>'
        for base, original in [(True, off), (False, on)]:
            self.assertEqual(toggle(original, base, True), on)
            self.assertEqual(toggle(original, base, False), off)
            for malformed in [original.replace('</body>', ''), original + '</body>', original + SCRIPT]:
                with self.assertRaises(AssertionError):
                    toggle(malformed, base, True)

    def test_distinguish_live_from_each_full_draw(self):
        def image(colour):
            output = io.BytesIO()
            Image.new('RGBA', (7, 7), colour).save(output, 'PNG')
            return output.getvalue()

        def uri(data):
            return f"data:{Image.MIME['PNG']};base64," + base64.b64encode(data).decode()

        live = image('red')
        raw = image('blue')
        viewport = image('green')
        page = Mock()
        sample = {
            k: None
            for k in [
                'posture',
                'clarity',
                'current',
                'dense',
                'local',
                'focused',
                'incident',
                'muted',
                'model',
                'surface',
            ]
        }
        selected = dict(sample, png=live, scene={'bitmap': 'live'}, view={'wrongOwner': 0})
        after = dict(selected, png=viewport, scene={'bitmap': 'final'})
        payload = dict(live=uri(live), raw=uri(raw), viewport=uri(viewport), count=4)

        def check(info=payload, final=after, change=False):
            page.evaluate.return_value = info
            with (
                patch('fan_close_lab.capture', return_value=final),
                patch('fan_close_lab.changed', return_value=change),
            ):
                return compare_draws(page, SimpleNamespace(n=2), selected, 2, True)

        images, draws = check()
        self.assertEqual(draws, 2)
        self.assertEqual(images, dict(live=live, raw=raw, viewport=viewport))
        for item in [
            dict(payload, live=uri(raw)),
            dict(payload, viewport=uri(raw)),
            dict(payload, count=None),
            dict(payload, count=1),
            dict(payload, live='data:text/plain,'),
        ]:
            with self.assertRaises(AssertionError):
                check(info=item)
        for item in [
            dict(after, view={'wrongOwner': 1}),
            dict(after, scene={'bitmap': 'final', 'camera': []}),
        ]:
            with self.assertRaises(AssertionError):
                check(final=item)
        with self.assertRaises(AssertionError):
            check(change=True)


if __name__ == '__main__':
    unittest.main()
