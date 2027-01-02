"""What a booking keeps in memory about the rows of a staged plan instead of reading them again."""
import pytest

from app import import_validation, importer, table_import


SOURCE = dict(row_kind=table_import.ROW_KIND, sheet="", parser_version=table_import.PROFILE)


def _row(position, sheet=""):
    return {"_source_row": position, "_source_sheet": sheet, "_source_row_kind": table_import.ROW_KIND,
            "_record_key": "a" * 64}


def test_the_manifest_answers_like_a_dictionary():
    manifest, plain = import_validation._Manifest(4), {}
    for number in (2, 4, 1, -3):
        value = b"proof" if number < 0 else tuple(bytes([number, part]) * 16 for part in range(3))
        manifest[number] = plain[number] = value
    assert dict(manifest) == plain and len(manifest) == 4 and 3 not in manifest
    for stray in (0, 3, 5, -1, 10 ** 9, "2", True, None):
        assert manifest.pop(stray, None) is None and stray not in manifest
    for number in (4, -3, 1, 2):
        assert manifest.pop(number, None) == plain.pop(number)
        assert manifest.pop(number, None) is None and dict(manifest) == plain
    assert not manifest


@pytest.mark.parametrize("position", [0, 5, "2", True, 2.0, None])
def test_the_manifest_takes_no_position_outside_its_journal(position):
    with pytest.raises(import_validation.IntegrityError):
        import_validation._Manifest(4)[position] = (b"a" * 32,) * 3


@pytest.mark.parametrize("positions,repeated", [
    ([1, 2, 5, 9], False), ([3, 1, 2], False), ([1, 2, 3, 4, 2], True), ([5, 6, 1, 6], True), ([1, 1], True), ([4, 2, 2], True)])
def test_a_source_position_is_refused_the_second_time_in_any_order(positions, repeated):
    provenance = dict(SOURCE, source_id="a" * 32, sha256="b" * 64, size_bytes=9, mode="B", mapping={}, filename="合成.csv")
    kept = []
    check = lambda: importer._provenance_metadata(provenance, "合成.csv", "B", [_row(at) for at in positions], _row_refs=kept)
    if repeated:
        with pytest.raises(importer.ImportError, match="来源行号或工作表无效"):
            check()
    else:
        check()
        assert [row["_source_row"] for row in kept] == positions
