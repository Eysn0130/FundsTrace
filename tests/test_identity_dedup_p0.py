"""Case identity and duplicate decisions keep every synthetic source observation."""
import io
import time

import openpyxl
import pytest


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
        time.sleep(.01)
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


def test_rows_differing_only_in_an_unmapped_remark_stay_one_flow(client, make_case):
    """A free remark beside the mapped summary is no evidence of a second settlement."""
    case_id = make_case()
    blob = _table([[*PAYMENT_HEAD, "摘要", "客户备注"], [*PAYMENT_ROW, "synthetic", "first note"],
                   [*PAYMENT_ROW, "synthetic", "second note"]], "csv")
    result = _import(client, case_id, "remarks.csv", blob)
    assert (result["ok"], result["rows_dup"]) == (1, 1)


def test_rows_differing_in_a_column_of_unknown_role_stay_pending(client, make_case):
    """Nothing says whether a teller code separates two postings: neither row adds money."""
    case_id = make_case()
    blob = _table([[*PAYMENT_HEAD, "柜员代码"], [*PAYMENT_ROW, "T01"], [*PAYMENT_ROW, "T02"]], "csv")
    view = _send(client, case_id, "tellers.csv", blob)
    result = _commit(client, case_id, view)
    assert result["ok"] == 0
    assert _flows(client, case_id) == []
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert [record["disposition"] for record in records] == ["unresolved", "unresolved"]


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


def _book(own, own_name, other, other_name, direction):
    return _table([BOOK_HEAD, [own, own_name, other, other_name, direction, "100.00", "500.00",
                               "2026-02-03 11:12:13", "SYN-SHARED-0001", "CNY", "synthetic transfer"]], "csv")


@pytest.mark.parametrize("payer_first", [True, False])
def test_each_ledger_keeps_its_own_observation_after_the_other_is_withdrawn(client, make_case, payer_first):
    """Payer's book and payee's book state the same number, second, amount and a coincidentally equal balance."""
    case_id = make_case()
    books = [("payer.csv", _book("SYN-L-A", "SYN payer", "SYN-L-B", "SYN payee", "借"), "SYN-L-A"),
             ("payee.csv", _book("SYN-L-B", "SYN payee", "SYN-L-A", "SYN payer", "贷"), "SYN-L-B")]
    if not payer_first:
        books.reverse()
    receipts = [_import(client, case_id, name, blob) for name, blob, _ in books]
    assert [(receipt["ok"], receipt["rows_dup"]) for receipt in receipts] == [(1, 0), (1, 0)]
    items = _flows(client, case_id)
    assert sorted(item["self_account"] for item in items) == ["SYN-L-A", "SYN-L-B"]
    assert {(item["payer_account"], item["payee_account"], item["amount"]) for item in items} == {("SYN-L-A", "SYN-L-B", "100.00")}
    # Whether the two books describe one transfer is a statistics decision: counted once, both rows kept.
    [edge] = _graph(client, case_id, [item["id"] for item in items])["edges"]
    assert (edge["cnt"], edge["total"], len(edge["ids"])) == (1, "100.00", 2)

    first_owner = books[0][2]
    first = next(item for item in items if item["self_account"] == first_owner)
    [origin] = _sources(client, case_id, first["id"])
    withdrawn = client.delete(f"/api/v1/cases/{case_id}/sources/{origin['source_id']}/operation",
                              params={"expected_batch_id": str(receipts[0]["batch_id"])})
    assert withdrawn.status_code == 200, withdrawn.text
    [remaining] = _flows(client, case_id)
    assert remaining["self_account"] == books[1][2]
    assert remaining["balance"] == "500.00"


BANK_HEAD = ["交易时间", "交易流水号", "付款方账号", "付款方户名", "付款方开户行", "收款方账号", "收款方户名", "收款方开户行", "交易金额", "交易币种"]


def test_equal_account_numbers_at_two_banks_stay_separate_endpoints(client, make_case):
    """Bank One's 001122 and Bank Two's 001122 are different books; the 7.00 row links them."""
    case_id = make_case()
    one, two, third = "中国工商银行", "建设银行城南支行", "合成丙银行"
    blob = _table([BANK_HEAD,
        ["2026-04-01 10:00:00", "SYN-B-1", "001122", "SYN-Alice", one, "SYN-THIRD", "SYN-Carol", third, "10.00", "CNY"],
        ["2026-04-01 11:00:00", "SYN-B-2", "001122", "SYN-Zed", two, "SYN-THIRD", "SYN-Carol", third, "90.00", "CNY"],
        ["2026-04-01 12:00:00", "SYN-B-3", "001122", "SYN-Alice", one, "001122", "SYN-Zed", two, "7.00", "CNY"]], "csv")
    result = _import(client, case_id, "banks.csv", blob)
    assert result["ok"] == 3
    graph = _graph(client, case_id, [item["id"] for item in _flows(client, case_id)])
    assert len(graph["nodes"]) == 3
    assert len(graph["edges"]) == 3
    assert sorted((edge["cnt"], edge["total"]) for edge in graph["edges"]) == [(1, "10.00"), (1, "7.00"), (1, "90.00")]
    seven = next(edge for edge in graph["edges"] if edge["total"] == "7.00")
    assert seven["source"] != seven["target"]
    stated = sorted((node.get("display_account") or node["account"], node.get("bank") or "") for node in graph["nodes"])
    assert stated == sorted([("001122", "工商银行"), ("001122", "建设银行"), ("SYN-THIRD", "")])
    registry = client.get(f"/api/v1/cases/{case_id}/resolution")
    assert registry.status_code == 200, registry.text
    assert sorted((entity["account_number"], entity["bank"], entity["status"]) for entity in registry.json()["entities"]) == sorted([
        ("001122", "工商银行", "institution_separated"), ("001122", "建设银行", "institution_separated")])


