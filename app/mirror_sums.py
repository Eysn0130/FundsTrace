"""Whether the other half of a transfer may stand inside a sum of its book instead of the row that fits.

A book whose balances run on lacks no money, but it need not list every transfer by itself: wages go out in one row, a
merchant's receipts come in as one settlement. Another book then names this one for 300, and a row of 300 here that names
nobody it knows may be a transfer to a third party, the true one lying in the sum. Two signs say so (``signs``):

- ``not_singly``: on any date, a row of another book names this book by its account, this book's balances run on there, and it
  has no row for it. It does not list its transfers one by one, so no row of it is proved by being the only one.
- ``sum``: from the day before to the day after, a larger row of the same way stands in this book that is joined with none
  and goes to no other book here: it writes no number of its other end, or one the case has no book for, explained or not (a
  bank writes an inner account of its own on such a row, or the company that pays the wages out). A larger row under the very number the record writes is no sum of others; one that
  names the very book the other half stands in may hold it, that book showing the parts. Nor is a row to one private person's card (``private_cards``, v74).

It proves nothing and joins nothing: a row with a sign is no evidence.
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import timedelta

from . import account_keys, balance_chain, db, evidence_resolution, mirror_cards, mirror_pairs

# A row this far from the one that names the book may be the one it speaks of, and one with the fee on it as well.
_REACH = mirror_pairs.WHOLE_REACH + timedelta(days=1)
_FIXED_FEE, _MOST_FEE = 16, 200


# What a cell of a holder's name writes that is no private person's.
_NOT_PRIVATE = re.compile("公司|银行|支付|商户|中心|集团|工资|代发|代付|代收|奖金|利息|费|税|款|户|资金|结算|财务|内部|收入|支出|店|厂|部|社|会|所|院|校|局|队|站|平台")


def private_cards(links):
    """The bank cards of private persons: 16 to 19 digits with a sound check digit, which the account table gives to one account under one
    holder's name of two to four Chinese characters, or with the dot of a longer one, that is no word for a business, an account of the bank or
    a kind of payment. The name alone tells nothing: an account of the bank may be called like a person, and it has no card."""
    found = []
    for card, accounts in links.declared.items():
        names = mirror_cards._holders({name for account in accounts for name in links.names[account]})
        if (len(accounts) == 1 and len(names) == 1 and account_keys.identifier_shape(card) == "card" and evidence_resolution._person(name := next(iter(names)))
                and re.fullmatch("[\u4e00-\u9fff]{2,4}|[\u4e00-\u9fff]{1,10}(?:[·•][\u4e00-\u9fff]{1,10})+", name) and not _NOT_PRIVATE.search(name)):
            found.append(card)
    return sorted(found)


def signs(case_id, ids, classes, decided, private=()):
    """{record: "not_singly" or "sum"} of the records ``ids`` ({record: the book its other half may stand in}) whose own book
    shows a sign. ``decided``: the records already joined with a counterpart; ``private``: the cards of private persons (``private_cards``)."""
    asked = sorted(ids)
    if not asked:
        return {}
    first, days = classes.one_book, _REACH.days
    piece = f"cast(floor(epoch({{}})/{int(_REACH.total_seconds())}) as bigint)"
    found = db.q_raw(f"""with {mirror_cards._MOVES},
            head as (select unnest(?::varchar[]) number,unnest(?::varchar[]) book),
            copies as (select unnest(?::bigint[]) copy,unnest(?::bigint[]) kept),
            asked as (select unnest(?::bigint[]) id,unnest(?::varchar[]) toward),
            placed as materialized (select m.id,m.own,coalesce(h.book,m.own) book,coalesce(g.book,m.other,'') far,m.number,m.paying,
                    m.amount,m.currency,m.clock from moves m left join head h on h.number=m.own left join head g on g.number=m.other
                where not m.inside and m.id not in (select copy from copies where copy<>kept)),
            mine as materialized (select p.*,a.toward from placed p join asked a using (id)),
            books as (select distinct book from mine),
            said as materialized (select id,far book,not paying paying,amount,currency,clock from placed
                where far<>book and far in (select book from books)),
            kept as materialized (select * from placed where book in (select book from books))
        select 'said' kind,id,book,paying,amount,currency,clock,null own from said
        union all select 'row',k.id,k.book,k.paying,k.amount,k.currency,k.clock,null from kept k
            semi join said s on s.book=k.book and s.paying=k.paying and s.amount=k.amount and s.currency=k.currency
        union all select distinct 'fee',s.id,s.book,s.paying,s.amount,s.currency,s.clock,null
            from (select *,unnest([-1,0,1])+{piece.format("clock")} piece from said) s join (select *,{piece.format("clock")} piece from kept) k
                on k.book=s.book and k.paying=s.paying and k.currency=s.currency and k.piece=s.piece
                and k.clock between s.clock-interval {days} day and s.clock+interval {days} day
                and case when s.paying then k.amount-s.amount else s.amount-k.amount end between 0.01 and least({_MOST_FEE},s.amount/100+{_FIXED_FEE})
        union all select distinct 'sum',m.id,m.book,m.paying,m.amount,m.currency,m.clock,null
            from (select *,unnest([-1,0,1])+date_diff('day',date '1970-01-01',cast(clock as date)) piece from mine) m
                join (select *,date_diff('day',date '1970-01-01',cast(clock as date)) piece from kept
                    where id not in (select unnest(?::bigint[]))) k
                on k.book=m.book and k.paying=m.paying and k.currency=m.currency and k.piece=m.piece and k.amount>m.amount
                    and (k.far=m.toward or k.far not in (select book from placed) and (not regexp_matches(coalesce(k.number,''),'[0-9]')
                        or k.number is distinct from m.number and k.number not in (select unnest(?::varchar[]))))
        union all select distinct 'own',m.id,m.book,m.paying,m.amount,m.currency,m.clock,k.own from mine m join
            (select distinct book,currency,own from kept) k on k.book=m.book and k.currency=m.currency
        order by all""",
                     [*mirror_cards._moves_of(case_id), list(first), list(first.values()), list(classes.kept), list(classes.kept.values()),
                      asked, [ids[one] for one in asked], sorted(decided), list(private)])
    kinds = defaultdict(list)
    for row in found:
        kinds[row["kind"]].append(row)
    missing = _missing(kinds["said"], kinds["row"], {row["id"] for row in kinds["fee"]})
    owns = defaultdict(set)
    for row in kinds["own"]:
        owns[row["book"], row["currency"]].add(row["own"])
    broken = _runs_on(case_id, missing, owns, classes)
    return {row["id"]: "not_singly" if row["book"] in broken else "sum" for row in [*kinds["own"], *kinds["sum"]]
            if row["book"] in broken or row["kind"] == "sum"}


# The houses that pay for others: whatever else the cell writes, it is theirs.
_HOUSE = re.compile("财付通|微信支付|微信转账|支付宝|网联|银联|云闪付|快钱|拉卡拉|通联支付|(?:支付|清算)[^,，。]{0,8}公司|待清算|清算资金")


_BANK = re.compile("(?:银行|信用社|信用合作联社|农村合作联社)(?:股份)?(?:有限)?(?:责任)?(?:公司)?(?:.{0,20}(?:分行|支行|营业部|营业室|中心|分理处))?")


# What a payment house writes beside its name. Anything else there, a person above all, is not the house's.
_HOUSE_WORDS = re.compile("中国|网络|技术|科技|信息|服务|客户|备付金|商户|商务|平台|支付|转账|红包|提现|充值|快捷|消费|交易|款项|资金|账户|[-_/()·]|[0-9]")


def service(name):
    """Whether a name cell writes a bank, a payment or card service or a kind of transfer, and no person or business of its own."""
    name = re.sub(r"\s", "", unicodedata.normalize("NFKC", name))
    house = _HOUSE.search(name) and (name.endswith("公司") or not _HOUSE_WORDS.sub("", _HOUSE.sub("", name)))
    return bool(house or (found := _BANK.search(name)) and found.end() == len(name) or evidence_resolution._DEALING.fullmatch(name))


def beside_a_service(case_id, ids, classes):
    """The records among ``ids``, which write a bank or a service, beside which a larger row of the same way stands in the same book that
    writes one too, whether it is joined with a counterpart or not: a sum may hold the other half. On the same day, and for money
    that came in up to the next bank day, when a day's sum may be settled; of Saturday and Sunday none is one."""
    if not ids:
        return set()
    first = classes.one_book
    rows = db.q_raw("""with head as (select unnest(?::varchar[]) number,unnest(?::varchar[]) book),
            f as (select f.id,coalesce(h.book,f.self_account) book,f.self_account=f.payer_account paying,f.amount,f.currency,
                    cast(coalesce(f.trade_time_utc,f.trade_time) as date) as day,trim(case when f.self_account=f.payer_account then f.payee_name else f.payer_name end) as name
                from ledger_key_flows f left join head h on h.number=f.self_account where f.case_id=? and coalesce(f.self_account,'')<>''),
            mine as (select *,case when paying then 0 else case dayofweek(day) when 5 then 3 when 6 then 2 else 1 end end as later
                from f where id in (select unnest(?::bigint[])))
        select distinct m.id,k.name from mine m join f k on k.book=m.book and k.paying=m.paying and k.currency=m.currency and k.amount>m.amount
            and k.day between m.day and m.day+cast(m.later as integer) where coalesce(k.name,'')<>''""", [list(first), list(first.values()), case_id, sorted(ids)])
    return {row["id"] for row in rows if service(row["name"])}


