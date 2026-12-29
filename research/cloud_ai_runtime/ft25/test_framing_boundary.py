"""Synthetic unit controls on the original parser and bounded HTTP reader. No model calls."""
from contextlib import ExitStack
from hashlib import sha256
from http.client import HTTPResponse, IncompleteRead
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
from app.services import desktop_model_trial as models
from app.services import official_review_gateway as gate
from app.services import official_review_wire as wire
from rejected import LIMIT, SOURCE

WIRE = 'ec1b511819ab9f8e570f27449ccf54d184a85a5e41d8cae8c0bacf8f71549bf7'
DONE = b'data: [DONE]\n\n'


def producer(content='{}', tool=False, size=None):
    delta = dict(content=content)
    if tool:
        fn = dict(name='mcp__fundstrace__case_db_schema', arguments='{}')
        delta['tool_calls'] = [dict(index=0, id='unit_01', type='function', function=fn)]
    choice = dict(index=0, delta=delta, finish_reason='tool_calls' if tool else 'stop')
    event = dict(model=wire._RECHECK, id='stream_01', choices=[choice])
    payload = b'data: ' + json.dumps(event).encode() + b'\n\n' + DONE
    if size is not None:
        # Valid SSE padding outside the JSON, never edit the evidence or the answer.
        if len(payload) > size:
            raise ValueError('test size')
        payload = b'\n' * (size-len(payload)) + payload
    return payload


def bounded(body, framing='chunked', missing=0):
    """Use stdlib's real length and chunk readers over isolated synthetic bytes."""
    header = b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n'
    if framing == 'length':
        header += b'Content-Length: %d\r\n\r\n' % (len(body)+missing)
        data = body
    else:
        header += b'Transfer-Encoding: chunked\r\n\r\n'
        data = b''.join(b'%x\r\n' % len(piece) + piece + b'\r\n'
                        for piece in (body[:11], body[11:-5], body[-5:]) if piece)
        data += b'0\r\n\r\n'
        if missing:
            data = data[:-missing]

    class Channel:
        def makefile(self, mode):
            return BytesIO(header + data)

    with HTTPResponse(Channel()) as response:
        response.begin()
        return gate.OfficialReviewProvider._stream_body(response, models._MAX_BYTES)


class Framing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for module, expected in [(models, SOURCE['desktop_model_trial.py']),
                                 (gate, SOURCE['official_review_gateway.py']), (wire, WIRE)]:
            if sha256(Path(module.__file__).read_bytes()).hexdigest() != expected:
                raise ValueError('pin drift')

    def test_exact_boundary_on_both_framings(self):
        self.assertEqual(models._MAX_BYTES, LIMIT)
        for mode in ('length', 'chunked'):
            for size in (LIMIT-1, LIMIT):
                payload = producer(size=size)
                self.assertEqual(bounded(payload, mode), payload)
                self.assertEqual(wire.terminal(payload, wire.CHAT), {})
            for size in (LIMIT+1, LIMIT+257):
                payload = producer(size=size)
                # A syntactically valid produced message is still refused at ingress.
                self.assertEqual(wire.terminal(payload, wire.CHAT), {})
                with self.assertRaises(wire.TerminalFailure) as error:
                    bounded(payload, mode)
                self.assertEqual(error.exception.stage, 'native_response_over_budget')

    def test_transport_cut_and_missing_terminator_are_distinct(self):
        for mode in ('length', 'chunked'):
            payload = producer()
            with self.assertRaises(IncompleteRead):
                bounded(payload, mode, 12)
            no_end = bounded(payload[:-len(DONE)], mode)
            with self.assertRaises(wire.TerminalFailure) as error:
                wire.terminal(no_end, wire.CHAT)
            self.assertEqual(error.exception.stage, 'native_stream_incomplete')

    def test_same_length_with_mixed_output(self):
        simple = bounded(producer(' ', True, 1024))
        mixed = bounded(producer('x', True, 1024))
        self.assertEqual(len(simple), len(mixed))
        self.assertIsInstance(wire.terminal(simple, wire.CHAT), wire.WitnessCall)
        with self.assertRaises(wire.TerminalFailure) as error:
            wire.terminal(mixed, wire.CHAT)
        self.assertEqual(error.exception.stage, 'native_stream_rejected')


