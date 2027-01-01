"""逐路径清点脚本：反例怎样造、放行怎样计、剩余题怎样交给模型。"""
import importlib.util
import json
from pathlib import Path
import random

import pytest

from app import table_import

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _script(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


census, probe = _script("rule_path_census"), _script("model_portability_probe")


def _book(path, clock="本笔时刻", currency="资金币别", extra=""):
    rng, balance = random.Random(5), 900000
    rows = [f"交易日期,{clock},本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,账户余额,{currency},柜员号{extra and ',' + extra}"]
    for n in range(24):
        cents, out = rng.randint(100, 9000), n % 3 == 0
        balance += -cents if out else cents
        rows.append(f"2026-01-{n // 2 + 1:02d},{8 + n % 2:02d}:{n + 10}:05,6222000011112222333,合成甲,62{rng.randint(10**16, 10**17 - 1)},"
                    f"合成乙,{'出' if out else '进'},{cents / 100:.2f},{balance / 100:.2f},人民币,A202601{n // 2 + 1:02d}{n % 3}{extra and ',往来款'}")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def test_every_wrong_column_of_a_real_layout_is_fed_and_the_open_ones_are_told(client, tmp_path):
    found = census.Census()
    census.look(found, client, 1, _book(tmp_path / "合成一.csv"))
    report = found.report()
    assert report["files"] == {"read": 1}
    for field in ("amount", "trade_time", "balance"):
        row = report["paths"][field]
        assert (row["true_columns"], row["true_supported"], row["wrong_supported"]) == (1, 1, 0)
        assert row["wrong_columns"] >= 6 and row["capped"] == 5
        # 装得下的才算近似反例，还差几道按它算。
        assert row["near_columns"] < row["wrong_columns"] and row["missing"] == 300 - row["near_capped"]
    # 币种列每行都读得出人民币，不必再问；时间列由核证认出，没有剩给模型的题。
    assert report["asked"] == {"columns": 1, "verified:time_part": 1}
    assert found.remaining == [] and all("合成" not in json.dumps(row) for row in found.passed)


def test_a_currency_the_rows_do_not_settle_is_still_asked_about_and_verified(client, tmp_path):
    book = _book(tmp_path / "合成外币.csv")
    book.write_text(book.read_text(encoding="utf-8").replace("人民币", "美元"), encoding="utf-8")
    found = census.Census()
    census.look(found, client, 1, book)
    assert found.report()["asked"] == {"columns": 2, "verified:time_part": 1, "verified:currency": 1}
    assert found.remaining == []


def test_a_wrong_column_that_passes_is_counted_with_its_place_only(client, tmp_path, monkeypatch):
    from app.services.decisions import claims, import_assessed

    monkeypatch.setattr(import_assessed, "verify", lambda _region, field, column, _profile: claims.Verified(
        "supported" if (field, column) == ("currency", 6) else "refuted", import_assessed.CLAIM))
    found = census.Census()
    census.look(found, client, 3, _book(tmp_path / "合成二.csv", currency="币种"))
    assert found.report()["paths"]["currency"]["wrong_supported"] == 1
    assert found.passed == [{"file": 3, "member": 1, "header_row": 1, "field": "currency", "column": 6}]
    # 没有一条核证成立时，本笔时刻列留给模型，题面含原格，只写进本机文件。
    [question] = found.remaining
    assert found.natural["remaining"] == 1 and set(question["packet"]["questions"]["choice"]["criteria"]) >= {"time_part", "NONE"}


def test_a_real_table_with_an_unknown_heading_is_opened_and_asked_with_its_truth(client, tmp_path):
    import zipfile

    import openpyxl

    book = _book(tmp_path / "合成三.csv")
    book.write_text(book.read_text(encoding="utf-8").replace("柜员号", "交易流水号"), encoding="utf-8")
    workbook = openpyxl.Workbook()
    for line in book.read_text(encoding="utf-8").splitlines():
        workbook.active.append(line.split(","))
    workbook.save(tmp_path / "合成三.xlsx")
    packed = tmp_path / "合成三.zip"
    with zipfile.ZipFile(packed, "w") as archive:
        archive.write(book, "明细.csv")
    found = census.Census()
    for number, path in enumerate((book, tmp_path / "合成三.xlsx", packed), 1):
        census.look(found, client, number, path, rename=True)
    renamed = found.report()["renamed"]
    # 金额不再单凭余额认定，照题作答并由余额旁证（2026-12-28 裁决）；日期照题作答，由流水号里写着的同一天旁证。压缩包不改写。日期与时刻分成两列的，日期列仍是唯一的一列。
    assert renamed["amount"] == {"tables": 2, "not_reworded": 1, "opened": 2, "read_by_rule": 0, "true_asked": 2, "true_proved": 2}
    assert (renamed["trade_time"]["read_by_rule"], renamed["trade_time"]["true_proved"]) == (0, 2)
    assert {row["truth"] for row in found.truth.values()} == {"amount", "trade_time"}
    assert {row["id"] for row in found.unfamiliar} == found.truth.keys()
    votes = {row["id"]: {"choice": found.truth[row["id"]]["truth"], "confidence": .9} for row in found.unfamiliar}
    review = {key: {"verdict": vote, "lead": 3.0} for key, vote in votes.items()}
    counted = census.judged(found.unfamiliar, [votes, votes, review], found.truth)
    assert counted["three_agree_sure:written_right"] == 4 and "three_agree_sure:written_wrong" not in counted


def test_why_a_real_column_was_missed_and_a_file_was_not_read_is_told_in_codes(client, tmp_path):
    text = _book(tmp_path / "合成四.csv").read_text(encoding="utf-8").splitlines()
    broken = tmp_path / "合成五.csv"
    broken.write_text("\n".join(text[:9] + text[12:]) + "\n", encoding="utf-8")
    beside = _book(tmp_path / "合成六.csv", extra="往来日")
    # 另一列写着同样的日子，表头又没写明是什么，两列分不开。
    beside.write_text("\n".join(line.replace("往来款", line[:10]) for line in beside.read_text(encoding="utf-8").splitlines()) + "\n",
                      encoding="utf-8")
    other = tmp_path / "合成七.csv"
    other.write_text("合同编号,乙方\nA1,某公司\n", encoding="utf-8")
    found = census.Census()
    for number, path in enumerate((broken, beside, other), 1):
        census.look(found, client, number, path)
    report = found.report()
    assert report["missed"]["amount"] == {"assessed_chain_broken": 1}
    assert report["missed"]["trade_time"] == {"beside:unfamiliar": 1}
    assert report["files"]["not_a_table"] == 1 and set(report["unread"]) <= {"unknown_table", "csv_physical_source_only", "no_summary"}


def test_the_models_part_counts_agreement_and_the_measured_lead():
    questions = [{"id": key} for key in "abcd"]
    vote = lambda choice, confidence=.9: {"choice": choice, "confidence": confidence}
    first = {"a": vote("currency"), "b": vote("currency"), "c": vote("NONE"), "d": vote("summary", .6)}
    review = {key: {"verdict": {"choice": choice}, "lead": lead} for key, choice, lead in (
        ("a", "currency", 3.0), ("b", "currency", 1.2), ("c", "NONE", 5.0), ("d", "summary", 4.0))}
    truth = {"a": {"truth": "currency", "proved": ["currency"]}, "b": "summary", "c": "currency", "d": {"truth": "summary", "proved": ["summary"]}}
    counted = census.judged(questions, [first, first, review], truth)
    assert counted["answered"] == 4
    assert (counted["three_agree_sure"], counted["three_agree_sure:right"], counted["three_agree_sure:wrong"]) == (2, 1, 1)
    assert counted["three_agree_sure:none"] == 1 and counted["review_sure"] == 3
    # d 的两首把握不足，听复核；b 的两首过线，不复核，答错但核证不认，写不回去。
    assert (counted["estimate"], counted["estimate:right"], counted["estimate:wrong"], counted["estimate:written_right"]) == (4, 2, 2, 2)
    assert "estimate:written_wrong" not in counted
    # 选项倒过来再问一遍：换了选项的不算；两序都领先 1.0 就算，不必单序 2.0。
    turned = review | {"b": {"verdict": {"choice": "currency"}, "lead": 1.1}, "d": {"verdict": {"choice": "channel"}, "lead": 4.0}}
    counted = census.judged(questions, [first, first, review, turned], truth)
    assert (counted["review_sure"], counted["estimate"]) == (3, 3)


def _step(token, logprob, *others):
    return {"token": token, "logprob": logprob, "top_logprobs": [
        {"token": token, "logprob": logprob}, *({"token": word, "logprob": value} for word, value in others)]}


@pytest.mark.parametrize("closing, lead", [('",', 1.5), ('"', 1.5)])
def test_the_lead_is_read_on_the_tokens_that_spell_the_option(closing, lead):
    rest = ' "confidence": 0.9}' if closing == '",' else ', "confidence": 0.9}'
    steps = [_step('{"choice": "', -.1, ("{", -.2)), _step("cur", -.2, ("sum", -1.7)),
             _step("rency", -.0, ("sor", -9.0)), _step(closing, -.1, ('"\n', -.3), ("_x", -4.0)), _step(rest, -.1, ("}", -.1))]
    assert probe._lead("".join(step["token"] for step in steps), steps) == pytest.approx(lead)
    assert probe._lead('{"choice": "currency"}', steps) is None


def test_a_column_only_an_answer_may_enter_is_no_failure_of_a_rule():
    from app.services.decisions import import_assessed, import_queue
    from test_import_assessed import HEAD, PROFILE, clocked, day, region, serial

    # The posting's time is decided; its numbers carry the day of a second column whose heading nobody can read.
    rows = [[clocked(i), "SYN-A", "贷", "10.00", f"{110 + i * 10}.00", "货款", serial()(i), f"{day(i)} 23:{i:02d}:00"] for i in range(12)]
    table = region(rows, [*HEAD, "流水号", "经办时间"], asked=set())
    table = table._replace(decided={**table.decided, 7: "trade_no"})
    found = census.Census()
    found.region("合成", table, lambda reg, field, column: import_assessed.verify(reg, field, column, PROFILE), table_import._MODEL_COVERS,
                 lambda heading: import_queue._open_uses(heading, PROFILE), {"file": 1},
                 lambda reg, field, column: import_assessed._carries(field, column, reg, PROFILE))
    counted = found.report()["paths"]["trade_time"]
    assert counted["by_given_heading"] and not counted.get("wrong_supported") and not found.passed
