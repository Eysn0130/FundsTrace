"""A bank's account list says whose card a number is, also in a package that is not the complete family (invented data).

Two accounts of one holder pay each other and each record names the other account by its card, so without the list each
side names a number nobody knows and the transfer counts twice."""
import csv
import io

import pytest

from app import evidence_resolution, feedback_import, table_archive, table_import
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
    return written(columns, *({"交易账号": own, "交易卡号": card, "交易户名": "合成甲", "交易方户名": "合成甲", "交易时间": time, "收付标志": way,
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
