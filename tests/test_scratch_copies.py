"""scratch"""
import io, zipfile
import pytest
from app import db
from test_automatic_table_import import preview
from test_folder_evidence import complete
from test_table_structure_reading import workbook_bytes

HEAD = "本方账号,本方户名,交易时间,收付标志,交易金额,{bal},币种,{no},对方账号,对方户名,{memo}"
def rows(n=6, serial=True, balance=True, own="6000100020003", counter=True, memo="货款", spread=0):
    out, bal = [], 1000
    for i in range(n):
        bal += 10 + i
        out.append([own, "合成甲", f"2025-01-03 {10+i//60}:{i%60:02d}:07", "收", f"{10+i}.00", f"{bal}.00" if balance else '', "CNY", 'SYN%05d' % i if serial else '',
                    f"62220000777{i}" if counter else "", f"合成乙{i}" if counter else "", memo])
    return out
def head(bal="交易后余额", no="交易流水号", memo="摘要"): return HEAD.format(bal=bal, no=no, memo=memo).split(",")
def csv(h, body): return ("\n".join(",".join(r) for r in [h, *body]) + "\n").encode()
def pack(kind, files):
    if kind == "zip":
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for i, (h, b) in enumerate(files): z.writestr(f"m{i}.csv", csv(h, b))
        return [("all.zip", out.getvalue())]
    if kind == "xlsx": return [(f"f{i}.xlsx", workbook_bytes([("S", [h, *b])])) for i, (h, b) in enumerate(files)]
    if kind == "mixed": return [(f"f{i}.xlsx", workbook_bytes([("S", [h, *b])])) if i else ("f0.csv", csv(h, b)) for i, (h, b) in enumerate(files)]
    return [(f"f{i}.csv", csv(h, b)) for i, (h, b) in enumerate(files)]

def run(client, make_case, kind, files, mapping=None):
    case = make_case()
    for k, (name, data) in enumerate(pack(kind, files)):
        view = preview(client, case, data, name)
        if mapping and k == len(files) - 1:
            response = client.post(f"/api/v1/cases/{case}/imports/{view['import_id']}/preview", json={"mode": view["mode"], "mapping": {**view["mapping"], **mapping}})
            assert response.status_code == 200, response.text
            view = response.json()
        job = complete(client, case, view, ready=bool(view.get("ready_evidence") or view.get("layout_review")))
        assert job["stage"] == "done", job
        print(view["table_summary"]["profile"], {k: v for k, v in view["mapping"].items() if k in ("balance", "trade_no", "summary")}, {k: job["result"].get(k) for k in ("ok", "rows_dup")}, job["result"]["table_summary"]["reason_counts"])
    print(db.q_raw("select count(*) n,sum(amount) s from effective_flows where case_id=?", [case]))
    for r in db.q_raw("select source_id,source_row,disposition,json_extract_string(details_json,'$.reason') t from import_records where case_id=? order by 1 desc,2 limit 3", [case]): print({k: v for k, v in r.items() if k != "source_id"})
    print("pending", db.q_raw("select count(*) n from same_side_groups where case_id=?", [case]))
    return case

@pytest.mark.parametrize("kind", ["csv", "mixed", "zip"])
@pytest.mark.parametrize("what", ["balance_later", "balance_heading", "number_blank", "memo", "number_heading", "number_later_nobal"])
def test_b(client, make_case, kind, what):
    a, b, m = rows(), rows(), None
    h1 = h2 = head()
    if what == "balance_later":
        a, b = rows(serial=False), rows(serial=False); h1 = h2 = head(bal="账面剩"); m = {"balance": "账面剩"}
    if what == "balance_heading":
        a, b = rows(serial=False), rows(serial=False); h1 = head(bal="账面剩")
    if what == "number_blank": b = rows(serial=False)
    if what == "memo": b = rows(memo="往来")
    if what == "number_heading": h1 = head(no="核心记账号")
    if what == "number_later_nobal":
        a, b = rows(balance=False), rows(balance=False); h1 = h2 = head(no="核心记账号"); m = {"trade_no": "核心记账号"}
    run(client, make_case, kind, [(h1, a), (h2, b)], m)
    assert 0

@pytest.mark.parametrize("kw", [{}, {"serial": False}, {"serial": False, "counter": False}, {"serial": False, "counter": False, "balance": False}], ids=["full", "nonum", "nocounter", "none"])
@pytest.mark.parametrize("n", [6, 30])
def test_c(client, make_case, kw, n):
    body = rows(n, **kw)
    body[3] = list(body[2])
    run(client, make_case, "csv", [(head(), body * 5)])
    assert 0
