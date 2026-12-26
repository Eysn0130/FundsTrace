"""The flow pages of a large case open within the shipped memory budget, with the rows and totals they always had."""
from dataclasses import replace
from itertools import product
import json
import random

import pytest

from app import analysis_snapshot, funds_projection as funds, scoped_flows, source_ledger, transaction_time

ROWS = 160_000


def large_case(database, make_case):
    """A typed case: every record has endpoints, source cards and a member row, a tenth of them share a fact."""
    cid = make_case("Synthetic large flow pages")
    database.x(f"""insert into flows(id,case_id,trade_time,payer_account,payee_account,self_account,payer_name,payee_name,
            amount,currency,balance,trade_no,summary)
        select n,?,timestamp '2024-01-01' + (n*7919%{ROWS}) * interval '37 second',
            case when n%2=0 then a else b end,case when n%2=0 then b else a end,a,'SYN 本方','SYN 对方',
            cast((n*104729%9000000+100)/100.0 as decimal(18,2)),'CNY',cast(n/7.0 as decimal(18,2)),
            'SYN'||(n*31+100000000),'Synthetic note '||n%97
        from (select n,printf('SYN62230000000000%06d',n%400) a,printf('SYN6217%08d',n*17%9000) b from range(1,{ROWS}+1) r(n))""", [cid])
    database.x("""insert into resolved_endpoints(case_id,flow_id,role,entity_id,state,reason,endpoint_account,endpoint_card,card_state)
        select case_id,id,role,'acct:'||account,'resolved','synthetic',account,'','missing' from (
            select case_id,id,unnest(['payer','payee','self']) role,unnest([payer_account,payee_account,self_account]) account
            from flows where case_id=?)""", [cid])
    database.x("""insert into resolution_entities(case_id,entity_id,kind,account_number,display_account,bank,details_json)
        select ?,entity_id,'account',substr(entity_id,6),substr(entity_id,6),'SYN',
            json_object('cards',['C'||substr(entity_id,6)],'account_number',substr(entity_id,6))
        from (select distinct entity_id from resolved_endpoints where case_id=?)""", [cid, cid])
    database.x("""insert into event_members(case_id,flow_id,event_id,status,reason)
        select case_id,id,case when id%20<2 then 'SYN-E'||id//20 end,case when id%20<2 then 'confirmed' else 'unknown' end,
            case when id%20<2 then 'synthetic same event' else 'no_reference' end from flows where case_id=? and id%3>0 or id%20<2""", [cid])
    database.x("""insert into resolved_events(case_id,event_id,payer_account,payee_account,currency,amount,trade_time,evidence_json)
        select e.case_id,e.event_id,f.payer_account,f.payee_account,f.currency,f.amount,f.trade_time,
            json_object('policy','synthetic','proof',repeat('x',600))
        from (select case_id,event_id,min(flow_id) id from event_members where case_id=? and status='confirmed' group by all) e
        join flows f on f.case_id=e.case_id and f.id=e.id""", [cid])
    database.x("""insert into flow_source_cards(case_id,flow_id,role,own_account,own_card)
        select case_id,id,'self',self_account,'C'||self_account from flows where case_id=?""", [cid])
    database.x("insert into mirror_pairs select case_id,id,id-1,id-1,'synthetic' from flows where case_id=? and id%100=51", [cid])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    database.x("checkpoint")  # What was just written is held in memory until then, a kept case is not.
    return cid


def open_page(client, cid, legacy, params):
    path = "/api/flows" if legacy else f"/api/v1/cases/{cid}/flows"
    response = client.get(path, params={"case_id": cid, **params} if legacy else params)
    assert response.status_code == 200, (legacy, params, response.text)
    return response.json()


