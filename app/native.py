"""Load FundsTrace's Rust kernels and the original worksheet codecs.

The packaged desktop requires the compute module, including when the
legacy codec switch FUNDS_TRACE_NATIVE=0 is set. In a source checkout
0 selects the independent reference path, 1 requires the current build,
and an unset switch loads it when present. A binary built from different
sources never qualifies in a checkout.
"""
import json
import os
import sys

from . import code_identity

SETTING = "FUNDS_TRACE_NATIVE"
# On since 2026-12-24: imports of the packaged program gave the same records either way on the Windows acceptance machine.
ENABLED = True


def _load(setting):
    if setting not in {None, "0", "1"}:
        raise ValueError(f"{SETTING} must be 0 or 1")
    if setting == "0" or setting is None and not ENABLED:
        return None
    try:
        from . import _native
        if not getattr(sys, "frozen", False) and _native.SOURCES != code_identity.native_sources():
            raise ImportError("app/_native was built from other sources: run scripts/build_native.py")
    except ImportError:
        if setting == "1":
            raise
        return None
    return _native


module = _load(os.environ.get(SETTING))

# The desktop's new compute kernels are mandatory. The legacy setting only
# switches the older staging and worksheet codecs there. Source checkouts can
# still run the independent reference implementation for differential tests.
core = _load("1") if getattr(sys, "frozen", False) and module is None else module


def statement_json(value, *, sort_keys=False, as_bytes=False):
    """The compact UTF-8 contract of table evidence and its digest inputs."""
    if core is not None:
        try:
            return core.statement_json(value, sort_keys, as_bytes)
        except core.Declined:
            pass
    text = json.dumps(value, ensure_ascii=False, sort_keys=sort_keys, separators=(",", ":"))
    return text.encode() if as_bytes else text
