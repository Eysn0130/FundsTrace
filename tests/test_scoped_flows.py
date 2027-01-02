"""Records read for chosen accounts or IDs alone are the rows of the whole view, value by value."""
from datetime import datetime, timedelta
import random
import re

import pytest

from app import account_identity, db, scoped_flows

VIEWS = ("effective_flows", "effective_visible_flows")
OWN = [f"62280000000000{n:02d}" for n in range(4)]
OTHERS = [f"6217000000000{n:03d}" for n in range(6)]
CARDS = [f"62140000000000{n:02d}" for n in range(5)]
# Numbers as a source may write them: spaced, partly hidden, a placeholder, nothing.
def _spaced(number):
    return f"{number[:4]} {number[4:]}"


SPELLED = {_spaced(number): number for number in [*OWN[:2], OTHERS[0], *CARDS[:3]]}
PARTIAL = [f"{number[:6]}****{number[-4:]}" for number in (OWN[0], OTHERS[0])]
WRITTEN = [*OWN, *OTHERS, *CARDS, *SPELLED, *PARTIAL, "0000", "无", "", None]
ENTITIES = [*OWN[:2], *OTHERS[:2], "acct:1", "acct:O'Neil"]
# Numbers two exports prove to be one ledger, and the one they are read as.
ONE_LEDGER = {OWN[1]: OWN[0], OTHERS[3]: OTHERS[2], OTHERS[4]: OTHERS[2], "acct:1": OWN[3]}


def _stated_cards(number, pick):
    """The cards a record states beside a number. Two cards name one account each: one by its plain number, one
    where source and record write both apart. The third is stated beside two accounts, by the second in another
    writing only, and the rest beside several: they name none. A case that has judged its cards reads them from
    ``card_accounts`` alone, whatever the records state."""
    if number in (OWN[0], _spaced(OWN[0])):
        return [CARDS[0]]
    if number == _spaced(OWN[1]):
        return [_spaced(CARDS[1])]
    if number in OWN[2:]:
        return [CARDS[2] if number == OWN[2] else _spaced(CARDS[2])]
    return pick.sample(["6214999900000000", "6214999900000001"], pick.choice([1, 1, 2]))


def _moves_kept():
    """Whether this version keeps which way a move inside one account went (own_transfers)."""
    return bool(db.q_raw("select 1 from information_schema.tables where table_name='own_transfers'"))


