"""Read workbooks with openpyxl and with the Rust module (native/) and count the cells that differ.

    FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/compare_workbooks.py FOLDER_OR_FILE ...

Workbooks are found by content, inside ZIP archives too. Nothing is written or imported. The output
holds counts, and for a difference the running number of the workbook, its sheet, the cell position
and the two types: no path, name or value, so warnings are dropped and errors reduced to their type.
The exit code is 0 only if every file could be read and no workbook differs.
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import warnings
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MEMBER_LIMIT = 300 * 1024 * 1024
SHOWN = 50
LEFT = SHEETS, STRINGS = "sheets left to openpyxl by Rust", "string tables left to openpyxl by Rust"


def workbooks(source, passed_over, depth=0):
    """Positions of the workbooks in a file: () for the file itself, else the member indexes that lead to one."""
    try:
        if source.read(4) != b"PK\3\4":
            passed_over["files of another kind"] += 1
            return
        with zipfile.ZipFile(source) as archive:
            members = archive.infolist()
            if any(member.filename == "[Content_Types].xml" for member in members):
                if any(member.filename.startswith("xl/") for member in members):
                    yield ()
                else:
                    passed_over["files of another kind"] += 1
                return
            for index, member in enumerate(members):
                if member.is_dir():
                    continue
                if depth == 3 or member.file_size > MEMBER_LIMIT or member.flag_bits & 1:
                    passed_over["archive members passed over (encrypted, too large or too deep)"] += 1
                    continue
                try:
                    with archive.open(member) as part:
                        packed = part.read(4) == b"PK\3\4"
                    content = io.BytesIO(archive.read(member)) if packed else None
                except Exception:
                    passed_over["archive members that cannot be read"] += 1
                    continue
                if not packed:
                    passed_over["files of another kind"] += 1
                    continue
                for inner in workbooks(content, passed_over, depth + 1):
                    yield index, *inner
    except Exception:
        passed_over["archives that cannot be read"] += 1


def files_below(path, passed_over):
    def unreadable(_error):
        passed_over["folders that cannot be read"] += 1

    if not path.is_dir():
        return [path]
    return [Path(folder, name) for folder, _, names in sorted(os.walk(path, onerror=unreadable)) for name in sorted(names)]


def positions(path, passed_over):
    try:
        with path.open("rb") as source:
            yield from workbooks(source, passed_over)
    except OSError:
        passed_over["files that cannot be read"] += 1


def content(path, position):
    raw = path.read_bytes()
    for index in position:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            raw = archive.read(archive.infolist()[index])
    return raw


def same(left, right):
    from app.table_import import _WorkbookValue
    if type(left) is not type(right):
        return False
    if isinstance(left, _WorkbookValue):
        return all(same(getattr(left, name), getattr(right, name)) for name in left.__slots__)
    if hasattr(left, "ref") and hasattr(left, "t"):
        return vars(left) == vars(right)
    return repr(left) == repr(right)


def kind(value):
    inner = getattr(value, "value", None)
    return type(value).__name__ + (f"({type(inner).__name__})" if inner is not None else "")


def quiet():
    """openpyxl's warnings repeat what the cell holds."""
    warnings.simplefilter("ignore")


def compare(task):
    try:
        return compared(*task)
    except Exception as error:
        return not_compared(error)


def not_compared(error):
    return Counter({"workbooks": 1, "workbooks not compared": 1}), [f"not compared, {type(error).__name__}"]


def compared(path, position):
    from app import table_import, xlsx_cells
    rust, by_rust, by_openpyxl = xlsx_cells._native, xlsx_cells._rows, xlsx_cells.ExcelReader.read_strings
    counts, differences, left = Counter(workbooks=1), [], Counter()

    def counted(*arguments):
        left[SHEETS] += 1
        yield from by_rust(*arguments)
        left[SHEETS] -= 1

    def strings(reader):
        if xlsx_cells._native is not None and reader.package.find(xlsx_cells.SHARED_STRINGS) is not None:
            left[STRINGS] += 1
        by_openpyxl(reader)

    def read(module, label):
        xlsx_cells._native = module
        start = time.perf_counter()
        try:
            return table_import._excel(raw, ".xlsx", mark_errors=True)
        except table_import.TableImportError as error:
            return str(error)
        finally:
            counts[f"milliseconds {label}"] += round((time.perf_counter() - start) * 1000)

    xlsx_cells._rows, xlsx_cells.ExcelReader.read_strings = counted, strings
    try:
        raw = content(path, position)
        expected, found = read(None, "openpyxl"), read(rust, "Rust")
    finally:
        xlsx_cells._native, xlsx_cells._rows, xlsx_cells.ExcelReader.read_strings = rust, by_rust, by_openpyxl
    if isinstance(expected, str) or isinstance(found, str):
        counts["workbooks refused"] += 1
        if expected != found:
            differences.append("refused by one side only" if type(expected) is not type(found) else "refused for another reason")
        return counts, differences
    counts.update(left)
    counts["sheets"] += len(expected)
    if len(expected) != len(found):
        return counts, ["another number of sheets"]
    for number, (left, right) in enumerate(zip(expected, found), 1):
        counts["rows"] += len(left["rows"])
        if any(left[name] != right[name] for name in left if name != "rows"):
            differences.append(f"sheet {number}: another description")
        if len(left["rows"]) != len(right["rows"]):
            differences.append(f"sheet {number}: another number of rows")
        for row, (ours, theirs) in enumerate(zip(left["rows"], right["rows"]), 1):
            counts["cells"] += len(ours)
            if len(ours) != len(theirs):
                differences.append(f"sheet {number} row {row}: another number of cells")
            differences += [f"sheet {number} row {row} column {column}: {kind(one)} and {kind(other)}"
                            for column, (one, other) in enumerate(zip(ours, theirs), 1) if not same(one, other)]
    return counts, differences


def main():
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--jobs", type=int, default=2, help="workbooks compared at the same time (default: 2)")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="fundstrace-compare-") as data:
        # The application must not open the data directory of an installed or development copy.
        os.environ.update(FUND_DATA_DIR=data, FUNDS_TRACE_NATIVE="1", FUNDS_TRACE_LICENSE_SECRET="synthetic-comparison-key-not-for-use")
        total, differing, shown = Counter(), 0, 0
        files = [file for path in options.paths for file in files_below(path, total)]
        total["files"] = len(files)
        tasks = [(file, position) for file in files for position in positions(file, total)]
        with ProcessPoolExecutor(options.jobs, initializer=quiet) as pool:
            for number, result in enumerate([pool.submit(compare, task) for task in tasks], 1):
                try:
                    counts, differences = result.result()
                except Exception as error:
                    # The system ended the worker, for one: the rest is then not compared either.
                    counts, differences = not_compared(error)
                total += counts
                total["differences"] += len(differences)
                differing += bool(differences)
                for difference in differences[:max(0, SHOWN - shown)]:
                    print(f"workbook {number}: {difference}")
                shown += len(differences)
                if number % 100 == 0:
                    print(f"{number} of {len(tasks)} workbooks, {total['differences']} differences", file=sys.stderr)
    for name in LEFT:
        total[name] += 0
    for name, count in sorted(total.items()):
        print(f"{name}: {count}")
    print(f"workbooks that differ or were not compared: {differing}")
    unread = any(count for name, count in total.items() if name.endswith("cannot be read"))
    return 1 if differing or unread or not tasks else 0


if __name__ == "__main__":
    try:
        code = main()
    except Exception as error:
        code = f"stopped: {type(error).__name__}"
    raise SystemExit(code)
