"""A bank's account list says whose card a number is, also in a package that is not the complete family (invented data).

Two accounts of one holder pay each other and each record names the other account by its card, so without the list each
side names a number nobody knows and the transfer counts twice."""
import csv
import io

import pytest

from app import analysis_snapshot, evidence_resolution, feedback_import, mirror_pairs, table_archive, table_import
from test_cross_source_support import register
from test_folder_evidence import archive, complete, entities, preview

ONE, TWO, THREE, FOUR, OTHER = (f"880010000000000{end}" for end in ("101", "202", "303", "404", "909"))
CARD_ONE, CARD_TWO = "6229990000000000100", "6229990000000000209"
BANK = "合成银行"


def written(columns, *rows):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(columns)
    writer.writerows(row if isinstance(row, (list, tuple)) else [row.get(column, "") for column in columns] for row in rows)
    return stream.getvalue().encode("utf-8-sig")


def known(role, width):
    """The heading of that many columns the archive reader knows for ``role``, in one order."""
    if (role, width) == ("account", 18):
        return feedback_import.SCHEMAS[role]
    if len(table_archive.AUXILIARY_SCHEMAS[role]) == width:
        return table_archive.AUXILIARY_SCHEMAS[role]
    return sorted(next(names for names, found in table_archive._SOURCE_AUXILIARY.items() if (found, len(names)) == (role, width)))


def postings(width, own, *rows, card=""):
    columns = sorted(table_import.BANK_FEEDBACK_32_COLUMNS if width == 32 else table_import.BANK_FEEDBACK_31_COLUMNS)
    return written(columns, *({"交易账号": own, "交易卡号": card.get(number, "") if isinstance(card, dict) else card, "交易户名": "合成甲", "交易方户名": "合成甲", "交易时间": time, "收付标志": way,
                               "交易金额": amount, "交易余额": balance, "交易对手账卡号": other, "对手户名": name, "交易币种": "CNY",
                               "交易是否成功": "成功", "交易流水号": number}
                              for time, way, amount, balance, other, name, number in rows))


def listed(account, card, name="合成甲", bank=BANK, **more):
    return {"交易账号": account, "交易卡号": card, "账户开户名称": name, "账号开户银行": bank, "币种": "CNY", **more}


BOTH = (listed(ONE, CARD_ONE), listed(TWO, CARD_TWO))
# The 11 columns of the task list hold neither what a request returned nor which file answers it.
TASKS = written(table_archive.AUXILIARY_SCHEMAS["manifest"], {"任务流水号": "T1", "银行名称": BANK, "请求单号": "SYN-R1"})


def books(width, card="", name=""):
    """Two books; ``card``: what each prints as its own card, ``name``: whom the transfer names."""
    return (postings(width, ONE, ("2026-01-05 09:00:00", "进", "900.00", "900.00", OTHER, "合成乙", "P1"),
                     ("2026-01-06 10:00:00", "出", "250.00", "650.00", CARD_TWO, name, "P2"),
                     ("2026-01-07 09:00:00", "出", "10.00", "640.00", OTHER, "合成乙", "P3"), card=card),
            postings(width, TWO, ("2026-01-05 11:00:00", "进", "30.00", "30.00", OTHER, "合成乙", "P4"),
                     ("2026-01-06 10:00:03", "进", "250.00", "280.00", CARD_ONE, name, "P5"),
                     ("2026-01-08 09:00:00", "出", "20.00", "260.00", OTHER, "合成乙", "P6"), card=card))


def nested(rows, freeze=False):
    """An outer archive with two task lists and inner archives that hold their tables without a folder."""
    one, two = books(32)
    tables = [("客户信息.csv", written(table_archive.AUXILIARY_SCHEMAS["client"], {"客户名称": "合成甲"})),
              ("子账户信息.csv", written(table_archive.AUXILIARY_SCHEMAS["subaccount"], {"开户账号": ONE}))]
    if freeze:
        tables.append(("冻结信息.csv", written(table_archive.AUXILIARY_SCHEMAS["freeze"], {"账号": ONE})))
    return [("任务一.csv", TASKS), ("任务二.csv", TASKS),
            ("甲.zip", archive([("交易明细.csv", one), *tables])),
            ("乙.zip", archive([("交易明细.csv", two), ("账户信息.csv", written(known("account", 43), *rows))]))]


