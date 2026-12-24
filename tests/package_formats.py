"""Case package format expectations shared by the package tests.

A case whose sources record a session-level reading (import_sources.
readings_json) exports format 10 (12 with the unnamed_numbers layer; 11 is trace_state) and
declares its layers in meta.json:
"readings", with "mirror" (format 8's same-pair tables) and "same_side"
(format 9's data) when it carries them, over its base format. The older
tests state the format such a package would have had through layered().
"""
import io
import json
import tempfile
from pathlib import Path

READINGS_FORMAT = 10


def layered(meta):
    """The format a package would have without its readings layer: 9, 8 or its base format."""
    if "layers" not in meta:
        return meta["format"]
    layers = meta["layers"]
    return 9 if "same_side" in layers else 8 if "mirror" in layers else meta["base_format"]


def without_readings(members):
    """``members`` (name: bytes) as written before format 10: no readings column and no declared layers.

    Nor the unnamed_numbers layer of format 12 (its two tables), which came later still."""
    from app import duckdb_engine
    meta = json.loads(members["meta.json"])
    if "layers" not in meta:
        return members
    for table in ("source_number_unnamed", "source_number_unnamed_cells"):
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


def package_meta(content):
    import zipfile
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return json.loads(archive.read("meta.json"))
