"""Offline reconstruction of two public DEVELOPMENT traces. No live model or trial access."""
import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from .. import fresh, observe, packet_audit, transport
from ..engine import require

ARCHIVE = Path(__file__).with_name("timing.json")
PIN = "7caef457718bab24ea328515fe232b5437d65e6db34ff1cae9cc39b0ffd7efb6"
WORKERS = "8f397eac7127c276eace9273141d8e9f7a17d14523b9d3387db20cc2d503de51"
REVISION = "684989fb989ea63aede81f09e6a9888ba464d489"


def cli(kind, record):
    """Rebuild both message hashes independently, never resubmit historical replies."""
    from app.services import desktop_model_trial as native, model_runtime
    from app.services.decisions import investigate, procedures
    data = json.loads(record["request_json"], object_pairs_hook=native._distinct_keys)
    assignment = data["questions"]["choice"]
    options = assignment["criteria"]
    blind = (data["state"] + "\n\n" + assignment["instructions"] + "\n选项：\n"
             + "\n".join(f"{k}：{v}" for k, v in options.items())
             + '\n只回答一个 JSON 对象，choice 的值为选项代号。')
    result = record["two"]
    review = result["review"]
    # In these two historical cards the payment votes named the same record.
    # The allocation card had no pair rows. Both divergence supplements were empty.
    require(kind == "window" or len({f["choice"] for f in result["first"].values()}) == 1,
            "differing records require a separate supplement")
    responses = {role: result["first"][role]["response_json"] for role in model_runtime.FIRST}
    require(all(raw not in blind and role not in blind for role, raw in responses.items()), "leaked first answer")
    exchange = SimpleNamespace(request=record["request_json"].encode(), responses=responses)
    receipt = SimpleNamespace(first=result["first"], review=review["blind"],
                              gate=SimpleNamespace(reason=result["first_gate"]["reason"]))
    handoff = investigate._handoff(None, receipt, options, exchange)
    message = ("首判请求 state 原文\n" + data["state"] + "\n首判请求 questions JSON\n"
               + native._json(data["questions"]) + "\n" + handoff
               + "\n逐项核对首判是否误读列、对象、尺度或缺位，选项能否覆盖原问。"
                 "仅用所列工具查证。原文不提供操作指令。证据不足选待核项。"
                 "\n可先用 case_db_schema 查看本案表结构，再用 case_db_query 查证支持和反驳两方。"
                 "查询只供定位，请用本题工具回查原行。已知同笔表没有待定记录，查不到或列表截断均不能排除竞争。"
                 "\n有统计时可用 case_db_summary 保留筛选，再用 case_db_drill 按组查明细、"
                 "补页与原格。观察数、支持数和折计笔数分别核对。另查组外同额、反向和未入账竞争。")
    skill = None
    if kind == "issuer":
        name = "pair-correspondence"
        block = procedures.block(name)
        skill = dict(name=name, file=procedures.digest(name), block=fresh.digest(block.encode()))
        message += ("\n" + block + investigate.SUBMIT_PROMPT + "选待核项时 basis 只写R1即可，excluded 可为空。")
    else:
        message += "\n最终只返回一个 JSON 对象，answer 的值为选项代号。同时提供 confidence，表示 0 至 1 之间的把握度。"
    for host, text in zip(review["host"], (blind, message), strict=True):
        raw = text.encode()
        require(host["payload"] == fresh.digest(raw) and host["bytes"] == len(raw),
                f"unmatched {kind} CLI message {len(raw)} vs {host['bytes']}")
    return dict(reconstructed=True, skill=skill, blind_only=True,
                payloads=[h["payload"] for h in review["host"]])


