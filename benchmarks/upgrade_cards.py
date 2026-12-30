"""A generated package journal with sparse card evidence at page and sheet breaks.

No original file or permission to reread one. The unrelated payments and
their registration stay in force throughout an append or withdrawal.
"""
import json

from .runner import require

KIND = "synthetic-sparse-v1"
PROFILE = "funds-trace-table-v48"


def boundaries(count):
    return sorted({1, count} | {i for step in (4096, 100_000)
                                for base in range(step, count+1, step) for i in (base-1, base, base+1)
                                if 0 < i <= count})


def decorate(con, case, batch, count):
    """Only called while making a new, generated range."""
    from app import source_ledger, table_import
    source = f"SYN-range-{case}-{batch}"
    require(PROFILE in table_import.SOURCE_LEDGER_PROFILES, "Fixture profile is no longer supported")
    before = con.execute("""select s.parser_version,s.origin,m.batch_id,m.active
          from import_sources s join import_source_operations m using(case_id,source_id)
          where s.case_id=? and s.source_id=?""", [case, source]).fetchall()
    require(before == [("SYN", "package", batch, True)], "Expected new synthetic range")
    sizes = con.execute("""select count(*),count(*) filter(where details_json='{}')
          from import_records where case_id=? and source_id=?""", [case, source]).fetchone()
    require(sizes == (count, count), "Expected synthetic journal without cards")
    positions = boundaries(count)
    fields = [k for k in source_ledger.FLOW_FIELDS
              if k not in ("trade_time_utc", "trade_time_original", "trade_time_offset")]
    selected = ",".join("f."+field for field in fields)
    rows = con.execute(f"""select l.source_row,{selected}
        from flow_sources l join flows f on l.case_id=f.case_id and f.id=l.flow_id
        where l.case_id=? and l.source_id=? and f.batch_id=?
            and l.source_row in (select unnest(?::bigint[]))
        order by l.source_row""", [case, source, batch, positions]).fetchall()
    require([r[0] for r in rows] == positions, "Missing generated ledger rows")
    values = []
    for _, *row in rows:
        item = dict(zip(fields, row, strict=True))
        data = source_ledger.capture(item, amount=item["amount"], balance=item["balance"],
            currency=item["currency"], source_currency=item["currency"], stamp=item["trade_time"],
            direction="out", raw_direction="借", card="SYN-CARD-"+item["self_account"], issues=[],
            signed=False, mode="B", reported_status="success")
        parsed = json.loads(data)
        require(parsed["kind"] == "financial" and parsed["policy"] == source_ledger.POLICY, "Invalid sample")
        parsed["header_scope"] = 1
        data = json.dumps(parsed, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        require(source_ledger.validate(data) == parsed, "Invalid evidence")
        values.append(json.dumps({source_ledger.FIELD: data}, ensure_ascii=False, separators=(",", ":")))
    changed = con.execute("""update import_sources set parser_version=?
        where case_id=? and source_id=? and parser_version='SYN' returning source_id""",
        [PROFILE, case, source]).fetchall()
    require(changed == [(source,)], "Missing synthetic source")
    touched = con.execute("""update import_records r set details_json=v.evidence
        from (select unnest(?::bigint[]) as ordinal_,unnest(?::varchar[]) as evidence) v
        where case_id=? and source_id=? and r.record_no=v.ordinal_ returning record_no""",
        [positions, values, case, source]).fetchall()
    require(sorted(i for i, in touched) == positions, "Missing card occurrences")


def _evidence(number):
    """Independent integer-cent reconstruction at one sparse journal position."""
    from datetime import datetime, timedelta

    i = number - 1
    group, offset = divmod(i, 4)
    prefix = f"SYN-{group % 2048}-"
    payer = prefix + "ABCB"[offset]
    payee = prefix + "BCAD"[offset]
    prices = (100011, 99999, 99901, 802)
    usd = group % 7 == 6
    currency = "USD" if usd else "CNY"
    clock = datetime(2041, 1, 1, 0, 0, 1, 125000)
    seconds = group*4 if group % 24 < 13 and offset < 3 else i
    balance = 900_000_000_000
    # Account B sends twice per group. Include earlier groups with
    # this owner and currency and only the booked prefix of this one.
    for prior in range(group % 2048, group+1, 2048):
        if (prior % 7 == 6) == usd:
            for slot in range(4 if prior < group else offset+1):
                if "ABCB"[slot] == "ABCB"[offset]:
                    balance -= prices[slot]

    def cash(n):
        return f"{n//100}.{n%100:02}"

    row = {"trade_no": f"SYN-NO-{i}", "trade_time": (clock+timedelta(seconds=seconds)).isoformat(" "),
           "trade_time_utc": None, "trade_time_original": None, "trade_time_offset": None,
           "self_account": payer, "payer_account": payer, "payee_account": payee,
           "self_name": "SYN payer "+payer, "payer_name": "SYN payer "+payer,
           "payee_name": "SYN recipient "+payee, "payer_bank": "", "payee_bank": "",
           "amount": cash(prices[offset]), "balance": cash(balance), "currency": currency,
           "summary": "SYN sale", "channel": "SYN transfer"}
    return {"row": row, "direction": "out", "source_direction": "借", "source_currency": currency,
            "own_card": "SYN-CARD-"+payer, "signed_amount": cash(prices[offset]), "issues": [],
            "balance_before": None, "header_scope": 1, "kind": "financial", "reported_status": "success",
            "policy": "source-ledger-observations-v1"}


def verify(case, spec, log):
    from app import db, source_ledger
    count = spec["background"]
    source = f"SYN-range-{case}-{spec['batch']}"
    require(spec["tied"] and count and spec["indexed"] == KIND, "Expected tied range")
    known = db.q_raw("select parser_version,origin from import_sources where case_id=? and source_id=?", [case, source])
    require(known == [{"parser_version": PROFILE, "origin": "package"}], "Source profile changed")
    expected = []
    for number in boundaries(count):
        i = number-1
        own = f"SYN-{(i//4)%2048}-"+("A", "B", "C", "B")[i%4]
        expected.append((number, "payer", own, "SYN-CARD-"+own))
    observed = db.q_raw("""select l.source_row,c.role,c.own_account,c.own_card
        from flow_source_cards c join flow_sources l using(case_id,flow_id)
        where c.case_id=? and l.source_id=? order by l.source_row""", [case, source])
    require([tuple(row.values()) for row in observed] == expected, "Missing or extra indexed card")
    require(not db.q_raw("""select 1 from source_ledger_index i join flow_sources l using(case_id,flow_id)
        where i.case_id=? and l.source_id=? limit 1""", [case, source]), "Positive financial posting hidden")
    samples = db.q_raw("""select record_no,details_json from import_records
        where case_id=? and source_id=? and details_json<>'{}' order by record_no""", [case, source])
    require(len(samples) == len(expected), "Sparse evidence changed")
    for sample, (number, *_) in zip(samples, expected, strict=True):
        original = json.loads(sample["details_json"])
        require(set(original) == {source_ledger.FIELD} and sample["record_no"] == number
                and source_ledger.validate(original[source_ledger.FIELD]) == _evidence(number),
                "Unexpected source or card")
    log.write("supported_checks", rows=count, cards=len(expected))


def projection(case, batch, count, *, indexed):
    """Compare each effective observation to its separately verified original.

    Do this before the financial selection to carry one Boolean through it.
    The selected amount and currency must also match the observation. Merely
    comparing two values from the same view would accept a transposition.
    """
    ordinal = "row_number() over(order by id)" if indexed else "null"
    card = "null::varchar"
    params = [batch]
    if indexed:
        card = """case when ordinal_ in (select unnest(?::bigint[]))
                      then 'SYN-CARD-'||self_account end"""
        params.append(boundaries(count))
    source = f"""select f.case_id,f.id,f.amount,f.currency,f.balance,f.batch_id=? as background_,
           r.id is null or (f.amount,f.currency,f.balance,f.trade_time,f.trade_no) is distinct from
              (r.amount,r.currency,r.balance,r.trade_time,r.trade_no)
           or (f.payer_account,f.payee_account,f.self_account) is distinct from
              (r.payer_account,r.payee_account,r.self_account)
           or (f.raw_payer_account,f.raw_payee_account,f.raw_self_account) is distinct from
              (r.payer_account,r.payee_account,r.self_account)
           or f.trade_time_utc is not null or f.trade_time_original is not null or f.trade_time_offset is not null
           or f.payer_card is not null or f.payee_card is not null or f.self_card is not null
           or f.self_source_card is distinct from r.expected_ or f.own_transfer is not null
           or (f.payer_display_account,f.payee_display_account,f.self_display_account) is distinct from
              (coalesce(r.expected_,r.payer_account),r.payee_account,coalesce(r.expected_,r.self_account)) as moved_
           from effective_flows f left join (
              select id,amount,currency,balance,trade_time,trade_no,payer_account,payee_account,self_account,
                     {card} expected_ from (select *,{ordinal} ordinal_ from flows where case_id=? and batch_id=?)
           ) r on f.id=r.id where f.case_id=?"""
    return source, [*params, case, batch, case]
