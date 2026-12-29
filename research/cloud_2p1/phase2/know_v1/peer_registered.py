"""Cross-check only a pinned public FT25 peer trace. No outcome key or process access."""
import json
import sys

from .. import fresh, transport
from ..engine import require
from .peer_control import HERE, WORKERS, PIN, REVISION, digest_ok, observed

PINS = {
    "registered_ba": ("e633b6415f0db8cfd4afe500aff5b0399f4f78fa",
                      "ef5716055ebaa8ec2c4520b4edf195d134e7b0c35ef792c2bd453766d330a3d1"),
    "registered_ab": ("64ac4f70f54fa914e97fb6fb82240ca6121dc6f6",
                      "58fd22e0ab7f5e08814235014280488bb4a2ba3479dc9c9e88bb153de1e80b2b"),
}
PROCEDURE = dict(source="87ea1412c726174e78e920fc3123eed14c552470e115b1727b01a40eeddbcd62",
                 delivery="host-inline-v1", bytes=1797,
                 block_sha256="0eba55db567fc57fe179c439eaaa1b300b156d0800e9519e143b7ab6f23bb945")


def inspect(data, key, old):
    info = observed(data, key, old, exact_first=True)
    case = data["cases"][key]
    two = case["two"]
    review = two["review"]
    counters = case["outcome"]["product_review_counters"]
    require(review["eligible"] and review["disclosed_after_blind"] and
            len(review["host"]) == 2 and review["host"][0]["exit"] == 0, "no second CLI")
    ids = {(w["role"], w["pid"], w["born_ticks"], w["parent"], w["port"])
           for w in data["workers"] if w["case"] == key}
    first = {}
    for arm in ("single","two"):
        chats = []
        for m in case[arm]["posts"]:
            who = (m["role"],m["pid"],m["born_ticks"],m["parent"],m["port"])
            require(who in ids, "incorrect worker attribution")
            if m["path"] == "/v1/systemone":
                first[arm,who[0]] = who
            else:
                cap = 1800 if chats else 360
                require(0 < m["stage_left_s"] <= min(cap,m["overall_left_s"]+.01), "incorrect review limit")
                if m["path"] == "/v1/chat/completions":
                    chats.append(m)
    require(first["two",WORKERS[0]][1:3] != first["two",WORKERS[1]][1:3], "not independent")
    tools = review["tools"]
    require(len(tools) == counters["review_tools_executed"] == review["attempted_tool_reads"]
            and all(1 <= t["sequence"] <= len(tools) for t in tools), "lost tool")
    for i, t in enumerate(tools):
        require(t["sequence"] == i+1 and t["end_s"] >= t["start_s"] and
                (t.get("turn") is None or t["result_to_send_s"] >= 0), "tool order or send")
    info.update(stage=review["stage"], context=[m["bytes"] for m in chats],
                same_single_d1=first["two",WORKERS[0]] == first["single",WORKERS[0]],
                repeated_arguments=len(tools)-len({(t["name"],t["arguments_sha256"]) for t in tools}),
                repeated_results=len(tools)-len({t["result_sha256"] for t in tools}),
                originals=counters["review_sql_originals"], sources=counters["review_source_reads"],
                cited=counters["review_cited"], last=chats[-1]["response"].get("delta_events"))
    return info


def check(name, raw):
    digest_ok(raw, *PINS[name])
    data = json.loads(raw)
    archive = transport.ARCHIVE.read_bytes()
    pins = (HERE.parent/"linux_pins.json").read_bytes()
    require(data["version"] == "ft25-replay-2" and data["cloud2"] == REVISION
            and data["name"] == name and data["mode"] == name.rsplit("_",1)[0]
            and data["order"] == (["window","issuer"] if name.endswith("_ab") else ["issuer","window"])
            and set(data["cases"]) == {"window","issuer"} and data["overall_seconds"] == 1800
            and data["procedure"] == PROCEDURE and data["transport"] == fresh.digest(archive) == PIN
            and data["pins"] == fresh.digest(pins) and data["server"] == json.loads(pins)["server"]["executable"],
            "different runtime, Skill, case or order")
    return {k:inspect(data,k,old) for k,old in json.loads(archive)["cases"].items()}


if __name__ == "__main__":
    require(len(sys.argv) == 2 and sys.argv[1] in PINS, "select one public receipt")
    print(json.dumps(check(sys.argv[1],sys.stdin.buffer.read(131073)),sort_keys=True))
