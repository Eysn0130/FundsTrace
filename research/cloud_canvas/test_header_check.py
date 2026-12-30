"""A failed header comparison must retain field names, never content."""

from subprocess import run
import unittest

from header_check import CHECK, DIFFERENCE


class HeaderTest(unittest.TestCase):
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