def _fill(case_id, seed):
    """A case whose stored rows meet in every way the views read them, whatever an import would write."""
    pick = random.Random(seed)
    ids = list(range(case_id * 1000, case_id * 1000 + 300))
    rows = {name: [] for name in ("flows", "ledger", "endpoints", "cards", "partials", "moves", "folds", "reversals", "card ends", "parties")}
    for flow in ids:
        own = pick.choice([*OWN, *SPELLED, *CARDS[:2], "", None])
        payer, payee = pick.choice(WRITTEN), pick.choice(WRITTEN)
        if pick.random() < .8:
            payer, payee = pick.choice([(own, payee), (payer, own), (own, own)])
        rows["flows"].append([flow, case_id, 1, str(flow), datetime(2026, 1, 1) + timedelta(minutes=pick.randrange(5000)),
                              pick.choice(["甲", "乙", ""]), payer, pick.choice(["", "银行"]), pick.choice(["甲", "乙", ""]),
                              payee, pick.choice(["", "银行"]), pick.choice(["0", "1.00", "2.50"]), pick.choice([None, "9.00"]),
                              pick.choice(["CNY", "USD"]), "摘要", own, pick.choice(["甲", "乙", ""])])
        if pick.random() < .15:
            rows["ledger"].append([case_id, flow, pick.choice(WRITTEN), "丙", None])
        if pick.random() < .4:
            rows["endpoints"] += [[case_id, flow, role, pick.choice(ENTITIES), "confirmed", "", pick.choice(["", *OWN]),
                                   pick.choice(["", *CARDS]), pick.choice(["confirmed", "missing", "conflict"])]
                                  for role in pick.sample(["payer", "payee", "self", "counter"], pick.randint(1, 4))]
        for role, number in (("payer", payer), ("payee", payee), ("self", own)):
            if number and pick.random() < .3:
                rows["cards"] += [[case_id, flow, role, number, card] for card in _stated_cards(number, pick)]
        rows["partials"] += [[case_id, flow, number, pick.choice([*OWN, *CARDS, *OTHERS]), "t"]
                             for number in sorted({payer, payee, own} & set(PARTIAL)) if pick.random() < .7]
        rows["card ends"] += [[case_id, flow, role, pick.choice([*OWN, *ENTITIES]), "t"] for role in ("payer", "payee") if pick.random() < .1]
        if flow % 23 == 0:  # Paired with a row of another file, or only asked about.
            rows["reversals"].append([case_id, "SYN", flow, flow, "reversal", flow % 3 > 0, "SYN-2", flow])
        if own and (payer == own) != (payee == own) and pick.random() < .2:  # The party other prints of the posting name.
            rows["parties"].append([case_id, flow, "payee" if payer == own else "payer", pick.choice(["", *OTHERS, *SPELLED, *CARDS]),
                                    pick.choice(["", "丁"]), "SYN", flow, pick.choice([None, None, "[]"]), None])
        if payer and payer == payee and pick.random() < .8:
            rows["moves"].append([case_id, flow, pick.choice(["in", "out", "unknown"]), pick.random() < .8])
        if pick.random() < .1:  # Counted with another record as one leg, whose ends it takes.
            ends = [pick.choice([*OWN, *OTHERS]), pick.choice([*OWN, *OTHERS, ""])] if pick.random() < .8 else [None, None]
            rows["folds"].append([case_id, flow, ids[0], pick.choice([None, None, "unproven"]), OWN[0], *ends])
    rows["spellings"] = [[case_id, raw, account] for raw, account in SPELLED.items()]
    rows["decided"] = [[case_id, card, pick.choice(OWN), f"d{card}"] for card in CARDS[3:]]
    rows["entities"] = [[case_id, entity, "account", entity, entity, "银行", "{}"] for entity in ENTITIES[::2]]
    if seed >= 10:
        rows["judged"] = [[case_id, CARDS[0], OWN[0]], [case_id, CARDS[1], OWN[1]], [case_id, CARDS[2], OWN[2]], [case_id, CARDS[2], OWN[3]]]
        rows["state"] = [[case_id, "judged"]]
        rows["cards"] += [[case_id, flow, "self", OWN[3], CARDS[0]] for flow in ids[:5]]
    rows["identities"] = [[case_id, member, ledger, "t"] for member, ledger in ONE_LEDGER.items()]
    rows["identity state"] = [[case_id, account_identity.POLICY]]
    tables = {"folds": "ledger_leg_folds(case_id,flow_id,leg,held,ledger,payer,payee)", "identities": "ledger_identities",
              "identity state": "ledger_identity_state(case_id,policy)",
              "flows": "flows(id,case_id,batch_id,trade_no,trade_time,payer_name,payer_account,payer_bank,payee_name,"
                       "payee_account,payee_bank,amount,balance,currency,summary,self_account,self_name)",
              "ledger": "source_ledger_index(case_id,flow_id,counter_account,counter_name,counter_bank)",
              "endpoints": "resolved_endpoints", "cards": "flow_source_cards", "partials": "account_partials",
              "spellings": "account_spellings", "decided": "mirror_card_aliases", "card ends": "mirror_card_ends", "entities": "resolution_entities",
              "parties": "counterparty_copies", "judged": "card_accounts", "reversals": "case_reversals", "state": "resolution_state(case_id,revision)"}
    if _moves_kept():
        tables["moves"] = "own_transfers"
    with db.transaction() as con:
        for name, found in rows.items():
            if name not in tables:
                continue
            marks = "(" + ",".join("?" * len(found[0])) + ")"
            con.execute(f"insert into {tables[name]} values " + ",".join([marks] * len(found)), [v for row in found for v in row])
    return ids


def _rows(sql, params=()):
    return sorted(repr(sorted(row.items())) for row in db.q_raw(sql, list(params)))


@pytest.fixture(params=range(2))
def filled(request, make_case):
    # Another case holding the same numbers must never be read into this one.
    cases = [make_case(f"SYN scoped {request.param} {n}") for n in range(2)]
    return cases[0], [_fill(case, request.param * 10 + n) for n, case in enumerate(cases)][0]


@pytest.fixture(params=(1, 0), ids=("alone", "from the whole case"))
def share(request, monkeypatch):
    """Every account read alone, or every one as an account that holds most of its case."""
    monkeypatch.setattr(scoped_flows, "LARGEST_SHARE", request.param)


@pytest.mark.parametrize("view", VIEWS)
def test_every_account_reads_the_rows_of_the_whole_view(filled, share, view):
    case_id, _ = filled
    whole = db.q_raw(f"select * from {view} where case_id=?", [case_id])
    assert {row["card"] for row in db.q_raw("select card from card_account_aliases where case_id=?", [case_id])} == {
        CARDS[0], CARDS[1], *CARDS[3:]}, "the cards must be read as accounts here"
    sides = ("payer_account", "payee_account", "self_account")
    written = {row[prefix + side] for row in whole for side in sides for prefix in ("", "raw_")} - {None}
    seen = 0
    for account in sorted(written | set(ENTITIES) | set(CARDS)):
        expected = sorted(repr(sorted(row.items())) for row in whole if account in [row[side] for side in sides])
        assert _rows("select * from " + scoped_flows.of(case_id, [account], view)) == expected, account
        seen += bool(expected)
    assert seen > 10 and "" in written


