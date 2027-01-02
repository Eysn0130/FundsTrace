"""The table contains the original record, including rows absent from the ledger."""
import json
import os
import random
from types import SimpleNamespace

import pytest

from app import db, native
from app.services import original_table as sheet
from test_flow_original import populate
from test_cross_source_support import pair, withdraw, cold_reopen


def _bind(client, case, flow, canvas=0):
    graph = client.get(f"/api/graph?case_id={case}&canvas_id={canvas}").raise_for_status().json()
    return f"/api/flows/{flow}/original/table", dict(
        case_id=case, canvas_id=canvas, analysis_revision=graph["analysis_revision"],
        membership_digest=graph["membership_digest"], tracked=bool(canvas))


def _review(client, path, body, **options):
    result = client.post(path, json=body | options)
    assert result.status_code == 200, result.text[:160]
    assert result.headers["cache-control"] == "no-store"
    data = result.json()
    assert data["original"]["verified"] and data["original"]["table"], data["original"]
    return data["original"]


def test_entire_sheet_and_scoped_jump_not_matching_a_similar_payment(client, make_case, monkeypatch):
    cid = make_case("SYN sheet and position")
    source = populate(client, cid)
    ids = [r["flow_id"] for r in db.q_raw(
        "select flow_id from flow_sources where case_id=? and source_id=? order by source_row", [cid,source])]
    assert len(ids) == 1001
    # Only this observation is on the canvas. The first, duplicate and skipped
    # rows of that source must still be discoverable.
    res = client.post("/api/canvases/from-flows", json={
        "case_id":cid,"name":"SYN-one","flow_ids":[ids[500]],"snapshot":{}}).raise_for_status()
    canvas = res.json()["canvas_id"]
    path, binding = _bind(client, cid, ids[500], canvas)
    entry = _review(client, path, binding)
    page = entry["table"]
    assert (entry["source_row"], page["count"], page["anchor"], page["column"]) == (502, 1001, 500, 0)
    assert page["headers"] == ["交易时间","本方账号","对方账号","交易金额","收付标志","交易币种","交易状态","摘要"]
    assert page["rows"][500-page["offset"]]["line"] == 502
    assert page["rows"][499-page["offset"]]["values"] == page["rows"][500-page["offset"]]["values"]
    assert len(page["rows"]) <= 96
    same = binding | dict(key=page["key"])
    monkeypatch.setattr(sheet, "_build", lambda *_: pytest.fail("A viewport reparsed the sheet"))
    start = _review(client, path, same, center=0)["table"]
    assert start["offset"] == 0 and [r["values"][3] for r in start["rows"][:3]] == ["0.00","12.34","7.77"]
    end = _review(client, path, same, center=1000)["table"]
    assert end["rows"][-1]["line"] == 1002
    hit = _review(client, path, same, query="12.34")["table"]
    assert hit["match"] == {"column":3,"index":0,"total":1,"rank":1,"header":False}
    page = _review(client, path, same, query="账号", hit=-1)["table"]
    assert (page["match"]["column"], page["match"]["total"], page["match"]["header"]) == (2, 2, True)
    for delta in ({"analysis_revision":"0"*32},{"membership_digest":"0"*64},{"key":"0"*32}):
        response = client.post(path, json=same | delta)
        assert response.status_code == 409 and "合成<记录>" not in response.text
    assert client.post(path, json=same | {"center":-1}).status_code == 422
    assert client.post(path.replace(f"/{ids[500]}/",f"/{ids[499]}/"), json=binding).status_code == 404


def test_workbook_and_csv_are_independent_and_not_replayed_after_withdrawal(client,make_case,database):
    cid = make_case("SYN distinct physical members")
    first, second = pair(client,cid,True)
    flow = first["rows"][2]["flow_id"]
    path, body = _bind(client,cid,flow)
    items = [_review(client,path,body,position=i) for i in (1,2)]
    assert {x["filename"] for x in items} == {"parallel.csv","equivalent.xlsx"}
    assert {x["table"]["count"] for x in items} == {4}
    assert {x["table"]["column"] for x in items} == {11,13}
    assert len({x["table"]["key"] for x in items}) == 2
    for item in items:
        page = item["table"]
        assert page["rows"][page["anchor"]]["line"] == 2
    cold_reopen(database)
    assert withdraw(client,cid,first)==200
    held = client.post(path,json=body|{"key":items[0]["table"]["key"]})
    assert held.status_code in (404,409) and "parallel.csv" not in held.text
    path, body = _bind(client,cid,flow)
    assert _review(client,path,body)["filename"] == "equivalent.xlsx"