def test_two_bank_spellings_of_one_institution_keep_one_endpoint(client, make_case):
    """A branch name containing its bank's name states the same institution."""
    case_id = make_case()
    blob = _table([BANK_HEAD,
        ["2026-04-02 10:00:00", "SYN-V-1", "003344", "SYN-Dora", "合成丁银行", "SYN-V-THIRD", "SYN-Eve", "合成丙银行", "11.00", "CNY"],
        ["2026-04-02 11:00:00", "SYN-V-2", "003344", "SYN-Dora", "合成丁银行股份有限公司城南支行", "SYN-V-THIRD", "SYN-Eve", "合成丙银行", "22.00", "CNY"],
        ["2026-04-02 12:00:00", "SYN-V-3", "003344", "SYN-Dora", "", "SYN-V-THIRD", "SYN-Eve", "合成丙银行", "33.00", "CNY"]], "csv")
    _import(client, case_id, "spellings.csv", blob)
    graph = _graph(client, case_id, [item["id"] for item in _flows(client, case_id)])
    assert sorted(node["account"] for node in graph["nodes"]) == ["003344", "SYN-V-THIRD"]
    [edge] = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (3, "66.00")


def test_a_row_stating_no_institution_stays_on_the_bare_number(client, make_case):
    """Nothing attributes an unlabelled row to either of two conflicting books."""
    case_id = make_case()
    blob = _table([BANK_HEAD,
        ["2026-04-03 10:00:00", "SYN-U-1", "005566", "SYN-Finn", "中国工商银行", "SYN-U-THIRD", "SYN-Gus", "", "1.00", "CNY"],
        ["2026-04-03 11:00:00", "SYN-U-2", "005566", "SYN-Hale", "建设银行城南支行", "SYN-U-THIRD", "SYN-Gus", "", "2.00", "CNY"],
        ["2026-04-03 12:00:00", "SYN-U-3", "005566", "SYN-Finn", "", "SYN-U-THIRD", "SYN-Gus", "", "4.00", "CNY"]], "csv")
    _import(client, case_id, "unlabelled.csv", blob)
    graph = _graph(client, case_id, [item["id"] for item in _flows(client, case_id)])
    banks = sorted((node.get("display_account") or node["account"], node.get("bank") or "") for node in graph["nodes"])
    assert banks == sorted([("005566", ""), ("005566", "建设银行"), ("005566", "工商银行"), ("SYN-U-THIRD", "")])
    assert sorted(edge["total"] for edge in graph["edges"]) == ["1.00", "2.00", "4.00"]


def test_withdrawing_one_bank_restores_the_single_endpoint(client, make_case):
    case_id = make_case()
    row = lambda number, name, bank, amount: _table([BANK_HEAD, [
        "2026-04-04 10:00:00", number, "007788", name, bank, "SYN-W-THIRD", "SYN-Ivy", "", amount, "CNY"]], "csv")
    first = _import(client, case_id, "one.csv", row("SYN-W-1", "SYN-Jan", "中国工商银行", "5.00"))
    second = _send(client, case_id, "two.csv", row("SYN-W-2", "SYN-Kit", "建设银行城南支行", "6.00"))
    receipt = _commit(client, case_id, second)
    assert {item["payer_account"] for item in _flows(client, case_id)} != {"007788"}
    withdrawn = client.delete(f"/api/v1/cases/{case_id}/sources/{second['import_id']}/operation",
                              params={"expected_batch_id": str(receipt["batch_id"])})
    assert withdrawn.status_code == 200, withdrawn.text
    assert first["ok"] == 1
    assert [item["payer_account"] for item in _flows(client, case_id)] == ["007788"]


def test_a_database_written_before_the_rule_is_separated_when_it_opens(client, make_case, database):
    from app import evidence_resolution
    case_id = make_case()
    blob = _table([BANK_HEAD,
        ["2026-04-05 10:00:00", "SYN-O-1", "009900", "SYN-Lux", "中国工商银行", "SYN-O-THIRD", "SYN-Moe", "", "3.00", "CNY"],
        ["2026-04-05 11:00:00", "SYN-O-2", "009900", "SYN-Ned", "建设银行城南支行", "SYN-O-THIRD", "SYN-Moe", "", "4.00", "CNY"]], "csv")
    _import(client, case_id, "older.csv", blob)
    database.x("delete from resolved_endpoints where case_id=?", [case_id])
    database.x("delete from resolution_entities where case_id=?", [case_id])
    assert {item["payer_account"] for item in _flows(client, case_id)} == {"009900"}
    database.x("delete from resolution_projection_versions where case_id=0")
    assert evidence_resolution.ensure_institution_projection() is True
    assert len({item["payer_account"] for item in _flows(client, case_id)}) == 2
    assert database.q("select count(*) n from resolved_endpoints where case_id=?", [case_id])[0]["n"] == 2


def test_the_one_time_scan_is_skipped_once_its_mark_exists(client, make_case, database, monkeypatch):
    from app import evidence_resolution
    make_case()
    assert database.q("select card_version from resolution_projection_versions where case_id=0") == [
        {"card_version": evidence_resolution.INSTITUTION_SCAN}]
    scans = []
    monkeypatch.setattr(evidence_resolution, "_institution_conflicts", lambda rows: scans.append(1) or ({}, set()))
    monkeypatch.setattr(evidence_resolution, "_STATED_INSTITUTIONS", "select error('the scan must not run') {scope}")
    assert evidence_resolution.ensure_institution_projection() is False
    assert scans == []


@pytest.mark.parametrize("names", [
    ("中国农业银行", "农业银行城南支行", "农行"),
    ("中国工商银行股份有限公司", "工行合成路分理处"),
    ("合成县农村信用合作联社", "合成农村商业银行股份有限公司", "合成农商行营业部"),
    ("中国邮政储蓄银行", "邮储银行合成营业室"),
])
def test_spellings_of_one_institution_are_never_separated(client, make_case, names):
    case_id = make_case()
    blob = _table([BANK_HEAD, *(
        [f"2026-04-06 1{index}:00:00", f"SYN-S-{index}", "002211", "SYN-Pat", name, "SYN-S-THIRD", "SYN-Quin", "", "5.00", "CNY"]
        for index, name in enumerate(names))], "csv")
    _import(client, case_id, "spellings.csv", blob)
    graph = _graph(client, case_id, [item["id"] for item in _flows(client, case_id)])
    assert sorted(node["account"] for node in graph["nodes"]) == ["002211", "SYN-S-THIRD"]
    assert [node.get("status") for node in graph["nodes"] if node["account"] == "002211"] == [None]
    assert [edge["cnt"] for edge in graph["edges"]] == [len(names)]


