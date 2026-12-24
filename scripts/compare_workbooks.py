"""Read workbooks with openpyxl and with the Rust module (native/) and count the cells that differ.

    FUNDS_TRACE_NATIVE=1 .venv/bin/python scripts/compare_workbooks.py FOLDER_OR_FILE ...

Workbooks are found by content, inside ZIP archives too. Nothing is written or imported. The output
holds counts, and for a difference the running number of the workbook, its sheet, the cell position
and the two types: no path, name or value.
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
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MEMBER_LIMIT = 300 * 1024 * 1024
SHOWN = 50


def workbooks(source, depth=0):
    """Positions of the workbooks in a file: () for the file itself, else the member indexes that lead to one."""
    try:
        with zipfile.ZipFile(source) as archive:
            members = archive.infolist()
            if any(member.filename == "[Content_Types].xml" for member in members):
                if any(member.filename.startswith("xl/") for member in members):
                    yield ()
                return
            for index, member in enumerate(members):
                if depth < 3 and not member.is_dir() and member.file_size <= MEMBER_LIMIT and not member.flag_bits & 1:
                    with archive.open(member) as part:
                        if part.read(4) != b"PK\3\4":
                            continue
                    for inner in workbooks(io.BytesIO(archive.read(member)), depth + 1):
                        yield index, *inner
    except (zipfile.BadZipFile, OSError, NotImplementedError, RuntimeError, EOFError):
        return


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


def compare(task):
    path, position = task
    from app import table_import, xlsx_cells
    rust, by_rust = xlsx_cells._native, xlsx_cells._rows
    counts, differences = Counter(workbooks=1), []

    def counted(*arguments):
        counts["sheets tried by Rust"] += 1
        yield from by_rust(*arguments)
        counts["sheets read by Rust"] += 1

    def read(module, label):
        xlsx_cells._native = module
        start = time.perf_counter()
        try:
            return table_import._excel(raw, ".xlsx", mark_errors=True)
        except table_import.TableImportError as error:
            return str(error)
        finally:
            counts[f"milliseconds {label}"] += round((time.perf_counter() - start) * 1000)

    xlsx_cells._rows = counted
    try:
        raw = content(path, position)
        expected, found = read(None, "openpyxl"), read(rust, "Rust")
    finally:
        xlsx_cells._native, xlsx_cells._rows = rust, by_rust
    if isinstance(expected, str) or isinstance(found, str):
        counts["workbooks refused"] += 1
        if expected != found:
            differences.append("refused by one side only" if type(expected) is not type(found) else "refused for another reason")
        return counts, differences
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
        files = [file for path in options.paths for file in (sorted(path.rglob("*")) if path.is_dir() else [path]) if file.is_file()]
        tasks = [(file, position) for file in files for position in workbooks(file)]
        total, differing, shown = Counter(files=len(files)), 0, 0
        with ProcessPoolExecutor(options.jobs) as pool:
            for number, (counts, differences) in enumerate(pool.map(compare, tasks), 1):
                total += counts
                total["differences"] += len(differences)
                differing += bool(differences)
                for difference in differences[:max(0, SHOWN - shown)]:
                    print(f"workbook {number}: {difference}")
                shown += len(differences)
                if number % 100 == 0:
                    print(f"{number} of {len(tasks)} workbooks, {total['differences']} differences", file=sys.stderr)
    for name, count in sorted(total.items()):
        print(f"{name}: {count}")
    print(f"workbooks that differ: {differing}")
    return 1 if differing or not tasks else 0


if __name__ == "__main__":
    raise SystemExit(main())
