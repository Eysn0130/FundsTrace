"""Reject omitted action pairs and incomplete work even if both arms omitted them."""

from copy import deepcopy
import unittest

from ledger_report import (
    planned,
    repeats,
    returns_after_selection,
    route_sample,
    summary,
    validate_actions,
    validate_transport,
    verify_differences,
)
from ledger_perf_lab import compare
from memory_probe import Peak


class RouteSeparation(unittest.TestCase):
    def sample(self, kind, action, mode, routes):
        data = dict(
            kind=kind, name=action, mode=mode, elapsed=90, bytes=len(routes) * 100, fetches=len(routes)
        )
        data['service'] = [[route, 30, 0, 32, 40, 100] for route in routes]
        return data

    def test_full_window(self):
        for kind, action, mode, routes in [
            ('edge', 'open', 'events', ['events', 'ids']),
            ('mixed', 'open', 'observations', ['profile', 'main', 'ids'] + ['account'] * 11),
            ('fan', 'open', 'observations', ['ids']),
            ('fan', 'relationsPage', 'relations', ['ids']),
            ('unknown', 'open', 'observations', ['ids', 'account', 'main']),
            ('unknown', 'article', None, ['manifest', 'bind', 'original', 'journal', 'ids']),
            ('unknown', 'close', None, []),
        ]:
            sample = self.sample(kind, action, mode, ['other', *routes])
            self.assertEqual([m[0] for m in route_sample(sample, 501)], routes)
            if 'ids' in routes:
                sample['service'].pop(1 + routes.index('ids'))
                with self.assertRaises(AssertionError):
                    route_sample(sample, 501)

    def test_stages(self):
        for ix, value in [(0, 'other'), (1, -1), (2, 33), (3, 41), (4, 91), (5, 101)]:
            sample = self.sample('edge', 'page', 'events', ['events', 'ids'])
            sample['service'][1][ix] = value
            with self.assertRaises(AssertionError):
                route_sample(sample, 501)


class IndependentComparison(unittest.TestCase):
    def test_recorded_differences_and_repeated_profiles(self):
        opening = dict(content='facts', models='shape', ids=2, nodes=3, edges=1)
        walk = dict(
            fan=dict(
                view=dict(scene=dict(bitmap='light'), blocked=0),
                articles=None,
                pages=dict(events=dict(members='all', sequence='forward', count=2)),
            )
        )
        left = dict(measured='rustPager', block=1, opening=opening, final=opening, walks=[walk])
        right = deepcopy(left)
        right['measured'] = 'nativePager'
        target = right['walks'][0]['fan']
        target['view']['scene']['bitmap'] = 'dark'
        target['pages']['events']['sequence'] = 'backward'
        wanted = [[1, 'fan', 'scene', 'bitmap'], [1, 'fan', 'pages', 'events', 'sequence']]

        def check(diffs, legacy=False):
            verify_differences((left, right), dict(block=1, differences=diffs), legacy)

        check(wanted)
        check([wanted[0], [1, 'fan', 'pages']], True)
        for invalid in [[], wanted[:1], wanted + [wanted[0]], wanted + [['final', 'nodes']]]:
            with self.assertRaises(AssertionError):
                check(invalid)
        repeat = deepcopy(right)
        repeat['measured'] = left['measured']
        repeat['block'] = 2
        repeat['walks'] *= 2
        self.assertEqual(
            repeats([left, right, repeat])['rustPager'],
            (2, {'fan/scene/bitmap': 2, 'fan/pages/events/sequence': 2}),
        )
        with self.assertRaises(AssertionError):
            verify_differences((left, repeat), dict(block=1, differences=wanted), False)
        later = deepcopy(repeat)
        later['walks'].append(deepcopy(walk))
        self.assertEqual(returns_after_selection(repeat), (0, {}))
        self.assertEqual(
            returns_after_selection(later), (1, {'fan/scene/bitmap': 1, 'fan/pages/events/sequence': 1})
        )
        del target['view']['blocked']
        with self.assertRaises(AssertionError):
            check(wanted)


