"""Production review interfaces on registered synthetic originals, with scripted loopback replies."""
from hashlib import sha256
import json
import sys
from types import SimpleNamespace

from . import examples, synthetic
from .lifecycle import check


def status(ok, message):
    if not ok:
        raise AssertionError(message)


def strings(item):
    if isinstance(item, str):
        yield item
    elif isinstance(item, (list, dict)):
        for part in item.values() if isinstance(item, dict) else item:
            yield from strings(part)


def review(packet, votes, blind, steps, verdict, procedure, answer):
    import test_official_review_mcp as gate
    from test_official_review_tools import calls
    from app.services import desktop_model_trial as trial, official_review_wire as protocol
    from app.services.official_review_gateway import OfficialReviewProvider
    from app.services.decisions import procedures
    from . import harness, wire

    replies = [gate.says({"choice": blind})]
    structured = "basis" in verdict
    replies.extend(calls(name, argument, f"call_{index}")
                   for index, (name, argument) in enumerate(steps, 1))
    # Column questions use a JSON answer. Only dossier investigations
    # have a VerdictSpec and lend the terminal submission tool.
    replies.append(calls(protocol.SUBMIT, verdict, f"call_{len(steps)+1}")
                   if structured else gate.says(verdict))
    singles = wire.single_controls(packet, votes)
    with wire.scripted(votes) as (native, captured), gate._model(replies) as (port, seen):
        provider = OfficialReviewProvider({**native.endpoints, gate.MODEL: ("127.0.0.1", port)},
                                          harness.FixtureHost(), protocol.CHAT)
        provider.begin_decision()
        try:
            result = answer(provider)
        except RuntimeError:
            print("gateway", provider.last_review_stage, provider.last_tool_failure,
                  provider.last_review_tool_progress, len(seen), file=sys.stderr)
            raise
        if (isinstance(result, str) or not result.review_gate or len(seen) != len(replies)
                or provider.last_review_stage != "terminal_matched"):
            raise RuntimeError((provider.last_review_stage, len(seen),
                                result if isinstance(result, str) else result.review_gate))
        expected = trial._first_packet(packet.text, packet.question, packet.options)
        status(set(captured) == {"d1-2b", "d3-nano"} and all(
            records == [("/v1/systemone", expected)] for records in captured.values()), "native request")
        status(not result.gate.passed and not result.review_gate.passed and result.payload is None,
               "unexpected admission")
        hidden, shown = [json.dumps(turn, ensure_ascii=False) for turn in seen[:2]]
        shown_messages = tuple(strings(seen[1]["messages"]))
        for model, (choice, confidence) in zip(captured, votes, strict=True):
            raw = json.dumps({"model": model, "answers": {"choice": {"choice": choice, "confidence": confidence}},
                              "usage": {"output_tokens": 0}})
            status(model not in hidden and str(confidence) not in hidden, "native answer leaked")
            status(model in shown and any(raw in text for text in shown_messages), "native response missing")
        procedure_text = procedures.block(procedure).strip()
        status(any(procedure_text in text for text in strings(seen[1]["messages"])), "procedure missing")
        status(procedure_text not in "\n".join(strings(seen[0]["messages"])), "procedure before blind")
        receipt = provider.official_review_receipt
        served = [c["tool"] for c in receipt["tool_calls"]]
        status(bool(receipt.get("terminal_tool")) == structured and
               served == [n for n, _ in steps] + ([protocol.SUBMIT] if structured else []), "receipt sequence")
        schema = seen[0]["json_schema"]
        status(schema["properties"]["choice"]["enum"] == list(packet.options)
               and schema["required"] == ["choice"] and schema["additionalProperties"] is False, "blind schema")
        tools = {t["function"]["name"].split("__")[-1]: t["function"]["parameters"]
                 for t in seen[1]["tools"]}
        public = dict(scripted=True, stage=provider.last_review_stage, single_controls=singles,
                      native_sha256=sha256(expected).hexdigest(), native_bytes=len(expected), blind=blind,
                      blind_schema=schema, procedure=procedure, isolated=True, both_disclosed=True,
                      first_gate=result.gate._asdict(), review_gate=result.review_gate._asdict(),
                      proposal=verdict["answer"], adopted=result.payload is not None,
                      tool_names=sorted(tools), calls=served, review_turns=len(seen),
                      hand_in="submit_verdict" if structured else "answer",
                      refused=sum(bool(c["summary"].get("refused")) for c in receipt["tool_calls"]),
                      delivered=[c.get("result_sha256") for c in receipt["tool_calls"]
                                 if c["tool"] != protocol.SUBMIT and not c["summary"].get("refused")],
                      request_sha256=[sha256(b).hexdigest() for b in seen.raw])
        return public, seen, tools, result


