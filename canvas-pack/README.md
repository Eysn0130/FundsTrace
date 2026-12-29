# 240 questions for the canvas assistant with the real model

Synthetic book `second` (22 payments) only. The questions were written by two writers who don't know the program.
`questions.json` has the questions and nothing else. The right answers are kept in another folder and are not needed here.

    python run_pack.py --repo <checkout at the named commit> --out <empty folder on the data disk>

- The environment is that of `tests/test_canvas_questions.py`: `FT_HARNESS_STAGE`, `FT_HARNESS_NODE`, `FT_LLAMA_SERVER`, `FT_QWEN_GGUF`, `FT_LLAMA_DEVICE` for the graphics start.
- Stop it whenever needed. The same command goes on where it stopped; finished answers are not asked again.
- Send back `answers.jsonl` and `commit.txt`. The program's date is fixed to 2026-12-29 because some questions say "this month".
