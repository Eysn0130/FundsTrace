"""What the user says a currency is that an original writes so that nobody can read it, or leaves open.

One answer holds for every row of a sheet or file that leaves its currency open alike (``key``): under the same writing of the
currency cell (02, XYZ), as a column of the same own account does (外币户), or as its flags do. So it does for the rows that
wait because their cells contradict each other or write a scale as well (人民币万元); there the answer names the unit too. Where
a row writes two amounts and a currency for the 原币金额 alone (``original_currency``), the answer is the currency of the other
amount, for the whole table. A row is then read as if its file wrote that currency. ``AS_WRITTEN`` leaves the currency as the
file writes it, a currency of its own, and ``AS_ORIGINAL`` keeps to the 原币金额: nothing is asked any more.
"""
from decimal import Decimal
import json
import re

from . import table_amount_sign, unit_statement_reading

FIELD = "written_currency"
BOOKED = "booked_currency"   # the same of the amount beside a 原币金额: a row may ask for both, one after the other
FIELDS = (FIELD, BOOKED)
AS_WRITTEN, AS_ORIGINAL = "as_written", "as_original"
UNITS = {"元": Decimal(1), "角": Decimal("0.1"), "分": Decimal("0.01"), "百元": Decimal(100), "千元": Decimal(1000), "万元": Decimal(10) ** 4,
         "百万元": Decimal(10) ** 6, "千万元": Decimal(10) ** 7, "亿元": Decimal(10) ** 8}
_COMMON = ("CNY", "USD", "HKD", "EUR", "JPY", "GBP")
SAID = "币种按你的认定计为"
LEFT = "币种按你的认定照原文另计"
_WRITING = re.compile(r"原格：(.*)）$", re.S)


def _reader():
    from . import table_import
    return table_import


def codes():
    return [*_COMMON, *sorted(_reader()._ISO_CURRENCIES - {*_COMMON})]


def writing(text):
    """One spelling of a currency cell, as the table asks about it once (``table_import._open_currency``)."""
    import unicodedata
    return " ".join(unicodedata.normalize("NFKC", text).upper().split())[:40]


def _question(details):
    raw = details.get(table_amount_sign.QUESTION)
    asked = json.loads(raw) if table_amount_sign.valid_question(raw) else {}
    return asked if asked.get("field") == "currency" else None


def _raw(asked, role):
    return [cell["raw"] for cell in asked["cells"] if cell["role"] == role and cell["raw"]]


def _scaled(asked):
    return any(_reader()._SCALE_IN_CURRENCY.search(text) for text in _raw(asked, "currency"))


def key(details):
    """What leaves the currency of a row open, the same for all rows one answer holds for, or None."""
    reader, asked, basis = _reader(), _question(details), details.get("currency_basis") or ""
    if asked and asked["reason"] == reader.ORIGINAL_AMOUNT_REASON:
        return ["original"]
    if basis.startswith(reader.OPEN_CURRENCY_BASIS):
        found = _WRITING.search(basis)
        return ["cell", writing(found[1])] if found else None
    if basis == reader.FLAG_CURRENCY_BASIS:
        return ["flag"]
    if basis.startswith(reader.TOLD_OPEN_CURRENCY_BASIS[:5]):
        return ["account", account(details)]
    if "validation_issues" not in details and (asked or basis == reader.UNBOUND_CURRENCY_BASIS and _named(details)):
        return ["line", _named(details)]
    if asked:
        return ["row", *_raw(asked, "currency"), *(() if _scaled(asked) else _raw(asked, "flag"))]
    return None


def _named(details):
    """The currencies a line beside a table names, or what is said of a name that does: each is asked about once."""
    raw = details.get(unit_statement_reading.CURRENCY_QUESTION_FIELD)
    return str(_reader()._named_in(json.loads(raw)) if raw else details.get("reason") or "")


def account(details):
    """The own account a row states, as its evidence keeps it."""
    evidence = details.get("source_ledger_evidence")
    evidence = json.loads(evidence) if isinstance(evidence, str) else evidence or {}
    return (evidence.get("row") or {}).get("self_account") or ""


def question(details):
    """What a row asks about its currency, with the answers to choose from as ``choices`` and its ``key``, or None."""
    asked = _question(details)
    if asked is None or (found := key(details)) is None:
        return None
    if found[0] == "original":
        choices = [AS_ORIGINAL, *codes()]
    elif found[0] == "row" and _scaled(asked):
        reader = _reader()
        named = {code for text in _raw(asked, "currency") for word in reader._currency_mention().finditer(reader._simplified(text))
                 for code in reader._currency_codes(word[0]) if code}
        choices = [f"{code} {unit}" for code in sorted(named) or ["CNY"] for unit in UNITS]
    else:
        choices = [*codes(), *([] if found[0] in ("row", "line") else [AS_WRITTEN])]
    return {**asked, "key": found, "choices": choices, "answers": BOOKED if found[0] == "original" else FIELD}


def basis(found, value):
    """What a row read by an answer says of its currency."""
    beside = {"cell": "原格：" + "".join(found[1:]), "flag": "收付标志写有外币", "account": "本方账户写有外币",
              "row": "原格：" + "，".join(found[1:]), "original": "另一列为原币金额",
              "line": "表外写有外币"}[found[0]]
    return f"{LEFT if value == AS_WRITTEN else '金额按你的认定取原币金额' if value == AS_ORIGINAL else SAID + value}（{beside}）"


class Told:
    """The answers for one sheet or file while its rows are read. ``given``: {key: value}."""

    def __init__(self, given):
        self.given = given

    def original(self, table):
        return self.given.get(("original", table))

    def cell(self, text):
        """(key, answer) for a currency as it is written, or None."""
        found = ("cell", writing(text or ""))
        return (found, self.given[found]) if found in self.given else None

    def line(self, details):
        """(key, answer) for a row whose table names a currency beside its columns alone, or None."""
        found = ("line", _named(details))
        return (found, self.given[found]) if found in self.given else None

    def of(self, outcome):
        """(key, answer) for a row as it was read, or None."""
        found = key(outcome[3])
        value = None if found is None or found[0] == "original" else self.given.get(tuple(found))
        return value and (found, value)


def left(outcome, found):
    """A row whose currency stays as its file writes it: it asks nothing any more."""
    details = {**outcome[3], "currency_basis": basis(found, AS_WRITTEN)}
    details.pop(_reader().OPEN_CURRENCY, None)
    if _question(details):
        details.pop(table_amount_sign.QUESTION)
    return (*outcome[:3], details, *outcome[4:])


def candidates(columns, found, value):
    """The columns of a row as if its file wrote the currency said, and the unit said with it."""
    from . import table_contracts, table_financial
    code, _, unit = value.partition(" ")
    name = next((item.get("source_name", "") for item in columns.get("currency", ())), "")
    columns = {**columns, "currency": [{"index": None, "source_component": code, "source_name": name, "factor": Decimal(1), "unit": "",
                                        "signed": False, "said": basis(found, value)}]}
    if unit:
        for field in {*table_financial.MONEY_FIELDS, *table_contracts.MONEY_FIELDS} & columns.keys():
            columns[field] = [{**item, "factor": UNITS[unit], "unit": unit} for item in columns[field]]
    return columns
