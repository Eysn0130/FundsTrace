"""Fully imported sources. Never fabricate the physical location from a ledger ID."""
from datetime import datetime, timedelta

import pytest

from test_cross_source_support import register
from test_import_review import complete, encoded
from test_original_table import _bind, _review
from test_review_original_coordinates import GENERIC, GENERIC_VALUES, BANK, BANK_VALUES, workbook


def _regions(client, make_case, suffix="csv"):
    cid=make_case("SYN split layouts")
    # Two separate physical layouts on one worksheet. An earlier date in the
    # second region must not put its account under the first region's header.
    rows = [GENERIC]
    for i in range(36):
        row=GENERIC_VALUES.copy()
        row[0] = str(datetime(2031,5,10,8)+timedelta(minutes=36-i))
        row[3] = f"{i+1}.23"
        row[23]=f"SYN-P-{i}"
        rows.append(row)
    rows.append(BANK)
    for i in range(36):
        fields = {**BANK_VALUES,"交易时间":str(datetime(2031,5,8,8)+timedelta(minutes=36-i)),
                  "交易金额":"2.00","交易余额":str(100+2*i)+".00","交易流水号":f"SYN-T-{i+10000}"}
        rows.append([fields.get(h,'')for h in BANK])
    blob=(encoded if suffix=="csv" else workbook)(rows)
    base, view, job = complete(client,cid,blob,"syn-mixed."+suffix)
    assert view["table_summary"]["documents"][0]["header_rows"]==[1,38]
    report=client.get(base+"/records",params={"page_size":100}).raise_for_status().json()
    items={item["source_row"]:item["flow_id"] for item in report["items"] if item["flow_id"]}
    assert len(items)==72 and 53 in items and 22 in items
    return cid,items,rows


@pytest.mark.parametrize("kind",["csv","xlsx"])
def test_real_multi_region_source_in_both_directions(client,make_case,kind):
    cid,items,records=_regions(client,make_case,kind)
    for no in (53,22,42,3):
        path,body=_bind(client,cid,items[no])
        original=_review(client,path,body)
        table=original["table"]
        assert original["source_row"]==no
        assert table["count"]==73
        assert table["rows"][table["anchor"]]["line"]==no
        assert [(h["line"],h["start"]) for h in table["sections"]]==[(1,0),(38,36)]
        assert table["sections"][0]["headers"]==GENERIC
        assert table["sections"][1]["headers"]==BANK
        assert [r["line"]for r in table["rows"]]==[*range(37,1,-1),38,*range(74,38,-1)]
        for rec in table["rows"]:
            expected=records[rec["line"]-1]
            # Spreadsheet readers can omit trailing absent cells.
            assert rec["values"]+[""]*(len(expected)-len(rec["values"]))==expected


@pytest.mark.parametrize("kind",["csv","zip","xlsx","xls"])
def test_a_registered_source_only_observation_opens_the_right_physical_sheet(client,make_case,kind):
    from test_unknown_direction_source import unknown
    from test_native_bank_observations import upload_bytes
    from test_source_ledger import add_source
    cid=make_case("SYN unknown direction evidence")
    raw,name=upload_bytes([unknown(),unknown("0.00",交易时间="2026-01-01 10:01:00")],kind)
    add_source(client,cid,raw,name)
    rows=client.get(f"/api/v1/cases/{cid}/flows").raise_for_status().json()["items"]
    assert len(rows)==2
    for flow in rows:
        path,body=_bind(client,cid,flow["id"])
        original=_review(client,path,body)
        assert original["filename"]==name and original["table"]["count"]==2
        page=original["table"]
        target=page["rows"][page["anchor"]-page["offset"]]
        assert target["line"]==original["source_row"]
        assert target["values"][page["headers"].index("交易流水号")]=="SYN-UNKNOWN-"+flow["amount"]


def test_registered_time_parts_determine_the_order(client,make_case):
    cid=make_case("SYN split clock")
    header=["交易日期","交易时分秒","本方账号","对方账号","交易金额","收付标志","交易币种","交易流水号"]
    def row(n,t):
        return ["2030-09-20",t,"0000SYNA","0000SYNB",str(n)+".01","出","CNY","SYN-"+str(100+n)]
    data=register(client,cid,("syn-time.csv",encoded([header,row(1,"15:00:00"),row(2,"09:00:00")])))
    path,body=_bind(client,cid,data["rows"][2]["flow_id"])
    page=_review(client,path,body)["table"]
    assert [r["line"] for r in page["rows"]]==[3,2] and page["anchor"]==1


@pytest.mark.parametrize("dates",[["31/05/2031","30/05/2031"],["05/31/2031","05/30/2031"]])
def test_an_unambiguous_regional_date_uses_the_registered_physical_clock(client,make_case,monkeypatch,dates):
    from app import db
    from app.services import original_table
    cid=make_case("SYN date convention")
    rows=[["交易日期","本方账号","对方账号","交易金额","收付标志","交易币种","交易流水号"],
          [dates[0],"SYN-OWN","SYN-OTHER","41","出","CNY","SYN-311"],
          [dates[1],"SYN-OWN","SYN-OTHER","42","出","CNY","SYN-312"]]
    src=register(client,cid,("date.csv",encoded(rows)))
    stamps=db.q_raw("select id,trade_time from flows where case_id=? order by amount",[cid])
    assert [r["trade_time"].date().isoformat() for r in stamps]==["2031-05-31","2031-05-30"]
    path,body=_bind(client,cid,src["rows"][2]["flow_id"])
    for flag in ("0","1"):
        monkeypatch.setenv("FUNDS_TRACE_SOURCE_SHEET",flag)
        with original_table._CACHE_LOCK:
            original_table._CACHE.clear()
        grid=_review(client,path,body)["table"]
        assert [r["line"] for r in grid["rows"]]==[3,2]
        assert grid["anchor"]==1 and grid["rows"][1]["values"][0]==dates[0]
        assert grid["sections"][0]["column"]==0


def test_an_ambiguous_column_has_no_false_sort_mark():
    from types import SimpleNamespace
    from app.services import original_table
    rows=[["交易日期","摘要"],["05/01/2031","第二行"],["04/01/2031","第三行"]]
    with original_table.Sheet(enumerate(rows,1),{1},[dict(field="trade_time",header_row=1,column_index=1)]) as view:
        result=view.page(2,SimpleNamespace(center=None,query="",hit=0))
        assert [r["line"] for r in result["rows"]]==[2,3]
        assert result["column"] is None and result["sections"][0]["column"] is None
