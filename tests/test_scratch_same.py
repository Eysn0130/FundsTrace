import pytest, json
from app import db
from test_posting_prints import ledger, load, table, counted, asked, SECOND
def rows_(kind):
    base = ledger(8)
    r = list(base[2])
    if kind.startswith("nonum"):
        for b in base: b[8] = ""
        r[8] = ""
    if "text" in kind: r[11] = "另一句"
    if "opp" in kind: r[9] = ""
    if "name" in kind: r[10] = "合成别"
    if "oppdiff" in kind: r[9] = "6222000099999"
    if "card" in kind: r[0] = SECOND
    if "far" in kind: base.insert(6, r)
    elif "nearswap" in kind: base.insert(2, r)
    else: base.insert(3, r)
    return base
@pytest.mark.parametrize("kind", ["near","far","near-text","far-text","near-opp","far-opp","far-name","far-oppdiff","far-card","near-card","nonum-near","nonum-far","nonum-far-text","nonum-far-opp"])
def test_same(client, make_case, kind):
    case = make_case()
    result = load(client, case, ("a.csv", table(rows_(kind))))
    print("RES", kind, counted(client, case), result["rows_dup"], result["table_summary"]["unresolved"], "asked", asked(client, case))
