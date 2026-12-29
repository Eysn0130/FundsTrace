"""Bind real local model turns to the approved official gateway records.

A successful submit_verdict tool can be followed by a gate-to-CLI close.
Only actual POSTs to the model and the tool results they carry count here.
No private reasoning, tool argument strings or result contents leave this function.
"""
from hashlib import sha256

from .engine import require


def digest(text):
    return sha256(text.encode("utf-8")).hexdigest()


def deliveries(turns, offered):
    """Ordered hashes of the *first* POST carrying each tool result, including refusals."""
    from app.services import official_review_wire as wire
    prefix = "mcp__" + wire.MCP_SERVER + "__"
    prior = []
    for index, turn in enumerate(turns[1:], 2):
        messages = turn["messages"]
        require(messages[:1] == turns[1]["messages"][:1] and len(messages)%2 == 1,
                "different investigation initial message")
        tools = turn.get("tools", [])
        require(not tools or tools == turns[1].get("tools", []), "changed investigation tools")
        records = []
        for i in range(1,len(messages),2):
            question, reply = messages[i:i+2]
            action, = question["tool_calls"]
            function = action["function"]
            name = function["name"]
            require(question["role"] == "assistant" and reply["role"] == "tool"
                    and action["id"] == reply["tool_call_id"] and name.startswith(prefix)
                    and name[len(prefix):] in offered and type(reply["content"]) is str, "unbound tool delivery")
            records.append(dict(name=name[len(prefix):], call_id_sha256=digest(action["id"]),
                                arguments_sha256=digest(function["arguments"]),
                                result_sha256=digest(reply["content"]),
                                turn=prior[len(records)]["turn"] if len(records)<len(prior) else index))
        require(records[:len(prior)] == prior and len(prior) <= len(records) <= len(prior)+1,
                "different result history")
        prior = records
    return prior


def verify(receipt, wire_hashes, checked):
    from app.services import official_review_wire as wire
    records = receipt["native_turns"]
    require(records and records[-1]["response_sha256"] == receipt["native_response_sha256"], "missing terminal")
    closing = receipt.get("terminal_tool",False)
    require(type(closing) is bool and [i for i,r in enumerate(records) if r.get("synthetic")] ==
            ([len(records)-1] if closing else []), "unmatched official close")
    native = records[:-1] if closing else records
    require(native and native[0]["forwarded_sha256"] == receipt["forwarded_wire_sha256"], "missing model turn")
    actual = []
    for record in native:
        # The official gateway can replace the first early text answer by a
        # schema-constrained retry, marking both sends in one native record.
        if "early_answer" in record:
            actual.append(record["early_answer"]["forwarded_sha256"])
        actual.append(record["forwarded_sha256"])
    sent = wire_hashes[1:] if checked["disclosed_after_blind"] else wire_hashes
    require(actual == sent, "unmatched forwarded model turn")
    calls = receipt.get("tool_calls", [])
    if closing:
        require(checked["disclosed_after_blind"] and len(calls) >= 1
                and calls[-1]["tool"] == wire.SUBMIT and calls[-1]["summary"].get("accepted") is True
                and calls[-1]["target"]["accepted_sha256"] == receipt["verdict_sha256"]
                and "forwarded_sha256" not in records[-1], "missing accepted final submission")
    delivered = calls[:-1] if closing else calls
    require(len(checked["deliveries"]) == len(delivered), "missing product result")
    for occurrence, event in zip(checked["deliveries"],delivered,strict=True):
        require((occurrence["name"],occurrence["call_id_sha256"],occurrence["result_sha256"]) ==
                (event["tool"],event["call_id_sha256"],event["result_sha256"]),
                "different tool, call or result")
    reads = [call for call in calls if call["tool"] != wire.SUBMIT and not call["summary"].get("refused")]
    require(len(reads) == receipt.get("tools_executed",0) == receipt.get("tools_forwarded",0),
            "unreconciled evidence calls")
    return dict(gateway_close=closing, final_model_response_sha256=native[-1]["response_sha256"],
                model_request_sha256=actual, verdict_sha256=receipt.get("verdict_sha256"))


def budgets(measurement):
    from app.services import official_review_wire as wire
    review = measurement.get("review",{})
    require(not review.get("turns") or "deliveries" in review, "missing HTTP audit")
    for number,host in enumerate(review.get("host",[])):
        budget = host.get("sdk_and_http_ms")
        limit = wire.DECISION_SECONDS if number else wire.REVIEW_SECONDS
        require(type(budget) is int and 0 < budget <= limit * 1000, "missing native deadline binding")


def replay(review, chats, hash_ok):
    """Recheck the public hashes of tool deliveries and terminal ownership."""
    history = review["deliveries"]
    require(type(history) is list and len(history) <= max(0,len(chats)-2), "extra results")
    previous = 2
    for record in history:
        require(set(record) == {"name","call_id_sha256","arguments_sha256","result_sha256","turn"}
                and previous < record["turn"] <= len(chats) and record["name"] in review["offered"]
                and all(hash_ok(record[k+"_sha256"]) for k in ("arguments","call_id","result")),
                "invalid tool delivery")
        previous = record["turn"]
    if not review["terminal_match"]:
        require("terminal" not in review, "unmatched gateway reply")
        return
    bound = review["terminal"]
    sent = chats[1:] if review["disclosed_after_blind"] else chats
    require(bound["model_request_sha256"] == sent and hash_ok(bound["final_model_response_sha256"]),
            "different model request")
    calls = review["calls"]
    if bound["gateway_close"]:
        require(calls and calls[-1]["name"]=="submit_verdict" and not calls[-1]["refused"]
                and hash_ok(bound["verdict_sha256"]), "unverified close")
        calls = calls[:-1]
    else:
        require(bound["final_model_response_sha256"] == review["native_response_sha256"], "wrong terminal writer")
    require(len(calls)==len(history) and all(
        (r["name"],r["result_sha256"]) == (c["name"],c["result_sha256"])
        for r,c in zip(history,calls,strict=True)), "unbound receipt")
    require(sum(c["name"]!="submit_verdict" and not c["refused"] for c in calls)
            == review["forwarded_tool_reads"], "unexpected read count")