@pytest.mark.parametrize("view", VIEWS)
def test_several_accounts_and_chosen_ids_read_the_rows_of_the_whole_view(filled, share, view):
    case_id, ids = filled
    accounts = [OWN[0], OTHERS[1], "acct:O'Neil"]
    marks = "(select unnest(?::varchar[]))"
    assert _rows("select * from " + scoped_flows.of(case_id, accounts, view)) == _rows(
        f"select * from {view} where case_id=? and (payer_account in {marks} or payee_account in {marks} or self_account in {marks})",
        [case_id, accounts, accounts, accounts])
    assert _rows("select * from " + scoped_flows.of(case_id, [], view)) == []
    assert _rows("select * from " + scoped_flows.of(case_id, accounts[:1], view, [*ids[:30], 1])) == _rows(
        f"select * from {view} where case_id=? and (? in (payer_account,payee_account,self_account) or id in (select unnest(?::bigint[])))",
        [case_id, accounts[0], ids[:30]])
    for chosen in ([], ids[:1], random.Random(7).sample(ids, 40), [*ids, 1, 2 ** 62]):
        expected = _rows(f"select * from {view} where case_id=? and id in (select unnest(?::bigint[]))", [case_id, chosen])
        assert _rows(f"select * from {view}_among(?,?)", [case_id, chosen]) == expected
        assert _rows("select * from " + scoped_flows.among(case_id, chosen, view)) == expected


def test_records_writing_a_number_of_the_account_are_all_found(filled, share):
    case_id, _ = filled
    whole = db.q_raw("select * from effective_flows where case_id=?", [case_id])
    for account in [*OWN, *ENTITIES]:
        numbers = {row["raw_self_account"] for row in whole if row["self_account"] == account}
        wanted = {row["id"] for row in whole if account in (row["payer_account"], row["payee_account"], row["self_account"])
                  or {row["raw_payer_account"], row["raw_payee_account"]} & (numbers - {None})}
        assert wanted <= {row["id"] for row in db.q_raw("select id from " + scoped_flows.of_written(case_id, [account]))}, account


def test_a_caller_s_own_names_never_stand_in_for_the_tables(filled, share):
    case_id, ids = filled
    taken = [row["n"] for row in db.q_raw("select table_name n from information_schema.tables where table_schema='main'")]
    names = "with " + ",".join(f'"{name}" as (select 1 id)' for name in [*taken, "wanted", "asked", "picked_flows"]) + " "
    for relation in [scoped_flows.among(case_id, ids[:30], view) for view in VIEWS] + [
            scoped_flows.of(case_id, [OWN[0]]), scoped_flows.of_written(case_id, [OWN[0]])]:
        assert _rows(names + "select * from " + relation) == _rows("select * from " + relation)


def test_an_account_holding_most_of_the_case_is_read_from_the_whole_case(make_case):
    """Kept at once, its rows would take more memory than the case streamed through its maps."""
    case_id = make_case("SYN one large ledger")
    db.x("""insert into flows(id,case_id,batch_id,trade_no,trade_time,payer_account,payee_account,amount,currency,self_account)
        select i,?,1,i::varchar,timestamp '2026-01-01',own,'P'||i,1,'CNY',own
        from (select i,case when i%10<4 then 'LARGE' else 'SMALL'||i%7 end own from range(1000) t(i))""", [case_id])
    assert "account_flow_ids" not in scoped_flows.of(case_id, ["LARGE"])
    assert "written" not in scoped_flows.of_written(case_id, ["LARGE"])
    assert "account_flow_ids" in scoped_flows.of(case_id, ["SMALL1"])
    for account in ("LARGE", "SMALL1"):
        assert _rows("select * from " + scoped_flows.of(case_id, [account])) == _rows(
            "select * from effective_flows where case_id=? and self_account=?", [case_id, account])


KNOWN = {"account_partials", "account_spellings", "assumed_currencies", "batches", "card_accounts", "case_reversals", "counterparty_copies", "flow_source_cards", "flow_sources", "flows",
         "import_members", "import_records", "import_source_operations", "import_sources", "ledger_identities", "lent_currencies",
         "ledger_identity_state", "ledger_leg_folds", "mirror_card_aliases", "mirror_card_ends", "resolution_entities", "resolution_state",
         "resolved_endpoints", "source_ledger_index"}


def _stored():
    return {row["n"] for row in db.q_raw("select table_name n from information_schema.tables where table_schema='main'")}


