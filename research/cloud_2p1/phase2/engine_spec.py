"""Out-of-suite negative tests. No private data or frozen answers enter the engine."""
import json
from dataclasses import replace
from itertools import product
import subprocess
from unittest import TestCase

from .engine import BINARY, Original, evaluate
from .fixtures import Files, carriers
from .. import books, challenges, holdout, oracle, windows


def run(f):
    return evaluate(f.kind, f.originals(), ids=f.ids, manifest=f.manifest)


def edit(f, index, row, col, value):
    docs = list(f.bodies)
    body = docs[index].decode().splitlines()
    cells = body[row-1].split(",")
    cells[col-1] = value
    body[row-1] = ",".join(cells)
    docs[index] = ("\n".join(body) + "\n").encode()
    return replace(f, bodies=tuple(docs))


class Verifier(TestCase):
    def deny(self, f):
        self.assertEqual(run(f)["status"], "withheld")

    def test_original_binding(self):
        data = b"a,b\n1,2\n"
        bad = Original(data, "0" * 64)
        with self.assertRaisesRegex(ValueError, "digest"):
            evaluate("direction", [bad])
        packet = {"kind": "direction", "source": {"sha256": bad.digest, "csv": data.decode()}}
        def call():
            return subprocess.run([BINARY], input=json.dumps(packet).encode(), capture_output=True, timeout=5)
        self.assertEqual(json.loads(call().stdout)["reason"], "source_digest")
        packet["choice"] = "direction"
        self.assertNotEqual(call().returncode, 0)
        del packet["choice"]
        packet["source"]["filename"] = "synthetic.csv"
        self.assertNotEqual(call().returncode, 0)

    def test_direction_all_cells(self):
        cases, labels = holdout.decks(911417)
        for key, case in cases.items():
            f = carriers("direction", case)
            self.assertEqual(run(f).get("proof", {}).get("field"), labels[key])
            if labels[key]:
                for row in range(2, 12):
                    self.deny(edit(f, 0, row, 3, "借" if case.rows[row-2][2] == "贷" else "贷"))
                for col, value in [(1, "2026-02-29 09:10:00"), (2, "0.001"), (4, "0.00"), (5, "0000000"),
                                   (6, "EUR"), (7, ""), (3, " 借")]:
                    self.deny(edit(f, 0, 6, col, value))

    def test_census(self):
        payer = replace(books.P, serial="SYN-TX-477018", ref="SYN-REF-477018")
        other = replace(books.Q, serial="SYN-TX-470018", ref="SYN-REF-470018")
        matching = replace(books.Q, serial=payer.serial, ref=payer.ref, balance="24.68",
                           stamp="2026-03-05 10:02:00")
        f = carriers("issuer", ((payer,), (other, matching)))
        self.assertEqual(run(f)["proof"]["receiver"], [1, 3])
        self.assertEqual(run(f)["proof"]["total"], "24.68")
        for row, col, value in [(3, 1, "2026-03-05 10:02:01"), (3, 1, other.stamp), (3, 2, "SYN-X-0000"),
                                (2, 3, "SYN-Y"), (2, 4, "借"), (2, 5, "12.340"), (3, 5, "12.35"),
                                (3, 6, "24.69"), (2, 6, ""), (2, 7, "USD"), (3, 8, other.serial),
                                (2, 9, ""), (2, 10, "SYN-OTHER"), (2, 11, ""), (2, 12, matching.ref),
                                (2, 13, ""), (2, 14, "unknown"), (3, 15, "冲正")]:
            with self.subTest(cell=(row, col)):
                self.deny(edit(f, 1, row, col, value))
        for files in [((payer,), (other,)), ((payer,), (other, matching, matching)),
                      ((payer,), (other, matching), (other,)), ((payer, payer), (matching,))]:
            self.deny(carriers("issuer", files))
        cases, labels = challenges.issuer_deck(810905)
        for key, case in cases.items():
            self.assertEqual("proof" in run(carriers("issuer", case)), bool(labels[key]))

    def test_ledger_feasible_cents(self):
        x, y, z = windows.X, windows.Y, windows.Z
        for opening, incoming, first, last in product(range(5), range(1, 6), range(1, 5), range(1, 4)):
            feasible = oracle.feasible(opening, incoming, [first, last])
            post = opening + incoming
            rows = (replace(x, amount=incoming, post=post), replace(y, amount=first, post=post-first),
                    replace(z, amount=last, post=post-first-last))
            f = carriers("trace", replace(windows.BASE, opening=opening, rows=rows))
            if not feasible:
                self.deny(f)
                continue
            proof = run(f)["proof"]
            for values, bounds in [(list(map(sum, feasible)), proof["joint"]),
                                   *[(list(col), t["bounds"]) for col, t in
                                     zip(zip(*feasible), proof["targets"], strict=True)]]:
                self.assertEqual(bounds, list(map(holdout.money, [min(values), max(values)])))
            self.assertEqual(proof["kind"] == "destination", feasible == {(first, last)})

    def test_manifest_identity(self):
        f = carriers("trace", windows.BASE)
        for ids in ((), f.ids[:2], f.ids[::-1], (f.ids[0], f.ids[-1], f.ids[-1])):
            self.deny(replace(f, ids=ids))
        for c, value in [(1, "2026-04-15 12:15:00"), (2, "000000000001"), (3, ""), (4, "00000"),
                         (5, ""), (6, "进"), (7, "0.00001"), (8, "USD"), (9, "0.04"), (10, "")]:
            self.deny(edit(f, 0, 4, c, value))
        self.deny(replace(f, bodies=(f.bodies[0].replace(b"\n", b"\r\n"),)))
