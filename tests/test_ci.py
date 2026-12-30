"""Dependency-free regressions for CI planning and its required result gate."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import ci, test as regression


GROUPS = ("python", "react", "desktop")
ROOT = Path(__file__).resolve().parents[1]
DIGEST = "0" * 64
TOTAL = 2 * ci.PYTHON_SHARDS  # Two tests on every shard.
DEALT = ",".join(["2"] * ci.PYTHON_SHARDS)


def flags(*groups):
    return {group: "true" if group in groups else "false" for group in GROUPS}


def shard_outputs(total=TOTAL, digest=DIGEST):
    counts = [total // ci.PYTHON_SHARDS + (shard < total % ci.PYTHON_SHARDS)
              for shard in range(ci.PYTHON_SHARDS)]
    dealt = ",".join(map(str, counts))
    return {f"shard_{shard}": f"{digest} {shard} {count} {dealt} {total}" for shard, count in enumerate(counts, 1)}


def needs_for(*groups):
    outputs = {**flags(*groups), "full": "true"}
    needs = {
        "plan": {"result": "success", "outputs": outputs},
        **{
            group: {"result": "success" if group in groups else "skipped"}
            for group in GROUPS
        },
        "affected": {"result": "skipped"},
        "upgrade": {"result": "success" if "python" in groups else "skipped"},
    }
    if "python" in groups:
        needs["python"]["outputs"] = shard_outputs()
    return needs


class ShardTests(unittest.TestCase):
    def setUp(self):
        # On CI this file runs inside a worker process; each case names the worker it plays.
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop("PYTEST_XDIST_WORKER", None)

    def deal(self, items, shard, report=None, name=None, directory=None, shards=regression.PYTHON_SHARDS, whole=None):
        retained, deselected = list(items), []
        options = {"--ci-shard": shard, "--ci-shard-report": report, "--ci-pass": name,
                   "--ci-pass-dir": directory, "--ci-shards": shards, "--ci-whole": whole}
        config = SimpleNamespace(getoption=options.get,
            hook=SimpleNamespace(pytest_deselected=lambda items: deselected.extend(items)))
        regression.pytest_collection_modifyitems(config, retained)
        kept = set(map(id, retained))
        self.assertEqual(list(map(id, deselected)), [id(item) for item in items if id(item) not in kept])
        return retained

    def test_every_collected_test_runs_on_exactly_one_shard_in_collection_order(self):
        # A slow test's parametrizations sort together and must not share a shard.
        slow = [f"tests/test_b.py::test_slow[{seed}]" for seed in range(regression.PYTHON_SHARDS)]
        names = ["tests/test_c.py::test_last", *slow, "tests/test_a.py::test_first",
                 *(f"tests/test_a.py::test_case[{index}]" for index in range(30)),
                 "tests/test_a.py::test_first"]  # Duplicate IDs keep both items.
        items = [SimpleNamespace(nodeid=name) for name in names]
        self.assertEqual(self.deal(items, None), items)
        shards = [self.deal(items, shard) for shard in range(1, regression.PYTHON_SHARDS + 1)]
        dealt = [item for shard in shards for item in shard]
        self.assertEqual(sorted(map(id, dealt)), sorted(map(id, items)))
        for shard in shards:
            kept = set(map(id, shard))
            self.assertEqual(list(map(id, shard)), [id(item) for item in items if id(item) in kept])
            self.assertEqual(sum(item.nodeid in slow for item in shard), 1)

    def test_a_smaller_run_is_dealt_whole_to_its_own_number_of_machines(self):
        items = [SimpleNamespace(nodeid=f"tests/test_a.py::test_case[{index}]") for index in range(9)]
        parts = [self.deal(items, part, shards=4) for part in range(1, 5)]
        self.assertEqual([len(part) for part in parts], [3, 2, 2, 2])
        self.assertEqual(sorted(id(item) for part in parts for item in part), sorted(map(id, items)))
        with self.assertRaisesRegex(ValueError, "shard 5 does not exist among 4"):
            self.deal(items, 5, shards=4)
        workflow = (ROOT / ".github/workflows/pull-request.yml").read_text(encoding="utf-8")
        [matrix] = re.findall(r"^ +part: \[([0-9, ]+)\]$", workflow, re.MULTILINE)
        numbers = [int(number) for number in matrix.split(",")]
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))
        # Dealt to another number than the machines there are, tests would be lost without a failure.
        affected = workflow.split("\n  affected:\n", 1)[1].split("\n  upgrade:\n", 1)[0]
        self.assertIn("PART: ${{ matrix.part }}\n          PARTS: ${{ strategy.job-total }}\n", affected)
        self.assertIn('--ci-shard "$PART" --ci-shards "$PARTS" --ci-whole "$RUNNER_TEMP/tests"\n', affected)
        self.assertEqual(re.findall(r"^ +if: matrix.*$", affected, re.MULTILINE), ["        if: matrix.part == 1"])

    def test_each_shard_reports_the_same_collection_and_its_own_count(self):
        items = [SimpleNamespace(nodeid=f"tests/test_\u5408\u6210.py::test_case[{index}]") for index in range(25)]
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-shard-") as temporary:
            reports = {}
            for shard in range(1, regression.PYTHON_SHARDS + 1):
                path = Path(temporary) / f"shard-{shard}"
                selected = self.deal(items, shard, str(path))
                reports[f"shard_{shard}"] = path.read_text(encoding="ascii").strip()
                counts = ",".join(["1"] * 25 + ["0"] * (regression.PYTHON_SHARDS - 25))
                self.assertEqual(reports[f"shard_{shard}"].split()[1:], [str(shard), str(len(selected)), counts, "25"])
        ci.check_python_shards(reports)
        digest = lambda items, owner: regression.shard_report(items, 1, [], owner, 2).split()[0]
        owner = [1, 2] * 12 + [1]
        self.assertNotEqual(digest(items[1:] + items[:1], owner), digest(items, owner))
        self.assertNotEqual(digest(items, owner[1:] + owner[:1]), digest(items, owner))

    def test_tests_are_dealt_by_measured_time_and_none_is_lost(self):
        nodeids = [f"tests/test_a.py::test_case[{index}]" for index in range(200)] + ["tests/test_validation_guard.py::test_b"]
        seconds = [float(1 + index * index % 97) for index in range(200)] + [60.0]
        owner = regression.deal(nodeids, seconds, 7)
        self.assertEqual(owner, regression.deal(nodeids, seconds, 7))
        self.assertEqual((len(owner), set(owner)), (201, set(range(1, 8))))
        load = [sum(value for value, machine in zip(seconds, owner) if machine == shard) for shard in range(1, 8)]
        # The last test runs alone and keeps all workers of its machine busy.
        load[owner[-1] - 1] += 60.0 * (regression.WORKERS - 1)
        self.assertLess(max(load) - min(load), 5)
        # Without any times, or with none at all, every test still has exactly one machine.
        self.assertEqual(regression.expected_seconds(nodeids[:2], "tests/no-such-file.json"), [5.0, 5.0])
        self.assertEqual(sorted(regression.deal(nodeids, [0.0] * 201, 7)).count(1), 29)

    def test_the_recorded_times_are_read_by_function_then_by_file(self):
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-times-") as temporary:
            path = Path(temporary) / "durations.json"
            path.write_text(json.dumps({"files": {"tests/test_a.py": 2.5}, "functions": {
                regression.function_key("tests/test_a.py::test_slow"): 40}}), encoding="ascii")
            self.assertEqual(regression.expected_seconds(
                ["tests/test_a.py::test_slow[one[two]]", "tests/test_a.py::test_other", "tests/test_b.py::test_c"], path),
                [40.0, 2.5, regression.UNKNOWN_SECONDS])
        known = json.loads(regression.DURATIONS.read_text(encoding="ascii"))
        self.assertEqual(set(known), {"files", "functions"})
        self.assertTrue(known["files"] and known["functions"])
        self.assertTrue(all(value >= 0 for group in known.values() for value in group.values()))

    def test_an_own_check_runs_named_files_whole_and_some_tests_of_every_other_file(self):
        nodeids = [f"tests/test_{name}.py::test_case[{index}]" for name in "abc" for index in range(12)]
        seconds = [4.0] * 24 + [100.0] * 12
        chosen = regression.sample(nodeids, seconds, {"tests/test_a.py"})
        count = lambda name: sum(nodeids[index].startswith(f"tests/test_{name}.py") for index in chosen)
        self.assertEqual((count("a"), count("b"), count("c")), (12, 3, 1))
        # The choice does not depend on what else is collected or in which order.
        other = regression.sample(nodeids[:11:-1], [100.0] * 12 + [4.0] * 12, set())
        self.assertEqual({nodeids[:11:-1][index] for index in other},
                         {nodeids[index] for index in chosen if index >= 12})
        items = [SimpleNamespace(nodeid=nodeid) for nodeid in nodeids]
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-whole-") as temporary:
            whole = Path(temporary) / "tests"
            whole.write_text("tests/test_a.py\n\n", encoding="utf-8")
            parts = [self.deal(items, part, shards=4, whole=str(whole)) for part in range(1, 5)]
        ran = [item.nodeid for part in parts for item in part]
        self.assertEqual(len(ran), len(set(ran)))
        self.assertTrue(set(nodeids[:12]) <= set(ran))
        self.assertEqual({nodeid.split("::")[0] for nodeid in ran}, {f"tests/test_{name}.py" for name in "abc"})
        # The full run never samples.
        workflow = (ROOT / ".github/workflows/pull-request.yml").read_text(encoding="utf-8")
        self.assertNotIn("--ci-whole", workflow.split("\n  python:\n", 1)[1].split("\n  affected:\n", 1)[0])

    def test_only_the_tests_that_run_together_use_the_other_allocator(self):
        calls = []
        def call(command, cwd, env):
            calls.append((next(part for part in command if part.startswith("--ci-pass=")), env.get("LD_PRELOAD")))
            return 1
        with patch.dict(os.environ, {"CI_ALLOCATOR": "/synthetic/allocator.so"}), \
                patch.object(regression.subprocess, "call", side_effect=call):
            os.environ.pop("LD_PRELOAD", None)
            self.assertEqual(regression.main(["--ci-workers", "3"]), 1)
        self.assertEqual(calls, [("--ci-pass=together", "/synthetic/allocator.so"), ("--ci-pass=alone", None)])

    def passes(self, items, shard, directory, finished=lambda name, count: count):
        ran = []
        for name in regression.PASSES:
            selected = self.deal(items, shard, name=name, directory=directory)
            for worker in ("gw0", "gw1") if name == "together" else ("main",):
                with patch.dict(os.environ, {"PYTEST_XDIST_WORKER": worker}):
                    self.assertEqual(self.deal(items, shard, name=name, directory=directory), selected)
            (Path(directory) / f"{name}.finished").write_text(str(finished(name, len(selected))))
            ran.append(selected)
        return ran

    def test_the_two_passes_split_every_shard_without_loss_or_repeat(self):
        items = [SimpleNamespace(nodeid=f"{path}::test_case[{index}]") for index in range(60)
                 for path in ("tests/test_a.py", "tests/test_validation_guard.py")]
        for shard in (None, 1, regression.PYTHON_SHARDS):
            with self.subTest(shard=shard), tempfile.TemporaryDirectory(prefix="funds-trace-ci-pass-") as temporary:
                together, alone = self.passes(items, shard, temporary)
                self.assertEqual({item.nodeid.split("::")[0] for item in together}, {"tests/test_a.py"})
                self.assertEqual({item.nodeid.split("::")[0] for item in alone}, {"tests/test_validation_guard.py"})
                self.assertEqual(sorted(map(id, together + alone)), sorted(map(id, self.deal(items, shard))))
                self.assertEqual(regression.check_passes(temporary), len(together) + len(alone))

    def test_a_lost_test_or_a_process_with_another_collection_fails_the_run(self):
        items = [SimpleNamespace(nodeid=f"tests/test_a.py::test_case[{index}]") for index in range(9)]
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-pass-") as temporary:
            self.passes(items, None, temporary, lambda name, count: count - (name == "together"))
            with self.assertRaisesRegex(ValueError, "finished 8 of 9"):
                regression.check_passes(temporary)
            self.passes(items, None, temporary)
            with patch.dict(os.environ, {"PYTEST_XDIST_WORKER": "gw1"}):
                self.deal(items[1:], None, name="together", directory=temporary)
            with self.assertRaisesRegex(ValueError, "did not collect the same tests"):
                regression.check_passes(temporary)

    def test_the_two_passes_must_have_collected_the_same_ids(self):
        items = [SimpleNamespace(nodeid=f"tests/test_a.py::test_case[{index}]") for index in range(9)]
        renamed = [*items[1:], SimpleNamespace(nodeid="tests/test_a.py::test_case[other]")]
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-pass-") as temporary:
            self.passes(items, None, temporary)
            self.deal(renamed, None, name="alone", directory=temporary)
            with self.assertRaisesRegex(ValueError, "two passes"):
                regression.check_passes(temporary)

    def test_both_passes_run_and_any_failure_is_kept(self):
        for codes, accounted, expected in (((0, 0), 3, 0), ((0, 5), 3, 0), ((1, 0), 3, 1), ((0, 2), 3, 2),
                                           ((5, 5), 0, 5)):
            calls = []
            with self.subTest(codes=codes), patch.object(regression, "check_passes", return_value=accounted), \
                    redirect_stdout(io.StringIO()):
                left = list(codes)
                run = lambda extra: (calls.append(extra), left.pop(0))[1]
                self.assertEqual(regression.run_passes(run, 4, "synthetic"), expected)
            limit = ["-o", f"faulthandler_timeout={regression.HANGS_AFTER_SECONDS}"]
            self.assertEqual(calls[0][:8], [*limit, "-o", "faulthandler_exit_on_timeout=true", "-n", "4", "--dist", "worksteal"])
            self.assertEqual(calls[1], [*limit, "--ci-pass=alone", "--ci-pass-dir=synthetic"])
        with redirect_stderr(io.StringIO()), tempfile.TemporaryDirectory(prefix="funds-trace-ci-pass-") as temporary:
            self.assertEqual(regression.run_passes(lambda extra: 0, 4, temporary), 1)

    @unittest.skipUnless(importlib.util.find_spec("xdist"), "needs requirements-ci.lock")
    def test_a_test_that_hangs_shows_its_place_fails_and_takes_no_other_with_it(self):
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-hang-") as temporary, \
                patch.object(regression, "HANGS_AFTER_SECONDS", 3), patch.object(regression, "PASSES", ("together",)):
            (Path(temporary) / "test_a.py").write_text(
                "import threading\nimport pytest\n\n\ndef waits_for_ever():\n    threading.Event().wait()\n\n\n"
                "def test_hangs():\n    waits_for_ever()\n\n\n"
                "@pytest.mark.parametrize('at', range(12))\ndef test_ends(at):\n    pass\n", encoding="utf-8")
            done = []

            def run(extra):
                options = [part for part in extra if not part.startswith("--ci-pass")]
                done.append(subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", f"--rootdir={temporary}",
                                            "-c", os.devnull, *options, temporary], capture_output=True, text=True, cwd=temporary, timeout=120))
                return done[-1].returncode
            self.assertEqual(regression.run_passes(run, 2, temporary), 1)
        said = done[0].stdout + done[0].stderr
        self.assertIn("in waits_for_ever", said)
        self.assertRegex(said, "FAILED.*test_hangs")
        self.assertIn("1 failed, 12 passed", said)

    def test_ids_from_another_root_are_refused(self):
        # Such IDs match no entry of ALONE, so timed tests would run beside others.
        items = [SimpleNamespace(nodeid="../../tmp/passes/tests/test_a.py::test_case")]
        with self.assertRaisesRegex(ValueError, "repository root"):
            self.deal(items, 1)

    def test_tests_that_run_alone_exist(self):
        self.assertEqual([path for path in regression.ALONE if not (ROOT / path).is_file()], [])

    def test_the_workflow_runs_and_collects_every_shard(self):
        workflow = (ROOT / ".github/workflows/pull-request.yml").read_text(encoding="utf-8")
        numbers = list(range(1, ci.PYTHON_SHARDS + 1))
        self.assertEqual(regression.PYTHON_SHARDS, ci.PYTHON_SHARDS)
        [matrix] = re.findall(r"^ +shard: \[([0-9, ]+)\]$", workflow, re.MULTILINE)
        self.assertEqual([int(number) for number in matrix.split(",")], numbers)
        self.assertEqual(re.findall(r"^ +shard_([0-9]+): \$\{\{ steps\.complete\.outputs\.shard_\1 \}\}$",
                                    workflow, re.MULTILINE), [str(number) for number in numbers])


class ClassificationTests(unittest.TestCase):
    def test_explanatory_documents_and_document_media_need_no_business_checks(self):
        paths = [
            "README.md", "CONTRIBUTING.md", "app/README.md",
            ".github/pull_request_template.md", "docs/source-boundaries.md",
            "docs/examples/SKILL.md", "docs/skills/example.md", "app/not.agents/skills/a/SKILL.md",
            "docs/examples/resources/review-skills/demo/SKILL.md",
            "docs/brand/logo.svg", "docs/showcase/demo.mp4",
            "docs/brand/font.woff2", "docs/brand/licenses/NotoSansSC-OFL.txt",
        ]
        self.assertEqual(ci.classify(paths), flags())
        self.assertEqual(ci.classify([]), flags())

    def test_source_boundaries_select_the_expected_groups(self):
        cases = {
            "app/importer.py": flags("python"),
            # The React build bundles static files; desktop tests run static scripts.
            "static/graph-view.js": flags(*GROUPS),
            "static/vendor/G6-LICENSE": flags(*GROUPS),
            "frontend/knowledge/citation.mjs": flags("react", "desktop"),
            # Packaged with the installer and read by tests/test_desktop_resources.py and desktop/tests.
            "LICENSE": flags("python", "desktop"),
            "THIRD_PARTY_NOTICES.md": flags("python", "desktop"),
            "docs/licensing.en.md": flags("python", "desktop"),
            "tests/test_cases.py": flags("python"),
            "benchmarks/runner.py": flags("python"),
            "run.py": flags("python"),
            "run.bat": flags("python"),
            "scripts/cleanup_imports.py": flags("python"),
            "frontend/src/App.tsx": flags("react"),
            "frontend/package-lock.json": flags("react"),
            "contracts/openapi-v1.json": flags("python", "react"),
            "app/api/models.py": flags("python", "react"),
            "scripts/export_api_contract.py": flags("python", "react"),
            "desktop/main.cjs": flags("python", "desktop"),
            "desktop/package-lock.json": flags("python", "desktop"),
            "desktop_backend.py": flags("python", "desktop"),
            "desktop_synthetic.py": flags("python", "desktop"),
            "requirements-desktop.lock": flags("python", "desktop"),
            "scripts/build-windows.ps1": flags("python", "desktop"),
            "scripts/build_desktop_backend.py": flags("python", "desktop"),
            "scripts/test-windows-installer.ps1": flags("python", "desktop"),
        }
        for path, expected in cases.items():
            with self.subTest(path=path):
                self.assertEqual(ci.classify([path]), expected)
        self.assertEqual(ci.classify(["app/db.py", "frontend/src/App.tsx"]), flags("python", "react"))

    def test_governance_shared_inputs_and_unknown_paths_fail_closed(self):
        paths = [
            "AGENTS.md", "CLAUDE.md", "docs/AGENTS.md", "frontend/CLAUDE.md",
            "AGENTS.override.md", "app/services/AGENTS.override.md",
            ".agents/skills/review/SKILL.md", "app/.agents/skills/review/SKILL.md",
            "frontend/.agents/skills/review/references/criteria.md",
            "resources/review-skills/trace-counterparty/SKILL.md",
            "resources/review-skills/new-procedure/unregistered.md",
            "docs/decision-acceptance.md",
            "requirements.txt", "requirements-dev.in", "requirements-dev.lock",
            "pyproject.toml", ".python-version", "scripts/test.py", "scripts/ci.py",
            ".github/workflows/ci.yml", ".gitignore", "new-module/logic.py",
            "docs/examples/verify.py", "docs/examples/result.json",
            "docs/examples/flows.csv", "docs/examples/flows.xlsx",
            "docs/brand/generate.py", "docs/brand/render.mjs", "docs/unknown.txt",
        ]
        for path in paths:
            with self.subTest(path=path):
                self.assertEqual(ci.classify([path]), flags(*GROUPS))


class GitDiffTests(unittest.TestCase):
    def git(self, root, *args):
        return subprocess.check_output([
            "git", "-c", "commit.gpgsign=false", "-c",
            f"core.hooksPath={root / 'no-hooks'}", *args,
        ], cwd=root).decode().strip()

    def test_renames_deletions_and_unusual_names_keep_both_sides(self):
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-") as temporary:
            root = Path(temporary)
            self.git(root, "init", "-q")
            self.git(root, "config", "user.name", "Synthetic CI Test")
            self.git(root, "config", "user.email", "synthetic@example.invalid")
            (root / "app").mkdir()
            (root / "frontend").mkdir()
            (root / "app" / "old.py").write_text("synthetic\n", encoding="utf-8")
            (root / "frontend" / "delete.ts").write_text("synthetic\n", encoding="utf-8")
            self.git(root, "add", ".")
            self.git(root, "commit", "-qm", "Synthetic base")
            base = self.git(root, "rev-parse", "HEAD")
            new_path = "docs/new name 合成.md"
            (root / "docs").mkdir()
            (root / "app" / "old.py").rename(root / new_path)
            (root / "frontend" / "delete.ts").unlink()
            self.git(root, "add", "-A")
            self.git(root, "commit", "-qm", "Synthetic rename and delete")
            head = self.git(root, "rev-parse", "HEAD")
            paths = ci.changed_paths(base, head, root)
            self.assertEqual(set(paths), {"app/old.py", "frontend/delete.ts", new_path})
            self.assertEqual(ci.classify(paths), flags("python", "react"))

    def test_nul_records_preserve_tabs_and_newlines_without_a_shell(self):
        root = Path("synthetic-repository")
        with patch.object(ci.subprocess, "run", return_value=subprocess.CompletedProcess(
            [], 0, stdout=b"app/tab\tname.py\0frontend/line\nname.ts\0",
        )) as run:
            self.assertEqual(ci.changed_paths("a" * 40, "b" * 40, root), [
                "app/tab\tname.py", "frontend/line\nname.ts",
            ])
        run.assert_called_once_with(
            ["git", "diff", "--name-only", "-z", "--no-renames", f"{'a' * 40}...{'b' * 40}"],
            cwd=root, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )

    def test_links_leaving_the_repository_are_found_and_stop_the_plan(self):
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-links-") as temporary:
            root = Path(temporary)
            self.git(root, "init", "-q")
            self.git(root, "config", "user.name", "Synthetic CI Test")
            self.git(root, "config", "user.email", "synthetic@example.invalid")
            self.git(root, "config", "core.symlinks", "true")
            (root / "docs").mkdir()
            (root / "docs" / "note.md").write_text("synthetic\n", encoding="utf-8")
            os.symlink("note.md", root / "docs" / "inside")
            os.symlink("../docs/note.md", root / "docs" / "up-and-back")
            self.git(root, "add", ".")
            self.git(root, "commit", "-qm", "Synthetic links inside")
            inside = self.git(root, "rev-parse", "HEAD")
            self.assertEqual(ci.outside_links(inside, root), [])
            os.symlink("/synthetic/shared/venv", root / ".venv")
            os.symlink("../../outside", root / "docs" / "escape")
            self.git(root, "add", "-f", ".venv", "docs/escape")
            self.git(root, "commit", "-qm", "Synthetic links outside")
            outside = self.git(root, "rev-parse", "HEAD")
            self.assertEqual(sorted(ci.outside_links(outside, root)), [".venv", "docs/escape"])
            with patch.object(ci.Path, "resolve", return_value=root / "scripts" / "ci.py"), \
                    redirect_stderr(io.StringIO()) as errors:
                self.assertEqual(ci.main(["plan", "--base", inside, "--head", outside, "--full", "false"]), 1)
            self.assertIn(".venv", errors.getvalue())

    def test_invalid_revisions_are_rejected_before_git(self):
        with patch.object(ci.subprocess, "run") as run:
            for invalid in ("HEAD", "a" * 39, "g" * 40, "a" * 40 + ";echo unsafe"):
                with self.subTest(revision=invalid):
                    with self.assertRaises(ValueError):
                        ci.changed_paths(invalid, "b" * 40, Path("."))
                    with self.assertRaises(ValueError):
                        ci.changed_paths("a" * 40, invalid, Path("."))
            run.assert_not_called()


class AffectedTests(unittest.TestCase):
    def git(self, root, *args):
        return subprocess.check_output(["git", "-c", "commit.gpgsign=false", "-c",
                                        f"core.hooksPath={root / 'no-hooks'}", *args], cwd=root).decode().strip()

    def test_an_own_check_compares_with_the_nearest_train_and_not_with_an_old_main(self):
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-base-") as temporary:
            root = Path(temporary)
            self.git(root, "init", "-q")
            self.git(root, "config", "user.name", "Synthetic CI Test")
            self.git(root, "config", "user.email", "synthetic@example.invalid")

            def commit(name):
                (root / name).write_text(name, encoding="utf-8")
                self.git(root, "add", ".")
                self.git(root, "commit", "-qm", name)
                return self.git(root, "rev-parse", "HEAD")

            def train(name, revision):
                self.git(root, "update-ref", f"refs/remotes/origin/train/{name}", revision)

            old_main = commit("main")
            commit("one")
            first = commit("two")
            head = commit("change")
            self.assertEqual(ci.nearest_base(old_main, head, root), old_main)
            train("1", first)
            self.assertEqual(ci.nearest_base(old_main, head, root), first)
            # The next train took the change in: it is still compared with what was there before it.
            self.git(root, "checkout", "-q", "-b", "next", first)
            commit("three")
            self.git(root, "merge", "-q", "--no-ff", "-m", "join", head)
            train("2", self.git(root, "rev-parse", "HEAD"))
            self.assertEqual(ci.nearest_base(old_main, head, root), first)
            # A PR that names the train itself keeps it, also when an older train exists.
            self.assertEqual(ci.nearest_base(first, head, root), first)
            # A train cut from before the PR's own base cannot widen the comparison.
            self.git(root, "checkout", "-q", "-b", "side", old_main)
            commit("other")
            train("3", self.git(root, "rev-parse", "HEAD"))
            self.assertEqual(ci.nearest_base(first, head, root), first)

    def test_a_train_begun_on_the_pull_request_hides_none_of_its_commits(self):
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-begun-") as temporary:
            root = Path(temporary)
            self.git(root, "init", "-q", "-b", "main")
            self.git(root, "config", "user.name", "Synthetic CI Test")
            self.git(root, "config", "user.email", "synthetic@example.invalid")

            def commit(name):
                (root / name).write_text(name, encoding="utf-8")
                self.git(root, "add", name)
                self.git(root, "commit", "-qm", name)
                return self.git(root, "rev-parse", "HEAD")

            main = commit("main")
            self.git(root, "checkout", "-q", "-b", "other")
            other = commit("other")
            self.git(root, "checkout", "-q", "-b", "pr", main)
            for name in ("a", "b", "c"):
                head = commit(name)
            train = "refs/remotes/origin/train/1"
            self.git(root, "update-ref", train, head)
            self.assertEqual(ci.nearest_base(main, head, root), main)
            # The same once that train has taken in other work.
            self.git(root, "checkout", "-q", "-b", "train", head)
            self.git(root, "merge", "-q", "--no-ff", "-m", "join", other)
            self.git(root, "update-ref", train, "HEAD")
            self.assertEqual(ci.nearest_base(main, head, root), main)
            self.assertEqual(ci.changed_paths(main, head, root), ["a", "b", "c"])

    def test_changed_tests_come_first_then_the_closest_to_each_source(self):
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-affected-") as temporary:
            root = Path(temporary)
            (root / "tests").mkdir()
            texts = {
                "test_ci.py": "importer", "test_changed.py": "", "test_importer_rows.py": "importer",
                "test_many.py": "importer " * 9, "test_some.py": "importer importer",
                "test_few.py": "importer", "test_other.py": "myimporter importer_v2",
                "test_view.py": "graph-view.js", "test_view_like.py": "big-graph-view.js",
            }
            for name, text in texts.items():
                (root / "tests" / name).write_text(text, encoding="utf-8")
            self.assertEqual(ci.affected_tests(
                ["app/importer.py", "tests/test_changed.py", "tests/test_deleted.py", "tests/test_ci.py",
                 "static/graph-view.js", "docs/importer.md"], root),
                ["tests/test_changed.py", "tests/test_importer_rows.py", "tests/test_view.py",
                 "tests/test_many.py", "tests/test_some.py"])
            self.assertEqual(ci.affected_tests(["docs/a.md", "scripts/test.py"], root), [])
            # A changed test file brings those that take helpers from it, not those that only name it.
            (root / "tests" / "test_borrows.py").write_text("from test_some import helper", encoding="utf-8")
            (root / "tests" / "test_names.py").write_text("# see test_some", encoding="utf-8")
            self.assertEqual(ci.affected_tests(["tests/test_some.py"], root), ["tests/test_some.py", "tests/test_borrows.py"])
            (root / "tests" / "test_desktop_resources.py").write_text("", encoding="utf-8")
            (root / "tests" / "test_layout.py").write_text("layout_harness.mjs rows.csv", encoding="utf-8")
            self.assertEqual(ci.affected_tests(["LICENSE", "tests/layout_harness.mjs", "tests/fixtures/rows.csv"], root),
                             ["tests/test_desktop_resources.py", "tests/test_layout.py"])
            for index in range(20):
                (root / "tests" / f"test_part{index}.py").write_text(f"part{index}", encoding="utf-8")
            self.assertEqual(len(ci.affected_tests([f"app/part{index}.py" for index in range(20)], root)),
                             ci.RELATED_LIMIT)


class GateTests(unittest.TestCase):
    def test_docs_only_and_every_required_group_combination_pass(self):
        for mask in range(8):
            groups = [group for index, group in enumerate(GROUPS) if mask & (1 << index)]
            with self.subTest(groups=groups):
                self.assertIs(ci.check_gate(needs_for(*groups)), True)

    def test_plan_failure_cancellation_and_skip_fail(self):
        for result in ("failure", "cancelled", "skipped", None):
            needs = needs_for()
            needs["plan"]["result"] = result
            with self.subTest(result=result):
                with self.assertRaises(ValueError):
                    ci.check_gate(needs)

    def test_required_failure_cancellation_and_skip_fail_for_each_group(self):
        for group in GROUPS:
            for result in ("failure", "cancelled", "skipped", None):
                needs = needs_for(group)
                needs[group]["result"] = result
                with self.subTest(group=group, result=result):
                    with self.assertRaises(ValueError):
                        ci.check_gate(needs)

    def test_python_requires_every_shard_to_run_its_share_of_one_collection(self):
        last = f"shard_{ci.PYTHON_SHARDS}"
        broken = {
            "missing": lambda outputs: outputs.pop("shard_2"),
            "extra": lambda outputs: outputs.update(shard_99=outputs["shard_1"]),
            "success only": lambda outputs: outputs.update(shard_2="success"),
            "empty": lambda outputs: outputs.update(shard_2=""),
            "not text": lambda outputs: outputs.update(shard_2=None),
            "other digest": lambda outputs: outputs.update(shard_2=f"{'1' * 64} 2 2 {DEALT} {TOTAL}"),
            "other total": lambda outputs: outputs.update(shard_2=f"{DIGEST} 2 2 {DEALT} {TOTAL + 1}"),
            "a test twice": lambda outputs: outputs.update(shard_2=f"{DIGEST} 2 3 {DEALT} {TOTAL}"),
            "a test missed": lambda outputs: outputs.update({last: f"{DIGEST} {ci.PYTHON_SHARDS} 1 {DEALT} {TOTAL}"}),
            # Two legs ran shard 1, with equal counts and sums; shard 3 never ran.
            "a shard run twice": lambda outputs: outputs.update(shard_3=outputs["shard_1"]),
            "shard counts swapped": lambda outputs: outputs.update(shard_1=f"{DIGEST} 1 1 {DEALT} {TOTAL}", **{
                last: f"{DIGEST} {ci.PYTHON_SHARDS} 3 {DEALT} {TOTAL}"}),
            "other deal": lambda outputs: outputs.update(shard_2=f"{DIGEST} 2 2 3,1{DEALT[3:]} {TOTAL}"),
            "tests dealt to nobody": lambda outputs: outputs.update({
                name: value[:-len(str(TOTAL))] + str(TOTAL + 1) for name, value in outputs.items()}),
            "one shard too few dealt": lambda outputs: outputs.update({
                name: value.replace(DEALT, DEALT[:-2]) for name, value in outputs.items()}),
            "upper-case digest": lambda outputs: outputs.update(shard_2=f"{'A' * 64} 2 2 {DEALT} {TOTAL}"),
            "trailing text": lambda outputs: outputs.update(shard_2=f"{DIGEST} 2 2 {DEALT} {TOTAL} extra"),
        }
        for name, change in broken.items():
            needs = needs_for("python")
            change(needs["python"]["outputs"])
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    ci.check_gate(needs)
        for outputs in (None, [], shard_outputs(total=0)):
            needs = needs_for("python")
            needs["python"]["outputs"] = outputs
            with self.subTest(outputs=outputs):
                with self.assertRaises(ValueError):
                    ci.check_gate(needs)
        ci.check_gate({**needs_for("python"), "python": {"result": "success", "outputs": shard_outputs(total=11424)}})

    def test_unrelated_group_must_be_skipped(self):
        for group in GROUPS:
            for result in ("success", "failure", "cancelled", None):
                needs = needs_for()
                needs[group]["result"] = result
                with self.subTest(group=group, result=result):
                    with self.assertRaises(ValueError):
                        ci.check_gate(needs)

    def test_missing_jobs_and_malformed_outputs_fail(self):
        invalid_needs = [None, [], {}, {**needs_for(), "extra": {"result": "success"}}]
        for group in ci.JOBS:
            needs = needs_for()
            del needs[group]
            invalid_needs.append(needs)
            needs = needs_for()
            needs[group] = "success"
            invalid_needs.append(needs)
        for output in (None, {}, {**flags(), "full": "true", "extra": "false"}, flags()):
            needs = needs_for()
            needs["plan"]["outputs"] = output
            invalid_needs.append(needs)
        for value in (True, False, None, 0, "True", "", "yes"):
            for key in ("python", "full"):
                needs = needs_for()
                needs["plan"]["outputs"][key] = value
                invalid_needs.append(needs)
        for needs in invalid_needs:
            with self.subTest(needs=needs):
                with self.assertRaises(ValueError):
                    ci.check_gate(needs)


class AwaitTrainTests(unittest.TestCase):
    """Without a full run, Python changes never report "PR required"; other changes are unaffected."""

    def light(self, *groups):
        needs = needs_for(*groups)
        needs["plan"]["outputs"]["full"] = "false"
        if "python" in groups:
            needs["python"] = {"result": "skipped"}
            needs["affected"] = {"result": "success"}
        return needs

    def gate(self, needs, name, base="main"):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {"CI_NEEDS": json.dumps(needs)}), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            return ci.main(["gate", "--check-name", name, "--base-ref", base]), stdout.getvalue(), stderr.getvalue()

    def test_python_change_without_full_run_passes_its_own_checks_but_not_the_required_one(self):
        for others in ((), ("react",), ("desktop",), ("react", "desktop")):
            with self.subTest(others=others):
                needs = self.light("python", *others)
                self.assertIs(ci.check_gate(needs), False)
                self.assertEqual(self.gate(needs, "PR required")[0], 1)
                code, output, _ = self.gate(needs, self.waiting_name())
                self.assertEqual(code, 0)
                self.assertTrue(output.startswith("::notice title=Full run pending::"))

    def test_a_result_that_opens_main_is_reported_only_as_the_required_check(self):
        for needs in (needs_for("python"), needs_for("react"), self.light("react"), self.light()):
            self.assertEqual(self.gate(needs, "PR required")[0], 0)
            self.assertEqual(self.gate(needs, self.waiting_name())[0], 1)

    def test_a_pr_into_a_train_branch_never_reports_the_required_check(self):
        for needs in (needs_for("python"), self.light("python"), needs_for("react"), self.light("desktop"), self.light()):
            self.assertEqual(self.gate(needs, "PR required", "train/113-next")[0], 1)
            code, output, _ = self.gate(needs, self.waiting_name(), "train/113-next")
            self.assertEqual(code, 0)
            self.assertIn("it may join the train branch once its review passed", output)
        broken = self.light("python")
        broken["affected"]["result"] = "failure"
        self.assertEqual(self.gate(broken, self.waiting_name(), "train/113-next")[0], 1)

    def test_every_light_job_must_succeed_while_waiting(self):
        for job in ("affected", "upgrade", "react", "desktop"):
            for result in ("failure", "cancelled", "skipped", None):
                needs = self.light("python", "react", "desktop")
                needs[job]["result"] = result
                with self.subTest(job=job, result=result), self.assertRaises(ValueError):
                    ci.check_gate(needs)

    def test_the_prior_library_check_is_required_with_and_without_the_full_run(self):
        for needs in (needs_for("python"), self.light("python")):
            for result in ("failure", "cancelled", "skipped", None):
                needs["upgrade"]["result"] = result
                with self.subTest(result=result), self.assertRaisesRegex(ValueError, "upgrade must be success"):
                    ci.check_gate(needs)

    def test_the_affected_job_never_stands_in_for_the_full_run(self):
        full = needs_for("python")
        full["affected"] = {"result": "success"}
        without = {**needs_for("python"), "python": {"result": "skipped"}, "affected": {"result": "success"}}
        # A Python job that somehow ran is rejected rather than taken as the full run.
        ran = {**self.light("python"), "python": {"result": "success", "outputs": shard_outputs()}}
        for needs in (full, without, ran):
            with self.assertRaises(ValueError):
                ci.check_gate(needs)

    def waiting_name(self):
        """The workflow's other name, with the exact condition under which it is used."""
        workflow = (ROOT / ".github/workflows/pull-request.yml").read_text(encoding="utf-8")
        names = re.findall(r"^ +(?:name|CHECK_NAME): \$\{\{ \(github\.base_ref != 'main' \|\| "
                           r"needs\.plan\.outputs\.python == 'true' && "
                           r"needs\.plan\.outputs\.full == 'false'\) && '([^']+)' \|\| 'PR required' \}\}$",
                           workflow, re.MULTILINE)
        self.assertEqual(len(names), 2)  # The job's name and the name the gate verifies.
        self.assertEqual(names[0], names[1])
        self.assertNotIn("PR required", names[0])
        return names[0]

    def test_changes_without_python_pass_either_way(self):
        for groups in ((), ("react",), ("desktop",), ("react", "desktop")):
            with self.subTest(groups=groups):
                ci.check_gate(self.light(*groups))
                ci.check_gate(needs_for(*groups))

    def test_workflow_runs_python_only_on_trains_or_full_ci(self):
        workflow = (ROOT / ".github/workflows/pull-request.yml").read_text(encoding="utf-8")
        for path in (ROOT / ".github/workflows").glob("*.yml"):
            text = path.read_text(encoding="utf-8")
            if "\n  pull_request:\n    branches:" in text:
                self.assertIn("\n  pull_request:\n    branches: [main, 'train/**']\n", text, path.name)
        self.assertIn("types: [opened, synchronize, reopened, labeled]", workflow)
        self.assertIn("FULL: ${{ github.base_ref == 'main' && (startsWith(github.head_ref, 'train/') || "
                      "contains(github.event.pull_request.labels.*.name, 'full-ci')) }}", workflow)
        self.assertIn('--full "$FULL"', workflow)
        self.assertIn("full: ${{ steps.plan.outputs.full }}", workflow)
        self.assertIn("if: needs.plan.outputs.python == 'true' && needs.plan.outputs.full == 'true'", workflow)
        self.assertIn("if: needs.plan.outputs.python == 'true' && needs.plan.outputs.full == 'false'", workflow)

    def test_parts_that_wait_for_a_train_are_never_dropped(self):
        workflows = ROOT / ".github/workflows"
        pull_request = (workflows / "pull-request.yml").read_text(encoding="utf-8")
        python, affected = pull_request.split("\n  python:\n", 1)[1].split("\n  upgrade:\n", 1)[0].split("\n  affected:\n", 1)
        self.assertNotIn("concurrency:", python)  # A train's own parts wait for nobody.
        imports = (workflows / "native.yml").read_text(encoding="utf-8").split("\n  imports:\n", 1)[1].split("\n  package:\n", 1)[0]
        for job in (affected, imports):
            [group, queue] = re.search(r"\n    concurrency:\n      group: (.+)\n      (.+)\n    \S", job).groups()
            # One line per part: with a common one, or without the queue, waiting parts would be cancelled.
            self.assertTrue(group.endswith("-${{ matrix.part }}"), group)
            self.assertTrue(queue.startswith("queue: max"), queue)
            self.assertNotIn("cancel-in-progress", job)
        self.assertIn("own-checks-${{ needs.plan.outputs.lane }}-", affected)
        self.assertIn("else lane=own-$GITHUB_RUN_ID; fi", pull_request)
        self.assertIn("startsWith(github.head_ref || github.ref_name, 'train/') && github.run_id || 'shared'", imports)

    def test_plan_rejects_a_full_flag_that_is_not_true_or_false(self):
        for value in ("", "True", "yes", "1"):
            with self.subTest(value=value), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit):
                    ci.main(["plan", "--base", "a" * 40, "--head", "b" * 40, "--full", value])

    def test_required_always_reports_on_every_job(self):
        workflow = (ROOT / ".github/workflows/pull-request.yml").read_text(encoding="utf-8")
        required = workflow.split("  required:\n", 1)[1]
        self.assertIn("if: ${{ always() }}", required)
        self.assertIn(f"needs: [{', '.join(ci.JOBS)}]", required)
        self.assertIn("BASE_REF: ${{ github.base_ref }}", required)
        self.assertIn('gate --check-name "$CHECK_NAME" --base-ref "$BASE_REF"', required)


