"""What the user says where a table leaves open whose number a cell is.

A column that names the other party while no rule reads it holds its account, its name, either by what each cell writes, or
nobody (``table_import.PARTY_USES``, as the import dialog asks it too). Where columns of one party write different numbers, one
of them is the party's: a row is then read as if the others were blank. Every other such question (a number a spreadsheet
cut, cells beside the table, whose book a table is, a cell that does not fit what was said of its column) has no reading an answer could change: ``AS_COUNTED`` leaves the rows as
they count, and nothing is asked any more.
"""
import json

from . import table_amount_sign

FIELD = "party"
NUMBER = "party_number"   # a row may ask this after its column was named
FIELDS = (FIELD, NUMBER)
AS_COUNTED = "as_counted"
_NUMBERS = {"counter": ("counter_account", "counter_card"), "payer": ("payer_account", "payer_card"), "payee": ("payee_account", "payee_card")}


def _reader():
    from . import table_import
    return table_import


def _asked(details):
    raw = details.get(table_amount_sign.PARTY_FIELD)
    return json.loads(raw) if table_amount_sign.valid_question(raw) else None


def key(details):
    """What leaves a party of a row open, the same for all rows of a table one answer holds for, or None."""
    if (asked := _asked(details)) is None or not (cells := asked["cells"]):
        return None
    role = cells[0]["role"]
    if role == "damaged":
        return ["damaged"]   # Nothing an answer says differs from one cut number to the next: a file with many asks once.
    if role != "party":
        return [role, *(cell["column"] for cell in cells)]
    if asked["reason"] == table_amount_sign.PARTY_REASON:
        return ["rival", *(cell["column"] for cell in cells)]
    return ["rest" if asked["reason"] == table_amount_sign.LEFT_PARTY_REASON else "column", cells[0]["column"]]


def question(details):
    """What a row asks about a party, with the answers to choose from as ``choices`` and its ``key``, or None."""
    if (found := key(details)) is None:
        return None
    asked = _asked(details)
    if found[0] == "column":
        return {**asked, "cells": asked["cells"][:1], "key": found, "choices": list(_reader().PARTY_USES), "answers": FIELD}
    numbers = [f"column_{column}" for column in found[1:]] if found[0] == "rival" else []
    return {**asked, "key": found, "choices": [*numbers, AS_COUNTED], "answers": NUMBER}


class Told:
    """The answers for one sheet or file while its rows are read. ``given``: {(heading row, *key): value}."""

    def __init__(self, given):
        self.given = given

    def of(self, details, table):
        """The answer for a row read under the heading row ``table``, or None."""
        if not self.given or (found := key(details)) is None or found[0] == "column":
            return None
        return self.given.get((0 if found[0] == "damaged" else table, *found))


def kept(details):
    """A row whose question the user closed."""
    return {name: value for name, value in details.items() if name != table_amount_sign.PARTY_FIELD}


def candidates(columns, details, value):
    """The columns of a row as if its file left blank those that write another number than the one said."""
    chosen = int(value.partition("_")[2]) - 1
    asked = {cell["column"] - 1 for cell in _asked(details)["cells"]} - {chosen}
    uses = next((item["party_uses"] for item in columns.get("trade_time", ()) if "party_uses" in item), {})
    if chosen in uses:
        # The user named the column before: what a rule reads beside it gives way, and so does another column named so.
        gone = [*(_NUMBERS["counter"] if uses[chosen] != "name" else ()), *(("counter_name",) if uses[chosen] != "account" else ())]
        left = {index: "none" if index in asked else use for index, use in uses.items()}
        return {**columns, **{field: [] for field in gone if field in columns},
                "trade_time": [{**item, "party_uses": left} if "party_uses" in item else item for item in columns["trade_time"]]}
    fields = [field for side in _NUMBERS.values() if any(item.get("index") == chosen for field in side for item in columns.get(field, ()))
              for field in side]
    return {**columns, **{field: [item for item in columns[field] if item.get("index") not in asked] for field in fields if field in columns}}
