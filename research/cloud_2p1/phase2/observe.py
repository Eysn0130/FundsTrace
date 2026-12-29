"""Read-only, physically registered single and 2+1 observations.

Each arm must have its own fresh lease. The first model is actually asked
twice. All turns remain bound to the same question and live case. No
transport assertions depend on the score key, or on whether the answer was good.
"""
from argparse import ArgumentParser
import sys

from . import fresh
from .composition import application, create
from .engine import require


def development():
    from .fixtures import carriers, challenges, holdout
    decks = {}
    for kind, generate in (("direction", holdout.decks), ("window", challenges.window_deck),
                           ("issuer", challenges.issuer_deck)):
        tasks, _ = generate(seed=503174)
        for sample in tasks.values():
            example = carriers(kind, sample)
            if kind == "window" and example.manifest != example.ids:
                continue
            decks[kind] = example
            break
    return {k:fresh.Sample(f.kind, f.bodies, f.ids, f.manifest) for k,f in decks.items()}


def register(runtime, client, home, key, sample, *, pilot=False):
    from app.services.decisions.evidence import Unavailable
    from .material import question
    from .measure import digest, observe
    from .inventory import Incomplete
    record = home / f"native-{key}.json"
    if record.exists():
        prior = fresh.read(record)
        require(prior["sources"] == sample.identity(), "different case")
        return
    print("start", key, sample.kind, flush=True)
    fixed = {"sources": sample.identity()}
    first = home / f"single-{key}.json"
    admitted = False
    try:
        with question(client, runtime, sample) as q:
            admitted = True
            packet = dict(**fixed, request_sha256=digest(q.body), request_bytes=len(q.body),
                          request_json=q.body.decode("utf-8"),
                          abstain=q.abstain, threshold=q.threshold, targets=q.targets,
                          options=list(q.options), presentation=q.presentation())
            if pilot:
                print("packet", packet["request_bytes"], packet["request_sha256"], list(q.options), flush=True)
            if first.exists():
                saved = fresh.read(first)
                require(saved["packet"] == packet, "changed question on restart")
                single = saved["single"]
            else:
                single = observe(runtime, q, "single")
                fresh.save(first, {"packet": packet, "single": single})
            print("single", key, single.get("failure", "received"), single["elapsed_s"], flush=True)
            two = observe(runtime, q, "two")
            require(two["request_sha256"] == single["request_sha256"] == packet["request_sha256"],
                    "unmatched comparator")
            if pilot:
                print("pilot", single, two, flush=True)
            result = dict(**packet, single=single, two=two)
    except (Incomplete, Unavailable) as error:
        # Only the native reader may decline a question. A change during an
        # already authorized run is a failed experiment, not a withheld item.
        if admitted or first.exists():
            raise
        result = dict(**fixed, unavailable=type(error).__name__,
                      reason=error.args[0] if error.args and isinstance(error.args[0], str) else "unavailable")
    fresh.save(record, result)
    print("finished", key, result.get("unavailable", result.get("two", {}).get("failure", "received")), flush=True)


def main():
    parser = ArgumentParser()
    option = parser.add_mutually_exclusive_group(required=True)
    option.add_argument("--trial")
    option.add_argument("--development", nargs="+", choices=fresh.POLICY)
    args = parser.parse_args()
    folder = create()
    print("application", folder.name, flush=True)
    sys.path.insert(0, str(fresh.ROOT / "tests"))
    with application(folder, policy="observe") as client:
        from . import linux_review, linux_runtime
        from app.services.decisions import calibration, pair_group, trace_route
        require(not calibration.ENTRIES and not pair_group.MODEL_PATH and not trace_route.MODEL_PATH,
                "writable model paths need a separate review")
        if args.trial:
            home = fresh.folder(args.trial)
            tasks = fresh.verify(home)
            require(not (home / "observed.json").exists(), "already sealed")
            from .seal import prior_rules
            compare = prior_rules(home,tasks)
            locked = home/"before-inference.json"
            if not locked.exists():
                fresh.save(locked, compare)
            require(fresh.read(locked) == compare, "changed baseline")
        else:
            home = folder
            cases = development()
            tasks = {k:cases[k] for k in args.development}
        host = linux_review.LinuxReview()
        print("verified CLI", flush=True)
        with linux_runtime.engine(review_host=host) as runtime:
            require(runtime.status()["review"]["state"] == "ready", "runtime unavailable")
            print("verified runtime", flush=True)
            for key, sample in tasks.items():
                register(runtime, client, home, key, sample, pilot=not args.trial)
        if args.trial:
            require(fresh.verify(home) == tasks and prior_rules(home,tasks) == compare, "changed trial")
            files = {key:fresh.read(home / f"native-{key}.json") for key in tasks}
            print("observed", fresh.save(home / "observed.json", files), flush=True)


if __name__ == "__main__":
    main()
