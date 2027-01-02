"""Two threads that work out values of two objects never wait for each other (the stop of 29 December 2026)."""
from pathlib import Path
import re
import threading

import pytest

from app import mirror_pairs, mirror_relations
from app.lazy_value import lazy_value
from app.services.decisions import pair_books


def _bare(kind, case_id):
    made = kind.__new__(kind)
    made.case_id = case_id
    return made


@pytest.mark.parametrize("kind,name,module,reads", [
    (mirror_pairs._Classes, "one_book", mirror_relations, "one_book"),
    (pair_books.Case, "names", pair_books, "holder_names")])
def test_a_reader_that_waits_for_the_writer_does_not_hold_the_writer_back(monkeypatch, kind, name, module, reads):
    writers, reading, got = threading.RLock(), threading.Event(), {}

    def read(case_id, *_):
        if case_id == "reader":
            reading.set()
        # As the database does; bounded, so that a stop fails this test and doesn't hang it.
        if not writers.acquire(timeout=5):
            raise TimeoutError("the reader waited for the writer in vain")
        try:
            return {"case": case_id}
        finally:
            writers.release()
    monkeypatch.setattr(module, reads, read)

    def ask(case_id):
        try:
            got[case_id] = getattr(_bare(kind, case_id), name)
        except TimeoutError as error:
            got[case_id] = error
    background = threading.Thread(target=ask, args=("reader",))
    with writers:  # An import writes ...
        background.start()
        assert reading.wait(5)  # ... a background question is inside its own value and waits for the writer ...
        ask("writer")  # ... and the import asks for the same value of its own object.
    background.join(10)
    assert got == {"reader": {"case": "reader"}, "writer": {"case": "writer"}}


def test_the_value_is_worked_out_once_and_again_after_it_was_dropped():
    class Kept:
        asked = 0

        @lazy_value
        def value(self):
            """What it is."""
            self.asked += 1
            return self.asked

    kept, other = Kept(), Kept()
    assert (kept.value, kept.value, other.value, Kept.value.__doc__) == (1, 1, 1, "What it is.")
    kept.__dict__.pop("value")
    assert (kept.value, other.value) == (2, 1)


def test_a_failure_is_not_kept():
    class Failing:
        tries = 0

        @lazy_value
        def value(self):
            self.tries += 1
            if self.tries == 1:
                raise ValueError("synthetic")
            return self.tries

    failing = Failing()
    with pytest.raises(ValueError):
        failing.value
    assert failing.value == 2


def test_no_module_of_the_program_uses_the_property_with_a_lock_for_all_objects():
    app = Path(mirror_pairs.__file__).parent
    assert [str(path) for path in app.rglob("*.py") if path.name != "lazy_value.py"
            and re.search(r"\bcached_property\b", path.read_text(encoding="utf-8"))] == []
