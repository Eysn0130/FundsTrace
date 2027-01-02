"""A column heading is judged once for a table, never again for each of its rows."""
import io
import zipfile

from app import table_amount_sign, table_archive

HEAD = "交易时间,交易流水号,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,账户余额,摘要,冲正标志"


def plan(rows):
    lines = [f"2026-01-{number % 28 + 1:02d} 10:00:{number % 60:02d},S{number:05d},6222000000000001,合成甲,6228000000000002,合成乙,"
             f"贷,1.00,{number + 1}.00,转账,正常" for number in range(rows)]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:
        target.writestr("a.csv", "\n".join((HEAD, *lines)).encode("utf-8-sig"))
    found = table_archive.parse(
        out, table_archive.BANK_SOURCE_EVIDENCE_PROFILE, structure_reading=True, amount_sign=True,
        member_isolation=table_archive.MEMBER_ISOLATION_POLICY, member_retention=table_archive.MEMBER_RETENTION_POLICY)
    if found.get("_details_pool") is not None:
        found["_details_pool"].close()
    return found


def test_more_rows_ask_no_heading_again(monkeypatch):
    asked, real = [], table_amount_sign.silent_heading
    monkeypatch.setattr(table_amount_sign, "silent_heading", lambda name: asked.append(name) or real(name))
    counts = []
    for rows in (20, 60):
        asked.clear()
        assert len(plan(rows)["records"]) == rows
        counts.append(len(asked))
    assert counts[0] == counts[1] and "冲正标志" in asked
