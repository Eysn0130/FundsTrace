"""Case identity and duplicate decisions keep every synthetic source observation."""
import io
import time

import openpyxl
import pytest

from test_posting_prints import asked


def _send(client, case_id, name, blob):
    view = client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": (name, blob)})
    assert view.status_code == 200, view.text
    return view.json()


def _commit(client, case_id, view):
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    started = client.post(f"{base}/commit", json=body)
    assert started.status_code == 200, started.text
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.05)
    assert job["stage"] == "done", str(job)[:3000]
    return job["result"]


def _import(client, case_id, name, blob):
    return _commit(client, case_id, _send(client, case_id, name, blob))


def _flows(client, case_id):
    response = client.get(f"/api/v1/cases/{case_id}/flows")
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _sources(client, case_id, flow_id):
    response = client.get(f"/api/v1/cases/{case_id}/flows/{flow_id}/sources")
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _table(rows, kind):
    if kind == "xlsx":
        book = openpyxl.Workbook()
        sheet = book.active
        for row in rows:
            sheet.append(row)
        for line in sheet.iter_rows():
            for cell in line:
                cell.number_format = "@"
        out = io.BytesIO()
        book.save(out)
        return out.getvalue()
    separator = "\t" if kind == "tsv" else ","
    return ("\n".join(separator.join(row) for row in rows) + "\n").encode()


def _graph(client, case_id, flow_ids):
    canvas = client.post("/api/canvases/from-flows", json={
        "case_id": case_id, "name": "synthetic identity", "flow_ids": [int(value) for value in flow_ids], "snapshot": {}})
    assert canvas.status_code == 200, canvas.text
    graph = client.get("/api/graph", params={"case_id": case_id, "canvas_id": canvas.json()["canvas_id"]})
    assert graph.status_code == 200, graph.text
    return graph.json()


PAYMENT_HEAD = ["交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种"]
PAYMENT_ROW = ["2026-03-04 09:10:11", "SYN-PAY-A", "SYN-PAY-B", "100.00", "CNY"]


@pytest.mark.parametrize("kind", ["csv", "tsv", "xlsx"])
@pytest.mark.parametrize("heading", ["本笔支付唯一编号", "银行记账凭证号"])
def test_two_payment_instructions_with_distinct_numbers_remain_two_flows(client, make_case, kind, heading):
    """Two instructions at one second differ only in the issuer's own unique number."""
    case_id = make_case()
    blob = _table([[*PAYMENT_HEAD, heading], [*PAYMENT_ROW, "PAY0001"], [*PAYMENT_ROW, "PAY0002"]], kind)
    result = _import(client, case_id, f"instructions.{kind}", blob)
    items = _flows(client, case_id)
    assert (result["ok"], result["rows_dup"]) == (2, 0)
    assert [item["amount"] for item in items] == ["100.00", "100.00"]
    graph = _graph(client, case_id, [item["id"] for item in items])
    [edge] = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "200.00")

    again = _import(client, case_id, f"instructions.{kind}", blob)
    assert (again["ok"], again["rows_dup"]) == (0, 2)
    assert len(_flows(client, case_id)) == 2


def test_rows_differing_only_in_an_unmapped_remark_are_two_payments_unless_one_number_names_them(client, make_case):
    """A free remark beside the mapped summary is no evidence of a second settlement, nor of one.

    Ruling D3 (2026-12-04): the remark aside, the rows are equal and state no issuer number and no
    balance, so they are two payments as two equal rows are (formerly one). Under one issuer number
    they are one payment."""
    case_id = make_case()
    blob = _table([[*PAYMENT_HEAD, "摘要", "客户备注"], [*PAYMENT_ROW, "synthetic", "first note"],
                   [*PAYMENT_ROW, "synthetic", "second note"]], "csv")
    result = _import(client, case_id, "remarks.csv", blob)
    assert (result["ok"], result["rows_dup"]) == (2, 0)
    numbered = _table([[*PAYMENT_HEAD, "摘要", "客户备注", "支付唯一编号"], [*PAYMENT_ROW, "synthetic", "first note", "PAY0001"],
                       [*PAYMENT_ROW, "synthetic", "second note", "PAY0001"]], "csv")
    result = _import(client, make_case("Synthetic numbered remarks"), "remarks.csv", numbered)
    assert (result["ok"], result["rows_dup"]) == (1, 1)


def test_rows_differing_in_a_column_of_unknown_role_are_two_payments_or_one_under_one_number(client, make_case):
    """A teller code differs on two rows of one file, which state no issuer number and no balance.

    Ruling D3 (2026-12-04): two physical rows of one file are two payments unless one issuer number or a
    balance proves them one: two payments, no dot (formerly both held, adding nothing). Under one number
    of the record's own they are one payment whatever the code (review of 8fd8bad, M1; formerly both
    held), and the explanation names the differing code (``TELLER_NUMBERED``, below)."""
    case_id = make_case()
    blob = _table([[*PAYMENT_HEAD, "柜员代码"], [*PAYMENT_ROW, "T01"], [*PAYMENT_ROW, "T02"]], "csv")
    view = _send(client, case_id, "tellers.csv", blob)
    result = _commit(client, case_id, view)
    assert (result["ok"], result["rows_dup"]) == (2, 0)
    items = _flows(client, case_id)
    assert [item["amount"] for item in items] == ["100.00", "100.00"]
    assert _graph(client, case_id, [item["id"] for item in items])["same_side_pending"] == []
    numbered = make_case("Synthetic numbered tellers")
    view = _send(client, numbered, "tellers.csv", TELLER_NUMBERED)
    assert (_commit(client, numbered, view)["ok"], len(_flows(client, numbered))) == (1, 1)
    records = client.get(f"/api/v1/cases/{numbered}/imports/{view['import_id']}/records").json()["items"]
    assert [record["disposition"] for record in records] == ["imported", "duplicate"]
    assert "柜员代码" in records[1]["details"]["reason"]


# Two rows under one number of the record's own whose teller code differs: one payment (M1; held
# before the review of 8fd8bad); without the number the rows are two payments.
TELLER_NUMBERED = _table([[*PAYMENT_HEAD, "支付唯一编号", "柜员代码"], [*PAYMENT_ROW, "PAY0001", "T01"],
                          [*PAYMENT_ROW, "PAY0001", "T02"]], "csv")


LEDGER_HEAD = ["交易时间", "交易流水号", "付款方账号", "收款方账号", "交易金额", "交易币种", "余额", "摘要"]


def _ledger(moment):
    return _table([LEDGER_HEAD, [moment, "BANK20261201001234", "SYN-T-A", "SYN-T-B", "100.00", "CNY", "900.00", "synthetic"]], "csv")


def test_the_same_row_resaved_with_a_space_for_the_iso_separator_is_one_flow(client, make_case):
    case_id = make_case()
    first = _import(client, case_id, "ledger.csv", _ledger("2026-01-02T10:00:00+08:00"))
    assert (first["ok"], first["rows_dup"]) == (1, 0)
    second = _import(client, case_id, "ledger.csv", _ledger("2026-01-02 10:00:00+08:00"))
    assert (second["ok"], second["rows_dup"]) == (0, 1)
    [item] = _flows(client, case_id)
    assert item["amount"] == "100.00"
    originals = {source["source_id"] for source in _sources(client, case_id, item["id"])}
    assert len(originals) == 2


def test_a_different_instant_under_the_same_number_remains_a_second_flow(client, make_case):
    case_id = make_case()
    _import(client, case_id, "ledger.csv", _ledger("2026-01-02T10:00:00+08:00"))
    second = _import(client, case_id, "ledger.csv", _ledger("2026-01-02 10:00:00+09:00"))
    assert (second["ok"], second["rows_dup"]) == (1, 0)


BOOK_HEAD = ["本方账号", "本方户名", "对方账号", "对方户名", "借贷标志", "交易金额", "余额", "交易时间", "交易流水号", "币种", "摘要"]


def _book(own, own_name, other, other_name, direction, serial="SYN-SHARED-0001"):
    return _table([BOOK_HEAD, [own, own_name, other, other_name, direction, "100.00", "500.00",
                               "2026-02-03 11:12:13", serial, "CNY", "synthetic transfer"]], "csv")


def _bookends(client, case_id, day, balances):
    """Independent 1.00 credits before and after the target window on each original ledger."""
    rows = [BOOK_HEAD]
    for index, (own, owner, opening, closing) in enumerate(balances):
        for time, balance in (("08:00:00", opening), ("12:00:00", closing)):
            rows.append([own, owner, "SYN-Z", "SYN third party", "贷", "1.00", balance, f"{day} {time}",
                         f"SYN-CONTEXT-{index}-{time}", "CNY", "synthetic credit"])
    result = _import(client, case_id, "bookends.csv", _table(rows, "csv"))
    assert (result["ok"], result["rows_dup"]) == (2 * len(balances), 0)
    return result


@pytest.mark.parametrize("shared", [False, True], ids=["own-numbers", "one-number"])
@pytest.mark.parametrize("payer_first", [True, False])
def test_each_ledger_keeps_its_own_observation_after_the_other_is_withdrawn(client, make_case, payer_first, shared):
    """Payer's book and payee's book state the same second, amount and a coincidentally equal balance. Under one number
    the two are one transfer at once; under a number of each bank's own they wait for the balances."""
    case_id = make_case()
    payer, payee = ("SYN-SHARED-0001",) * 2 if shared else ("SYN-PAYER-0001", "SYN-PAYEE-0002")
    books = [("payer.csv", _book("SYN-L-A", "SYN payer", "SYN-L-B", "SYN payee", "借", payer), "SYN-L-A"),
             ("payee.csv", _book("SYN-L-B", "SYN payee", "SYN-L-A", "SYN payer", "贷", payee), "SYN-L-B")]
    if not payer_first:
        books.reverse()
    receipts = [_import(client, case_id, name, blob) for name, blob, _ in books]
    assert [(receipt["ok"], receipt["rows_dup"]) for receipt in receipts] == [(1, 0), (1, 0)]
    items = _flows(client, case_id)
    assert sorted(item["self_account"] for item in items) == ["SYN-L-A", "SYN-L-B"]
    assert {(item["payer_account"], item["payee_account"], item["amount"]) for item in items} == {("SYN-L-A", "SYN-L-B", "100.00")}
    ids = [item["id"] for item in items]
    pending = _graph(client, case_id, ids)
    [edge] = pending["edges"]
    assert (edge["cnt"], edge["total"], len(edge["ids"])) == ((1, "100.00", 2) if shared else (2, "200.00", 2))
    assert len(pending["mirror_pending"]) == (0 if shared else 1)
    # 600 - 100 = 500 and 400 + 100 = 500. Only the two original entries are selected.
    context = _bookends(client, case_id, "2026-02-03", [
        ("SYN-L-A", "SYN payer", "600.00", "501.00"), ("SYN-L-B", "SYN payee", "400.00", "501.00")])
    [edge] = _graph(client, case_id, ids)["edges"]
    assert (edge["cnt"], edge["total"], len(edge["ids"])) == (1, "100.00", 2)

    first_owner = books[0][2]
    first = next(item for item in items if item["self_account"] == first_owner)
    [origin] = _sources(client, case_id, first["id"])
    withdrawn = client.delete(f"/api/v1/cases/{case_id}/sources/{origin['source_id']}/operation",
                              params={"expected_batch_id": str(receipts[0]["batch_id"])})
    assert withdrawn.status_code == 200, withdrawn.text
    [remaining] = [item for item in _flows(client, case_id) if item["id"] in ids]
    assert remaining["self_account"] == books[1][2] and remaining["mirror_role"] is None
    assert client.delete(f"/api/batches/{context['batch_id']}", params={"case_id": case_id}).status_code == 200
    [remaining] = _flows(client, case_id)
    assert remaining["self_account"] == books[1][2]
    assert remaining["balance"] == "500.00"


def test_an_own_ledger_and_its_counterparties_ledgers_fold_once_on_one_node(client, make_case):
    """Counterparties name two banks for a number whose own book states none: one node, each transfer counted once."""
    case_id = make_case()
    head = ["本方账号", "本方户名", "对方账号", "对方户名", "对方开户行", "借贷标志", "交易金额", "余额", "交易时间", "交易流水号", "币种"]
    book = lambda rows: _table([head, *rows], "csv")
    _import(client, case_id, "payer.csv", book([
        ["SYN-O-A", "SYN payer", "009922", "SYN own", "中国工商银行", "借", "100.00", "400.00", "2026-04-10 09:00:00", "SYN-O-1", "CNY"]]))
    _import(client, case_id, "other.csv", book([
        ["SYN-O-C", "SYN other", "009922", "SYN own", "建设银行", "借", "30.00", "70.00", "2026-04-10 10:00:00", "SYN-O-2", "CNY"]]))
    _import(client, case_id, "own.csv", book([
        ["009922", "SYN own", "SYN-O-A", "SYN payer", "", "贷", "100.00", "600.00", "2026-04-10 09:00:00", "SYN-O-1", "CNY"],
        ["009922", "SYN own", "SYN-O-C", "SYN other", "", "贷", "30.00", "630.00", "2026-04-10 10:00:00", "SYN-O-2", "CNY"]]))
    items = _flows(client, case_id)
    assert len(items) == 4 and {item["payee_account"] for item in items} == {"009922"}
    ids = [item["id"] for item in items]

    def counted_once():
        graph = _graph(client, case_id, ids)
        nodes = {node["account"]: node for node in graph["nodes"]}
        assert sorted(nodes) == ["009922", "SYN-O-A", "SYN-O-C"]
        assert nodes["009922"].get("status") is None
        assert sorted((edge["source"], edge["cnt"], edge["total"], len(edge["ids"])) for edge in graph["edges"]) == [
            ("SYN-O-A", 1, "100.00", 2), ("SYN-O-C", 1, "30.00", 2)]
        assert graph["transaction_count"] == 2

    # Both books print each transfer with one number, one second and each other's account, which proves it (contract v44).
    # The balances, once their openings are known, take 009922 from 500 to 600 to 630 and change nothing.
    counted_once()
    _bookends(client, case_id, "2026-04-10", [
        ("SYN-O-A", "SYN payer", "500.00", "401.00"), ("SYN-O-C", "SYN other", "100.00", "71.00"),
        ("009922", "SYN own", "500.00", "631.00")])
    counted_once()


