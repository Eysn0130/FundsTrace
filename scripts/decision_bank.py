"""Seal and score private question banks for the 2+1 domains. Prints counts and digests only.

A bank is a private directory outside the repository with two JSON-lines files:

    questions.jsonl  {"id", "domain", "group", "split"}
    truth.jsonl      {"id", "answer", "origin", "use", "kind"}

``domain`` is import, pair or trace, ``split`` is dev or sealed. ``group`` is
what must never straddle the split: the pair of ledgers, the ledger, or the
heading family. ``use`` is the class errors are reported by (for an import
question, the column's use) and ``kind`` how the question was made, so built
questions never hide among natural ones. Both can give the answer away: whoever
answers reads questions.jsonl only, never the truth or seal.json. Other keys are
ignored, so a bank may keep positions beside them; a digest covers these two
files, not the originals they point to.

    decision_bank.py seal BANK [--apart-from OTHER ...]
    decision_bank.py verify BANK
    decision_bank.py score BANK ANSWERS [--split sealed] [--pool NAME=UNIT[,UNIT ...]]
    decision_bank.py bound COUNT ...

``seal`` writes seal.json once and refuses a group shared with another bank.
Register its digests elsewhere before anyone answers and compare them with the
ones ``score`` prints: seal.json alone can be replaced along with the truth.

ANSWERS holds {"id", "answer", "adopted"}. A question without a line counts as
unfinished and one with ``adopted`` false as held back; both stay in the total.
Each domain/use/kind has its own line. A pool adds a line over the units it
names (a unit may stop at domain/use) and never replaces theirs.

``wrong_group_rate_upper_95`` bounds the share of groups with any wrong answer,
because questions of one group are not independent. It is not a bound on the
share of wrong questions, and several lines read together hold less than 95%.
"""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from math import ceil, exp, lgamma, log, log1p
from pathlib import Path
import re
import sys

DOMAINS = ("import", "pair", "trace")
SPLITS = ("dev", "sealed")
FILES = ("questions.jsonl", "truth.jsonl")
# Labels are printed, so they can only be short codes, never a real heading.
LABEL = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{0,31}")
REPOSITORY = Path(__file__).resolve().parents[1]


class BankError(ValueError):
    pass


def _bytes(path):
    path = Path(path).resolve()
    if path.is_relative_to(REPOSITORY):
        raise BankError("banks and answers stay outside the repository")
    return path.read_bytes()


def _lines(data, name):
    found = {}
    for number, line in enumerate(data.decode("utf-8").split("\n"), 1):
        if not line.strip():
            continue
        # The message never repeats the line: it can hold real content.
        try:
            entry = json.loads(line)
            key = entry["id"]
        except (ValueError, KeyError, TypeError):
            raise BankError(f"{name}:{number} is not an entry with an id") from None
        if type(key) is not str or not key or key in found:
            raise BankError(f"{name}:{number} repeats an id or has none")
        found[key] = entry
    return found


def _text(value):
    return type(value) is str and value != "" and value == value.strip()


def load(bank):
    """Return the questions, the truth and the digests of the bytes they came from."""
    data = {name: _bytes(Path(bank) / name) for name in FILES}
    questions, truth = (_lines(data[name], name) for name in FILES)
    if questions.keys() != truth.keys():
        raise BankError("questions and truth do not cover the same ids")
    if not questions:
        raise BankError("the bank is empty")
    for entry in questions.values():
        if entry.get("domain") not in DOMAINS or entry.get("split") not in SPLITS or not _text(entry.get("group")):
            raise BankError("a question lacks its domain, group or split")
        if entry.keys() & {"answer", "origin", "use", "kind"}:
            raise BankError("a question gives away its answer, origin, use or kind")
    for entry in truth.values():
        if not _text(entry.get("answer")):
            raise BankError("an answer is not plain text")
        if not all(type(entry.get(k)) is str and LABEL.fullmatch(entry[k]) for k in ("origin", "use", "kind")):
            raise BankError("an origin, use or kind is not a short code")
    sides = defaultdict(set)
    for entry in questions.values():
        sides[entry["group"]].add(entry["split"])
    straddling = sum(len(s) > 1 for s in sides.values())
    if straddling:
        raise BankError(f"{straddling} groups are in both splits")
    return questions, truth, {name: sha256(raw).hexdigest() for name, raw in data.items()}


def _groups(questions):
    return {q["group"] for q in questions.values()}


def seal(bank, apart_from=()):
    questions, truth, digests = load(bank)
    apart = []
    for other in apart_from:
        others, _, other_digests = load(other)
        shared = len(_groups(questions) & _groups(others))
        if shared:
            raise BankError(f"{shared} groups are also in the other bank")
        apart.append(other_digests)
    units = defaultdict(lambda: [0, set()])
    for key, q in questions.items():
        t = truth[key]
        unit = units["/".join((q["split"], q["domain"], t["use"], t["kind"], t["origin"]))]
        unit[0] += 1
        unit[1].add(q["group"])
    record = {"files": digests, "apart_from": apart,
              "units": {name: {"questions": n, "groups": len(g)} for name, (n, g) in sorted(units.items())}}
    text = json.dumps(record, indent=1, sort_keys=True)
    with open(Path(bank) / "seal.json", "x", encoding="utf-8") as out:
        out.write(text)
    return record


