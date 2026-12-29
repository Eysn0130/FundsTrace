"""The investigation procedures the background review reads, delivered by the host.

Each procedure is a skill file in the DeepSeek Harness format (a front matter,
then the body) shipped under `resources/review-skills/<name>/SKILL.md`. The
review does not let the Harness load it natively: native loading writes the
review's temporary folder and the install folder into what the model sees, so
the same question would not give the same bytes. The host instead places the
body, byte for byte, between two fixed lines of the task (`block`).

A file is used only when its bytes match the digest registered here; any
other file fails closed (`ProcedureMismatch`), and the question then goes
without the tool round. A change to a procedure is a change to what the model
sees: update the digest in the same change, and calibrate again.
"""
from hashlib import sha256

from ... import paths


# How a procedure reaches the model. Goes into the framework digest and the receipt.
DELIVERY = "host-inline-v1"
# The two lines around the body. Model-visible: frozen with the framework digest.
BEGIN = "【调查规程开始】"
END = "【调查规程结束】"
FOLDER = "resources/review-skills"
# Every procedure the review may deliver, by name: the digest of the whole file.
REGISTRY = {
    # Which earlier payment a remark speaks of, and what the other party's name stands for (`evidence_names`).
    "earlier-payment": "9b633170202ebaf19acfacb39c8a33bf4bec6b7b04bad80b295897c102ec09d2",
    "name-meaning": "c26ee10c1f90f670beee2abdfd46767bcbdc150b56837e349280388f5955e487",
    "import-column": "d5e6ef4ce289ce04a13342a194fac7b7ce82a31229e3edcf578dece4f4a42c01",
    # Is a number the case has no book for another number of a book it has (same transaction, tracing).
    "number-link": "384caef0948e9064097624be78ee170610701a4d38e5a3843df822a6f4faf6d7",
    # Does a heading of a new table name the other party's account (import, `heading_meaning.PARTY_ACCOUNT`).
    "party-account": "f81de05c301d93a3721366f48776aca9c8430e66bfabab9d59791b18967f59f4",
    "pair-correspondence": "87ea1412c726174e78e920fc3123eed14c552470e115b1727b01a40eeddbcd62",
    "trace-counterparty": "10fc5d0484be641bac731c11549c5361a5c2e5c0048663ab3bf4aa4074e962be",
    "trace-destination": "6795d24b2615281222123176d4374a79c1e3e370f3a70fea2a7e3a90be394f25",
}
# The only front matter a procedure carries. The flag keeps it out of any
# catalog a Harness would offer the model, should it ever be loaded natively.
_FLAG = ("disable-model-invocation", "true")


class ProcedureMismatch(Exception):
    """The shipped file is absent, not the registered bytes, or not a closed procedure."""


def path(name):
    return paths.BUNDLE_DIR / FOLDER / name / "SKILL.md"


def digest(name):
    """The registered digest of the procedure `name`."""
    if name not in REGISTRY:
        raise ProcedureMismatch(f"no procedure {name!r}")
    return REGISTRY[name]


def body(name):
    """The body of the procedure `name`, exactly as the file has it after its front matter."""
    expected = digest(name)
    try:
        data = path(name).read_bytes()
    except OSError as error:
        raise ProcedureMismatch(f"procedure {name!r} unreadable") from error
    if sha256(data).hexdigest() != expected:
        raise ProcedureMismatch(f"procedure {name!r} is not the registered file")
    text = data.decode("utf-8")
    head, mark, rest = text.partition("\n---\n")
    if not text.startswith("---\n") or not mark:
        raise ProcedureMismatch(f"procedure {name!r} has no front matter")
    fields = {}
    for line in head[len("---\n"):].split("\n"):
        key, colon, value = line.partition(": ")
        if not colon or key in fields:
            raise ProcedureMismatch(f"procedure {name!r} has a malformed front matter")
        fields[key] = value
    if (set(fields) != {"name", "description", _FLAG[0]} or fields["name"] != name
            or not fields["description"].strip() or fields[_FLAG[0]] != _FLAG[1]):
        raise ProcedureMismatch(f"procedure {name!r} has an unexpected front matter")
    if not rest.strip():
        raise ProcedureMismatch(f"procedure {name!r} has no body")
    return rest


def block(name):
    """The procedure as the task carries it: the fixed opening line, the body, the fixed closing line."""
    text = body(name)
    return BEGIN + "\n" + text + ("" if text.endswith("\n") else "\n") + END + "\n"