def test_clock_and_match_kernels_against_independent_order_and_literals(monkeypatch):
    rng=random.Random(3191)
    clocks=sheet.array("Q",[rng.choice([0,5,4,2**63,9]) for _ in range(20_000)])
    expected=sorted(range(len(clocks)),key=lambda i:(clocks[i],i))
    rows=[["X","金额",str(i),"eXamPle" if i%37==0 else "",'\n\r\0"'] for i in range(1021)]
    data=b"".join(b"".join(c.encode()+b"\xfe" for c in row)+b"\xff" for row in rows)
    for flag in ("0","1"):
        monkeypatch.setenv("FUNDS_TRACE_SOURCE_SHEET",flag)
        assert list(sheet._order(clocks))==expected
        for phrase in ("金额","eXAMPLE","1","\0","\r","\n","x金","10EX","9890"):
            oracle = [(i, next(j for j,s in enumerate(row) if phrase.lower() in s.lower()))
                      for i,row in enumerate(rows) if any(phrase.lower() in s.lower() for s in row)]
            assert list(sheet._hits(data, phrase.encode())) == oracle
    if os.getenv("FUNDS_TRACE_NATIVE") == "1":
        assert sheet._kernel("original_hits") and sheet._kernel("original_order")


def test_source_clock_sorts_physical_rows_and_ignores_the_computer_clock():
    rows = [
        ["合成标题"],
        ["时间", "记录", "记录", ""],
        ["2032-04-01 09:00:00.900000+08:00", "3", "同笔?", " "],
        ["2032-04-01 01:00:00.500000Z", "4", "ａ", "001"],
        ["2032-04-01 01:00:00.500000Z", "5", "ａ", "001"],
        ["2032-03-20", "6", "含\n换行", "\x00"],
        ["2032-03-19 22:01:01", "7", "012", ""],
        ["", "8", "未记账", ""],
        ["", "9", "合计", "0.00"],
    ]
    with sheet.Sheet(enumerate(rows,1), {2}, [dict(field="trade_time",header_row="2",column_index="1")]) as table:
        req = SimpleNamespace(center=None, query="", hit=0)
        page = table.page(5, req)
        assert page["mixed"] and page["headers"] == rows[1] and page["count"]==8
        expected=[1,4,5,3,7,6,8,9]
        assert [r["line"] for r in page["rows"]]==expected
        assert [r["values"] for r in page["rows"]]==[rows[i-1] for i in expected]
        assert page["anchor"] == 2
        req.query="记录"
        req.hit=1
        assert table.page(5, req)["match"]["column"] == 2
        req.query="未记账"
        assert table.page(5, req)["center"]==6


def test_cached_table_expires_cleanly_and_cannot_hide_damage(client,make_case,monkeypatch):
    from test_trace_review_source_fallback import _shared_posting, _damage, _canvas
    cid=make_case("SYN revocation")
    flow, sources, blobs=_shared_posting(client,cid)
    canvas=_canvas(client,cid,flow)
    path, body=_bind(client,cid,flow["id"],canvas)
    first=_review(client,path,body)
    second=_review(client,path,body,position=2)
    assert first["filename"] != second["filename"]
    assert {first["source_row"],second["source_row"]} == {2,3}
    key=first["table"]["key"]
    with sheet._CACHE_LOCK:
        sheet._CACHE.clear()
    assert _review(client,path,body,key=key)["table"]["key"] == key
    _damage(sources[first["filename"]], blobs[first["filename"]])
    old=client.post(path,json=body|{"key":key})
    assert old.status_code==409 and "100.00" not in old.text
    item=client.post(path,json=body).raise_for_status().json()["original"]
    assert not item["verified"] and item["table"] is None and item["filename"]==first["filename"]
    assert _review(client,path,body,position=2)["filename"] == second["filename"]


def test_a_split_clock_and_each_header_region_own_their_original_rows():
    rows = [
        ["交易日期","本方账号","对方账号","交易时分秒","摘要","摘要",""],
        ["2032-06-10","MY","ONE","15:00:00"," A","B",""],
        ["2032-06-10","MY","TWO","09:00:00","A","B",""],
        ["","MY","SKIPPED","","","",""],
        ["交易时间","对方账号","本方账号","摘要"],
        ["2032-06-01 09:10:11","THREE","MY","REAL ORDER"],
        ["2032-06-01 08:04:12","FOUR","MY","先"],
    ]
    fields = [dict(field="trade_time",header_row="1",column_index="1"),
              dict(field="time_part",header_row="1",column_index="4"),
              dict(field="trade_time",header_row="5",column_index="1")]
    req = SimpleNamespace(center=None, query="", hit=0)
    with sheet.Sheet(enumerate(rows,1), {1,5}, fields) as view:
        page = view.page(6, req)
        assert [r["line"] for r in page["rows"]]==[3,2,4,5,7,6]
        assert page["anchor"]==5 and page["rows"][3]["heading"]
        for center in (0,5,0):
            req.center=center
            p=view.page(6,req)
            assert [(s["start"],s["line"],s["headers"])for s in p["sections"]]==[(0,1,rows[0]),(3,5,rows[4])]
            assert p["headers"]==rows[0 if center==0 else 4]
        req.query="对方账号"
        for hit,col in ((0,2),(1,1)):
            req.hit=hit
            req.center=None
            p=view.page(6,req)
            assert p["match"]["column"]==col and p["match"]["header"]
            assert p["headers"]==rows[0 if hit==0 else 4]


