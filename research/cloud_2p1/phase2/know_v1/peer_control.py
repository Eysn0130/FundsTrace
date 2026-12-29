"""Read-only acceptance checks on peer-reported *public synthetic development* receipts.

These are validations of a published trace, never local evidence of observing that worker.
"""
from hashlib import sha1
import json
import sys
from pathlib import Path

from .. import fresh, transport
from ..engine import require
from .timing import PIN, REVISION

HERE = Path(__file__).resolve().parent
PEER = "9e654f75a18b265c6dcdea3eb208ca6a8081d1bf"
BLOB = "5ac191669f98bb3d37b1dc8f7179da1c57aae959"
RAW = "83ef9f0147fb5644deda8755a40db94c06341d7766e293092a3e498baee1fdf9"
WORKERS = ("d1-2b","d3-nano","qwen35-9b")


def digest_ok(data, blob, sha):
    require(sha1(b"blob "+str(len(data)).encode()+b"\x00"+data).hexdigest() == blob and
            fresh.digest(data) == sha, "wrong Git object")


def observed(data, key, old, *, exact_first):
    case = data["cases"][key]
    require(case["source"] == old["sources"] and case["request_sha256"] == old["request_sha256"]
            and case["request_bytes"] == old["request_bytes"] and case["presentation"] == old["presentation"]
            and case["adoptions"] == 0 and case["score"] is None, "different question or unauthorized write")
    workers = {(w["pid"],w["born_ticks"],w["port"],w["parent"]):w for w in data["workers"]}
    require(len(workers) == len(data["workers"]), "ambiguous worker")
    sent_by = {}
    for arm, count in (("single",1),("two",2)):
        first = case[arm]["native"]
        require(set(first) == set(WORKERS[:count]), "missing judge")
        posts = case[arm]["posts"]
        require([m["role"] for m in posts if m["path"] == "/v1/systemone"] == list(WORKERS[:count]),
                "wrong order")
        require([m["seq"] for m in posts] == sorted({m["seq"] for m in posts}), "send order")
        for m in posts:
            ref = (m["pid"],m["born_ticks"],m["port"],m["parent"])
            w = workers[ref]
            require(w["role"] == m["role"] and w["settings"]["--gpu-layers"] == "0"
                    and w["build"] == "b12548-f8caa5ea3", "wrong worker")
            sent_by.setdefault(w["role"],set()).add(ref)
            require(0 < m["overall_left_s"] <= 1800 and abs(m["sent_s"]+m["overall_left_s"]-1800) < 0.1,
                    "deadline changed")
            if m["path"] != "/v1/systemone":
                require(m["path"] in ("/tokenize","/v1/chat/completions")
                        and w["role"] == WORKERS[2] and arm == "two", "extra request")
                continue
            role = w["role"]
            prior = old[arm]["first"][role]
            item = first[role]
            require(m["sha256"] == old["request_sha256"] and m["bytes"] == old["request_bytes"]
                    and 0 < m["stage_left_s"] <= 180 and m["headers"]["status"] == 200
                    and m["response"]["sha256"] == item["sha256"] and not m["response"]["error"]
                    and m["response"]["usage"] == {"input_tokens":item["input_tokens"],"output_tokens":0}
                    and item["output_tokens"] == 0, "different first transport")
            if exact_first:
                require(prior["response_sha256"] == item["sha256"] and prior["input_tokens"] == item["input_tokens"],
                        "first answers changed")
    require(set(sent_by) == set(WORKERS) and sum(map(len,sent_by.values())) == len(set.union(*sent_by.values())),
            "role alias")
    posts = case["two"]["posts"]
    prefix = 0
    for m, archive in zip(posts, old["two"]["posts"]):
        if any(m[k] != archive[k] for k in ("path","bytes","sha256")):
            break
        prefix += 1
    result = case["outcome"]
    review = case["two"]["review"]
    counters = result["product_review_counters"]
    chats = [m for m in posts if m["path"] == "/v1/chat/completions"]
    require(prefix == result["matched_send_prefix"] and len(chats) == review["turns"] == result["chat_turns"]
            and not result["gate_passed"] and result["score"] is None, "inconsistent review")
    require(chats and not chats[0]["has_tools"] and chats[0]["messages"] == 1 and chats[0]["schema"]
            and review["blind_delivered"] and review["blind_proposal_equal"], "blind hand-in")
    require(len(review["host"]) in (1,2), "host")
    for n, event in enumerate(review["host"]):
        old_event = old["two"]["review"]["host"][n]
        require(event["payload"] == old_event["payload"] and event["bytes"] == old_event["bytes"],
                "changed case prompt")
    delivered = [item for item in review["tools"] if item.get("turn") is not None]
    require(len(delivered) == review["forwarded_tool_reads"] == counters["review_tools_forwarded"],
            "delivery mismatch")
    old_tools = old["two"]["review"]["deliveries"]
    calls = set()
    history = []
    for i, tool in enumerate(delivered):
        turn = tool["turn"]
        cid = tool["call_id_sha256"]
        require(3 <= turn <= len(chats) and tool["delivery_sent_s"] == chats[turn-1]["sent_s"]
                and chats[turn-1]["messages"] == 3+2*i and chats[turn-2]["has_tools"]
                and cid not in calls, "no outbound evidence")
        calls.add(cid)
        same = []
        if i < len(old_tools):
            same = [k for k in ("name","arguments_sha256","result_sha256","call_id_sha256")
                    if tool[k] == old_tools[i][k]]
        history.append([turn, tool["name"], same])
    if review["terminal_match"]:
        actual = chats[1:] if review["disclosed_after_blind"] else chats
        bound = review["terminal"]
        require([m["sha256"] for m in actual] == bound["model_request_sha256"] and
                actual[-1]["response"]["sha256"] == bound["final_model_response_sha256"],
                "terminal binding")
    complete = (review["terminal_match"] and len(review["host"]) == 2 and review["disclosed_after_blind"]
                and counters["review_terminal_matched"] == 1 and review["host"][-1]["exit"] == 0)
    require(result["complete_investigation"] == complete, "blind confused with investigation")
    return dict(complete=complete, chats=len(chats), tools=history, matched_prefix=prefix,
                elapsed_s=case["two"]["elapsed_s"], reason=review["review_reason"])


def v1(blob):
    digest_ok(blob, BLOB, RAW)
    data = json.loads(blob)
    archived = transport.ARCHIVE.read_bytes()
    require(data["mode"] == "native" and data["transport"] == fresh.digest(archived) == PIN and
            fresh.digest((HERE.parent/"linux_pins.json").read_bytes()) == data["pins"] and
            data["procedure"] is None and data["cloud2"] == REVISION and data["overall_seconds"] == 1800 and
            set(data["cases"]) == {"window","issuer"}, "not the public preliminary replay")
    checked = {k:observed(data, k, json.loads(archived)["cases"][k], exact_first=True)
               for k in ("window","issuer")}
    issuer = checked["issuer"]
    window = checked["window"]
    require(not issuer["complete"] and issuer["chats"] == 1 and not issuer["tools"] and
            data["cases"]["issuer"]["outcome"]["product_review_counters"]["review_stage_procedure_mismatch"] == 1,
            "missing issuer skill boundary")
    require(window["complete"] and window["reason"] == "review_vote_unmeasured" and
            len(window["tools"]) == 8 and window["tools"][-1][1] == "balance_recount", "window")
    return checked


if __name__ == "__main__":
    print(json.dumps(v1(sys.stdin.buffer.read(131073)), sort_keys=True))
