"""Two original ledger observations are not a duplicate or a mirror decision."""
import pytest

from test_archive_profile_upgrade import COLUMNS
from test_cross_source_support import csv_carrier, funds, posting
from test_feedback31_reference import payload, row
from test_folder_evidence import archive
from test_source_ledger import add_source


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("serial_pad,account_pad", [("", ""), ("\t", ""), ("", " "), (" ", "\t")])
def test_an_unrelated_voucher_does_not_veto_two_stated_ledger_serials(
        client, database, make_case, reverse, serial_pad, account_pad):
    cid = make_case()
    entries = [("one", "000810", "000820", "SY N-87", "支", "43.44"),
               ("two", "000820", "000810", "SY N-34", "收", "19.01")]
    files = []
    for name, own, peer, number, mark, balance in entries:
        value = row(交易账号=own, 交易卡号="", 交易对手账卡号=peer + account_pad,
                    收付标志=mark, 交易流水号=number + serial_pad,
                    凭证号=peer if name == "two" else "", 交易金额="13.44", 交易余额=balance)
        files.append((name + ".csv", payload([value], COLUMNS)))
    add_source(client, cid, archive(files[::-1] if reverse else files), "opposite.zip")
    actual = database.q_raw("""select r.member_path,r.disposition,f.self_account,f.trade_no,f.balance
        from import_records r left join flow_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        and s.source_row=r.record_no left join flows f on f.case_id=r.case_id and f.id=s.flow_id
        where r.case_id=? order by r.member_path""", [cid])
    assert [(r["member_path"], r["disposition"], r["self_account"], r["trade_no"], str(r["balance"]))
            for r in actual] == [(name + ".csv", "imported", own, number, balance)
                                 for name, own, _, number, _, balance in entries]


@pytest.mark.parametrize("pad", ["", "\t"])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("note,expected", [
    ("SYN-34219仅用于查询前笔，不是本笔流水号", "24.60"),
    ("其他记录", "38.04"),
])
def test_different_serials_cannot_override_a_citation(client, make_case, note, expected, reverse, pad):
    cid = make_case()
    def debit(number):
        return posting(number, "2032-06-07 09:00:00", "13.44", "支", counter="000820",
                       本方卡号="", 交易余额="43.44")

    later = posting("PUBLIC-4", "2032-06-07 09:12:03", "11.16", "支", counter="10004", 本方卡号="", 备注=note)
    files = [("one.csv", csv_carrier([debit("SYN-87122")])[1]),
             ("two.csv", csv_carrier([debit("SYN-34219" + pad), later])[1])]
    for i, member in enumerate(files[::-1] if reverse else files):
        _, job = add_source(client, cid, archive([member]), f"separate-{i}.zip")
    count = 2 if expected == "24.60" else 3
    assert funds(client, cid) == (count, [{"currency": "CNY", "amount": expected}])
    assert job["result"]["table_summary"]["reason_counts"].get("conflicting_field", 0) == 3 - count
