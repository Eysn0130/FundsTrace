"""Payment complements through the ordinary desktop calls, including the Office writer's own retries."""
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
import re
import subprocess
import tempfile

from openpyxl import load_workbook

from app.services import canvas_asked, canvas_flows, case_database
from test_agent_file_ways import export
from test_canvas_query import desktop  # noqa: F401
from test_canvas_scope_182 import IN, OUT, load, owner, payment, task, tool


# Only the spreadsheet engine is substituted. Recalculate the integer counts and
# cent sums independently, with no floating-point conversion or external service.
_WRITER = r"""
import {createInterface} from 'node:readline';
import assert from 'node:assert/strict';
import {createOfficeFile} from './desktop/harness/workbench/office-files.mjs';
import {readXlsx} from './desktop/harness/workbench/office-read.mjs';
import {unzip, zip} from './desktop/harness/workbench/office-zip.mjs';
const lines = createInterface({input: process.stdin, crlfDelay: Infinity})[Symbol.asyncIterator]();
const receive = async () => JSON.parse((await lines.next()).value);
const {root, question, conditions} = await receive();
const carry = async args => { console.log(JSON.stringify(args)); return receive(); };
const recalculate = async bytes => {
  const parts = unzip(bytes);
  for (const sheet of readXlsx(bytes)) {
    let xml = parts.get(sheet.part).toString();
    for (const cell of sheet.cells.values()) {
      if (cell.formula === null) continue;
      const match = /^SUM\(([A-Z]+)(\d+):\1(\d+)\)$/.exec(cell.formula);
      assert.ok(match, cell.formula);
      let cents = 0n;
      for (let i = +match[2]; i <= +match[3]; i++) {
        const item = sheet.cells.get(match[1] + i);
        assert.ok(!item.text && /^\d+(\.\d{1,2})?$/.test(item.value));
        const [a, b = ''] = item.value.split('.');
        cents += BigInt(a) * 100n + BigInt(b.padEnd(2, '0'));
      }
      const value = cents / 100n + '.' + String(cents % 100n).padStart(2, '0');
      const field = new RegExp('(<c r="' + cell.ref + '"[^>]*><f>[^<]*</f>)(<v>[^<]*</v>)?</c>');
      assert.ok(field.test(xml));
      xml = xml.replace(field, (_, tag) => tag + '<v>' + value + '</v></c>');
    }
    parts.set(sheet.part, Buffer.from(xml));
  }
  return zip(parts);
};
await createOfficeFile({file: 'result.xlsx', sections: [{case_flows: {...conditions, show: 'both'}}]},
  {root, said: question, last: question, recent: question, own: new Map(),
   sources: {given: question, books: ''}, carry, recalculate});
process.stdin.destroy();
"""


def workbook(tmp_path, desktop, selected, question, conditions):
    root = Path(tempfile.mkdtemp(dir=tmp_path))
    calls = []
    with task(desktop, selected) as key, subprocess.Popen(
            ["node", "--input-type=module", "-e", _WRITER], text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE) as writer:
        def give(data):
            writer.stdin.write(json.dumps(data) + "\n")
            writer.stdin.flush()

        give(dict(root=str(root), question=question, conditions=conditions))
        for line in writer.stdout:
            args = json.loads(line)
            result = export(desktop, key, question, **args)
            calls.append((args, result))
            give(result)
        assert writer.wait(timeout=10) == 0, calls
    path = root / "result.xlsx"
    assert list(root.glob("*.xlsx")) == [path]
    rows, notes = [], []
    with closing(load_workbook(path, read_only=True, data_only=True)) as book:
        for sheet in book:
            body = iter(sheet.rows)
            fields = [cell.value for cell in next(body)]
            if "说明" in fields:
                notes.extend(str(row[0].value) for row in body)
            if "交易流水号" not in fields:
                continue
            sheet_sum = Decimal(0)
            # OOXML omits the empty trailing cells of the SUM row. Read the
            # full declared width, and check that it is the final row.
            body = sheet.iter_rows(min_row=2, max_col=len(fields))
            for row in body:
                cells = dict(zip(fields, row, strict=True))
                assert cells["金额"].data_type == "n"
                value = Decimal(str(cells["金额"].value))
                if row[0].value == "合计":
                    assert value == sheet_sum
                    assert all(cell.value is None for key, cell in cells.items() if key not in ("时间", "金额"))
                    assert next(body, None) is None
                    break
                sheet_sum += value
                assert all(cells[key].data_type == "s" for key in ("交易流水号", "付款账号", "收款账号"))
                stamp = cells["时间"]
                rows.append((cells["交易流水号"].value, cells["币种"].value, value, cells["原件位置"].value,
                             stamp.value, stamp.number_format))
            else:
                raise AssertionError("Missing detail sum")
    assert rows and notes
    print("Reopened", question, [args for args, _ in calls], rows, notes)
    return rows, "".join(notes), calls


