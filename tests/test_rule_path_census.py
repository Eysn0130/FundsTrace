"""逐路径清点脚本：反例怎样造、放行怎样计、剩余题怎样交给模型。"""
import importlib.util
import json
from pathlib import Path
import random

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _script(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


census, probe = _script("rule_path_census"), _script("model_portability_probe")


def _book(path, clock="时刻", currency="原币币种", extra=""):
    rng, balance = random.Random(5), 900000
    rows = [f"交易日期,{clock},本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,账户余额,{currency},柜员号{extra and ',' + extra}"]
    for n in range(24):
        cents, out = rng.randint(100, 9000), n % 3 == 0
        balance += -cents if out else cents
        rows.append(f"2026-01-{n + 1:02d},{8 + n % 9:02d}:{n + 10}:05,6222000011112222333,合成甲,62{rng.randint(10**16, 10**17 - 1)},"
                    f"合成乙,{'出' if out else '进'},{cents / 100:.2f},{balance / 100:.2f},人民币,A{n % 3}{extra and ',往来款'}")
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
        assert row["wrong_columns"] >= 6 and row["capped"] == 5 and row["missing"] == 295
    # 表里自己待认的两列都由核证认出，没有剩给模型的题。
    assert report["asked"] == {"columns": 2, "verified:time_part": 1, "verified:currency": 1}
    assert found.remaining == [] and all("合成" not in json.dumps(row) for row in found.passed)


def test_a_wrong_column_that_passes_is_counted_with_its_place_only(client, tmp_path, monkeypatch):
    from app.services.decisions import claims, import_assessed

    monkeypatch.setattr(import_assessed, "verify", lambda _region, field, column, _profile: claims.Verified(
        "supported" if (field, column) == ("currency", 6) else "refuted", import_assessed.CLAIM))
    found = census.Census()
    census.look(found, client, 3, _book(tmp_path / "合成二.csv", currency="币种"))
    assert found.report()["paths"]["currency"]["wrong_supported"] == 1
    assert found.passed == [{"file": 3, "member": 1, "header_row": 1, "field": "currency", "column": 6}]
    # 没有一条核证成立时，时刻列留给模型，题面含原格，只写进本机文件。
    [question] = found.remaining
    assert found.natural["remaining"] == 1 and set(question["packet"]["questions"]["choice"]["criteria"]) >= {"time_part", "NONE"}


def test_the_models_part_counts_agreement_and_the_measured_lead():
    questions = [{"id": key} for key in "abcd"]
    vote = lambda choice, confidence=.9: {"choice": choice, "confidence": confidence}
    first = {"a": vote("currency"), "b": vote("currency"), "c": vote("NONE"), "d": vote("summary", .6)}
    review = {key: {"verdict": {"choice": choice}, "lead": lead} for key, choice, lead in (
        ("a", "currency", 3.0), ("b", "currency", 1.2), ("c", "NONE", 5.0), ("d", "summary", 4.0))}
    counted = census.judged(questions, [first, first, review], {"a": "currency", "b": "summary", "c": "currency", "d": "summary"})
    assert counted["answered"] == counted["three_agree"] == 4
    assert (counted["three_agree_sure"], counted["three_agree_sure:right"], counted["three_agree_sure:wrong"]) == (2, 1, 1)
    assert counted["three_agree_sure:none"] == 1 and counted["review_sure"] == 3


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
