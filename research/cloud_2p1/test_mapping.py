from . import examples, mapping, oracle


def test_original():
    cases = examples.statements()
    assert set(cases) == set(oracle.IMPORT)
    assert [key for key, source in cases.items() if mapping.baseline(source)] == ["i01"]
    assert mapping.material(cases["i02"]).text == mapping.material(cases["i03"]).text
