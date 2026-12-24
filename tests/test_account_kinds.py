"""What a case's account material calls an account decides whether its balances may overrule written flags.

Every account, posting and material is synthetic and worked by hand: a book is
a list of true movements, a deposit's balance falls with a payment and a
card's debt rises with it.
"""
import io
import json
import time
import zipfile

import pytest

from app import account_kinds
from app.services import upgrade_reread
from app.table_archive import AUXILIARY_SCHEMAS
from test_api_v1 import poll
from test_cross_source_support import cold_reopen
from test_flags_against_balances import HEADERS, SAVINGS, _book, _flows
from test_signed_amount_direction import A, B, C, _csv, _import, _money_flows, _records, _xlsx
from test_upgrade_reread import load, revert_current, status

MATERIAL = list(AUXILIARY_SCHEMAS["account"])
CARD_A, CARD_C = "6222000011110001", "6222000011110003"
# Nothing in these postings shows whether the balance is money held or owed.
PLAIN = [("in", "300.00", "转账"), ("out", "20.00", "转账"), ("out", "50.00", "转账"), ("in", "7.00", "转账"),
         ("out", "3.00", "转账"), ("in", "1.25", "转账"), ("out", "41.00", "转账")]
KINDS = [("信用卡", "owed"), ("信用卡主卡\t", "owed"), ("信用卡附卡", "owed"), ("贷记卡", "owed"), ("个人贷记卡", "owed"),
         ("准贷记卡", "owed"), ("借记卡", "held"), ("活期", "held"), ("活期无折户", "held"), ("\t活期储蓄存款", "held"),
         ("个人卡活期一本通主账户", "held"), ("个人卡定期一本通主账户", "held"), ("活期多币种", "held"),
         ("个人储蓄账户", "held"), ("个人人民币活期普通结算账户", "held"), ("存单", "held"), ("定期", "held"),
         ("对公活期保证金账户", "held"), ("Ⅱ类账户", "held"), ("卡", None), ("1", None), ("其他", None), ("0101", None),
         ("借贷合一卡", None), ("非信用卡", None), ("", None)]


def _material(*accounts):
    """The rows of an account material: (account, card, 账户类型)."""
    known = {"账户开户名称": "合成甲", "开户人证件号码": "SYN-ID-1", "账号开户时间": "2029-01-01", "账户余额": "0.00",
             "可用余额": "0.00", "币种": "CNY", "开户网点": "合成网点", "账户状态": "正常"}
    return [[{**known, "交易账号": account, "交易卡号": card, "账户类型": kind}.get(name, "") for name in MATERIAL]
            for account, card, kind in accounts]


def _package(**members):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, body in members.items():
            archive.writestr(name.replace("__", "/") + ".csv", body)
    return stream.getvalue()


def _bases(records):
    return {item["details"].get("direction_basis") for item in records.values() if item["disposition"] == "accepted"
            or item["disposition"] == "imported"}


def _questions(records):
    return {row for row, item in records.items() if item["details"].get("amount_sign_question")}


@pytest.mark.parametrize("value,kind", KINDS)
def test_a_kind_is_read_from_its_plain_words_only(value, kind):
    assert account_kinds.kind_of(value) == kind


@pytest.mark.parametrize("first", ["账户信息", "流水明细"])
@pytest.mark.parametrize("kind", ["信用卡主卡\t", "贷记卡", "准贷记卡"])
def test_a_card_the_material_names_keeps_its_flags_in_one_package(client, make_case, database, kind, first):
    rows = _book(A, PLAIN, owed=True) + _book(C, PLAIN, day=5)
    members = {"账户信息": _csv(MATERIAL, _material((A, CARD_A, kind), (C, CARD_C, "借记卡"))), "流水明细": _csv(HEADERS, rows)}
    case_id = make_case("SYN kinds package")
    view, _ = _import(client, case_id, "package.zip", _package(**dict(sorted(members.items(), key=lambda item: item[0] != first))))
    expected = sorted(_flows(A, PLAIN) + _flows(C, PLAIN))
    assert _money_flows(client, case_id) == expected
    cold_reopen(database)
    assert _money_flows(client, case_id) == expected


