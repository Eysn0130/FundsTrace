"""Split, seal and score private question banks for the 2+1 domains. Prints counts and digests only.

A bank is a private directory outside the repository with two JSON-lines files:

    questions.jsonl  {"id", "domain", "group", "split"}
    truth.jsonl      {"id", "answer", "origin", "use", "kind"}

``group`` is what must never straddle the split: the pair of ledgers, the
ledger, or the heading family. ``split`` is ``dev`` or ``sealed``. ``use`` is
the class errors are reported by (for an import question, the column's use) and
``kind`` how the question was made. Both can give the answer away, so they stay
with the truth, which whoever answers must not read. Other keys are ignored, so a bank may keep positions beside them. Neither file
may enter the repository, a log or a pull request.

    decision_bank.py seal BANK [--apart-from OTHER ...]
                                           write seal.json once; refuses to replace it, or
                                           to seal a bank sharing a group with another one
    decision_bank.py verify BANK           the files still match seal.json
    decision_bank.py score BANK ANSWERS [--split sealed] [--pool USE=NAME ...]
    decision_bank.py bound COUNT ...       the error rate zero errors in COUNT still allow

ANSWERS holds {"id", "answer", "adopted"}. A question without a line counts as
unfinished and one with ``adopted`` false as held back; both stay in the total.
A pool adds a line over several uses and never replaces their own lines.
"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import comb
from pathlib import Path
import sys

SPLITS = ("dev", "sealed")
FILES = ("questions.jsonl", "truth.jsonl")


class BankError(ValueError):
    pass


def _lines(path):
    found = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        # The message never repeats the line: it can hold real content.
        try:
            entry = json.loads(line)
            key = entry["id"]
        except (ValueError, KeyError, TypeError):
            raise BankError(f"{path.name}:{number} is not an entry with an id") from None
        if type(key) is not str or key in found:
            raise BankError(f"{path.name}:{number} repeats an id or has none")
        found[key] = entry
    return found


def load(bank):
    questions, truth = (_lines(Path(bank) / name) for name in FILES)
    if questions.keys() != truth.keys():
        raise BankError("questions and truth do not cover the same ids")
    if not questions:
        raise BankError("the bank is empty")
    for entry in questions.values():
        if (entry.get("split") not in SPLITS
                or not all(type(entry.get(k)) is str and entry[k] for k in ("domain", "group"))):
            raise BankError("a question lacks its domain, group or split")
        if "use" in entry or "kind" in entry:
            raise BankError("a question gives away its use or kind")
    if any(t.get("answer") is None or not all(type(t.get(k)) is str and t[k] for k in ("origin", "use", "kind"))
           for t in truth.values()):
        raise BankError("a truth lacks its answer, origin, use or kind")
    sides = defaultdict(set)
    for entry in questions.values():
        sides[entry["domain"], entry["group"]].add(entry["split"])
    straddling = sum(len(s) > 1 for s in sides.values())
    if straddling:
        raise BankError(f"{straddling} groups are in both splits")
    return questions, truth


def summary(questions, truth):
    counts, groups = Counter(), defaultdict(set)
    for key, q in questions.items():
        t = truth[key]
        unit = "/".join((q["split"], q["domain"], t["use"], t["kind"], t["origin"]))
        counts[unit] += 1
        groups[unit].add(q["group"])
    return {unit: {"questions": counts[unit], "groups": len(groups[unit])} for unit in sorted(counts)}


def _digests(bank):
    return {name: sha256((Path(bank) / name).read_bytes()).hexdigest() for name in FILES}


def seal(bank, apart_from=()):
    questions, truth = load(bank)
    own = {(q["domain"], q["group"]) for q in questions.values()}
    for other in apart_from:
        shared = own & {(q["domain"], q["group"]) for q in load(other)[0].values()}
        if shared:
            raise BankError(f"{len(shared)} groups are also in the other bank")
    record = {"files": _digests(bank), "units": summary(questions, truth)}
    with open(Path(bank) / "seal.json", "x", encoding="utf-8") as out:
        json.dump(record, out, ensure_ascii=False, indent=1, sort_keys=True)
    return record


def verify(bank):
    record = json.loads((Path(bank) / "seal.json").read_text(encoding="utf-8"))
    if record["files"] != _digests(bank):
        raise BankError("the bank changed after it was sealed")
    return record


def upper_bound(errors, count, confidence=0.95):
    """The exact one-sided (Clopper-Pearson) upper bound of an error rate."""
    if not 0 <= errors <= count:
        raise BankError("errors must lie between zero and the count")
    if errors == count:
        return 1.0
    low, high = errors / count, 1.0
    for _ in range(60):
        rate = (low + high) / 2
        at_most = sum(comb(count, k) * rate ** k * (1 - rate) ** (count - k) for k in range(errors + 1))
        low, high = (rate, high) if at_most > 1 - confidence else (low, rate)
    return high


def score(bank, answers, split="sealed", pools=None):
    verify(bank)
    questions, truth = load(bank)
    asked = {k: q for k, q in questions.items() if q["split"] == split}
    if not asked:
        raise BankError("the bank has no question in this split")
    given = _lines(Path(answers))
    if not given.keys() <= asked.keys():
        raise BankError("an answer names a question outside this split")
    if any(type(a.get("adopted")) is not bool for a in given.values()):
        raise BankError("an answer does not say whether it was adopted")
    pools = pools or {}
    units = defaultdict(lambda: {"total": 0, "unfinished": 0, "held": 0, "adopted": 0, "wrong": 0,
                                 "groups": set(), "wrong_groups": set()})
    for key, q in asked.items():
        use = truth[key]["use"]
        names = [q["domain"] + "/" + use]
        if use in pools:
            names.append(q["domain"] + "/[" + pools[use] + "]")
        answer = given.get(key)
        for name in names:
            unit = units[name]
            unit["total"] += 1
            if answer is None:
                unit["unfinished"] += 1
            elif not answer["adopted"]:
                unit["held"] += 1
            else:
                unit["adopted"] += 1
                unit["groups"].add(q["group"])
                if answer.get("answer") != truth[key]["answer"]:
                    unit["wrong"] += 1
                    unit["wrong_groups"].add(q["group"])
    result = {}
    for name in sorted(units):
        unit = units[name]
        groups, wrong_groups = len(unit.pop("groups")), len(unit.pop("wrong_groups"))
        # Questions of one group are not independent, so the bound counts groups.
        result[name] = {**unit, "adopted_groups": groups,
                        "error_rate_upper_95": round(upper_bound(wrong_groups, groups), 4) if groups else None}
    return result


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
    scoring.add_argument("--pool", action="append", default=[], metavar="USE=NAME")
    commands.add_parser("bound").add_argument("count", type=int, nargs="+")
    args = parser.parse_args(argv)
    try:
        if args.command == "bound":
            result = {n: round(upper_bound(0, n), 4) for n in args.count}
        elif args.command == "score":
            if any("=" not in p for p in args.pool):
                raise BankError("a pool is written USE=NAME")
            result = score(args.bank, args.answers, args.split, dict(p.split("=", 1) for p in args.pool))
        elif args.command == "seal":
            result = seal(args.bank, args.apart_from)
        else:
            result = verify(args.bank)
    except FileExistsError:
        print("the bank is already sealed", file=sys.stderr)
        return 1
    except FileNotFoundError as error:
        print(f"missing {Path(error.filename).name}", file=sys.stderr)
        return 1
    except BankError as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
