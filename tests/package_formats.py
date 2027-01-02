"""Case package format expectations shared by the package tests.

A case whose sources record a session-level reading (import_sources.
readings_json) exports format 10 (12 with the unnamed_numbers layer; 11 is trace_state) and
declares its layers in meta.json:
"readings", with "mirror" (format 8's same-pair tables) and "same_side"
(format 9's data) when it carries them, over its base format. The older
tests state the format such a package would have had through layered().
"""
import hashlib
import io
import json
import tempfile
import zipfile
from pathlib import Path

READINGS_FORMAT = 10


def layered(meta):
    """The format a package would have without its readings layer: 9, 8 or its base format."""
    if "layers" not in meta:
        return meta["format"]
    layers = meta["layers"]
    return 9 if "same_side" in layers else 8 if "mirror" in layers else meta["base_format"]


def uncelled(meta):
    """(format, layers) as they would be without the identity_cells layer, which any case of a table has."""
    from app import case_packages
    if "layers" not in meta:  # formats up to 9 declare none
        return meta["format"], []
    layers = [layer for layer in meta["layers"] if layer != "identity_cells"]
    return max((case_packages.PACKAGE_LAYERS[layer] for layer in layers), default=meta["base_format"]), layers


def without_readings(members):
    """``members`` (name: bytes) as written before format 10: no readings column and no declared layers.

    Nor the layers of formats 12 and 13 (unnamed_numbers, identity_cells), which came later still."""
    from app import duckdb_engine
    meta = json.loads(members["meta.json"])
    if "layers" not in meta:
        return members
    for table in ("source_number_unnamed", "source_number_unnamed_cells", "import_identity_cells"):
        members.pop(f"{table}.parquet", None)
    if "import_sources.parquet" not in members or "readings" not in meta["layers"]:
        meta["format"] = layered(meta)
        meta.pop("layers")
        if meta["format"] not in (8, 9):
            meta.pop("base_format")
        members["meta.json"] = json.dumps(meta).encode()
        return members
    with tempfile.TemporaryDirectory() as directory:
        source, target = Path(directory) / "in.parquet", Path(directory) / "out.parquet"
        source.write_bytes(members["import_sources.parquet"])
        with duckdb_engine.connect() as con:
            con.execute(f"copy (select * exclude (readings_json) from read_parquet('{source}')) to '{target}' (format parquet)")
        members["import_sources.parquet"] = target.read_bytes()
    meta["format"] = layered(meta)
    meta.pop("layers")
    if meta["format"] not in (8, 9):
        meta.pop("base_format")
    members["meta.json"] = json.dumps(meta).encode()
    return members


def without_cells(content, *, listed=()):
    """A package as written before the "identity_cells" layer: neither the cells nor the layer, and in meta.json the
    ``listed`` own cards, which such a package named instead."""
    from app import case_packages
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    meta = json.loads(members["meta.json"])
    meta.pop(case_packages.WITHOUT_CELLS, None)
    if members.pop("import_identity_cells.parquet", None):
        meta["layers"].remove("identity_cells")
    meta["format"], meta["layers"] = uncelled(meta)
    if not meta["layers"]:
        del meta["layers"]
        if meta["format"] not in (8, 9):
            meta.pop("base_format", None)
    if listed:
        meta["listed_own_cards"] = [list(pair) for pair in listed]
    members["meta.json"] = json.dumps(meta).encode()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return resealed(stream.getvalue())


def package_meta(content):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return json.loads(archive.read("meta.json"))


def resealed(content):
    """A package whose members a test changed, with its whole-content digest worked out again.

    Without this every changed package would be refused for the digest alone, and the check
    the test is about would never be reached."""
    from app import case_packages
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    try:
        meta = json.loads(members.get("meta.json", b"null"))
    except ValueError:
        return content
    if not isinstance(meta, dict) or case_packages.CONTENT_DIGEST not in meta:
        return content
    digests = {name: hashlib.sha256(data).hexdigest() for name, data in members.items() if name != "meta.json"}
    meta[case_packages.CONTENT_DIGEST] = case_packages._content_digest(meta, digests)
    members["meta.json"] = json.dumps(meta).encode()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return stream.getvalue()
