"""Linux protocol fixture for the pinned CLI. Only loopback scripted replies.

No official platform receipt, model binary, login, or autonomous task.
"""
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import monotonic
from types import SimpleNamespace

from app.services import official_review_runtime as runtime, official_review_wire as protocol
from app.services.official_review_gateway import OfficialReviewProvider
from app.services.decisions import card_queue, claims, evidence, procedures
from . import cards, windows, wire, tracing

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parents[1]


class FixtureHost:
    install = SimpleNamespace(revision="linux-protocol-fixture")

    def available(self):
        return None

    def run(self, material, *, protocol, gate_port, client_key, page_choices, before_request, deadline):
        cli = ROOT / ".local/dsh" / runtime.CLI
        with tempfile.TemporaryDirectory(dir=ROOT / ".local") as directory:
            path = Path(directory)
            home = path / "home"
            profile = home / "profiles" / runtime.PROFILE
            profile.mkdir(parents=True)
            for name, digest in runtime.PROFILE_FILES.items():
                data = (PROJECT / "desktop/review-runtime/profile" / name).read_bytes()
                if sha256(data).hexdigest() != digest:
                    raise ValueError("profile changed")
                (profile / name).write_bytes(data)
            if before_request:
                before_request()
            seconds = min(90, deadline-monotonic())
            env = dict(HOME=directory, TMPDIR=directory, PATH="/usr/bin:/bin", DSH_HOME=str(home),
                       DSH_TELEMETRY_DISABLED="1", FUNDS_TRACE_REVIEW_GATE=str(gate_port),
                       FUNDS_TRACE_REVIEW_KEY=client_key, FUNDS_TRACE_REVIEW_MS=str(int(seconds*1000)))
            done = subprocess.run([shutil.which("node"), str(cli), "--profile", runtime.PROFILE],
                                  input=material.encode(), cwd=path, capture_output=True, timeout=seconds, env=env)
            if done.returncode:
                raise RuntimeError(("CLI failure", done.returncode,
                                    done.stderr.decode(errors="replace").replace(client_key, "[ephemeral]")[-750:]))
            return done


def window_check(window, code):
    """Only this complete mixed window can refute the proposed full amounts."""
    result = tracing.trace(window)
    if result["status"] != "range":
        return claims.Verified("insufficient")
    if code == "RANGE":
        return claims.Verified("supported")
    if code in {"R1", "R2", "ALL"}:
        return claims.Verified("refuted")
    return claims.Verified("insufficient")


