"""How the review model's closing answer depends on the order and the names of the options. Practice material only.

    python review_compare.py TREE PRACTICE.json --set FOLDER --out FOLDER --runtime runtime.json [--forms shipped,rotated,lettered,open,openlettered]

The closing answer alone, without the look before it: a yes here is no yes of the program. Every form has the table's headings
in front, as the program asks it. FOLDER/questions.jsonl as for headings_compare.py.
  shipped   the program's own two orders (`heading_meaning.review_packet`)
  rotated   the same words, each option once in every place of the list
  lettered  the shipped two orders, the options called A, B, C ... instead of by their codes
  open      the shipped two orders; the review's last option ("cannot tell") says instead when a heading does not say it
  openlettered  both changes
OUT/answers.jsonl: {"id", "form", "orders": [[codes in the order shown]], "answers": [code or null], "failures", "seconds"}.
OUT/inputs.jsonl: every request and raw answer. No truth is read, no case is written.
"""
import argparse, json, os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import practice_inputs

LETTERS = "ABCDEFGH"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tree"); parser.add_argument("practice")
    for name in ("--set", "--out", "--runtime"): parser.add_argument(name, required=True)
    parser.add_argument("--forms", default="shipped,rotated,lettered,open,openlettered")
    args = parser.parse_args()
    practice_inputs.allowed(args.set, args.practice)
    tree, asked_set, out = Path(args.tree).resolve(), Path(args.set).resolve(), Path(args.out).resolve()
    config = json.loads(Path(args.runtime).read_text("utf-8"))
    os.environ.update(FUND_DATA_DIR=tempfile.mkdtemp(prefix="review-"), FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
    sys.path[:0] = [str(tree)]
    os.chdir(tree)
    from app.services import desktop_model_trial as native, model_runtime, official_review_gateway
    from app.services.decisions import heading_meaning as m, review
    out.mkdir(parents=True, exist_ok=True)
    kind, kept, path = m.OWN_NUMBER, practice_inputs.Kept(out / "inputs.jsonl"), out / "answers.jsonl"
    done = {(r["id"], r["form"]) for r in map(json.loads, path.read_text("utf-8").splitlines())} if path.exists() else set()

    def packets(form, question):
        """[(text, question, {shown name: label}, {shown name: code})] of one heading under one form."""
        table = question["table"], question["table"].index(question["heading"]) + 1
        both = [m.review_packet(kind, question["heading"], "every_row", order, table=table) for order in m.ORDERS]
        if form == "rotated":
            text, asked, options = both[0]
            codes = list(options)
            both = [(text, asked, {code: options[code] for code in codes[at:] + codes[:at]}) for at in range(len(codes))]
        if form.startswith("open"):
            both = [(text, asked, {**options, m.OPEN: practice_inputs.UNSAID_WORDS}) for text, asked, options in both]
        if form.endswith("lettered"):
            return [(text, asked, dict(zip(LETTERS, options.values())), dict(zip(LETTERS, options))) for text, asked, options in both]
        return [(text, asked, options, {code: code for code in options}) for text, asked, options in both]
    runtime = model_runtime.from_bootstrap(config)
    off = practice_inputs.watch(kept, native, official_review_gateway)
    try:
        for question in map(json.loads, (asked_set / "questions.jsonl").read_text("utf-8").splitlines()):
            for form in args.forms.split(","):
                if (question["id"], form) in done: continue
                kept.begin(question["id"], form)
                began, answers, failures, shown = time.monotonic(), [], [], packets(form, question)
                for text, asked, options, codes in shown:
                    with runtime.lease(("qwen35-9b",)) as provider:
                        if not review.ready(provider):
                            raise SystemExit("the review host is not ready: nothing more was run")
                        try:
                            answers.append(codes.get(review.choice(provider, text, asked, options))); failures.append(None)
                        except review._Unserved as failure:
                            answers.append(None); failures.append(failure.args[0])
                with open(path, "a", encoding="utf-8", newline="\n") as file:
                    file.write(json.dumps({"id": question["id"], "form": form, "orders": [list(codes.values()) for *_, codes in shown], "answers": answers,
                                           "failures": failures, "seconds": round(time.monotonic() - began, 1)}, ensure_ascii=False) + "\n")
                print(question["id"], form, answers, flush=True)
    finally:
        off(); runtime.close()


if __name__ == "__main__":
    main()
