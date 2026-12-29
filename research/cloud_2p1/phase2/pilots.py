"""Preserve unscored, synthetic Linux development transports, including early failures."""
from argparse import ArgumentParser
import json

from . import composition, fresh, observe, seal
from .engine import require
from .freeze import HERE

PUBLIC = HERE / "pilots.json"
OLD = {
    "issuer":"52e25996372b39c0ea9d712e0b52b1d7154c0b46284b3e4ebabc71dec7a014ca",
    "direction":"dfc8786beb0f79b4c08b915bcec87e093e5f86e1f6c9883a85c2930d16134119",
    "window":"1ec5baa42484acfcf2720544628b77ffa078ceb24692777e5fd0d47870575e89",
}


def load(folder, keys):
    root = composition.RUNS / folder
    composition.check(root)
    return {k:fresh.read(root/("native-"+k+".json")) for k in keys}


def original(cases):
    samples = observe.development()
    require(set(cases) == set(samples) == set(OLD), "pilot cohort")
    for kind, record in cases.items():
        # These earlier receipts predate the raw JSON export. Preserve the precise historical fields.
        require(fresh.digest(fresh.binary(record)) == OLD[kind], "different first trial")
        require(record["sources"] == samples[kind].identity(), "different development source")
        key = record["request_sha256"], record["request_bytes"]
        for arm in ("single","two"):
            result = record[arm]
            posts = [row for row in result["posts"] if row["path"] == "/v1/systemone"]
            require(len(posts) == (1 if arm=="single" else 2)
                    and all((p["sha256"],p["bytes"]) == key for p in posts), "partially sent")
            for item in result.get("first",{}).values():
                require((item["request_sha256"],item["request_bytes"]) == key and item["output_tokens"] == 0,
                        "unmatched transport")
    require(cases["issuer"]["two"]["failure"] == "ProviderError"
            and cases["issuer"]["two"]["completed_transports"] == ["d1-2b"]
            and cases["direction"]["two"]["stopped"] == "direction_balance_conflict"
            and cases["window"]["two"]["review"]["stage"] == "native_http_timeout", "lost failure")
    return samples


def compare(before, after):
    samples = original(before)
    summary = {}
    for kind, record in after.items():
        seal.check_model(record,samples[kind])
        prior = before[kind]
        require(record["sources"] == prior["sources"] and record["options"] == prior["options"]
                and record["targets"] == prior["targets"] and record["threshold"] == prior["threshold"]
                and record["abstain"] == prior["abstain"], "changed question")
        for suffix in ("bytes","sha256"):
            require(record["presentation"]["full_request_"+suffix] == prior["request_"+suffix],
                    "different full native packet")
        two = record["two"]
        review = two.get("review",{})
        summary[kind] = dict(original=prior["request_bytes"], delivered=record["request_bytes"],
                             single_received="first" in record["single"], pair_received="first" in two,
                             blind_sent=review.get("blind_delivered",False), terminal=review.get("terminal_match",False),
                             after_blind=review.get("disclosed_after_blind",False),
                             forwarded=review.get("forwarded_tool_reads",0),
                             outcome=two.get("failure") or two.get("stopped") or review.get("stage"))
    return summary


def main():
    ap = ArgumentParser()
    ap.add_argument("--original")
    ap.add_argument("--current")
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--only", nargs="+", choices=fresh.POLICY)
    args = ap.parse_args()
    if args.original:
        earlier = load(args.original, OLD)
        original(earlier)
        if not args.current:
            require(not args.save, "incomplete pilot")
            print("earlier transport verified")
            return
        latest = load(args.current, args.only or OLD)
        record = dict(synthetic_development_seed=503174, original=earlier, current=latest,
                      authority="diagnostic only", comparison=compare(earlier, latest))
        if args.save:
            require(not args.only and set(latest)==set(OLD), "missing development result")
            with PUBLIC.open("xb") as stream:
                stream.write(fresh.binary(record))
    else:
        require(not args.current and not args.save and not args.only, "provide the original trial")
        record = json.loads(PUBLIC.read_bytes())
        require(set(record["current"]) == set(OLD) and record["authority"] == "diagnostic only"
                and record["synthetic_development_seed"] == 503174
                and record["comparison"] == compare(record["original"],record["current"]),
                "different published development results")
    print(json.dumps(record["comparison"], sort_keys=True))


if __name__ == "__main__":
    main()