def test_a_large_original_keeps_the_anchor_and_all_cells_can_be_read():
    header=["交易时间","金额"]+["备注"]*8
    long=("行内容\n"*15)+"a"*32768
    rows=[header]+[[f"2024-01-{1+i//2:02d} 09:00:0{i%2}",str(i)]+[long+str(c) for c in range(8)]for i in range(40)]
    fields=[dict(field="trade_time",header_row="1",column_index="1")]
    with sheet.Sheet(enumerate(rows,1),{1},fields) as view:
        for center in (0,19,39,8):
            req=SimpleNamespace(center=center,query="",hit=0)
            page=view.page(2,req)
            assert len(page["rows"])==40 and page["offset"]==0
            assert page["rows"][0]["line"]==2 and page["anchor"]==0
            assert len(json.dumps(page,ensure_ascii=False).encode())<2*1024*1024
            assert page["rows"][center]["clipped"]==list(range(2,10))
            assert view.value(center,5)=={"line":center+2,"column":5,"value":long+"3"}
        req=SimpleNamespace(center=None,query="aaaaaaa6",hit=-1)
        result=view.page(2,req)
        assert result["match"]["rank"]==39 and result["match"]["column"]==8


def test_an_html_xls_continues_past_the_biff_boundary():
    from io import BytesIO
    whole='<html><body><table><tr><th>交易时间</th><th>内容</th></tr>'+''.join(
        f'<tr><td>2030-09-01</td><td>ROW-{i}</td></tr>' for i in range(2,70002))+'</table></body></html>'
    stream=BytesIO(whole.encode('utf8'))
    place=dict(member_path="worksheets/0001",encoding="xls",suffix=".xls",parser_version="test")
    docs={"header_row":1,"sheet":"","source_rows":70001}
    records=sheet._records(stream,place,docs,None)
    with sheet.Sheet(records,{1},[dict(field="trade_time",header_row=1,column_index=1)])as view:
        for start in (2,65537,70001):
            page=view.page(start,SimpleNamespace(center=None,query="",hit=0))
            assert page["count"]==70000
            pos=page["anchor"]-page["offset"]
            assert page["rows"][pos]["values"]==["2030-09-01",f"ROW-{start}"]


def test_formula_followers_show_the_saved_state_and_never_masquerade_as_blank():
    from io import BytesIO
    import zipfile
    raw=BytesIO()
    with zipfile.ZipFile(raw,'w') as archive:
        archive.writestr('xl/_rels/workbook.xml.rels','<Relationships><Relationship Id="r1" Target="worksheets/s1.xml" Type="urn:test/worksheet"/></Relationships>')
        archive.writestr('xl/workbook.xml','<workbook xmlns:r="urn:test"><sheets><sheet r:id="r1" name="one"/></sheets></workbook>')
        archive.writestr('xl/worksheets/s1.xml','''<worksheet><sheetData>
          <row r="1"><c r="A1" t="str"><v>一个</v></c><c r="B1" t="str"><v>二</v></c><c r="C1"/><c r="D1"/></row>
          <row r="2"><c r="A2"><f t="shared" si="2">1+2</f><v>3</v></c>
            <c r="B2"><f t="shared" si="2"/><v>3</v></c><c r="C2"><f t="shared" si="2"/></c><c r="D2"/></row>
        </sheetData></worksheet>''')
    raw.seek(0)
    rows=sheet._records(raw,dict(member_path="worksheets/0001",encoding="xlsx",suffix=".xlsx",parser_version="test"),
                        dict(header_row=1,sheet="one"), None)
    with sheet.Sheet(rows,{1},[])as view:
        item=view.page(2,SimpleNamespace(center=None,query="",hit=0))["rows"][0]
        assert item["values"]==["=1+2","3","",""]
        assert item["kinds"]=={0:"formula",1:"saved",2:"unavailable"}
