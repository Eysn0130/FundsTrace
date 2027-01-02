"""A frozen automatic choice must still be qualified for today's competitor rule."""
import pytest

from app.services import import_column_decision as consumer
from app.services.cases import ServiceError
from app.services.decisions import calibration, import_assessed as assessed, import_party_proof


@pytest.mark.parametrize("obsolete", ("second-book-v2", "second-book-v3"))
def test_an_old_second_book_entry_cannot_still_authorize_a_write(monkeypatch, obsolete):
    model, support, ordinary = "synthetic-clock-control", import_party_proof.PATH, "summary__whole_column"
    current, plain = assessed.question(False, second_book=True), assessed.question(False)
    old = current.replace("|second-book-v4|", f"|{obsolete}|")
    assert old != current

    def entry(path, unit):
        return calibration.Entry("import", assessed.CLAIM, path, unit, model, .8, None, 300, 0, "0" * 64)

    def checked(path, unit):
        retained = calibration.lookup("import", assessed.CLAIM, path, unit, model)
        assert retained is not None
        proof = {"kind": assessed.KIND, "level": assessed.ASSESSED, "version": assessed.VERSION,
                 "claim": assessed.CLAIM, "path": path, "calibration_sha256": assessed._digest(list(retained))}
        gate = {"unit_question": unit, "unit_model": model}
        decision = {"basis": consumer.VERIFIED, "proof_kind": consumer.ASSESSED,
                    "column": 4, "field": "counter_account" if path == support else "summary",
                    "decision": {"proof": proof, "gate": gate}}
        consumer.check_qualified({consumer.KEY: {"decisions": [decision]}})

    for additions in ((), (entry(support, current),)):
        monkeypatch.setattr(calibration, "ENTRIES", (entry(support, old), entry(ordinary, plain), *additions))
        with pytest.raises(ServiceError) as failure:
            checked(support, old)
        assert (failure.value.status, failure.value.code) == (409, "preview_history_changed")
        checked(ordinary, plain)
        if additions:
            checked(support, current)
