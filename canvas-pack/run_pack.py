"""Asks the real local model the 240 questions of questions.json over the synthetic book `second`.

    python run_pack.py --repo <checkout of the candidate> --out <folder for the answers> [--batch 20] [--only s27-001,s27-002]

Needs what tests/test_canvas_questions.py needs: FT_HARNESS_STAGE, FT_HARNESS_NODE, FT_LLAMA_SERVER, FT_QWEN_GGUF, and
FT_LLAMA_DEVICE for the graphics start. It can be stopped at any time and started again with the same command: questions that
have a finished answer are not asked again. It holds no right answers and says nothing about right or wrong."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
args = argparse.ArgumentParser()
args.add_argument("--repo", type=Path, required=True)
args.add_argument("--out", type=Path, required=True)
args.add_argument("--batch", type=int, default=20)
args.add_argument("--only", default="")
args.add_argument("--python", default=sys.executable)
args = args.parse_args()
args.out.mkdir(parents=True, exist_ok=True)
answers = args.out / "answers.jsonl"
for key in ("FT_HARNESS_STAGE", "FT_HARNESS_NODE", "FT_LLAMA_SERVER", "FT_QWEN_GGUF"):
    if not os.environ.get(key):
        sys.exit(f"{key} is not set")


def lines(path):
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if path.exists() else ():
        try:
            yield json.loads(line)
        except ValueError:
            pass  # Cut off when the run was stopped.


def finished():
    return {one["id"] for one in lines(answers) if (one.get("end") or {}).get("kind") == "completed"}


def collect():
    """Puts the answers of the last batches into the one file, also after a stop."""
    for part in sorted(args.out.glob("part-*.jsonl")):
        have = finished()
        with answers.open("a", encoding="utf-8") as kept:
            for one in lines(part):
                if one.get("id") and one["id"] not in have:
                    kept.write(json.dumps(one, ensure_ascii=False) + "\n")
        part.unlink()


commit = subprocess.run(["git", "-C", str(args.repo), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
stamp = args.out / "commit.txt"
if stamp.exists() and stamp.read_text().strip() != commit:
    sys.exit(f"The answers in {args.out} are of commit {stamp.read_text().strip()}, the checkout is {commit}. Use another folder.")
stamp.write_text(commit + "\n")
collect()
questions = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
only = set(filter(None, args.only.split(",")))
placed = args.repo / "tests" / "test_zz_canvas_pack.py"
shutil.copyfile(HERE / "test_canvas_pack.py", placed)
tries = {}
try:
    while waiting := [one for one in questions if (not only or one["id"] in only) and one["id"] not in finished() and tries.get(one["id"], 0) < 2]:
        batch = waiting[:args.batch]
        for one in batch:
            tries[one["id"]] = tries.get(one["id"], 0) + 1
        file, part = args.out / "batch.json", args.out / f"part-{len(finished()):03}-{batch[0]['id']}.jsonl"
        file.write_text(json.dumps(batch, ensure_ascii=False), encoding="utf-8")
        done = subprocess.run([args.python, "scripts/test.py", "-n", "0", "-q", "tests/test_zz_canvas_pack.py"], cwd=args.repo,
                              env={**os.environ, "FT_PACK_BATCH": str(file), "FT_QUESTIONS_REPORT": str(part)})
        collect()
        print(f"{len(finished())} of {len(questions)} answered (batch ended with {done.returncode})", flush=True)
finally:
    placed.unlink(missing_ok=True)
    collect()
left = [one["id"] for one in questions if one["id"] not in finished()]
print("All answered." if not left else f"Without a finished answer after two tries: {', '.join(left)}")
