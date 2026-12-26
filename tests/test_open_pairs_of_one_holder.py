"""One holder with many ledgers, named in many records: the open pairs are found without setting each beside each."""
from app import mirror_pairs
from test_cross_source_support import register

HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,币种\n"
COUNT = 2000


def test_a_holder_of_many_ledgers_named_in_many_records_needs_little_memory(client, make_case, database):
    rows = [f"2026-01-{1 + i % 28:02d} 09:{i % 60:02d}:00,SYN-{i:05d}-A,合成甲,SYN-{i:05d}-X,合成甲,出,{100 + i}.00,CNY\n"
            for i in range(COUNT)]
    # The other record of the first payment stands in a third ledger of the holder: it waits under that ledger's name.
    rows.append("2026-01-01 09:00:30,SYN-99999-A,合成甲,SYN-00000-A,合成甲,进,100.00,CNY\n")
    cid = make_case("SYN one holder")
    register(client, cid, ("one-holder.csv", (HEAD + "".join(rows)).encode()))
    with database._lock:
        connection = database.con()
        limit = connection.execute("select current_setting('memory_limit')").fetchone()[0].replace(" ", "")
        connection.execute("set memory_limit='256MB'")
        try:
            found = mirror_pairs._pending_candidates(cid, set())
        finally:
            connection.execute(f"set memory_limit='{limit}'")
    assert [(row["self_account"], row["link_payee"]) for row in found] == [("SYN-00000-A", "SYN-99999-A"), ("SYN-99999-A", None)]