def test_without_a_material_the_same_card_waits_as_before(client, make_case):
    case_id = make_case("SYN kinds none")
    view, _ = _import(client, case_id, "flags.csv", _csv(HEADERS, _book(A, PLAIN, owed=True)))
    records = _records(client, case_id, view)
    assert {item["disposition"] for item in records.values()} == {"unresolved"}


def test_an_unknown_kind_reads_as_no_material(client, make_case):
    case_id = make_case("SYN kinds unknown")
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "其他"))))
    view, _ = _import(client, case_id, "flags.csv", _csv(HEADERS, _book(A, PLAIN, owed=True)))
    assert {item["disposition"] for item in _records(client, case_id, view).values()} == {"unresolved"}


def test_a_deposit_the_material_names_is_read_by_its_balances(client, make_case):
    case_id = make_case("SYN kinds deposit")
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "活期储蓄存款"))))
    view, _ = _import(client, case_id, "flags.csv", _csv(HEADERS, _book(A, PLAIN, wrong=True)))
    assert _money_flows(client, case_id) == sorted(_flows(A, PLAIN))
    records = _records(client, case_id, view)
    assert _bases(records) == {"source_flag_reversed_by_balances"}
    assert "活期储蓄存款" in records[2]["details"][account_kinds.BASIS_FIELD]


@pytest.mark.parametrize("kinds", [("信用卡",), ("信用卡", "活期")])
def test_a_material_in_dispute_turns_no_flag_and_asks(client, make_case, kinds):
    """The postings pay a deposit's interest, or a second material calls the same account a deposit."""
    case_id = make_case("SYN kinds dispute")
    for number, kind in enumerate(kinds):
        _import(client, case_id, f"账户信息{number}.csv", _csv(MATERIAL, _material((A, CARD_A, kind))))
    rows = _book(A, SAVINGS, wrong=True)
    view, _ = _import(client, case_id, "flags.csv", _csv(HEADERS, rows))
    written = [("out" if direction == "in" else "in", amount, text) for direction, amount, text in SAVINGS]
    assert _money_flows(client, case_id) == sorted(_flows(A, written))
    records = _records(client, case_id, view)
    # The first row has no balance before it to stand against.
    assert _questions(records) == set(range(3, 2 + len(rows)))
    question = json.loads(records[3]["details"]["amount_sign_question"])
    assert question["reason"].startswith("收付标志与本账户余额变动相反，账户资料又与")


def _settled(client, case_id):
    """Wait for the re-read an import or a withdrawal queued: its case shows it from the moment that one is done."""
    deadline = time.monotonic() + 60
    while (state := status(client, case_id))["state"] in ("pending", "running") or state["restoring"]:
        assert time.monotonic() < deadline, state
        time.sleep(.02)
    upgrade_reread.wait_idle(60)


def _late(client, make_case, movements, kind, **book):
    case_id = make_case("SYN kinds late")
    view, _ = _import(client, case_id, "flags.csv", _csv(HEADERS, _book(A, movements, **book)))
    before = _money_flows(client, case_id)
    material, _ = _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, kind))))
    _settled(client, case_id)
    return case_id, view, material, before


def test_a_material_that_arrives_late_rereads_the_ledger_it_reads_otherwise(client, make_case, database):
    case_id, _, material, before = _late(client, make_case, PLAIN, "贷记卡", owed=True)
    expected = sorted(_flows(A, PLAIN))
    assert before == [] and _money_flows(client, case_id) == expected
    state = status(client, case_id)
    assert state["state"] == "current" and state["message"].startswith("按账户资料重算，改了 7 笔流水")
    cold_reopen(database)
    assert _money_flows(client, case_id) == expected
    # Nothing is left to read again: neither now nor at the next start.
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}
    revert_current(client, case_id)
    assert _money_flows(client, case_id) == [] and upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_a_withdrawn_material_no_longer_reads_the_ledger(client, make_case, database):
    case_id, _, material, _ = _late(client, make_case, PLAIN, "贷记卡", owed=True)
    batch = database.q_raw("""select batch_id from import_source_operations where case_id=? and source_id=? and active""",
                           [case_id, material["import_id"]])[0]["batch_id"]
    response = client.delete(f"/api/batches/{batch}", params={"case_id": case_id})
    assert response.status_code == 200, response.text
    _settled(client, case_id)
    assert _money_flows(client, case_id) == []


