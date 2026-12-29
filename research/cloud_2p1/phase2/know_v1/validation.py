"""Independent checks for the open synthetic splits. No model or application credit here."""
import argparse
from collections import Counter
from copy import deepcopy
from csv import reader
from decimal import Decimal
import io
import json

from ..engine import require
from ..fresh import binary, digest
from . import data, interchange as ix


def canonical(text):
    return list(reader(io.StringIO(text), strict=True))


def physical(packet, files, coverage):
    """Validate source and projected roles by name with a second parser. All fields counted."""
    roles = dict(zip(("交易时间", "交易金额", "本账借贷标记", "余额", "本方账号", "币种", "交易前账面余额",
                      "对方账号", "本方户名", "对方户名", "摘要", "交易流水号", "参考号机构", "参考号渠道",
                      "参考号业务域", "跨账簿事件参考号"),
                     ("本地过账时刻", "账面发生〔分〕", "记号", "终值〔分〕", "账户键", "结算币", "起值〔分〕",
                      "对端键", "本户抬头", "对端抬头", "业务简码", "账簿编号", "事件签发方", "清算通道",
                      "清算类型", "跨簿键"), strict=True))
    roles.update({"借贷标志":"记号", "收付标志":"记号", "交易币种":"结算币"})
    count = 0
    for source, raw, mapping in zip(packet["documents"], files.bodies, coverage, strict=True):
        bank, *originals = canonical(source)
        names, *observed = canonical(raw.decode())
        require(len(originals) == len(observed) == mapping["rows"] and len(bank) == mapping["width"]
                and mapping["raw"] == digest(source.encode()) and mapping["projection"] == digest(raw),
                "source or count drift")
        chosen = [bank.index(roles[name])+1 for name in names]
        require(chosen == mapping["selected"] and sorted(chosen + mapping["supplemental"]) ==
                list(range(1, len(bank)+1)) and mapping["amount"] == bank.index("账面发生〔分〕")+1 and
                mapping["flag"] == bank.index("记号")+1 and mapping["alternative"] == bank.index("试算值〔分〕")+1,
                "physical location changed")
        for a, b in zip(originals, observed, strict=True):
            for index, value in zip(chosen, b, strict=True):
                expected = a[index-1]
                if bank[index-1].endswith("〔分〕") and expected:
                    expected = f"{Decimal(expected).scaleb(-2):.2f}"
                require(value == expected, "source or unit changed")
            count += len(a)
    return count


def proposal(prepared):
    sample = prepared.sample
    proof = json.loads(prepared.witness)
    if sample.kind == "direction":
        source, = sample.bodies
        records = [[n, r[4], r[5], r[2], r[1], r[3]] for n,r in enumerate(canonical(source.decode())[1:],2)]
        fields = dict(column=proof["column"], rows=records, totals=proof["totals"])
    elif sample.kind == "issuer":
        fields = dict(payer=proof["payer"], receiver=proof["receiver"], amount=proof["amount"],
                      rivals=sorted(e["position"] for e in proof["excluded"]),
                      totals={proof["currency"]: proof["total"]})
    else:
        rows = canonical(sample.bodies[0].decode())
        fields = dict(kind=proof["kind"], joint=proof["joint"], currency=proof["currency"],
                      targets=[dict(t, peer=rows[t["row"]-1][3]) for t in proof["targets"]])
    return dict(status="supported", **fields)


def validate(split):
    source = data.packets(split)
    counts = Counter()
    results = {}
    for tag, packet in source.items():
        baseline = ix.baseline(packet)
        require(baseline == {"status":"withheld","reason":"template"}, "different raw support")
        facts = dict(kind=packet["kind"], source=digest(binary(packet)))
        try:
            evidence = ix.investigate(packet)
        except ix.Withhold as failure:
            answer = dict(status="withheld")
            facts["reason"] = str(failure)
        else:
            answer = proposal(evidence)
            facts.update(cells=physical(packet, evidence.sample, json.loads(evidence.ledger)),
                         proof=digest(evidence.witness), scope=evidence.binding)
        facts.update(answer=digest(binary(answer)), status=answer["status"])
        results[tag] = facts
        counts[packet["kind"]+"/"+answer["status"]] += 1
    reference = data.open_reference(split)
    for tag, facts in results.items():
        require(facts["answer"] == digest(binary(reference[tag]["expectation"])),
                f"development {split} {facts['kind']} disagrees on {reference[tag]['factor']}")
        facts["control"] = reference[tag]["factor"]
    return dict(counts=dict(counts), cases=results)


def reject(packet):
    try:
        ix.investigate(packet)
    except ix.Withhold:
        return True
    raise ValueError("accepted altered document")


def bad_cell(packet, field, value, index=-1):
    new = deepcopy(packet)
    text = new["documents"][0]
    cells = canonical(text)
    cells[index][cells[0].index(field)] = value
    new["documents"][0] = "".join(",".join(row)+"\n" for row in cells)
    return reject(new)


def adversaries():
    packets = {p["kind"]:p for p in data.packets("discovery").values()}
    checks = []
    for sample in packets.values():
        for k,v in (("edition", True), ("institution", "LAB-000"), ("vote", "approve")):
            checks.append(reject({**sample, k:v}))
        for name,value in (("交易附言", "冲 正"), ("交易附言", "已退款"), ("发起端", "快速退回"),
                           ("入账状态", "在途"), ("账面发生〔分〕", "2.0"), ("账面发生〔分〕", "０"),
                           ("本地过账时刻", "2025-01-01"), ("结算币", "JPY")):
            checks.append(bad_cell(sample,name,value))
        for suffix in ("\n", "\r", "\x00", '"'):
            docs = sample["documents"].copy()
            docs[0] = docs[0] + suffix
            checks.append(reject({**sample, "documents":docs}))
    bank = packets["direction"]
    checks.append(bad_cell(bank, "记号", "进"))
    checks.append(bad_cell(bank, "终值〔分〕", "1234"))
    checks.append(bad_cell(packets["issuer"], "跨簿键", "LOCAL-000100"))
    checks.append(bad_cell(packets["window"], "行凭号", "000"))
    tx = packets["issuer"]["documents"]
    checks.append(reject({**packets["issuer"], "documents":tx[:1]}))
    checks.append(reject({**packets["issuer"], "documents":[tx[0],tx[0]]}))
    return len(checks)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", action="store_true")
    save = parser.parse_args().record
    result = {name:validate(name) for name in ("discovery", "validation")}
    result.update(extra_rejections=adversaries(), production_promoted=False, application_credit=0)
    raw = binary(result)
    target = data.HERE/"validation.json"
    if save:
        with target.open("xb") as f:
            f.write(raw)
    require(raw == target.read_bytes(), "different validation")
    print(result["validation"]["counts"], result["extra_rejections"], digest(raw))


if __name__ == "__main__":
    main()
