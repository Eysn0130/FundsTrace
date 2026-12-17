"""The knowledge engine build's checks that run without a Go toolchain: lock, overlay, license policy."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("build_engine", ROOT / "scripts/knowledge/build_engine.py")
build_engine = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build_engine)

MIT = "Permission is hereby granted, free of charge, to any person obtaining a copy"
MPL = ("Mozilla Public License Version 2.0\n1.5. \"Incompatible With Secondary Licenses\" ... "
       "the GNU General Public License, Version 2.0, the GNU Lesser General Public License ... "
       "the GNU Affero General Public License, Version 3.0")
GPL = "GNU GENERAL PUBLIC LICENSE\nVersion 3, 29 June 2007"


class LockTests(unittest.TestCase):
    def test_overlay_replacement_and_license_texts_match_the_lock(self):
        lock = build_engine.LOCK
        for item in lock["overlay"]:
            data = (build_engine.HERE / item["replacement"]).read_bytes()
            self.assertEqual(hashlib.sha256(data).hexdigest(), item["replacementSha256"])
            self.assertNotIn(item["removes"].encode(), data)
        for exception in lock["licenses"]["exceptions"]:
            for name, digest in zip(exception["texts"], exception["textSha256"]):
                self.assertEqual(hashlib.sha256((build_engine.HERE / name).read_bytes()).hexdigest(), digest)
            self.assertTrue(exception["goSum"].startswith("h1:"))

    def test_no_denied_license_is_allowed(self):
        for name in build_engine.LOCK["licenses"]["allowed"]:
            self.assertIsNone(build_engine.DENIED.search(name), name)


class ClassifyTests(unittest.TestCase):
    def test_mpl_that_names_gnu_licenses_is_mpl(self):
        self.assertEqual(build_engine.classify(MPL), "MPL-2.0")

    def test_gnu_family(self):
        self.assertEqual(build_engine.classify(GPL), "GPL")
        self.assertEqual(build_engine.classify("GNU LESSER GENERAL PUBLIC LICENSE"), "LGPL")
        self.assertEqual(build_engine.classify("GNU AFFERO GENERAL PUBLIC LICENSE"), "AGPL")

    def test_permissive(self):
        self.assertEqual(build_engine.classify(MIT), "MIT")
        self.assertEqual(build_engine.classify("Apache License\nVersion 2.0, January 2004"), "Apache-2.0")
        bsd = "Redistribution and use in source and binary forms ... used to endorse or promote products"
        self.assertEqual(build_engine.classify(bsd), "BSD-3-Clause")
        self.assertEqual(build_engine.classify("Some custom terms"), "unknown")


class ModuleListTests(unittest.TestCase):
    def test_upstream_replace_directive_takes_the_replacement_version(self):
        out = ("x\tpath\tgithub.com/Tencent/WeKnora/cmd/server\n"
               "\tdep\texample.com/a\tv1.0.0\th1:aaa=\n"
               "\tdep\texample.com/b\tv0.67.0\n"
               "\t=>\texample.com/b\tv0.59.0\th1:bbb=\n")
        with mock.patch.object(build_engine, "run", return_value=out):
            modules = build_engine.linked_modules("engine", {}, ".")
        self.assertEqual(modules["example.com/a"], {"version": "v1.0.0", "sum": "h1:aaa="})
        self.assertEqual(modules["example.com/b"]["version"], "v0.59.0")
        self.assertEqual(modules["example.com/b"]["sum"], "h1:bbb=")

    def test_directory_replacement_is_refused(self):
        out = "\tdep\texample.com/b\tv1.0.0\n\t=>\t../local\n"
        with mock.patch.object(build_engine, "run", return_value=out), self.assertRaises(SystemExit):
            build_engine.linked_modules("engine", {}, ".")

    def test_removed_module_by_list_or_by_symbol_fails(self):
        removed = build_engine.LOCK["overlay"][0]["removes"]
        with tempfile.TemporaryDirectory() as folder:
            clean = Path(folder) / "clean"
            clean.write_bytes(b"\0engine\0")
            build_engine.assert_removed(clean, {})
            with self.assertRaises(SystemExit):
                build_engine.assert_removed(clean, {removed: {"version": "v0.9.12", "sum": ""}})
            dirty = Path(folder) / "dirty"
            dirty.write_bytes(b"\0" + removed.encode() + b"/xls.OpenFile\0")
            with self.assertRaises(SystemExit):
                build_engine.assert_removed(dirty, {})


class LicensePolicyTests(unittest.TestCase):
    def check(self, modules, texts):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dirs = {}
            for path, text in texts.items():
                module = root / "mod" / path.replace("/", "_")
                module.mkdir(parents=True)
                if text is not None:
                    (module / "LICENSE").write_text(text, "utf-8")
                dirs[path] = ("v1", str(module))
            out = root / "out"
            return build_engine.licenses(modules, dirs, out), sorted((out / "licenses" / "go").iterdir())

    def test_permissive_and_mpl_pass_and_texts_are_staged(self):
        report, staged = self.check({"a.example/m": {"version": "v1", "sum": "h1:x"},
                                     "b.example/m": {"version": "v2", "sum": "h1:y"}},
                                    {"a.example/m": MIT, "b.example/m": MPL})
        self.assertEqual([r["license"] for r in report], ["MIT", "MPL-2.0"])
        self.assertEqual(len(staged), 2)

    def test_gpl_or_unknown_or_missing_fails(self):
        for text in (GPL, "Custom terms", None):
            with self.subTest(text=text), self.assertRaises(SystemExit):
                self.check({"c.example/m": {"version": "v1", "sum": "h1:z"}}, {"c.example/m": text})

    def test_exception_holds_only_for_the_reviewed_sum(self):
        exception = build_engine.LOCK["licenses"]["exceptions"][0]
        key = exception["module"]
        report, _ = self.check({key: {"version": exception["version"], "sum": exception["goSum"]}}, {key: None})
        self.assertTrue(report[0]["presumed"])
        with self.assertRaises(SystemExit):
            self.check({key: {"version": exception["version"], "sum": "h1:other="}}, {key: None})
        with self.assertRaises(SystemExit):
            self.check({key: {"version": "v0.1.7", "sum": exception["goSum"]}}, {key: None})


if __name__ == "__main__":
    unittest.main()
