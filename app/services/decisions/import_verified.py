"""Column uses the whole-column check decides by itself, with no model asked.

After the balance-chain rule, each column the preview still leaves open is read
as the one use its heading allows and put to the check a model's answer would
face (`import_assessed.verify`): every written cell carries the use, every
other column is excluded and money closes the balance. A path of that check is
taken here only while `calibration.RULE_PATHS` holds its count of wrong columns
it refused on real originals. The decision is a rule's: it reads the same on
every computer, is recorded as one and can be withdrawn.

Identity, balance, serial number, summary and channel are not decided here.
A summary or channel changes no amount but still tells some rows apart, and a
balance or serial number adopted in one import and not in another would tell
two copies of one posting apart.
"""
import logging

from ... import table_import
from . import calibration, import_agreement, import_assessed
from .import_assessed import CHAIN, CHAINED, CLAIM, RULE_VERSION, WHOLE, _chain, _roles

BASIS = "rule_column_proof"
FIELDS = ("amount", "income_amt", "expense_amt", "trade_time", "time_part", "currency")
# Uses told by the column alone: pages of one table under one heading row are read alike or not at all.
_TABLE_WIDE = ("currency", "time_part")
_log = logging.getLogger(__name__)


def path(field):
    return f"{field}__{CHAIN if field in CHAINED else WHOLE}"


def paths(field):
    """Every path a rule may take `field` on. A time borne out by its heading alone is counted and opened apart, and so
    are the headings only this rule knows to name the posting (款项发生日). What an answer alone can tell is none of them."""
    if field != "trade_time":
        return (path(field),)
    return tuple(f"{field}__{known}{kind}" for known in ("", "unfamiliar_") for kind in (WHOLE, import_assessed.ONLY_DATE))


def open_paths():
    """{path: the fewest ledger rows it is decided on} of the paths open now."""
    found = {name: calibration.rule_path("import", CLAIM, name, RULE_VERSION) for field in FIELDS for name in paths(field)}
    return {name: entry.least_rows for name, entry in found.items() if entry}


def _written(region, column):
    return any(text is not None and str(text).strip() for text in region.cells.get(column, ()))


def settle(region, fields, profile, least=None):
    """{field: (column, `claims.Verified`)} of the open `fields` this region decides, all read together.

    `least` is `open_paths()` unless the caller counts paths that are not open yet."""
    from . import import_queue

    least = open_paths() if least is None else least
    if not region:
        return {}
    least = {name for name, rows in least.items() if len(region.rows) >= rows}
    asked = [field for field in FIELDS if field in fields and least.intersection(paths(field))]
    named = {field: [] for field in asked}
    for column in sorted(region.cells):
        if column in region.decided or not _written(region, column):
            continue
        heading = region.headings.get(column, "")
        uses = set(import_queue._open_uses(heading, profile))
        if import_assessed._names_posting(heading, profile):
            uses.add("trade_time")
        for field in named:
            if field in uses:
                named[field].append(column)
    # Two columns whose headings allow one use: only the check can exclude one of them.
    chosen = {}
    for field, columns in named.items():
        if len(columns) > 1:
            columns = [n for n in columns if import_assessed.verify(region, field, n, profile).supported]
        if len(columns) == 1:
            chosen[field] = columns[0]
    taken = list(chosen.values())
    chosen = {field: column for field, column in chosen.items() if taken.count(column) == 1
              and not any(other != field and other in table_import._MODEL_COVERS[field] for other in chosen)}
    # Every choice is checked beside all the others; one that falls is taken from their ground too.
    while chosen:
        checks, joint = {}, region._replace(decided={**region.decided, **{n: use for use, n in chosen.items()}})
        for field, column in chosen.items():
            beside = joint._replace(decided={n: use for n, use in joint.decided.items() if n != column})
            check = import_assessed.verify(beside, field, column, profile)
            if check.supported and check.path in least and (field != "currency" or _chain(joint, _roles(joint))[1] is not False):
                checks[field] = column, check
        if len(checks) == len(chosen):
            return checks
        chosen = {field: chosen[field] for field in checks}
    return {}


def columns(settled):
    return {field: column for field, (column, _check) in settled.items()}


