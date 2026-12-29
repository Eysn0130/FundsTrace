"""One change at a time to the own-number heading question: the first models' answers under each form. Practice material only.

    python headings_compare.py TREE PRACTICE.json --set FOLDER --out FOLDER --runtime runtime.json [--forms shipped,table,open,opentable]

FOLDER/questions.jsonl: {"id", "heading", "table": [headings]}. Forms:
  shipped  the program's own question (`heading_meaning.packet`), as built by the tree
  table    the same question, options and wording; the table's other headings are added to the material as quoted data
  open     the shipped question with one more option: the heading does not say whether it is this account's own number
  opentable  both changes
Each heading is asked in both option orders under each form. OUT/inputs.jsonl holds every request and raw answer
(practice_inputs.Kept), OUT/readings.jsonl per heading and form the readings and whether the form's lines would send it to the
review. It reads no truth. It writes to no case; its data folder is a temporary one.
"""
import argparse, json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import practice_inputs


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tree"); parser.add_argument("practice")
    for name in ("--set", "--out", "--runtime"): parser.add_argument(name, required=True)
    parser.add_argument("--forms", default="shipped,table,open,opentable")
    args = parser.parse_args()
    practice_inputs.allowed(args.set, args.practice)
    tree = Path(args.tree).resolve()
    data = tempfile.mkdtemp(prefix="headings-")
    os.environ.update(FUND_DATA_DIR=data, FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
    sys.path[:0] = [str(tree)]
    os.chdir(tree)
    from app.services import desktop_model_trial as native, model_runtime, official_review_gateway
    from app.services.decisions import heading_meaning as m, shown_text
    out = Path(args.out).resolve(); out.mkdir(parents=True, exist_ok=True)
    kind = m.OWN_NUMBER
    wider = kind._replace(meanings={**kind.meanings, practice_inputs.UNSAID: practice_inputs.UNSAID_WORDS})
    kept = practice_inputs.Kept(out / "inputs.jsonl")
    config = json.loads(Path(args.runtime).read_text("utf-8")); config.pop("review", None)
    runtime = model_runtime.from_bootstrap(config)
    done = {(r["id"], r["form"]) for r in map(json.loads, (out / "readings.jsonl").read_text("utf-8").splitlines())} if (out / "readings.jsonl").exists() else set()

    def kind_of(form):
        return wider if form.startswith("open") else kind

    def packet(form, question, order):
        kind = kind_of(form)
        material, asked, options = m.packet(kind, question["heading"], "every_row", order)
        if form.endswith("table"):
            others = [shown_text.as_data(h, options=(*kind.meanings, *kind.meanings.values()), limit=m.HEADING_CHARS).text for h in question["table"] if h != question["heading"]]
            material += "\n同一张表的其他表头：" + "、".join(others) + "。"
        return material, asked, options
    off = practice_inputs.watch(kept, native, official_review_gateway)
    try:
        for question in map(json.loads, (Path(args.set) / "questions.jsonl").read_text("utf-8").splitlines()):
            for form in args.forms.split(","):
                if (question["id"], form) in done: continue
                kept.begin(question["id"], form)
                with runtime.lease(("d1-2b", "d3-nano")) as provider:
                    answers = [native.first_answers(provider, *packet(form, question, order), None) for order in m.ORDERS]
                readings = {tag: m.reading(kind_of(form), *(a[tag] for a in answers)) for tag in answers[0]}
                plans = {name: m.outcome(kind_of(form), readings, **setting) for name, setting in (("product", m.product()), ("held_out", m.held_out()))}
                with open(out / "readings.jsonl", "a", encoding="utf-8") as file:
                    file.write(json.dumps({"id": question["id"], "form": form, "readings": {t: [None if v in (float("inf"), float("-inf")) else v for v in r] for t, r in readings.items()},
                                           "review": {n: not p.unsupported and not p.against for n, p in plans.items()}}, ensure_ascii=False) + "\n")
                print(question["id"], form, flush=True)
    finally:
        off(); runtime.close()


if __name__ == "__main__":
    main()
