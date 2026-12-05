"""Case package format compatibility evidence against an earlier program version.

Not part of CI. Both commands extract the given git revision into a temporary
directory and run its own code there, with synthetic data only:

  fixtures <ref> <dir>   Write format 6, 8 and 9 packages made by that
                         revision's exporter (an ordinary table import, a
                         same-pair decision, a same-side decision).
  old-reader <ref> <pkg> Report how that revision answers a package, such as
                         a format 10 package of this branch.

The repository's tests/fixtures/packages were written by
`python scripts/package_format_compat.py fixtures 0fde171 tests/fixtures/packages`.
They are named *.package.zip because *.fundcase is ignored as private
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
    reader = commands.add_parser("old-reader")
    reader.add_argument("ref")
    reader.add_argument("package", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="funds-trace-compat-") as temporary:
        tree = Path(temporary) / "tree"
        tree.mkdir()
        extract(args.ref, tree)
        env = {**os.environ, "FUND_DATA_DIR": str(Path(temporary) / "data")}
        if args.command == "fixtures":
            args.out.mkdir(parents=True, exist_ok=True)
            (tree / "tests" / "test_compat_fixture_writer.py").write_text(FIXTURE_TEST, encoding="utf-8")
            env["FUNDS_TRACE_FIXTURE_OUT"] = str(args.out.resolve())
            return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "scripts.test",
                                   "-o", "tmp_path_retention_policy=none", "tests/test_compat_fixture_writer.py"],
                                  cwd=tree, env=env).returncode
        (Path(temporary) / "check").mkdir()
        return subprocess.run([sys.executable, "-c", READER, str(args.package.resolve()), str(Path(temporary) / "check")],
                              cwd=tree, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