def reply(desktop, selected, question, args, name="summary"):
    with task(desktop, selected) as key:
        result = tool(desktop, key, question, name, args)["content"][0]["text"]
        if result.startswith("核对条件"):
            result = tool(desktop, key, question, name, args)["content"][0]["text"]
        answer = tool(desktop, key, question, "answer", {"text": "[[R1]]"})
        if answer.get("again"):
            answer = tool(desktop, key, question, "answer", {"text": "[[R1]]"})
        assert not answer.get("again")
        return result, answer["content"][0]["text"]


HILL = "6230000000000021"
NAME = "合成远山贸易"
SERIAL = "SYN-1802"
SAMPLE = [
    payment(1, 1, "10.01", "CNY", "6230000000000024", "合成青石建材", memo=SERIAL),
    payment(2, 4, "20.02", "USD", HILL, NAME),
    payment(3, 9, "30.03", "HKD", HILL, NAME),
    payment(4, 9, "40.04", "CNY", HILL, NAME, way="入"),
    {**payment(5, 1, "50.05", "CNY", "6230000000000025", "合成另一家"), "交易流水号": SERIAL + "9"},
]


def result_rows(indices):
    return sorted((SAMPLE[i]["交易流水号"], SAMPLE[i]["交易币种"], Decimal(SAMPLE[i]["交易金额"]),
                   f"payments.csv 第 {i + 2} 行") for i in indices)


def test_negatives_bind_summary_query_answer_and_writer(client, database, desktop, make_case, tmp_path):
    case, ids, _ = load(client, database, make_case, SAMPLE, "payments.csv", drawn=())
    try:
        for phrase, expected, mistaken in (
            (f"不包含支付给账号 {HILL} 的交易", [0, 4], {"payee": HILL}),
            (f"不含支付给收款人账号 {HILL} 的付款", [0, 4], {"party": HILL}),
            (f"不含支付给{NAME}的所有交易", [0, 4], {"payee": NAME}),
            (f"不含收款人是{NAME}的全部交易", [0, 4], OUT),
            (f"不包括交易流水号为 {SERIAL} 的付款", [0, 2, 4], {"trade_no": SERIAL}),
            (f"流水号“{SERIAL}”的付款除外", [0, 2, 4], OUT),
            (f"不含流水号 {SERIAL} 和 SYN-1803 的付款", [0, 4], IN),
        ):
            question = "本方付款有几笔，" + phrase + "？"
            wanted = sorted(str(ids[i]) for i in expected)
            for name, args in (("summary", mistaken), ("query", {"sql": "select flow_no, trade_no from ledger_rows"})):
                raw, answer = reply(desktop, owner(client, case), question, args, name)
                if name == "query":
                    assert "case_db_summary" in raw and SERIAL not in raw
                else:
                    assert sorted(re.findall(r"payments.csv 第 (\d+) 行", raw)) == sorted(str(i + 2) for i in expected), raw
                assert sorted(re.findall(r"ftrow:(\d+)", answer)) == wanted, answer
                assert "60.06" in answer and ("30.03" in answer) == (2 in expected) and "20.02" not in answer, answer
            asked = "把本方付款逐笔导出到 result.xlsx，" + phrase
            with task(desktop, owner(client, case)) as key:
                for given in (OUT, mistaken, IN):
                    result = export(desktop, key, asked, conditions=given, each=True)
                    assert result["payment_count"] == result["count"] == len(wanted)
                    assert sorted((r[8], r[5], Decimal(r[6]), r[9]) for r in result["rows"]) == result_rows(expected)
            disk, notes, _ = workbook(tmp_path, desktop, owner(client, case), asked, mistaken)
            assert sorted(row[:4] for row in disk) == result_rows(expected)
            assert "范围待核" not in notes and "不含" in notes
    finally:
        case_database.release(case)


def test_the_negative_serial_is_never_an_automatic_positive():
    assert canvas_asked.numbers("查流水号 SYN-1801，不包括交易流水号为 SYN-1802 的付款") == (["SYN-1801"], [])
    assert canvas_asked.account_scope("不包含支付给账号 " + HILL + " 的交易") == ({"without": (HILL,)}, "")
    facts = canvas_flows.Facts()
    for text in ("不含流水号 SYN-1802 的付款", f"不包含支付给账号 {HILL} 的交易"):
        for question in (f"摘要含“{text}”的本方付款", f"把本方付款导出到“{text}.xlsx”", f"本方付款，标题为“{text}”"):
            facts.ask(question)
            assert not facts.exclusions and not facts.literal_issue, question
    for question in (f"只看流水号 {SERIAL}，不含流水号 {SERIAL}",
                     f"只算付给账号 {HILL} 的付款，不含支付给账号 {HILL} 的交易",
                     f"本方付款，不含支付给账号 {HILL} 或账号 1234 的付款"):
        facts.ask(question)
        assert facts.literal_issue and not facts.exclusions, question