class Correction(unittest.TestCase):
    """The pinned exchange operates on synthetic time and an in-memory producer only."""
    def setUp(self):
        self.clock = 100
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module in (gate, models):
            stack.enter_context(patch.object(module, 'monotonic', lambda: self.clock))
        self.p = gate.OfficialReviewProvider({}, None, wire.CHAT)
        self.p.begin_decision()
        self.assertEqual(self.p._remaining(), 180)
        self.clock += 120
        self.p._stage(False)
        self.assertEqual(self.p._remaining(), 360)
        self.clock += 100
        self.p._stage(True)
        self.assertEqual(self.p._remaining(), 1580)
        self.prompt = 'synthetic byte control'
        self.pages = ('test',)
        self.raw = dict(model=wire._RECHECK, stream=True, store=False, max_tokens=256,
                        messages=[dict(role='user', content=self.prompt)],
                        stream_options=dict(include_usage=True),
                        tools=wire.offered_tools(wire.CHAT, self.pages, (), name=wire.TOOL_NAMES[0]))
        self.exchange = gate._ReviewExchange(self.p, self.prompt, self.pages, None,
            self.p._remaining, None, answer_schema={'type': 'object'})
        self.sent = []
        self.steps = []
        stack.enter_context(patch.object(self.p, '_forward', self.forward))

    def forward(self, path, data, **kwargs):
        self.assertEqual(path, self.exchange.path)
        self.sent.append((json.loads(data), self.p._remaining()))
        step = self.steps.pop(0)
        self.clock += 1
        if isinstance(step, Exception):
            raise step
        return bounded(step)

    def run_exchange(self, *steps, correction=None):
        self.steps = list(steps)
        return self.exchange._native(self.raw, json.dumps(self.raw).encode(), correction)

    def test_single_correction_preserves_evidence_and_budget(self):
        self.clock = 1897
        retried = self.run_exchange(producer('unreadable'), producer())
        self.assertEqual(retried, producer())
        self.assertEqual(len(self.sent), 2)
        (first, left), (last, rest) = self.sent
        self.assertEqual((left, rest), (3, 2))
        self.assertEqual(first['messages'], last['messages'])
        self.assertIn('tools', first)
        self.assertNotIn('tools', last)
        self.assertIn('json_schema', last)
        self.assertEqual(len(self.exchange.requests), 1)
        self.assertIn('early_answer', self.exchange.requests[0])
        self.assertEqual(self.p.decision_deadline, 1900)

    def test_preempted_before_correction(self):
        with self.assertRaises(models.ProviderError):
            self.run_exchange(producer('unreadable'), producer(), correction=self.p.preempt)
        self.p.begin_decision()
        self.p._stage(True)
        with self.assertRaises(models.ProviderError):
            self.p._remaining()
        self.assertEqual(len(self.sent), 1)
        self.assertTrue(self.p.preempted)

    def test_exact_end_at_retry(self):
        self.clock = 1899
        with self.assertRaises(models.ProviderError):
            self.run_exchange(producer('unreadable'), producer())
        self.assertEqual(len(self.sent), 1)

    def test_exact_end_after_retry(self):
        self.clock = 1898
        with self.assertRaises(models.ProviderError):
            self.run_exchange(producer('unreadable'), producer())
        self.assertEqual(len(self.sent), 2)
        self.assertIsNone(self.exchange.answer)

    def test_over_limit_is_not_retried(self):
        self.refusal(producer(size=LIMIT+1), 'native_response_over_budget')

    def test_interrupted_is_not_retried(self):
        self.refusal(IncompleteRead(b'fragment'), 'native_http_incomplete')

    def test_timeout_is_not_retried(self):
        self.refusal(TimeoutError(), 'native_http_timeout')

    def test_preemption_mid_stream(self):
        def cut(*args, **kwargs):
            self.p.preempt()
            raise ConnectionAbortedError()

        with patch.object(self.p, '_forward', cut):
            with self.assertRaises(ValueError):
                self.run_exchange(producer())
        self.assertEqual(self.exchange.terminal_failure, 'native_http_interrupted')
        self.assertIsNone(self.exchange.answer)

    def refusal(self, data, stage):
        with self.assertRaises(ValueError):
            self.run_exchange(data, producer())
        self.assertEqual(self.exchange.terminal_failure, stage)
        self.assertIsNone(self.exchange.answer)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.exchange.tools_executed, 0)
        self.assertEqual(self.exchange.tools_forwarded, 0)
