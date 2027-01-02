"""A small case's flows, resolved once for a read that asks for them many times.

``effective_flows`` and ``effective_visible_flows`` are views over every rule that decides which records count
and whose they are. Preparing such a statement takes 0.1 to 0.2 seconds whatever the case holds, and the canvas
issues nine: a case of twenty records opened in a second and a half. The case's totals, its lists and an account's
page ask several times too. Inside its private read snapshot the case's
rows are read once into temporary tables of the views' own names, which that connection finds first; the
statements stay as they are. The macros that compute chosen records alone (``scoped_flows``) read the tables too.
The tables hold the snapshot's rows and go with its connection: nothing is written to the case, shared with
another reader or kept for the next one.
"""
import re
from contextlib import contextmanager, suppress
from functools import wraps

import duckdb

from . import db

# A page's copy: beyond this it costs more memory than the preparation costs time. (A rebuild goes by its room, ``kept``.)
MOST_RECORDS = 20_000
# A transaction's card asks 170 to 300 times: a second for the copy of so many records saves it eight.
CARD_RECORDS = 100_000

_LEDGER = "source_counter_account,source_counter_name,source_counter_bank,source_own_card,source_counter_id"


def lay_out(case_id, most=None):
    """Resolve the flows of ``case_id`` in the read snapshot just entered; every statement of it must read that case.

    A larger case, or one for which there is no memory now, keeps reading the views."""
    if not db.in_read_snapshot():
        return False
    [held] = db.q_raw("""select (select count(*) from flows where case_id=$1) records,
        exists(select 1 from import_records where case_id=$1 and disposition='cancelled') cancelled""", [case_id])
    if held["records"] > (MOST_RECORDS if most is None else most):
        return False
    if held["records"] > MOST_RECORDS:
        from . import ledger_navigation
        # Three tables of about 630 bytes a record: the room of two copies.
        if 2 * held["records"] > ledger_navigation._copy_room():
            return False
    source = "case_source_effective_flows" if held["cancelled"] else "case_uncancelled_flows"
    try:
        db.snapshot_table("source_effective_flows", f"select * from {source}(?)", [case_id])
        effective = [row["id"] for row in db.q_raw("select id from source_effective_flows")]
        db.snapshot_table("effective_visible_flows", "select * from case_visible_flows(?,?::bigint[])", [case_id, effective])
        db.snapshot_table("effective_flows", f"""select * exclude({_LEDGER}) from effective_visible_flows
            where id in (select id from source_effective_flows)""")
        for view, names in (("effective_flows", ("effective_flows_among",)),
                            ("effective_visible_flows", ("effective_visible_flows_among", "visible_flow_rows"))):
            for name in names:
                db.snapshot_macro(f"{name}(cid,ids)",
                                  f"select * from {view} where case_id=cid and id in (select unnest(ids::bigint[]))")
        db.snapshot_macro("case_source_effective_flows(cid)", "select * from source_effective_flows where case_id=cid")
        db.snapshot_table("effective_main_accounts", "select * from effective_main_accounts where case_id=?", [case_id])
    except duckdb.OutOfMemoryException:
        db.restart_snapshot()
        return False
    return True


def selected(source, params):
    """``(sql, params)`` reading the same records as ``source``, which is computed once where the case is laid out.

    Facts have been read by now, so want of memory here fails the read, as it does in the statements it stands for."""
    kept = db.snapshot_tables()
    if "effective_flows" not in kept:
        return source, params
    name = next((name for name, read in kept.items() if read == (source, list(params))), None)
    if name is None:
        name = f"selected_flows_{len(kept)}"
        db.snapshot_table(name, source, params)
    return f"select * from {name}", []


# The relations a rebuild reads again and again, as ``db.case_flows`` and its like write them for one case.
_ASKED = ("case_effective_flows", "case_source_effective_flows", "case_uncancelled_flows")
# Views of every case, kept for the one where the statement binds that case alone.
_VIEWS = ("ledger_key_flows", "ledger_book_flows")
_BINDS = re.compile(r"(\bcase_id\s*=\s*)?\?", re.I)
_NAME = re.compile(r"[a-z_]\w*", re.I)
_READS = re.compile(r"\s*(?:select|values|explain(?!\s+analy[sz]e)|set|pragma)\b", re.I)
_WRITES = re.compile(r"\s*(?:insert\s+(?:or\s+\w+\s+)?into|update|delete\s+from|drop\s+table(?:\s+if\s+exists)?"
                     r"|create\s+(?:or\s+replace\s+)?(?:temp(?:orary)?\s+)?table(?:\s+if\s+not\s+exists)?)\s+"
                     r"(?:(?:temp|main)\.)?([a-z_]\w*)(?![\w.\"])", re.I)