def test_writer_corrects_the_positive_account_without_losing_the_negative(client, database, desktop, make_case, tmp_path):
    case, _, _ = load(client, database, make_case, SAMPLE, "payments.csv", drawn=())
    try:
        for account, phrase, expected in (
            (HILL, "不包括交易流水号为 " + SERIAL + " 的付款", [2]),
            ("6230000000000024", f"不包含支付给账号 {HILL} 的交易", [0]),
        ):
            plain = f"把付给账号 {account} 的付款逐笔导出到 result.xlsx"
            question = plain + "，" + phrase
            disk, notes, calls = workbook(tmp_path, desktop, owner(client, case), question, OUT)
            assert len(calls) == 2 and calls[0][1]["right"] == {"payee": account}
            assert calls[1][0] == {"conditions": calls[0][1]["right"]}
            assert sorted(r[:4] for r in disk) == result_rows(expected)
            assert "范围待核" not in notes
            with task(desktop, owner(client, case)) as key:
                correction = export(desktop, key, question, conditions=OUT)
                assert correction["right"] == {"payee": account}
                changed = export(desktop, key, plain, conditions=correction["right"])
                assert "refused" in changed and "rows" not in changed, changed
        with task(desktop, owner(client, case)) as key:
            padded = "把本方付款逐笔导出到 result.xlsx，" + "请逐项复核。" * 54 + "不含" + NAME
            found = export(desktop, key, padded, conditions=OUT, each=True)
            assert "refused" in found and "rows" not in found, found
    finally:
        case_database.release(case)


def test_a_missing_serial_does_not_prove_the_complement(client, database, desktop, make_case):
    rows = [*SAMPLE, {**payment(6, 1, "80.08", "CNY", "6230000000000026", "合成空号"), "交易流水号": ""}]
    case, ids, _ = load(client, database, make_case, rows, "payments.csv", drawn=())
    try:
        question = f"本方付款有几笔，不包括交易流水号为 {SERIAL} 的付款？"
        raw, answer = reply(desktop, owner(client, case), question, OUT)
        with task(desktop, owner(client, case)) as key:
            file = export(desktop, key, question, conditions=OUT, each=True)
        assert sorted(re.findall(r"ftrow:(\d+)", answer)) == sorted(str(ids[n]) for n in (0, 2, 4))
        assert sorted((r[8], r[5], Decimal(r[6]), r[9]) for r in file["rows"]) == result_rows([0, 2, 4])
        for text in (raw, answer, "".join(file["notes"])):
            assert "另有 1 笔 CNY 80.08 原件没有写明流水号，不能确定是否符合，没有计入。" in text, text
    finally:
        case_database.release(case)


def test_short_account_and_directed_exclusions_do_not_swap_sides(client, database, desktop, make_case, tmp_path):
    case, ids, _ = load(client, database, make_case, SAMPLE, "payments.csv", drawn=())
    try:
        # A receipt from this account was not paid to it.
        question = f"本方收款有几笔，不包含支付给账号 {HILL} 的交易？"
        _, answer = reply(desktop, owner(client, case), question, IN)
        assert re.findall(r"ftrow:(\d+)", answer) == [str(ids[3])], answer
        asked = f"把本方收款逐笔导出到 result.xlsx，不包含支付给账号 {HILL} 的交易"
        rows, notes, _ = workbook(tmp_path, desktop, owner(client, case), asked, OUT)
        assert [r[:4] for r in rows] == result_rows([3]) and "范围待核" not in notes
        with task(desktop, owner(client, case)) as key:
            refused = export(desktop, key, f"把本方收款逐笔导出到 result.xlsx，不含来自账号 {HILL} 的收款", conditions=IN)
            assert refused["empty"] and "rows" not in refused
        # The undirected account form excludes the account on either side.
        short = f"不含账号 {HILL}，其余的付款有几笔？"
        raw, answer = reply(desktop, owner(client, case), short, {"sql": "select flow_no from ledger_rows"}, "query")
        assert "case_db_summary" in raw
        assert sorted(re.findall(r"ftrow:(\d+)", answer)) == sorted(str(ids[i]) for i in (0, 4)), answer
    finally:
        case_database.release(case)