def test_a_material_that_changes_no_reading_leaves_the_case_alone(client, make_case, database):
    case_id, view, _, before = _late(client, make_case, PLAIN, "活期")
    assert _money_flows(client, case_id) == before == sorted(_flows(A, PLAIN))
    assert status(client, case_id)["state"] == "none"


def test_a_material_of_another_case_reads_nothing_here(client, make_case):
    other, case_id = make_case("SYN kinds other"), make_case("SYN kinds here")
    _import(client, other, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "贷记卡"))))
    view, _ = _import(client, case_id, "flags.csv", _csv(HEADERS, _book(A, PLAIN, owed=True)))
    assert _money_flows(client, case_id) == []


def test_a_purchase_taken_back_on_a_card_is_one_reversal(client, make_case):
    """The debt goes up by the purchase and back down: neither row counts, as on a deposit."""
    case_id = make_case("SYN kinds reversal")
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "信用卡"))))
    movements = [*PLAIN, ("out", "88.00", "消费"), ("in", "88.00", "消费冲正")]
    view, _ = _import(client, case_id, "flags.csv", _csv(HEADERS, _book(A, movements, owed=True)))
    assert _money_flows(client, case_id) == sorted(_flows(A, PLAIN))
    records = _records(client, case_id, view)
    assert {row for row, item in records.items() if item["disposition"] in ("cancelled",) or item["details"].get("reversal_role")} == {9, 10}


def test_a_minus_on_a_card_reads_by_its_flag(client, make_case):
    """出 -20 beside a debt that grows is the payment its flag names, where every 出 is written so."""
    case_id = make_case("SYN kinds minus")
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "信用卡"))))
    rows = _book(A, PLAIN, owed=True)
    for row in rows:
        row[3] = ("-" if row[4] == "出" else "") + row[3]
    _import(client, case_id, "flags.csv", _csv(HEADERS, rows))
    assert _money_flows(client, case_id) == sorted(_flows(A, PLAIN))


@pytest.mark.parametrize("carrier", ["xlsx", "unknown columns"])
def test_a_material_no_reader_knows_whole_still_states_its_kinds(client, make_case, carrier):
    case_id = make_case(f"SYN kinds {carrier}")
    headers, rows = ["序号", "账号", "账户类型", "合成栏"], [["1", A, "准贷记卡", "甲"]]
    if carrier == "xlsx":
        view, _ = _import(client, case_id, "资料.xlsx", _xlsx(headers, rows, text=True))
    else:
        view, _ = _import(client, case_id, "资料.csv", _csv(headers, rows))
    assert _records(client, case_id, view)[2]["disposition"] in ("unresolved", "auxiliary")
    _import(client, case_id, "flags.csv", _csv(HEADERS, _book(A, PLAIN, owed=True)))
    assert _money_flows(client, case_id) == sorted(_flows(A, PLAIN))


@pytest.mark.parametrize("kind,counted", [("贷记卡", True), ("借记卡", False)])
def test_a_card_number_alone_can_say_money_is_owed_never_held(client, make_case, kind, counted):
    """A card may carry several accounts: a deposit's card does not make this account a deposit."""
    case_id = make_case(f"SYN kinds card {kind}")
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material(("0000SYNZ", CARD_A, kind))))
    headers = [*HEADERS, "本方卡号"]
    rows = [[*row, CARD_A] for row in _book(A, PLAIN, owed=counted, wrong=not counted)]
    _import(client, case_id, "flags.csv", _csv(headers, rows))
    assert _money_flows(client, case_id) == (sorted(_flows(A, PLAIN)) if counted else [])


def test_a_revert_after_a_later_import_is_refused_and_keeps_it(client, make_case, database):
    case_id, *_ = _late(client, make_case, PLAIN, "贷记卡", owed=True)
    _import(client, case_id, "other.csv", _csv(HEADERS, _book(C, PLAIN, day=9)))
    _settled(client, case_id)
    assert status(client, case_id)["revert_available"] is False
    # A second card named later takes a new snapshot: going back keeps the import between the two.
    _import(client, case_id, "card.csv", _csv(HEADERS, _book("0000SYND", PLAIN, owed=True, day=12)))
    _settled(client, case_id)
    between = _money_flows(client, case_id)
    assert between == sorted(_flows(A, PLAIN) + _flows(C, PLAIN))
    _import(client, case_id, "账户信息2.csv", _csv(MATERIAL, _material(("0000SYND", CARD_C, "信用卡"))))
    _settled(client, case_id)
    assert _money_flows(client, case_id) == sorted(between + _flows("0000SYND", PLAIN))
    revert_current(client, case_id)
    assert _money_flows(client, case_id) == between


