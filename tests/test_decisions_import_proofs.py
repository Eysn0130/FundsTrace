"""The program proof of a column the first answers chose (import, 2+1)."""
import pytest

from app.services.decisions import import_columns, import_proofs
from app.services.decisions.import_proofs import Proof

_BINDING = {"import_id": "SYN-import", "revision": "SYN-revision", "member_path": "", "header_row": 1, "readings": {}}


@pytest.mark.parametrize("field,reason", [
    ("direction", "proof_not_available"),
    ("self_account", "proof_not_available"),
    ("self_name", "not_provable_field"),
    ("counter_account", "not_provable_field"),
    ("counter_name", "not_provable_field"),
])
def test_no_field_is_adopted_without_the_user_before_the_column_reader_arrives(field, reason):
    proof = import_proofs.prove(1, _BINDING, field, 2)

    assert proof == Proof("none", "confirm_required", {"reason": reason}, "import-proofs-v1")
    assert proof.kind in import_proofs.KINDS and reason in import_proofs.REASONS


def test_every_field_the_first_answers_are_asked_about_has_an_answer():
    assert {import_proofs.prove(1, _BINDING, field, 1).counts["reason"]
            for field in import_columns.FIELDS} == import_proofs.REASONS


@pytest.mark.parametrize("case_id,binding,field,column", [
    (1, _BINDING, "amount", 2),
    (1, _BINDING, "direction", 0),
    (1, _BINDING, "direction", True),
    (1, {key: value for key, value in _BINDING.items() if key != "revision"}, "direction", 2),
    ("1", _BINDING, "direction", 2),
])
def test_a_call_that_names_no_bound_column_is_refused(case_id, binding, field, column):
    with pytest.raises(ValueError):
        import_proofs.prove(case_id, binding, field, column)
