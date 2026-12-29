"""Case package format compatibility evidence against an earlier program version.

Not part of CI. The commands extract the given git revision into a temporary
directory and run its own code there, with synthetic data only:

  fixtures <ref> <dir>   Write format 6, 8 and 9 packages made by that
                         revision's exporter (an ordinary table import, a
                         same-pair decision, a same-side decision).
  database <ref> <zip>   Write the data folder (database and originals) that
                         revision leaves: one case with an account under two
                         names, and the user's marks, canvas and photo on it.
  old-reader <ref> <pkg> Report how that revision answers a package, such as
                         a format 10 package of this branch.

The repository's tests/fixtures/packages were written by
`python scripts/package_format_compat.py fixtures 0fde171 tests/fixtures/packages`.
tests/fixtures/data-0.1.17.zip was written by
`python scripts/package_format_compat.py database v0.1.17 tests/fixtures/data-0.1.17.zip`.
The packages are named *.package.zip because *.fundcase is ignored as private
runtime state.
"""
import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATHS = ("app", "tests", "scripts", "static", "contracts", "pyproject.toml")

FIXTURE_TEST = '''
import os
from pathlib import Path

from test_automatic_table_import import preview
from test_feedback_import_api import complete
from test_mirror_pending_groups import decide, pending, setup
from test_same_side_pending import _judged_list

OUT = Path(os.environ["FUNDS_TRACE_FIXTURE_OUT"])
TABLE = ("交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,币种,余额,摘要\\n"
         "2024-01-05 09:00:00,SYN-0001,张三,SYN-0002,李四,收,100.00,CNY,1100.00,转账\\n"
         "2024-01-06 09:00:00,SYN-0001,张三,SYN-0003,王五,付,20.00,CNY,1080.00,转账\\n").encode()


def test_write_format_fixtures(client, make_case):
    case = make_case("Synthetic format 6")
    assert complete(client, case, preview(client, case, TABLE))["stage"] == "done"
    (OUT / "format6.package.zip").write_bytes(client.get(f"/api/cases/{case}/export").content)
    case, _ = setup(client, make_case, "Synthetic format 8", ["2026-01-02 10:00:00"], ["2026-01-02 10:10:00"])
    [group] = pending(client, case)["mirror_pending"]
    assert decide(client, case, group, "separate").status_code == 200
    (OUT / "format8.package.zip").write_bytes(client.get(f"/api/cases/{case}/export").content)
    case = _judged_list(client, make_case)
    (OUT / "format9.package.zip").write_bytes(client.get(f"/api/cases/{case}/export").content)
'''

DATABASE_TEST = '''
import io
import os
import zipfile

from test_folder_evidence import accepted, table, transaction

OWN, LEFT, RIGHT = "6222000000000018", "6222000000000026", "6222000000000034"


def test_write_database_fixture(client, database, make_case):
    from PIL import Image

    case = make_case("Synthetic case of an earlier version")
    row = lambda day, own, other, amount, way="出", **more: transaction(**{
        "交易卡号": "", "交易账号": own, "交易对手账卡号": other, "交易时间": f"2024-01-{day:02} 10:00:00",
        "交易金额": amount, "收付标志": way, "交易流水号": f"SYN-{own[-2:]}-{day}", **more})
    # One account asked for at two banks' names, and the book of a counterparty that states the same payment.
    accepted(client, case, [("a.csv", table("transaction", [row(2, OWN, LEFT, "100.01"), row(3, OWN, LEFT, "7.00")]))],
             scope_bank="Synthetic bank")
    accepted(client, case, [("b.csv", table("transaction", [row(4, OWN, RIGHT, "50.00"), row(5, OWN, RIGHT, "8.00")]))],
             scope_bank="Synthetic bank branch")
    accepted(client, case, [("c.csv", table("transaction", [row(2, LEFT, OWN, "100.01", "进"), row(6, LEFT, RIGHT, "30.00")]))],
             scope_bank="Other synthetic bank")
    own = [item["entity_id"] for item in database.q_raw(
        """select distinct r.entity_id from resolved_endpoints r join flows f on f.case_id=r.case_id and f.id=r.flow_id
        where r.case_id=? and r.role='self' and f.self_account=? order by 1""", [case, OWN])]
    assert len(own) == 2, own
    done = lambda response: response.raise_for_status().json()
    for node in own:
        done(client.post("/api/main-accounts", json={"case_id": case, "account": node, "name": "SYN main"}))
    done(client.post("/api/account-ids/set", json={"case_id": case, "account": own[0], "id_no": "11010519491231002X"}))
    done(client.post("/api/focus-nodes/set", json={"case_id": case, "account": own[1], "on": True}))
    picture = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(picture, "PNG")
    done(client.post("/api/account-photos/set", data={"case_id": str(case), "account": own[0]},
                     files={"file": ("SYN.png", picture.getvalue(), "image/png")}))
    flows = [item["id"] for item in database.q_raw("select id from effective_visible_flows where case_id=? order by id", [case])]
    done(client.post("/api/track", json={"case_id": case, "canvas_id": 0, "flow_ids": flows}))
    done(client.post("/api/canvases/save", json={"case_id": case, "name": "SYN canvas", "snapshot": {"note": "SYN note"}}))
    with database._lock:
        database._con.execute("checkpoint")
        database._con.close()
        database._con = None
    with zipfile.ZipFile(os.environ["FUNDS_TRACE_FIXTURE_OUT"], "w", zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        for path in sorted(database.DATA_DIR.rglob("*")):
            if path.is_file():
                out.write(path, path.relative_to(database.DATA_DIR).as_posix())
'''

READER = '''
import sys
from app import case_packages
try:
    case_packages._validate_package(open(sys.argv[1], "rb").read(), __import__("pathlib").Path(sys.argv[2]))
    print("accepted")
except Exception as error:
    print(type(error).__name__ + ":", getattr(error, "detail", error))
'''


def extract(ref, directory):
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", ref, *PATHS], check=True, capture_output=True).stdout
    subprocess.run(["tar", "-x", "-C", str(directory)], input=archive, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    fixtures = commands.add_parser("fixtures")
    fixtures.add_argument("ref")
    fixtures.add_argument("out", type=Path)
    folder = commands.add_parser("database")
    folder.add_argument("ref")
    folder.add_argument("out", type=Path)
    reader = commands.add_parser("old-reader")
    reader.add_argument("ref")
    reader.add_argument("package", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="funds-trace-compat-") as temporary:
        tree = Path(temporary) / "tree"
        tree.mkdir()
        extract(args.ref, tree)
        env = {**os.environ, "FUND_DATA_DIR": str(Path(temporary) / "data")}
        if args.command in ("fixtures", "database"):
            if args.command == "fixtures":
                args.out.mkdir(parents=True, exist_ok=True)
            (tree / "tests" / "test_compat_fixture_writer.py").write_text(
                FIXTURE_TEST if args.command == "fixtures" else DATABASE_TEST, encoding="utf-8")
            env["FUNDS_TRACE_FIXTURE_OUT"] = str(args.out.resolve())
            return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "scripts.test",
                                   "-o", "tmp_path_retention_policy=none", "tests/test_compat_fixture_writer.py"],
                                  cwd=tree, env=env).returncode
        (Path(temporary) / "check").mkdir()
        return subprocess.run([sys.executable, "-c", READER, str(args.package.resolve()), str(Path(temporary) / "check")],
                              cwd=tree, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