def test_a_ledger_mapped_by_hand_waits_for_review(client, make_case):
    case_id = make_case("SYN kinds manual")
    source = load(client, case_id, _csv(HEADERS, _book(A, PLAIN, owed=True)), "flags.csv",
                  mapping=lambda mapping: {name: column for name, column in mapping.items() if name != "currency"})
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "贷记卡"))))
    _settled(client, case_id)
    assert _money_flows(client, case_id) == []
    assert [item["source_id"] for item in status(client, case_id)["needs_review"]] == [source]
    assert upgrade_reread.run_pending() == {"reread": 0, "skipped": 0}


def test_a_case_package_carries_what_its_material_states(client, make_case):
    case_id, *_ = _late(client, make_case, PLAIN, "贷记卡", owed=True)
    exported = client.get(f"/api/cases/{case_id}/export")
    assert exported.status_code == 200, exported.text
    restored = client.post("/api/cases/import", files={"file": ("case.fundcase", exported.content)})
    assert restored.status_code == 200, restored.text
    copy = int(restored.json()["case_id"])
    assert _money_flows(client, copy) == sorted(_flows(A, PLAIN))
    assert account_kinds.lookup(account_kinds.registered(copy), A)[0] == "owed"
    # A further statement of the card is read by the material that came with the package.
    _import(client, copy, "more.csv", _csv(HEADERS, _book(A, PLAIN, owed=True, day=20)))
    assert len(_money_flows(client, copy)) == 2 * len(PLAIN)


SHOPPING = [("out", "20.00", "转账"), ("out", "50.00", "转账"), ("in", "70.00", "转账"), ("out", "3.00", "转账"),
            ("in", "9.00", "转账"), ("out", "4.50", "转账")]


def _below(rows):
    """The same debt written as a negative balance: a payment lowers it."""
    return [[*row[:5], f"-{row[5]}" if row[5] and not row[5].startswith("-") else row[5].lstrip("-"), *row[6:]] for row in rows]


def _signed(rows):
    """One signed amount and no flag: 负为付出、正为收入."""
    return [[*row[:3], ("-" if row[4] == "出" else "") + row[3], *row[5:]] for row in rows]


@pytest.mark.parametrize("kind", [None, "信用卡"])
@pytest.mark.parametrize("flagged", [True, False])
@pytest.mark.parametrize("balance", ["below", "none"])
def test_a_debt_written_below_zero_or_without_a_balance_counts_as_written(client, make_case, kind, flagged, balance):
    case_id = make_case("SYN kinds below")
    if kind:
        _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, kind))))
    rows = _below(_book(A, SHOPPING, owed=True)) if balance == "below" else _book(A, SHOPPING, balances=False)
    headers = HEADERS if flagged else [name for name in HEADERS if name != "收付标志"]
    view, _ = _import(client, case_id, "flags.csv", _csv(headers, rows if flagged else _signed(rows)))
    assert _money_flows(client, case_id) == sorted(_flows(A, SHOPPING))
    # A card's signs with neither a balance nor a word to show what they mean count, and ask.
    alone = kind and not flagged and balance == "none"
    assert len(_questions(_records(client, case_id, view))) == (len(SHOPPING) if alone else 0)


def test_signs_that_run_with_a_positive_balance_on_a_card_count_as_written_and_ask(client, make_case):
    """The amount's sign reads as a deposit's and so does the balance: money owed, or paid in advance? By the sign, and asked."""
    case_id = make_case("SYN kinds signs")
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "信用卡"))))
    headers = [name for name in HEADERS if name != "收付标志"]
    view, _ = _import(client, case_id, "flags.csv", _csv(headers, _signed(_book(A, SHOPPING))))
    assert _money_flows(client, case_id) == sorted(_flows(A, SHOPPING))
    records = _records(client, case_id, view)
    assert len(_questions(records)) >= 3 and {item["disposition"] for item in records.values()} <= {"accepted", "imported"}


