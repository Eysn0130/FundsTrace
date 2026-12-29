"""Independent order, role, binding and input checks, with no product inference."""
from pathlib import Path
import unittest
from unittest.mock import patch

import deadline_spec as spec
from driver import binding, scope


class Schedule(unittest.TestCase):
    def test_conservation(self):
        x = spec.plan()
        self.assertEqual(x['positions'], ['observe_a', 'signal_a', 'signal_b', 'observe_b'])
        self.assertEqual((x['cycles'], x['offers'], x['retries']), (10, ['cold', 'warm', 'short'], 0))
        self.assertEqual(x['scope'], binding(scope(1, epoch=3, grant=2)))
        self.assertEqual(x['budgets_ms'], [180000, 180000, 50])
        self.assertEqual(x['roles'], {name: dict(threads=2, context=8192, slots=1, output_tokens=0)
                                      for name in ('d1-2b', 'd3-nano')})
        self.assertEqual(sum(x['roles'][r]['threads'] for r in x['roles']), 4)
        self.assertFalse(x['cache'])
        self.assertEqual(x['tool_calls'], 0)

    def test_changed_input(self):
        for value in ('x'*743, 'x'*742, 'x'*744):
            with patch.object(Path, 'read_bytes', return_value=spec.encode([value]).encode()):
                with self.assertRaisesRegex((ValueError, RuntimeError), 'development input'):
                    spec.packet(Path('.'))

    def test_budget_and_role_order(self):
        for change in ({'CAP': {'pair': 180001}}, {'FIRST': list(reversed(spec.FIRST))}):
            with patch.multiple(spec, **change):
                with self.assertRaisesRegex((ValueError, RuntimeError), 'contract drift'):
                    spec.plan()


if __name__ == '__main__':
    unittest.main()
