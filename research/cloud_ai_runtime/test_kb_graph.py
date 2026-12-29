"""Synthetic metadata and mount tests. Never invoke Go."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import kb_graph as graph


class Metadata(unittest.TestCase):
    def test_ordered_offline_graph(self):
        rows = b'first second\nthird fourth\n'
        self.assertEqual(graph.confirm(rows, rows)['edges'], 2)
        for a, b in ((rows, rows[::-1]), (b'', b''), (b'one', b'one')):
            with self.assertRaises(ValueError):
                graph.confirm(a, b)

    def test_fixed_command(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for sub in ('source', 'go', 'work/tmp', 'work/cache', 'work/modules'):
                (root/sub).mkdir(parents=True)
            with patch.dict('os.environ', {}, clear=True):
                for network in (True, False):
                    args, env = graph.scope(root, network)
                    self.assertEqual(args[-3:], [root/'go/bin/go', 'mod', 'graph'])
                    self.assertEqual('--share-net' in args, network)
                    self.assertEqual(env['GOPROXY'], 'https://proxy.golang.org' if network else 'off')
                    self.assertNotIn('HTTPS_PROXY', env)
                    self.assertEqual(args.count('--bind'), 1)
                    self.assertEqual(args[args.index('--bind')+1], root/'work')
            (root/'work/tmp').rmdir()
            (root/'work/tmp').symlink_to('cache')
            with self.assertRaises(ValueError):
                graph.scope(root, False)

    def test_changed_lock(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p/'go.mod').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                graph.frozen(p)


if __name__ == '__main__':
    unittest.main()