_ROWS = re.compile(r"\b(?:with|select)\b.*", re.I | re.S)
_CHANGES = re.compile(r"\b(?:insert|update|delete|merge)\b", re.I)
# Nothing but reading passes by ``Kept`` unseen.
_HARMLESS = frozenset(("extract_statements", "description", "fetchall", "fetchone", "fetchmany", "fetch_df_chunk", "fetchdf",
                       "df", "interrupt"))
# The engine frees the blocks of a dropped table only when the outer transaction ends, and a re-read rebuilds once for
# every file in one: beyond this part of its limit the views are read.
_SHARE = 16
_WORTHWHILE = 3
_TEXTS = "summary,channel,trade_no,payer_name,payer_account,payer_bank,payee_name,payee_account,payee_bank,self_account,self_name"
# The tests compare every kept table with its view before it goes (tests/conftest.py).
verify = False


def kept_for_rebuild(rebuild):
    """Decorate the rebuild of one case: it runs within ``kept``."""
    @wraps(rebuild)
    def keeping(case_id, *arguments, **options):
        with kept(case_id):
            return rebuild(case_id, *arguments, **options)
    return keeping


@contextmanager
def kept(case_id):
    """Within one rebuild of a case, in the caller's transaction, read its resolved rows once between two writes.

    Preparing a statement over these views takes most of its time, whatever the case holds, and a rebuild asks them
    hundreds of times; of 100,000 records it takes as long again to compute them. ``Kept`` stands for the shared
    connection until the block ends, and nothing of it lasts longer. A case too large for its room (``Kept._room``)
    reads the views."""
    state = db._transaction_state
    if (getattr(state, "kept", None) is not None or db.in_read_snapshot() or not getattr(state, "depth", 0)
            or getattr(state, "as_written", None) is not None):
        yield
        return
    connection = db.con()
    # Measured of the widest relation: the texts, as long as they are, and some 440 bytes a record beside them.
    [(size,)] = connection.execute(f"""select count(*)*440+coalesce(sum(strlen(concat({_TEXTS}))),0)
        from flows where case_id=?""", [case_id]).fetchall()
    if not size:
        yield
        return
    rows = state.kept = Kept(connection, case_id, int(size))
    try:
        yield
    except BaseException:
        # The transaction ends with the failure and takes the tables with it, unless a caller goes on in it.
        state.kept = None
        with suppress(duckdb.Error):
            rows.close(check=False)
        raise
    state.kept = None
    rows.close()


