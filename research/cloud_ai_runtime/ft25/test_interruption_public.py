"""Use only the published control. No model invocation or tool execution."""
from copy import deepcopy
import unittest

import interruption_public as r


class Withdrawal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.prior = r.fixed('interaction.json', r.HISTORICAL)

    def attempt(self, row):
        return r.verify(row, self.prior, row['workers']['2'])

    def test_executed_is_not_delivered(self):
        result = self.attempt(self.prior)
        self.assertTrue(result['foreground']['tools'][0]['delivered_to_cli'])
        self.assertFalse(result['interrupted']['tools'][0]['delivered_to_cli'])
        self.assertIsNone(result['interrupted']['answer'])
        self.assertEqual(result['retry']['tools'], [])
        self.assertFalse(result['retry_correct'])

    def test_time_identity_and_stale_attempt(self):
        for keys, bad in [(['summary', 'total_ms'], 360000), (['withdrawal', 'history_erased'], False),
                          (['retry', 'dispatched', 0, 'epoch'], 1),
                          (['retry', 'dispatched', 0, 'generation'], 1),
                          (['preemption', 'review', 'completed_legs'], 1),
                          (['preemption', 'request'], '4'*64), (['retry', 'tools'], [{}]),
                          (['interrupted', 'answer'], '4'*64), (['adopted'], True)]:
            case = deepcopy(self.prior)
            obj = case
            for k in keys[:-1]:
                obj = obj[k]
            obj[keys[-1]] = bad
            with self.assertRaises(ValueError):
                self.attempt(case)

    def test_foreign_results(self):
        for path in ('foreground', 'interrupted'):
            event = deepcopy(self.prior)
            event[path]['tools'][0]['facts_sha256'] = '7'*64
            with self.assertRaises(ValueError):
                self.attempt(event)
        event = deepcopy(self.prior)
        event['retry']['dispatched'] = event['foreground']['dispatched'][:1]
        with self.assertRaises(ValueError):
            self.attempt(event)


if __name__ == '__main__':
    unittest.main()
