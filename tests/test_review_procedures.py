"""The investigation procedures the host places in the background review's task."""
from hashlib import sha256
import re

import pytest

from app import paths
from app.services import official_review_wire as wire
from app.services import case_database_review
from app.services.decisions import evidence_names, evidence_number, evidence_pair, evidence_trace, procedures


SKILLS = paths.ROOT / procedures.FOLDER
# What each procedure may name: its question's tools, rival codes and answer values.
DOMAINS = {
    "earlier-payment": {"tools": set(evidence_names.TEXT_TOOLS), "rivals": set(), "answers": set()},
    "name-meaning": {"tools": set(evidence_names.NAME_TOOLS), "rivals": set(), "answers": set()},
    "import-column": {
        "tools": {"column_profile", "column_cell", "compare_columns", "direction_balance"},
        "rivals": set(),
        "answers": {"HEADING"},
    },
    "number-link": {
        "tools": {evidence_number.TOOL, case_database_review.QUERY_TOOL},
        "rivals": set(),
        "answers": set(),
    },
    "party-account": {"tools": set(), "rivals": set(), "answers": {"HEADING", "COMPANION"}},
    "pair-correspondence": {
        "tools": set(evidence_pair.REVIEW_TOOLS),
        "rivals": set(),
        "answers": {"DEFER"},
    },
    "trace-destination": {
        "tools": {*evidence_trace.TOOLS, *evidence_trace.RECORD_TOOLS, "route_bounds"},
        "rivals": {"opening:balance"},
        "answers": {"ALL", "RANGE", "DEFER"},
    },
    "trace-counterparty": {
        "tools": set(evidence_trace.COUNTERPARTY_TOOLS) | {wire.SUBMIT},
        "rivals": {"own:self", "number:N"},
        "answers": set(evidence_trace.COUNTERPARTY_OPTIONS) | {"JSON"},
    },
}


def test_every_shipped_procedure_is_registered_with_its_bytes():
    shipped = {folder.name for folder in SKILLS.iterdir()}
    assert shipped == set(procedures.REGISTRY) == set(DOMAINS)
    for name, digest in procedures.REGISTRY.items():
        folder = SKILLS / name
        # No script, reference or asset beside it: the folder holds the one file.
        assert [item.name for item in folder.iterdir()] == ["SKILL.md"]
        assert sha256((folder / "SKILL.md").read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("name", sorted(procedures.REGISTRY))
def test_body_is_the_file_after_its_front_matter_byte_for_byte(name):
    data = procedures.path(name).read_text(encoding="utf-8")
    end = data.index("\n---\n") + len("\n---\n")
    assert procedures.body(name) == data[end:]
    block = procedures.block(name)
    assert block == procedures.BEGIN + "\n" + data[end:] + procedures.END + "\n"
    assert block.count(procedures.BEGIN) == block.count(procedures.END) == 1


@pytest.mark.parametrize("name", sorted(procedures.REGISTRY))
def test_body_names_only_what_its_question_has_and_no_original_values(name):
    domain, text = DOMAINS[name], procedures.body(name)
    assert set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", text)) <= domain["tools"]
    assert set(re.findall(r"\b[a-z]+:[a-zA-Z]+\b", text)) <= domain["rivals"]
    assert set(re.findall(r"\b[A-Z]{2,}(?:_[A-Z]+)*\b(?![a-z])", text)) <= domain["answers"]
    # Account or card numbers, amounts, dates: none belongs in a procedure.
    assert not re.search(r"\d{6,}|\d+\.\d{2}\b|\d{4}-\d{2}-\d{2}", text)


def _install(tmp_path, monkeypatch, text):
    folder = tmp_path / procedures.FOLDER / "trace-counterparty"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_bytes(text.encode("utf-8"))
    monkeypatch.setattr(paths, "BUNDLE_DIR", tmp_path)
    monkeypatch.setitem(procedures.REGISTRY, "trace-counterparty", sha256(text.encode("utf-8")).hexdigest())


@pytest.mark.parametrize("text", [
    "---\nname: trace-counterparty\ndescription: d\n---\n正文\n",  # the flag is missing
    "---\nname: other\ndescription: d\ndisable-model-invocation: true\n---\n正文\n",
    "---\nname: trace-counterparty\ndescription: d\ndisable-model-invocation: false\n---\n正文\n",
    "---\nname: trace-counterparty\ndescription: d\ndisable-model-invocation: true\nallowed-tools: x\n---\n正文\n",
    "---\nname: trace-counterparty\ndescription: d\ndisable-model-invocation: true\n---\n\n",
    "name: trace-counterparty\n正文\n",
])
def test_a_file_that_is_not_a_closed_procedure_fails_closed(tmp_path, monkeypatch, text):
    _install(tmp_path, monkeypatch, text)
    with pytest.raises(procedures.ProcedureMismatch):
        procedures.block("trace-counterparty")


def test_a_changed_or_missing_file_fails_closed(tmp_path, monkeypatch):
    text = "---\nname: trace-counterparty\ndescription: d\ndisable-model-invocation: true\n---\n正文\n"
    _install(tmp_path, monkeypatch, text)
    assert procedures.block("trace-counterparty") == procedures.BEGIN + "\n正文\n" + procedures.END + "\n"
    procedures.path("trace-counterparty").write_bytes(text.replace("正文", "正 文").encode("utf-8"))
    with pytest.raises(procedures.ProcedureMismatch):
        procedures.body("trace-counterparty")
    procedures.path("trace-counterparty").unlink()
    with pytest.raises(procedures.ProcedureMismatch):
        procedures.body("trace-counterparty")
    with pytest.raises(procedures.ProcedureMismatch):
        procedures.digest("not-registered")


def test_the_desktop_backend_ships_every_procedure(tmp_path, monkeypatch):
    from scripts import build_desktop_backend as builder

    names = [*builder.SOURCE_DOCUMENT_NAMES, "frontend/dist/index.html",
             *(f"{procedures.FOLDER}/{name}/SKILL.md" for name in procedures.REGISTRY)]
    for name in names:
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("synthetic resource", encoding="utf-8")
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    monkeypatch.setattr(builder, "STATIC_NAMES", ())
    packaged = {relative.replace("\\", "/") for _, relative in builder.resource_files()}
    assert {f"{procedures.FOLDER}/{name}/SKILL.md" for name in procedures.REGISTRY} <= packaged
