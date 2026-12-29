"""A bank's account list ties a card to its account wherever it lies in a package (invented data)."""
import csv, io, zipfile, pytest
from app import table_archive as t
from test_folder_evidence import archive, complete
from test_registered_card_node import _funds
AUX = {(role, len(names)): names for names, role in t._SOURCE_AUXILIARY.items()}
A, B, CA, CB, X = "110200300400500601", "110200300400500602", "6222000000000101", "6222000000000102", "990200300400500609"
H31 = ["交易卡号","交易账号","交易方户名","交易方证件号码","交易时间","交易金额","交易余额","收付标志","交易对手账卡号","现金标志","对手户名","对手身份证号","对手开户银行","摘要说明","交易币种","交易网点名称","交易发生地","交易是否成功","传票号","IP地址","MAC地址","对手交易余额","交易流水号","日志号","凭证种类","凭证号","交易柜员号","备注","商户名称","交易类型","查询反馈结果原因"]
H32 = ["交易卡号","交易账号","交易户名","交易证件号码",*H31[4:28],"商户名称","商户代码",*H31[29:]]
START = "账户开户名称 开户人证件号码 交易卡号 交易账号 账号开户时间 账户余额 可用余额 币种 开户网点代码 开户网点 账户状态".split()
def acc_head(n):
    if n == 43: return list(t.AUXILIARY_SCHEMAS["account"])
    names = set(AUX["account", n])
    head = START + ["钞汇标志名称", "开户人证件类型"]
    return head + sorted(names - set(head))
def head(role, n):
    if role == "account": return acc_head(n)
    if role in t.AUXILIARY_SCHEMAS and len(t.AUXILIARY_SCHEMAS[role]) == n: return list(t.AUXILIARY_SCHEMAS[role])
    return sorted(AUX[role, n])
def table(header, rows):
    s = io.StringIO(newline=""); w = csv.writer(s); w.writerow(header)
    for r in rows: w.writerow([r.get(c, "") for c in header])
    return s.getvalue().encode("utf-8-sig")
def tx(own, card, other, side, amount, bal, time, n, name="甲"):
    return {"交易卡号": card, "交易账号": own, "交易户名": name, "交易方户名": name, "交易时间": time, "交易金额": amount, "交易余额": bal,
      "收付标志": side, "交易对手账卡号": other, "对手户名": "甲" if other != X else "丙", "交易币种": "CNY", "交易是否成功": "01", "交易流水号": n, "摘要说明": "转账"}
ROWS = {A: [tx(A,"",X,"进","100.00","100.00","20260102090000","S1"), tx(A,"",CB,"出","10.25","89.75","20260102100000","S2"), tx(A,"",X,"出","1.00","88.75","20260102120000","S3")],
        B: [tx(B,"",X,"进","5.00","5.00","20260102080000","S4"), tx(B,"",CA,"进","10.25","15.25","20260102100000","S5"), tx(B,"",X,"出","1.00","14.25","20260102130000","S6")]}
def acc(number, card, bank="合成银行", name="甲", **k):
    return {"账户开户名称": name, "开户人证件号码": "SYN-ID", "交易卡号": card, "交易账号": number, "币种": "CNY", "账户状态": "正常", "账号开户银行": bank, **k}
LIST = [acc(A, CA), acc(B, CB)]
def nested(lists=LIST, tasks=2):
    task = head("manifest", 11)
    inner = [("inner1.zip", archive([("交易明细信息.csv", table(H32, ROWS[A])), ("账户信息.csv", table(acc_head(43), lists[:1])), ("人员信息.csv", table(head("client",22), [{"客户名称":"甲"}])),
              ("关联子账户信息.csv", table(head("subaccount",9), []))])),
             ("inner2.zip", archive([("交易明细信息.csv", table(H32, ROWS[B])), ("账户信息.csv", table(acc_head(43), lists[1:])), ("强制措施信息.csv", table(head("freeze",8), []))]))]
    return archive([(f"任务{i}.csv", table(task, [{"任务流水号":"T1","银行名称":"合成银行","请求单号":"R1"}])) for i in range(tasks)] + inner)
def folder(lists=LIST):
    m14 = [k for k,v in t._SOURCE_AUXILIARY.items() if v=="manifest" and len(k)==14][0]
    broken = (",".join(sorted(m14)) + "\n" + "T1,合成银行\nT2\n").encode("utf-8-sig")
    return archive([("任务信息.csv", broken), ("合成银行/交易明细信息.csv", table(H31, ROWS[A] + ROWS[B])), ("合成银行/账户信息.csv", table(acc_head(45), lists)),
      ("合成银行/人员信息.csv", table(head("client",21), [{"客户名称":"甲"}])), ("合成银行/关联子账户信息.csv", table(head("subaccount",13), [])), ("合成银行/强制措施信息.csv", table(head("freeze",12), []))])
def plain(lists=LIST, n=43):
    return archive([("明细.csv", table(H32, ROWS[A] + ROWS[B])), ("账户.csv", table(acc_head(n), lists))])
FORMS = {"nested": nested, "folder": folder, "plain": plain, "plain45": lambda l=LIST: plain(l, 45)}
def up(client, cid, content, name="p.zip"):
    r = client.post(f"/api/v1/cases/{cid}/imports/preview", files={"file": (name, content)})
    assert r.status_code == 200, r.text
    job = complete(client, cid, r.json()); assert job["stage"] == "done", job
    return r.json(), job


def outcome(client, database, make_case, content):
    cid = make_case()
    up(client, cid, content)
    assert database.q_raw("select count(*) n from flows where case_id=?", [cid]) == [{"n": 6}]
    return _funds(client, cid)[1][0]["amount"]


@pytest.mark.parametrize("form", FORMS)
def test_a_transfer_between_two_listed_accounts_counts_once(client, database, make_case, form):
    assert outcome(client, database, make_case, FORMS[form]()) == "117.25"


C2, C3 = "110200300400500777", "110200300400507771"
SILENT = {"no list": [], "no card": [acc(A, ""), acc(B, "")], "no account": [acc("", CA), acc("", CB)],
          "no bank": [acc(A, CA, bank=""), acc(B, CB, bank="")],
          "masked card": [acc(A, "6222********0101"), acc(B, "6222********0102")],
          "masked account": [acc("1102****0601", CA), acc("1102****0602", CB)],
          "several accounts": [acc(A, CA), acc(C2, CA), acc(B, CB), acc(C3, CB)],
          "two lists disagree": [acc(A, CA), acc(B, CB), acc(C2, CA, name="乙"), acc(C3, CB, name="乙")],
          "one number twice": [acc(CA, CA), acc(CB, CB)]}


@pytest.mark.parametrize("case", SILENT)
def test_a_list_that_does_not_say_whose_card_it_is_joins_nothing(client, database, make_case, case):
    assert outcome(client, database, make_case, plain(SILENT[case])) == "127.50"
