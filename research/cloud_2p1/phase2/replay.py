"""Replay a *published and revealed* diagnostic without changing its original record."""
from argparse import ArgumentParser
import json

from . import fresh, holdbacks, scoring, seal
from .engine import require


def publication():
    observed = scoring.committed()
    outputs = {}
    for path in (scoring.REVEAL,scoring.RESULTS):
        file = str(path.relative_to(fresh.ROOT))
        require(path.is_file() and not path.is_symlink(), "publish the reveal and comparison first")
        raw = path.read_bytes()
        require(raw == (fresh.git("show","HEAD:"+file)+"\n").encode(), "unpublished disclosure")
        outputs[path] = json.loads(raw)
    seed = outputs[scoring.REVEAL]
    require(outputs[scoring.RESULTS] == scoring.score(observed,seed), "unverified published score")
    return observed,seed


def prepare(seed):
    # Only regenerate now-public synthetic inputs. The private pre-inference key is never consulted.
    questions,_ = holdbacks.split(seed)
    target = fresh.PRIVATE / "blind"
    require(target == target.resolve(), "unsafe replay folder")
    target.mkdir(mode=0o700, exist_ok=True)
    path = target/"questions.json"
    if not path.exists():
        fresh.save(path,questions)
    require(fresh.read(path) == questions, "different questions")
    print("public replay inputs",len(fresh.questions()))


def compare(original,seed,trial):
    latest = seal.from_run(fresh.folder(trial))
    scores = scoring.score(latest,seed)
    require(latest["build"]["source_sha256"] == original["build"]["source_sha256"], "different source build")
    for key, old in original["positions"].items():
        new = latest["positions"][key]
        for arm in fresh.ARMS:
            fields = ("normalized_sha256","status","actor","checks")
            require(all(old["business"][arm][v] == new["business"][arm][v] for v in fields),
                    "business replay differs")
        for field in ("sources","request_sha256","request_bytes","presentation","options","targets","unavailable"):
            require(old["model"].get(field) == new["model"].get(field), "different evidence packet")
    print(json.dumps(scores["groups"]["total"],sort_keys=True,indent=2))
    require(not scores["groups"]["total"]["exceptions"], "business replay errors")


if __name__ == "__main__":
    parser = ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--prepare",action="store_true")
    group.add_argument("--trial")
    args = parser.parse_args()
    prior,public_seed = publication()
    if args.prepare:
        prepare(public_seed)
    else:
        compare(prior,public_seed,args.trial)
