from app import db, same_side_pairs as S
from test_posting_prints import ledger, load, table, counted, asked, SECOND
def test_dbg(client, make_case):
    case = make_case()
    base = ledger(8, 交易流水号="")
    base.insert(6, list(base[2]))
    load(client, case, ("a.csv", table(base)))
    b=set(); c=S._candidates(case, {}, b); print("RES", c, b)
    rows=S._rows(case,[i for g in c for i in g]); print("RES", rows)

    g,_=S._groups(case); print("RES", g)
    print("RES", client.get("/api/graph", params={"case_id": case}).json().get("same_side_pending"))
