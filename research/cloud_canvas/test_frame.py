"""Check legacy and current comparison inputs without a browser."""

import unittest

from parity import differences
from summarize import FrameChecks


def observation(*, legacy=False):
    frame = dict(visible=2, targets=3, minimum=13, wrongOwner=0, mismatched=0)
    for key in ('positions', 'hits', 'labels', 'wire', 'order'):
        frame[key] = '0' * 64
    if not legacy:
        frame.update(overlays=[], blocked=[])
    return dict(
        frame=frame,
        nodes=1,
        edges=1,
        camera=[1, 0, 0, 1],
        nodeHash='n',
        edgeHash='e',
        bitmap='a',
        small=0,
        collisions=0,
        clipped=0,
    )


class DisplayEvidence(unittest.TestCase):
    def test_legacy_is_unmeasured(self):
        a, b = observation(legacy=True), observation(legacy=True)
        checks = FrameChecks()
        checks.add(2, [(a, b)], 'base')
        self.assertEqual(checks.occlusion, [])
        self.assertNotIn('Overlay', differences(a, b))
        self.assertNotIn('Blocked', differences(a, b))

    def test_partial_or_ambiguous_evidence(self):
        missing = observation()
        del missing['frame']['blocked']
        bad = observation()
        bad['frame']['overlays'].append(['path', 'e', 'legend'])
        truncated = observation()
        truncated['frame']['blocked'].append(['edge', 'e'])
        for other in [missing, bad, truncated, observation(legacy=True)]:
            for pair in [(other, observation()), (observation(), other)]:
                with self.assertRaisesRegex(ValueError, 'Incomplete'):
                    FrameChecks().add(2, [pair], 'base')

    def test_same_covered_text_is_counted_separately_from_a_difference(self):
        a, b = observation(), observation()
        for row in (a, b):
            row['frame']['overlays'].append(['node', 'A', 'legend'])
        self.assertFalse(any(differences(a, b).values()))
        b['frame']['overlays'].append(['body', 'B', 'status'])
        diff = differences(a, b)
        self.assertTrue(diff['Overlay'])
        self.assertFalse(diff['Blocked'])
        for row in (a, b):
            row['frame']['blocked'].append(['body', 'B', 'other'])
        self.assertTrue(differences(a, b)['Blocked'])
        checks = FrameChecks()
        checks.add(2, [(a, b)], 'base')
        self.assertEqual(checks.occlusion, [[2, 'base', 1, 1, 1, 0, 1], [2, 'rust', 1, 1, 1, 1, 1]])


if __name__ == '__main__':
    unittest.main()