class Transport(unittest.TestCase):
    def test_open_then_references(self):
        for n in (7999, 8000, 8001):
            large = n >= 8000
            rows = []
            for phase in ('open', 'remove', 'restore'):
                reference = large and phase != 'open'
                media = 'application/x-ndjson' if large and not reference else 'application/json'
                rows.append(
                    dict(
                        stage=phase,
                        framed=large,
                        streams=int(large),
                        nodeRefs=n - 1 if reference else 0,
                        edgeRefs=n if reference else 0,
                        reads=[dict(status=200, versioned=True, media=media, base=reference)],
                    )
                )
            validate_transport(rows, n)
            for stage, key, value in [
                (1, 'streams', 2),
                (2, 'nodeRefs', 0 if large else 1),
                (0, 'framed', not large),
            ]:
                invalid = deepcopy(rows)
                invalid[stage][key] = value
                with self.assertRaises(AssertionError):
                    validate_transport(invalid, n)
            rows[1]['reads'][0]['media'] = 'application/x-ndjson'
            with self.assertRaises(AssertionError):
                validate_transport(rows, n)


class SampleWindows(unittest.TestCase):
    def test_scoped_peak(self):
        p = Peak(timeline=True)
        with self.assertRaises(ValueError):
            p.window(1, 3)
        p.data = {}
        p.samples = [[0, 900, 1], [1.25, 30, 90], [1.5, 80, 60], [2, 1, 990]]
        self.assertEqual(
            p.window(1, 1.875),
            dict(
                peakRss=80,
                runnerRss=90,
                combinedRss=140,
                rssSamples=2,
                rssWorstGapMs=375.0,
                rssObserver='child',
            ),
        )
        for bounds in [(1.5, 1.875), (2, 1), (1, 1), (3, 5)]:
            with self.assertRaises(ValueError):
                p.window(*bounds)


class TrustedSchedule(unittest.TestCase):
    def setUp(self):
        self.setup = dict(rounds=2, size=501, allPages=True)
        actions = list(planned(501, True))
        self.assertEqual(len(actions), 95)
        self.events = []
        for i, (kind, name, page, mode) in enumerate(actions * 2):
            self.events.append(
                dict(
                    kind=kind,
                    name=name,
                    mode=mode,
                    page=page,
                    queue=1,
                    elapsed=18 if name == 'pickAndOpen' else 8,
                    worst=4,
                    frames=2,
                    start=i * 10,
                    end=i * 10 + 8,
                    event=None,
                    ready=2,
                    fetches=1,
                    bytes=44,
                    slowest=3,
                    toLast=4,
                    afterLast=4,
                )
            )
        self.check(self.events)

    def check(self, events):
        validate_actions(self.setup, dict(timings=events))

    def test_tail_actions_required(self):
        self.assertEqual(sum(r['page'] == 11 for r in self.events), 14)
        self.assertEqual(sum(r['name'] == 'article' for r in self.events), 4)
        for ix in (2, 5, 90, 95, 182, 186, 189):
            with self.subTest(ix=ix), self.assertRaises(AssertionError):
                self.check(self.events[:ix] + self.events[ix + 1 :])

    def test_invalid_timing(self):
        for index, key, value in [
            (3, 'page', 1),
            (0, 'elapsed', float('nan')),
            (2, 'elapsed', 8),
            (0, 'ready', 9),
            (4, 'frames', 1),
            (5, 'toLast', 2),
            (188, 'fetches', 0),
        ]:
            with self.subTest(key=key), self.assertRaises(AssertionError):
                events = deepcopy(self.events)
                events[index][key] = value
                self.check(events)
        self.assertEqual(summary(range(1, 21)), ['10.5', '19.0', '20.0'])
        self.assertEqual(summary([]), ['—'] * 3)

    def test_mismatched_sequences_survive_equal_members_and_bitmaps(self):
        counts = dict(content='graph', models='all', nodes=80, edges=80, ids=181)
        view = dict(
            scene=dict(bitmap='equal'),
            view=dict(wire='first', order='first'),
            clarity={},
            overlays=0,
            blocked=0,
        )
        page = dict(members='equal', sequence='first', count=51)
        fan = dict(pages=dict(observations=page), articles=None, font=13, clipped=False, view=view)
        profile = dict(arm='nativePager', graph=counts, final=counts, walks=[dict(fan=fan)])
        second = deepcopy(profile)
        second['arm'] = 'rustPager'
        self.assertEqual(compare(profile, second), [])
        other = second['walks'][0]['fan']
        other['pages']['observations']['sequence'] = 'second'
        other['view']['view']['order'] = 'second'
        self.assertEqual(
            compare(profile, second),
            [[1, 'fan', 'pages', 'observations', 'sequence'], [1, 'fan', 'view', 'order']],
        )


if __name__ == '__main__':
    unittest.main()
