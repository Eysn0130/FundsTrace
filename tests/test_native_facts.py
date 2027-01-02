"""The facts of a row held in little memory read like the dict they were made from (native/src/facts.rs)."""
import sys

import pytest

from app import import_facts, native

pytestmark = pytest.mark.skipif(native.module is None, reason="needs the Rust module")
OWN = ("row", "time", "number", "counter", "counter_name", "amount", "balance", "cells", "before_balance", "comparison_utc", "said", "original_number")


def _row(at, **more):
    return {"status": "decided", "candidates": ["in", "out"], "side": (None, False), "row": at, "time": f"2041-01-01 00:00:{at:02}", "header": 1,
            "flag": None, "held": False, "columns": {"a": 1}, "number": "", "cells": b"%d" % at, "amount": "1.00", "said": "转账", **more}


def _same(kept, plain):
    assert kept == plain and plain == kept and not kept != plain
    assert list(kept) == kept.keys() == list(plain) and len(kept) == len(plain)
    assert {**kept} == dict(kept) == plain and list({**kept}) == list(plain) and repr(kept) == repr(plain)
    assert list(kept.items()) == list(plain.items()) and list(kept.values()) == list(plain.values())
    for key, value in plain.items():
        other = "".join(list(key))  # An equal name that is another object.
        for name in (key, other):
            assert kept[name] is value or kept[name] == value and type(kept[name]) is type(value)
            assert name in kept and kept.get(name, 7) == value
    assert "none" not in kept and kept.get("none") is None and kept.get("none", 7) == 7
    with pytest.raises(KeyError, match="none"):
        kept["none"]


@pytest.mark.parametrize("more", [{}, {"comparison_utc": "2041"}, {"before_balance": None, "original_number": ""}, {"amount": None, "said": None},
                                  {"held": 0}, {"held": 0.0}, {"header": True}, {"side": (None, 0)}, {"side": [None, False]}, {"candidates": []},
                                  {"flag": "进"}, {"": 1}, {"row": "3"}], ids=repr)
def test_a_kept_row_reads_as_its_dict(more):
    store = native.module.Facts()
    rows = [_row(1), _row(2, **more), _row(3)]
    for kept, plain in [(store.keep(dict(row)), row) for row in rows]:
        _same(kept, plain)
        with pytest.raises(TypeError):
            hash(kept)


@pytest.mark.parametrize("key", ["held", "row", "interval_seconds", "unreached", "comparison_utc"])
def test_a_value_set_later_belongs_to_its_row_alone(key):
    store, plain = native.module.Facts(), _row(1)
    one, other = store.keep(_row(1)), store.keep(_row(2))
    for value in ("x", None, False):
        one["".join(list(key))] = plain[key] = value
        _same(one, plain)
        _same(other, _row(2))
    one["second"] = plain["second"] = 2
    _same(one, plain)


def test_rows_share_what_they_have_in_common():
    store = native.module.Facts()
    kept = [store.keep(_row(at, side=(None, False), columns=COLUMNS)) for at in range(500)]
    assert len(store) == 1 and sys.getsizeof(kept[0]) < 250


COLUMNS = {"a": 1}


def test_rows_with_little_in_common_stay_dicts():
    keep = import_facts.keeper()
    rows = [_row(at, flag=f"{at}") for at in range(6000)]
    kept = [keep(row) for row in rows]
    assert kept == rows and type(kept[0]) is not dict and type(kept[-1]) is dict


def test_what_is_no_plain_dict_is_returned_as_it_is():
    keep = import_facts.keeper()

    class Other(dict):
        pass
    for facts in (Other(a=1), {1: 2}):
        assert keep(facts) is facts


def test_without_the_module_a_row_stays_its_dict(monkeypatch):
    monkeypatch.setattr(native, "module", None)
    row = _row(1)
    assert import_facts.keeper()(row) is row
