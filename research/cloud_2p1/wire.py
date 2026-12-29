"""In-process HTTP protocol probes. No model, no stored endpoints."""
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from threading import Thread
from types import SimpleNamespace

from app.services import desktop_model_trial as trial
from app.services.decisions import card_queue, gates, import_columns, review


@contextmanager
def endpoint(reply, captured):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            captured.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield server.server_address
        finally:
            server.shutdown()
            thread.join()


@contextmanager
def scripted(choices):
    with ExitStack() as stack:
        captured = {tag: [] for tag in gates.FIRST}
        addresses = {}
        for tag, (code, confidence) in zip(gates.FIRST, choices, strict=True):
            answer = {"model": tag, "answers": {"choice": {"choice": code, "confidence": confidence}},
                      "usage": {"output_tokens": 0}}
            addresses[tag] = stack.enter_context(endpoint(json.dumps(answer).encode(), captured[tag]))
        provider = trial._LoopbackProvider(addresses)
        provider.first_transport = {}
        yield provider, captured


def probe(packet, choices, blind=None):
    with scripted(choices) as (provider, captured):
        column = isinstance(packet, import_columns.ColumnMaterial)
        decision = import_columns.answer(provider, packet) if column else card_answer(provider, packet)
        expected = trial._first_packet(packet.text, packet.question, packet.options)
        for tag, records in captured.items():
            if records != [("/v1/systemone", expected)]:
                raise ValueError(f"unexpected wire request for {tag}")
        out = {"probe_only": True, "wire": expected.decode(), "sha256": sha256(expected).hexdigest(),
               "transport": provider.first_transport, "gate": decision.gate._asdict(),
               "script": dict(zip(gates.FIRST, choices))}
        if blind is not None:
            def answer(prompt, *args, answer_schema, **kwargs):
                out["blind"] = {"prompt": prompt, "schema": answer_schema}
                return {"choice": blind}
            provider.host = SimpleNamespace(available=lambda: None)
            provider.review_counterparty = answer
            decision = review.with_review(provider, decision, packet.text, packet.question, packet.options,
                                          threshold=(import_columns.THRESHOLD if column else card_queue._THRESHOLD),
                                          abstain=(import_columns.ABSTAIN if column else card_queue._ABSTAIN,))
            if "blind" in out:
                out["review_gate"] = decision.review_gate._asdict()
                out["blind_choice"] = decision.review
                if decision.review:
                    exchange = trial.first_review(provider, decision, expected, None, after_blind=True)
                    out["revealed_after_blind"] = dict(exchange.pair.responses)
        return out


def card_answer(provider, packet):
    from app.services.decisions.queue import Decision
    first = trial.first_answers(provider, packet.text, packet.question, packet.options, None)
    gate = gates.first_agreement(first, threshold=card_queue._THRESHOLD, abstain=(card_queue._ABSTAIN,))
    return Decision(gate, first, {}, sha256(packet.text.encode()).hexdigest())


def single_controls(packet, votes):
    """Run each fixed first reply alone. The other socket must receive zero requests."""
    expected = trial._first_packet(packet.text, packet.question, packet.options)
    singles = {}
    for tag, (choice, confidence) in zip(gates.FIRST, votes, strict=True):
        with scripted(votes) as (provider, transport):
            answer = provider.single_choice(tag, packet.text, packet.question, packet.options)
            if ((answer.choice, answer.confidence) != (choice, confidence) or
                    transport[tag] != [("/v1/systemone", expected)] or
                    any(items for key, items in transport.items() if key != tag)):
                raise ValueError("single native control mismatch")
            singles[tag] = {"requests": 1, "other_requests": 0,
                            "request_sha256": sha256(expected).hexdigest(),
                            "request_bytes": len(expected)}
    return singles
