"""Field and pixel accounting for the crossed order diagnostic."""

import io
from copy import deepcopy
import json
import unittest
import zlib

from PIL import Image

from focus_order_lab import (
    MODEL,
    OpeningSwap,
    changed,
    complete_rows,
    describe,
    draw_changes,
    item_sets,
    pixels,
)


def surface(*edges):
    return zlib.compress(json.dumps([[], list(edges)]).encode())


def picture(rgba):
    result = io.BytesIO()
    canvas = Image.new('RGBA', (11, 7), (6, 2, 1, 255))
    canvas.putpixel((3, 2), rgba)
    canvas.save(result, format='PNG')
    return result.getvalue()


class FocusTest(unittest.TestCase):
    def test_isolate_opening_slot_exchange_and_replay_both_permutations(self):
        for mode in ('first', 'later'):
            graph = dict(
                nodes=[dict(account=f'R{i}') for i in range(7)],
                edges=[dict(source=f'R{i}', target=f'R{i + 1}') for i in range(6)],
                tracked_ids=[9, 1, 2],
            )
            study = OpeningSwap(lambda: deepcopy(graph), mode)
            saved = {}
            for label, replay in [('A', False), ('B', False), ('B', True), ('A', True)]:
                for step in ('open', 'remove', 'restore'):
                    phase = label + ' ' + step
                    study.arm(phase, replay)
                    result = study()
                    if replay:
                        self.assertEqual(result, saved[phase])
                    else:
                        saved[phase] = result
                    graph['nodes'].reverse()
                    graph['edges'].reverse()
            study.verify()
            row = saved['B open']
            expected = ['R1', 'R0', 'R2'] if mode == 'first' else ['R0', 'R2', 'R1']
            self.assertEqual([r['account'] for r in row['nodes'][:3]], expected)
            self.assertEqual([r['source'] for r in row['edges'][:3]], expected)
            self.assertEqual(saved['A remove'], saved['B remove'])
            self.assertEqual(saved['A restore'], saved['B restore'])

    def test_reject_same_slots_with_changed_facts(self):
        facts = dict(
            nodes=[dict(account=f'R{i}') for i in range(4)],
            edges=[dict(source=f'R{i}', target=f'R{i + 1}') for i in range(3)],
            tracked_ids=[1, 2, 3],
        )
        study = OpeningSwap(lambda: deepcopy(facts), 'first')
        study.arm('A open', False)
        study()
        facts['edges'][0]['ids'] = [4]
        study.arm('B open', False)
        with self.assertRaisesRegex(AssertionError, "nonidentical projection"):
            study()

    def test_incidence_prefix_is_independent_of_current_selection_order(self):
        row = dict(focused=['d', 'b', 'a'], incident=['a', 'b', 'c'], dense=True, local=False)
        self.assertTrue(describe(row)['prefix'])
        self.assertEqual(describe(row)['fan'], 2)
        self.assertFalse(describe(dict(row, focused=['c', 'd']))['prefix'])

    def test_different_draw_order_alone_does_not_count_as_a_style_change(self):
        edges = [dict(id='a', shape=dict(arrows=[None, False])), dict(id='b', shape=dict(arrows=[None, {}]))]
        self.assertEqual(changed(surface(*edges), surface(*reversed(edges)), 'surface', set(), set()), {})

    def test_nested_boolean_is_distinct_from_zero(self):
        a, b = [surface(dict(id='a', shape=dict(arrows=[None, {'value': v}]))) for v in [False, 0]]
        delta = changed(a, b, 'surface', set(), set())
        self.assertEqual(delta['edges']['fields'], {'shape.arrows': 1})

    def test_mark_current_past_and_unrelated_changes_once_per_key(self):
        a = surface(*[dict(id=k, shape=dict(paint=[False], visible=True)) for k in 'abc'])
        b = surface(*[dict(id=k, shape=dict(paint=[True])) for k in 'abc'])
        summary = changed(a, b, 'surface', {'b'}, {'b', 'a'})
        self.assertEqual(
            summary,
            dict(
                edges=dict(items=3, fields={'shape.paint': 3, 'shape.visible': 3}, inCurrent=1, outsideSeen=1)
            ),
        )

    def test_detect_missing_nested_field_and_boolean(self):
        def model(style):
            row = dict(id='a', style=style)
            return surface([row.get(col) for col in MODEL])

        delta = changed(
            model({'endArrow': False, 'lineWidth': None}), model({'endArrow': 0}), 'model', set(), set()
        )
        self.assertEqual(delta['edges']['fields'], {'style.endArrow': 1, 'style.lineWidth': 1})

    def test_classify_missing_and_false_as_different_without_disclosing_values(self):
        def model(selected):
            rows = []
            for key, value in zip('abcde', selected, strict=True):
                item = dict(id=key, style=value)
                rows.append([item.get(col) for col in MODEL])
            return surface(*rows)

        a = model(
            [
                {},
                dict(selected=False),
                dict(selected=None),
                dict(selected={'stroke': 'red'}),
                dict(selected=0),
            ]
        )
        b = model(
            [
                dict(selected={}),
                {},
                dict(selected=False),
                dict(selected={'stroke': 'green'}),
                dict(selected=True),
            ]
        )
        delta = changed(a, b, 'model', set(), set())['edges']
        self.assertEqual(delta['items'], 5)
        self.assertEqual(delta['fields'], {'style.selected': 4, 'style.selected.stroke': 1})
        self.assertEqual(
            delta['types'],
            {
                'style.selected absent -> object': 1,
                'style.selected false -> absent': 1,
                'style.selected null -> false': 1,
                'style.selected.stroke string -> string': 1,
                'style.selected number -> true': 1,
            },
        )

    def test_saved_page_includes_raw_fields_time_appearance_and_membership(self):
        expected = {
            '7': dict(fields={'交易金额': '0.07', '交易币种': 'CNY', '交易时间': '2026-02-01 12:00:00'})
        }
        row = dict(id='7', trade_time='2026-02-01 12:00:00', amount='0.07', currency='CNY', balance=None)
        item = dict(
            rows=[row],
            kind='mixed',
            mode='observations',
            table='synthetic',
            got=dict(rows=[['7']], page=1, members=['7']),
        )

        def read(value):
            return complete_rows([json.dumps(value)], 'mixed', expected, False)

        known = read(item)
        for altered in [
            dict(item, rows=[dict(row, balance='0.00')]),
            dict(item, table='different'),
            dict(item, got=dict(item['got'], members=['9'])),
        ]:
            self.assertNotEqual(known, read(altered))
        for key, value in [('trade_time', '2026-02-01 12:00:01'), ('amount', '0.70'), ('currency', 'EUR')]:
            other = deepcopy(item)
            other['rows'][0][key] = value
            with self.assertRaises(AssertionError):
                read(other)
        with self.assertRaises(ValueError):
            complete_rows([], 'mixed', expected, False)

    def test_reject_duplicates_incomplete_output_and_changed_keys(self):
        a = dict(id='a')
        b = dict(id='b')
        for right in [surface(a, a), surface(), surface(b)]:
            with self.assertRaises(AssertionError):
                changed(surface(a), right, 'surface', set(), set())
        with self.assertRaises(AssertionError):
            changed(surface(), surface(), 'surface', set(), set(), 1)

    def test_count_first_and_passive_overlap_by_data_key_not_slot(self):
        def record(first, passive):
            kind = dict(first=first, passive=passive, total=3)
            return dict(nodes=kind, edges=kind)

        a = dict(initial=record('a', ['b', 'c']), current=record('a', ['c']))
        b = dict(initial=record('b', ['a', 'c']), current=record('a', ['a']))
        sets, info = item_sets(a, b, 3)
        self.assertEqual(info['initial_nodes'], dict(firstChanged=True, passive=[2, 2], different=2))
        left, right = [
            surface(*[dict(id=k, selected=k in selected) for k in 'abc']) for selected in ['ab', 'a']
        ]
        out = changed(left, right, 'surface', set(), set(), indices=sets)['edges']
        self.assertEqual(out['initial'], dict(first=1, passive=1))
        self.assertEqual(out['current'], dict(first=0, passive=0))
        with self.assertRaises(AssertionError):
            item_sets(a, dict(b, current=record('b', ['c', 'c'])), 3)

    def test_never_substitute_the_restored_draw_for_a_live_failure(self):
        clean = picture((1, 2, 3, 255))
        live = picture((1, 2, 4, 255))
        frames = dict(native=clean, edges=live, nodes=clean, both=live, reverse=live, restored=clean)
        self.assertEqual(
            draw_changes(live, frames), dict(edges=1, nodes=0, both=1, reverse=1, restored=0, live=1)
        )
        del frames['restored']
        with self.assertRaises(AssertionError):
            draw_changes(live, frames)

    def test_count_colour_only_and_alpha_only_changes(self):
        a = picture((6, 2, 1, 255))
        self.assertEqual(pixels(a, a), 0)
        self.assertEqual(pixels(a, picture((6, 2, 2, 255))), 1)
        self.assertEqual(pixels(a, picture((6, 2, 1, 254))), 1)


if __name__ == '__main__':
    unittest.main()
