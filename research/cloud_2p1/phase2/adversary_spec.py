"""Unscored controls for wide competition, high-value cents, and lossless evidence packing."""
from dataclasses import replace
import json
from unittest import TestCase

from . import adversaries, compact
from .engine import evaluate
from .fixtures import carriers
from .engine_spec import edit


def read(files):
    return evaluate(files.kind, files.originals())


class Additional(TestCase):
    def test_winner_not_a_file_or_position(self):
        for count in (2,3,5,7,11):
            for index in range(count):
                example, truth = adversaries.wide(670214+index, count, index, balances=bool(index%2))
                for check in (example, example[::-1]):
                    book = carriers("issuer", check)
                    observed = read(book)["proof"]
                    receipt = check.index(example[0])
                    paid = [1-receipt,2]
                    credited = [receipt,index+2]
                    self.assertEqual(observed["payer"], paid)
                    self.assertEqual(observed["receiver"], credited)
                    self.assertEqual(observed["total"], truth["total"])
                    self.assertEqual(observed["positions"], count+1)
                    self.assertEqual([e["position"] for e in observed["excluded"]],
                                     [[receipt,i+2] for i in range(count) if i != index])
                    # Every rival is necessary even when the payer and apparent winner agree.
                    for other in range(count):
                        self.assertEqual(read(edit(book, receipt, other+2, 12, ""))["status"], "withheld")
                    if count >= 3:
                        damaged = list(check[receipt])
                        damaged[(index+1)%count] = replace(damaged[(index+1)%count], serial=damaged[index].serial,
                                                          ref=damaged[index].ref)
                        books = list(check)
                        books[receipt] = tuple(damaged)
                        self.assertEqual(read(carriers("issuer", books))["status"], "withheld")

    def test_debit_credit_balance_above_exact_binary64_bound(self):
        for n in range(5):
            sample = adversaries.precise(14719+n)
            file = carriers("direction", sample)
            proof = read(file)["proof"]
            self.assertEqual(proof["rows"], 16)
            self.assertEqual({c["currency"] for c in proof["chains"]}, {"USD", "CNY"})
            for cur in ("CNY","USD"):
                amounts = [int(x[1].replace(".","")) for x in sample.rows if x[5] == cur]
                self.assertEqual(proof["totals"][cur], adversaries.money(sum(amounts)))
            for i, row in enumerate(sample.rows, 2):
                for column in (2, 4, 7):
                    changed = adversaries.money(int(row[column-1].replace(".",""))+1)
                    self.assertEqual(read(edit(file,0,i,column,changed))["status"], "withheld")
                self.assertEqual(read(edit(file,0,i,6,""))["status"], "withheld")

    def test_physical_record_labels(self):
        h = [[1,"id","未定"],[2,"名称","付款户名"]]
        table = {"成员":"table.csv","工作表":None,"表头行":1,"列号、原表头、用途":h}
        rows = {"R"+str(i):{"表":"T1" if i == 1 else "T2","原行":i+2,"侧别":"甲","收付":"不明",
                          "按列顺序的原值":[None if i == 1 else "", "00001234"]} for i in range(1,5)}
        rivals = [{"代码":"row:"+key,"说明":key} for key in rows]
        data = {"表":{"T1":table,"T2":table},"记录":rows,"竞争清单":rivals}
        self.assertEqual(compact.expand_pair(json.loads(compact.card("issuer",data))), data)
        rows["R2"]["extra"] = True
        with self.assertRaises(ValueError):
            compact.card("issuer",data)
        del rows["R2"]["extra"]
        table["未列出的列号"] = [3]
        with self.assertRaises(ValueError):
            compact.card("issuer",data)

    def test_no_header_transfer_across_rows(self):
        anchor = {"原行":3,"列号、表头、原值":[[1,"金额","32.00"],[2,None,""]]}
        debit = {"原行":4,"列号、表头、原值":[[1,"金额","32.00"],[2,None,None]]}
        data = {"本笔入账":anchor,"全部候选出账":[debit]}
        self.assertEqual(compact.expand_window(json.loads(compact.card("window",data))), data)
        debit["列号、表头、原值"][1][1] = ""
        with self.assertRaises(ValueError):
            compact.card("window",data)
        debit["列号、表头、原值"].pop()
        with self.assertRaises(ValueError):
            compact.card("window",data)