def foldered(rows):
    """Tables one folder deep, and a task list whose rows do not fit its heading."""
    one, two = books(31)
    return [("任务.csv", written(known("manifest", 14), ["T1", BANK, "个人"], ["T2", BANK])),
            ("一/交易明细.csv", one), ("二/交易明细.csv", two), ("一/账户信息.csv", written(known("account", 45), *rows)),
            ("一/客户信息.csv", written(known("client", 21), {"客户名称": "合成甲"})),
            ("一/子账户信息.csv", written(known("subaccount", 13), {"开户账号": ONE})),
            ("一/冻结信息.csv", written(known("freeze", 12), {"账号": ONE}))]


def plain(width):
    """One list beside the statements, nothing else."""
    return lambda rows: [("明细一.csv", books(32)[0]), ("明细二.csv", books(32)[1]), ("账户.csv", written(known("account", width), *rows))]


FORMS = {"nested": nested, "nested with freezes": lambda rows: nested(rows, freeze=True), "foldered": foldered,
         "43 columns": plain(43), "45 columns": plain(45)}


def taken(client, make_case, members, name="Synthetic account list"):
    cid = make_case(name)
    assert not evidence_resolution.complete_family(io.BytesIO(archive(members)))
    job = complete(client, cid, preview(client, cid, members, zipped=True, scope_bank=None))
    assert job["stage"] == "done", job
    return cid


def counted(client, database, cid):
    """(records counted, their sum, questions open)."""
    stats = client.get(f"/api/v1/cases/{cid}/stats").json()
    [waiting] = database.q_raw("select count(*) n from mirror_groups where case_id=? and verdict is null", [cid])
    assert database.q_raw("select count(*) n from flows where case_id=?", [cid]) == [{"n": 6}]  # a list is no payment
    return stats["flows"], stats["amount_total"], waiting["n"]


ONCE, TWICE, ASKED = (5, "1210.00", 0), (6, "1460.00", 0), (6, "1460.00", 1)


@pytest.mark.parametrize("form", FORMS)
def test_a_transfer_between_two_accounts_of_one_holder_counts_once(client, database, make_case, form):
    assert counted(client, database, taken(client, make_case, FORMS[form](BOTH))) == ONCE


SAID = {
    "no list": ((), TWICE),
    "no card": ([listed(ONE, ""), listed(TWO, "")], TWICE),
    "no account": ([listed("", CARD_ONE), listed("", CARD_TWO)], TWICE),
    "no bank": ([listed(ONE, CARD_ONE, bank=""), listed(TWO, CARD_TWO, bank="")], TWICE),
    "the card again as the account": ([listed(CARD_ONE, CARD_ONE), listed(CARD_TWO, CARD_TWO)], TWICE),
    "masked account": ([listed("880010******0101", CARD_ONE), listed("880010******0202", CARD_TWO)], TWICE),
    "masked card": ([listed(ONE, "622999******0101"), listed(TWO, "622999******0202")], TWICE),
    "several accounts": ([*BOTH, listed(THREE, CARD_ONE), listed(FOUR, CARD_TWO)], ASKED),
    "another account without a bank": ([*BOTH, listed(THREE, CARD_ONE, bank=""), listed(FOUR, CARD_TWO, bank="")], ASKED),
    "another account not whole": ([*BOTH, listed("880010******0303", CARD_ONE), listed("880010******0404", CARD_TWO)], ASKED),
    "another holder": ([*BOTH, listed(THREE, CARD_ONE, "合成丙"), listed(FOUR, CARD_TWO, "合成丙")], ASKED),
}


@pytest.mark.parametrize("said", SAID)
def test_what_a_list_does_not_prove_joins_nothing(client, database, make_case, said):
    rows, outcome = SAID[said]
    assert counted(client, database, taken(client, make_case, plain(43)(rows))) == outcome


@pytest.mark.parametrize("width", [18, 43, 45])
@pytest.mark.parametrize("first", [True, False])
def test_a_list_on_its_own_says_the_same(client, database, make_case, width, first):
    cid = make_case("Synthetic list alone")
    files = [("one.csv", books(32)[0]), ("two.csv", books(32)[1])]
    files.insert(0 if first else 2, ("list.csv", written(known("account", width), *BOTH)))
    for file in files:
        register(client, cid, file)
    assert counted(client, database, cid) == ONCE