def _missing(said, rows, with_fee):
    """The rows of other books that name one of these books where it has no row left for them, each of its rows answering one."""
    at, by_key = defaultdict(list), defaultdict(list)
    key = lambda row: (row["book"], row["paying"], row["amount"], row["currency"])
    for row in rows:
        at[key(row)].append(row["clock"])
    for row in said:
        by_key[key(row)].append(row)
    missing = []
    for name, theirs in by_key.items():
        free, place = sorted(at[name]), 0
        for row in sorted(theirs, key=lambda row: (row["clock"], row["id"])):
            while place < len(free) and free[place] < row["clock"] - _REACH:
                place += 1
            if place < len(free) and free[place] <= row["clock"] + _REACH:
                place += 1
            elif row["id"] not in with_fee:
                missing.append(row)
    return missing


def _runs_on(case_id, missing, owns, classes):
    """The books whose balances run on where one of the rows ``missing`` should stand."""
    spans, books = [], []
    for row in missing:
        low, high = ((mirror_pairs.WHOLE_REACH, mirror_pairs.TOLERANCE) if row["paying"] else (mirror_pairs.TOLERANCE, mirror_pairs.WHOLE_REACH))
        for own in sorted(owns[row["book"], row["currency"]]):
            spans.append((own, row["currency"], mirror_pairs._clamped(row["clock"], -low), mirror_pairs._clamped(row["clock"], high)))
            books.append(row["book"])
    if not spans:
        return set()
    # That they name a movement the book lacks is what is asked, no reason to call its balances open.
    closed = balance_chain.closed_by_time(case_id, spans, account_claims=classes.ledger_claims[1], wide=True, owed=classes.owed,
                                          excused=frozenset(row["id"] for row in missing))
    return {book for book, whole in zip(books, closed) if whole}