def test_every_table_the_views_read_is_one_the_scoped_reading_knows():
    """A new relation in the views, or in a view they read, may be a new way for a record to be read on an account.

    Extend ``scoped_flows._ACCOUNT_IDS`` when it is, let ``_fill`` write its rows, then name it here."""
    text = {row["view_name"]: row["sql"] for row in db.q_raw("select view_name,sql from duckdb_views() where not internal")}
    stored, reached, waiting = _stored(), set(), {"effective_visible_flows"}
    while waiting:
        name = waiting.pop()
        reached.add(name)
        waiting |= {word for word in re.findall(r"\w+", text.get(name, "")) if word in stored} - reached
    assert reached - text.keys() == KNOWN | ({"own_transfers"} if _moves_kept() else set())


def test_the_macros_name_every_stored_table_by_its_schema():
    """A name left bare would be read from whoever calls the macro (``qualified`` knows ``from`` and ``join`` alone)."""
    macros = {row["n"]: row["sql"] for row in db.q_raw("""select function_name n,macro_definition sql from duckdb_functions()
        where function_type='table_macro' and (function_name similar to '(case_|effective_|account_flow|visible_flow|visible_original_).*')""")}
    assert len(macros) == 11
    assert {"visible_original_with_cancellations", "visible_original_without_cancellations"} <= macros.keys()
    # Nor do they read a view that a canvas's snapshot stands its own case's rows in for (case_book).
    laid_out = r"\b(source_effective_flows|effective_flows|effective_visible_flows|effective_main_accounts)\b"
    for name, sql in macros.items():
        assert not re.search(laid_out, sql), name
        assert not {found for found in re.findall(r"(?<![\w.\"])\"?(\w+)\"?(?![\w(.\"])", sql) if found in _stored()}, name


def test_an_account_joined_of_two_numbers_reads_what_either_wrote(filled, share):
    """Two numbers proved one ledger are one account: asked for, it has the records that write only the other one, and
    those counted as a leg whose ends name it (2026-12-24: they were left out)."""
    case_id, _ = filled
    for member, ledger in ONE_LEDGER.items():
        rows = db.q_raw("select * from " + scoped_flows.of(case_id, [ledger]))
        sides = ("raw_payer_account", "raw_payee_account", "raw_self_account")
        assert any(member in [row[side] for side in sides] and ledger not in [row[side] for side in sides]
                   for row in rows) or member.startswith("acct:"), member
        assert not db.q_raw("select 1 from " + scoped_flows.of(case_id, [member])), "the ledger's key names it"


def test_membership_only_reader_equals_the_full_visible_view_in_both_modes(filled):
    case, ids = filled
    expected = {r["id"] for r in db.q_raw("select id from effective_visible_flows where case_id=?", [case])}
    # A different case deliberately uses many of the same names and numbers.
    [foreign] = db.q_raw("select min(id) id from flows where case_id<>?", [case])
    for value in (ids[0], *ids[10:13], ids[-1], -1, foreign["id"]):
        assert scoped_flows.visible_original(case, value) == (value in expected)
        for mode in ("with", "without"):
            found = db.q_raw(f"select id from visible_original_{mode}_cancellations(?,?)", [case, value])
            assert found == ([{"id": value}] if value in expected else [])
    assert not scoped_flows.visible_original(case, 2**63)
    with db.read_snapshot():
        assert scoped_flows.visible_original(case, ids[0]) == (ids[0] in expected)


@pytest.mark.usefixtures("former_amount_sign_reading")
@pytest.mark.parametrize("zero", [False, True])
def test_original_membership_follows_the_live_source_across_cancellation_and_withdrawal(client, make_case, zero):
    from test_source_ledger import add_source
    from test_table_cancellations import round_trip, source

    rows = round_trip()
    if zero:
        rows[0]["交易金额"] = "0.00"
    plain, package = source(rows, path="table.csv")
    cid = make_case("Synthetic reversal visibility")
    other = make_case("Synthetic other owner")
    _view, ordinary = add_source(client, cid, plain, "source.csv")
    before = db.q_raw("select id from flows where case_id=?", [cid])
    assert before

    def compare():
        candidates = {item["id"] for item in before + db.q_raw("select id from flows where case_id=?", [cid])}
        original = {item["id"] for item in db.q_raw("select id from effective_visible_flows where case_id=?", [cid])}
        assert original <= candidates
        assert {i for i in candidates if scoped_flows.visible_original(cid, i)} == original
        assert not any(scoped_flows.visible_original(other, i) for i in candidates)
        return original

    start = compare()
    _preview, proof = add_source(client, cid, package, "proof.zip")
    assert proof["result"]["table_summary"]["cancelled"] == 2
    compare()
    client.delete("/api/batches/" + str(proof["result"]["batch_id"]), params={"case_id": cid}).raise_for_status()
    assert compare() == start
    client.delete("/api/batches/" + str(ordinary["result"]["batch_id"]), params={"case_id": cid}).raise_for_status()
    assert compare() == set()