def printed(width=32, name=""):
    """The same transfer, but each book prints its own card beside its account: that ties the two today."""
    return [("明细一.csv", books(width, CARD_ONE, name)[0]), ("明细二.csv", books(width, CARD_TWO, name)[1])]


QUIET = {
    "no list": (),
    "the card again as the account": (listed(CARD_ONE, CARD_ONE), listed(CARD_TWO, CARD_TWO)),
    "the same, without bank and holder": (listed(CARD_ONE, CARD_ONE, "", ""), listed(CARD_TWO, CARD_TWO, "", "")),
    "no bank": (listed(ONE, CARD_ONE, bank=""), listed(TWO, CARD_TWO, bank="")),
    "short codes": (listed("0101", CARD_ONE), listed("0202", CARD_TWO)),
    "joined codes": (listed(ONE + "_1", CARD_ONE), listed(TWO + "_1", CARD_TWO)),
    "accounts alone": (listed(ONE, ""), listed(TWO, "")),
    "the same tie": BOTH,
    "other cards of the accounts": (listed(ONE, "6229990000000000308"), listed(TWO, "6229990000000000407")),
}


@pytest.mark.parametrize("said", QUIET)
def test_a_list_that_contradicts_nothing_costs_no_match_and_no_question(client, database, make_case, said):
    """What the books' own rows tie today stays tied, and what is asked today is still asked or proved."""
    ends = "select f.id,e.payer_account,e.payee_account,e.self_account from effective_flows e join flows f on f.id=e.id where e.case_id=? order by f.id"
    cid = taken(client, make_case, [*printed(), ("账户.csv", written(known("account", 43), *QUIET[said]))])
    assert counted(client, database, cid) == ONCE
    assert {row["self_account"] for row in database.q_raw(ends, [cid])} == {ONE, TWO}
    asked = [("明细一.csv", books(32, name="合成甲")[0]), ("明细二.csv", books(32, name="合成甲")[1])]
    other = taken(client, make_case, [*asked, ("账户.csv", written(known("account", 43), *QUIET[said]))], "Synthetic question")
    assert counted(client, database, other) == (ONCE if said == "the same tie" else ASKED)


def entered(client, database, make_case, way, name="Synthetic account list"):
    if way == "package":
        return taken(client, make_case, nested(BOTH), name)
    cid = make_case(name)
    for file in (("one.csv", books(32)[0]), ("two.csv", books(32)[1]), ("list.csv", written(known("account", 45), *BOTH))):
        register(client, cid, file)
    return cid


@pytest.mark.parametrize("way", ["package", "alone"])
def test_a_case_from_before_gains_the_tie_when_it_is_read_again(client, database, make_case, monkeypatch, way):
    from app import table_structure_reading as reading
    from app.services import imports, upgrade_reread
    from test_ordinary_role_headers import cold_reopen, status

    with monkeypatch.context() as old:
        old.setattr(reading, "listed_cards", lambda: False)
        old.setattr(reading, "POLICY", "table-structure-reading-v25")
        old.setattr(upgrade_reread, "REREAD_GENERATION", upgrade_reread.REREAD_GENERATION - 1)
        old.setattr(imports, "_READING_GATES", {**imports._READING_GATES, reading.RECEIPT_KEY: (25, reading.REPREVIEW)})
        read = table_import.standalone_source_auxiliary
        old.setattr(table_import, "standalone_source_auxiliary", lambda source, suffix, *_: read(
            source, suffix, table_import.STANDALONE_SOURCE_AUXILIARY_PROFILE))
        cid = entered(client, database, make_case, way)
    assert counted(client, database, cid) == TWICE
    rows = "select id,payer_account,payee_account,amount,currency,trade_time,balance from flows where case_id=? order by trade_no"
    before = database.q_raw(rows, [cid])
    cold_reopen(database)
    upgrade_reread.run_pending()
    now = status(client, cid)
    assert (now["state"], now["needs_review"]) == ("current", [])
    assert counted(client, database, cid) == ONCE
    assert [{**row, "id": 0} for row in database.q_raw(rows, [cid])] == [{**row, "id": 0} for row in before]
    returned = client.post(f"/api/v1/cases/{cid}/reread/revert", json={"expected_revision": now["revert_revision"]})
    assert returned.status_code == 200, returned.text
    assert counted(client, database, cid) == TWICE