def import_case(client, key, *, invalid=False):
    from app import analysis_snapshot, db
    from app.services.decisions import import_queue as queue
    from . import mapping, wire
    case = check(client.post("/api/cases", json={"name": f"synthetic-scope-{key}-{int(invalid)}"}))["id"]
    source = examples.statements()[key]
    blob = synthetic.statement_bytes(source)
    base = f"/api/v1/cases/{case}/imports"
    view = check(client.post(base+"/preview", files={"file": ("deposit.csv", blob)}))
    uid = view["import_id"]
    revision = view["ready_evidence"]["revision"]
    layout = queue._layout(case, uid, view)
    tasks, _ = queue.plan(case, uid, view, layout=layout)
    (position, (member, header, code), columns, scope, headings), = tasks
    status(code == "C3" and scope["region_last_row"] == 7, "changed layout")
    entry = layout[4][(member, header)]
    policy = view["table_summary"]["profile"]
    with db.transaction():
        analysis = analysis_snapshot.revision(int(case))
    # No weights, no calibration unit and no host daemon. Only the two
    # runtime health methods read by the Pending item are provided.
    runtime = SimpleNamespace(status=lambda: {"review": {"state": "ready"}}, facts=lambda: {})
    service = SimpleNamespace(_runtime=lambda: runtime, _cancelled_now=lambda _: False)
    item = queue._item(case, uid, revision, policy, analysis, position, 3, columns, scope, headings, service, entry)
    ticket = item.evidence()
    status(not isinstance(ticket, str) and ticket.binding["review"] != "none", "no review ticket")
    packet = mapping.material(source)
    steps = [("column_cell", {"row": 7, "column": 3})]
    if invalid:
        steps.insert(0, ("column_cell", {"row": 7, "column": 5}))
    report, seen, tools, result = review(packet, [("NEW", .9131), ("NONE", .8321)], "direction",
                                         steps, {"answer": "direction"}, queue.COLUMN_PROCEDURE,
                                         lambda provider: item.answer(provider, ticket))
    status(report["refused"] == int(invalid), "unexpected refusal count")
    fields = tools["column_cell"]["properties"]
    status(fields["column"]["enum"] == [3] and fields["row"]["minimum"] == 5
           and fields["row"]["maximum"] == 7, "invalid read grant")
    text = "\n".join(strings(seen[-1]["messages"]))
    status(result.counts.get("review_column_delivered") == 3 and
           f'R7C3="{source.rows[-1][2]}"' in text and "R7C5" not in text and "000072" not in text,
           "missing or foreign cell")
    status("R7C3=" not in "\n".join(strings(seen[0]["messages"])), "sample leaked tail")
    with wire.scripted([("direction", .98), ("direction", .97)]) as (provider, _):
        agreed = item.answer(provider, ticket)
    if isinstance(agreed, str):
        agreement = agreed
    else:
        status(not (agreed.payload or {}).get("assessed_proof"), "unexpected proof path")
        agreement = "proposed_only" if agreed.payload else "no_proposal"
    report.update(grant=fields, delivered_cell="R7C3", invalid_attempt=invalid, agreement=agreement,
                  source_sha256=sha256(blob).hexdigest())
    return report


def main():
    out = {}
    with synthetic.fresh_client() as client:
        for key in ("i02", "i03", "identity_denial"):
            out[key] = import_case(client, "i02" if key == "identity_denial" else key,
                                   invalid=key == "identity_denial")
            print(key, out[key]["review_gate"], out[key]["agreement"], file=sys.stderr, flush=True)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
