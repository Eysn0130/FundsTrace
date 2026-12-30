"""A failed header comparison must retain field names, never content."""

from subprocess import run
import unittest
from unittest.mock import Mock, patch

from header_check import CHECK, DIFFERENCE, cycle


class HeaderTest(unittest.TestCase):
    def test_cycle_rejects_a_single_transient_change(self):
        def sequence(changed):
            page = Mock()

            def respond(source, arg=None):
                if 'observe(' in source:
                    i = respond.step
                    respond.step += 1
                    self.assertEqual(arg, i % 4 in (2, 3))
                    diff = changed and i == 2
                    return dict(
                        used=i,
                        delta=int(diff),
                        prior=int(diff or (changed and i == 3)),
                        changed=['scene.bitmap'] if diff else [],
                        blocked=0 if arg else 1,
                    )
                if 'finish(' in source:
                    return dict(raw=[0] * 9, viewport=[0] * 9)

            respond.step = 0
            page.evaluate.side_effect = respond
            with patch('header_check.emit'):
                try:
                    self.assertEqual(cycle(page, None), (0, 0))
                finally:
                    self.assertEqual(respond.step, 9)
                    page.evaluate.assert_called_with('headerCycle.dispose()')
                    self.assertEqual(page.locator.return_value.press.call_count, 4)
                    self.assertEqual(page.locator.return_value.click.call_count, 4)

        sequence(False)
        with self.assertRaisesRegex(AssertionError, 'Preserved header differences'):
            sequence(True)

    def test_report_each_changed_field_including_missing_keys(self):
        test = """
        const assert=require('node:assert/strict');
        const line=(view,scene,legend)=>JSON.stringify([view,scene,legend]);
        const camera=[1,0,0,0,1,0,0,0,1];
        const view={hits:'a',labels:'test'},scene={camera,bitmap:'a'};
        const initial=line(view,scene,'first');
        assert.deepEqual(diff(initial,initial),[]);
        assert.deepEqual(diff(initial,line(view,{...scene,bitmap:'b'},'first')),['scene.bitmap']);
        assert.deepEqual(diff(initial,line({hits:'b',order:1},{...scene,camera:[]},'second')),
          ['view.hits','view.labels','view.order','scene.camera','legend']);
        assert.deepEqual(diff(initial,line({labels:'test',hits:'a'},scene,'first')),['serialization']);
        assert.equal(typeof check,'function');
        """
        run(['node', '-e', 'const check=' + CHECK + ';const diff=' + DIFFERENCE + ';' + test], check=True)


if __name__ == '__main__':
    unittest.main()
