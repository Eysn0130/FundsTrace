"""Selected originals must be readable at publication, not just when clicked."""
import re

import pytest

from app import analysis_snapshot
from app.services import imports, upgrade_reread
from test_canvas_carrier_click_119 import carriers, target, unavailable
from test_canvas_query import binding, call, desktop, register as grant, send  # noqa: F401


@pytest.mark.parametrize(("damage", "raw"), [
    ("absent", False), ("absent", True), ("changed", False), ("journal", False),
])
def test_qualified_answer_rechecks_the_file_even_without_raw_cells(
        client, database, desktop, make_case, monkeypatch, damage, raw):
    case = make_case("Synthetic pending citation")
    name = "equivalent.xlsx"
    source, blob = carriers(client, case)[name]
    selected = source["source_id"]
    rev = analysis_snapshot.revision(case)
    owner = binding(client, {"case_id": case, "analysis_revision": rev})
    key = grant(desktop, owner)
    summary = call(desktop, key, "summary", file=name, trade_no="PUBLIC-2", original=raw)
    assert name in summary and "40.21" in summary
    [link] = desktop.app.canvas_queries.tasks[key].facts.places.values()
    assert link.place.source == selected
    path, body = target(client, case, owner, f"ftrow:{link.place.flow}:{link.reference}")
    actual = imports._path(selected, ".xlsx")
    marker = actual.with_suffix(".held")
    update = "update import_records set record_key=? where case_id=? and source_id=? and record_no=?"
    position = [case, selected, link.place.record]
    with monkeypatch.context() as local:
        if damage == "absent":
            actual.rename(marker)
        elif damage == "changed":
            # A filesystem signature cannot certify the contents of the file.
            real = upgrade_reread._support_stamp
            old = real(selected, ".xlsx")
            actual.write_bytes(b"!" + blob[1:])
            local.setattr(upgrade_reread, "_support_stamp",
                          lambda src, ext: old if src == selected else real(src, ext))
        else:
            [entry] = database.q_raw(
                "select record_key from import_records where case_id=? and source_id=? and record_no=?", position)
            database.x(update, ["0" * 64, *position])
        try:
            assert analysis_snapshot.revision(case) == rev
            call(desktop, key, "answer", text="[[R1]]", status=409)
        finally:
            if damage == "absent":
                marker.rename(actual)
            elif damage == "changed":
                actual.write_bytes(blob)
            else:
                database.x(update, [entry["record_key"], *position])
    unavailable(client.post(path, json=body))
    call(desktop, key, "answer", text="[[R1]]", status=409)
    send(desktop, {"method": "revoke", "grant": key})
    fresh = grant(desktop, owner)
    call(desktop, fresh, "summary", file=name, trade_no="PUBLIC-2", original=raw)
    answer = call(desktop, fresh, "answer", text="[[R1]]")
    [href] = re.findall(r"\]\((ftrow:[^)]+)\)", answer)
    assert link.reference not in href
    route, request = target(client, case, owner, href)
    assert client.post(route, json=request).status_code == 200
