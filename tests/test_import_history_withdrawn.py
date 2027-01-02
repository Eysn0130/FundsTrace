"""The import history says which finished import no longer counts. Synthetic statements only."""
from test_automatic_table_import import preview
from test_folder_evidence import complete


def test_a_withdrawn_import_is_marked_and_the_other_is_not(client, make_case):
    case = make_case()
    done = {}
    for name, number in (("first", "6222000000000018"), ("second", "6222000000000026")):
        lines = ["交易时间,本方账号,本方户名,收付标志,交易金额,账户余额,对方账号,对方户名,摘要"]
        lines += [f"2026-03-0{day} 10:00:00,{number},林合成,收入,{day}00.00,{total}.00,6222000000000034,周测试,货款" for day, total in ((1, 100), (2, 300))]
        done[name] = complete(client, case, preview(client, case, "\n".join(lines).encode()), ready=True)
    client.delete(f"/api/batches/{done['first']['result']['batch_id']}", params={"case_id": case}).raise_for_status()
    items = {item["import_id"]: item for item in client.get(f"/api/v1/cases/{case}/imports").raise_for_status().json()["items"]}
    assert items[done["first"]["import_id"]]["withdrawn"] is True
    assert "withdrawn" not in items[done["second"]["import_id"]]
