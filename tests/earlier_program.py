"""Uploads read and recorded as the program before F84 and F85 did.

Table-structure reading v12 and amount-sign reading v9 (user ruling of
2026-12-24) no longer let a cell choose how a table is read, so no new upload
is read as a bank 39-column workbook of v181. Cases still hold such sources:
the tests of their rules register them after ``earlier_program``.
"""
from app import table_amount_sign, table_structure_reading
from app.services import imports


def earlier_program(monkeypatch):
    """For the rest of the test, or of ``with monkeypatch.context() as former``."""
    monkeypatch.setattr(table_structure_reading, "fixed_headings", lambda: False)
    monkeypatch.setattr(table_structure_reading, "_since", lambda version: (
        10 if table_structure_reading._ACTIVE.get() is True else table_structure_reading._ACTIVE.get()) >= version)
    monkeypatch.setattr(table_structure_reading, "VERSION", 10)
    monkeypatch.setattr(table_structure_reading, "POLICY", "table-structure-reading-v10")
    monkeypatch.setattr(table_amount_sign, "VERSION", 7)
    monkeypatch.setattr(table_amount_sign, "READING", "amount-sign-reading-v7")
    for reading in (table_structure_reading, table_amount_sign):
        monkeypatch.setitem(imports._READING_GATES, reading.RECEIPT_KEY, (reading.VERSION, reading.REPREVIEW))
