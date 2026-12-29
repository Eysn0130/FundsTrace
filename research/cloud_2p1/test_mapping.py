from . import examples, mapping, oracle


def test_original():
    cases = examples.statements()
    assert set(cases) == set(oracle.IMPORT)
    assert [key for key, source in cases.items() if mapping.baseline(source)] == ["i01"]
    assert mapping.material(cases["i02"]).text == mapping.material(cases["i03"]).text


def test_coverage():
    for name, source in examples.statements().items():
        result = mapping.verify(source)
        assert result["choice"] == oracle.IMPORT[name], name
        assert result["rows"] == (list(range(2, 2 + len(source.rows))) if result["choice"] else [])
    assert mapping.verify(examples.MIX)["books"][1]["rows"] == [3, 5, 7]


def test_wire():
    import json
    from .wire import probe
    a, b = (examples.statements()[key] for key in ("i02", "i03"))
    votes = (("NEW", .9131), ("NONE", .8321))
    first = probe(mapping.material(a), votes, "direction")
    other = probe(mapping.material(b), (("direction", .95), ("direction", .96)))
    assert first["wire"] == other["wire"]
    assert not first["gate"]["passed"] and other["gate"]["passed"]
    assert not mapping.verify(b)["choice"]
    assert "0.9131" not in first["blind"]["prompt"]
    assert first["blind_choice"] == "direction" and not first["review_gate"]["passed"]
    assert len(first["revealed_after_blind"]) == 2
    assert len(first["transport"]) == 2
    for receipt in first["transport"].values():
        assert receipt["request_sha256"] == first["sha256"]
        assert receipt["request_bytes"] == len(first["wire"].encode())
    full = [json.loads(probe(mapping.full_packet(s), votes)["wire"]) for s in (a, b)]
    assert full[0]["questions"] == full[1]["questions"] == json.loads(first["wire"])["questions"]
    assert 'R7C3="借"' in full[0]["state"] and 'R7C3="贷"' in full[1]["state"]
    assert 'R2C4="9007199254740993.01"' in full[0]["state"]


def test_blind_variants():
    """Generate after proof freeze. Score only after both orientations are run."""
    from itertools import combinations
    results = []
    for order in combinations(range(6), 3):
        for reverse in (False, True):
            a, b = (iter(seq[::-1] if reverse else seq) for seq in (examples.A, examples.B))
            mixed = examples.Statement(examples.HEADER, tuple(next(a if i in order else b) for i in range(6)))
            checks = [mixed] + [mixed.edit(i+2, 3, {"贷": "借", "借": "贷"}[row[2]])
                                for i, row in enumerate(mixed.rows)]
            results.append([mapping.verify(s)["choice"] for s in checks])
    assert results == [["direction", *([None]*6)]] * 40


def test_wide_and_missing():
    from app.services.decisions import import_columns as ic
    columns = [ic.Column(i, "  原始列  ", ("  0001 ", "", None), None) for i in range(1, 51)]
    columns[2] = ic.Column(3, "前列", ("x"*6500, "", None), None)
    def ask(cols):
        return ic.column_material(4, cols, ["direction"], header_row=2, sample_rows=[3, 5, 8])
    packet = ask(columns)
    assert ask(columns[::-1]) == packet
    assert 3 not in packet.shown_columns and 3 in packet.review_columns
    assert 'R3C4="  0001 " R5C4="" R8C4=null' in packet.text
    assert packet.counts["columns_omitted"] >= 1 and packet.counts["values_truncated"] == 0
    columns[3] = columns[3]._replace(heading="x"*7000)
    assert ask(columns) == ic.OVER_BUDGET


def test_revoke_between_judges():
    from .wire import scripted
    from app.services.decisions import import_columns
    with scripted([("NEW", .99), ("NEW", .99)]) as (provider, records):
        outcome = import_columns.answer(provider, mapping.material(examples.MIX),
                                        active=lambda: not any(records.values()))
        assert outcome == "stale"
        assert sum(map(len, records.values())) == 1


def test_boundary_filters():
    packet = mapping.full_packet(examples.MIX)
    assert 5 not in packet.shown_columns and "000071" not in packet.text
    assert packet.review_columns == {3}
    assert packet.shown_columns == {1, 2, 3, 4, 6, 7}
    assert 'R7C3="借"' in packet.text


def test_postfreeze_twins():
    from .holdout import decks
    tasks, labels = decks()
    predictions = {k: mapping.verify(s)["choice"] for k, s in tasks.items()}
    assert len(predictions) == 24 and predictions == labels
    assert len({mapping.material(s).text for s in tasks.values()}) == 12
    assert len({mapping.full_packet(s).text for s in tasks.values()}) == 24


def test_coverage_experiment_rejects_any_budget_loss():
    from app.services.decisions import import_columns
    from dataclasses import replace
    # Target fits, other columns do not. Production reports the omission.
    too_long = replace(examples.MIX, rows=examples.MIX.rows * 15)
    assert mapping.full_packet(too_long) == import_columns.OVER_BUDGET