def test_every_listing_of_a_large_case_opens_within_the_budget_of_its_size(client, database, make_case):
    """The pages took more than 6 GiB for 1.5 million records and could not be opened in the 2 GiB the product
    has. A tenth of the records gets a budget here in which all but one of the reads below failed."""
    cid = large_case(database, make_case)
    book = "SYN62230000000000000007"
    held = database.q_raw("select count(*) n from flows where case_id=? and ? in (payer_account,payee_account)", [cid, book])[0]["n"]
    events = database.q_raw("select count(*)-count(distinct event_id) n from event_members where case_id=? and status='confirmed'", [cid])[0]["n"]
    # An event is listed as its first record; the second of each pair is not.
    newest = database.q_raw("select id from flows where case_id=? and (id%20<>1 or id=1) order by trade_time desc,id desc limit 1", [cid])[0]["id"]
    dearest = database.q_raw("select max(amount) amount from flows where case_id=?", [cid])[0]["amount"]
    observations = {"granularity": "observations"}
    connection = database.con()
    before, threads = database._current_limit(connection), database.q_raw("select current_setting('threads') n")[0]["n"]
    try:
        connection.execute("set threads=4")
        database._set_memory_limit(connection, 288 * 1024**2)
        for legacy, count, items in ((False, "page_size", "items"), (True, "size", "rows")):
            first = open_page(client, cid, legacy, {})
            assert first["total"] == ROWS - events and int(first[items][0]["id"]) == newest
            for page in ((ROWS - events) // 100, 10**6):
                assert open_page(client, cid, legacy, {"page": page})["total"] == ROWS - events
            assert open_page(client, cid, legacy, observations)["total"] == ROWS
            assert open_page(client, cid, legacy, {"min_amount": "10000", "max_amount": "50000", count: 5, **observations})["total"] == \
                database.q_raw("select count(*) n from flows where case_id=? and amount between 10000 and 50000", [cid])[0]["n"]
        assert open_page(client, cid, False, {"sort": "amount_desc"})["items"][0]["amount"] == str(dearest)
        # A filter that names an account reads the projected accounts of every record.
        database._set_memory_limit(connection, 512 * 1024**2)
        for legacy, params in ((False, {"account": book}), (False, {"account": book, "sort": "amount_asc"}), (True, {"account": book}),
                               (True, {"account": book, "account_exact": "true"}), (True, {"counter": book}), (True, {"entity": book})):
            assert open_page(client, cid, legacy, {**params, **observations})["total"] == held
    finally:
        connection.execute(f"set threads={threads}")
        database._set_memory_limit(connection, before)


def shared_case(database, make_case, seed):
    """Few records and every way two of them share a fact or a reference, drawn at random."""
    draw = random.Random(seed)
    cid = make_case(f"Synthetic shared facts {seed}")
    ids = list(range(1, 61))
    for number in ids:
        zoned = draw.random() < .3
        stamp = None if draw.random() < .1 else f"2026-01-0{draw.randint(1, 3)} 10:00:0{draw.randint(0, 3)}"
        database.x("""insert into flows(id,case_id,trade_time,trade_time_utc,payer_account,payee_account,amount,currency,balance,summary)
            values (?,?,?,?,'SYN-A','SYN-B',?,?,?,?)""", [number, cid, stamp, stamp if zoned else None,
            draw.choice((None, "-3.10", "0.00", "10.01", "10.02", "7.00")), draw.choice(("CNY", "CNY", "USD", "", "cny")),
            draw.choice((None, "1.00")), f"SYN {number}"])
    database.x("insert into source_ledger_index(case_id,flow_id) select case_id,id from flows where case_id=? and amount<0", [cid])
    free = draw.sample(ids, len(ids))
    for name in range(8):  # Confirmed events, some without an amount or currency to count.
        members = [free.pop() for _ in range(draw.randint(1, 3))]
        database.x("insert into resolved_events(case_id,event_id,currency,amount,evidence_json) values (?,?,?,?,?)",
                   [cid, f"E{name}", draw.choice(("CNY", "CNY", "USD", "")), draw.choice(("10.01", "10.01", "0.00", None)),
                    '{"policy":"' + draw.choice((funds.SINGLE_POSTING_POLICY, "synthetic")) + '"}'])
        for number in members:
            database.x("insert into event_members(case_id,flow_id,event_id,status,reason) values (?,?,?,?,'synthetic')",
                       [cid, number, f"E{name}", draw.choice(("confirmed", "confirmed", "confirmed", "unknown"))])
    for _ in range(8):  # Two-ledger folds, some of whose records have same-side duplicates of their own.
        kept, folded = free.pop(), free.pop()
        rule = draw.choice(("synthetic", "pending"))
        database.x("insert into mirror_pairs values (?,?,?,?,?),(?,?,?,?,?)",
                   [cid, folded, kept, kept, rule, cid, kept, kept, folded, rule])
        if draw.random() < .5:
            database.x("insert into same_side_folds values (?,?,?),(?,?,?)", [cid, kept, kept, cid, free.pop(), kept])
    for number in free[:8]:
        database.x("insert into event_members(case_id,flow_id,status,reason,pending_group) values (?,?,'unknown',?,?)",
                   [cid, number, draw.choice(("time_basis_incomparable", "synthetic")), draw.choice((None, "SYN-G"))])
    for number, flow_id in enumerate(draw.choices(ids, k=30)):
        database.x("""insert into event_observation_cache(case_id,source_id,record_no,reference_key,flow_id,effective,
            source_typed,typed_accounts,evidence) values (?,'SYN',?,?,?,true,false,false,'')""", [cid, number, f"R{draw.randint(1, 9)}", flow_id])
    return cid, ids, draw


@pytest.mark.parametrize("seed", range(3))
def test_a_page_reads_what_the_complete_projection_reads(database, make_case, seed):
    from test_funds_page_payload import wide_listing

    cid, ids, draw = shared_case(database, make_case, seed)
    where = "case_id=? and id in (select unnest(?::bigint[]))"
    source, _, financial = source_ledger.visible_selection(cid, where, [])
    seen = set()
    for size, observations, order in product((60, 25), (False, True), (None, "amount desc nulls last,id desc")):
        selection = [cid, sorted(draw.sample(ids, size))]
        options = {"payload": ("select * from visible_flow_rows(?,?::bigint[])", [cid]), "observations": observations,
                   "financial": financial, "order": order}
        whole = wide_listing(source, selection, len(ids), 0, **options)
        assert whole.total == len(whole.rows)
        for offset in (0, 14, 999):
            assert funds.ledger_page(source, selection, 7, offset, **options) == replace(whole, rows=whole.rows[offset:offset + 7])
        seen |= {(row["fact_status"], row.get("mirror_role"), row.get("same_side_role"), row["fact_time_pending"],
                  row["fact_pair_pending"]) for row in whole.rows}
    assert len(seen) > 8, seen  # The draw did hold the ways records share a fact.


def test_a_record_that_shares_nothing_is_ranked_as_a_window_ranks_it(database, make_case):
    """Only records that share a fact pass the windows; joined repeats of a source and a scope still split it."""
    cid, ids, _ = shared_case(database, make_case, 99)
    source = "select *,id%3 part from flows where case_id=?"
    ranked = """select id,part,fact_event_id,_funds_rank,observation_count,_funds_mirror_count,_funds_same_side_count,observation_ids,
        coalesce(fact_event_id,'#'||coalesce(fact_rep_id,id)) fact,fact_status,fact_same_side_kept from _funds_ranked"""
    for scope in (None, "part"):
        rows = database.q_raw(funds.cte(source, include_ids=True, scope=scope, unique=True) + ranked, [cid])
        assert sorted(row["id"] for row in rows) == ids
        facts = {}
        for row in rows:
            facts.setdefault((row["fact"], row["part"] if scope else None), []).append(row)
        assert max(map(len, facts.values())) > 1
        for records in facts.values():
            members = [str(number) for number in sorted(row["id"] for row in records)]  # Named by an event only.
            sides = sum(row["fact_same_side_kept"] in (None, row["id"]) for row in records)
            same = sum(row["fact_same_side_kept"] is not None for row in records)
            assert sorted(row["_funds_rank"] for row in records) == list(range(1, len(records) + 1))
            for row in records:
                assert (row["observation_count"], row["observation_ids"], row["_funds_mirror_count"],
                        row["_funds_same_side_count"]) == (
                            len(records), members if row["fact_event_id"] else [str(row["id"])], sides, same)
        repeated = f"select s.* from ({source}) s cross join (values (1),(2)) copies(n)"
        again = database.q_raw(funds.cte(repeated, include_ids=True, scope=scope) + ranked, [cid])
        assert sorted(again, key=lambda row: row["id"]) == sorted(rows, key=lambda row: row["id"])


def named_case(database, make_case):
    """Every place an account number of a record can be named: its own texts, typed endpoints, cards, spellings, identities."""
    draw = random.Random(7)
    cid, foreign = make_case("Synthetic named accounts"), make_case("Synthetic foreign named accounts")
    numbers = [f"SYN-{letter}{digit}" for letter in "ABC" for digit in range(6)]
    for case in (cid, foreign):
        for entity in range(8):
            database.x("""insert into resolution_entities(case_id,entity_id,kind,account_number,display_account,bank,details_json)
                values (?,?,'account',?,?,'',?)""", [case, f"acct:{entity}", numbers[entity], numbers[entity],
                '{"cards":[' + ",".join(f'"SYN-CARD-{draw.randint(1, 12)}"' for _ in range(entity % 3)) + ']}'])
        for raw, account in (("SYN-A0", "SYN-B1"), ("SYN-B3", "SYN-C4")):
            database.x("insert into account_spellings values (?,?,?)", [case, raw, account])
        database.x("insert into mirror_card_aliases values (?,'SYN-CARD-3','SYN-C1','SYN')", [case])
        for account in ("SYN-A2", "SYN-C3", "acct:5"):
            database.x("insert into account_ids(case_id,account,id_no) values (?,?,?)", [case, account, f"SYN-ID-{account[-1]}"])
        for number in range(1, 161):
            flow_id = number + (1000 if case == foreign else 0)
            payer, payee = draw.sample([*numbers, "", "SYN-CARD-3"], 2)
            own, amount = draw.choice((payer, payee, payer, "SYN-OWN")), draw.choice(("10.01", "-4.00", "7.00", None))
            database.x("""insert into flows(id,case_id,trade_time,payer_account,payee_account,self_account,payer_name,payee_name,amount,currency)
                values (?,?,timestamp '2026-01-01'+?*interval '1 hour',?,?,?,?,?,?,'CNY')""",
                [flow_id, case, number, payer, payee, own, "SYN " + payer[-2:], "SYN " + payee[-2:], amount])
            for role, account in (("payer", payer), ("payee", payee), ("self", own)):
                if draw.random() < .4:
                    database.x("insert into resolved_endpoints values (?,?,?,?,'resolved','synthetic',?,?,?)", [case, flow_id, role,
                        f"acct:{draw.randint(0, 7)}", draw.choice(("", account)), draw.choice(("", "SYN-CARD-8")),
                        draw.choice(("missing", "confirmed", "conflict"))])
                for _ in range(draw.choice((0, 0, 1, 1, 2))):
                    database.x("insert into flow_source_cards values (?,?,?,?,?) on conflict do nothing",
                               [case, flow_id, role, draw.choice((account, account, "SYN-A1")), draw.choice((f"SYN-CARD-{draw.randint(1, 12)}", account))])
            if draw.random() < .1 and payer:
                database.x("insert into account_partials values (?,?,?,?,'synthetic')", [case, flow_id, payer, draw.choice(numbers)])
            if amount == "-4.00":
                database.x("insert into source_ledger_index values (?,?,?,'','')", [case, flow_id, draw.choice(("", "SYN-B2", "SYN-CARD-9"))])
                database.x("insert into resolved_endpoints values (?,?,'counter',?,'resolved','synthetic','','','missing')",
                           [case, flow_id, f"acct:{draw.randint(0, 7)}"])
    analysis_snapshot.invalidate(cid, refresh_source_index=False)
    return cid, foreign


@pytest.mark.parametrize("part", (None, 37))
def test_every_filter_finds_the_records_it_found_row_by_row(client, database, make_case, monkeypatch, part):
    """The entities and identities a filter names are read once; the frozen filter asks them of every record.
    A large case is asked part by part (scoped_flows.found), and finds the same."""
    from test_legacy_flow_page import frozen_response

    cid, _ = named_case(database, make_case)
    if part:
        monkeypatch.setattr(scoped_flows, "LARGEST_PART", part)
    sizes, answers = set(), set()
    for text in ("SYN-B1", "SYN-CARD-3", "syn-card-1", "SYN-CARD-9", "acct:5", "SYN-ID-3", "%", "SYN-NONE"):
        exact = {"account": text, "account_exact": "true"}, {"counter": text, "counter_exact": "true"}
        for params in ({"account": text}, {"counter": text}, {"entity": text}, *(exact if text == "acct:5" else ())):
            query = {"case_id": cid, "size": 200, **params}
            expected, actual = frozen_response(client, monkeypatch, query), client.get("/api/flows", params=query)
            assert expected.status_code == actual.status_code == 200, (params, actual.text)
            assert actual.json() == expected.json(), params
            sizes.add(actual.json()["total"])
        # Beside other conditions, page by page, and in a window that asks for zoned times.
        narrowed = {"case_id": cid, "size": 7, "account": text, "min_amount": "8", "tfrom": "2026-01-02 00:00:00", "tto": "2026-01-05 00:00:00"}
        zoned = {"case_id": cid, "size": 7, "counter": text, "tfrom": "2026-01-02T00:00:00Z", "tto": "2026-01-05T00:00:00Z"}
        for query in (narrowed, {**narrowed, "page": 2}, {**narrowed, "page": 99, "granularity": "observations"}, zoned):
            expected, actual = frozen_response(client, monkeypatch, query), client.get("/api/flows", params=query)
            assert (actual.status_code, actual.json()) == (expected.status_code, expected.json()), query
            answers.add(actual.status_code)
        listed = client.get(f"/api/v1/cases/{cid}/flows", params={"account": text, "page_size": 200}).json()
        legacy = client.get("/api/flows", params={"case_id": cid, "account": text, "size": 200}).json()
        assert [int(row["id"]) for row in listed["items"]] == [row["id"] for row in legacy["rows"]]
        assert (listed["total"], listed["funds"]) == (legacy["total"], legacy["funds"])
    assert len(sizes) > 12 and answers == {200, 422}, (sizes, answers)


def test_suggested_accounts_are_those_the_records_name(database, make_case, monkeypatch):
    """What the candidates' one reading of the records finds, against each record's own ends, cards and names."""
    from app.services import account_suggestions

    monkeypatch.setattr("app.evidence_resolution.decorate_accounts", lambda case_id, rows: rows)
    cid, _ = named_case(database, make_case)
    database.x("insert into account_ids(case_id,account,id_no) values (?,'SYN-NOWHERE','SYN-ID-N')", [cid])
    ends = [(row[side + "_account"], row[side + "_name"] or "") for row in database.q_raw(
        "select * from effective_visible_flows where case_id=?", [cid]) for side in ("payer", "payee")]
    named = {account for account, _ in ends if account and account.strip()}
    fields = {(account, 0, account) for account in named} | {(account, 2, name) for account, name in ends if account in named and name.strip()}
    names = {account: max(name for other, name in ends if other == account) for account in named}
    identity = {row["account"]: row["id_no"] for row in database.q_raw("select * from effective_account_ids where case_id=?", [cid])}
    fields |= {(account, 1, number) for account, number in identity.items() if account in named and number}
    for row in database.q_raw("select * from resolution_entities where case_id=?", [cid]):
        if row["entity_id"] in named:
            fields |= {(row["entity_id"], 0, text) for text in (row["account_number"], *json.loads(row["details_json"])["cards"])}
    fields |= {(row["account"], 0, row["own_card"]) for row in database.q_raw("""select distinct c.account,c.own_card
        from flow_source_card_aliases c join effective_visible_flows f on f.case_id=c.case_id and f.id=c.flow_id where c.case_id=?""", [cid])
        if row["account"] in named}
    kinds = set()
    for text in ("SYN", "syn-card-1", "SYN-A", "SYN-A1", "acct:", "SYN-ID", "SYN B", "SYN-NOWHERE", "1"):
        best = {}
        for account, order, value in fields:
            if text.lower() in (stated := value.strip().lower()):
                near = 0 if stated == text.lower() else 1 if stated.startswith(text.lower()) else 2
                best[account] = min(best.get(account, (9,)), (near, order, value))
        expected = [(account, names[account], identity.get(account), ("account", "id", "name")[order], value)
                    for account, (near, order, value) in sorted(best.items(), key=lambda item: (item[1][:2], item[0]))]
        with database.read_lock():
            found = database.q_raw(account_suggestions._CANDIDATES.format(source_sql="select account from flow_accounts"),
                                   [cid] * 9 + [text.lower()] * 3 + [1000, 0])
        assert [(row["account"], row["name"], row["id_no"], row["matched_field"], row["matched_text"]) for row in found] == expected, text
        kinds |= {row["matched_field"] for row in found}
        suggested = [item["account"] for offset in range(0, 90, 30)
                     for item in account_suggestions.suggest_accounts(cid, text, "flows", 30, offset)["items"]]
        assert suggested == [row[0] for row in expected]
    assert kinds == {"account", "id", "name"}


def test_a_counted_selection_is_the_same_by_its_ids_and_by_its_filter(client, database, make_case, monkeypatch):
    cid, _ = named_case(database, make_case)
    for text in ("SYN-CARD-9", "SYN-B2", "acct:5", "SYN"):
        for path, params in ((f"/api/v1/cases/{cid}/flows", {"account": text}), ("/api/flows", {"case_id": cid, "counter": text})):
            few = client.get(path, params=params).json()
            with monkeypatch.context() as large:
                large.setattr(funds, "_COUNTED_BY_IDS", -1)
                assert client.get(path, params=params).json() == few
            # The list also holds what only the source ledger states; the totals do not.
            assert few["total"] >= few["funds"]["observation_count"] > 0


def test_the_rows_of_a_page_are_the_rows_of_the_visible_view(database, make_case):
    cid, foreign = named_case(database, make_case)
    view = {row["id"]: row for row in database.q_raw("select * from effective_visible_flows where case_id=?", [cid])}
    chosen = sorted(view)[::3]
    rows = database.q_raw("select * from visible_flow_rows(?,?::bigint[])", [cid, [*chosen, 1001, 10**12]])
    assert sorted(row["id"] for row in rows) == chosen
    assert all(row == view[row["id"]] and list(row) == list(view[row["id"]]) for row in rows)
    # A selection that reads no projected column is read without the projection: every other column is the record's own.
    own = {row["id"]: row for row in database.q_raw("select * from source_visible_flows where case_id=?", [cid])}
    assert own.keys() == view.keys()
    projected = {name for number, row in view.items() for name in row if name not in own[number] or row[name] != own[number][name]}
    assert {"payer_account", "payee_display_account", "source_own_card", "source_counter_id"} <= projected
    assert all(source_ledger._PROJECTED.search(name) for name in projected), projected


def test_a_records_card_is_the_only_one_its_role_states(database, make_case):
    """The card projection equals its definition over flow_source_card_aliases, which ranks every card of a case."""
    named_case(database, make_case)
    defined = """select c.case_id,c.flow_id,min(c.own_card) filter(where c.role='payer') payer_card,
            min(c.own_card) filter(where c.role='payee') payee_card,
            case when count(distinct c.own_card) filter(where c.own_account=f.self_account)=1
                then min(c.own_card) filter(where c.own_account=f.self_account) end self_card
        from flows f join flow_source_card_aliases c on f.case_id=c.case_id and f.id=c.flow_id
        where c.display_eligible group by c.case_id,c.flow_id order by all"""
    expected = database.q_raw(defined)
    assert database.q_raw("select * from flow_source_card_projection order by all") == expected
    owns = {tuple(row[name] is not None for name in ("payer_card", "payee_card", "self_card")) for row in expected}
    assert len(owns) > 5, owns
    bindings = """select distinct c.case_id,coalesce(k.account,c.own_card) card,coalesce(a.account,c.own_account) account
        from flows f join flow_source_cards c on f.case_id=c.case_id and f.id=c.flow_id
        left join account_spellings k on k.case_id=c.case_id and k.raw=c.own_card
        left join account_spellings a on a.case_id=c.case_id and a.raw=c.own_account
        where coalesce(k.account,c.own_card)<>coalesce(a.account,c.own_account) and c.own_account=f.self_account
          and c.case_id not in (select case_id from resolution_state)
        union all select case_id,card,account from card_accounts order by all"""  # a case with typed sources judges each number once
    assert database.q_raw("select * from card_account_bindings order by all") == database.q_raw(bindings) != []


def test_a_page_of_one_weighs_a_pending_reference_shared_with_a_record_off_the_page(database, make_case):
    from test_funds_projection import flow

    cid = make_case("Synthetic shared pending reference")
    for number in (1, 2, 3):
        flow(database, cid, number, "10.00")
        database.x("insert into event_members(case_id,flow_id,status,reason) values (?,?,'unknown','time_basis_incomparable')", [cid, number])
        database.x("""insert into event_observation_cache(case_id,source_id,record_no,reference_key,flow_id,effective,source_typed,typed_accounts,evidence)
            values (?,'SYN',?,?,?,true,false,false,'')""", [cid, number, "SYN-SHARED" if number < 3 else "SYN-ALONE1", number])
    pages = [funds.ledger_page("select * from flows where case_id=?", [cid], 1, offset) for offset in range(3)]
    assert {page.rows[0]["id"]: page.rows[0]["fact_time_pending"] for page in pages} == {1: True, 2: True, 3: False}


def test_an_event_is_listed_as_the_member_whose_original_row_comes_first(database, make_case):
    from test_funds_projection import event, flow

    cid = make_case("Synthetic original order")
    for number in (1, 2, 3):
        flow(database, cid, number, "10.00")
        database.x("insert into flow_sources values (?,'SYN',?,?,'imported')", [cid, 10 - number, number])
        database.x("insert into import_records values (?,'SYN',?,'SYN.csv',?,?,'imported','','{}')", [cid, 10 - number, 10 - number, f"SYN-{number}"])
    database.x("insert into import_members values (?,'SYN','SYN.csv','transaction',?,1,'utf-8',3)", [cid, "0" * 64])
    database.x("insert into import_source_operations values (?,'SYN',null,true)", [cid])
    event(database, cid, "SYN-EVENT", [1, 2, 3], "10.00")
    page = funds.ledger_page("select * from flows where case_id=?", [cid], 5, 0)
    assert [(row["id"], row["observation_ids"]) for row in page.rows] == [(3, ["1", "2", "3"])]