def test_names_that_may_be_two_institutions_stay_together_marked_for_review(client, make_case):
    """Neither name is a recognized bank and they share part of their wording: not certainly two."""
    case_id = make_case()
    blob = _table([BANK_HEAD,
        ["2026-04-07 10:00:00", "SYN-M-1", "004455", "SYN-Rae", "合成甲银行", "SYN-M-THIRD", "SYN-Sol", "", "8.00", "CNY"],
        ["2026-04-07 11:00:00", "SYN-M-2", "004455", "SYN-Rae", "合成乙银行", "SYN-M-THIRD", "SYN-Sol", "", "9.00", "CNY"]], "csv")
    _import(client, case_id, "maybe.csv", blob)
    graph = _graph(client, case_id, [item["id"] for item in _flows(client, case_id)])
    nodes = {node["account"]: node for node in graph["nodes"]}
    assert sorted(nodes) == ["004455", "SYN-M-THIRD"]
    assert nodes["004455"]["status"] == "institution_pending"
    assert nodes["004455"]["name"] == "SYN-Rae" and nodes["SYN-M-THIRD"].get("status") is None
    [edge] = graph["edges"]
    assert (edge["cnt"], edge["total"]) == (2, "17.00")
    for path in (f"/api/v1/cases/{case_id}/resolution", f"/api/account-registry?case_id={case_id}&q=004455",
                 f"/api/account-registry/profile?case_id={case_id}&account=004455",
                 f"/api/accounts/004455/profile?case_id={case_id}", f"/api/main-accounts/candidates?case_id={case_id}"):
        assert client.get(path).status_code == 200, path
    registry = client.get(f"/api/account-registry?case_id={case_id}&q=004455").json()["items"]
    assert [item["account"] for item in registry] == ["004455"]
    suggested = client.get(f"/api/account-suggestions?case_id={case_id}&q=004455").json()["items"]
    assert [item["account"] for item in suggested] == ["004455"]


def _stated(client, case_id, account, names, own_rows=()):
    blob = _table([BANK_HEAD, *(
        [f"2026-04-08 1{index}:00:00", f"SYN-N-{index}", account, "SYN-Tia", name, "SYN-N-THIRD", "SYN-Uma", "", "5.00", "CNY"]
        for index, name in enumerate(names))], "csv")
    _import(client, case_id, "stated.csv", blob)
    graph = _graph(client, case_id, [item["id"] for item in _flows(client, case_id)])
    return {node["account"]: node for node in graph["nodes"]}, graph


@pytest.mark.parametrize("names", [
    ("中国工商银行", "虚构银行"),                 # one side has no recognized brand
    ("中国工商银行", "Synthetic Bank Ltd"),       # a Latin name outside the table
    ("合成甲银行", "虚构银行"),                   # neither is recognized
    ("中国建设银行", "合成支付有限公司"),         # a payment institution
    ("中国建设银行", "合成清算中心"),             # a clearing institution
    ("深圳发展银行", "平安银行"),                 # a renamed bank
    ("中信银行", "中信证券"),                     # a group name shared with a non-bank
    ("平安银行", "平安付科技服务有限公司"),
    ("光大银行", "光大云缴费科技"),
    ("华夏银行", "华夏人寿"),
    ("中信银行", "中信消费金融"),
    ("合成农村商业银行", "北京市城市信用社"),     # a credit cooperative not written as rural
    ("上海银行", "上海银行间同业拆借中心"),
    ("中国银行", "厦门银行", "青岛银行"),
    ("中国银行", "国家开发银行"),
    ("中国银行", "中国人民银行"),
    ("甲县农村信用合作联社", "乙县农村商业银行"),  # one rural family, different places
    # A short, group or Latin name of another brand is not certainly another bank.
    ("ICBC", "CCB"), ("工行城南支行", "建行"), ("中国银行", "HSBC"), ("民生银行深圳分行", "CCB"),
    ("合成农商行", "建设银行"), ("工行", "建设银行"),
    # A brand only known by a short name, or a name of no brand, keeps every name together.
    ("中国工商银行", "建设银行", "招行"), ("中国工商银行", "建设银行", "民生路支行"),
    ("甲县农村信用合作联社", "乙县农村商业银行", "建设银行"),
    # A group name before a street, a building or a company names no bank.
    ("建设银行", "民生路支行"), ("中国民生银行", "民生路支行"), ("建设银行", "平安路支行"), ("建设银行", "平安大街支行"),
    ("建设银行", "平安里支行"), ("建设银行", "兴业路支行"), ("建设银行", "恒丰路支行"), ("建设银行", "渤海路支行"),
    ("建设银行", "华夏路营业部"), ("建设银行", "华夏航空营业部"), ("建设银行", "中信大厦营业部"),
    # Bodies whose names begin with a bank's name.
    ("建设银行", "中国银行保险信息技术管理有限公司"), ("建设银行", "中国银行保险报社"),
    ("建设银行", "中国银行业从业人员资格认证办公室"),
])
def test_names_not_certainly_two_institutions_stay_together_marked(client, make_case, names):
    case_id = make_case()
    nodes, graph = _stated(client, case_id, "006677", names)
    assert sorted(nodes) == ["006677", "SYN-N-THIRD"]
    assert nodes["006677"]["status"] == "institution_pending"
    assert [edge["cnt"] for edge in graph["edges"]] == [len(names)]


@pytest.mark.parametrize("names", [
    ("中国工商银行", "未知"), ("中国工商银行", "无"), ("中国工商银行", "null"), ("中国工商银行", "N/A"),
    ("中国工商银行", "他行"), ("中国工商银行", "本行"), ("中国工商银行", "其他银行"), ("中国工商银行", "营业部"),
    ("中国工商银行", "手机银行"), ("中国工商银行", "网上银行"), ("中国工商银行", "跨行"),
    ("中国工商银行", "ICBC"), ("建设银行", "CCB"), ("农行", "ABC"), ("中国银行", "BOC 合成分行"),
    ("交通银行", "BOCOM"), ("招商银行", "CMB"), ("汇丰银行", "HSBC"),
    ("平安银行", "平安"), ("中信银行", "中信信用卡中心"), ("光大银行", "光大银行合成支行"), ("华夏银行", "华夏支行"),
    ("中国工商银行", "暂无"), ("中国工商银行", "不详"), ("中国工商银行", "无记录"), ("中国工商银行", "-"),
    ("中国工商银行", "—"), ("中国工商银行", "/"),
    ("中国工商银行", "中国工商银行农信路支行"), ("平安银行", "平安深圳分行"), ("中国民生银行", "民生银行深圳分行"),
])
def test_placeholders_channels_and_brand_abbreviations_state_no_other_institution(client, make_case, names):
    case_id = make_case()
    nodes, _ = _stated(client, case_id, "006688", names)
    assert sorted(nodes) == ["006688", "SYN-N-THIRD"]
    assert nodes["006688"].get("status") is None


