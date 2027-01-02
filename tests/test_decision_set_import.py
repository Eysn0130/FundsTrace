"""Real import queue and decision readback with generated tables and in-process scripted replies."""
from hashlib import sha256
import json

import pytest

from app import db
from app.services import model_runtime
from app.services.decisions import heading_meaning
from app.services.desktop_model_trial import Stated
from scripts import decision_set_run as runner, review_contribution as practice
from test_import_party_second_book import HEAD, MADE, OWN, account, reviewer, table  # noqa: F401
from test_product_card_queue import Local


@pytest.mark.parametrize("held,corrected,sure", [(False, False, .95), (True, False, .95), (True, True, .6), (True, True, .95)],
                         ids=["practice", "keeper", "keeper-offer-only", "keeper-offer-only-agreed"])
def test_the_runner_records_a_verified_offer_without_booking_the_target(client, monkeypatch, tmp_path, reviewer, held, corrected, sure):  # noqa: F811
    # A yes on a basis that was corrected is only offered: the case is answered, and the program gives no column.
    reviewer["came_back"] = ("basis_added",) if corrected else ()
    taken = 4 if held and not corrected else None
    root, out = tmp_path / "set", tmp_path / "out"
    case = root / "cases" / "a"
    case.mkdir(parents=True)
    files = []
    for party in range(3):
        name = f"book{party}.csv"
        files.append(name)
        rows = [f"{at},{account(to)},合成{to},{OWN},合成甲,进,{amount},CNY,{serial},转账\n"
                for at, to, amount, serial in MADE if to == party]
        (case / name).write_bytes((HEAD.format("对方账号", "") + "".join(rows)).encode())
    (case / "own.csv").write_bytes(table(MADE))
    question = {"id": "a", "first": files, "table": "own.csv"}
    (root / "questions.jsonl").write_text(json.dumps(question) + "\n")
    (root / "seal.json").write_text(json.dumps({p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest()
                                                  for p in (root / "questions.jsonl", *case.iterdir())}))
    config = tmp_path / "runtime.json"
    config.write_text(json.dumps({"weights": {"d3": {"sha256": "1" * 64}}}))
    runtime = Local()
    runtime.status = lambda: {"state": "ready", "review": {"state": "ready"}}
    runtime.facts = lambda: {"backend": "cpu"}
    runtime.close = lambda: None

    def choose(tag, material, question, options):
        choice = "PARTY" if "PARTY" in options else "NONE"
        return Stated(choice, sure if choice == "PARTY" else .95, {code: .97 if code == choice else .001 for code in options})

    runtime.single_choice = choose
    monkeypatch.setattr(model_runtime, "from_bootstrap", lambda _: runtime)
    monkeypatch.setattr(heading_meaning, "HELD_OUT", held)
    monkeypatch.setattr("sys.argv", ["decision_set_run.py", "import-party", "--set", str(root), "--out", str(out),
                                    "--runtime", str(config), *(["--held-out", "--start", "cpu", "--timeout", "7200"] if held else [])])
    if held:
        runner.main()
        assert runner.uncountable(out) == {}
    else:
        with pytest.raises(SystemExit) as stopped:
            runner.main()
        assert stopped.value.code == 3
    [answer] = runner._lines(out / "answers.jsonl")
    [detail] = runner._lines(out / "details.jsonl")
    assert [row["column"] for row in detail["decisions"] if row["field"] == "counter_account"] == [4]
    assert detail["import_evidence"] == {"readback": True, "verified_column": None if corrected else 4, "rule_column": None,
                                         "keeper_only": held and not corrected, "automatic_adoption": None, "confirmation": None,
                                         "booking": None, "withdrawal": None}
    assert answer["column"] == taken
    assert runner._lines(out / "reviewed.jsonl") == ([answer] if taken else [])
    assert not corrected or detail["review_path"] == {"accepts": False, "reasons": ["offer_only"], "said_no": False}
    assert sorted(row["filename"] for row in db.q_raw("select filename from import_sources")) == files
    if not held:
        report, _ = practice.report({"a": 4}, {"a": answer}, {"a": detail}, {})
        assert report["proposals"] == {"right": 1} and report["layers"]["whole"] == {"true_open": 1}