@pytest.mark.parametrize("way", ["package", "alone"])
def test_the_tie_is_kept_with_the_case_and_goes_with_the_list(client, database, make_case, way):
    from test_mirror_pending_groups import export_import

    cid = entered(client, database, make_case, way)
    _, restored = export_import(client, cid)
    assert counted(client, database, cid) == counted(client, database, restored) == ONCE
    if way == "alone":
        [batch] = database.q_raw("""select o.batch_id from import_source_operations o join import_sources s on s.case_id=o.case_id
            and s.source_id=o.source_id where o.case_id=? and s.parser_version=?""", [cid, table_import.STANDALONE_ACCOUNT_LIST_PROFILE])
        assert client.delete(f"/api/batches/{batch['batch_id']}", params={"case_id": cid}).status_code == 200
        assert counted(client, database, cid) == TWICE
    # Another case never hears of it.
    bare = make_case("Synthetic neighbour")
    for file in (("one.csv", books(32)[0]), ("two.csv", books(32)[1])):
        register(client, bare, file)
    assert counted(client, database, bare) == TWICE


def test_two_lists_of_two_files_that_disagree_prove_nothing_and_ask(client, database, make_case):
    cid = entered(client, database, make_case, "alone")
    register(client, cid, ("other.csv", written(known("account", 45), listed(THREE, CARD_ONE, "合成丙"), listed(FOUR, CARD_TWO, "合成丙"))))
    assert counted(client, database, cid) == ASKED


NEXT = "880010000000000505"


def chain(gap, rows, prints):
    """ONE pays TWO, and ``gap`` seconds later TWO pays the same sum on to NEXT. TWO writes the money that came by CARD_ONE,
    the card that ONE's own rows print (``prints``) or do not."""
    def at(seconds):
        return f"2026-01-06 10:{seconds // 60:02d}:{seconds % 60:02d}"

    def book(own, end, *moves, card=""):
        first = ("2026-01-05 09:00:00", "进", "900.00", "900.00", OTHER, "合成丁", f"S{end}")
        last = ("2026-01-08 09:00:00", "出", "10.00", f"{float(moves[-1][3]) - 10:.2f}", OTHER, "合成丁", f"T{end}")
        return postings(32, own, first, *moves, last, card=card)

    return [("一.csv", book(ONE, 1, (at(60), "出", "250.00", "650.00", TWO, "", "R1"), card=CARD_ONE if prints else "")),
            ("二.csv", book(TWO, 2, (at(61), "进", "250.00", "1150.00", CARD_ONE, "", "A1"),
                           (at(60 + gap), "出", "250.00", "900.00", NEXT, "", "A2"))),
            ("三.csv", book(NEXT, 3, (at(62 + gap), "进", "250.00", "1150.00", TWO, "", "P1"))),
            *([("账户.csv", written(known("account", 43), *rows))] if rows else [])]


def outcome(database, cid):
    """(the pairs counted once, the groups that wait), each by its serials."""
    pairs = database.q_raw("""select a.trade_no one,b.trade_no other from mirror_pairs p join flows a on a.id=p.flow_id
        join flows b on b.id=p.kept_id where p.case_id=? and p.flow_id<>p.kept_id""", [cid])
    waiting = database.q_raw("""select list(f.trade_no) serials from mirror_groups g join mirror_group_members m on m.case_id=g.case_id
        and m.group_key=g.group_key join flows f on f.id=m.flow_id where g.case_id=? and g.verdict is null group by g.group_key""", [cid])
    return (sorted("+".join(sorted((row["one"], row["other"]))) for row in pairs),
            sorted("+".join(sorted(row["serials"])) for row in waiting))


HELD = [listed(ONE, CARD_ONE), listed(FOUR, CARD_ONE)]


