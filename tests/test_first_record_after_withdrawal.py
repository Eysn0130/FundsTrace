"""A row repeats another only while the row it repeats is there (fault 28). Synthetic data only."""
import pytest

from test_cross_source_support import register
from test_package_round_trip import _facts, _package, _restore
from test_withdrawal_rejudge import FIRST, LAST, PAID, table, withdraw

FILES = {"甲": table(FIRST, PAID), "乙": table(FIRST, PAID, LAST), "丙": table(PAID, LAST)}


def _labels(database, case):
    """{(file, row): label} of the links and of the journal, which must agree."""
    links = database.q_raw("""select i.filename,s.source_row,s.disposition link,r.disposition row_says,f.batch_id=o.batch_id owned
        from flow_sources s join import_sources i using(case_id,source_id)
        join import_source_operations o on o.case_id=s.case_id and o.source_id=s.source_id and o.active
        join flows f on f.case_id=s.case_id and f.id=s.flow_id
        join import_records r on r.case_id=s.case_id and r.source_id=s.source_id and r.record_no=s.source_row
        where s.case_id=?""", [case])
    assert all(row["link"] == row["row_says"] and (row["link"] != "imported" or row["owned"]) for row in links)
    return {(row["filename"][0], row["source_row"]): row["link"] for row in links}


@pytest.mark.parametrize("order,gone", [("甲乙", "甲"), ("乙甲", "乙"), ("甲乙丙", "甲"), ("乙丙甲", "乙"), ("丙乙甲", "丙"), ("甲乙丙", "甲乙")])
def test_what_remains_is_labelled_as_if_the_withdrawn_file_had_never_come(client, database, make_case, order, gone):
    case, fresh = int(make_case("撤回")), int(make_case("从未导入"))
    for name in order:
        register(client, case, (f"{name}.csv", FILES[name]))
    for name in gone:
        withdraw(client, database, case, name)
    for name in order:
        if name not in gone:
            register(client, fresh, (f"{name}.csv", FILES[name]))
    assert _labels(database, case) == _labels(database, fresh)
    assert _facts(client, case) == _facts(client, fresh)
    # The package says the same after it is restored.
    restored = _restore(client, _package(client, case))
    assert restored.status_code == 200, restored.text
    assert _labels(database, int(restored.json()["case_id"])) == _labels(database, case)
