"""任意导入、撤回次序之后的账，等于只导入当前仍有效文件的账。全部合成数据。

每个随机序列是一个用例，默认 40 个；本机可设 FUND_ORDER_SEQUENCES=200 跑更多。
"""
import os
import random
import time

import pytest

HEADER = "交易时间,本方账号,对方账号,收付标志,交易金额,账户余额,交易流水号,摘要"


def _row(minute, direction, amount, balance, number, summary, own="SYN-A", peer="SYN-B"):
    return f"2026-01-01 10:{minute:02d}:00,{own},{peer},{direction},{amount},{balance},{number},{summary}"


def _table(*rows, header=HEADER):
    return ("\n".join((header, *rows)) + "\n").encode()


BOOK = (
    _row(0, "出", "13.44", "86.56", "PUB-1", "货款"),
    _row(1, "进", "20.00", "106.56", "PUB-2", "退款"),
    _row(2, "出", "13.44", "93.12", "PUB-3", "货款"),
    _row(3, "出", "31.37", "61.75", "PUB-4", "转账"),
)
FILES = {
    "full": _table(*BOOK),
    "copy": _table(*BOOK),
    "excerpt": _table(BOOK[2]),
    "part": _table(*BOOK[1:3]),
    "rival": _table(_row(4, "出", "13.44", "48.31", "PUB-5", "货款")),
    # 对方账簿上同一笔的入账
    "peer": _table(_row(2, "进", "13.44", "513.44", "OTH-9", "货款", own="SYN-B", peer="SYN-A")),
    "noserial": _table("2026-01-01 10:02:00,SYN-A,SYN-B,出,13.44,93.12",
                       header="交易时间,本方账号,对方账号,收付标志,交易金额,账户余额"),
}


class Books:
    def __init__(self, client):
        self.client = client

    def case(self):
        return self.client.post("/api/v1/cases", json={"name": f"SYN-{time.time_ns()}"}).json()["id"]

    def load(self, case_id, name):
        """导入一份文件，返回批次号。"""
        answer = self.client.post(f"/api/v1/cases/{case_id}/imports/preview", files={"file": (f"{name}.csv", FILES[name])})
        assert answer.status_code == 200, answer.text
        view = answer.json()
        base = f"/api/v1/cases/{case_id}/imports/{view['import_id']}"
        body = {"mode": view["mode"], "mapping": view["mapping"], "mark_accounts": []}
        if evidence := view.get("ready_evidence"):
            body["ready_revision"] = evidence["revision"]
        answer = self.client.post(base + "/commit", json=body)
        assert answer.status_code == 200, answer.text
        deadline = time.monotonic() + 60
        while (job := self.client.get(base).json())["stage"] not in {"done", "error"}:
            assert time.monotonic() < deadline, "导入未在 60 秒内结束"
            time.sleep(0.01)
        assert job["stage"] == "done", job
        return job["result"]["batch_id"]

    def withdraw(self, case_id, batch):
        answer = self.client.delete(f"/api/batches/{batch}", params={"case_id": case_id})
        assert answer.status_code == 200, answer.text

    def state(self, case_id):
        page = self.client.get(f"/api/v1/cases/{case_id}/flows", params={"granularity": "observations", "limit": 200}).json()
        rows = sorted((item["trade_time"], item["payer_account"], item["payee_account"], item["amount"], item["currency"])
                      for item in page["items"])
        return rows, self.client.get(f"/api/v1/cases/{case_id}/stats").json()["amount_totals"]

    def fresh(self, names):
        case_id = self.case()
        for name in sorted(names):
            self.load(case_id, name)
        return self.state(case_id)

    def run(self, operations):
        """operations: "+名称" 导入、"-名称" 撤回。返回最后的账和仍有效的文件。"""
        case_id, active = self.case(), {}
        for operation in operations:
            name = operation[1:]
            if operation[0] == "+":
                active[name] = self.load(case_id, name)
            else:
                self.withdraw(case_id, active.pop(name))
        return self.state(case_id), set(active)


def _sequence(seed):
    choose, active, operations = random.Random(seed), set(), []
    for _ in range(choose.randint(4, 8)):
        idle = sorted(set(FILES) - active)
        if active and (not idle or choose.random() < 0.4):
            name = choose.choice(sorted(active))
            active.remove(name)
            operations.append("-" + name)
        else:
            name = choose.choice(idle)
            active.add(name)
            operations.append("+" + name)
    return operations


@pytest.mark.parametrize("seed", range(int(os.environ.get("FUND_ORDER_SEQUENCES", "40"))))
def test_any_import_and_withdrawal_order_leaves_the_active_files_account(client, seed):
    books, operations = Books(client), _sequence(seed)
    left, active = books.run(operations)
    assert left == books.fresh(active), operations


@pytest.mark.parametrize("operations", [
    ("+full", "+peer", "+excerpt", "-full"),
    ("+full", "+excerpt", "-full"),
    ("+peer", "+excerpt"),
])
def test_withdrawing_the_first_source_keeps_the_independent_ones(client, operations):
    books = Books(client)
    left, active = books.run(operations)
    assert left == books.fresh(active)
    # 摘录与对方账簿各有一条观察，金额都是 13.44
    assert [row[3] for row in left[0]] == ["13.44"] * len(active)
