"""The optional plain-CSV byte index is display-only and has an all-file fallback."""
import csv
from io import BytesIO, StringIO
import random
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app import native
from app.services import original_table as table


def source(rows, mark=",", encoding="utf-8-sig", header=None):
    headers=header or ["交易账号","交易时间","摘要","金额"]
    stream=StringIO(newline="")
    writer=csv.writer(stream,delimiter=mark)
    writer.writerow(headers)
    writer.writerows(rows)
    return stream.getvalue().encode(encoding),headers


def read(raw, headers, monkeypatch, flag, *,encoding='utf-8-sig'):
    monkeypatch.setenv('FUNDS_TRACE_SOURCE_SHEET',flag)
    place=dict(member_path="table.csv",encoding=encoding,suffix=".csv",parser_version="funds-trace-table-v69")
    document=dict(header_row=1,header_rows=[1],columns=headers)
    entries=[dict(header_row=1,field="trade_time",column_index=2,column="交易时间")]
    return table._from_stream(BytesIO(raw),place,document,entries,{1},None,{})


def compare(monkeypatch, raw, headers, *, fast=True, encoding="utf-8-sig"):
    with read(raw,headers,monkeypatch,"0",encoding=encoding) as slow, read(raw,headers,monkeypatch,"1",encoding=encoding) as quick:
        if native.module is not None:
            assert quick.accelerated is fast
        assert not slow.accelerated
        assert quick.headers==slow.headers and quick.widths==slow.widths
        assert list(quick.physical)==list(slow.physical)
        assert quick.offsets==slow.offsets and quick.order==slow.order and quick.rank==slow.rank
        assert quick.clocks == slow.clocks
        for i in range(0,len(slow.physical),5000):
            end=min(len(slow.physical),i+5000)
            assert quick._read(i,end)==slow._read(i,end)
        for at in {2,1+len(slow.physical),2+len(slow.physical)//2}:
            for label in ("","00","不存在","金额","支出","Z","\n","\x00"):
                request=SimpleNamespace(center=None,query=label,hit=-1)
                assert quick.page(at,request)==slow.page(at,request)


@pytest.mark.parametrize("mark",[",",";","\t","|"])
def test_literal_rows_including_quoted_and_unusual_values(monkeypatch,mark):
    rows=[["0000","2024-02-29 15:46:45.999999+08:00","支出","12345678901234567890.12"],
          ["a","2023-03-01T00:00:00Z","🙂","5.06"], [], ["","2024-02-29","\x00","1"],["b","2024-03-01 00:00:00","","0"]]
    raw,headers=source(rows,mark)
    compare(monkeypatch,raw,headers)
    compare(monkeypatch,raw.rstrip(b"\r\n"),headers)
    for cells in (["x","2024年2月1日","支出","003"],["y","2024-02-30","-","50"], ["y","2025-02-01 13:00:12-00:00","","0"],
                  ["z","2024-05-01","first\nsecond","1"],["a","2024-05-01",mark*2,"1"]):
        blob,h=source([*rows,cells],mark)
        compare(monkeypatch,blob,h,fast=False)


def test_large_fast_sheet_matches_exact_ids_and_all_rows(monkeypatch):
    rng=random.Random(2217)
    stamps=["Z","+09:30","-06:45","+00:00",""]
    rows=[]
    for i in range(20000):
        day=datetime(1990,1,1)+timedelta(days=rng.randrange(30000),seconds=rng.randrange(86400),microseconds=rng.randrange(1000000))
        rows.append([str(i).zfill(20),day.isoformat(' ')+rng.choice(stamps),"付款收款"*(1+i%3),"999999999999999999.98"])
    raw,headers=source(rows)
    assert len(raw)>table._BATCH
    compare(monkeypatch,raw,headers)
    # A late quote must discard all native prefixes. Newlines inside that
    # quoted record must not add a physical CSV record.
    late,headers=source([*rows,["x","2024-01-01","line 1\nline 2","002"]])
    compare(monkeypatch,late,headers,fast=False)


def test_non_utf8_is_never_claimed_by_the_native_subset(monkeypatch):
    raw,headers=source([["001","2024-05-01","原行","5.00"]],encoding="gb18030")
    compare(monkeypatch,raw,headers,fast=False,encoding="gb18030")


def test_the_optional_kernel_declines_damaged_input(monkeypatch):
    if native.module is None:
        raw,headers=source([["a","2023-02-28","说明","01"]])
        with read(raw,headers,monkeypatch,"1") as grid:
            assert not grid.accelerated and grid._row(0)[3]=="01"
        return
    assert native.module.original_plain_rows
    for raw in (b"no,2024-02-30,none\n",b'two,"2023-01-02",x\n',b"three,2023-01-04,\xff\n",
                b"z,2030-09-02 25:12:09,x\n",b"\rblank,2025-02-02,x\n"):
        with pytest.raises(native.module.Declined):
            native.module.original_plain_rows(raw,44,1,0)