def verify(bank):
    record = json.loads(_bytes(Path(bank) / "seal.json"))
    if record["files"] != load(bank)[2]:
        raise BankError("the bank changed after it was sealed")
    return record


def upper_bound(errors, count, confidence=0.95):
    """The exact one-sided (Clopper-Pearson) upper bound of a rate."""
    if not 0 <= errors <= count or count < 1:
        raise BankError("errors must lie between zero and a positive count")
    if errors == count:
        return 1.0
    ways = [lgamma(count + 1) - lgamma(k + 1) - lgamma(count - k + 1) for k in range(errors + 1)]
    low, high = errors / count, 1.0
    for _ in range(60):
        rate = (low + high) / 2
        if rate in (low, high):
            break
        at_most = sum(exp(w + k * log(rate) + (count - k) * log1p(-rate)) for k, w in enumerate(ways))
        low, high = (rate, high) if at_most > 1 - confidence else (low, rate)
    return high


def _printed(rate):
    """Four places, rounded up: a bound just above a threshold must not read as meeting it."""
    return min(1.0, ceil(rate * 10_000) / 10_000)


def _pools(specs, units):
    pools = {}
    for spec in specs:
        name, _, members = spec.partition("=")
        if not LABEL.fullmatch(name) or name in pools:
            raise BankError("a pool is written NAME=UNIT[,UNIT ...], each name once")
        found = []
        for member in members.split(","):
            matched = [u for u in units if u == member or u.startswith(member + "/")]
            if member.count("/") not in (1, 2) or not matched:
                raise BankError("a pool names a unit this split does not have")
            found += matched
        if len(found) != len(set(found)):
            raise BankError("a pool names a unit twice")
        pools[name] = sorted(found)
    return pools


def _tally(keys, questions, truth, given):
    unit = dict(total=len(keys), unfinished=0, held=0, adopted=0, wrong=0)
    groups, wrong_groups = set(), set()
    for key in keys:
        answer, group = given.get(key), questions[key]["group"]
        if answer is None:
            unit["unfinished"] += 1
        elif not answer["adopted"]:
            unit["held"] += 1
        else:
            unit["adopted"] += 1
            groups.add(group)
            if answer.get("answer") != truth[key]["answer"]:
                unit["wrong"] += 1
                wrong_groups.add(group)
    bound = _printed(upper_bound(len(wrong_groups), len(groups))) if groups else None
    return {**unit, "adopted_groups": len(groups), "wrong_groups": len(wrong_groups),
            "wrong_group_rate_upper_95": bound}


def score(bank, answers, split="sealed", pools=()):
    sealed = verify(bank)
    questions, truth, digests = load(bank)
    if digests != sealed["files"]:
        raise BankError("the bank changed while it was scored")
    units = defaultdict(list)
    for key, q in questions.items():
        if q["split"] == split:
            units["/".join((q["domain"], truth[key]["use"], truth[key]["kind"]))].append(key)
    if not units:
        raise BankError("the bank has no question in this split")
    data = _bytes(answers)
    given = _lines(data, "answers")
    if not given.keys() <= {key for keys in units.values() for key in keys}:
        raise BankError("an answer names a question outside this split")
    if any(type(a.get("adopted")) is not bool for a in given.values()):
        raise BankError("an answer does not say whether it was adopted")
    return {
        "split": split, "files": digests, "answers": sha256(data).hexdigest(),
        "units": {name: _tally(keys, questions, truth, given) for name, keys in sorted(units.items())},
        "pools": {name: {"units": members, **_tally([k for m in members for k in units[m]], questions, truth, given)}
                  for name, members in _pools(pools, units).items()},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    sealing = commands.add_parser("seal")
    sealing.add_argument("bank")
    sealing.add_argument("--apart-from", action="append", default=[], metavar="OTHER")
    commands.add_parser("verify").add_argument("bank")
    scoring = commands.add_parser("score")
    scoring.add_argument("bank")
    scoring.add_argument("answers")
    scoring.add_argument("--split", choices=SPLITS, default="sealed")
    scoring.add_argument("--pool", action="append", default=[], metavar="NAME=UNIT[,UNIT ...]")
    commands.add_parser("bound").add_argument("count", type=int, nargs="+")
    args = parser.parse_args(argv)
    try:
        if args.command == "seal":
            result = seal(args.bank, args.apart_from)
        elif args.command == "verify":
            result = verify(args.bank)
        elif args.command == "score":
            result = score(args.bank, args.answers, args.split, args.pool)
        else:
            result = {n: _printed(upper_bound(0, n)) for n in args.count}
        text = json.dumps(result, indent=1)
    except BankError as error:
        print(error, file=sys.stderr)
        return 1
    except FileExistsError:
        print("the bank is already sealed", file=sys.stderr)
        return 1
    except Exception as error:  # Any other message or traceback could carry content or a private path.
        print(f"stopped: {type(error).__name__}", file=sys.stderr)
        return 1
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