class Kept:
    """The shared connection, for the thread of one rebuild.

    A query that names a relation of ``_ASKED`` or ``_VIEWS`` for this very case reads a temporary table of its rows.
    Every statement of the rebuild passes here, so the one rule stands here too: before a statement writes to a table
    that a kept relation is computed from, that relation goes, and the statement itself reads it as it is defined;
    before one this cannot read, all go."""

    def __init__(self, connection, case_id, size):
        self._shared = connection
        self._case, self._size = int(case_id), size  # Bytes of one table, at most.
        self._full = self._begun = False
        self._tables = {}
        self._inputs = None
        self._compared = set()
        self._asked = re.compile(rf"\b(?<![.\"])(?:({'|'.join(_ASKED)})\({self._case}\)|({'|'.join(_VIEWS)})\b(?![.\"(]))")

    def __getattr__(self, name):
        if name not in _HARMLESS:
            self.forget()
        return getattr(self._shared, name)

    def execute(self, sql, *parameters):
        if not isinstance(sql, str) or ";" in sql and len(self._shared.extract_statements(sql)) != 1:
            self.forget()
            return self._shared.execute(sql, *parameters)
        reads = bool(_READS.match(sql) or sql.lstrip()[:4].lower() == "with" and not _CHANGES.search(sql))
        written = None
        if not reads:
            found = _WRITES.match(sql)
            written = found[1].lower() if found else None
            self.forget(written)
        # A table made for a statement that writes to its inputs would be outdated once that statement ends.
        views = self._one_case(sql, *parameters)
        keeps = reads or written is not None
        text = self._asked.sub(lambda asked: self._table(asked) if keeps and (asked[1] or views) and (
            reads or written not in self._read(asked[1] or asked[2])) else asked[0], sql)
        if verify and text != sql and sql not in self._compared:
            self._compared.add(sql)
            self._compare(*(one if reads else _ROWS.search(one)[0] for one in (sql, text)), *parameters)
        return self._shared.execute(text, *parameters)

    def _one_case(self, sql, parameters=()):
        """Whether ``sql`` binds its case, and every time this one."""
        if not isinstance(parameters, (list, tuple)):
            return False
        places = list(_BINDS.finditer(sql))
        cases = [value for place, value in zip(places, parameters) if place[1]]
        return len(places) == len(parameters) and bool(cases) and all(value == self._case for value in cases)

    def _compare(self, sql, text, *parameters):
        """The tests ask each statement once of the relations themselves as well. SQL leaves the order of a list open, as that
        of the rows (list(distinct ...)), and may give another one to the same question asked twice."""
        as_defined, kept = (sorted(repr([sorted(value, key=repr) if isinstance(value, list) else value for value in row])
                                   for row in self._shared.execute(one, *parameters).fetchall()) for one in (sql, text))
        assert as_defined == kept, f"kept rows answer otherwise: {sql}"

    def executemany(self, sql, *parameters):
        written = _WRITES.match(sql)
        self.forget(written[1].lower() if written else None)
        return self._shared.executemany(sql, *parameters)

    def _table(self, asked):
        relation, name = asked[0], f"kept_{asked[1] or asked[2]}"
        if relation not in self._tables:
            if not self._room():
                return asked[0]
            self._shared.execute(f"create or replace temp table {name} as {self._rows(relation)}")
            self._tables[relation] = name
        return f"temp.{name}"

    def _room(self):
        """Whether one more table stays within ``_SHARE``, with what dropped ones still hold; at first, several more:
        a single one goes at the next write, before anything reads it again."""
        if not self._full:
            [(held,)] = self._shared.execute("""select coalesce(sum(memory_usage_bytes),0) from duckdb_memory()
                where tag='IN_MEMORY_TABLE'""").fetchall()
            wanted = self._size * (1 if self._begun else _WORTHWHILE)
            self._full = held + wanted > db.memory_bytes(db._limit_text(self._shared)) // _SHARE
            self._begun = True
        return not self._full

    def close(self, *, check=True):
        """Drop everything and keep nothing more, for whoever still holds this."""
        self._full = True
        self.forget(check=check)

    def _rows(self, relation):
        return f"select * from {relation}" + (f" where case_id={self._case}" if relation in _VIEWS else "")

    def forget(self, written=None, *, check=True):
        """Drop what is computed from the table ``written``, or everything."""
        for relation, name in list(self._tables.items()):
            if written is not None and written not in self._read(relation.partition("(")[0]):
                continue
            del self._tables[relation]
            if check and verify:
                [(wrong,)] = self._shared.execute(
                    f"select count(*) from ((from temp.{name} except all {self._rows(relation)}) union all"
                    f" ({self._rows(relation)} except all from temp.{name}))").fetchall()
                assert not wrong, f"{relation} changed under a kept table: {wrong} rows; now written: {written}"
            self._shared.execute(f"drop table temp.{name}")

    def _read(self, relation):
        """Every stored table whose name occurs in the definition of ``relation``, or of a view or macro it names."""
        if self._inputs is None:
            stored = {name.lower() for name, in self._shared.execute("select table_name from duckdb_tables()").fetchall()}
            defined = {}
            for name, text in self._shared.execute(
                    "select view_name,sql from duckdb_views() where not internal union all"
                    " select function_name,macro_definition from duckdb_functions() where not internal"
                    " and macro_definition is not null").fetchall():
                defined.setdefault(name.lower(), set()).update(word.lower() for word in _NAME.findall(text))
            self._inputs = (stored, defined, {})
        stored, defined, known = self._inputs
        if relation not in known:
            found, waiting = set(), [relation]
            while waiting:
                name = waiting.pop()
                if name not in found:
                    found.add(name)
                    waiting.extend(defined.get(name, ()))
            # A name that is neither is a column or a word; one that is only a view is written through its tables.
            known[relation] = found & stored
        return known[relation]
