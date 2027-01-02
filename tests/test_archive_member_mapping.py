"""Columns chosen again for one file of an archive are read by that file alone, and shown before anything is booked.
Synthetic originals only."""
import io
import json
import zipfile

import pytest

from app import db
from app.services import import_ready_evidence
from app.services.decisions import import_queue
from test_automatic_table_import import preview
from test_direction_values import reread
from test_folder_evidence import complete
from test_reselect_unread_column import as_xlsx

HEAD = ["交易时间", "本方账号", "本方户名", "标记", "交易金额", "账户余额", "对方账号", "对方户名", "摘要"]
FIRST, SECOND = "6200000000000961", "6200000000000962"


def book(account, rows, head=HEAD):
    return [head, *([time, account, "合成甲", mark, amount, balance, "6200000000000970", "合成对手", "合成"]
                    for time, mark, amount, balance in rows)]


A = book(FIRST, [("2026-11-01 10:00:00", "红", "1000.00", "51000.00"), ("2026-11-02 10:00:00", "蓝", "1100.00", "49900.00")])
B = book(SECOND, [("2026-11-03 10:00:00", "红", "300.00", "7000.00"), ("2026-11-04 10:00:00", "蓝", "200.00", "6800.00")])


def text(rows):
    return ("\ufeff" + "".join(",".join(row) + "\n" for row in rows)).encode()


def package(**members):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as packed:
        for name, rows in members.items():
            packed.writestr(name.replace("_", "."), as_xlsx(rows)[1] if name.endswith("_xlsx") else text(rows))
    return data.getvalue()


def documents(view):
    return {document["member_path"]: document for document in view["table_summary"]["documents"]}


def chosen(view, member, **fields):
    document = documents(view)[member]
    return [{"member_path": member, "mode": document["mode"] or view["mode"], "mapping": {**document["mapping"], **fields}}]


def words(member):
    return [{"member_path": member, "header_row": 1, "column": 4, "values": {"红": "in", "蓝": "out"}}]


def booked(case):
    rows = db.q_raw("select payer_account,payee_account,amount,trade_time from flows where case_id=? order by trade_time", [case])
    return [(str(row["trade_time"])[:10], FIRST in (row["payer_account"], row["payee_account"]),
             row["payee_account"] in (FIRST, SECOND), f"{row['amount']:.2f}") for row in rows]


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_a_direction_column_chosen_for_one_file_leaves_the_other_file_alone(client, make_case, kind):
    case = make_case()
    view = preview(client, case, package(**{f"甲_{kind}": A, f"乙_{kind}": B}), "合成.zip")
    first, second = documents(view)
    answer = reread(client, case, view, member_mappings=chosen(view, first, direction="标记"))
    assert answer.status_code == 200, answer.text
    again = answer.json()
    # Shown, not booked.
    assert again["automatic"] is False and not db.q_raw("select 1 from flows where case_id=?", [case])
    assert documents(again)[first]["mapping"]["direction"] == "标记"
    assert documents(again)[second] == documents(view)[second]
    assert again["table_summary"]["accepted"] == 2

    last = reread(client, case, again, direction_values=words(first)).raise_for_status().json()
    # The choice stays without being sent again.
    assert documents(last)[first]["mapping"]["direction"] == "标记"
    assert complete(client, case, last, ready=True)["stage"] == "done"
    assert booked(case) == [("2026-11-01", True, True, "1000.00"), ("2026-11-02", True, False, "1100.00"),
                            ("2026-11-04", False, False, "200.00")]


def test_an_amount_column_no_rule_reads_is_counted_once_chosen(client, make_case):
    case, head = make_case(), ["动账数目" if name == "交易金额" else "收付标志" if name == "标记" else name for name in HEAD]
    strange = book(FIRST, [("2026-11-01 10:00:00", "收", "1000.00", "51000.00"), ("2026-11-02 10:00:00", "付", "1100.00", "49900.00")], head)
    view = preview(client, case, package(甲_csv=strange, 乙_csv=B), "合成.zip")
    assert view["table_summary"]["accepted"] == 1
    again = reread(client, case, view, member_mappings=chosen(view, "甲.csv", amount="动账数目")).raise_for_status().json()
    assert again["table_summary"]["accepted"] == 3
    assert complete(client, case, again, ready=True)["stage"] == "done"
    assert [row[3] for row in booked(case)] == ["1000.00", "1100.00", "200.00"]