@pytest.mark.parametrize("names", [("中国银行", "汇丰银行"), ("中国民生银行", "建设银行"), ("工商银行合成路支行", "中国建设银行城南支行"),
                                   ("合成农村商业银行", "建设银行")])
def test_two_recognized_brands_are_separated(client, make_case, names):
    case_id = make_case()
    nodes, graph = _stated(client, case_id, "006699", names)
    assert len(nodes) == 3 and len(graph["edges"]) == 2


def test_the_bank_of_china_is_never_the_same_as_another_bank():
    from app.evidence_resolution import _institution, _institution_relation
    china = _institution("中国银行")
    assert china == ("中国银行", "中国银行", True)
    for other in ("汇丰银行", "厦门银行", "青岛银行", "国家开发银行", "中国人民银行"):
        assert _institution_relation(china, _institution(other)) != "same", other
    assert _institution_relation(_institution("厦门银行"), _institution("青岛银行")) == "uncertain"


def test_a_separated_endpoint_keeps_its_identity_and_main_mark_under_another_spelling(client, make_case):
    case_id = make_case()
    row = lambda number, bank: _table([BANK_HEAD, [
        "2026-04-09 10:00:00", number, "008811", "SYN-Wes", bank, "SYN-K-THIRD", "SYN-Xan", "", "5.00", "CNY"]], "csv")
    _import(client, case_id, "one.csv", row("SYN-K-1", "中国工商银行"))
    _import(client, case_id, "two.csv", row("SYN-K-2", "建设银行"))
    first = next(item["payer_account"] for item in _flows(client, case_id) if item["trade_no"] == "SYN-K-1")
    assert first.startswith("fte_")
    marked = client.post("/api/main-accounts", json={"case_id": case_id, "account": first, "name": "SYN-Wes"})
    assert marked.status_code == 200, marked.text
    _import(client, case_id, "three.csv", row("SYN-K-3", "工商银行合成路支行"))
    items = _flows(client, case_id)
    assert {item["payer_account"] for item in items if item["trade_no"] in ("SYN-K-1", "SYN-K-3")} == {first}
    graph = _graph(client, case_id, [item["id"] for item in items])
    assert {node["account"]: node["is_main"] for node in graph["nodes"] if node.get("display_account") == "008811"}[first] == 1
    assert [node["bank"] for node in graph["nodes"] if node["account"] == first] == ["工商银行"]


def test_an_account_with_its_own_ledger_is_never_separated_and_folds_once(client, make_case):
    """Counterparties name two brands for a number whose own book states none: one endpoint, one transfer."""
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
    graph = _graph(client, case_id, [item["id"] for item in items])
    nodes = {node["account"]: node for node in graph["nodes"]}
    assert sorted(nodes) == ["009922", "SYN-O-A", "SYN-O-C"]
    assert nodes["009922"]["status"] == "institution_pending"
    assert sorted((edge["source"], edge["cnt"], edge["total"], len(edge["ids"])) for edge in graph["edges"]) == [
        ("SYN-O-A", 1, "100.00", 2), ("SYN-O-C", 1, "30.00", 2)]
    assert graph["transaction_count"] == 2


def test_a_separated_number_that_gains_its_own_ledger_keeps_declarations(client, make_case):
    case_id = make_case()
    row = lambda number, bank: _table([BANK_HEAD, [
        "2026-04-11 10:00:00", number, "SYN-G-P", "SYN-Yue", "", "009933", "SYN-Zoe", bank, "5.00", "CNY"]], "csv")
    _import(client, case_id, "one.csv", row("SYN-G-1", "中国工商银行"))
    _import(client, case_id, "two.csv", row("SYN-G-2", "建设银行"))
    first = next(item["payee_account"] for item in _flows(client, case_id) if item["trade_no"] == "SYN-G-1")
    assert client.post("/api/main-accounts", json={"case_id": case_id, "account": first, "name": "SYN-Zoe"}).status_code == 200
    head = ["本方账号", "本方户名", "对方账号", "对方户名", "借贷标志", "交易金额", "余额", "交易时间", "交易流水号", "币种"]
    _import(client, case_id, "own.csv", _table([head, [
        "009933", "SYN-Zoe", "SYN-G-Q", "SYN-Abe", "借", "1.00", "9.00", "2026-04-12 10:00:00", "SYN-G-3", "CNY"]], "csv"))
    items = _flows(client, case_id)
    assert {item["payee_account"] for item in items if item["trade_no"] in ("SYN-G-1", "SYN-G-2")} == {"009933"}
    graph = _graph(client, case_id, [item["id"] for item in items])
    node = next(node for node in graph["nodes"] if node["account"] == "009933")
    assert (node["status"], node["is_main"]) == ("institution_pending", 1)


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
    """A query task's number differs between two exports, not between two postings."""
    case_id = make_case()
    blob = _table([[*PAYMENT_HEAD, "任务流水号"], [*PAYMENT_ROW, "TASK0001"], [*PAYMENT_ROW, "TASK0002"]], "csv")
    result = _import(client, case_id, "tasks.csv", blob)
    assert (result["ok"], result["rows_dup"]) == (1, 1)


