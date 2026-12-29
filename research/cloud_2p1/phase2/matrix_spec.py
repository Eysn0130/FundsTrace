"""Prove full reconstruction and fail closed on damaged physical layouts."""
from copy import deepcopy
import unittest

from . import matrix


class Ledger(unittest.TestCase):
    def test_all_positions(self):
        for count in range(2, 25):
            rows = [{"原行":n+3, matrix.TRACE:[[1,"金额","0.10"],[2,"代码",str(10001+n)],
                    [3,"摘要",""],[4,"对方","00062" if n != count//2 else "00063"]]} for n in range(count)]
            source = {"表头行":"1","成员":"table.csv","本笔入账":rows[0],"全部候选出账":rows[1:]}
            text = matrix.card("window",source)
            self.assertEqual(text.count("0.10"),1)
            self.assertEqual(text.count("00063"),1)
            self.assertEqual(matrix.restore("window",text),source)
            rows[-1][matrix.TRACE][0][1] = "其他"
            with self.assertRaises(ValueError):
                matrix.card("window",source)

    def test_distinct_null_and_unescaped_fields(self):
        for unsafe in (None, True, 42, '0,10', '"0.10"', "x\ny", "x\u2028y", "\x00"):
            source = {"表头行":"1","成员":"table.csv","本笔入账":{"原行":3,matrix.TRACE:[[1,"金额","0.10"]]},
                      "全部候选出账":[{"原行":4,matrix.TRACE:[[1,"金额",unsafe]]}]}
            with self.assertRaises(ValueError):
                matrix.card("window",source)


class Rivals(unittest.TestCase):
    def test_complete_issuer_data(self):
        for n in (2,3,5,7,11,29):
            for chosen in range(1,n+1):
                labels = [[1,"代码","未定"], [2,"值","金额"], [3,"备注","摘要"]]
                table = {"成员":"table.csv","工作表":"","表头行":1,matrix.COLUMNS:labels}
                source = {"已定事实":"资料","版本":"a","编号":"R","锚点":f"R{chosen}",
                          "表":{"T1":table,"T2":deepcopy(table)}, "记录":{}, "竞争清单":[]}
                for i in range(1,n+1):
                    code, side = f"R{i}", i == chosen
                    source["记录"][code] = {"表":"T1" if side else "T2", "原行":i+1,
                        "侧别":"付方" if side else "收方","收付":"支" if side else "收",
                        matrix.ROW:[f"00{i}","0.10", "" if side else "借贷"]}
                    if not side:
                        source["竞争清单"].append({"代码":f"row:{code}","说明":code+"原行"})
                text = matrix.card("issuer",source)
                restored = matrix.restore("issuer",text)
                self.assertEqual(source,restored)
                self.assertEqual(list(restored["记录"]),list(source["记录"]))
                self.assertEqual(text.count("0.10"),1)
                source["表"]["T2"][matrix.COLUMNS][1][-1]="未定"
                with self.assertRaises(ValueError):
                    matrix.card("issuer",source)
                source["表"]["T2"]=table
                source["记录"]["R1"][matrix.ROW][1]=None
                with self.assertRaises(ValueError):
                    matrix.card("issuer",source)
