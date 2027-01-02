"""The preview, one file, a ZIP and the stored case name the same own account (2026-12-29). All values are invented."""
import csv
import io

import pytest

from test_folder_evidence import archive, complete

ACCOUNT, CARD, PEER = "6200990000000001", "6200880000000000001", "6000990000000000011"


def table(heads, *own):
    text = io.StringIO()
    csv.writer(text).writerows([[*heads, "交易时间", "交易金额", "收付标志", "交易对手账卡号"],
                                *([*own, f"2026-07-0{day} 10:00:00", f"{day}.01", way, PEER] for day, way in enumerate("进出进", 1))])
    return text.getvalue().encode()


@pytest.mark.parametrize("heads, own, expected", [
    (["交易账号", "交易卡号"], ["SYN-A", "SYN-C1"], "SYN-A"), (["交易账号", "交易卡号"], [ACCOUNT, CARD], ACCOUNT),
    (["交易卡号", "交易账号"], [CARD, ACCOUNT], ACCOUNT), (["交易账号", "交易卡号"], ["", CARD], CARD), (["交易账号", "交易卡号"], [ACCOUNT, ""], ACCOUNT),
    (["交易账号", "交易卡号"], ["-", CARD], CARD), (["本方账号", "本方卡号"], ["SYN-A", "SYN-C1"], "SYN-A"), (["本方账号", "本方卡号"], ["虚构甲", CARD], CARD), (["本方账号", "本方卡号"], ["Anne-Marie", CARD], CARD),
    (["账户", "卡号"], ["虚构本方公司", CARD], CARD), (["账户", "卡号"], [ACCOUNT, CARD], ACCOUNT)])
def test_every_way_in_names_the_same_own_account(client, database, make_case, heads, own, expected):
    payload, named = table(heads, *own), {}
    for way, name, raw in (("file", "a.csv", payload), ("package", "a.zip", archive([("a.csv", payload)]))):
        cid = make_case("Synthetic own account " + way)
        response = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, raw)})
        assert response.status_code == 200, response.text
        view = response.json()
        named[way + " preview"] = {row["self_account"] for row in view["preview"]} | {item["account"] for item in view["self_accounts_in_file"]}
        job = complete(client, cid, view)
        assert job["stage"] == "done" and job["result"]["ok"] == 3, job
        with database._lock:
            named[way] = {number for payer, payee in database.con().execute(
                "select payer_account, payee_account from flows where case_id=?", [cid]).fetchall() for number in (payer, payee) if number != PEER}
    assert named == dict.fromkeys(named, {expected})