def exercise(answer="RANGE", *, lookup=True, cells=True, _invalid_control=False):
    sys.path.insert(0, str(PROJECT / "tests"))
    import test_official_review_mcp as gate
    from test_official_review_tools import calls

    window = windows.sample()["t02"]
    packet, inquiry = cards.destination(window)
    # Scripted answers deliberately differ. This is not an accuracy measurement.
    verdict = {"answer": answer, "confidence": .93,
               "basis": ["R0"] if answer == "DEFER" else ["R0", "R1", "R2"], "excluded": []}
    replies = [gate.says({"choice": "RANGE"})]
    if lookup:
        replies.append(calls("read_window", "ALL"))
    replies.append(calls(protocol.SUBMIT, verdict, "call_2"))
    inquiry = inquiry._replace(witnesses=("read_window",))
    binding = {"case_id": 17, "revision": "synthetic-v1"}
    schema = {"type": "object", "required": ["target"], "additionalProperties": False,
              "properties": {"target": {"type": "string", "enum": ["ALL"]}}}

    originals = cards.trace_records(window)
    raw = json.dumps([[r.line, [[n, h, v] for n, h, v, _ in r.cells]] for r in originals],
                     ensure_ascii=False, separators=(",", ":"))
    digest = sha256(raw.encode()).hexdigest()
    binding["source_sha256"] = digest

    def read(grant, target):
        if (grant.get("case_id"), grant.get("revision"), target) != (17, "synthetic-v1", {"target": "ALL"}):
            raise evidence.Unavailable("stale")
        places = tuple(inquiry.dossier.refs[f"R{i}"] for i in range(3))
        if sha256(raw.encode()).hexdigest() != grant["source_sha256"]:
            raise evidence.Unavailable("stale")
        if cells:
            places = tuple((*r.record.source, n) for r in originals for n, _, value, _ in r.cells if value)
        return evidence.OriginalCells(raw, {"rows": 3}, places, False)

    def verify(code):
        # The negative control deliberately replays the first faulty fixture
        # through the real CLI. It must fail inside claims.checked.
        if _invalid_control:
            return "unsupported"
        return window_check(window, code)

    tool = evidence.Tool(1500, read, "Read all original records of this synthetic window.", schema)
    votes = [("R1", .9131), ("R2", .8321)]
    with wire.scripted(votes) as (native, captured), gate._model(replies) as (port, seen):
        provider = OfficialReviewProvider({**native.endpoints, gate.MODEL: ("127.0.0.1", port)},
                                          FixtureHost(), protocol.CHAT)
        provider.begin_decision()
        result = card_queue._answer(provider, packet.text, packet.question, packet.options, inquiry.dossier.digest,
                                    {"read_window": tool}, {"read_window": schema}, binding, lambda: True,
                                    verify, inquiry=inquiry)
        print("stage", provider.last_review_stage, "requests", len(seen), file=sys.stderr)
        if result.payload is not None or result.review_gate.passed:
            raise AssertionError("probe received an adoption grant")
        if len(seen) != len(replies):
            raise ValueError((provider.last_review_stage, result.gate, result.review_gate))
        blind, disclosed = [json.dumps(turn, ensure_ascii=False) for turn in seen[:2]]
        from app.services import desktop_model_trial as trial
        expected = trial._first_packet(packet.text, packet.question, packet.options)
        if set(captured) != {"d1-2b", "d3-nano"} or any(
                records != [("/v1/systemone", expected)] for records in captured.values()):
            raise AssertionError("first native delivery changed")
        receipt = provider.official_review_receipt
        def strings(item):
            if isinstance(item, str):
                yield item
            elif isinstance(item, (list, dict)):
                for part in item.values() if isinstance(item, dict) else item:
                    yield from strings(part)
        return {"version": runtime.VERSION, "scripted": True, "stage": provider.last_review_stage,
                "native_request_sha256": sha256(expected).hexdigest(),
                "adopted": result.payload is not None, "first_gate": result.gate._asdict(),
                "blind": result.review, "review_gate": result.review_gate._asdict(),
                "blind_isolated": all(str(c) not in blind for _, c in votes),
                "both_disclosed": all(str(c) in disclosed for _, c in votes),
                "procedure_delivered": any(procedures.block(inquiry.spec.procedure).strip() in text
                                           for text in strings(seen[1]["messages"])),
                "proposal": result.investigation.choice if result.investigation else None,
                "cited": result.counts.get("review_cited"),
                "original_reaches_followup": lookup and raw in tuple(strings(seen[2]["messages"])),
                "request_bytes": [len(b) for b in seen.raw],
                "request_sha256": [sha256(b).hexdigest() for b in seen.raw],
                "blind_constraint": {k: seen[0][k] for k in ("json_schema", "response_format", "grammar")
                                     if k in seen[0]},
                "submit_schema": next(t["function"]["parameters"] for t in seen[1]["tools"]
                                      if t["function"]["name"].endswith("submit_verdict")),
                "tools": [entry["function"]["name"] for entry in seen[1]["tools"]],
                "calls": [item["tool"] for item in receipt["tool_calls"]],
                "mcp": receipt["mcp_methods"], "terminal": receipt["terminal_tool"]}


def status_regression():
    import traceback
    try:
        exercise(_invalid_control=True)
    except ValueError as exc:
        frames = traceback.extract_tb(exc.__traceback__)
        if (str(exc) != "unregistered verification status"
                or [(Path(frame.filename).name, frame.name) for frame in frames[-3:]] != [
                    ("card_queue.py", "_answer"), ("card_queue.py", "supported"), ("claims.py", "checked")]):
            raise
        return {"fixture": "unsupported", "error": str(exc),
                "validator": "claims.checked", "registered": list(claims.STATUSES)}
    raise AssertionError("unregistered callback unexpectedly succeeded")


def suite():
    runs = {}
    for name, answer, lookup, reason in [
            ("refute_both", "RANGE", True, "review_vote_unmeasured"),
            ("locator_only", "RANGE", True, "review_evidence_missing"),
            ("no_read", "RANGE", False, "review_evidence_missing"),
            ("wrong", "ALL", True, "proof_failed"),
            ("abstain", "DEFER", True, "review_abstained")]:
        item = exercise(answer, lookup=lookup, cells=name != "locator_only")
        if not (item["stage"] == "terminal_matched" and item["terminal"] and item["blind_isolated"]
                and item["procedure_delivered"] and item["both_disclosed"] and item["blind"] == "RANGE"
                and item["review_gate"]["reason"] == reason and item["original_reaches_followup"] == lookup
                and item["cited"] == int(lookup and name != "locator_only")):
            raise ValueError((name, item))
        runs[name] = item
    return runs


if __name__ == "__main__":
    if sys.argv[1:] == ["status-regression"]:
        print(json.dumps(status_regression(), indent=2))
    elif not sys.argv[1:]:
        print(json.dumps(suite(), indent=2))
    else:
        raise SystemExit("expected no arguments or status-regression")
