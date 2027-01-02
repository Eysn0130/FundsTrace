"""First-judge receipt and lease checks using byte responses and no sockets."""
from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.services import desktop_model_trial as trial


ARGS = ("SYN", "选哪项？", {"A": "甲", "B": "乙"})
PACKET = ('{"state":"SYN","questions":{"choice":{"type":"choice","instructions":"选哪项？",'
          '"criteria":{"A":"甲","B":"乙"}}}}').encode()
REPLY = (b'{"usage":{"input_tokens":42,"output_tokens":0},'
         b'"answers":{"choice":{"choice":"A","confidence":0.99}}}')


class ReceiptAuthority(TestCase):
    def setUp(self):
        self.sent = []
        self.store = {}
        sent = self.sent

        class Connection:
            def __init__(self, host, port, timeout):
                self.sock = object()

            def connect(self):
                pass

            def request(self, method, route, body, headers):
                sent.append(body)

            def getresponse(self):
                response = BytesIO(REPLY)
                response.status, response.length = 200, len(REPLY)
                response.getheader = lambda name: None
                return response

            def close(self):
                pass

        self.enterContext(patch.object(trial, "HTTPConnection", Connection))
        self.enterContext(patch.object(trial, "Timer"))

    def provider(self, plain=False):
        p = trial._LoopbackProvider({tag: ("127.0.0.1", 1) for tag in trial._FIRST})
        if not plain:
            p.first_transport = {}
        return p

    def blind(self, p, active):
        vote = SimpleNamespace(first=trial.first_answers(p, *ARGS, active))
        trial.first_review(p, vote, PACKET, active).blind = vote
        return vote

    def test_public_tokens_cannot_override_wire_usage(self):
        for count in (1, 2):
            store = {}
            with self.subTest(count=count), trial.keeping_first_answers(store, "r1"):
                p = self.provider()
                seen = []

                def active():
                    if len(p.first_transport) == count and not seen:
                        rec = p.first_transport["d1-2b"]
                        seen.append(rec["input_tokens"])
                        rec["input_tokens"] = 79
                    return True

                with self.assertRaises(trial.ProviderError):
                    trial.first_answers(p, *ARGS, active)
                self.assertEqual(seen, [42])
                self.assertFalse(p.first_transport or store or p._flights)
                self.assertIsNone(p._first_review)

    def test_preempted_blind_grant_and_new_lease(self):
        def active():
            return True

        with trial.keeping_first_answers(self.store, "r1"):
            p = self.provider()
            old = self.blind(p, active)
            p.preempt()
            with self.assertRaises(trial.ProviderError):
                trial.first_review(p, old, PACKET, active, after_blind=True)
            self.assertIsNone(p._first_review)
        with trial.keeping_first_answers(self.store, "r1"):
            p = self.provider()
            vote = self.blind(p, active)
            self.assertEqual(self.sent, [PACKET, PACKET])
            proof = dict(request_bytes=len(PACKET), request_sha256=sha256(PACKET).hexdigest(),
                         input_tokens=42, output_tokens=0)
            self.assertEqual(p.first_transport, dict.fromkeys(trial._FIRST, proof))
            with self.assertRaises(trial.ProviderError):
                trial.first_review(p, old, PACKET, active, after_blind=True)
            self.assertIs(trial.first_review(p, vote, PACKET, active, after_blind=True).blind, vote)
            with self.assertRaises(trial.ProviderError):
                trial.first_review(p, vote, PACKET, active, after_blind=True)

    def test_consumption_rechecks_after_unlocked_callback(self):
        for action in ("revoke", "preempt", "change", "expire", "replace"):
            with self.subTest(action=action), patch.object(trial, "monotonic", return_value=10) as clock:
                p = self.provider()
                armed = False

                def active():
                    self.assertFalse(p._flight_lock.locked())
                    if armed:
                        if action == "preempt":
                            p.preempt()
                        elif action == "change":
                            p.first_transport["d3-nano"]["input_tokens"] = 79
                        elif action == "replace":
                            vote.first = dict(vote.first)
                        elif action == "expire":
                            clock.return_value = p.deadline
                            p.deadline += 1
                        return action != "revoke"
                    return True

                vote = self.blind(p, active)
                armed = True
                with self.assertRaises(trial.ProviderError):
                    trial.first_review(p, vote, PACKET, active, after_blind=True)
                self.assertIsNone(p._first_review)

    def test_plain_loopback_cannot_escape_preemption(self):
        p = self.provider(plain=True)

        def active():
            if len(self.sent) == 2:
                p.preempt()
            return True

        with trial.keeping_first_answers(self.store, "r1"), self.assertRaises(trial.ProviderError):
            trial.first_answers(p, *ARGS, active)
        self.assertTrue(p.preempted)
        self.assertEqual(self.sent, [PACKET, PACKET])
        self.assertFalse(self.store or p._flights)
        self.assertIsNone(p._first_review)

    def test_plain_cache_hit_needs_a_live_lease(self):
        with trial.keeping_first_answers(self.store, "r1"):
            p = self.provider(plain=True)
            answers = trial.first_answers(p, *ARGS, None)
            self.assertEqual(answers, dict.fromkeys(trial._FIRST, trial.Choice("A", .99)))
            p.preempt()
            with self.assertRaises(trial.ProviderError):
                trial.first_answers(p, *ARGS, None)
            self.assertEqual(self.sent, [PACKET, PACKET])
            self.assertEqual(len(self.store), 1)

    def test_saved_receipt_must_still_match_raw_reply(self):
        with trial.keeping_first_answers(self.store, "r1"):
            trial.first_answers(self.provider(), *ARGS, None)
            pair, = self.store.values()
            pair.receipts["d1-2b"]["input_tokens"] = 79
            p = self.provider()
            with self.assertRaises(trial.ProviderError):
                trial.first_answers(p, *ARGS, None)
            self.assertEqual(self.sent, [PACKET, PACKET])
            self.assertFalse(p.first_transport)
            self.assertIsNone(p._first_review)