def _alike(found, regions, settled):
    """Leave a table-wide use out where another page under the same headings does not read the same column so."""
    pages = {}
    for (member, header), headings in regions.items():
        pages.setdefault((member, headings), []).append((member, header))
    left = {}
    for keys in pages.values():
        for field in _TABLE_WIDE:
            read = {columns(settled.get(key, {})).get(field) for key in keys}
            if len(read) > 1:
                for key in keys:
                    left.setdefault(key, set()).add(field)
    return {key: tuple(field for field in fields if field not in left.get(key, ())) for key, fields in found.items()}


def apply(case_id, import_id, preview):
    """The preview read again with the columns the open paths decide, or the preview itself.

    All of an upload's columns enter together, over one record of the rows it accepted before them, or none does:
    they stay open and are asked about as before."""
    from .. import imports
    from ..cases import ServiceError
    from . import import_queue

    least = open_paths()
    layout = import_queue._layout(case_id, import_id, preview) if least else None
    if layout is None:
        return preview
    session, manifest, revision, members, regions, _reserved, open_cells = layout
    if not import_queue._live(case_id, import_id, revision):
        return preview
    profile = imports._table_profile(session)
    ends = import_queue._region_ends(manifest, preview.get("table_summary") or {})
    asked = [(key, fields) for key, fields, _targets, _private, _held_back in open_cells
             if any(least.keys() & paths(field) for field in fields if field in FIELDS) and key in ends and ends[key] > key[1]]
    read = {}
    for key, fields in import_queue._affordable(preview, asked):
        scope = {"source_sha256": session["sha256"], "member_path": key[0], "header_row": key[1],
                 "region_last_row": ends[key], "preview_revision": revision}
        if region := import_queue._whole_region(case_id, import_id, scope):
            read[key] = scope, region, fields
    settled = {key: settle(region, fields, profile) for key, (_scope, region, fields) in read.items()}
    if not any(settled.values()):
        return preview
    labels = _headings(preview, ends)
    narrowed = _alike({key: fields for key, (_scope, _region, fields) in read.items()}, labels, settled)
    receipts = []
    try:
        base = import_assessed.standing(session)
    except (ServiceError, table_import.TableImportError):
        # The kept original does not read as the preview did: its columns stay open.
        return preview
    for key, (scope, region, fields) in read.items():
        if narrowed[key] != tuple(fields):
            settled[key] = settle(region, narrowed[key], profile)
        header = import_queue._header_digest(region.headings)
        chosen = columns(settled[key])
        if any(import_agreement.withdrawn(header, field, column) for field, column in chosen.items()):
            # What was read beside a column the user took back does not stand either.
            continue
        for field, (column, check) in settled[key].items():
            position = f"{revision[:12]}:{members.index(key[0])}:{key[1]}:{field}"
            entry = calibration.rule_path("import", CLAIM, check.path, RULE_VERSION)
            import_queue._stage(case_id, import_id, revision, position, {
                "kind": "column_use_decision", "version": 1, "scope": scope, "field": field, "column": column,
                "heading_sha256": import_queue._heading_digest(region.headings[column]), "header_sha256": header,
                "basis": BASIS, "admission": "auto", "agreement": {"admitted": True, "reason": None},
                "proof": {**import_assessed.proof(check, base, entry), "level": import_assessed.RULED,
                          "fields": list(narrowed[key]), "columns": chosen},
                "first": [], "review": None, "material_sha256": header, "material_counts": {},
                "runtime_revision": None, "gate": {}})
            receipts.append(position)
    if not receipts:
        return preview
    try:
        return import_queue._admit_rules(case_id, import_id, preview, revision, receipts)
    except ServiceError as refused:
        if not import_queue._live(case_id, import_id, revision):
            raise
        _log.info("verified columns not applied: %s", refused.code)
        return preview


def _headings(preview, ends):
    """{(member, heading row): its heading labels} of every table page the preview read."""
    documents = {document["member_path"]: document
                 for document in (preview.get("table_summary") or {}).get("documents", ())}
    found = {}
    for member, header in ends:
        document = documents.get(member) or {}
        labels = (document.get("region_columns") or {}).get(str(header))
        found[member, header] = tuple(labels if isinstance(labels, list) else document.get("columns") or ())
    return found


def holds(region, staged, profile):
    """Whether the retained original still decides this staged column, beside the same others, the same way."""
    proof = staged["proof"]
    settled = settle(region, proof["fields"], profile)
    column, check = settled.get(staged["field"], (None, None))
    return (column == staged["column"] and columns(settled) == proof["columns"]
            and (check.claim, check.path, check.scope_digest) == (proof["claim"], proof["path"], proof["scope_digest"]))