@pytest.mark.parametrize("gap", [70, 115])
@pytest.mark.parametrize("rows", [(), HELD[:1], HELD, HELD[1:]], ids=["no list", "its account", "two accounts", "another account"])
def test_a_card_a_book_prints_outweighs_the_list_and_costs_the_next_pair_nothing(client, database, make_case, gap, rows):
    cid = taken(client, make_case, chain(gap, rows, True))
    assert outcome(database, cid) == (["A1+R1", "A2+P1"], [])
    # Nor is the card ONE's for the rows of others: they still write it as it stands, unless the list gives it to ONE alone.
    alone = rows in ((), HELD[:1])
    assert database.q_raw("select payer_account from ledger_key_flows where case_id=? and trade_no='A1'", [cid]) == [{"payer_account": ONE if alone else CARD_ONE}]


@pytest.mark.parametrize("rows", [(), HELD[1:]], ids=["no list", "another account"])
def test_a_list_that_gives_the_card_to_an_account_without_a_book_takes_no_question_away(client, database, make_case, rows):
    cid = taken(client, make_case, chain(70, rows, False))
    pairs, waiting = outcome(database, cid)
    assert pairs == [] and "A1+R1" in waiting


@pytest.mark.parametrize("prints", [True, False])
def test_only_the_card_a_row_prints_as_its_own_outweighs_the_list(client, database, make_case, prints):
    """TWO's payment names CARD_ONE, which the list gives to FOUR alone; the receipt stands on ONE, a second later."""
    def around(amount):
        return ("2026-01-05 09:00:00", "进", "900.00", "900.00", OTHER, "合成丁", "S"), ("2026-01-08 09:00:00", "出", "10.00", amount, OTHER, "合成丁", "T")

    first, last = around("640.00")
    paid = postings(32, TWO, first, ("2026-01-06 10:00:00", "出", "250.00", "650.00", CARD_ONE, "", "A1"), last)
    first, last = around("1140.00")
    got = postings(32, ONE, first, ("2026-01-06 10:00:01", "进", "250.00", "1150.00", TWO, "", "R1"), last, card=CARD_ONE if prints else "")
    cid = taken(client, make_case, [("一.csv", paid), ("二.csv", got), ("账户.csv", written(known("account", 43), *HELD[1:]))])
    pairs, waiting = outcome(database, cid)
    assert "A1+R1" in (pairs if prints else waiting) and "A1+R1" not in (waiting if prints else pairs)


SPELT = {"the same": (BANK, BANK, True), "a branch of it": (BANK, BANK + "北城支行", True), "another": ("合成甲银行", "丙丁银行", False)}


@pytest.mark.parametrize("texts", SPELT)
def test_the_bank_a_list_prints_parts_two_numbers_of_one_book_only_where_it_is_another(client, make_case, texts):
    """B's statement stands under two numbers and the list has a row for each, the card written as the account."""
    from app import mirror_relations
    from test_ledger_identity import _read
    from test_one_book_proof import NUMBERS, _found, _import, _moves

    one, other, joined = SPELT[texts]
    cid = _import(client, make_case, NUMBERS[:2], *_moves(paid_to=NUMBERS[:2]))
    assert _found(cid) == ({"120s": 30}, 0)
    rows = [listed(number, number, "李四", bank) for number, bank in zip(NUMBERS, (one, other))]
    register(client, cid, ("list.csv", written(known("account", 45), *rows)), timeout=120)
    _read(cid)
    assert (len(mirror_relations.one_book(cid)), _found(cid)) == ((2, ({"120s": 30}, 0)) if joined else (0, ({}, 30)))


DAY = "2026-01-20 "
UNKNOWN = "6229990000000000977"
IN, OUT = (DAY + "10:00:01", 250, CARD_ONE, "a1"), (DAY + "10:00:00", -250, TWO, "r1")
# What TWO's book writes of the card ONE's rows print, and what ONE's book writes of TWO.
MEETINGS = {
    "a payment to the card": ([(DAY + "10:00:00", -250, CARD_ONE, "a1")], [(DAY + "10:00:01", 250, TWO, "r1")]),
    "two within the two minutes": ([IN, (DAY + "10:00:21", 250, CARD_ONE, "a2")], [OUT, (DAY + "10:00:20", -250, TWO, "r2")]),
    "a receipt booked later": ([IN, (DAY + "10:49:01", 250, CARD_ONE, "a2")], [OUT, (DAY + "10:40:00", -250, TWO, "r2")]),
    "sent back before, booked late": ([IN, ("2026-01-15 10:00:00", -250, CARD_ONE, "a2")], [OUT, ("2026-01-15 10:09:01", 250, TWO, "r2")]),
    "named by a card too": ([IN], [(DAY + "10:00:00", -250, CARD_TWO, "r1")]),
    "beside a number nobody knows": ([IN, (DAY + "10:00:30", 250, UNKNOWN, "a2")], [OUT]),
    "one receipt more than payments": ([IN, (DAY + "10:00:21", 250, CARD_ONE, "a2")], [OUT]),
}