def test_a_balance_alone_says_no_direction_on_a_card(client, make_case):
    """Neither flag nor sign: a rising balance is money received, or money owed."""
    case_id = make_case("SYN kinds unsigned")
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "信用卡"))))
    headers = [name for name in HEADERS if name != "收付标志"]
    _import(client, case_id, "flags.csv", _csv(headers, [[*row[:4], *row[5:]] for row in _book(A, SHOPPING)]))
    assert _money_flows(client, case_id) == []


@pytest.mark.parametrize("told", ["material", "title", "neither"])
@pytest.mark.parametrize("below", [True, False])
def test_a_purchase_taken_back_pairs_however_the_debt_is_written(client, make_case, told, below):
    case_id = make_case(f"SYN kinds back {told}")
    if told == "material":
        _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "信用卡"))))
    movements = [*SHOPPING, ("out", "88.00", "消费"), ("in", "88.00", "消费冲正")]
    rows = _book(A, movements, owed=True)
    rows = _below(rows) if below else rows
    body = (_csv(["信用卡账户明细", *[""] * 7], [HEADERS, *rows]) if told == "title" else _csv(HEADERS, rows))
    _import(client, case_id, "flags.csv", body)
    # Without anything that names the card, a debt written above zero leaves its flags undecided, as before.
    assert _money_flows(client, case_id) == ([] if told == "neither" and not below else sorted(_flows(A, SHOPPING)))


def _preview(client, case_id, body):
    response = client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": ("flags.csv", body)})
    assert response.status_code == 200, response.text
    return response.json()


def _confirm(client, case_id, view):
    base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
    body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
    if ready := view.get("ready_evidence") or view.get("layout_review"):
        body["ready_revision"] = ready["revision"]
    client.post(base + "/commit", json=body).raise_for_status()
    assert poll(client, case_id, view["import_id"])["stage"] == "done"
    _settled(client, case_id)


@pytest.mark.parametrize("before", [None, "活期"])
def test_a_material_that_arrives_between_a_preview_and_its_commit_is_read(client, make_case, before):
    case_id = make_case("SYN kinds between")
    if before:
        _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, before))))
    view = _preview(client, case_id, _csv(HEADERS, _book(A, PLAIN, owed=True)))
    _import(client, case_id, "账户信息2.csv", _csv(MATERIAL, _material((A, CARD_A, "信用卡"))))
    _confirm(client, case_id, view)
    assert _money_flows(client, case_id) == sorted(_flows(A, PLAIN))


def test_a_material_withdrawn_between_a_preview_and_its_commit_is_not_read(client, make_case):
    case_id = make_case("SYN kinds between withdrawn")
    _, job = _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "活期"))))
    view = _preview(client, case_id, _csv(HEADERS, _book(A, PLAIN, wrong=True)))
    response = client.delete(f"/api/batches/{job['result']['batch_id']}", params={"case_id": case_id})
    assert response.status_code == 200, response.text
    _confirm(client, case_id, view)
    assert _money_flows(client, case_id) == []


def test_a_start_looks_again_where_a_withdrawal_could_not(client, make_case, monkeypatch):
    case_id = make_case("SYN kinds start")
    with monkeypatch.context() as stopped:
        stopped.setattr(upgrade_reread, "_mark_stale_kinds", lambda case_id: False)
        _import(client, case_id, "flags.csv", _csv(HEADERS, _book(A, PLAIN, owed=True)))
        _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "贷记卡"))))
    assert _money_flows(client, case_id) == []
    upgrade_reread.start_background()
    _settled(client, case_id)
    assert _money_flows(client, case_id) == sorted(_flows(A, PLAIN))


def test_two_kinds_under_one_card_say_nothing_of_an_account_the_material_does_not_list(client, make_case):
    case_id = make_case("SYN kinds shared card")
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material(("0000SYNY", CARD_A, "信用卡"), ("0000SYNZ", CARD_A, "借记卡"))))
    rows = [[*row, CARD_A] for row in _book(A, SAVINGS, wrong=True)]
    view, _ = _import(client, case_id, "flags.csv", _csv([*HEADERS, "本方卡号"], rows))
    assert _money_flows(client, case_id) == sorted(_flows(A, SAVINGS))
    assert not _questions(_records(client, case_id, view))


