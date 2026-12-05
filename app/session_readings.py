"""The session readings a prepared import records, and the gate a former session passes at commit.

Each reading here is versioned on the prepared session (its ``session_key``)
and recorded with a committed source (importer.SOURCE_READINGS). A ready
session saved before a reading commits only what its own preview read: at
commit the source is read again with each such reading off, one at a time and
then all of them off together (the preview the session really saw), every
comparison made before any answer is chosen, each by the rows it writes. When
a reading changed the rows, the session is asked for a new preview: under that
reading's own code when it is the only one, else under ``REPREVIEW`` naming
them all (a set of readings can change the rows together though each alone
does not).
"""
from dataclasses import dataclass

from . import importer, long_number_reading, table_import, table_structure_reading

REPREVIEW = "reading_repreview"


@dataclass(frozen=True)
class Reading:
    name: str  # its importer.SOURCE_READINGS key
    session_key: str
    version: int
    repreview: str  # the code when it alone changed a former session's rows
    message: str
    label: str
    option: str  # the imports._parse switch that turns it off

    def applies(self, plan):
        """Whether the reading can read this source otherwise (its table plan)."""
        plan = plan or {}
        if self.name == table_structure_reading.RECEIPT_KEY:
            return plan.get("profile") in (*table_import.READING_PROFILES, *table_import.ARCHIVE_STRUCTURE_PROFILES)
        if self.name == long_number_reading.RECEIPT_KEY:
            return long_number_reading.applies(plan)
        return True


REGISTRY = (
    Reading(table_structure_reading.RECEIPT_KEY, table_structure_reading.SESSION_KEY, table_structure_reading.VERSION,
            table_structure_reading.REPREVIEW, table_structure_reading.REPREVIEW_MESSAGE,
            "表头、表尾和本方账号的读法", "structure_reading"),
    Reading(long_number_reading.RECEIPT_KEY, long_number_reading.SESSION_KEY, long_number_reading.VERSION,
            long_number_reading.REPREVIEW, long_number_reading.REPREVIEW_MESSAGE, long_number_reading.LABEL,
            "long_numbers"),
)
assert {reading.name for reading in REGISTRY} <= set(importer.SOURCE_READINGS)

MESSAGE = ("原表的读法已更新（" + "；".join(reading.label for reading in REGISTRY)
           + "），其中几项一同改变了旧预览中的行。请按同一原件重新预览后确认。")


def stale(request):
    """The readings a saved session was prepared without."""
    return [reading for reading in REGISTRY if request.get(reading.session_key) != reading.version]


def code(changed):
    """The answer for a former session these readings changed."""
    return changed[0].repreview if len(changed) == 1 else REPREVIEW
