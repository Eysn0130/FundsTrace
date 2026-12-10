"""G2 against the model runtime's stub (no model process): one synthetic
question answered by both first models through `single_choice`, gated and
adopted. Runs once the runtime module is on the branch."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

import pytest

from app.services.decisions import gates, queue as decision_queue
from app.services.decisions.queue import Decision, Evidence, Pending

model_runtime = pytest.importorskip("app.services.model_runtime")


def serve(answers, seen):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.server.server_port, self.path, body))
            choice, confidence = answers[self.server.server_port]
            data = json.dumps({"answers": {"choice": {"choice": choice, "confidence": confidence}},
                               "usage": {"input_tokens": 9, "output_tokens": 0}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.mark.parametrize("second, outcome", [(("C5", 0.8), "adopted"), (("C3", 0.99), "undecided")])
def test_both_first_models_answer_through_the_leased_provider(make_case, second, outcome):
    seen, answers = [], {}
    servers = [serve(answers, seen) for _ in range(3)]
    ports = [server.server_port for server in servers]
    answers.update({ports[0]: ("C5", 0.9), ports[1]: second, ports[2]: ("C5", 1.0)})
    runtime = model_runtime.StubRuntime(dict(zip(model_runtime.ROLES, (("127.0.0.1", port) for port in ports))))
    queue = decision_queue.DecisionQueue(lambda: runtime)
    case, adopted = make_case(), []

    def answer(provider, evidence):
        first = {tag: provider.single_choice(tag, "表头：C3 本方户名，C5 本方账号", "哪一列是本方账号？",
                                             {"C3": "第3列", "C5": "第5列", "DEFER": "原件不足"})
                 for tag in ("d1-2b", "d3-nano")}
        return Decision(gates.first_agreement(first, threshold=0.75, abstain={"DEFER"}), first, {"columns": 2},
                        "e" * 64, payload=first["d1-2b"].choice)

    item = Pending(case, "import", "m1:h1:self_account", lambda: Evidence({"source_revision": "s", "analysis_revision": "a", "preview_revision": "pv", "policy": "p", "packet_version": "1", "question_version": "1", "threshold": "0.75"}, "d" * 64),
                   answer, lambda decision, evidence: adopted.append(decision.payload))
    try:
        assert queue.submit(item) and queue.wait_idle(10)
    finally:
        queue.close()
        runtime.close()
        for server in servers:
            server.shutdown()
    # The review model is not asked for a first answer.
    assert [port for port, path, _ in seen] == ports[:2] and {path for _, path, _ in seen} == {"/v1/systemone"}
    assert adopted == (["C5"] if outcome == "adopted" else [])
    from app import db
    assert db.q_raw("select outcome from model_attempts where case_id=?", [case])[0]["outcome"] == outcome