def test_a_separator_variant_duplicate_survives_a_case_package_round_trip(client, make_case):
    case_id = make_case()
    _import(client, case_id, "ledger.csv", _ledger("2026-01-02T10:00:00+08:00"))
    second = _import(client, case_id, "ledger.csv", _ledger("2026-01-02 10:00:00+08:00"))
    assert (second["ok"], second["rows_dup"]) == (0, 1)
    package = client.get(f"/api/cases/{case_id}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("variant.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    [item] = _flows(client, restored.json()["case_id"])
    assert (item["amount"], item["trade_time"]) == ("100.00", "2026-01-02T10:00:00+08:00")
    assert len(_sources(client, restored.json()["case_id"], item["id"])) == 2


def test_a_task_number_is_not_an_issued_posting_number(client, make_case):
    """A query task's number differs between two exports, not between two postings.

    Ruling D3 (2026-12-04): read as a remark, it neither tells the rows apart nor proves them one; two
    rows without an issuer number or a balance are two payments (formerly one). The task number does
    not count as an issuer number: beside one, the rows are one payment."""
    case_id = make_case()
    blob = _table([[*PAYMENT_HEAD, "任务流水号"], [*PAYMENT_ROW, "TASK0001"], [*PAYMENT_ROW, "TASK0002"]], "csv")
    result = _import(client, case_id, "tasks.csv", blob)
    assert (result["ok"], result["rows_dup"]) == (2, 0)
    numbered = _table([[*PAYMENT_HEAD, "任务流水号", "支付唯一编号"], [*PAYMENT_ROW, "TASK0001", "PAY0001"],
                       [*PAYMENT_ROW, "TASK0002", "PAY0001"]], "csv")
    result = _import(client, make_case("Synthetic numbered tasks"), "tasks.csv", numbered)
    assert (result["ok"], result["rows_dup"]) == (1, 1)


def test_a_row_without_an_ordinal_beside_a_list_numbered_apart_adds_nothing(client, make_case):
    """The list's two rows state no number and differ only by their ordinal; a plain file states the row once.

    Ruling D3 (2026-12-04): the list's rows are two payments, no dot, and the plain row is the same kind
    of row (no number either side): the files align as multisets, so it takes the first of the two
    payments and adds nothing (formerly R1 counted it as a third payment pending with both).
    """
    case_id = make_case()
    _import(client, case_id, "numbered.csv", _table([["序号", *PAYMENT_HEAD], ["1", *PAYMENT_ROW], ["2", *PAYMENT_ROW]], "csv"))
    later = _import(client, case_id, "plain.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
    assert (later["ok"], later["rows_dup"]) == (0, 1)
    items = _flows(client, case_id)
    assert sorted(len(_sources(client, case_id, item["id"])) for item in items) == [1, 2]
    assert _graph(client, case_id, [item["id"] for item in items])["same_side_pending"] == []


@pytest.mark.parametrize("heading", ["序号", "行号", "顺序号", "笔号", "记录号", "流水序号"])
def test_rows_numbered_apart_by_the_table_are_two_flows(client, make_case, heading):
    case_id = make_case()
    blob = _table([[heading, *PAYMENT_HEAD], ["1", *PAYMENT_ROW], ["2", *PAYMENT_ROW]], "csv")
    result = _import(client, case_id, "numbered.csv", blob)
    assert (result["ok"], result["rows_dup"]) == (2, 0)
    assert [item["amount"] for item in _flows(client, case_id)] == ["100.00", "100.00"]
    again = _import(client, case_id, "numbered.csv", blob)
    assert (again["ok"], again["rows_dup"]) == (0, 2)


def test_a_row_without_the_number_meets_two_numbered_flows_as_pending(client, make_case):
    """Two instructions are registered apart; a later table without the number cannot say which it repeats.

    Ruling 2026-12-03 (B1, M1): a missing number is a value that may be
    either. Formerly held (0 new); now counted as its own row and pending
    with both instructions, which stay apart from each other.
    """
    case_id = make_case()
    head = [*PAYMENT_HEAD, "本笔支付唯一编号"]
    _import(client, case_id, "instructions.csv", _table([head, [*PAYMENT_ROW, "PAY0001"], [*PAYMENT_ROW, "PAY0002"]], "csv"))
    view = _send(client, case_id, "plain.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
    later = _commit(client, case_id, view)
    assert (later["ok"], later["rows_dup"]) == (1, 0)
    items = _flows(client, case_id)
    assert [item["amount"] for item in items] == ["100.00", "100.00", "100.00"]
    assert sorted(len(_sources(client, case_id, item["id"])) for item in items) == [1, 1, 1]
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert [record["disposition"] for record in records] == ["imported"]
    [group] = _graph(client, case_id, [item["id"] for item in items])["same_side_pending"]
    assert len(group["open_pairs"]) == 2


def _shared_flow(client, case_id, monkeypatch, payee_blob=None):
    """Recreate the stored state of the former rule: both books' rows on one flow."""
    from app import importer
    with monkeypatch.context() as former:
        former.setattr(importer, "_ledger_key", lambda books, row, default_currency="": (
            "ledger", importer._posting_key(row, default_currency), ""))
        payer = _send(client, case_id, "payer.csv", _book("SYN-L-A", "SYN payer", "SYN-L-B", "SYN payee", "借"))
        first = _commit(client, case_id, payer)
        payee = _send(client, case_id, "payee.csv",
                      payee_blob or _book("SYN-L-B", "SYN payee", "SYN-L-A", "SYN payer", "贷"))
        second = _commit(client, case_id, payee)
    assert (second["ok"], second["rows_dup"]) == (0, 1)
    [item] = _flows(client, case_id)
    assert item["self_account"] == "SYN-L-A"
    return payer, first, payee


def _withdraw(client, case_id, view, receipt, monkeypatch):
    """Withdraw through the public operation and return the ledger recheck it made."""
    from app.services import import_posting_overlap
    decisions, recheck = [], import_posting_overlap.reattribute_withdrawn_ledgers
    with monkeypatch.context() as spy:
        spy.setattr(import_posting_overlap, "reattribute_withdrawn_ledgers",
                    lambda *args: decisions.append(recheck(*args)) or decisions[-1])
        withdrawn = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                                  params={"expected_batch_id": str(receipt["batch_id"])})
    assert withdrawn.status_code == 200, withdrawn.text
    # The withdrawn batch comes first; the files judged beside it are then withdrawn and imported again.
    return sorted(decisions[0].values())


def test_a_formerly_shared_flow_follows_the_remaining_ledger_when_its_writer_is_withdrawn(client, make_case, monkeypatch):
    case_id = make_case()
    payer, first, payee = _shared_flow(client, case_id, monkeypatch)
    assert _withdraw(client, case_id, payer, first, monkeypatch) == ["reattributed"]
    [item] = _flows(client, case_id)
    assert (item["self_account"], item["self_name"], item["balance"], item["amount"]) == ("SYN-L-B", "SYN payee", "500.00", "100.00")
    assert (item["payer_account"], item["payee_account"]) == ("SYN-L-A", "SYN-L-B")
    assert [source["source_id"] for source in _sources(client, case_id, item["id"])] == [payee["import_id"]]
    # The remaining ledger's record and its flow now agree, so the case travels in a package.
    package = client.get(f"/api/cases/{case_id}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("reattributed.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    [copy] = _flows(client, restored.json()["case_id"])
    assert (copy["self_account"], copy["self_name"], copy["amount"]) == ("SYN-L-B", "SYN payee", "100.00")


def test_a_formerly_shared_flow_follows_the_ledger_its_remaining_record_keeps(client, make_case, database, monkeypatch):
    """The remaining record's own source ledger evidence speaks for it; its original is not needed."""
    case_id = make_case()
    payer, first, payee = _shared_flow(client, case_id, monkeypatch)
    database.x("update import_sessions set source_state='removed' where case_id=? and import_id=?", [case_id, payee["import_id"]])
    assert _withdraw(client, case_id, payer, first, monkeypatch) == ["reattributed"]
    [item] = _flows(client, case_id)
    assert (item["self_account"], item["self_name"], item["amount"], item["balance"]) == ("SYN-L-B", "SYN payee", "100.00", "500.00")


def _shared_flow_with_copy(client, case_id, monkeypatch):
    """The shared flow, plus the payer's book exported again as xlsx (linked as a duplicate)."""
    payer, first, payee = _shared_flow(client, case_id, monkeypatch)
    copy = _import(client, case_id, "payer.xlsx", _table([BOOK_HEAD, ["SYN-L-A", "SYN payer", "SYN-L-B", "SYN payee", "借", "100.00",
                   "500.00", "2026-02-03 11:12:13", "SYN-SHARED-0001", "CNY", "synthetic transfer"]], "xlsx"))
    assert (copy["ok"], copy["rows_dup"]) == (0, 1)
    return payer, first, payee


def test_a_remaining_record_that_states_the_own_account_keeps_it(client, make_case, monkeypatch):
    """The payer's xlsx and the payee's book both remain: one of them states SYN-L-A, so it stays."""
    case_id = make_case()
    payer, first, payee = _shared_flow_with_copy(client, case_id, monkeypatch)
    assert _withdraw(client, case_id, payer, first, monkeypatch) == ["kept"]
    [item] = _flows(client, case_id)
    assert (item["self_account"], item["self_name"]) == ("SYN-L-A", "SYN payer")
    assert (item["payer_account"], item["payee_account"], item["amount"], item["balance"]) == ("SYN-L-A", "SYN-L-B", "100.00", "500.00")
    assert len(_sources(client, case_id, item["id"])) == 2


def test_remaining_ledgers_that_name_both_ends_but_not_the_own_account_leave_it_pending(client, make_case, database, monkeypatch):
    """No remaining record states the flow's own account and they name different ends: no owner can be chosen."""
    case_id = make_case()
    payer, first, payee = _shared_flow_with_copy(client, case_id, monkeypatch)
    # An own account no remaining record states, as a flow stored by an older reading may carry.
    database.x("update flows set self_account='SYN-L-OLD' where case_id=?", [case_id])
    assert _withdraw(client, case_id, payer, first, monkeypatch) == ["pending"]
    [item] = _flows(client, case_id)
    assert (item["self_account"], item["self_name"]) == ("", "")
    assert (item["payer_account"], item["payee_account"], item["amount"], item["balance"]) == ("SYN-L-A", "SYN-L-B", "100.00", "500.00")
    assert len(_sources(client, case_id, item["id"])) == 2


def _card_book(account, card, rows=(("2026-02-03 11:12:13", "SYN-SHARED-0001"),), counter="SYN-L-A"):
    """A feedback book: its own number under 本方账号, or only under 本方卡号."""
    from test_table_source_roles import TRANSACTION_EXPLICIT
    lines = []
    for moment, number in rows:
        row = {"本方账号": account, "本方卡号": card, "姓名(查询条件)": "SYN payee", "交易时间": moment,
               "交易金额": "100.00", "借贷标志": "贷", "交易余额": "500.00", "交易对方名称": "SYN payer",
               "交易对方账号": counter, "交易摘要": "synthetic transfer", "交易流水号": number,
               "交易是否成功": "成功", "币种": "CNY"}
        lines.append([row.get(heading, "") for heading in TRANSACTION_EXPLICIT])
    return _table([TRANSACTION_EXPLICIT, *lines], "csv")


def _card_shared_flow(client, make_case, database, monkeypatch):
    """The payer's book and a v12 payee feedback book whose own number came from its card column, on one flow."""
    from app import table_import
    from app.services import imports
    case_id = make_case()
    payer = _send(client, case_id, "payer.csv", _book("SYN-L-A", "SYN payer", "SYN-L-B", "SYN payee", "借"))
    first = _commit(client, case_id, payer)
    # The v12 feedback profile is the one that takes a blank account from the card column.
    with monkeypatch.context() as historical:
        historical.setattr(imports, "TABLE_PROFILE", table_import.SOURCE_ROLE_PROFILE)
        payee = _send(client, case_id, "payee.csv", _card_book("", "SYN-L-B"))
        _commit(client, case_id, payee)
    [record] = client.get(f"/api/v1/cases/{case_id}/imports/{payee['import_id']}/records").json()["items"]
    assert record["details"]["source_account_column"] == "本方卡号"
    assert "source_ledger_evidence" not in record["details"]
    # The stored state of the former rule, which folded this row onto the payer's flow.
    [flow] = [item for item in _flows(client, case_id) if item["self_account"] == "SYN-L-A"]
    database.x("delete from flows where case_id=? and id<>?", [case_id, int(flow["id"])])
    database.x("delete from flow_sources where case_id=? and source_id=?", [case_id, payee["import_id"]])
    database.x("insert into flow_sources(case_id,source_id,source_row,flow_id,disposition) values (?,?,?,?,'duplicate')",
               [case_id, payee["import_id"], record["record_no"], int(flow["id"])])
    return case_id, payer, first, payee, flow


def test_an_own_account_is_read_from_the_card_column_its_record_names(client, make_case, database, monkeypatch):
    """Without ledger evidence the original is read again, at the card column the importer used."""
    case_id, payer, first, payee, flow = _card_shared_flow(client, make_case, database, monkeypatch)
    assert _withdraw(client, case_id, payer, first, monkeypatch) == ["reattributed"]
    [item] = _flows(client, case_id)
    assert (item["id"], item["self_account"], item["amount"]) == (flow["id"], "SYN-L-B", "100.00")


def test_a_record_without_evidence_and_without_its_original_changes_nothing(client, make_case, database, monkeypatch):
    case_id, payer, first, payee, flow = _card_shared_flow(client, make_case, database, monkeypatch)
    database.x("update import_sessions set source_state='removed' where case_id=? and import_id=?", [case_id, payee["import_id"]])
    assert _withdraw(client, case_id, payer, first, monkeypatch) == ["kept"]
    [item] = _flows(client, case_id)
    assert (item["self_account"], item["self_name"]) == ("SYN-L-A", "SYN payer")


def test_a_failed_read_keeps_the_flow_and_leaves_a_value_free_diagnostic(client, make_case, database, monkeypatch):
    import json
    from app import diagnostics
    from app.services import import_posting_overlap
    case_id, payer, first, payee, flow = _card_shared_flow(client, make_case, database, monkeypatch)

    def broken(*args, **kwargs):
        raise OSError("synthetic unreadable original")
        yield

    monkeypatch.setattr(import_posting_overlap, "_registered_sheets", broken)
    assert _withdraw(client, case_id, payer, first, monkeypatch) == ["kept"]
    [item] = _flows(client, case_id)
    assert (item["self_account"], item["self_name"]) == ("SYN-L-A", "SYN payer")
    text = diagnostics.path().read_text()
    [entry] = [json.loads(line) for line in text.splitlines() if "withdraw_ledger_recheck_failed" in line]
    assert (entry["import_id"], entry["error"]) == (payee["import_id"], "OSError")
    assert "synthetic" not in text and "payee.csv" not in text


def test_a_restored_ledger_exported_twice_keeps_its_owner_when_one_batch_is_deleted(client, make_case, monkeypatch):
    """W1: the case of a package has no retained originals; the record's own ledger evidence keeps the owner."""
    case_id = make_case()
    _import(client, case_id, "payer.csv", _book("SYN-L-A", "SYN payer", "SYN-L-B", "SYN payee", "借"))
    again = _import(client, case_id, "payer.xlsx", _table([BOOK_HEAD, ["SYN-L-A", "SYN payer", "SYN-L-B", "SYN payee", "借",
                    "100.00", "500.00", "2026-02-03 11:12:13", "SYN-SHARED-0001", "CNY", "synthetic transfer"]], "xlsx"))
    assert (again["ok"], again["rows_dup"]) == (0, 1)
    package = client.get(f"/api/cases/{case_id}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("ledger.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    restored_id = restored.json()["case_id"]
    [batch] = [item["id"] for item in client.get("/api/batches", params={"case_id": restored_id}).json()
               if item["filename"] == "payer.csv"]
    from app.services import import_posting_overlap
    decisions, recheck = [], import_posting_overlap.reattribute_withdrawn_ledgers
    with monkeypatch.context() as spy:
        spy.setattr(import_posting_overlap, "reattribute_withdrawn_ledgers",
                    lambda *args: decisions.append(recheck(*args)) or decisions[-1])
        deleted = client.delete(f"/api/batches/{batch}", params={"case_id": restored_id})
    assert deleted.status_code == 200, deleted.text
    assert [sorted(made.values()) for made in decisions] == [["kept"]]
    [item] = _flows(client, restored_id)
    assert (item["self_account"], item["self_name"], item["amount"]) == ("SYN-L-A", "SYN payer", "100.00")
    package = client.get(f"/api/cases/{restored_id}/export")
    assert package.status_code == 200, package.text
    again = client.post("/api/cases/import", files={"file": ("ledger-again.fundcase", package.content)})
    assert again.status_code == 200, again.text
    [copy] = _flows(client, again.json()["case_id"])
    assert (copy["self_account"], copy["amount"]) == ("SYN-L-A", "100.00")


def test_overlapping_exports_of_one_card_ledger_keep_their_owner_when_one_is_withdrawn(client, make_case, monkeypatch):
    """W4: two feedback exports of one card ledger overlap by a row; their own number came from the card column."""
    from app import table_import
    from app.services import imports
    case_id = make_case()
    rows = [("2026-02-03 10:00:00", "SYN-W4-1"), ("2026-02-03 11:00:00", "SYN-W4-2"), ("2026-02-03 12:00:00", "SYN-W4-3")]
    with monkeypatch.context() as historical:
        historical.setattr(imports, "TABLE_PROFILE", table_import.SOURCE_ROLE_PROFILE)
        first_view = _send(client, case_id, "first.csv", _card_book("", "SYN-W4-CARD", rows[:2], "SYN-W4-OTHER"))
        first = _commit(client, case_id, first_view)
        second = _import(client, case_id, "second.csv", _card_book("", "SYN-W4-CARD", rows[1:], "SYN-W4-OTHER"))
    assert (first["ok"], second["ok"], second["rows_dup"]) == (2, 1, 1)
    assert {item["self_account"] for item in _flows(client, case_id)} == {"SYN-W4-CARD"}
    assert _withdraw(client, case_id, first_view, first, monkeypatch) == ["kept"]
    items = _flows(client, case_id)
    assert sorted((item["trade_no"], item["self_account"]) for item in items) == [
        ("SYN-W4-2", "SYN-W4-CARD"), ("SYN-W4-3", "SYN-W4-CARD")]


def test_an_own_account_heading_written_twice_proves_no_owner(client, make_case):
    """Only a unique column of the mapped heading states an owner.

    Import never registers a mapping onto a heading written twice (it leaves
    the field unmapped, and an explicit choice is refused), so no withdrawal
    meets one; the recheck reads no owner from such a row and never changes a
    flow on it.
    """
    from app.services.import_posting_overlap import _stated_owner
    case_id = make_case()
    head = [*BOOK_HEAD, "本方账号"]
    row = ["SYN-L-B", "SYN payee", "SYN-L-A", "SYN payer", "贷", "100.00", "500.00",
           "2026-02-03 11:12:13", "SYN-SHARED-0001", "CNY", "synthetic transfer", "SYN-L-B"]
    view = _send(client, case_id, "payee.csv", _table([head, row], "csv"))
    assert "self_account" not in view["mapping"]
    refused = client.post(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/commit", json={
        "mode": view["mode"], "mapping": {**view["mapping"], "self_account": "本方账号"}, "mark_accounts": [],
        **({"ready_revision": ready["revision"]} if (ready := view.get("ready_evidence") or view.get("layout_review")) else {})})
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "invalid_mapping")
    mapping = {"self_account": "本方账号", "self_name": "本方户名"}
    assert _stated_owner((1, False, (tuple(head), tuple(row))), mapping) is None
    assert _stated_owner((1, False, (tuple(BOOK_HEAD), tuple(row[:-1]))), mapping) == ("SYN-L-B", "SYN payee")
    # A blank own cell states no own account; the card column its record names is read instead.
    blank = (tuple(BOOK_HEAD), ("", *row[1:-1]))
    assert _stated_owner((1, False, blank), mapping) == ""
    card = ((*BOOK_HEAD, "本方卡号"), ("", *row[1:-1], "SYN-L-B"))
    assert _stated_owner((1, False, card), mapping, "本方卡号") == ("SYN-L-B", "SYN payee")
    assert _stated_owner((1, False, card), {"self_name": "本方户名"}) == ""


@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_the_same_ledger_uploaded_again_keeps_its_owner_when_the_first_is_withdrawn(client, make_case, monkeypatch, kind):
    """The same bytes keep the physical row; other bytes keep it by stating the same own account."""
    case_id = make_case()
    blob = _book("SYN-L-A", "SYN payer", "SYN-L-B", "SYN payee", "借")
    first_view = _send(client, case_id, "payer.csv", blob)
    first = _commit(client, case_id, first_view)
    again = _import(client, case_id, f"payer.{kind}", blob if kind == "csv" else _table(
        [BOOK_HEAD, ["SYN-L-A", "SYN payer", "SYN-L-B", "SYN payee", "借", "100.00", "500.00",
                     "2026-02-03 11:12:13", "SYN-SHARED-0001", "CNY", "synthetic transfer"]], "xlsx"))
    assert (again["ok"], again["rows_dup"]) == (0, 1)
    assert _withdraw(client, case_id, first_view, first, monkeypatch) == ["kept"]
    [item] = _flows(client, case_id)
    assert (item["self_account"], item["self_name"], item["amount"]) == ("SYN-L-A", "SYN payer", "100.00")


def test_reuploading_two_instructions_folded_by_the_former_rule_restores_the_second(client, make_case, monkeypatch):
    """The earlier receipt stays; an explicit re-import books the row the former rule folded."""
    from app.services import import_posting_overlap
    case_id = make_case()
    blob = _table([[*PAYMENT_HEAD, "本笔支付唯一编号"], [*PAYMENT_ROW, "PAY0001"], [*PAYMENT_ROW, "PAY0002"]], "csv")
    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "_unmapped_relation", lambda *args, **kwargs: None)
        # The former rule read no number at all, in one table or across files.
        former.setattr(import_posting_overlap, "vector_relation", lambda *args, **kwargs: "same")
        folded = _import(client, case_id, "instructions.csv", blob)
    assert (folded["ok"], folded["rows_dup"]) == (1, 1)
    again = _import(client, case_id, "instructions.csv", blob)
    assert (again["ok"], again["rows_dup"]) == (1, 1)
    assert [item["amount"] for item in _flows(client, case_id)] == ["100.00", "100.00"]


def test_a_later_table_of_other_bytes_supports_each_instruction_by_its_number(client, make_case):
    case_id = make_case()
    head = [*PAYMENT_HEAD, "本笔支付唯一编号"]
    _import(client, case_id, "instructions.csv", _table([head, [*PAYMENT_ROW, "PAY0001"], [*PAYMENT_ROW, "PAY0002"]], "csv"))
    other = ["2026-03-05 08:00:00", "SYN-PAY-A", "SYN-PAY-C", "30.00", "CNY", "PAY0009"]
    later = _import(client, case_id, "later.csv", _table(
        [head, [*PAYMENT_ROW, "PAY0002"], [*PAYMENT_ROW, "PAY0003"], [*PAYMENT_ROW, "PAY0001"], other], "csv"))
    assert (later["ok"], later["rows_dup"]) == (2, 2)
    items = _flows(client, case_id)
    assert sorted(item["amount"] for item in items) == ["100.00", "100.00", "100.00", "30.00"]
    counts = sorted(len(_sources(client, case_id, item["id"])) for item in items)
    assert counts == [1, 1, 2, 2]


def test_two_instructions_meet_a_registered_row_without_the_number_as_pending(client, make_case):
    """The registered table never stated the number: nothing says which instruction it recorded.

    Ruling 2026-12-03 (B1, M1): formerly both held (0 new, one payment); now
    the two instructions count and each is pending with the plain row.
    """
    case_id = make_case()
    _import(client, case_id, "plain.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
    head = [*PAYMENT_HEAD, "本笔支付唯一编号"]
    later = _import(client, case_id, "numbered.csv", _table([head, [*PAYMENT_ROW, "PAY0001"], [*PAYMENT_ROW, "PAY0002"]], "csv"))
    assert later["ok"] == 2
    items = _flows(client, case_id)
    assert [item["amount"] for item in items] == ["100.00"] * 3
    [group] = _graph(client, case_id, [item["id"] for item in items])["same_side_pending"]
    assert len(group["open_pairs"]) == 2


def test_a_single_later_instruction_is_not_folded_into_a_registered_one(client, make_case):
    """A third instruction arrives alone in another table: its number differs from both registered rows."""
    case_id = make_case()
    head = [*PAYMENT_HEAD, "本笔支付唯一编号"]
    _import(client, case_id, "instructions.csv", _table([head, [*PAYMENT_ROW, "PAY0001"], [*PAYMENT_ROW, "PAY0002"]], "csv"))
    third = _import(client, case_id, "third.csv", _table([head, [*PAYMENT_ROW, "PAY0003"]], "csv"))
    assert (third["ok"], third["rows_dup"]) == (1, 0)
    second = _import(client, case_id, "second.csv", _table([[*head, "附加栏"], [*PAYMENT_ROW, "PAY0002", "x"]], "csv"))
    assert (second["ok"], second["rows_dup"]) == (0, 1)
    assert [item["amount"] for item in _flows(client, case_id)] == ["100.00"] * 3


@pytest.mark.parametrize("forward", [True, False])
def test_a_ledger_format_separator_variant_survives_a_case_package_round_trip(client, make_case, forward):
    case_id = make_case()
    book = lambda moment: _table([BOOK_HEAD, ["SYN-Z-A", "SYN payer", "SYN-Z-B", "SYN payee", "借", "100.00", "500.00",
                                              moment, "SYN-ZONE-0001", "CNY", "synthetic transfer"]], "csv")
    moments = ["2026-01-02T10:00:00+08:00", "2026-01-02 10:00:00+08:00"]
    if not forward:
        moments.reverse()
    _import(client, case_id, "book.csv", book(moments[0]))
    second = _import(client, case_id, "book.csv", book(moments[1]))
    assert (second["ok"], second["rows_dup"]) == (0, 1)
    package = client.get(f"/api/cases/{case_id}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("book.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    [item] = _flows(client, restored.json()["case_id"])
    assert (item["amount"], item["balance"], item["self_account"], item["trade_time"]) == ("100.00", "500.00", "SYN-Z-A", moments[0])
    assert len(_sources(client, restored.json()["case_id"], item["id"])) == 2


def test_a_member_repeated_inside_an_archive_is_never_held_by_the_row_ordinal_rule(client, make_case):
    import zipfile
    case_id = make_case()
    member = _table([["序号", *PAYMENT_HEAD], ["1", *PAYMENT_ROW], ["2", *PAYMENT_ROW]], "csv")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("first/numbered.csv", member)
        archive.writestr("second/numbered.csv", member)
    for attempt in range(2):
        view = _send(client, case_id, "numbered.zip", out.getvalue())
        result = _commit(client, case_id, view)
        records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
        assert "unresolved" not in {record["disposition"] for record in records}, (attempt, result)
    assert result["ok"] == 0


def _former_ready(client, case_id, monkeypatch, blob, versioned=False):
    """A ready saved before the unmapped-cell reading, as the upgrade finds it."""
    import json
    from app import db
    from app.services import import_posting_overlap
    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "_unmapped_relation", lambda *args, **kwargs: None)
        # The former rule read no number at all, in one table or across files.
        former.setattr(import_posting_overlap, "vector_relation", lambda *args, **kwargs: "same")
        view = _send(client, case_id, "former.csv", blob)
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    # F47 (2026-12-04) reads issued numbers by their role: duplicate reading version 5 (was 4).
    # F77 (2026-12-09): a placeholder transaction number states no number: version 7.
    # V28 adds the complete instruction to v27's separate cell evidence.
    # Verify the new preview before removing its version for this old request.
    assert request[import_posting_overlap.POSTING_IDENTITY_KEY] == import_posting_overlap.POSTING_IDENTITY_VERSION == 28
    if not versioned:
        del request[import_posting_overlap.POSTING_IDENTITY_KEY]
        db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    return view


def _respelled_beside_a_registered_row(client, case_id):
    """A registered row, and another file's row of its number whose time is respelled and whose ordinal
    differs: the current reading holds the later row (Codex recheck of 99d0198, item 6). Under one own
    number the rows of one file no longer hold (M1), so the hold the gate tests need is across files."""
    from test_recheck_carriers import SPACE_FILE, T_FILE
    _import(client, case_id, *T_FILE)
    return SPACE_FILE[1]


def _former_respelling(monkeypatch):
    """The former reading: a respelled time read as the same time, whatever other cells differ."""
    from app.services import import_posting_overlap
    monkeypatch.setattr(import_posting_overlap, "_respelled_differences", lambda *args, **kwargs: [])


def test_a_ready_saved_under_the_former_duplicate_reading_asks_for_a_new_preview(client, make_case, monkeypatch):
    """Its preview accepted a row that the current reading holds (the respelled row beside a registered
    row whose ordinal differs; formerly two rows of one file under one number and two teller codes,
    which M1 now counts as one payment)."""
    case_id = make_case()
    blob = _respelled_beside_a_registered_row(client, case_id)
    with monkeypatch.context() as former:
        _former_respelling(former)
        view = _former_ready(client, case_id, former, blob)
    assert view["stats"]["accepted"] == 1
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    assert client.post(f"{base}/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.05)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", "posting_identity_repreview", True), job
    assert len(_flows(client, case_id)) == 1
    again = _send(client, case_id, "former.csv", blob)
    assert again["stats"]["accepted"] == 0 and _commit(client, case_id, again)["ok"] == 0
    assert len(_flows(client, case_id)) == 1


@pytest.mark.parametrize("history_bound", [True, False])
def test_the_history_binding_and_the_duplicate_reading_each_ask_for_a_new_preview(client, make_case, monkeypatch, history_bound):
    """In a case with a stored source, a ready bound to neither meets the history check first; one bound to history meets the reading."""
    import json
    from app import db
    from app.services import imports
    case_id = make_case()
    blob = _respelled_beside_a_registered_row(client, case_id)
    with monkeypatch.context() as former:
        _former_respelling(former)
        view = _former_ready(client, case_id, former, blob)
    if not history_bound:
        [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
        request = json.loads(stored["request_json"])
        del request[imports._HISTORY_ADMISSION]
        db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    assert client.post(f"{base}/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.05)
    expected = "posting_identity_repreview" if history_bound else "preview_history_changed"
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", expected, True), job
    assert len(_flows(client, case_id)) == 1
    again = _send(client, case_id, "former.csv", blob)
    assert again["stats"]["accepted"] == 0 and _commit(client, case_id, again)["ok"] == 0
    assert len(_flows(client, case_id)) == 1


def test_a_former_ready_whose_rows_are_all_still_accepted_commits_as_previewed(client, make_case, monkeypatch):
    case_id = make_case()
    blob = _table([[*PAYMENT_HEAD, "本笔支付唯一编号"], [*PAYMENT_ROW, "PAY0001"], [*PAYMENT_ROW, "PAY0002"]], "csv")
    view = _former_ready(client, case_id, monkeypatch, blob)
    result = _commit(client, case_id, view)
    assert (result["ok"], result["rows_dup"]) == (2, 0)


def test_a_former_ready_whose_held_rows_are_held_again_commits_without_a_new_preview(client, make_case):
    """Rows the former preview already held were never accepted: holding them again asks for nothing."""
    import json
    from app import db
    from app.services import import_posting_overlap
    case_id = make_case()
    blob = _respelled_beside_a_registered_row(client, case_id)
    view = _send(client, case_id, "held.csv", blob)
    assert view["stats"]["accepted"] == 0
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    assert request[import_posting_overlap.HOLD]
    del request[import_posting_overlap.POSTING_IDENTITY_KEY]
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    result = _commit(client, case_id, view)
    assert result["ok"] == 0
    assert len(_flows(client, case_id)) == 1
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert [record["disposition"] for record in records] == ["unresolved"]


BANK_HEAD = ["交易时间", "交易流水号", "付款方账号", "付款方户名", "付款方开户行", "收款方账号", "收款方户名", "收款方开户行", "交易金额", "交易币种"]


def test_one_account_number_is_one_account_whatever_its_bank_is_written(client, make_case):
    """A bank renamed, a branch added or a short name: the number alone is the account.

    The bank text stays in each original row; it never splits or marks the
    number. A payment from the number to itself is a move inside the account:
    this table states no way for it, so it is neither income nor expense.
    """
    case_id = make_case()
    banks = ["中国工商银行", "建设银行", "工行城南支行", "ICBC", "", "民生路支行"]
    rows = [[f"2026-04-01 1{index}:00:00", f"SYN-B-{index}", "001122", "SYN-Alice", bank, "SYN-THIRD", "SYN-Carol", "合成丙银行",
             f"{(index + 1) * 10}.00", "CNY"] for index, bank in enumerate(banks)]
    rows.append(["2026-04-01 18:00:00", "SYN-B-LOOP7", "001122", "SYN-Alice", "中国工商银行", "001122", "SYN-Alice", "建设银行", "7.00", "CNY"])
    result = _import(client, case_id, "banks.csv", _table([BANK_HEAD, *rows], "csv"))
    assert (result["ok"], result["rows_dup"]) == (7, 0)
    items = _flows(client, case_id)
    assert {item["payer_account"] for item in items if item["trade_no"] != "SYN-B-LOOP7"} == {"001122"}
    assert next(item["self_account"] for item in items if item["trade_no"] == "SYN-B-LOOP7") == "001122"
    assert sorted(item["amount"] for item in items) == ["10.00", "20.00", "30.00", "40.00", "50.00", "60.00", "7.00"]
    stated = {item["trade_no"]: item["payer_bank"] for item in items}
    assert [stated[f"SYN-B-{index}"] for index in range(len(banks))] == banks
    graph = _graph(client, case_id, [item["id"] for item in items])
    assert sorted(node["account"] for node in graph["nodes"]) == ["001122", "SYN-THIRD"]
    assert all(node.get("status") is None for node in graph["nodes"])
    assert sorted((edge["source"], edge["target"], edge["cnt"], edge["total"]) for edge in graph["edges"]) == [
        ("001122", "SYN-THIRD", 6, "210.00")]
    [inside] = next(node for node in graph["nodes"] if node["account"] == "001122")["terminal_subtotals"]
    assert (inside["direction"], inside["cnt"], inside["amount_totals"]) == ("unknown", 1, [{"currency": "CNY", "amount": "7.00"}])
    registry = client.get(f"/api/v1/cases/{case_id}/resolution")
    assert registry.status_code == 200, registry.text
    assert "fte_" not in registry.text and "institution_" not in registry.text
    assert "fte_" not in client.get(f"/api/v1/cases/{case_id}/flows").text


PAID_HEAD = ["本方账号", "本方户名", "对方账号", "对方户名", "借贷标志", "交易金额", "余额", "交易时间", "交易流水号", "币种", "支付编号"]


def _paid(moment, counter, direction, balance, serial, payment):
    return ["SYN-P-A", "SYN A", counter, f"SYN {counter[-1]}", direction, "100.00", balance, moment, serial, "CNY", payment]


def test_a_second_payment_in_another_file_is_not_folded_by_its_balance_or_its_time_spelling(client, make_case):
    """A pays B 100 (balance 900), receives 100 from C (1000) and pays B 100 again (900) in one second.

    Both payments reuse the local serial number; their payment numbers differ.
    The second file holds only the third row, its time written with a space.
    """
    case_id = make_case()
    moment = "2026-12-01T10:00:00+08:00"
    first = _import(client, case_id, "ledger.csv", _table([PAID_HEAD,
        _paid(moment, "SYN-P-B", "借", "900.00", "BANK20261201001234", "PAY0001"),
        _paid(moment, "SYN-P-C", "贷", "1000.00", "BANK20261201001235", "PAY0003")], "csv"))
    assert (first["ok"], first["rows_dup"]) == (2, 0)
    second = _import(client, case_id, "ledger.csv", _table([PAID_HEAD,
        _paid(moment.replace("T", " "), "SYN-P-B", "借", "900.00", "BANK20261201001234", "PAY0002")], "csv"))
    assert (second["ok"], second["rows_dup"]) == (1, 0)
    items = _flows(client, case_id)
    assert len(items) == 3
    graph = _graph(client, case_id, [item["id"] for item in items])
    paid = [edge for edge in graph["edges"] if (edge["source"], edge["target"]) == ("SYN-P-A", "SYN-P-B")]
    assert [(edge["cnt"], edge["total"]) for edge in paid] == [(2, "200.00")]


_PAID_CASES = iter(range(1, 1000))


def _paid_case(client, make_case, first_rows, second_rows, head=PAID_HEAD):
    """Import one table, then optionally a second one of the same name; report A→B and the second's records."""
    case_id = make_case(f"Synthetic paid case {next(_PAID_CASES)}")
    first = _import(client, case_id, "ledger.csv", _table([head, *first_rows], "csv"))
    second = _send(client, case_id, "ledger.csv", _table([head, *second_rows], "csv")) if second_rows else None
    result = _commit(client, case_id, second) if second else None
    items = _flows(client, case_id)
    graph = _graph(client, case_id, [item["id"] for item in items])
    paid = [(edge["cnt"], edge["total"]) for edge in graph["edges"] if (edge["source"], edge["target"]) == ("SYN-P-A", "SYN-P-B")]
    records = (client.get(f"/api/v1/cases/{case_id}/imports/{second['import_id']}/records").json()["items"] if second else [])
    return first, result, paid, [record["disposition"] for record in records]


MOMENT = "2026-12-01T10:00:00+08:00"
SPACED = MOMENT.replace("T", " ")


@pytest.mark.parametrize("second_moment", [MOMENT, SPACED])
def test_payments_told_apart_by_their_number_stay_two_whatever_the_balance(client, make_case, second_moment):
    """Equal balance, one local serial number, different payment numbers: two payments, in one file or two."""
    rows = [_paid(MOMENT, "SYN-P-B", "借", "900.00", "BANK20261201001234", "PAY0001"),
            _paid(MOMENT, "SYN-P-C", "贷", "1000.00", "BANK20261201001235", "PAY0003")]
    third = _paid(second_moment, "SYN-P-B", "借", "900.00", "BANK20261201001234", "PAY0002")
    first, second, paid, dispositions = _paid_case(client, make_case, rows, [third])
    assert (second["ok"], second["rows_dup"], dispositions, paid) == (1, 0, ["imported"], [(2, "200.00")])
    first, second, paid, _ = _paid_case(client, make_case, [*rows, third], [])
    assert (first["ok"], first["rows_dup"], paid) == (3, 0, [(2, "200.00")])


def test_the_same_payment_exported_again_with_a_space_is_one(client, make_case):
    rows = [_paid(MOMENT, "SYN-P-B", "借", "900.00", "BANK20261201001234", "PAY0001")]
    again = [_paid(SPACED, "SYN-P-B", "借", "900.00", "BANK20261201001234", "PAY0001")]
    first, second, paid, dispositions = _paid_case(client, make_case, rows, again)
    assert (second["ok"], second["rows_dup"], dispositions, paid) == (0, 1, ["duplicate"], [(1, "100.00")])


ORDINAL_HEAD = ["序号", *PAID_HEAD[:-1]]


ORDINAL_BOOK_HEAD = ["序号", "本方账号", "本方户名", "对方账号", "对方户名", "借贷标志", "交易金额", "余额", "交易时间", "币种"]


def _ordinal_row(number, counter, direction, balance):
    return [number, "SYN-P-A", "SYN A", counter, f"SYN {counter[-1]}", direction, "100.00", balance, MOMENT, "CNY"]


def test_an_intervening_credit_restoring_the_balance_does_not_erase_the_second_debit(client, make_case):
    """The same second: 1000 - 100 + 100 - 100 = 900. Both debits moved the balance."""
    case_id = make_case()
    view = _send(client, case_id, "pages.csv", _table([ORDINAL_BOOK_HEAD, _ordinal_row("1", "SYN-P-B", "借", "900.00"),
                                                       _ordinal_row("2", "SYN-P-C", "贷", "1000.00"),
                                                       _ordinal_row("3", "SYN-P-B", "借", "900.00")], "csv"))
    result = _commit(client, case_id, view)
    assert (result["ok"], result["rows_dup"]) == (3, 0)
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert [record["disposition"] for record in records] == ["imported", "imported", "imported"]
    assert sorted(item["payee_account"] for item in _flows(client, case_id)) == ["SYN-P-A", "SYN-P-B", "SYN-P-B"]


def test_rows_of_one_table_numbered_apart_under_different_balances_are_two(client, make_case):
    first, _, paid, _ = _paid_case(client, make_case, [_ordinal_row("1", "SYN-P-B", "借", "900.00"),
                                                       _ordinal_row("2", "SYN-P-B", "借", "800.00")], [], ORDINAL_BOOK_HEAD)
    assert (first["ok"], first["rows_dup"], paid) == (2, 0, [(2, "200.00")])


@pytest.mark.parametrize("first_number,second_number,kind,payments", [
    # An Excel cell cannot state a leading zero, so 000123 beside 123 is no difference. The transaction number and
    # the balance are the same: one payment (posting-identity-v15, row 2; two under the ruling of 2026-12-04).
    ("000123", 123, "xlsx", 1),
    ("PAY0001", "pay0001", "csv", 1), ("PAY0001", "PAY-0001", "csv", 1), ("PAY0001", "NO.PAY0001", "csv", 1),
    ("NO.PAY0001", "PAY0001", "csv", 1),
])
def test_one_payment_number_written_two_ways_is_one_payment(client, make_case, first_number, second_number, kind,
                                                             payments):
    """Another export of the same ledger writes the same payment number another way: one payment, as on main."""
    case_id = make_case()
    first = _import(client, case_id, "ledger.csv", _table([PAID_HEAD,
        _paid(MOMENT, "SYN-P-B", "借", "900.00", "BANK20261201001234", first_number)], "csv"))
    second = _import(client, case_id, f"ledger.{kind}", _table([PAID_HEAD,
        _paid(MOMENT, "SYN-P-B", "借", "900.00", "BANK20261201001234", second_number)], kind))
    assert (first["ok"], second["ok"], second["rows_dup"]) == (1, payments - 1, 2 - payments)
    items = _flows(client, case_id)
    assert [item["amount"] for item in items] == ["100.00"] * payments
    assert len(_sources(client, case_id, items[0]["id"])) == 3 - payments


def test_rows_of_one_table_numbered_apart_under_one_transaction_number_are_one_payment(client, make_case):
    """Ruling D3 (2026-12-04): one mapped transaction number on two rows of equal facts that differ only by
    their ordinal is one payment (formerly both rows held, adding nothing)."""
    row = lambda number, counter, direction, balance, serial: [number, "SYN-P-A", "SYN A", counter, f"SYN {counter[-1]}", direction,
                                                               "100.00", balance, MOMENT, serial, "CNY"]
    first, _, paid, _ = _paid_case(client, make_case, [row("1", "SYN-P-B", "借", "900.00", "BANK20261201001234"),
                                                       row("2", "SYN-P-C", "贷", "1000.00", "BANK20261201001235"),
                                                       row("3", "SYN-P-B", "借", "900.00", "BANK20261201001234")], [], ORDINAL_HEAD)
    assert (first["ok"], first["rows_dup"], paid) == (2, 1, [(1, "100.00")])


def test_a_row_of_another_file_differing_only_by_its_ordinal_and_time_spelling_is_that_row(client, make_case):
    """Another table's ordinal says nothing, and nor does the spelling of the time: the transaction number, the
    balance and the second are the same (posting-identity-v14)."""
    row = lambda number, moment: [number, "SYN-P-A", "SYN A", "SYN-P-B", "SYN B", "借", "100.00", "900.00", moment,
                                  "BANK20261201001234", "CNY"]
    first, second, paid, dispositions = _paid_case(client, make_case, [row("1", MOMENT)], [row("3", SPACED)], ORDINAL_HEAD)
    assert (second["ok"], second["rows_dup"], dispositions, paid) == (0, 1, ["duplicate"], [(1, "100.00")])
    first, second, paid, dispositions = _paid_case(client, make_case, [row("1", MOMENT)], [row("3", MOMENT)], ORDINAL_HEAD)
    assert (second["ok"], second["rows_dup"], dispositions, paid) == (0, 1, ["duplicate"], [(1, "100.00")])


def test_a_number_that_begins_with_no_keeps_its_letters(client, make_case):
    """NOVA1 is no label before VA1: the two numbers differ. Payments are told apart by them where the money went back
    in between and one balance came twice. Without that, across two files, two payment numbers beside one ledger number
    and one balance are counted both and asked (Coordinator, 2026-12-25: nothing may be dropped or doubled silently)."""
    case_id = make_case()
    first = _import(client, case_id, "ledger.csv", _table([PAID_HEAD,
        _paid(MOMENT, "SYN-P-B", "借", "900.00", "BANK20261201001234", "NOVA1")], "csv"))
    second = _import(client, case_id, "ledger.csv", _table([PAID_HEAD,
        _paid(SPACED, "SYN-P-B", "借", "900.00", "BANK20261201001234", "VA1")], "csv"))
    assert (first["ok"], second["ok"], second["rows_dup"]) == (1, 1, 0)
    assert [item["amount"] for item in _flows(client, case_id)] == ["100.00", "100.00"]
    assert asked(client, case_id) == 1
    case_id = make_case("Synthetic paid back in between")
    first = _import(client, case_id, "ledger.csv", _table([PAID_HEAD,
        _paid(MOMENT, "SYN-P-B", "借", "900.00", "BANK20261201001234", "NOVA1"),
        _paid(MOMENT, "SYN-P-C", "贷", "1000.00", "BANK20261201001235", "SYN-BACK1"),
        _paid(MOMENT, "SYN-P-B", "借", "900.00", "BANK20261201001234", "VA1")], "csv"))
    assert (first["ok"], first["rows_dup"]) == (3, 0)


@pytest.mark.parametrize("text,plain", [
    ("NO.PAY0001", "pay0001"), ("No.PAY0001", "pay0001"), ("NO:PAY0001", "pay0001"), ("No\uff1aPAY0001", "pay0001"),
    # Ruling 2026-12-04 (item 1): leading zeros are kept, a cell of digits alone included.
    ("\uff2e\uff2f\uff0ePAY0001", "pay0001"), ("NO0001", "0001"), ("编号PAY0001", "pay0001"), ("PAY-0001", "pay0001"),
    ("000123", "000123"), ("NOVA1", "nova1"), ("VA1", "va1"),
])
def test_the_number_reading_strips_only_a_written_label(text, plain):
    """The reading is now a tuple of runs (ruling 2026-12-03): compare with the plain spelling."""
    from app.services.import_posting_overlap import _number_reading
    assert _number_reading(text) == _number_reading(plain)


@pytest.mark.parametrize("left,right,relation", [
    # Ruling 2026-12-04 (item 2): cut at different places, merged runs read alike: possibly one number.
    ("PAY-1-23", "PAY-12-3", "possible"), ("PAY-1-23", "PAY_1_23", "same"), ("PAY-0001", "PAY0001", "same"),
    ("PAY 1/23", "PAY.1.23", "same"), ("NO.PAY-1-23", "PAY-1-23", "same"), ("PAY-1", "PAY1", "same"),
    # Ruling 2026-12-03 (D1 Z1): "same" is now an equivalence. A boundary one
    # spelling cannot show, or leading zeros inside a digit run, leave the
    # rows pending instead of joining them (formerly "same", not transitive).
    ("PAY-01-23", "PAY-1-23", "possible"), ("PAY-1-23", "PAY123", "possible"), ("PAY123", "PAY-12-3", "possible"),
    ("PAY-0001", "PAY-1", "possible"), ("PAY-0001", "PAY1", "possible"),
])
def test_numbers_written_in_parts_are_read_part_by_part(left, right, relation):
    from app.services.import_posting_overlap import number_relation
    assert number_relation(left, right) == relation
    assert number_relation(right, left) == relation


# Review controls: one payment per row, A→B 100 CNY, no balance and no local serial number.
REVIEW_HEAD = [*PAYMENT_HEAD, "本笔支付唯一编号"]
REVIEW_SPACED = "2026-03-04 09:10:11+08:00"
REVIEW_T = REVIEW_SPACED.replace(" ", "T")


def _review_row(moment, number):
    return [moment, "SYN-PAY-A", "SYN-PAY-B", "100.00", "CNY", number]


@pytest.mark.parametrize("first,second,receipt,paid,sources", [
    ([(REVIEW_SPACED, "PAY-A0001")], [(REVIEW_T, "PAY-A0001")], (0, 1), (1, "100.00"), [2]),
    ([(REVIEW_SPACED, "PAY-A0001")], [(REVIEW_SPACED, "PAY-A0002")], (1, 0), (2, "200.00"), [1, 1]),
    ([(REVIEW_SPACED, "PAY-A0001")], [(REVIEW_T, "PAY-A0002")], (1, 0), (2, "200.00"), [1, 1]),
    ([(REVIEW_SPACED, "PAY-A0001"), (REVIEW_SPACED, "PAY-A0002")],
     [(REVIEW_T, "PAY-A0001"), (REVIEW_T, "PAY-A0002")], (0, 2), (2, "200.00"), [2, 2]),
], ids=["same-number-respelled", "other-number", "other-number-respelled", "both-numbers-respelled"])
def test_a_time_written_with_t_or_a_space_never_changes_which_payment_a_number_names(
        client, make_case, first, second, receipt, paid, sources):
    """Only the date/clock separator or the payment number changes between two files of one name."""
    case_id = make_case()
    _import(client, case_id, "payments.csv", _table([REVIEW_HEAD, *(_review_row(*row) for row in first)], "csv"))
    again = _import(client, case_id, "payments.csv", _table([REVIEW_HEAD, *(_review_row(*row) for row in second)], "csv"))
    assert (again["ok"], again["rows_dup"]) == receipt
    items = _flows(client, case_id)
    [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
    assert (edge["cnt"], edge["total"]) == paid
    rows = [[source["member_row"] for source in _sources(client, case_id, item["id"])] for item in items]
    assert sorted(len(found) for found in rows) == sources
    # Each flow holds one physical row of both files: that row's own payment number.
    assert all(len(set(found)) == 1 for found in rows)


@pytest.mark.parametrize("moment", [REVIEW_SPACED, REVIEW_T])
def test_a_row_without_the_number_meets_two_payments_as_pending_whatever_its_time_spelling(client, make_case, moment):
    case_id = make_case()
    _import(client, case_id, "payments.csv", _table(
        [REVIEW_HEAD, _review_row(REVIEW_SPACED, "PAY-A0001"), _review_row(REVIEW_SPACED, "PAY-A0002")], "csv"))
    view = _send(client, case_id, "plain.csv", _table([PAYMENT_HEAD, _review_row(moment, "")[:-1]], "csv"))
    later = _commit(client, case_id, view)
    # Ruling 2026-12-03 (B1, M1): formerly held; now its own row, pending with both payments.
    assert (later["ok"], later["rows_dup"]) == (1, 0)
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert [record["disposition"] for record in records] == ["imported"]
    items = _flows(client, case_id)
    graph = _graph(client, case_id, [item["id"] for item in items])
    [edge] = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (3, "300.00")
    assert sorted(len(_sources(client, case_id, item["id"])) for item in items) == [1, 1, 1]
    [group] = graph["same_side_pending"]
    assert len(group["open_pairs"]) == 2


def test_a_marked_main_account_keeps_its_flows_when_its_number_is_written_under_another_bank(client, make_case):
    """Review control: 10 under one bank, the account marked main, then 90 under another bank."""
    case_id = make_case()
    row = lambda moment, serial, bank, amount: _table([BANK_HEAD, [moment, serial, "001122", "SYN-Alice", bank,
                                                                   "SYN-X", "SYN-X name", "合成丙银行", amount, "CNY"]], "csv")
    _import(client, case_id, "first.csv", row("2026-04-01 10:00:00", "SYN-M-1", "中国工商银行", "10.00"))
    marked = client.post("/api/main-accounts", json={"case_id": case_id, "account": "001122", "name": "SYN-Alice"})
    assert marked.status_code == 200, marked.text
    later_blob = row("2026-04-01 11:00:00", "SYN-M-2", "中国建设银行", "90.00")
    later_view = _send(client, case_id, "later.csv", later_blob)
    later = _commit(client, case_id, later_view)

    def state():
        items = _flows(client, case_id)
        graph = _graph(client, case_id, [item["id"] for item in items])
        profile = client.get("/api/account-registry/profile", params={"case_id": case_id, "account": "001122"})
        assert profile.status_code == 200, profile.text
        page = profile.json()
        assert {item["payer_account"] for item in items} == {"001122"}
        assert {node["account"]: node["is_main"] for node in graph["nodes"]} == {"001122": 1, "SYN-X": 0}
        [edge] = graph["edges"]
        assert (page["is_main"], page["main_source"], page["has_flows"]) == (True, "manual", True)
        return (edge["cnt"], edge["total"], len(edge["ids"])), (page["out_cnt"], page["out_amt"])

    assert state() == ((2, "100.00", 2), (2, "100.00"))
    withdrawn = client.delete(f"/api/v1/cases/{case_id}/sources/{later_view['import_id']}/operation",
                              params={"expected_batch_id": str(later["batch_id"])})
    assert withdrawn.status_code == 200, withdrawn.text
    assert state() == ((1, "10.00", 1), (1, "10.00"))
    again = _import(client, case_id, "later.csv", later_blob)
    assert (again["ok"], again["rows_dup"]) == (1, 0)
    assert state() == ((2, "100.00", 2), (2, "100.00"))


def _former_bank_split(database, case_id, account, brands, pending=False):
    """Write what an early development build left for one number stated under two banks.

    Those builds (never released) gave each recognized bank of a number its
    own internal entity and pointed that bank's rows at it, or marked the
    number when its banks could not be told apart. They kept the card
    projection version that main still writes, so the version alone does not
    tell such a case apart. The rows match what that build wrote for the
    review's synthetic control.
    """
    from app import evidence_resolution
    if pending:
        details = {"account_number": account, "bank": "", "cards": [], "display_account": account, "entity_id": account,
                   "kind": "account", "name_conflict": False, "names": [], "parent_entity_id": None, "reliable_cards": [],
                   "status": "institution_pending"}
        database.x("insert into resolution_entities values (?,?,'account',?,?,'',?)",
                   [case_id, account, account, account, evidence_resolution._json(details)])
        return
    for flow_id, brand in brands.items():
        key = evidence_resolution._entity_id(brand, "account", account)
        details = {"account_number": account, "bank": brand, "cards": [], "display_account": account, "entity_id": key,
                   "kind": "account", "name_conflict": False, "names": ["SYN-Alice"], "parent_entity_id": None,
                   "reliable_cards": [], "status": "institution_separated"}
        database.x("insert into resolution_entities values (?,?,'account',?,?,?,?)",
                   [case_id, key, account, account, brand, evidence_resolution._json(details)])
        database.x("""insert into resolved_endpoints values
                      (?,?,'payer',?,'institution_separated','conflicting_stated_institution',?,'','missing')""",
                   [case_id, int(flow_id), key, account])


def _reopen(database):
    with database._lock:
        database._con.close()
        database._con = None
    database.con()


def _revisions(database, case_id):
    return [database.q_raw(f"select revision from {table} where case_id=?", [case_id])
            for table in ("resolution_state", "analysis_state")]


@pytest.mark.parametrize("pending", [False, True], ids=["split", "marked"])
def test_a_case_an_early_build_split_by_bank_is_rebuilt_when_main_opens_it(client, database, make_case, pending):
    """Review item 3: such a case reopened with 0 rows on its main account and two unmarked nodes of 10 and 90.

    The startup check rebuilds only a case holding rows that only those
    builds wrote; any other case keeps its projection and its revision.
    """
    case_id, control = make_case(), make_case("Synthetic control")
    row = lambda moment, serial, bank, amount: _table([BANK_HEAD, [moment, serial, "001122", "SYN-Alice", bank,
                                                                   "SYN-X", "SYN-X name", "合成丙银行", amount, "CNY"]], "csv")
    _import(client, case_id, "first.csv", row("2026-04-01 10:00:00", "SYN-M-1", "中国工商银行", "10.00"))
    marked = client.post("/api/main-accounts", json={"case_id": case_id, "account": "001122", "name": "SYN-Alice"})
    assert marked.status_code == 200, marked.text
    _import(client, case_id, "later.csv", row("2026-04-01 11:00:00", "SYN-M-2", "中国建设银行", "90.00"))
    _import(client, control, "control.csv", row("2026-04-01 12:00:00", "SYN-M-3", "中国工商银行", "5.00"))
    items = _flows(client, case_id)
    brand = {"10.00": "工商银行", "90.00": "建设银行"}
    _former_bank_split(database, case_id, "001122", {item["id"]: brand[item["amount"]] for item in items}, pending)
    split = _graph(client, case_id, [item["id"] for item in items])
    assert ({node["account"]: node.get("status") for node in split["nodes"]}["001122"] == "institution_pending" if pending
            else sorted(edge["total"] for edge in split["edges"] if edge["source"].startswith("fte_")) == ["10.00", "90.00"])
    kept = _revisions(database, control)
    before = _revisions(database, case_id)

    _reopen(database)
    graph = _graph(client, case_id, [item["id"] for item in items])
    assert {node["account"]: (node["is_main"], node.get("status")) for node in graph["nodes"]} == {
        "001122": (1, None), "SYN-X": (0, None)}
    assert [(edge["source"], edge["target"], edge["cnt"], edge["total"]) for edge in graph["edges"]] == [
        ("001122", "SYN-X", 2, "100.00")]
    page = client.get("/api/account-registry/profile", params={"case_id": case_id, "account": "001122"}).json()
    assert (page["is_main"], page["out_cnt"], page["out_amt"]) == (True, 2, "100.00")
    registry = client.get(f"/api/v1/cases/{case_id}/resolution")
    assert registry.status_code == 200, registry.text
    assert "fte_" not in registry.text and "institution_" not in registry.text
    # A client still holding the split view is refused a stale export.
    assert _revisions(database, case_id)[1] != before[1]
    assert _revisions(database, control) == kept
    repaired = _revisions(database, case_id)
    _reopen(database)
    assert _revisions(database, case_id) == repaired


def test_a_split_left_on_a_case_without_typed_sources_is_cleared_when_main_opens_it(client, database, make_case, flow_row):
    """Rows written outside the typed import path never reach the identity rebuild; the split goes all the same."""
    case_id = make_case()
    ids = {}
    for amount, bank in (("10.00", "中国工商银行"), ("90.00", "中国建设银行")):
        row = flow_row(trade_no=f"SYN-D-{amount}", payer_account="001122", payer_name="SYN-Alice", payer_bank=bank,
                       payee_account="SYN-X", amount=amount, self_account="", self_name="")
        ids[database.q(f"insert into flows(case_id,{','.join(row)}) values (?,{','.join('?' for _ in row)}) returning id",
                       [case_id, *row.values()])[0]["id"]] = {"10.00": "工商银行", "90.00": "建设银行"}[amount]
    _former_bank_split(database, case_id, "001122", ids)
    _reopen(database)
    graph = _graph(client, case_id, list(ids))
    assert [(edge["source"], edge["target"], edge["cnt"], edge["total"]) for edge in graph["edges"]] == [
        ("001122", "SYN-X", 2, "100.00")]
    assert database.q_raw("select count(*) n from resolved_endpoints where case_id=?", [case_id]) == [{"n": 0}]
    assert database.q_raw("select count(*) n from resolution_entities where case_id=?", [case_id]) == [{"n": 0}]


@pytest.mark.parametrize("heading", ["支付唯一编号", "本笔支付唯一编号"])
def test_two_numbered_payments_stay_two_beside_a_teller_code_that_differs(client, make_case, heading):
    """Review control: the issuer's numbers already tell the rows apart; an unknown column cannot hold them back."""
    case_id = make_case()
    view = _send(client, case_id, "issued.csv", _table([[*PAYMENT_HEAD, heading, "柜员代码"],
                                                        [*PAYMENT_ROW, "PAY-A0001", "A0"], [*PAYMENT_ROW, "PAY-A0002", "A1"]], "csv"))
    result = _commit(client, case_id, view)
    assert (result["ok"], result["rows_dup"]) == (2, 0)
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert [record["disposition"] for record in records] == ["imported", "imported"]
    items = _flows(client, case_id)
    [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "200.00")


FOLDED_HEAD = ["交易时间", "付款方账号", "收款方账号", "交易金额", "交易币种", "本笔支付唯一编号"]
FOLDED_BLOB = _table([FOLDED_HEAD, ["2026-03-04 09:10:11", "SYN-F-A", "SYN-F-B", "13.51", "CNY", "PAY000001"],
                      ["2026-03-04 09:10:11", "SYN-F-A", "SYN-F-B", "13.51", "CNY", "PAY000002"]], "csv")


def _former_fold(client, case_id, monkeypatch):
    """The stored state of an import made before the unmapped-cell rule: R3 linked to R2's flow."""
    from app.services import import_posting_overlap
    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "_unmapped_relation", lambda *args, **kwargs: None)
        # The former rule read no number at all, in one table or across files.
        former.setattr(import_posting_overlap, "vector_relation", lambda *args, **kwargs: "same")
        view = _send(client, case_id, "payments.csv", FOLDED_BLOB)
        receipt = _commit(client, case_id, view)
    assert (receipt["ok"], receipt["rows_dup"]) == (1, 1)
    [item] = _flows(client, case_id)
    assert sorted(source["member_row"] for source in _sources(client, case_id, item["id"])) == [2, 3]
    return view, receipt


def _payment_numbers(client, case_id):
    """{flow id: the C6 payment numbers its remaining source rows state}."""
    numbers = {}
    for item in _flows(client, case_id):
        for source in _sources(client, case_id, item["id"]):
            page = client.get(f"/api/v1/cases/{case_id}/imports/{source['source_id']}/review",
                              params={"member_path": source["member_path"], "view": "all"})
            assert page.status_code == 200, page.text
            [row] = [entry for entry in page.json()["items"] if entry["source_row"] == source["member_row"]]
            [cell] = [cell for cell in row["original"] if cell["column"] == 6]
            numbers.setdefault(item["id"], []).append((source["member_row"], cell["value"]))
    return sorted(sorted(found) for found in numbers.values())


def _canvas_edges(client, case_id, canvas_id):
    graph = client.get("/api/graph", params={"case_id": case_id, "canvas_id": canvas_id})
    assert graph.status_code == 200, graph.text
    return [(edge["cnt"], edge["total"], sorted(str(flow_id) for flow_id in edge["ids"])) for edge in graph.json()["edges"]]


@pytest.mark.parametrize("withdrawn", ["reimport", "first"])
def test_a_reimport_that_restores_a_folded_instruction_keeps_it_whichever_import_is_withdrawn(
        client, make_case, monkeypatch, withdrawn):
    """Review control: an import of the former rule folded R3 into R2's flow; the same bytes are imported again.

    The re-import books R3 as its own flow, and the former import's R3 link
    follows it there, so withdrawing either import leaves both instructions.
    """
    case_id = make_case()
    first_view, first = _former_fold(client, case_id, monkeypatch)
    [folded] = [item["id"] for item in _flows(client, case_id)]
    first_job = client.get(f"/api/v1/cases/{case_id}/imports/{first_view['import_id']}").json()["result"]
    view = _send(client, case_id, "payments.csv", FOLDED_BLOB)
    again = _commit(client, case_id, view)
    [restored] = [item["id"] for item in _flows(client, case_id) if item["id"] != folded]
    assert (again["ok"], again["rows_dup"], again["rows_corrected"]) == (1, 1, 1)
    assert again["source_corrections"] == [{"source_id": first_view["import_id"], "record_no": 2, "member_path": "table.csv",
                                            "source_row": 3, "from_flow_id": folded, "to_flow_id": restored}]
    # The former receipt stays as it was.
    assert client.get(f"/api/v1/cases/{case_id}/imports/{first_view['import_id']}").json()["result"] == first_job
    canvas = client.post("/api/canvases/from-flows", json={
        "case_id": case_id, "name": "synthetic folded", "flow_ids": [int(folded), int(restored)], "snapshot": {}})
    assert canvas.status_code == 200, canvas.text
    canvas_id = canvas.json()["canvas_id"]
    assert _canvas_edges(client, case_id, canvas_id) == [(2, "27.02", sorted([folded, restored]))]

    target_view, target = (view, again) if withdrawn == "reimport" else (first_view, first)
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{target_view['import_id']}/operation",
                             params={"expected_batch_id": str(target["batch_id"])})
    assert response.status_code == 200, response.text
    assert _canvas_edges(client, case_id, canvas_id) == [(2, "27.02", sorted([folded, restored]))]
    assert _payment_numbers(client, case_id) == [[(2, "PAY000001")], [(3, "PAY000002")]]
    package = client.get(f"/api/cases/{case_id}/export")
    assert package.status_code == 200, package.text
    copy = client.post("/api/cases/import", files={"file": ("folded.fundcase", package.content)})
    assert copy.status_code == 200, copy.text
    assert sorted(item["amount"] for item in _flows(client, copy.json()["case_id"])) == ["13.51", "13.51"]


def test_every_former_import_of_the_original_follows_the_restored_instruction(client, make_case, monkeypatch):
    """The original was imported twice under the former rule; both R3 links follow it."""
    case_id = make_case()
    _former_fold(client, case_id, monkeypatch)
    from app.services import import_posting_overlap
    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "_unmapped_relation", lambda *args, **kwargs: None)
        # The former rule read no number at all, in one table or across files.
        former.setattr(import_posting_overlap, "vector_relation", lambda *args, **kwargs: "same")
        assert (_import(client, case_id, "payments.csv", FOLDED_BLOB)["ok"]) == 0
    view = _send(client, case_id, "payments.csv", FOLDED_BLOB)
    again = _commit(client, case_id, view)
    assert (again["ok"], again["rows_dup"], again["rows_corrected"]) == (1, 1, 2)
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": str(again["batch_id"])})
    assert response.status_code == 200, response.text
    assert _payment_numbers(client, case_id) == [[(2, "PAY000001")] * 2, [(3, "PAY000002")] * 2]


def test_a_failed_reimport_leaves_the_former_fold_as_it_was(client, make_case, monkeypatch):
    """The correction is part of the import: when the import fails, nothing of it remains."""
    from app.services import import_posting_overlap, materials
    case_id = make_case()
    first_view, _ = _former_fold(client, case_id, monkeypatch)
    view = _send(client, case_id, "payments.csv", FOLDED_BLOB)
    moved, correct = [], import_posting_overlap.correct_former_folds
    with monkeypatch.context() as failing:
        failing.setattr(import_posting_overlap, "correct_former_folds", lambda *args: moved.extend(correct(*args)) or moved)
        # Fails after the link was moved, before the receipt is written.
        failing.setattr(materials, "register", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("synthetic")))
        base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
        assert client.post(f"{base}/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}).status_code == 200
        deadline = time.monotonic() + 30
        while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
            time.sleep(.05)
    assert (job["stage"], job["error_code"]) == ("error", "import_failed"), job
    assert [entry["source_row"] for entry in moved] == [3]
    [item] = _flows(client, case_id)
    assert sorted((source["source_id"], source["member_row"], source["disposition"]) for source in _sources(client, case_id, item["id"])) == [
        (first_view["import_id"], 2, "imported"), (first_view["import_id"], 3, "duplicate")]


@pytest.mark.parametrize("heading", ["支付唯一编号", "本笔支付唯一编号"])
@pytest.mark.parametrize("numbers,ordinals,receipt,paid", [
    # One issuer number on two rows the table numbers apart: ruling D3 (2026-12-04) makes them one
    # payment (formerly each counted, 200, under a dot).
    (("PAY-A0001", "PAY-A0001"), ("1", "2"), (1, 1), (1, "100.00")),
    # Different issuer numbers: two payments, whatever the ordinals.
    (("PAY-A0001", "PAY-A0002"), ("1", "2"), (2, 0), (2, "200.00")),
    # Every cell equal: one row repeated, folded into one payment as before.
    (("PAY-A0001", "PAY-A0001"), ("1", "1"), (1, 1), (1, "100.00")),
], ids=["same-number-ordinals-apart", "numbers-apart", "all-equal"])
def test_rows_of_one_issuer_list_numbered_apart_by_the_table_are_each_counted(client, make_case, heading, numbers, ordinals, receipt, paid):
    """Review control 8a: one issuer's list, same second A→B 100, no balance and no local serial number."""
    case_id = make_case()
    result = _import(client, case_id, "issued.csv", _table([[*PAYMENT_HEAD, heading, "行号"],
                                                            [*PAYMENT_ROW, numbers[0], ordinals[0]],
                                                            [*PAYMENT_ROW, numbers[1], ordinals[1]]], "csv"))
    assert (result["ok"], result["rows_dup"]) == receipt
    items = _flows(client, case_id)
    [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
    assert (edge["cnt"], edge["total"]) == paid


def _before_expanded_remarks(former):
    """Replay the last grammar before v28 began adding 客户备注 to the booked summary."""
    from app import table_structure_reading as structure
    from app.services import imports

    reading = structure.reading
    former.setattr(structure, "reading", lambda enabled, *a, **kw: reading(26 if enabled is True else enabled, *a, **kw))
    former.setattr(structure, "POLICY", "table-structure-reading-v26")
    former.setitem(imports._READING_GATES, structure.RECEIPT_KEY, (26, structure.REPREVIEW))


@pytest.mark.parametrize("y_first", [False, True])
def test_a_restored_instruction_keeps_its_own_row_when_another_file_repeats_its_number(client, make_case, monkeypatch, y_first):
    """Review control: before the rule, y.csv repeated PAY000002 with an extra remark and folded into one flow too.

    Whichever file wrote that flow keeps it: payments.csv's R2, or y.csv
    (whose number R3 then matches). The row of the re-import that does not
    keep it is restored as its own flow, and the former link of that row
    follows it, so withdrawing the re-import still leaves both instructions.
    """
    from app.services import import_posting_overlap
    case_id = make_case()
    y_blob = _table([[*FOLDED_HEAD, "客户备注"], ["2026-03-04 09:10:11", "SYN-F-A", "SYN-F-B", "13.51", "CNY", "PAY000002", "synthetic note"]], "csv")
    with monkeypatch.context() as former:
        _before_expanded_remarks(former)
        former.setattr(import_posting_overlap, "_unmapped_relation", lambda *args, **kwargs: None)
        # The former rule read no number at all, in one table or across files.
        former.setattr(import_posting_overlap, "vector_relation", lambda *args, **kwargs: "same")
        former.setattr(import_posting_overlap._Standing, "meeting", lambda self, numbers: range(len(self.classes)))
        files = [("y.csv", y_blob), ("payments.csv", FOLDED_BLOB)] if y_first else [("payments.csv", FOLDED_BLOB), ("y.csv", y_blob)]
        receipts = [_import(client, case_id, name, blob) for name, blob in files]
    assert {receipt["readings"]["table_structure"] for receipt in receipts} == {"table-structure-reading-v26"}
    assert sum(receipt["ok"] for receipt in receipts) == 1
    [folded] = [item["id"] for item in _flows(client, case_id)]
    view = _send(client, case_id, "payments.csv", FOLDED_BLOB)
    again = _commit(client, case_id, view)
    assert (again["ok"], again["rows_dup"], again.get("rows_corrected")) == (1, 1, 1)
    [restored] = [item["id"] for item in _flows(client, case_id) if item["id"] != folded]
    # payments.csv's R2 wrote the folded flow and keeps it; after y.csv wrote it, R3 keeps it by its number.
    kept, moved = (3, 2) if y_first else (2, 3)
    assert again["source_corrections"][0]["source_row"] == moved
    rows = {item["id"]: [(source["source_id"] == view["import_id"], source["member_row"])
                         for source in _sources(client, case_id, item["id"])] for item in _flows(client, case_id)}
    assert (True, kept) in rows[folded] and (True, moved) in rows[restored]
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": str(again["batch_id"])})
    assert response.status_code == 200, response.text
    items = _flows(client, case_id)
    [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "27.02")


def _commit_with_own(client, case_id, view, own_column):
    """Re-preview with the own account read from ``own_column``, then confirm."""
    again = client.post(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/preview",
                        json={"mode": view["mode"], "mapping": {**view["mapping"], "self_account": own_column}})
    assert again.status_code == 200, again.text
    return _commit(client, case_id, again.json())


def test_the_row_that_wrote_a_flow_keeps_it_when_its_bytes_wrote_another_flow_too(client, make_case, monkeypatch):
    """The same bytes were imported as the payer's book and as the payee's book: R2 wrote one flow in each.

    A re-import as the payee's book replays R2 onto the payee's flow, which
    R2 wrote too; y.csv's PAY000002 there must not take it for R3.
    """
    from app.services import import_posting_overlap
    case_id = make_case()
    y_blob = _table([[*FOLDED_HEAD, "客户备注"], ["2026-03-04 09:10:11", "SYN-F-A", "SYN-F-B", "13.51", "CNY", "PAY000002", "synthetic note"]], "csv")
    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "_unmapped_relation", lambda *args, **kwargs: None)
        # The former rule read no number at all, in one table or across files.
        former.setattr(import_posting_overlap, "vector_relation", lambda *args, **kwargs: "same")
        for name, blob, own in (("payments.csv", FOLDED_BLOB, "付款方账号"), ("payments.csv", FOLDED_BLOB, "收款方账号"),
                                ("y.csv", y_blob, "收款方账号")):
            _commit_with_own(client, case_id, _send(client, case_id, name, blob), own)
    payee = lambda: sorted(item["id"] for item in _flows(client, case_id) if item["self_account"] == "SYN-F-B")
    [folded] = payee()
    view = _send(client, case_id, "payments.csv", FOLDED_BLOB)
    again = _commit_with_own(client, case_id, view, "收款方账号")
    assert (again["ok"], again["rows_dup"], again.get("rows_corrected")) == (1, 1, 1)
    [restored] = [flow_id for flow_id in payee() if flow_id != folded]
    assert [(entry["source_row"], entry["from_flow_id"], entry["to_flow_id"]) for entry in again["source_corrections"]] == [
        (3, folded, restored)]
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": str(again["batch_id"])})
    assert response.status_code == 200, response.text
    assert payee() == sorted([folded, restored])


LISTED_HEAD = [*PAYMENT_HEAD, "支付唯一编号", "行号"]
LISTED_ROWS = [[*PAYMENT_ROW, "PAY-A0001", "1"], [*PAYMENT_ROW, "PAY-A0001", "2"]]


def _row_ordinals_by_flow(client, case_id):
    """{flow id: the C7 row ordinals its active source rows state}."""
    ordinals = {}
    for item in _flows(client, case_id):
        for source in _sources(client, case_id, item["id"]):
            page = client.get(f"/api/v1/cases/{case_id}/imports/{source['source_id']}/review",
                              params={"member_path": source["member_path"], "view": "all"})
            assert page.status_code == 200, page.text
            [row] = [entry for entry in page.json()["items"] if entry["source_row"] == source["member_row"]]
            [cell] = [cell for cell in row["original"] if cell["column"] == 7]
            ordinals.setdefault(item["id"], set()).add(cell["value"])
    return ordinals


@pytest.mark.parametrize("withdrawn", ["first", "reordered"])
def test_a_list_of_one_number_imported_again_in_another_row_order_adds_nothing(
        client, make_case, withdrawn):
    """Review control: one issuer number on two rows the table numbers 1 and 2, then the same rows swapped.

    Ruling D3 (2026-12-04): one issuer number on rows of one file that differ only by their ordinal is one
    payment, and the swapped file is the same kind of row: it adds nothing, in either withdrawal (formerly,
    under R1, four payments in one pending group). The same bytes uploaded again replay their own rows.
    """
    case_id = make_case()
    first_view = _send(client, case_id, "issued.csv", _table([LISTED_HEAD, *LISTED_ROWS], "csv"))
    first = _commit(client, case_id, first_view)
    assert (first["ok"], first["rows_dup"]) == (1, 1)

    def state():
        items = _flows(client, case_id)
        graph = _graph(client, case_id, [item["id"] for item in items])
        [edge] = graph["edges"]
        ordinals = _row_ordinals_by_flow(client, case_id)
        # The one payment holds the rows of both ordinals (D3; formerly one flow per ordinal).
        assert list(ordinals.values()) == [{"1", "2"}]
        return edge["cnt"], edge["total"], sum(len(group["open_pairs"]) for group in graph["same_side_pending"])

    reordered_blob = _table([LISTED_HEAD, *LISTED_ROWS[::-1]], "csv")
    reordered_view = _send(client, case_id, "issued.csv", reordered_blob)
    reordered = _commit(client, case_id, reordered_view)
    assert (reordered["ok"], reordered["rows_dup"]) == (0, 2)
    assert state() == (1, "100.00", 0)

    view, receipt, blob = ((first_view, first, _table([LISTED_HEAD, *LISTED_ROWS], "csv")) if withdrawn == "first"
                           else (reordered_view, reordered, reordered_blob))
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": str(receipt["batch_id"])})
    assert response.status_code == 200, response.text
    assert state() == (1, "100.00", 0)
    again = _import(client, case_id, "issued.csv", blob)
    assert (again["ok"], again["rows_dup"]) == (0, 2)
    assert state() == (1, "100.00", 0)
    again = _import(client, case_id, "issued.csv", blob)
    assert (again["ok"], again["rows_dup"]) == (0, 2)
    assert state() == (1, "100.00", 0)


@pytest.mark.parametrize("numbers,receipt,paid", [
    # The 1st batch's 23rd payment and the 12th batch's 3rd: two numbers.
    (("PAY-1-23", "PAY-12-3"), (2, 0), (2, "200.00")),
    # Another separator: one number.
    (("PAY-1-23", "PAY_1_23"), (1, 1), (1, "100.00")),
    # A leading zero of a digit segment: formerly one number; ruling 2026-12-03
    # (D1 Z1) counts both and leaves the pair pending.
    (("PAY-01-23", "PAY-1-23"), (2, 0), (2, "200.00")),
    # Only one side written with a separator: compared without separators, as before.
    (("PAY-0001", "PAY0001"), (1, 1), (1, "100.00")),
], ids=["segments-apart", "separator-kind", "segment-zero", "one-side-separated"])
@pytest.mark.parametrize("files", ["one-table", "two-files"])
def test_segmented_payment_numbers_are_compared_segment_by_segment(client, make_case, numbers, receipt, paid, files):
    """Review control: one issuer, the same second A→B 100, numbers of a batch and a payment within it."""
    case_id = make_case()
    head = [*PAYMENT_HEAD, "支付唯一编号"]
    if files == "one-table":
        result = _import(client, case_id, "segmented.csv",
                         _table([head, [*PAYMENT_ROW, numbers[0]], [*PAYMENT_ROW, numbers[1]]], "csv"))
        assert (result["ok"], result["rows_dup"]) == receipt
    else:
        first = _import(client, case_id, "segmented.csv", _table([head, [*PAYMENT_ROW, numbers[0]]], "csv"))
        second = _import(client, case_id, "segmented.csv", _table([head, [*PAYMENT_ROW, numbers[1]]], "csv"))
        assert (first["ok"] + second["ok"], second["rows_dup"]) == receipt
    items = _flows(client, case_id)
    [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
    assert (edge["cnt"], edge["total"]) == paid


def _listed(ordinals):
    return _table([LISTED_HEAD, *([*PAYMENT_ROW, "PAY-A0001", ordinal] for ordinal in ordinals)], "csv")


@pytest.mark.parametrize("first_ordinals,second_ordinals", [
    (("1", "2"), ("5", "6")),            # another export of the list, numbered anew
    (("1", "2"), ("5", "6", "7")),       # ... holding one row more
    (("1", "2", "3"), ("5", "6")),       # ... holding one row fewer
    (("1", "2"), ("1", "2", "3")),       # the same list with a row appended
], ids=["renumbered", "renumbered-longer", "renumbered-shorter", "appended"])
@pytest.mark.parametrize("withdrawn", ["first", "second"])
def test_files_of_one_number_are_one_payment_whichever_is_withdrawn(client, make_case, first_ordinals, second_ordinals, withdrawn):
    """Row ordinals are not comparable across files.

    Ruling D3 (2026-12-04): one issuer number on rows of one file that differ only by their ordinal is one
    payment, and files align as multisets (R1 yields): every file here is one payment of PAY-A0001, so
    the case holds one payment, no dot, whichever file is withdrawn and uploaded again (formerly, under
    R1, every row counted in one pending group).
    """
    case_id = make_case()
    files = {"first": _listed(first_ordinals), "second": _listed(second_ordinals)}
    first_view = _send(client, case_id, "issued.csv", files["first"])
    first = _commit(client, case_id, first_view)
    second_view = _send(client, case_id, "issued.csv", files["second"])
    second = _commit(client, case_id, second_view)
    most = 1

    def paid():
        items = _flows(client, case_id)
        [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
        return edge["cnt"], edge["total"]

    assert (first["ok"], first["rows_dup"]) == (1, len(first_ordinals) - 1)
    assert (second["ok"], second["rows_dup"]) == (0, len(second_ordinals))
    assert paid() == (most, f"{most}00.00")

    view, receipt = (first_view, first) if withdrawn == "first" else (second_view, second)
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": str(receipt["batch_id"])})
    assert response.status_code == 200, response.text
    assert paid() == (1, "100.00")
    count = len(first_ordinals if withdrawn == "first" else second_ordinals)
    again = _import(client, case_id, "issued.csv", files[withdrawn])
    assert (again["ok"], again["rows_dup"]) == (0, count)
    assert paid() == (most, f"{most}00.00")
    items = _flows(client, case_id)
    assert _graph(client, case_id, [item["id"] for item in items])["same_side_pending"] == []


def test_a_list_uploaded_again_as_it_was_keeps_its_rows_on_their_flows(client, make_case):
    """Review control: X states ordinals 1, 2; Y states 8, 7; V states 2, 7. Y is then uploaded again unchanged.

    Ruling D3 (2026-12-04): each list's two rows of one number are one payment and the lists align as
    multisets: one payment (formerly, under R1, six). Y's rows replay their own flow: nothing is added
    or moved, and withdrawing that upload keeps the payment.
    """
    case_id = make_case()
    x = _import(client, case_id, "issued.csv", _listed(("1", "2")))
    y_blob = _listed(("8", "7"))
    y = _import(client, case_id, "issued.csv", y_blob)
    v = _import(client, case_id, "issued.csv", _listed(("2", "7")))
    assert [(receipt["ok"], receipt["rows_dup"]) for receipt in (x, y, v)] == [(1, 1), (0, 2), (0, 2)]
    view = _send(client, case_id, "issued.csv", y_blob)
    again = _commit(client, case_id, view)
    assert (again["ok"], again["rows_dup"], again.get("rows_corrected", 0)) == (0, 2, 0)

    def paid():
        items = _flows(client, case_id)
        [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
        return edge["cnt"], edge["total"]

    assert paid() == (1, "100.00")
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": str(again["batch_id"])})
    assert response.status_code == 200, response.text
    assert paid() == (1, "100.00")


@pytest.mark.parametrize("numbers,payments", [
    # PAY123 may be PAY-1-23 or PAY-12-3, two numbers: counted on its own, pending with both.
    (("PAY123", "PAY-1-23", "PAY-12-3"), 3),
    (("PAY123", "PAY-1-23", "PAY-12-3", "PAY999"), 4),
    # Ruling 2026-12-03 (D1 Z1): formerly PAY-1-23, PAY-01-23 and PAY123 were one
    # number (1 payment, not transitive); now only equal spellings are one, and
    # a leading zero or a boundary one spelling cannot show leaves the rows pending.
    (("PAY-1-23", "PAY123", "PAY-01-23"), 3),
    (("PAY-1-23", "PAY123", "PAY-01-23", "PAY-12-3"), 4),
    (("PAY-0001", "PAY0001", "PAY-0002"), 2),
    # Formerly 3: PAY-0001 is PAY0001 and PAY-1 is PAY1 (equal runs), two numbers pending.
    (("PAY-0001", "PAY-1", "PAY0001", "PAY1"), 2),
], ids=["ambiguous", "ambiguous-beside-another", "one-number", "ambiguous-beside-one-number", "leading-zeros",
        "two-pieces-of-one-number"])
@pytest.mark.parametrize("order", ["as-listed", "reversed", "rotated"])
def test_a_number_that_reads_as_two_numbers_of_its_table_is_counted_on_its_own(client, make_case, numbers, payments, order):
    """Within one table region of equal facts, the count never depends on the row order or on unrelated rows."""
    rows = {"as-listed": numbers, "reversed": numbers[::-1], "rotated": (*numbers[1:], numbers[0])}[order]
    case_id = make_case()
    result = _import(client, case_id, "segmented.csv", _table([[*PAYMENT_HEAD, "支付唯一编号"],
                                                               *([*PAYMENT_ROW, number] for number in rows)], "csv"))
    assert (result["ok"], result["rows_dup"]) == (payments, len(numbers) - payments)
    items = _flows(client, case_id)
    [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
    assert (edge["cnt"], edge["total"]) == (payments, f"{payments}00.00")


@pytest.mark.parametrize("order", ["b-then-a", "a-then-b"])
@pytest.mark.parametrize("withdrawn", ["earlier", "later"])
def test_two_lists_folded_by_the_former_rule_uploaded_again_keep_the_one_payment(client, make_case, monkeypatch, order, withdrawn):
    """Review control: before the rule, B (ordinals 1, 2) and then A (5, 6) of one number folded into one flow.

    Ruling D3 (2026-12-04): each list's two rows of one number are one payment and the lists align as
    multisets, so that former fold is what the rule decides: uploading both again unchanged, in either
    order, replays every row onto it, moves nothing and keeps one payment through a withdrawal (formerly,
    under R1, the re-uploads restored all four rows as four payments).
    """
    from app.services import import_posting_overlap
    case_id = make_case()
    blobs = {"b": _listed(("1", "2")), "a": _listed(("5", "6"))}
    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "_unmapped_relation", lambda *args, **kwargs: None)
        # The former rule read no number at all, in one table or across files.
        former.setattr(import_posting_overlap, "vector_relation", lambda *args, **kwargs: "same")
        assert [(receipt["ok"], receipt["rows_dup"]) for receipt in
                (_import(client, case_id, "issued.csv", blobs[name]) for name in ("b", "a"))] == [(1, 1), (0, 2)]

    def paid():
        items = _flows(client, case_id)
        [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
        return edge["cnt"], edge["total"]

    assert paid() == (1, "100.00")
    uploads = []
    for name in (("b", "a") if order == "b-then-a" else ("a", "b")):
        view = _send(client, case_id, "issued.csv", blobs[name])
        uploads.append((view, _commit(client, case_id, view)))
    assert [(receipt["ok"], receipt["rows_dup"], receipt.get("rows_corrected", 0)) for _, receipt in uploads] == [(0, 2, 0)] * 2
    assert paid() == (1, "100.00")
    view, receipt = uploads[0 if withdrawn == "earlier" else 1]
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": str(receipt["batch_id"])})
    assert response.status_code == 200, response.text
    assert paid() == (1, "100.00")


@pytest.mark.parametrize("numbers,payments", [
    (("PAY-1-23", "PAY-12-3", "PAY123"), 3),
    (("PAY-1-23", "PAY-12-3", "PAY123", "PAY999"), 4),
    # Formerly 3; ruling 2026-12-03 (D1 Z1): PAY-01-23 is a row of its own, pending.
    (("PAY-1-23", "PAY123", "PAY-01-23", "PAY-12-3"), 4),
    (("PAY-0001", "PAY0001", "PAY-0002"), 2),
], ids=["ambiguous", "ambiguous-beside-another", "ambiguous-beside-one-number", "leading-zeros"])
@pytest.mark.parametrize("copy", ["xlsx", "reversed", "rotated"])
def test_another_copy_of_a_table_with_an_ambiguous_number_adds_nothing(client, make_case, numbers, payments, copy):
    """Review control: the same rows again, saved as xlsx or in another row order.

    A registered row states the same number only as this table's region
    reads it, so the copy adds nothing, and withdrawing and uploading it
    again changes nothing either.
    """
    case_id = make_case()
    head = [*PAYMENT_HEAD, "支付唯一编号"]
    first = _import(client, case_id, "segmented.csv", _table([head, *([*PAYMENT_ROW, number] for number in numbers)], "csv"))
    assert first["ok"] == payments
    rows = {"xlsx": numbers, "reversed": numbers[::-1], "rotated": (*numbers[1:], numbers[0])}[copy]
    kind = "xlsx" if copy == "xlsx" else "csv"
    blob = _table([head, *([*PAYMENT_ROW, number] for number in rows)], kind)

    def paid():
        items = _flows(client, case_id)
        [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
        return edge["cnt"], edge["total"]

    view = _send(client, case_id, f"copy.{kind}", blob)
    again = _commit(client, case_id, view)
    assert (again["ok"], again["rows_dup"]) == (0, len(numbers))
    assert paid() == (payments, f"{payments}00.00")
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": str(again["batch_id"])})
    assert response.status_code == 200, response.text
    assert paid() == (payments, f"{payments}00.00")
    assert (_import(client, case_id, f"copy.{kind}", blob)["ok"]) == 0
    assert paid() == (payments, f"{payments}00.00")


NUMBERED_HEAD = [*PAYMENT_HEAD, "支付唯一编号"]


def _numbered(numbers, kind="csv"):
    return _table([NUMBERED_HEAD, *([*PAYMENT_ROW, number] for number in numbers)], kind)


def _payments_on_one_number_each(client, case_id):
    """Payments on the canvas, after checking every flow holds one number spelled alike.

    Ruling 2026-12-03: a row joins a flow only when its number reads as every
    row's of that flow (equal canonical runs).
    """
    from app.services.import_posting_overlap import number_relation
    for found in _payment_numbers(client, case_id):
        values = [value for _, value in found]
        assert all(number_relation(values[0], value) == "same" for value in values), found
    items = _flows(client, case_id)
    if not items:
        return 0
    [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
    return edge["cnt"]


@pytest.mark.parametrize("order", ["ABC", "ACB", "BAC", "BCA", "CAB", "CBA"])
def test_a_number_that_reads_as_numbers_of_two_other_files_never_joins_them(client, make_case, order):
    """Review control: A states PAY-1-23, B PAY-12-3, C PAY123 and PAY999, in any order.

    PAY123 may be either earlier number, which are two: it never puts them
    on one flow. Ruling 2026-12-03: formerly 3 or 4 by order; now always 4,
    PAY123 pending with both (tests/test_same_side_pending.py).
    """
    case_id = make_case()
    files = {"A": ("PAY-1-23",), "B": ("PAY-12-3",), "C": ("PAY123", "PAY999")}
    for name in order:
        _import(client, case_id, f"{name}.csv", _numbered(files[name]))
    assert _payments_on_one_number_each(client, case_id) == 4


@pytest.mark.parametrize("pair_first", [True, False])
@pytest.mark.parametrize("withdrawn", ["pair", "single"])
def test_a_number_in_one_piece_beside_two_registered_numbers_it_reads_as_is_its_own(client, make_case, pair_first, withdrawn):
    """Review control: [PAY-1-23, PAY-12-3] and a table of PAY123 alone, in either order: three payments.

    Withdrawing either table and uploading it again returns to three.
    """
    case_id = make_case()
    files = {"pair": _numbered(("PAY-1-23", "PAY-12-3")), "single": _numbered(("PAY123",))}
    receipts = {}
    for name in (("pair", "single") if pair_first else ("single", "pair")):
        view = _send(client, case_id, f"{name}.csv", files[name])
        receipts[name] = (view, _commit(client, case_id, view))
    assert _payments_on_one_number_each(client, case_id) == 3
    view, receipt = receipts[withdrawn]
    response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                             params={"expected_batch_id": str(receipt["batch_id"])})
    assert response.status_code == 200, response.text
    assert _payments_on_one_number_each(client, case_id) == (1 if withdrawn == "pair" else 2)
    _import(client, case_id, f"{withdrawn}.csv", files[withdrawn])
    assert _payments_on_one_number_each(client, case_id) == 3


def test_files_of_numbers_in_parts_and_in_one_piece_never_join_two_numbers(client, make_case):
    """Random files of a few spellings, csv or xlsx, one withdrawn and uploaded again, under a fixed seed."""
    import random
    rng = random.Random(20261203)
    spellings = ["PAY-1-23", "PAY-12-3", "PAY123", "PAY-01-23", "PAY999", "PAY_12_3"]
    for round_number in range(6):
        case_id = make_case(f"Synthetic spellings {round_number}")
        imports = []
        for file_number in range(3):
            kind = rng.choice(["csv", "xlsx"])
            blob = _numbered(rng.sample(spellings, rng.randint(1, 3)), kind)
            view = _send(client, case_id, f"f{file_number}.{kind}", blob)
            imports.append((view, _commit(client, case_id, view), kind, blob))
            _payments_on_one_number_each(client, case_id)
        view, receipt, kind, blob = rng.choice(imports)
        response = client.delete(f"/api/v1/cases/{case_id}/sources/{view['import_id']}/operation",
                                 params={"expected_batch_id": str(receipt["batch_id"])})
        assert response.status_code == 200, response.text
        _payments_on_one_number_each(client, case_id)
        _import(client, case_id, f"again.{kind}", blob)
        _payments_on_one_number_each(client, case_id)