def test_a_recognised_column_can_be_taken_out_and_the_choice_withdrawn(client, make_case):
    case = make_case()
    view = preview(client, case, package(甲_csv=A, 乙_csv=B), "合成.zip")
    [choice] = chosen(view, "甲.csv", counter_name="摘要")
    del choice["mapping"]["summary"]
    again = reread(client, case, view, member_mappings=[choice]).raise_for_status().json()
    names = {row["source_member"]: row["payee_name"] for row in again["preview"]}
    assert names == {"甲.csv": "合成", "乙.csv": "合成对手"}
    back = reread(client, case, again, member_mappings=[{**choice, "mapping": None}]).raise_for_status().json()
    assert documents(back) == documents(view) and back["preview"] == view["preview"]


def test_a_file_whose_columns_the_user_chose_is_not_asked_about_again(client, make_case):
    """Also a later file of a long archive, which the preview shows no row of and lists among the further regions."""
    case, head = make_case(), [*HEAD, "说明栏"]
    files = {f"件{number:02d}_csv": [head, *([*row, "合成说明"] for row in book(FIRST, [
        (f"2026-11-{number + 1:02d} 10:{minute:02d}:00", "红", f"{number * 100 + minute + 1}.00", "51000.00")
        for minute in range(40)])[1:])] for number in range(12)}
    view = preview(client, case, package(**files), "合成.zip")

    def asked(view):
        layout = import_queue._layout(case, view["import_id"], view)
        return layout[1], {key[0] for key, *_ in layout[6]}, {key[0] for key in layout[4]}

    manifest, before, _regions = asked(view)
    sampled, later = "件00.csv", "件11.csv"
    further = {entry["scope"]["member_path"] for entry in manifest[import_ready_evidence.FURTHER]}
    assert later in further and sampled not in further and before == {f"件{number:02d}.csv" for number in range(12)}
    for member, left in ((later, before - {later}), (sampled, before - {later, sampled})):
        # The direction stays open in the chosen file, so without the choice it would be asked.
        view = reread(client, case, view, member_mappings=chosen(view, member, channel="说明栏")).raise_for_status().json()
        _manifest, now, regions = asked(view)
        assert now == left and member not in regions


@pytest.mark.parametrize("change", [{"direction": "没有这一列"}, {"trade_no": "摘要"}, {"没有这一项": "标记"}])
def test_a_choice_that_cannot_be_read_is_refused_and_no_file_is_dropped(client, make_case, change):
    case = make_case()
    view = preview(client, case, package(甲_csv=A, 乙_csv=B), "合成.zip")
    refused = reread(client, case, view, member_mappings=chosen(view, "甲.csv", **change))
    assert refused.status_code == 422, refused.text
    same = reread(client, case, view).raise_for_status().json()
    assert documents(same) == documents(view)


def test_a_choice_for_a_file_the_archive_does_not_hold_is_refused(client, make_case):
    case = make_case()
    view = preview(client, case, package(甲_csv=A, 乙_csv=B), "合成.zip")
    [choice] = chosen(view, "甲.csv", direction="标记")
    assert reread(client, case, view, member_mappings=[{**choice, "member_path": "丙.csv"}]).status_code == 422


def test_a_single_file_takes_its_columns_as_before(client, make_case):
    case = make_case()
    view = preview(client, case, text(A), "甲.csv")
    member = view["table_summary"]["documents"][0]["member_path"]
    assert reread(client, case, view, member_mappings=chosen(view, member, direction="标记")).status_code == 409
    again = reread(client, case, view, mapping={**view["mapping"], "direction": "标记"})
    assert again.status_code == 200, again.text