class CommandTests(unittest.TestCase):
    def test_plan_appends_fixed_outputs_and_prints_a_short_summary(self):
        with tempfile.TemporaryDirectory(prefix="funds-trace-ci-output-") as temporary:
            output = Path(temporary) / "github-output"
            output.write_text("existing=value\n", encoding="utf-8")
            stdout = io.StringIO()
            with patch.dict(os.environ, {"GITHUB_OUTPUT": str(output)}), patch.object(
                ci, "changed_paths", return_value=["frontend/src/App.tsx"]
            ) as changed, patch.object(ci, "outside_links", return_value=[]), redirect_stdout(stdout):
                result = ci.main(["plan", "--base", "a" * 40, "--head", "b" * 40, "--full", "false"])
            self.assertEqual(result, 0)
            self.assertEqual(output.read_text(encoding="utf-8"),
                             "existing=value\npython=false\nreact=true\ndesktop=false\nfull=false\n")
            self.assertIn("1 changed paths", stdout.getvalue())
            self.assertEqual(changed.call_args.args[:2], ("a" * 40, "b" * 40))

    def test_gate_command_reads_json_environment_and_returns_failure(self):
        for raw, expected in ((json.dumps(needs_for()), 0), ("not json", 1), ("{}", 1), ("", 1)):
            with self.subTest(raw=raw), patch.dict(os.environ, {"CI_NEEDS": raw}):
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    self.assertEqual(ci.main(["gate", "--check-name", "PR required", "--base-ref", "main"]), expected)


if __name__ == "__main__":
    unittest.main()
