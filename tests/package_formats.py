"""Case package format expectations shared by the package tests.

A case whose sources record a session-level reading (import_sources.
readings_json) exports format 10. It records the format the package would
otherwise have: its base format, or 8 or 9 as readings_layer. The package's
other rules read that format, so the older tests state it through layered().
"""
import io
import json
import tempfile
from pathlib import Path

READINGS_FORMAT = 10


def layered(meta):
    """The format a package's rules read: under format 10, its readings layer or base format."""
    if meta["format"] == READINGS_FORMAT:
        return meta.get("readings_layer", meta["base_format"])
    return meta["format"]


def without_readings(members):
    """``members`` (name: bytes) as written before format 10: no readings column and no readings layer."""
    import duckdb
    meta = json.loads(members["meta.json"])
    if meta.get("format") != READINGS_FORMAT:
        return members
    with tempfile.TemporaryDirectory() as directory:
        source, target = Path(directory) / "in.parquet", Path(directory) / "out.parquet"
        source.write_bytes(members["import_sources.parquet"])
        with duckdb.connect() as con:
            con.execute(f"copy (select * exclude (readings_json) from read_parquet('{source}')) to '{target}' (format parquet)")
        members["import_sources.parquet"] = target.read_bytes()
    meta["format"] = meta.pop("readings_layer", None) or meta["base_format"]
    if meta["format"] not in (8, 9):
        meta.pop("base_format")
    members["meta.json"] = json.dumps(meta).encode()
    return members


def package_meta(content):
    import zipfile
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return json.loads(archive.read("meta.json"))