def ledger(own, moves, card):
    balance, rows = 5000, []
    for time, amount, other, serial in sorted([("2026-01-01 09:00:00", -10, OTHER, "s"), *moves, ("2026-02-20 09:00:00", -10, OTHER, "t")]):
        balance += amount
        rows.append((time, "进" if amount > 0 else "出", f"{abs(amount)}.00", f"{balance}.00", other, "合成丁" if other == OTHER else "", serial))
    return postings(32, own, *rows, card=card)


@pytest.mark.parametrize("prints", [True, False], ids=["printed", "not printed"])
@pytest.mark.parametrize("meeting", MEETINGS)
def test_beside_a_row_that_prints_the_card_a_list_changes_nothing(client, database, make_case, meeting, prints):
    """``prints``: whether ONE's rows print CARD_ONE. Where none does, the list may leave a question open, never silence a record."""
    theirs, ours = MEETINGS[meeting]
    files = [("二.csv", ledger(TWO, theirs, CARD_TWO)), ("一.csv", ledger(ONE, ours, CARD_ONE if prints else ""))]
    found = {name: outcome(database, taken(client, make_case, [*files, *([("账户.csv", written(known("account", 43), *rows))] if rows else [])], name))
             for name, rows in (("no list", ()), ("two accounts", HELD), ("another account", HELD[1:]))}
    today = found.pop("no list")
    for now in found.values():
        if prints:
            assert now == today
        else:
            spoken = [{serial for group in side for one in group for serial in one.split("+")} for side in (today, now)]
            assert spoken[0] <= spoken[1]


@pytest.mark.parametrize("paid,got", [(1, 2), (2, 1)], ids=["two receipts", "two payments"])
@pytest.mark.parametrize("named", [ONE, CARD_ONE], ids=["by the account", "by the card"])
@pytest.mark.parametrize("rows", [[listed(TWO, CARD_TWO)], [listed(TWO, CARD_TWO), *HELD]], ids=["one account", "a card with two more"])
def test_a_payment_with_several_possible_receipts_shows_them_all(client, database, make_case, paid, got, named, rows):
    """The list tells whose card some receipts name, so that they seem to be the payments' own: the one that names a number
    nobody knows may be it all the same, and was asked about before."""
    theirs = [(DAY + f"10:00:{at * 10:02}", -250, named, f"a{at}") for at in range(paid)]
    ours = [(DAY + "10:00:30", 250, UNKNOWN, "r9"), *((DAY + f"10:00:{at * 10 + 1:02}", 250, CARD_TWO, f"r{at}") for at in range(got))]
    files = [("二.csv", ledger(TWO, theirs, "")), ("一.csv", ledger(ONE, ours, CARD_ONE)), ("账户.csv", written(known("account", 43), *rows))]
    pairs, waiting = outcome(database, taken(client, make_case, files))
    assert pairs == [] and waiting == ["+".join(sorted(serial for *_, serial in (*theirs, *ours)))]


NEW_CARD = "6229990000000000985"


