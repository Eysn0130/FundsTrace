"""Every reading version is registered, in its place, up to the one in force.

2026-12-24: v11 was left out of the table structure's list, whose place is the version. Originals recorded under
v12 were read again as if by no reading, and what a second file repeated was counted twice.
"""
import re

import pytest

from app import importer, same_ledger_repeat, table_amount_sign, table_import, table_structure_reading, unit_statement_reading
from app.services import import_posting_overlap, upgrade_reread

# name: (the version in force, how it is written, the first version a source ever recorded)
READINGS = {
    "table_structure": (table_structure_reading.VERSION, "table-structure-reading-v{}", 1),
    "amount_sign": (table_amount_sign.VERSION, "amount-sign-reading-v{}", 1),
    "posting_identity": (import_posting_overlap.POSTING_IDENTITY_VERSION,
                         "posting-identity-v{}+" + import_posting_overlap.SOURCE_REFERENCE_POLICY, 6),
    "unit_statement": (unit_statement_reading.VERSION, "unit-statement-reading-v{}", 1),
    "same_ledger_repeat": (same_ledger_repeat.VERSION, "same-ledger-repeat-v{}", 1),
    "cell_reading": (table_import.CELL_READING_VERSION, "cell-reading-v{}", 7),
}


@pytest.mark.parametrize("name", READINGS)
def test_every_version_up_to_the_present_one_may_be_recorded(name):
    present, written, first = READINGS[name]
    expected = {written.format(number) for number in range(first, present + 1)}
    if name == "table_structure":
        for number in (15, 16):
            expected.remove(f"table-structure-reading-v{number}")
            expected.add(f"table-structure-62d3-v{number}")
    if name == "cell_reading":
        expected.remove("cell-reading-v8")
        expected.add("cell-reading-62d3-v8")
    if name == "posting_identity":
        expected.remove("posting-identity-v13+unmapped-source-reference-v5")
        expected.add("posting-identity-v13+unmapped-source-reference-v5+62d3")
    assert importer.SOURCE_READINGS[name] == expected


def test_a_structure_version_stands_at_its_own_number():
    structure = table_structure_reading
    expected = [f"table-structure-reading-v{number}" for number in range(1, 15)]
    assert list(structure.POLICIES) == [*expected, "table-structure-62d3-v15", "table-structure-62d3-v16"]
    assert structure.VERSION == 16 and structure.session_reading(14) == 14 and structure.session_reading(15) == 15
    assert structure.POLICY == structure.POLICIES[-1] and structure.session_reading(structure.VERSION) is True


def test_the_other_lists_run_up_to_the_present_version():
    sign, unit = table_amount_sign, unit_statement_reading
    assert sign.READING == f"amount-sign-reading-v{sign.VERSION}"
    assert sign.STRICT_READINGS == {f"amount-sign-reading-v{number}" for number in range(2, sign.VERSION + 1)}
    assert unit.POLICIES == {number: f"unit-statement-reading-v{number}" for number in range(1, unit.VERSION + 1)}


def test_the_generation_in_force_is_the_last_one_explained():
    source = open(upgrade_reread.__file__, encoding="utf-8").read()
    told = [int(number) for number in re.findall(r"^# {1,3}(\d+)  ", source, re.M)]
    assert told == sorted(set(told)) and told[-1] == upgrade_reread.REREAD_GENERATION