@pytest.mark.parametrize("kinds", [("借记卡",), ("借记卡", "信用卡")])
def test_a_card_heading_over_a_deposit_reads_no_sign(client, make_case, kinds):
    """客户借记卡交易流水（含信用卡还款）: the material calls the account a deposit, the heading names a card."""
    case_id = make_case("SYN kinds heading")
    for index, kind in enumerate(kinds):
        _import(client, case_id, f"账户信息{index}.csv", _csv(MATERIAL, _material((A, CARD_A, kind))))
    headers = [name for name in HEADERS if name != "收付标志"]
    body = _csv(["交易流水（含信用卡还款）", *[""] * (len(headers) - 1)], [headers, *_signed(_book(A, SHOPPING, balances=False))])
    view, _ = _import(client, case_id, "flags.csv", body)
    assert _money_flows(client, case_id) == []
    assert len(_questions(_records(client, case_id, view))) == len(SHOPPING)


def test_signs_the_words_deny_wait_on_a_card_only_the_material_names(client, make_case):
    """消费 written plus and 还款 minus: a card statement's notation under no such heading. Never the other way round."""
    case_id = make_case("SYN kinds turned")
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "信用卡"))))
    rows = [("in", "20.00", "消费"), ("in", "50.00", "消费"), ("out", "70.00", "还款"), ("in", "4.00", "消费")]
    headers = [name for name in HEADERS if name != "收付标志"]
    view, _ = _import(client, case_id, "flags.csv", _csv(headers, _signed(_book(A, rows, balances=False))))
    assert _money_flows(client, case_id) == []
    assert len(_questions(_records(client, case_id, view))) == 4


def test_an_unflagged_purchase_taken_back_pairs(client, make_case):
    """−88.00 消费 and +88.00 消费冲正 on a debt written above zero: both leave the money where it was."""
    case_id = make_case("SYN kinds unflagged back")
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "信用卡"))))
    movements = [*SHOPPING, ("out", "88.00", "消费"), ("in", "88.00", "消费冲正")]
    headers = [name for name in HEADERS if name != "收付标志"]
    _import(client, case_id, "flags.csv", _csv(headers, _signed(_book(A, movements, owed=True))))
    assert _money_flows(client, case_id) == sorted(_flows(A, SHOPPING))


@pytest.mark.parametrize("kinds", [("信用卡",), ("信用卡", "借记卡")])
@pytest.mark.parametrize("word", ["还款", "转账"])
def test_a_debt_below_zero_shows_its_own_signs(client, make_case, kinds, word):
    """Repaying 20 of a debt written −175.00 leaves −155.00, beside −20.00: here a minus is money received."""
    case_id = make_case("SYN kinds own signs")
    for index, kind in enumerate(kinds):
        _import(client, case_id, f"账户信息{index}.csv", _csv(MATERIAL, _material((A, CARD_A, kind))))
    movements = [("out", "75.00", "消费"), ("in", "20.00", word), ("in", "30.00", word), ("in", "15.00", word),
                 ("out", "5.00", "消费"), ("in", "10.00", word)]
    turned = [[*row[:3], row[3] if row[4] == "出" else "-" + row[3], *row[5:]] for row in _below(_book(A, movements, owed=True))]
    headers = [name for name in HEADERS if name != "收付标志"]
    view, _ = _import(client, case_id, "flags.csv", _csv(headers, turned))
    assert _money_flows(client, case_id) == sorted(_flows(A, movements))
    assert not _questions(_records(client, case_id, view))


def test_signs_and_balances_at_odds_wait_on_a_card(client, make_case):
    """Below zero, half the rows show a plus is a payment and half that it is a receipt."""
    case_id = make_case("SYN kinds odds")
    _import(client, case_id, "账户信息.csv", _csv(MATERIAL, _material((A, CARD_A, "信用卡"))))
    rows = _signed(_below(_book(A, SHOPPING, owed=True)))
    for row in rows[3:]:
        row[3] = row[3].removeprefix("-") if row[3].startswith("-") else "-" + row[3]
    headers = [name for name in HEADERS if name != "收付标志"]
    view, _ = _import(client, case_id, "flags.csv", _csv(headers, rows))
    assert _money_flows(client, case_id) == []
    assert len(_questions(_records(client, case_id, view))) == len(SHOPPING)
