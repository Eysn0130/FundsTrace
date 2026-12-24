"""The Rust module of native/ and the switch between it and the Python code it repeats.

The Python code defines every result. ``module`` returns the same values faster and
raises ``module.Declined`` for any input it does not reproduce exactly, so a caller
tries it first and otherwise runs its own Python code.

FUNDS_TRACE_NATIVE=1 uses the Rust module and fails where it is missing, 0 uses only
Python. Unset, ENABLED decides, and a missing module (a source checkout that did not
run scripts/build_native.py) leaves everything to Python.
"""
import os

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
    except ImportError:
        if setting == "1":
            raise
        return None
    return _native


module = _load(os.environ.get(SETTING))
