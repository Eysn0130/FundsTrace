"""Test the public V4 projection separately from the native framing controls."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import reader_cost as c


def reply():
    return dict(finish='tool_calls', done=True, delta_events=dict(text=1, tool=2))


def reader(result='returned', site=None):
    return dict(parser_result=result, wire_line=site, elapsed_ns=12, origin='native',
                seq=1, response_sha256='b'*64, closing_ns=None)


def exchange():
    pulse = dict(request='a'*64, response='b'*64, complete=True, first_text_s=4.5,
                 server_counters_present=True, observed_s=6.003, remaining_start_s=80,
                 remaining_return_s=74)
    counters = dict(prompt_n=20, prompt_ms=4050, predicted_n=2, predicted_ms=1100, cache_n=3)
    post = dict(seq=1, sha256=pulse['request'], stage_left_s=80,
                response=dict(**reply(), sha256='b'*64, after_s=6, size=500, timings=counters))
    return post, pulse


class Costs(unittest.TestCase):
    def test_reader_ownership(self):
        c.revision()
        for unsupported in ('reference_ab', 'pinned_ab', 'mix_resident_ab'):
            with self.assertRaisesRegex(ValueError, 'measured V4'):
                c.run(None, None, unsupported)

    def test_mixed_raise_does_not_infer_submission(self):
        p = reader('TerminalFailure', 721)
        self.assertEqual(c.branch(p, reply()), 'mixed_other_tool')
        self.assertEqual(c.branch(reader('MixedSubmission', 720), reply()), 'mixed_submission')
        for f in [reader('TerminalFailure', 720), reader('MixedSubmission', 721), reader('returned', 721)]:
            with self.assertRaises(ValueError):
                c.branch(f, reply())
        for invalid in [dict(done=False), dict(finish='stop'), dict(delta_events=dict(text=0, tool=1))]:
            with self.assertRaises(ValueError):
                c.branch(p, dict(reply(), **invalid))

    def test_residual_not_charged_to_reader(self):
        post, pulse = exchange()
        item = c.attribute(post, pulse, reader())
        self.assertEqual((item['http_s'], item['send_to_receive_log_s']), (6, 6.003))
        self.assertEqual(item['server']['http_less_native_ms'], 850)
        self.assertEqual(item['measured_parser_ns'], 12)
        for bad in [dict(origin='gateway'), dict(closing_ns=2), dict(response_sha256='d'*64), dict(seq=3)]:
            with self.assertRaises(ValueError):
                c.attribute(post, pulse, dict(reader(), **bad))

    def test_missing_complete_and_bounded_prefix(self):
        post, pulse = exchange()
        with self.assertRaises(ValueError):
            c.attribute(post, pulse, None)
        pulse.update(complete=False, response=None, server_counters_present=False)
        post.update(response=dict(after_s=6.0, size=131073, prefix_sha256='c'*64))
        partial = c.attribute(post, pulse, None)
        self.assertEqual(partial['branch'], 'bounded_prefix')
        for key in ['server', 'measured_parser_ns', 'native_response']:
            self.assertIsNone(partial[key])
        with self.assertRaises(ValueError):
            c.attribute(post, pulse, reader())
        post['response']['size'] -= 1
        with self.assertRaises(ValueError):
            c.attribute(post, pulse, None)

    def test_unassigned_exception_remains_unassigned(self):
        self.assertEqual(c.branch(reader('ValueError', 723), reply()), 'other_exception')
        with self.assertRaises(ValueError):
            c.branch(reader('MixedSubmission', 723), reply())
        with self.assertRaises(ValueError):
            c.branch(reader('TerminalFailure', True), reply())
        post, pulse = exchange()
        before = deepcopy((post, pulse))
        c.attribute(post, pulse, reader())
        self.assertEqual((post, pulse), before)


if __name__ == '__main__':
    unittest.main()
