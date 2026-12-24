"""A case whose sources write the own number as the counterparty restores as it was (F80). Synthetic data only."""
import io
import json
import zipfile

import pytest

from app import evidence_resolution
from test_automatic_table_import import preview as single_preview
from test_folder_evidence import accepted, complete, preview, table, transaction

OWN, CARD, OTHER = "6222000011110001", "6217000022220002", "6222000099990003"
HEAD = "交易时间,交易金额,借贷标志,交易余额,本方账号,本方卡号,交易对方账号,交易对方名称,摘要\n"
ROWS = [("2026-01-01 10:00:00", "100.00", "进", "1100.00", OWN, "合成定期转活期"),      # the own account
        ("2026-01-01 11:00:00", "30.00", "出", "1070.00", CARD, "合成活期转定期"),      # the own card
        ("2026-01-01 12:00:00", "5.00", "进", "1075.00", "6222 0000 1111 0001", "合成利息"),
        ("2026-01-01 13:00:00", "6.00", "进", "1081.00", "'" + OWN, "合成利息"),
        ("2026-01-01 14:00:00", "20.00", "出", "1061.00", OTHER, "合成对手"),
        ("2026-01-01 15:00:00", "7.00", "进", "1068.00", "", "合成无对手")]
LEDGER = (HEAD + "".join(f"{at},{amount},{sign},{balance},{OWN},{CARD},{counter},{name},合成\n"
                         for at, amount, sign, balance, counter, name in ROWS)).encode()


def _facts(client, case):
    """Every row, the totals and the accounts of a case, without the numbers a restore gives anew."""
    def plain(value):
        if isinstance(value, dict):
            return {key: plain(item) for key, item in value.items()
                    if key not in {"id", "batch_id", "case_id", "observation_ids", "analysis_revision", "resolution_revision", "revision"}}
        return [plain(item) for item in value] if isinstance(value, list) else value
    base = f"/api/v1/cases/{case}"
    urls = (base + "/flows?granularity=observations", base + "/stats", f"/api/account-registry?case_id={case}&with_activity=true")
    return [plain(client.get(url).raise_for_status().json()) for url in urls]


def _package(client, case):
    answer = client.get(f"/api/cases/{case}/export")
    assert answer.status_code == 200, answer.text
    return answer.content


def _restore(client, content):
    return client.post("/api/cases/import", files={"file": ("case.fundcase", content)})


def _imported(client, case, how, content=LEDGER):
    if how == "file":
        view = single_preview(client, case, content)
    else:
        view = preview(client, case, [("合成目录/合成流水.csv", content)], zipped=how == "zip", scope_bank=None)
    job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
    assert job["stage"] == "done", job
    return job["result"]


@pytest.mark.parametrize("how", ["file", "folder", "zip"])
def test_the_own_number_as_counterparty_survives_the_package(client, make_case, how):
    case = make_case("SYN own number")
    assert _imported(client, case, how)["ok"] == len(ROWS)
    before = _facts(client, case)
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    # A move inside one account counts on one side of it or on both alike before and after: the restore decides nothing.
    assert _facts(client, restored.json()["case_id"]) == before and before[0]["total"] == len(ROWS)
    [own] = [row for row in before[2]["items"] if row.get("account_number") == OWN]
    if how == "file":
        assert (own["in_totals"], own["out_totals"]) == ([{"currency": "CNY", "amount": "118.00"}], [{"currency": "CNY", "amount": "50.00"}])


@pytest.mark.parametrize("zipped", [False, True])
def test_a_standard_bank_answer_naming_the_own_number_survives_the_package(client, make_case, zipped):
    case = make_case("SYN own number, bank answer")
    rows = [transaction(交易对手账卡号=number, 交易流水号=f"SYN-T{at}", 收付标志=sign, 交易时间=f"2026-01-01 1{at}:00:00")
            for at, (number, sign) in enumerate([("SYN-A", "进"), ("SYN-C1", "出"), ("SYN-B", "出")])]
    accepted(client, case, [("tx.csv", table("transaction", rows))], zipped=zipped)
    before = _facts(client, case)
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    assert _facts(client, restored.json()["case_id"]) == before and before[0]["total"] == 3


def _tampered(content, change):
    """The package with ``change`` made to the details of its first journal row that names the own number."""
    from app import duckdb_engine
    import tempfile
    from pathlib import Path
    with zipfile.ZipFile(io.BytesIO(content)) as source:
        members = {name: source.read(name) for name in source.namelist()}
    with tempfile.TemporaryDirectory() as directory, duckdb_engine.connect() as con:
        path, out = Path(directory) / "in.parquet", Path(directory) / "out.parquet"
        path.write_bytes(members["import_records.parquet"])
        con.execute(f"create table r as select * from read_parquet('{path}')")
        number, text = con.execute("select record_no,details_json from r where details_json like '%不作对手%' order by record_no").fetchone()
        details = json.loads(text)
        change(details)
        con.execute("update r set details_json=? where record_no=?", [json.dumps(details, ensure_ascii=False, sort_keys=True, separators=(",", ":")), number])
        con.execute(f"copy r to '{out}' (format parquet)")
        members["import_records.parquet"] = out.read_bytes()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as target:
        for name, value in members.items():
            target.writestr(name, value)
    return stream.getvalue()


def test_another_number_or_an_unexplained_blank_is_still_refused(client, make_case):
    case = make_case("SYN own number refused")
    _imported(client, case, "folder")
    content = _package(client, case)

    def another(details):
        evidence = json.loads(details[evidence_resolution.DETAIL_FIELD])
        evidence["endpoints"]["payer"]["account"] = OTHER
        details[evidence_resolution.DETAIL_FIELD] = json.dumps(evidence, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def unexplained(details):
        details["counterparty_basis"] = "来源未提供对手账号；保留为空，不以姓名代造账号"

    assert _restore(client, _tampered(content, lambda details: None)).status_code == 200
    for change in (another, unexplained):
        answer = _restore(client, _tampered(content, change))
        assert answer.status_code == 400 and "身份声明与保留流水端点不一致" in answer.text