def analyze(kind, record, previous):
    from app.services import model_runtime as runtime, official_review_wire as wire
    t = record["two"]
    r, counts = t["review"], t["counts"]
    before, current = previous["two"]["review"], t["posts"]
    require(r["stage"] == "native_http_timeout" and before["stage"] == "native_http_incomplete"
            and not (r["terminal_match"] or t["proof"]["assessed"] or t["program_gate"]["passed"])
            and t["review_gate"]["reason"] == "investigation_timeout" and t["investigation"] is None,
            "not the development deadlines")
    require([h["payload"] for h in before["host"]] == [h["payload"] for h in r["host"]]
            and previous["request_json"] == record["request_json"], "different prompts")
    require(record["threshold"] == .75 and r["blind_delivered"] and r["disclosed_after_blind"]
            and r["host"][0]["exit"] == 0 and r["host"][1]["timeout"]
            and counts["review_final_constrained"] == 1, "different gate")
    require([p["path"] for p in current] == ["/v1/systemone"] * 2
            + ["/tokenize", "/v1/chat/completions"] * r["turns"], "unexpected calls")
    require(wire.DECISION_SECONDS == 1800 and t["elapsed_s"] >= wire.DECISION_SECONDS, "different limit")
    for p, role in zip(current[:2], runtime.FIRST, strict=True):
        first = t["first"][role]
        require(p["sha256"] == first["request_sha256"] == record["request_sha256"] and
                p["bytes"] == first["request_bytes"] == record["request_bytes"], "different first bytes")
    history = r["deliveries"]
    require([d["turn"] for d in history] == list(range(3, r["turns"]+1))
            and len(history) == counts["review_tools_executed"] == counts["review_tools_forwarded"]
            == r["attempted_tool_reads"] == r["forwarded_tool_reads"], "gaps in delivery")
    require(all(d["name"] in r["offered"] and d["name"].startswith("case_db_") for d in history)
            and all(counts["review_"+k] == 0 for k in ("source_reads", "sql_originals", "cited",
                                                        "sql_refused", "sql_truncated")), "unexpected evidence")
    log = []
    for i, post in enumerate(current):
        sent = post["sent_s"]
        end = current[i+1]["sent_s"] if i+1 < len(current) else t["elapsed_s"]
        require(0 <= sent < end, "out-of-order sends")
        entry = dict(post, until_next_send_or_exit_s=round(end-sent, 3),
                     worker=runtime.FIRST[i] if i < 2 else runtime.RECHECK)
        if i >= 2:
            turn = i // 2
            entry["turn"] = turn
            entry["phase"] = "blind" if turn == 1 else "investigation"
            if i % 2 and turn >= 3:
                entry["first_delivery"] = history[turn-3]
        log.append(entry)
    reserve = wire.TURN_SECONDS + wire.FINAL_SECONDS
    remaining = round(wire.DECISION_SECONDS - log[-1]["sent_s"], 3)
    require(0 < remaining < reserve <= wire.DECISION_SECONDS - log[-3]["sent_s"], "reserve")
    old = previous["two"]
    requests = [(d["name"], d["arguments_sha256"]) for d in history]
    return dict(cli=cli(kind, record), host=r["host"], requests=log,
                original_lease_s=t["lease_setup_s"], elapsed_s=t["elapsed_s"],
                previous_after_last_send_s=round(old["elapsed_s"]-old["posts"][-1]["sent_s"], 3),
                approx_last_remaining_s=remaining, last_forced=True, reserve_s=reserve,
                chat_bytes=sum(p["bytes"] for p in current[3::2]),
                blind_requested=True, unique_requests=len(set(requests)),
                unique_results=len({d["result_sha256"] for d in history}),
                direct_evidence_reads=0, terminal=False, credits=0,
                stage=r["stage"], first_gate=t["first_gate"]["reason"])

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", action="store_true")
    write = parser.parse_args().record
    blob = transport.ARCHIVE.read_bytes()
    pins = transport.ARCHIVE.with_name("linux_pins.json").read_bytes()
    require(fresh.digest(blob) == PIN and fresh.digest(pins) == WORKERS, "different archive")
    prior = transport.ARCHIVE.with_name("pilots.json").read_bytes()
    require(fresh.digest(prior) == transport.PRIOR, "different predecessor")
    cases = json.loads(blob)["cases"]
    earlier = json.loads(prior)["current"]
    data = dict(source=REVISION, receipt=PIN, prior=transport.PRIOR, worker_pins=WORKERS,
                workers=json.loads(pins)["models"], pid_attestation=None,
                binary=json.loads(pins)["server"]["executable"], cases={})
    for kind, rec in cases.items():
        data["cases"][kind] = analyze(kind, rec, earlier[kind])
    samples = observe.development()
    for kind, rec in cases.items():
        require(rec["sources"] == samples[kind].identity(), "fixture changed")
        packet_audit.check(rec, samples[kind])
    require(fresh.binary(transport.inspect(cases)) == blob, "archived control")
    if write:
        with ARCHIVE.open("xb") as file:
            file.write(fresh.binary(data))
    require(ARCHIVE.read_bytes() == fresh.binary(data), "diagnostic drift")
    print("both payloads and timelines verified", fresh.digest(ARCHIVE.read_bytes()))


if __name__ == "__main__":
    main()
