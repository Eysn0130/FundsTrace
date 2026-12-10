"""Whether a unit cue the former reading found in a record row is only a closed narrative phrase (R1).

Advisor's ruling of 2026-12-10 on 8b303ad: unit-statement-reading-v1 releases
affirmatively, never by a list of what a statement must not hold. A cell's
cue is released when, once every closed narrative phrase is removed from the
text as written (以实际为准, 以账户余额为主, 不足以, 可以 …), the former
reading's cues (table_movement_units._statement and _note_unit_cue, called
unchanged) find nothing in what is left. The phrases hold neither digits nor
letters. Anything else reads exactly as the former reading; no string is set
aside and no further check is added.

Pure functions over text; no state, no configuration.
"""
import re
from functools import lru_cache

# The closed narrative phrases (advisor's list of 2026-12-10). Each is Chinese only.
NARRATIVE_PHRASES = (
    r"以[一-鿿]{1,8}为(?:准|主)",
    r"不?足以",
    r"可以", r"难以", r"予以", r"加以", r"用以", r"借以", r"据以", r"以便", r"以免", r"以及", r"所以", r"得以",
)
_PHRASES = re.compile("|".join(NARRATIVE_PHRASES))


def without_phrases(text):
    """The text with every closed narrative phrase removed."""
    return _PHRASES.sub("", text) if isinstance(text, str) else text


@lru_cache(maxsize=65536)
def release(text):
    """Whether the former cue finds nothing once the closed narrative phrases are removed."""
    if not isinstance(text, str) or not _PHRASES.search(text):
        return False
    from . import table_movement_units as units
    rest = without_phrases(text)
    return not (units._statement(rest) or units._note_unit_cue(rest))