def test_a_row_without_an_ordinal_meets_two_flows_numbered_apart_as_pending(client, make_case):
    case_id = make_case()
    _import(client, case_id, "numbered.csv", _table([["序号", *PAYMENT_HEAD], ["1", *PAYMENT_ROW], ["2", *PAYMENT_ROW]], "csv"))
    later = _import(client, case_id, "plain.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
    assert (later["ok"], later["rows_dup"]) == (0, 0)
    items = _flows(client, case_id)
    assert sorted(len(_sources(client, case_id, item["id"])) for item in items) == [1, 1]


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
    """Two instructions are registered apart; a later table without the number cannot say which it repeats."""
    case_id = make_case()
    head = [*PAYMENT_HEAD, "本笔支付唯一编号"]
    _import(client, case_id, "instructions.csv", _table([head, [*PAYMENT_ROW, "PAY0001"], [*PAYMENT_ROW, "PAY0002"]], "csv"))
    view = _send(client, case_id, "plain.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
    later = _commit(client, case_id, view)
    assert (later["ok"], later["rows_dup"]) == (0, 0)
    items = _flows(client, case_id)
    assert [item["amount"] for item in items] == ["100.00", "100.00"]
    assert sorted(len(_sources(client, case_id, item["id"])) for item in items) == [1, 1]
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert [record["disposition"] for record in records] == ["unresolved"]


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
    [made] = decisions
    return sorted(made.values())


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
    [flow] = _flows(client, case_id)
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
    """The registered table never stated the number: nothing says which instruction it recorded."""
    case_id = make_case()
    _import(client, case_id, "plain.csv", _table([PAYMENT_HEAD, PAYMENT_ROW], "csv"))
    head = [*PAYMENT_HEAD, "本笔支付唯一编号"]
    later = _import(client, case_id, "numbered.csv", _table([head, [*PAYMENT_ROW, "PAY0001"], [*PAYMENT_ROW, "PAY0002"]], "csv"))
    assert later["ok"] == 0
    assert [item["amount"] for item in _flows(client, case_id)] == ["100.00"]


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


@pytest.mark.parametrize("name", ["平安付科技服务有限公司", "光大云缴费科技", "华夏人寿", "中信消费金融", "中信证券",
                                  "北京市城市信用社", "上海银行间同业拆借中心"])
def test_a_non_bank_under_a_bank_group_name_has_no_bank_brand(name):
    from app.evidence_resolution import _institution
    assert _institution(name)[0] == ""


def test_marks_on_a_separated_endpoint_follow_the_number_when_the_conflict_is_withdrawn(client, make_case):
    case_id = make_case()
    row = lambda number, bank: _table([BANK_HEAD, [
        "2026-04-13 10:00:00", number, "008822", "SYN-Bea", bank, "SYN-R-THIRD", "SYN-Cal", "", "5.00", "CNY"]], "csv")
    _import(client, case_id, "one.csv", row("SYN-R-1", "中国工商银行"))
    second = _send(client, case_id, "two.csv", row("SYN-R-2", "建设银行"))
    receipt = _commit(client, case_id, second)
    first = next(item["payer_account"] for item in _flows(client, case_id) if item["trade_no"] == "SYN-R-1")
    assert first.startswith("fte_")
    assert client.post("/api/main-accounts", json={"case_id": case_id, "account": first, "name": "SYN-Bea"}).status_code == 200
    withdrawn = client.delete(f"/api/v1/cases/{case_id}/sources/{second['import_id']}/operation",
                              params={"expected_batch_id": str(receipt["batch_id"])})
    assert withdrawn.status_code == 200, withdrawn.text
    items = _flows(client, case_id)
    assert [item["payer_account"] for item in items] == ["008822"]
    graph = _graph(client, case_id, [item["id"] for item in items])
    assert {node["account"]: node["is_main"] for node in graph["nodes"]}["008822"] == 1
    listed = client.get("/api/main-accounts", params={"case_id": case_id})
    assert listed.status_code == 200, listed.text
    assert "008822" in listed.text and "fte_" not in listed.text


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


@pytest.mark.parametrize("name,brand", [
    ("中国工商银行股份有限公司杭州科技支行", "工商银行"), ("招商银行股份有限公司深圳科技园支行", "招商银行"),
    ("中国银行西安科技路支行", "中国银行"), ("杭州银行科技支行", "杭州银行"), ("建设银行结算中心", "建设银行"),
    ("中国工商银行清算中心", "工商银行"), ("中国工商银行业务处理中心", "工商银行"), ("上海银行业务部", "上海银行"),
    ("中国农业银行上海期货大厦支行", "农业银行"), ("中国建设银行上海证券大厦支行", "建设银行"),
    ("交通银行信托大厦支行", "交通银行"), ("工商银行付家庄支行", "工商银行"), ("建设银行集团客户部", "建设银行"),
    ("招商银行私人银行理财中心", "招商银行"), ("广州农村商业银行集团", "农村金融机构"),
    ("重庆农村商业银行科技支行", "农村金融机构"),
    ("平安深圳分行", "平安银行"), ("光大上海分行", "光大银行"), ("中信北京分行", "中信银行"),
    ("平安", "平安银行"), ("中信信用卡中心", "中信银行"), ("工行合成路分理处", "工商银行"), ("邮储合成营业室", "邮政储蓄银行"),
    ("ICBC", "工商银行"), ("中国工商银行农信路支行", "工商银行"), ("工行农信路支行", "工商银行"),
])
def test_a_bank_branch_is_recognized_whatever_the_branch_is_called(name, brand):
    from app.evidence_resolution import _institution
    assert _institution(name)[0] == brand


@pytest.mark.parametrize("name", ["平安科技深圳分公司", "中信证券北京分行路营业部", "上海银行间同业拆借中心", "中国银行业协会",
                                  "中国银行保险监督管理委员会", "农信科技服务", "ICBC 科技", "中国银行保险信息技术管理有限公司",
                                  "中国银行保险报社", "中国银行业从业人员资格认证办公室", "民生路支行", "平安大街支行",
                                  "华夏航空营业部", "中信大厦营业部"])
def test_short_names_never_name_a_bank_beside_a_non_bank_word(name):
    from app.evidence_resolution import _institution
    assert _institution(name)[0] == ""


def test_a_mark_stays_with_its_brand_when_every_row_of_that_brand_is_withdrawn(client, make_case):
    """Only the other bank's rows remain on the bare number: it is another account and takes no mark."""
    case_id = make_case()
    row = lambda number, bank: _table([BANK_HEAD, [
        "2026-04-14 10:00:00", number, "008833", "SYN-Dee", bank, "SYN-V-THIRD", "SYN-Eli", "", "5.00", "CNY"]], "csv")
    marked_source = _send(client, case_id, "one.csv", row("SYN-V-1", "中国工商银行"))
    receipt = _commit(client, case_id, marked_source)
    _import(client, case_id, "two.csv", row("SYN-V-2", "建设银行"))
    first = next(item["payer_account"] for item in _flows(client, case_id) if item["trade_no"] == "SYN-V-1")
    assert client.post("/api/main-accounts", json={"case_id": case_id, "account": first, "name": "SYN-Dee"}).status_code == 200
    withdrawn = client.delete(f"/api/v1/cases/{case_id}/sources/{marked_source['import_id']}/operation",
                              params={"expected_batch_id": str(receipt["batch_id"])})
    assert withdrawn.status_code == 200, withdrawn.text
    items = _flows(client, case_id)
    assert [item["payer_account"] for item in items] == ["008833"]
    graph = _graph(client, case_id, [item["id"] for item in items])
    assert {node["account"]: node["is_main"] for node in graph["nodes"]}["008833"] == 0
    for path in ("/api/main-accounts", "/api/main-accounts/candidates"):
        listed = client.get(path, params={"case_id": case_id})
        assert listed.status_code == 200, listed.text
        assert "fte_" not in listed.text, path
    assert "SYN-Dee" not in client.get("/api/main-accounts", params={"case_id": case_id}).text
    _import(client, case_id, "one.csv", row("SYN-V-1", "中国工商银行"))
    items = _flows(client, case_id)
    assert next(item["payer_account"] for item in items if item["trade_no"] == "SYN-V-1") == first
    graph = _graph(client, case_id, [item["id"] for item in items])
    assert {node["account"]: node["is_main"] for node in graph["nodes"]}[first] == 1


@pytest.mark.parametrize("account", ["008844", 'SYN"quote', "SYN\\back", "合成账号", "tab\there", "\x01", "e\u2028x", ""])
def test_the_brand_keys_of_a_number_are_its_entity_keys(account):
    from app.evidence_resolution import _LABELS, _brand_keys, _entity_id
    assert list(_brand_keys(account)) == [_entity_id(label, "account", account) for label in _LABELS]


def test_a_mark_follows_the_bare_number_that_keeps_rows_stating_no_institution(client, make_case):
    case_id = make_case()
    row = lambda number, bank: _table([BANK_HEAD, [
        "2026-04-15 10:00:00", number, "008844", "SYN-Fay", bank, "SYN-Y-THIRD", "SYN-Gil", "", "5.00", "CNY"]], "csv")
    marked_source = _send(client, case_id, "one.csv", row("SYN-Y-1", "中国工商银行"))
    receipt = _commit(client, case_id, marked_source)
    other = _send(client, case_id, "two.csv", row("SYN-Y-2", "建设银行"))
    other_receipt = _commit(client, case_id, other)
    _import(client, case_id, "three.csv", row("SYN-Y-3", ""))
    first = next(item["payer_account"] for item in _flows(client, case_id) if item["trade_no"] == "SYN-Y-1")
    assert client.post("/api/main-accounts", json={"case_id": case_id, "account": first, "name": "SYN-Fay"}).status_code == 200
    for source, batch in ((other, other_receipt), (marked_source, receipt)):
        assert client.delete(f"/api/v1/cases/{case_id}/sources/{source['import_id']}/operation",
                             params={"expected_batch_id": str(batch["batch_id"])}).status_code == 200
    items = _flows(client, case_id)
    assert [item["payer_account"] for item in items] == ["008844"]
    graph = _graph(client, case_id, [item["id"] for item in items])
    assert {node["account"]: node["is_main"] for node in graph["nodes"]}["008844"] == 1
    assert "fte_" not in client.get("/api/main-accounts", params={"case_id": case_id}).text


def _former_ready(client, case_id, monkeypatch, blob, versioned=False):
    """A ready saved before the unmapped-cell reading, as the upgrade finds it."""
    import json
    from app import db
    from app.services import import_posting_overlap
    with monkeypatch.context() as former:
        former.setattr(import_posting_overlap, "_unmapped_relation", lambda *args, **kwargs: None)
        view = _send(client, case_id, "former.csv", blob)
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    assert request[import_posting_overlap.POSTING_IDENTITY_KEY] == import_posting_overlap.POSTING_IDENTITY_VERSION == 1
    if not versioned:
        del request[import_posting_overlap.POSTING_IDENTITY_KEY]
        db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    return view


def test_a_ready_saved_under_the_former_duplicate_reading_asks_for_a_new_preview(client, make_case, monkeypatch):
    """Its preview accepted two rows that the unmapped teller code now keeps pending."""
    case_id = make_case()
    blob = _table([[*PAYMENT_HEAD, "柜员代码"], [*PAYMENT_ROW, "T01"], [*PAYMENT_ROW, "T02"]], "csv")
    view = _former_ready(client, case_id, monkeypatch, blob)
    assert view["stats"]["accepted"] == 2
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    assert client.post(f"{base}/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert (job["stage"], job["error_code"], job["recoverable"]) == ("error", "posting_identity_repreview", True), job
    assert _flows(client, case_id) == []
    again = _send(client, case_id, "former.csv", blob)
    assert again["stats"]["accepted"] == 0 and _commit(client, case_id, again)["ok"] == 0


@pytest.mark.parametrize("history_bound", [True, False])
def test_the_history_binding_and_the_duplicate_reading_each_ask_for_a_new_preview(client, make_case, monkeypatch, history_bound):
    """In a case with a stored source, a ready bound to neither meets the history check first; one bound to history meets the reading."""
    import json
    from app import db
    from app.services import imports
    case_id = make_case()
    _import(client, case_id, "ledger.csv", _ledger("2026-01-02T10:00:00+08:00"))
    blob = _table([[*PAYMENT_HEAD, "柜员代码"], [*PAYMENT_ROW, "T01"], [*PAYMENT_ROW, "T02"]], "csv")
    view = _former_ready(client, case_id, monkeypatch, blob)
    if not history_bound:
        [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
        request = json.loads(stored["request_json"])
        del request[imports._HISTORY_ADMISSION]
        db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    assert client.post(f"{base}/commit", json={"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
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


def _registry(client, case_id):
    response = client.get(f"/api/v1/cases/{case_id}/resolution")
    assert response.status_code == 200, response.text
    return sorted((entity["account_number"], entity["bank"], entity["status"]) for entity in response.json()["entities"])


def test_a_branch_named_after_a_street_never_separates_a_number(client, make_case):
    """民生路支行 is a branch on 民生路, of any bank: beside 建设银行 it is only marked for review."""
    case_id = make_case()
    nodes, graph = _stated(client, case_id, "006612", ("建设银行", "民生路支行"))
    assert sorted(nodes) == ["006612", "SYN-N-THIRD"]
    assert nodes["006612"]["status"] == "institution_pending"
    assert [(edge["cnt"], edge["total"]) for edge in graph["edges"]] == [(2, "10.00")]
    assert _registry(client, case_id) == [("006612", "", "institution_pending")]
    assert {item["payer_account"] for item in _flows(client, case_id)} == {"006612"}


def test_two_full_bank_names_of_a_number_never_seen_as_own_are_separated(client, make_case):
    case_id = make_case()
    nodes, graph = _stated(client, case_id, "006613", ("中国民生银行", "建设银行"))
    assert len(nodes) == 3 and len(graph["edges"]) == 2
    assert _registry(client, case_id) == [("006613", "建设银行", "institution_separated"),
                                          ("006613", "民生银行", "institution_separated")]
    assert all(item["payer_account"].startswith("fte_") for item in _flows(client, case_id))


@pytest.mark.parametrize("names,labels", [
    (("中国工商银行", "工行", "建设银行"), {"中国工商银行": "工商银行", "工行": "工商银行", "建设银行": "建设银行"}),
    (("中国工商银行", "ICBC", "建设银行", "CCB"), {"中国工商银行": "工商银行", "ICBC": "工商银行", "建设银行": "建设银行", "CCB": "建设银行"}),
    (("合成农村商业银行", "合成农商行", "建设银行"),
     {"合成农村商业银行": "农村金融机构", "合成农商行": "农村金融机构", "建设银行": "建设银行"}),
])
def test_a_short_name_joins_the_endpoint_of_its_brand_confirmed_by_a_full_name(client, make_case, names, labels):
    """Two brands each confirmed by a full name separate the number; a short name's row goes with its brand."""
    case_id = make_case()
    nodes, graph = _stated(client, case_id, "006616", names)
    assert len(nodes) == 3 and len(graph["edges"]) == 2
    assert _registry(client, case_id) == sorted(("006616", label, "institution_separated") for label in set(labels.values()))
    endpoint = {item["trade_no"]: item["payer_account"] for item in _flows(client, case_id)}
    by_name = {name: endpoint[f"SYN-N-{index}"] for index, name in enumerate(names)}
    assert all(key.startswith("fte_") for key in by_name.values())
    for name, other in ((name, other) for name in names for other in names):
        assert (by_name[name] == by_name[other]) == (labels[name] == labels[other]), (name, other)
    bank = {node["account"]: node.get("bank") for node in graph["nodes"]}
    assert {name: bank[key] for name, key in by_name.items()} == labels


def test_a_latin_abbreviation_beside_a_full_name_is_only_marked(client, make_case):
    case_id = make_case()
    nodes, _ = _stated(client, case_id, "006614", ("民生银行深圳分行", "CCB"))
    assert sorted(nodes) == ["006614", "SYN-N-THIRD"]
    assert nodes["006614"]["status"] == "institution_pending"
    assert _registry(client, case_id) == [("006614", "", "institution_pending")]


SYN_ID_NO = "110101199001010011"


def _png():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (8, 8), (40, 80, 120)).save(out, "PNG")
    return out.getvalue()


def _declare(client, case_id, account, name):
    assert client.post("/api/main-accounts", json={"case_id": case_id, "account": account, "name": name}).status_code == 200
    identity = client.post("/api/account-ids/set", json={"case_id": case_id, "account": account, "id_no": SYN_ID_NO})
    assert identity.status_code == 200, identity.text
    photo = client.post("/api/account-photos/set", data={"case_id": str(case_id), "account": account},
                        files={"file": ("synthetic.png", _png(), "image/png")})
    assert photo.status_code == 200, photo.text


def _declared_on(client, case_id, account):
    """(main mark, identity, photo) as the graph and the account profile show them for ``account``."""
    graph = _graph(client, case_id, [item["id"] for item in _flows(client, case_id)])
    profile = client.get("/api/account-registry/profile", params={"case_id": case_id, "account": account})
    assert profile.status_code == 200, profile.text
    return ({node["account"]: node["is_main"] for node in graph["nodes"]}[account],
            profile.json()["id_no"], profile.json()["photo"] is not None)


@pytest.mark.parametrize("withdraw_first", [False, True])
def test_declarations_follow_a_number_by_its_current_rows_whatever_the_order(client, make_case, withdraw_first):
    """The same final rows lead the same declarations, in either order and after a package round trip."""
    case_id = make_case()
    row = lambda number, bank: _table([BANK_HEAD, [
        "2026-04-16 10:00:00", number, "008855", "SYN-Hal", bank, "SYN-Q-THIRD", "SYN-Ida", "", "5.00", "CNY"]], "csv")
    marked_source = _send(client, case_id, "one.csv", row("SYN-Q-1", "中国工商银行"))
    receipt = _commit(client, case_id, marked_source)
    _import(client, case_id, "two.csv", row("SYN-Q-2", "建设银行"))
    first = next(item["payer_account"] for item in _flows(client, case_id) if item["trade_no"] == "SYN-Q-1")
    assert first.startswith("fte_")
    _declare(client, case_id, first, "SYN-Hal")
    assert _declared_on(client, case_id, first) == (1, SYN_ID_NO, True)

    def withdraw():
        withdrawn = client.delete(f"/api/v1/cases/{case_id}/sources/{marked_source['import_id']}/operation",
                                  params={"expected_batch_id": str(receipt["batch_id"])})
        assert withdrawn.status_code == 200, withdrawn.text

    if withdraw_first:
        withdraw()
        # Only the other bank's row remains: that number is another account.
        assert _declared_on(client, case_id, "008855") == (0, None, False)
        _import(client, case_id, "three.csv", row("SYN-Q-3", ""))
    else:
        _import(client, case_id, "three.csv", row("SYN-Q-3", ""))
        withdraw()
    assert {item["payer_account"] for item in _flows(client, case_id)} == {"008855"}
    assert _declared_on(client, case_id, "008855") == (1, SYN_ID_NO, True)
    assert "fte_" not in client.get("/api/main-accounts", params={"case_id": case_id}).text

    package = client.get(f"/api/cases/{case_id}/export")
    assert package.status_code == 200, package.text
    restored = client.post("/api/cases/import", files={"file": ("follow.fundcase", package.content)})
    assert restored.status_code == 200, restored.text
    restored_id = restored.json()["case_id"]
    assert {item["payer_account"] for item in _flows(client, restored_id)} == {"008855"}
    assert _declared_on(client, restored_id, "008855") == (1, SYN_ID_NO, True)


def test_a_database_scanned_under_the_former_rule_is_scanned_again(client, make_case, database):
    """A number an earlier rule marked for review, read now as one bank, loses the stale mark."""
    import json
    from app import evidence_resolution
    case_id = make_case()
    nodes, _ = _stated(client, case_id, "006615", ("中国工商银行", "工行合成路支行"))
    assert nodes["006615"].get("status") is None
    database.x("""insert into resolution_entities(case_id,entity_id,kind,account_number,display_account,bank,details_json)
                  values (?,?,'account',?,?,'',?)""", [case_id, "006615", "006615", "006615", json.dumps({
        "entity_id": "006615", "kind": "account", "account_number": "006615", "display_account": "006615", "bank": "",
        "cards": [], "reliable_cards": [], "parent_entity_id": None, "names": [], "status": "institution_pending",
        "name_conflict": False})])
    assert _registry(client, case_id) == [("006615", "", "institution_pending")]
    database.x("update resolution_projection_versions set card_version='institution-endpoints-scan-v4' where case_id=0")
    assert evidence_resolution.ensure_institution_projection() is True
    assert _registry(client, case_id) == []
    graph = _graph(client, case_id, [item["id"] for item in _flows(client, case_id)])
    assert [node.get("status") for node in graph["nodes"] if node["account"] == "006615"] == [None]


def test_a_former_ready_whose_held_rows_are_held_again_commits_without_a_new_preview(client, make_case):
    """Rows the former preview already held were never accepted: holding them again asks for nothing."""
    import json
    from app import db
    from app.services import import_posting_overlap
    case_id = make_case()
    blob = _table([[*PAYMENT_HEAD, "柜员代码"], [*PAYMENT_ROW, "T01"], [*PAYMENT_ROW, "T02"]], "csv")
    view = _send(client, case_id, "held.csv", blob)
    assert view["stats"]["accepted"] == 0
    [stored] = db.q_raw("select request_json from import_sessions where import_id=?", [view["import_id"]])
    request = json.loads(stored["request_json"])
    assert request[import_posting_overlap.HOLD]
    del request[import_posting_overlap.POSTING_IDENTITY_KEY]
    db.x("update import_sessions set request_json=? where import_id=?", [json.dumps(request, ensure_ascii=False), view["import_id"]])
    result = _commit(client, case_id, view)
    assert result["ok"] == 0
    assert _flows(client, case_id) == []
    records = client.get(f"/api/v1/cases/{case_id}/imports/{view['import_id']}/records").json()["items"]
    assert [record["disposition"] for record in records] == ["unresolved", "unresolved"]


def test_clearing_automatic_marks_counts_and_removes_only_the_listed_ones(client, make_case):
    """An automatic mark on a brand endpoint whose rows were withdrawn is not listed, not counted and not removed."""
    case_id = make_case()
    row = lambda number, bank: _table([BANK_HEAD, [
        "2026-04-17 10:00:00", number, "008866", "SYN-Jo", bank, "SYN-C-THIRD", "SYN-Kai", "", "5.00", "CNY"]], "csv")
    marked_source = _send(client, case_id, "one.csv", row("SYN-C-1", "中国工商银行"))
    receipt = _commit(client, case_id, marked_source)
    _import(client, case_id, "two.csv", row("SYN-C-2", "建设银行"))
    first = next(item["payer_account"] for item in _flows(client, case_id) if item["trade_no"] == "SYN-C-1")
    assert first.startswith("fte_")
    marks = _send(client, case_id, "other.csv", _table([BANK_HEAD, [
        "2026-04-17 11:00:00", "SYN-C-3", "SYN-C-OWN", "SYN-Lee", "", "SYN-C-FAR", "SYN-Mo", "", "6.00", "CNY"]], "csv"))
    base = f"/api/v1/cases/{case_id}/imports/{marks['import_id']}"
    body = {"mode": marks["mode"], "mapping": marks["mapping"], "mark_accounts": [first, "SYN-C-OWN"]}
    if ready := marks.get("ready_evidence") or marks.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    assert client.post(f"{base}/commit", json=body).status_code == 200
    deadline = time.monotonic() + 30
    while (job := client.get(base).json())["stage"] not in {"done", "error"} and time.monotonic() < deadline:
        time.sleep(.01)
    assert job["stage"] == "done", str(job)[:3000]
    listed = lambda: sorted((item["account"], item["source"]) for item in
                            client.get("/api/main-accounts", params={"case_id": case_id}).json())
    assert listed() == sorted([(first, "auto"), ("SYN-C-OWN", "auto")])
    withdrawn = client.delete(f"/api/v1/cases/{case_id}/sources/{marked_source['import_id']}/operation",
                              params={"expected_batch_id": str(receipt["batch_id"])})
    assert withdrawn.status_code == 200, withdrawn.text
    assert listed() == [("SYN-C-OWN", "auto")]
    assert client.post("/api/main-accounts/clear-auto", json={"case_id": case_id}).json() == {"cleared": 1}
    assert listed() == []
    _import(client, case_id, "one.csv", row("SYN-C-1", "中国工商银行"))
    assert listed() == [(first, "auto")]
    assert client.post("/api/main-accounts/clear-auto", json={"case_id": case_id}).json() == {"cleared": 1}
    assert listed() == []