@pytest.mark.parametrize("prints", ["", NEW_CARD], ids=["no card", "a new card"])
@pytest.mark.parametrize("time", ["10:00:03", "11:30:00"], ids=["seconds", "same day"])
def test_a_list_that_names_another_account_ends_no_question_that_account_cannot_answer(client, database, make_case, time, prints):
    """The list gives the card to FOUR, whose statement is here: it settles the question where FOUR received the payment, and
    only there. An old or wrong list leaves it open."""
    paid = [(DAY + "10:00:00", -250, CARD_ONE, "a1")]
    files = [("二.csv", ledger(TWO, paid, "")), ("一.csv", ledger(ONE, [(DAY + time, 250, TWO, "r1")], prints))]
    list_file = ("账户.csv", written(known("account", 43), *HELD[1:]))
    received, silent = ([(DAY + "10:00:04", 250, TWO, "f1")], [("2026-01-22 10:00:00", 90, TWO, "f2")])
    assert outcome(database, taken(client, make_case, files, "no list")) == ([], ["a1+r1"])
    cid = taken(client, make_case, [*files, ("四.csv", ledger(FOUR, silent, "")), list_file], "not FOUR's")
    assert outcome(database, cid) == ([], ["a1+r1"])
    # As if TWO's row named FOUR by its account.
    plain = [("二.csv", ledger(TWO, [(*paid[0][:2], FOUR, "a1")], "")), files[1], ("四.csv", ledger(FOUR, received, ""))]
    named = outcome(database, taken(client, make_case, plain, "by account"))
    assert outcome(database, taken(client, make_case, [*files, ("四.csv", ledger(FOUR, received, "")), list_file], "FOUR's")) == named
    # The user's answer about the two records stands against the list.
    members = [row["flow_id"] for row in database.q_raw("select flow_id from mirror_group_members where case_id=?", [cid])]
    [group] = database.q_raw("select group_key from mirror_groups where case_id=?", [cid])
    mirror_pairs.decide(cid, group["group_key"], members, "same", analysis_snapshot.revision(cid), scope="pair")
    assert outcome(database, cid) == (["a1+r1"], [])


@pytest.mark.parametrize("rows", [HELD[:1], HELD[1:], HELD], ids=["ONE's", "FOUR's", "both"])
def test_a_card_two_accounts_print_is_neither_ones_whatever_a_list_says(client, database, make_case, rows):
    """TWO's payment to the card reached FOUR, whose file lacks it; ONE's receipt is of another payment, missing in TWO's file."""
    files = [("二.csv", ledger(TWO, [(DAY + "08:00:00", -250, CARD_ONE, "a1")], "")), ("一.csv", ledger(ONE, [(DAY + "09:00:00", 250, TWO, "r1")], CARD_ONE)),
             ("四.csv", ledger(FOUR, [("2026-01-22 10:00:00", 90, TWO, "f2")], CARD_ONE))]
    today = outcome(database, taken(client, make_case, files, "no list"))
    assert today == ([], ["a1+r1"])
    assert outcome(database, taken(client, make_case, [*files, ("账户.csv", written(known("account", 43), *rows))], "listed")) == today


@pytest.mark.parametrize("back", [TWO, CARD_TWO], ids=["by its account", "by another number of it"])
@pytest.mark.parametrize("pays", [True, False], ids=["the card is paid", "the card pays"])
@pytest.mark.parametrize("others", ["nobody", "a second book prints it", "a second book received it"])
def test_a_card_one_book_alone_prints_is_that_books_where_the_two_name_each_other(client, database, make_case, back, pays, others):
    """TWO's row names CARD_ONE, which ONE's book prints on another row and the list gives to ONE and FOUR; ONE's row names TWO.
    A second book that prints the card leaves it open. One that has the same receipt changes what stands without a list as little."""
    way = -250 if pays else 250
    times = ("10:00:00", "10:00:01") if pays else ("10:00:01", "10:00:00")
    late = {"nobody": ("2026-01-22 10:00:00", 90, TWO, "f2"), "a second book prints it": ("2026-01-22 10:00:00", 90, TWO, "f2"),
            "a second book received it": (DAY + "10:00:02", -way, TWO, "f1")}[others]
    files = [("二.csv", ledger(TWO, [(DAY + times[0], way, CARD_ONE, "a1")], "")),
             ("一.csv", ledger(ONE, [(DAY + times[1], -way, back, "r1"), ("2026-01-25 10:00:00", 70, OTHER, "r0")], {"r0": CARD_ONE})),
             ("四.csv", ledger(FOUR, [late], CARD_ONE if others == "a second book prints it" else ""))]
    register_two = listed(TWO, CARD_TWO)
    today = outcome(database, taken(client, make_case, [*files, ("账户.csv", written(known("account", 43), register_two))], "without"))
    found = outcome(database, taken(client, make_case, [*files, ("账户.csv", written(known("account", 43), register_two, *HELD))], "with"))
    assert found == today
    assert (found[0] == ["a1+r1"]) == (others == "nobody") and (others == "nobody" or any("a1" in group for group in found[1]))
