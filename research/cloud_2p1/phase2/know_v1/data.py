"""Committed synthetic inputs. Discovery and validation have no access to unseen labels."""
import json
from pathlib import Path

from ..engine import PRIVATE, require
from ..fresh import binary, digest, read

HERE = Path(__file__).resolve().parent
ROOT = PRIVATE / "know_v1"
INPUTS = ROOT / "publication-v1"
PIN = "3fd5b526306413c64ab85cfc898aced82813b525e598350f2b9f71caf0f41c15"


def index():
    raw = (HERE / "publication.json").read_bytes()
    require(digest(raw) == PIN, "publication changed")
    return json.loads(raw)


def packets(split):
    require(split in ("discovery", "validation", "unseen"), "unknown set")
    if split == "unseen":
        from .lock import verify
        verify()
    expected = index()["digests"][split]
    values = read(INPUTS / f"{split}-packets.json")
    require(digest(binary(values)) == expected["packets"] and len(values) == expected["count"], "changed questions")
    return values


def open_reference(split):
    require(split in ("discovery", "validation"), "closed reference")
    values = read(INPUTS / f"{split}-truth.json")
    require(digest(binary(values)) == index()["digests"][split]["truth"]
            and values.keys() == packets(split).keys(), "changed tests")
    return values
