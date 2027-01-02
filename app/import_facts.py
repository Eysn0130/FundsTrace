"""The facts each row of a statement leaves for the decisions over the whole table, held in little memory.

A row leaves about a hundred facts, and nearly all repeat those of other rows. With the Rust module each row holds
only the few that differ and shares the rest; it reads like the dict it was made from, which is the counterpart.
"""
from . import native


def keeper():
    """What holds the facts of one reading of a source: it takes a row's dict and returns what stands for it."""
    if native.module is None:
        return lambda facts: facts
    keep, declined = native.module.Facts().keep, native.module.Declined

    def kept(facts):
        try:
            return keep(facts)
        except declined:
            return facts
    return kept
