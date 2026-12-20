"""Direction dots compare physical cells without changing their stored text."""
from copy import deepcopy
import json
import subprocess
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

from test_flag_inverted_dots import HEADING, _dots, _graph, _graph_edges, _import, _lines, _xlsx


# Execute the same checks used by the edge drawer with actual /review pages.
CHECK = r"""
const fs = require('node:fs'), vm = require('node:vm');
const app = fs.readFileSync('static/app.js', 'utf8');
const js = app.slice(app.indexOf('function directionReviewPath('), app.indexOf('function bindDirectionRecords('));
const api = vm.createContext({URLSearchParams});
vm.runInContext(js, api);
const results = JSON.parse(fs.readFileSync(0, 'utf8')).map(({workspace, locator, page}) => {
  try {
    api.directionReviewPath(workspace.context.caseId, locator);
    return api.directionOriginal(page, locator, workspace).cells;
  } catch { return null; }
});
process.stdout.write(JSON.stringify(results));
"""


def _check(entries):
    result = subprocess.run(["node", "-e", CHECK], input=json.dumps(entries), text=True,
                            capture_output=True, check=True, timeout=15)
    return json.loads(result.stdout)


def _pages(client, case, name, content):
    _, job = _import(client, case, name, content)
    assert job["result"]["ok"] == 23
    _graph_edges(client, case)
    entries = {}
    for (source, target), dot in _dots(_graph(client, case)).items():
        [locator] = dot["records"]
        page = client.get(locator["review_url"]).raise_for_status().json()
        entries[locator["source_row"]] = {
            "workspace": {"context": {"caseId": case}, "source": source, "target": target},
            "locator": locator, "page": page,
        }
    assert set(entries) == {2, 12, 13}
    return [entries[n] for n in (2, 12, 13)]


def _row(entry):
    return entry["page"]["items"][0]


def test_each_duplicate_heading_is_bound_to_its_own_physical_column(client, make_case):
    rows = [HEADING.strip().split(",") + ["摘要"]]
    rows += [line.split(",") + ["合成摘要"] for line in _lines()]
    for row in rows:
        row.extend([row[1], row[2], row[3], row[6]])
    blob = ("\n".join(",".join(row) for row in rows) + "\n").encode()
    entries = _pages(client, make_case(), "repeated.csv", blob)
    shown = _check(entries)
    assert shown == [_row(entry)["original"] for entry in entries]
    for cells in shown:
        for column in (2, 3, 4, 7, 8, 9, 10, 11):
            assert cells[column - 1]["header"] == f"{rows[0][column - 1]} [列{column}]"
    wrong = []
    for index, changes in [(1, {"header": "交易金额 [列8]"}), (7, {"header_row": 2}),
                           (2, {"header": "收付标志 [列3]"}), (9, {"column": 4}),
                           (10, {"fields": ["amount"]}), (3, {"value": "1100.2500000000001"})]:
        entry = deepcopy(entries[0])
        _row(entry)["original"][index].update(changes)
        wrong.append(entry)
    entry = deepcopy(entries[0])
    details = _row(entry)["details"]
    question = json.loads(details["amount_sign_question"])
    # Both cells read 100.25. Reusing column 2 cannot stand in for column 8.
    next(c for c in question["cells"] if c["column"] == 8)["column"] = 2
    details["amount_sign_question"] = json.dumps(question)
    wrong.append(entry)
    assert _check(wrong) == [None] * len(wrong)


def test_numeric_xlsx_keeps_the_xml_spelling_and_rejects_close_values(client, make_case):
    rows = [line.split(",") for line in _lines()]
    for row in rows:
        row[1] = float(row[1])
        row[3] = float(row[3]) if row[3] else None
    rows[0][1] = 0.07  # Numeric workbook cell, rounded upward by this writer.
    content = _xlsx(HEADING.strip().split(","), rows)
    with ZipFile(BytesIO(content)) as workbook:
        xml = ElementTree.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
    expected = {c.attrib["r"]: c.findtext("{*}v") for c in xml.iterfind(".//{*}c")}
    assert (expected["B2"], expected["D13"]) == ("0.07000000000000001", "884.0599999999999")
    entries = _pages(client, make_case(), "numbers.xlsx", content)
    shown = _check(entries)
    assert shown == [_row(entry)["original"] for entry in entries]
    assert shown[0][1]["value"] == expected["B2"] and shown[2][3]["value"] == expected["D13"]
    wrong = []
    for index, column, changes in [
        (0, 2, {"value": "0.070000000000000001"}), (0, 2, {"value": "0.07000000000000002"}),
        (2, 4, {"value": "884.05999999999999"}), (2, 4, {"value": "884.06000000000001"}),
        (2, 4, {"value": "884.0599999999998"}), (2, 4, {"kind": "text"}), (2, 4, {"kind": "formula"}),
        (2, 4, {"present": False}), (2, 4, {"fields": ["amount"]}),
    ]:
        entry = deepcopy(entries[index])
        _row(entry)["original"][column - 1].update(changes)
        wrong.append(entry)
    assert _check(wrong) == [None] * len(wrong)
