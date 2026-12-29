"""What the review adds to the two judges, from the files of a practice run (`decision_set_run.py`): counts only.

Every case of the truth stands in every row of the report, unanswered ones too, so that nothing looks better for being
left out. Layers: each judge alone, both together (the same meaning in both option orders), the review by its own
answers, the whole as the program answered it. Beside them, what the review changed against the judges:

    corrected   the judges together were wrong or undecided, the review was right
    worsened    the judges together were right, the review was wrong or undecided
    unchanged   both right, both wrong or both undecided

and what the program's own comparisons did to the review: how many wrong yeses they stopped and, counted apart with the
reason, how many right ones. `looked.jsonl` adds the reviews of cases the judges' lines had stopped, if that pass was
made: they show what the review alone could recover, and count as the review's layer, never as the whole's.

The truth is a JSON-lines file, {"id": ..., "column": <the right column> or null} for each case. The report holds
counts, and with --cases the ids of the cases behind them; ids are the set's own numbers.

    python scripts/review_contribution.py RUN_FOLDER --truth truth.jsonl [--cases]

For practice runs. A sealed set is scored by its keeper's own script, never by this one.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

RIGHT, WRONG, OPEN = "right", "wrong", "open"
# The answer that allows the write, by the kind of question.
YES = {"import-party": "PARTY", "number": "OWN"}
REFUSALS = ("review_evidence_against", "review_citation_invalid")
LAYERS = ("d1-2b", "d3-nano", "judges", "review", "whole")


def lines(path):
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()] if path.exists() else []


def graded(said, truth):
    """``said``: True, False or None (no answer). A no to a right column is wrong as an answer, though it writes nothing."""
    return OPEN if said is None else RIGHT if said is truth else WRONG


def judge(detail, tag, yes):
    """One judge's yes or no over the places of a case; None where an answer moved with the order or is missing."""
    meanings = [place["readings"].get(tag, [None])[0] for places in detail.get("readings") or () for place in places or ()]
    return None if not meanings or None in meanings else all(meaning == yes for meaning in meanings)


def review(detail, yes):
    """(the review's own yes, no or None, why the program let its yes not stand). Its own answer is a yes only where the
    look and both option orders say so; a yes of the look that the program refused counts as the yes it was."""
    looks, reviews = detail.get("looks") or [], detail.get("reviews") or []
    refused = next((reason for attempt in detail.get("attempts") or () for reason in REFUSALS if attempt.get("reason") == reason), None)
    if not looks or any(look is None or look.get("answer") is None for look in looks):
        return None, refused
    if any(look["answer"] != yes for look in looks):
        return (None if any(look["answer"] == "OPEN" for look in looks) else False), refused
    if refused:
        return True, refused
    answers = [said for one in reviews if one for said in (one.get("forward"), one.get("backward"))]
    if not answers or None in answers or "OPEN" in answers or len(set(answers)) > 1:
        return None, None
    return answers[0] == yes, None


def case(truth, answer, detail, looked, yes):
    """One case: {layer: grade}, what the review changed, and what the program's refusal hit."""
    detail = detail or {}
    asked = truth is not None
    first, second = (judge(detail, tag, yes) for tag in LAYERS[:2])
    own, refused = review(detail, yes)
    if own is None and refused is None and looked is not None:
        own = looked.get("yes")
    column = (answer or {}).get("column")
    grades = {"d1-2b": graded(first, asked), "d3-nano": graded(second, asked),
              "judges": graded(first if first is second else None, asked), "review": graded(own, asked),
              "whole": OPEN if column is None else RIGHT if column == truth else WRONG}
    if answer is not None and column is None and truth is None:
        grades["whole"] = RIGHT  # Nothing was to be taken, and nothing was.
    looked_at = bool(detail.get("looks")) or looked is not None
    was, now = grades["judges"], grades["review"]
    change = ("not_asked" if not looked_at else "corrected" if was != RIGHT and now == RIGHT else
              "worsened" if was == RIGHT and now != RIGHT else "unchanged")
    stopped = None
    if refused == REFUSALS[0] and not looked_at:
        # The comparison ended the question before the review was asked.
        stopped = ("right_yes" if asked else "wrong_yes", refused)
    elif refused and own is True:
        stopped = ("right_yes" if asked else "wrong_yes", refused)
    return grades, change, stopped


def report(truths, answers, details, looked, yes):
    """The counts over every case of the truth, and the ids behind each."""
    layers = {layer: Counter() for layer in LAYERS}
    changes, stops, ids = Counter(), Counter(), {}
    for name, truth in truths.items():
        grades, change, stopped = case(truth, answers.get(name), details.get(name), looked.get(name), yes)
        side = "true" if truth is not None else "false"
        for layer, grade in grades.items():
            layers[layer][f"{side}_{grade}"] += 1
            if grade == WRONG:
                ids.setdefault(f"{layer}_wrong", []).append(name)
        changes[change] += 1
        ids.setdefault(change, []).append(name)
        if stopped:
            key = "program_stopped_" + "_".join(stopped)
            stops[key] += 1
            ids.setdefault(key, []).append(name)
    return {"cases": len(truths), "true": sum(truth is not None for truth in truths.values()),
            "layers": {layer: dict(sorted(counts.items())) for layer, counts in layers.items()},
            "review_changes": dict(sorted(changes.items())), "program_stops": dict(sorted(stops.items()))}, ids


def seconds(details):
    """Seconds a review took, look and answers together: how many, the middle one and the longest."""
    took = sorted(sum(part.get("seconds") or 0 for part in (*(detail.get("looks") or ()), *(detail.get("reviews") or ())) if part)
                  for detail in details.values() if detail.get("looks"))
    return {"reviews": len(took), "median": took[len(took) // 2], "longest": took[-1]} if took else {"reviews": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path)
    parser.add_argument("--truth", type=Path, required=True)
    parser.add_argument("--kind", choices=tuple(YES), default="import-party")
    parser.add_argument("--cases", action="store_true", help="also the ids behind the counts")
    args = parser.parse_args()
    truths = {entry["id"]: entry["column"] for entry in lines(args.truth)}
    read = lambda name: {entry["id"]: entry for entry in lines(args.out / name)}
    details = read("details.jsonl")
    if strange := details.keys() - truths.keys():
        raise SystemExit(f"{len(strange)} cases of the run are not in the truth; nothing was counted")
    if any((detail.get("run") or {}).get("held_out") for detail in details.values()):
        print("a held-out run: these figures are for practice material only", file=sys.stderr)
    found, ids = report(truths, read("answers.jsonl"), details, read("looked.jsonl"), YES[args.kind])
    print(json.dumps({**found, "review_seconds": seconds(details), **({"ids": ids} if args.cases else {})}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
