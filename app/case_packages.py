"""Validated versioned case packages and compensating photo operations."""
import datetime
import hashlib
import io
import json
import math
import os
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
import re
import shutil
import tempfile
import threading
import uuid
import zipfile
import zlib

import duckdb
from fastapi import HTTPException

from . import db, diagnostics, disk_space, duckdb_engine, balance_chain, counterparty_copies, feedback_import, feedback_limits, importer, evidence_resolution, import_attachments, event_resolution, printed_figures, rar_archive, row_amounts, table_direction_recheck, table_other_clocks, table_tiered_headers, table_status

CASE_PKG_COLS = {
    "flows": "id, batch_id, trade_no, trade_time, payer_name, payer_account, payer_bank, "
             "payee_name, payee_account, payee_bank, amount, balance, currency, summary, "
             "channel, self_account, self_name",
    "batches": "id, filename, mode, rows_total, rows_imported, rows_skipped, rows_dup, imported_at",
    "tracked_flows": "flow_id, canvas_id, tracked_at",
    "canvases": "id, name, snapshot, updated_at",
    "main_accounts": "account, name, source, marked_at",
    "account_ids": "account, id_no, updated_at",
    "account_photos": "account, fname, updated_at, crop_cx, crop_cy, crop_r",
    "focus_nodes": "account, scale",
}
ZONED_FLOW_COLS = CASE_PKG_COLS["flows"] + ", trade_time_utc, trade_time_original, trade_time_offset"
CASE_PKG_TABLES = list(CASE_PKG_COLS)
PROVENANCE_PKG_COLS = {
    "import_sources": "source_id, filename, sha256, size_bytes, mode, mapping_json, sheet, parser_version, row_kind, imported_at",
    "flow_sources": "source_id, source_row, flow_id, disposition",
}
JOURNAL_PKG_COLS = {
    "import_members": "source_id, member_path, role, sha256, size_bytes, encoding, row_count",
    "import_records": "source_id, record_no, member_path, source_row, record_key, disposition, reason_code, details_json",
}
# A source's session-level readings (importer.SOURCE_READINGS) travel as one
# more import_sources column, the "readings" layer, introduced by format 10.
# From format 10 a package declares its layers in meta.json: a format number
# not below a layer's own may carry it, each declared layer must bring its
# tables or column and an undeclared one must not, and the remaining rules
# read the base format. Formats 8 and 9 keep their implied layers. A package
# without the column restores sources that record none.
SOURCE_READINGS_COL = "readings_json"
READINGS_FORMAT = 10
# The cells no heading names and the members whose such cells were read
# (review of df74368, H1; import_posting_overlap.UNNAMED): the
# "unnamed_numbers" layer, format 12 (format 11 is main's trace_state layer),
# beside the same-side layer. A package without it restores members whose
# unnamed text is unknown.
UNNAMED_FORMAT = 12
PACKAGE_LAYERS = {"mirror": 8, "same_side": 9, "readings": READINGS_FORMAT, "unnamed_numbers": UNNAMED_FORMAT}
LATEST_FORMAT = max(PACKAGE_LAYERS.values())
EVIDENCE_PKG_COLS = {"evidence_sources": "source_id, batch_id, active"}
OPERATION_PKG_COLS = {"import_source_operations": "source_id, batch_id, active"}
# Same-pair decisions are case facts (ticket P0-2). Present only in format 8,
# which records the ordinary ladder's format as base_format.
MIRROR_PKG_COLS = {
    "mirror_decisions": "decision_id, seq, verdict, actor, score_same, basis_json, policy, created_at_utc, supersedes",
    "mirror_decision_members": "decision_id, flow_id, side, source_id, source_row, sha256, parser_version",
}
# Same-side pending data (app/same_side_pairs.py): the number cells an import
# read from the originals, which a restored case cannot read again, and the
# user's decisions by original row. Present only in format 9, which records
# the ordinary ladder's format as base_format and may carry format 8's tables.
SAME_SIDE_PKG_COLS = {
    "source_number_cells": "source_id, member_path, source_row, header_row, header_width, column_index, heading, literal",
    "source_number_members": "source_id, member_path",
    "same_side_decisions": "decision_id, seq, verdict, actor, policy, created_at_utc, supersedes, scope",
    "same_side_decision_members": "decision_id, side, source_sha256, source_size, member_path, member_sha256, source_row, flow_id",
}
# The unnamed_numbers layer: both tables together, declared or absent.
UNNAMED_PKG_COLS = {
    "source_number_unnamed": "source_id, member_path",
    "source_number_unnamed_cells": SAME_SIDE_PKG_COLS["source_number_cells"],
}
# Tracing state (F31, F32), the "trace_state" layer: verification evidence
# read from an original row while it was available, the dots of undecided
# steps and the user's judgments on them, each bound to its records'
# original-row identities, and the records the user removed from a canvas.
TRACE_PKG_COLS = {
    "trace_verifications": "flow_id, anchor_id, verifier, source_sha256, member_path, member_sha256, source_row, receipt_json",
    "trace_pending": "canvas_id, anchor_id, direction, reason, candidate_ids, identities",
    "untracked_flows": "canvas_id, flow_id",
    "trace_judgments": "anchor_id, direction, chosen_id, anchor_identity, chosen_identity, judged_at, state",
    "trace_requests": "canvas_id, anchor_id, direction, drawn_ids, origin, withdrawn",
    # Which tracing rule decided this state, whether a re-decision waits, and
    # the imports whose drawing between main accounts is owed (High 1 of the
    # re-review). A package without them restores as waiting.
    "trace_status": "policy, stale",
    "trace_unfinished": "batch_id, accounts",
    # Judgments of another party the user took back, by the place in the cell and the original row. A package without
    # them restores without.
    "trace_party_refusals": "cell, identity",
}
TRACE_OPTIONAL = {"trace_status", "trace_unfinished", "trace_party_refusals"}
# The tracing state is the "trace_state" layer, introduced by format 11,
# after the readings layer.
TRACE_FORMAT = 11
PACKAGE_LAYERS = {**PACKAGE_LAYERS, "trace_state": TRACE_FORMAT}
# The notes, groups and arrangement of each canvas (0: the default one) since it was last saved under a name: the
# "canvas_drafts" layer. A package without it restores the canvases as they were saved.
DRAFT_PKG_COLS = {"canvas_drafts": "canvas_id, draft, updated_at"}
DRAFT_FORMAT = 13
MAX_DRAFT_CHARACTERS = 4 * 1024 ** 2
PACKAGE_LAYERS = {**PACKAGE_LAYERS, "canvas_drafts": DRAFT_FORMAT}
# Which cells a row prints its own and its other account, card and joined number in: the "identity_cells" layer, of the
# same format. What is one account, one payment or a payment inside an account is read from them, and a restored case has
# no originals to read them from again. The files of a package without it are listed in the case (upgrade_reread.WITHOUT_CELLS).
CELL_PKG_COLS = {"import_identity_cells": "source_id, record_no, side, account_column, account_value, card_column, card_value, "
                                          "joined_column, joined_value, joined_shape, key_from, others_json"}
CELL_FORMAT = 13
PACKAGE_LAYERS = {**PACKAGE_LAYERS, "identity_cells": CELL_FORMAT}
LATEST_FORMAT = max(PACKAGE_LAYERS.values())
_ALL_PKG_COLS = {**CASE_PKG_COLS, **PROVENANCE_PKG_COLS, **JOURNAL_PKG_COLS, **EVIDENCE_PKG_COLS, **OPERATION_PKG_COLS,
                 **MIRROR_PKG_COLS, **SAME_SIDE_PKG_COLS, **UNNAMED_PKG_COLS, **TRACE_PKG_COLS, **DRAFT_PKG_COLS, **CELL_PKG_COLS}
_PHOTO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.(?:jpg|jpeg|png|webp|bmp)", re.I)
_TYPES = {
    "id": "bigint", "flow_id": "bigint", "anchor_id": "bigint", "batch_id": "bigint", "canvas_id": "bigint",
    "trade_time_utc": "timestamp", "trade_time": "timestamp", "tracked_at": "timestamp", "imported_at": "timestamp",
    "updated_at": "timestamp", "marked_at": "timestamp", "amount": "decimal(18,2)",
    "balance": "decimal(18,2)", "rows_total": "bigint", "rows_imported": "bigint",
    "rows_skipped": "bigint", "rows_dup": "bigint", "crop_cx": "double",
    "crop_cy": "double", "crop_r": "double", "scale": "double",
    "active": "boolean", "source_row": "bigint", "size_bytes": "bigint", "record_no": "bigint", "row_count": "bigint",
    "seq": "bigint", "score_same": "bigint", "created_at_utc": "timestamp",
    "header_row": "bigint", "header_width": "bigint", "column_index": "bigint", "source_size": "bigint",
    "chosen_id": "bigint", "judged_at": "timestamp", "stale": "boolean",
    "account_column": "bigint", "card_column": "bigint", "joined_column": "bigint",
}
_BIGINT_MIN, _BIGINT_MAX = -(2**63), 2**63 - 1

# Package budgets do not select a parser version or authorize table truncation.
MAX_PACKAGE_BYTES = 512 * 1024 * 1024
MAX_PACKAGE_EXPANDED_BYTES = 2 * 1024 * 1024 * 1024
MAX_PACKAGE_MEMBER_BYTES = 512 * 1024 * 1024
MAX_PACKAGE_META_BYTES = 1024 * 1024
CONTENT_DIGEST = "content_sha256"
# In meta.json: a digest of the own sides the case keeps though no record left in it wrote them (``_own_sides_kept``).
OWN_SIDES_KEPT = "own_sides_kept"
# In meta.json: the [account, card] pairs the originals list side by side under a heading that does not say whose the
# card is (mirror_cards), so a restored case asks what the case asked.
LISTED_OWN_CARDS = "listed_own_cards"
MAX_LISTED_OWN_CARDS = 10000
# In meta.json: the sources an earlier package brought without their cells. Written, if only empty, wherever no cell travels
# with a source that could have had one: a package that lacks both was written before the cells travelled.
WITHOUT_CELLS = "sources_without_cells"
# In meta.json: the sources that count as they were judged beside a file withdrawn since (upgrade_reread.list_unjudged).
JUDGED_BESIDE = "judged_beside_withdrawn"
_PARTIES = tuple(f"{side}_{field}" for side in ("payer", "payee") for field in ("name", "account", "bank"))
MAX_PACKAGE_MEMBERS = 10_000
# Of all tables together. The identity cells are two rows a record.
MAX_PACKAGE_ROWS = 16_000_000
# Rows per Parquet group, written and checked: a default group of wide
# journal strings can exceed a database budget that may not spill. Members
# are zstd-compressed: a large case's journals exceed the member limit as snappy.
PACKAGE_ROW_GROUP = 2048


# Photos are read without the writers' lock, and Windows neither removes nor replaces a file that is being read.
# Held for one file by a reader, and around their changes by the writers, who hold the writers' lock already;
# nobody waits for that one within it.
photo_files = threading.Lock()


def photo_name(value):
    """A photo name is a portable basename, never a path supplied by an archive."""
    return isinstance(value, str) and bool(_PHOTO_NAME.fullmatch(value)) and ".." not in value


def require_case(case_id):
    row = db.q("select id, name from cases where id = ?", [case_id])
    if not row:
        raise HTTPException(404, "案件不存在")
    return row[0]


def _parquet_row_count(con, path):
    return con.execute("select num_rows from parquet_file_metadata(?)", [str(path)]).fetchone()[0]


def _require_export_budget(within_limit, detail):
    if not within_limit:
        raise HTTPException(409, f"{detail}，无法生成可导入的案件包")


def _unverified_history(con, case_id, sources):
    """Name the registrations a package could not carry, and what deleting each one removes."""
    rows = con.execute("""select s.filename, s.imported_at,
                (select count(distinct f.flow_id) from flow_sources f
                 where f.case_id=s.case_id and f.source_id=s.source_id and f.flow_id is not null
                   and not exists (select 1 from flow_sources g join import_source_operations o
                                     on o.case_id=g.case_id and o.source_id=g.source_id and o.active
                                   where g.case_id=f.case_id and g.flow_id=f.flow_id and g.source_id<>f.source_id)) alone
            from import_sources s where s.case_id=? and s.source_id in (select unnest(?::varchar[]))
            order by s.imported_at, s.source_id""", [case_id, list(sources)]).fetchall()
    names = []
    for filename, at, alone in rows[:3]:
        local = at.replace(tzinfo=datetime.timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M") if at else ""
        effect = f"删除后会少 {alone} 笔流水" if alone else "删除后不少流水"
        names.append(f"「{filename}」（{local + ' 导入，' if local else ''}{effect}）")
    named = "、".join(names) + (f"等 {len(rows)} 次导入" if len(rows) > 3 else "")
    removes = any(alone for *_, alone in rows)
    return (f"早期测试版写下的重复导入 {named} 无法用留存原件核实，不能放进案件包。"
            "如果原件所在的数据盘未连接，请先连接后再导出。"
            "否则可在导入文件列表里打开该文件的菜单，点「删除导入」（旧版工作台为「删除批次」）后再导出。"
            + ("删除不可撤销：会少流水的导入，删除前请先确认手头有该原文件；删除后重新上传可恢复这些流水，"
               "但它们的画布位置与认定需要重做。" if removes else "删除不可撤销，与更早导入重复的流水仍由更早的导入保留。"))


def export_package(case_id):
    # The lock spans every table and photo read, so writers cannot split the snapshot.
    # One thread: several threads' vectors of a large case's journals exceed the budget.
    with tempfile.TemporaryDirectory(prefix="fundcase-export-") as tmp, db.single_thread_transaction() as con:
        def relation(query, *, params):
            # An execute() result (e.g. the previous Parquet row count)
            # must be exhausted before switching to DuckDB 2's relation API.
            # Keep the same transaction and its snapshot across all tables.
            if hasattr(con, "complete"):
                con.complete()
            return con.sql(query, params=params)

        case_name = require_case(case_id)["name"]
        # This package format cannot restore a retained original or its pending
        # re-read decision. Do not turn disputed money into a verified amount.
        from .services import upgrade_reread
        if upgrade_reread.has_pending_payment_review(case_id):
            raise HTTPException(409, "升级重读发现原有流水的金额需要核对。请先在案件中核对这些原件，再导出案件包。")
        has_zoned = bool(con.execute("select 1 from flows where case_id=? and trade_time_utc is not null limit 1", [case_id]).fetchone())
        buf = io.BytesIO()
        cancellation_profiles = sorted(feedback_import.CANCELLATION_PROFILES)
        cancellation_supported = ",".join("?" for _ in cancellation_profiles)
        has_cancellation_rules = bool(con.execute(f"""select 1 from import_sources where case_id=?
                  and parser_version in ({cancellation_supported}) limit 1""", [case_id, *cancellation_profiles]).fetchone())
        has_table_records = bool(con.execute("""select 1 from import_sources where case_id=?
                  and row_kind='table_record' limit 1""", [case_id]).fetchone())
        revised_records = []
        if has_table_records:
            from .services import legacy_posting_support
            from .services.cases import ServiceError
            try:
                revised_records = legacy_posting_support.export_records(case_id)
            except legacy_posting_support.Unverified as exc:
                raise HTTPException(409, _unverified_history(con, case_id, exc.sources)) from exc
            except (ServiceError, ValueError, KeyError, TypeError) as exc:
                raise HTTPException(409, "早期重复导入的来源与流水不一致，无法核实原件，请核对后再导出。") from exc
        has_resolution = bool(con.execute("select 1 from import_sources where case_id=? and parser_version in (" + ",".join("?" for _ in evidence_resolution.PROFILES) + ") limit 1", [case_id, *sorted(evidence_resolution.PROFILES)]).fetchone())
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            has_operations = bool(con.execute("select 1 from import_source_operations where case_id=? limit 1", [case_id]).fetchone())
            # Only decisions that still state a fact about two present records
            # (see mirror_pairs.pair_facts); replaced or dead ones stay in this
            # database as history but are not carried.
            from . import mirror_pairs, same_side_pairs
            decisions = mirror_pairs.valid_decision_ids(case_id)
            # Same-side data: decisions whose rows the package's sources hold,
            # and, while the case has a pending group or a decision, the
            # number cells its analysis reads (a restored case has no originals).
            # Same-side data (format 9): every decision no later one replaced,
            # dormant ones included, and the number cells and complete members
            # the analysis reads (a restored case has no originals).
            same_side = same_side_pairs.valid_decision_ids(case_id)
            # A case whose tables state no number at all keeps its format: the
            # complete-member marks of such tables travel only beside cells.
            has_cells = any(con.execute(f"select 1 from {table} where case_id=? limit 1", [case_id]).fetchone()
                            for table in ("source_number_cells", "same_side_groups"))
            # Sources whose readings say a commit read their complete members
            # with their unnamed cells (B1, review of 1866aa1): a restored case
            # knows those members from the reading, so without number cells
            # the members are restored complete. Only a member such a source
            # could not read whole travels, beside the cells.
            from .services import import_posting_overlap
            readers = sorted(row[0] for row in con.execute(
                "select source_id,readings_json from import_sources where case_id=? and readings_json is not null",
                [case_id]).fetchall()
                if import_posting_overlap.posting_identity_version(row[1]) >= import_posting_overlap.UNNAMED_READ_IDENTITY)
            has_cells = has_cells or bool(readers and con.execute("""select 1 from import_records r
                    where r.case_id=? and r.source_id in (select unnest(?::varchar[]))
                      and r.disposition in ('imported','duplicate')
                      and not exists(select 1 from source_number_members n where n.case_id=r.case_id
                                     and n.source_id=r.source_id and n.member_path=r.member_path) limit 1""",
                                                       [case_id, readers]).fetchone())
            base_format = 7 if has_zoned else 6 if has_operations else 5 if has_resolution else 4 if has_table_records else 3 if has_cancellation_rules else 2
            # Tracing state (the trace_state layer): receipts read from
            # originals the package does not carry, dots, judgments, removals.
            from .services import trace_review, tracing
            traced = {"trace_verifications": trace_review.packaged_verifications(case_id),
                      "trace_pending": tracing.packaged_pending(case_id),
                      "untracked_flows": tracing.packaged_removals(case_id),
                      "trace_judgments": tracing.packaged_judgments(case_id),
                      "trace_requests": tracing.packaged_requests(case_id)}
            if refused := tracing.packaged_refusals(case_id):
                traced["trace_party_refusals"] = refused
            status, unfinished = tracing.packaged_status(case_id), tracing.packaged_unfinished(case_id)
            verifications = any(traced.values()) or bool(unfinished) or any(row["stale"] for row in status)
            traced.update(trace_status=status, trace_unfinished=unfinished)
            has_readings = bool(con.execute("select 1 from import_sources where case_id=? and readings_json is not null limit 1",
                                            [case_id]).fetchone())
            # Unnamed cells and their read marks travel beside the number cells
            # in their own layer, so a restored case reads them as the case did.
            # The unnamed_numbers layer only where the reading cannot say it:
            # unnamed cells stored, or read marks of a source recording no such
            # reading (a former source classified by its receipt's header).
            has_unnamed = has_cells and bool(con.execute("""select 1 from source_number_cells where case_id=? and kind='unnamed'
                    union all select 1 from source_number_unnamed where case_id=?
                      and source_id not in (select unnest(?::varchar[])) limit 1""",
                                                         [case_id, case_id, readers]).fetchone())
            has_drafts = bool(con.execute("select 1 from canvas_drafts where case_id=? and draft is not null limit 1", [case_id]).fetchone())
            has_identity_cells = bool(con.execute("select 1 from import_identity_cells where case_id=? limit 1", [case_id]).fetchone())
            metadata={
                "name": case_name, "exported_at": datetime.datetime.now().isoformat(),
                "format": 9 if same_side or has_cells else 8 if decisions else base_format,
                "source_files": "not_included",
            }
            if decisions or same_side or has_cells:
                metadata["base_format"] = base_format
            # Each layer the case has is declared; the number is the highest layer's.
            layers = [*(("mirror",) if decisions else ()), *(("same_side",) if same_side or has_cells else ()),
                      *(("readings",) if has_readings else ()), *(("unnamed_numbers",) if has_unnamed else ()),
                      *(("trace_state",) if verifications else ()), *(("canvas_drafts",) if has_drafts else ()),
                      *(("identity_cells",) if has_identity_cells else ())]
            if has_readings or has_unnamed or verifications or has_drafts or has_identity_cells:
                metadata.update(format=max(PACKAGE_LAYERS[layer] for layer in layers), base_format=base_format, layers=layers)
            from .services import materials
            material_metadata=materials.package_metadata(case_id)
            if material_metadata is not None:
                metadata['materials']=material_metadata
            # A legacy receipt is immutable. Keep verified ordinary readings separate,
            # inside the same sealed metadata budget, with no original attachment.
            if has_table_records:
                from . import reversal_support
                verified = reversal_support.packaged(case_id, MAX_PACKAGE_META_BYTES)
                if verified:
                    metadata[reversal_support.META] = verified
            if has_table_records and (kept := _own_sides_kept(con, case_id)):
                metadata[OWN_SIDES_KEPT] = kept
            from .services import upgrade_reread
            if judged := upgrade_reread.unjudged_sources(case_id):
                metadata[JUDGED_BESIDE] = judged
            if (bare := upgrade_reread.sources_without_cells(case_id)) or not has_identity_cells and con.execute(
                    "select 1 from import_sources where case_id=? and parser_version in (select unnest(?::varchar[])) limit 1",
                    [case_id, upgrade_reread.cell_readers()]).fetchone():
                metadata[WITHOUT_CELLS] = bare
            digests = {}
            # The digest has one length whatever the members hold: the budget counts it before it is known.
            encoded_meta = _encoded_meta({**metadata, CONTENT_DIGEST: _content_digest(metadata, digests)})
            # They only help to ask, those a record names first: they take what room is left and stop no export.
            listed = _listed_own_cards(con, case_id)
            while listed:
                more = {**metadata, LISTED_OWN_CARDS: listed}
                if len(encoded := _encoded_meta({**more, CONTENT_DIGEST: _content_digest(more, digests)})) <= MAX_PACKAGE_META_BYTES:
                    metadata, encoded_meta = more, encoded
                    break
                listed = listed[:len(listed) // 2]
            if len(encoded_meta)>MAX_PACKAGE_META_BYTES:
                raise HTTPException(409,'检材登记元数据超出案件包处理范围，无法生成完整案件包')
            expanded_bytes = len(encoded_meta)

            def write_member(path, name):
                nonlocal expanded_bytes
                size = path.stat().st_size
                _require_export_budget(size <= MAX_PACKAGE_MEMBER_BYTES, "ZIP 成员大小超出处理范围")
                expanded_bytes += size
                _require_export_budget(len(archive.infolist()) < MAX_PACKAGE_MEMBERS - 1, "ZIP 成员数量超出处理范围")
                _require_export_budget(expanded_bytes <= MAX_PACKAGE_EXPANDED_BYTES, "ZIP 展开大小超出处理范围")
                with path.open("rb") as source, archive.open(name, "w") as target:
                    digests[name] = _copied(source, target)
                _require_export_budget(buf.tell() <= MAX_PACKAGE_BYTES, "压缩文件不能超过 512MiB")

            has_journals = any(con.execute(f"select 1 from {table} where case_id=? limit 1", [case_id]).fetchone()
                               for table in JOURNAL_PKG_COLS)
            rows = 0
            for table, cols in _ALL_PKG_COLS.items():
                if table == "flows" and has_zoned:
                    cols = ZONED_FLOW_COLS
                if table == "import_sources" and has_readings:
                    cols = f"{cols}, {SOURCE_READINGS_COL}"
                if table in OPERATION_PKG_COLS and not has_operations:
                    continue
                if table in EVIDENCE_PKG_COLS and not has_resolution:
                    continue
                if table in JOURNAL_PKG_COLS and not has_journals:
                    continue
                if table in MIRROR_PKG_COLS and not decisions:
                    continue
                if table.startswith("source_") and table in SAME_SIDE_PKG_COLS and not has_cells \
                        or table.startswith("same_side_") and not same_side:
                    continue
                if table in UNNAMED_PKG_COLS and not has_unnamed:
                    continue
                if table in TRACE_PKG_COLS and (not verifications or table not in traced):
                    continue
                if table in DRAFT_PKG_COLS and not has_drafts or table in CELL_PKG_COLS and not has_identity_cells:
                    continue
                path = Path(tmp) / f"{table}.parquet"
                if table in DRAFT_PKG_COLS:
                    relation("select canvas_id,draft,updated_at from canvas_drafts where case_id=? and draft is not null order by canvas_id",
                             params=[case_id]).write_parquet(str(path), compression="zstd")
                elif table in TRACE_PKG_COLS:
                    columns = [column.strip() for column in TRACE_PKG_COLS[table].split(",")]
                    relation("select " + ", ".join(f"unnest(?::{_TYPES.get(column, 'varchar')}[]) \"{column}\"" for column in columns),
                            params=[[item[column] for item in traced[table]] for column in columns]).write_parquet(str(path), row_group_size=PACKAGE_ROW_GROUP, compression="zstd")
                elif table == "mirror_decisions":
                    relation("""select decision_id, seq, verdict, actor, score_same, basis_json, policy, created_at_utc,
                            case when supersedes in (select unnest(?::varchar[])) then supersedes end supersedes
                        from mirror_decisions where case_id=? and decision_id in (select unnest(?::varchar[]))""",
                            params=[decisions, case_id, decisions]).write_parquet(str(path), row_group_size=PACKAGE_ROW_GROUP, compression="zstd")
                elif table == "mirror_decision_members":
                    # A carried decision keeps its members that are records of
                    # this case now: the record it was given on, or the one
                    # holding that original row again (mirror_pairs._decisions),
                    # with that record's current sources.
                    from app import mirror_pairs
                    members = mirror_pairs.decision_members(case_id, decisions)
                    relation("""select unnest(?::varchar[]) decision_id, unnest(?::bigint[]) flow_id,
                            unnest(?::varchar[]) side, unnest(?::varchar[]) source_id, unnest(?::bigint[]) source_row,
                            unnest(?::varchar[]) sha256, unnest(?::varchar[]) parser_version""",
                            params=[list(column) for column in zip(*members)] if members else [[]] * 7).write_parquet(str(path), row_group_size=PACKAGE_ROW_GROUP, compression="zstd")
                elif table == "same_side_decisions":
                    relation("""select decision_id, seq, verdict, actor, policy, created_at_utc,
                            case when supersedes in (select unnest(?::varchar[])) then supersedes end supersedes,
                            coalesce(scope, 'pair') as scope
                        from same_side_decisions where case_id=? and decision_id in (select unnest(?::varchar[]))""",
                            params=[same_side, case_id, same_side]).write_parquet(str(path), row_group_size=PACKAGE_ROW_GROUP, compression="zstd")
                elif table == "same_side_decision_members":
                    # The flow each side named is kept for the record only, and
                    # only while it is a flow of this case.
                    relation("""select m.decision_id, m.side, m.source_sha256, m.source_size, m.member_path, m.member_sha256,
                            m.source_row, case when f.id is null then 0 else m.flow_id end flow_id
                        from same_side_decision_members m left join flows f on f.case_id=m.case_id and f.id=m.flow_id
                        where m.case_id=? and m.decision_id in (select unnest(?::varchar[]))""",
                            params=[case_id, same_side]).write_parquet(str(path), row_group_size=PACKAGE_ROW_GROUP, compression="zstd")
                elif table == "import_records" and revised_records:
                    relation(f"""select {cols.replace('details_json', 'coalesce(p.corrected,r.details_json) as details_json')}
                        from import_records r left join (select unnest(?::varchar[]) sid,
                             unnest(?::bigint[]) n, unnest(?::varchar[]) corrected) p
                          on p.sid=r.source_id and p.n=r.record_no where r.case_id=?""",
                        params=[*map(list, zip(*revised_records)), case_id]).write_parquet(str(path), row_group_size=PACKAGE_ROW_GROUP, compression="zstd")
                elif table in ("source_number_cells", "source_number_unnamed_cells"):
                    relation(f"select {cols} from source_number_cells where case_id = ? and "
                            + ("kind = 'unnamed'" if table == "source_number_unnamed_cells" else "kind <> 'unnamed'"),
                            params=[case_id]).write_parquet(str(path), row_group_size=PACKAGE_ROW_GROUP, compression="zstd")
                else:
                    relation(f"select {cols} from {table} where case_id = ?", params=[case_id]).write_parquet(str(path), row_group_size=PACKAGE_ROW_GROUP, compression="zstd")
                rows += _parquet_row_count(con, path)
                _require_export_budget(rows <= MAX_PACKAGE_ROWS, "Parquet 总行数超出处理范围")
                write_member(path, path.name)
            written = set()
            for row in db.q("select fname from account_photos where case_id = ?", [case_id]):
                name = row["fname"]
                if not photo_name(name):
                    raise HTTPException(409, "案件照片文件名无效，无法生成完整案件包")
                path = db.DATA_DIR / "photos" / f"c{case_id}" / name
                if not path.is_file() or path.is_symlink():
                    raise HTTPException(409, "案件照片文件缺失，无法生成完整案件包")
                if name not in written:
                    write_member(path, f"photos/{name}")
                    written.add(name)
            archive.writestr("meta.json", _encoded_meta({**metadata, CONTENT_DIGEST: _content_digest(metadata, digests)}))
        # The central directory and end record also count toward the input limit.
        _require_export_budget(buf.tell() <= MAX_PACKAGE_BYTES, "压缩文件不能超过 512MiB")
        return buf.getvalue(), case_name


def _own_sides_kept(con, case_id):
    """A digest of the flows, and their own sides, that no record left in the case explains to a restore: the import
    that wrote one was withdrawn and a row that only links the flow names another own account, not the other end of
    the payment. None where there is none."""
    return _sides_digest(con.execute("""with linked as (
                select flow_id from flow_sources where case_id=? group by flow_id having bool_and(disposition='duplicate'))
            select distinct f.id,f.self_account from linked l join flows f on f.case_id=? and f.id=l.flow_id
                join flow_sources s on s.case_id=? and s.flow_id=f.id
                join import_records r on r.case_id=? and r.source_id=s.source_id and r.record_no=s.source_row,
                lateral (select json_extract_string(json_extract_string(r.details_json,'$.source_ledger_evidence'),'$.row.self_account') as own) e
            where r.disposition='duplicate' and coalesce(f.self_account,'')<>'' and e.own<>f.self_account
                and not coalesce((f.payer_account=e.own and f.payee_account=f.self_account) or (f.payee_account=e.own and f.payer_account=f.self_account),false)
            order by f.id""", [case_id] * 4).fetchall())


def _listed_own_cards(con, case_id):
    """The pairs of LISTED_OWN_CARDS, those whose card another record names first: what a package written without its
    identity cells brought. The cells say their own (CELL_PKG_COLS)."""
    from . import mirror_cards
    from .evidence_resolution import sql_key
    printed = set(con.execute(f"select distinct own_account,{sql_key('own_card')} from flow_source_cards where case_id=? and own_card<>own_account",
                              [case_id]).fetchall())
    return [list(pair) for pair in mirror_cards.listed_cards(case_id, unnamed=True, celled=False)
            if pair not in printed and _listed_own_card(pair)][:MAX_LISTED_OWN_CARDS]


def _listed_own_card(pair):
    """Whether a pair of LISTED_OWN_CARDS is an account and a whole card."""
    return (isinstance(pair, (list, tuple)) and len(pair) == 2 and all(isinstance(value, str) for value in pair)
            and 1 <= len(pair[0]) <= 64 and pair[0].isprintable() and re.fullmatch(r"[0-9]{8,30}", pair[1], re.ASCII) is not None)


def _sides_digest(sides):
    return hashlib.sha256(json.dumps([[flow, own] for flow, own in sides], separators=(",", ":")).encode("ascii")).hexdigest() if sides else None


def _encoded_meta(metadata):
    return json.dumps(metadata, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _copied(source, target):
    """Copy a member; its SHA-256."""
    digest = hashlib.sha256()
    while chunk := source.read(1024 * 1024):
        digest.update(chunk)
        target.write(chunk)
    return digest.hexdigest()


def _content_digest(meta, digests):
    """One digest of all a package holds: what meta.json says beside it, and each member by name.

    It proves a restore reads what the export wrote, so the restore need not derive the rows from their
    original cells again. Earlier versions ignore it; a package without one is theirs."""
    stated = {key: value for key, value in meta.items() if key != CONTENT_DIGEST}
    return hashlib.sha256(json.dumps([stated, sorted(digests.items())], sort_keys=True,
                                     separators=(",", ":")).encode("ascii")).hexdigest()


def _invalid(message):
    raise HTTPException(400, f"案件包无效：{message}")


def _proves_clock(details, stamp):
    """Whether a record's own table proves this clock of its flow (table_other_clocks)."""
    try:
        return table_other_clocks.proved(json.loads(details)) == stamp
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def _package_layers(meta, names, mirror_members, same_side_members, trace_members=frozenset()):
    """The layers a package declares, each checked on its own; None for a package declaring none.

    A package from format 10 lists its layers (at least one); a format
    number not below a layer's own may carry it. A declared layer brings its
    tables (its column is checked with import_sources), an undeclared one
    brings none, and a base format no higher than the format is recorded.
    Formats 8 and 9 may omit the list, their layers following from the
    number as before; when they write it, it must be exactly those layers.
    Earlier formats carry no layers.
    """
    if "layers" not in meta:
        if meta["format"] >= READINGS_FORMAT:
            _invalid(f"格式 {meta['format']} 须声明所带的层")
        return None
    layers = meta.pop("layers")
    if (not isinstance(layers, list) or not all(isinstance(layer, str) for layer in layers)
            or len(set(layers)) != len(layers)
            or any(layer not in PACKAGE_LAYERS or PACKAGE_LAYERS[layer] > meta["format"] for layer in layers)):
        _invalid("案件包声明的层无效或高于其格式号")
    if meta["format"] < min(PACKAGE_LAYERS.values()):
        _invalid(f"格式 {meta['format']} 不能声明层")
    if meta["format"] >= READINGS_FORMAT and not layers:
        _invalid(f"格式 {meta['format']} 须声明所带的层")
    if meta["format"] == 8 and set(layers) != {"mirror"} or meta["format"] == 9 and not (
            "same_side" in layers and set(layers) <= {"same_side", "mirror"}):
        _invalid(f"格式 {meta['format']} 声明的层与其格式号不符")
    if (type(meta.get("base_format")) is not int or meta["base_format"] not in (2, 3, 4, 5, 6, 7)
            or meta["base_format"] > meta["format"]):
        _invalid(f"格式 {meta['format']} 缺少有效的基础格式")
    if len(mirror_members) != (2 if "mirror" in layers else 0):
        _invalid("同笔认定层的两张表须随声明成对提供")
    decided = {f"{table}.parquet" for table in ("same_side_decisions", "same_side_decision_members")} & set(names)
    if bool(same_side_members) != ("same_side" in layers) or len(decided) == 1:
        _invalid("同侧待核层的数据须随声明提供，认定表须成对提供")
    if "readings" in layers and "import_sources.parquet" not in names:
        _invalid("读法层须带来源追溯表")
    unnamed = {f"{table}.parquet" for table in UNNAMED_PKG_COLS} & set(names)
    if ("unnamed_numbers" in layers) != bool(unnamed) or unnamed and (
            len(unnamed) != len(UNNAMED_PKG_COLS) or "same_side" not in layers):
        _invalid("无列名原格层的两张表须随声明成对提供，且与同侧待核层同在")
    core = {f"{table}.parquet" for table in TRACE_PKG_COLS if table not in TRACE_OPTIONAL}
    if not (core <= set(trace_members) if "trace_state" in layers else not trace_members):
        _invalid("追踪状态层的各表须随声明全部提供，未声明时不得提供")
    if ("canvas_drafts" in layers) != ("canvas_drafts.parquet" in names):
        _invalid("画布内容层须随声明提供")
    if ("identity_cells" in layers) != ("import_identity_cells.parquet" in names):
        _invalid("账号原格层须随声明提供")
    if "identity_cells" in layers and not {"import_sources.parquet", "import_records.parquet"} <= set(names):
        _invalid("账号原格须与来源日志一同提供")
    return frozenset(layers)


def _check_integer_columns(check, path, table, cols):
    """Reject lossy numeric casts while allowing nullable legacy counters/references."""
    fields = [field for field in cols if _TYPES.get(field) == "bigint"]
    if not fields:
        return
    cursor = check.execute(f"select {','.join(fields)} from read_parquet(?)", [str(path)])
    while rows := cursor.fetchmany(1024):
        for row in rows:
            for field, value in zip(fields, row):
                if value is None:
                    continue
                try:
                    integer = Decimal(str(value))
                    valid = (not isinstance(value, bool) and integer.is_finite()
                             and _BIGINT_MIN <= integer <= _BIGINT_MAX
                             and integer == integer.to_integral_value())
                except (InvalidOperation, ValueError, TypeError):
                    valid = False
                if not valid:
                    _invalid(f"{table}.{field} 须为 BIGINT 范围内的整数")


def _canvas_snapshot(value, flow_ids, mapping=None):
    """Keep display geometry, validating the fields its public consumer iterates.

    Legacy empty/metadata-free snapshots remain valid. Stored transaction metadata
    can outlive deleted batches; discard those missing IDs, rather than rejecting
    an otherwise valid package. The live graph is rebuilt from the imported DB.
    """
    if not isinstance(value, str):
        _invalid("画布快照无效")
    snapshot = json.loads(value)
    if not isinstance(snapshot, dict):
        _invalid("画布快照无效")

    def point(item):
        return (isinstance(item, dict)
                and all(type(item.get(axis)) in (int, float) and math.isfinite(item[axis])
                        for axis in ("x", "y")))

    for field in ("nodes", "edges"):
        if field not in snapshot:
            continue
        entries = snapshot[field]
        if not isinstance(entries, list):
            _invalid(f"画布快照 {field} 须为数组")
        for item in entries:
            keys = ("id",) if field == "nodes" else ("source", "target")
            if (not isinstance(item, dict)
                    or any(not isinstance(item.get(key), str) or not item[key] for key in keys)):
                _invalid(f"画布快照 {field} 对象标识无效")
            if field == "nodes":
                if not point(item):
                    _invalid("画布快照节点坐标无效")
                continue
            points = item.get("controlPoints")
            if points is not None and (not isinstance(points, list) or not all(point(p) for p in points)):
                _invalid("画布快照关系控制点无效")
            data = item.get("data")
            if data is None:
                continue
            if not isinstance(data, dict):
                _invalid("画布快照关系元数据无效")
            if "ids" not in data:
                continue
            if not isinstance(data["ids"], list):
                _invalid("画布快照流水标识须为数组")
            kept = []
            for flow_id in data["ids"]:
                if not (type(flow_id) is int or isinstance(flow_id, str) and re.fullmatch(r"[0-9]+", flow_id)):
                    _invalid("画布快照流水标识须为整数")
                old_id = int(flow_id)
                if not 0 < old_id <= _BIGINT_MAX:
                    _invalid("画布快照流水标识超出 BIGINT 范围")
                if old_id in flow_ids:
                    new_id = mapping[old_id] if mapping is not None else old_id
                    kept.append(str(new_id) if isinstance(flow_id, str) else new_id)
            data["ids"] = kept
    return json.dumps(snapshot, ensure_ascii=False)


def _feedback_amount(details, field="canonical_amount"):
    """Read only an exact, finite, representable amount from semantic metadata."""
    value = details.get(field)
    if not isinstance(value, str) or not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value):
        return None
    try:
        number = Decimal(value)
        with localcontext() as context:
            context.prec = 40
            if (number.is_finite() and number.copy_abs() <= Decimal("9999999999999999.99")
                    and number == number.quantize(Decimal("0.01"))):
                return number
    except InvalidOperation:
        pass
    return None


def _feedback_journals(check, paths, unlike):
    """Check the closed archive record ledger without needing the original ZIP."""
    from . import feedback_import, source_transaction_status

    archives = dict(check.execute(
        "select source_id,parser_version from import_sources where row_kind='archive_record'").fetchall())
    if "import_members" not in paths:
        if archives:
            _invalid("反馈包来源缺少成员与记录日志")
        return
    for table in ("import_members", "import_records"):
        totals = check.execute(f"select source_id,count(*) from {table} where source_id in (select source_id from import_sources where row_kind='archive_record') group by source_id").fetchall()
        if any(count > ((feedback_import.EVIDENCE_MAX_MEMBERS if archives[source_id] in feedback_import.EVIDENCE_PROFILES else feedback_import.MAX_MEMBERS) if table == "import_members"
                        else feedback_import.max_records(archives[source_id])) for source_id, count in totals):
            _invalid("反馈包日志总量超出限制")
    members = check.execute("select m.source_id,m.member_path,m.role,m.sha256,m.size_bytes,m.encoding,m.row_count from import_members m join import_sources s on s.source_id=m.source_id where s.row_kind='archive_record'").fetchall()
    records = check.execute("select r.source_id,r.record_no,r.member_path,r.source_row,r.record_key,r.disposition,r.reason_code,r.details_json from import_records r join import_sources s on s.source_id=r.source_id where s.row_kind='archive_record' order by r.source_id,r.record_no").fetchall()
    by_source, member_rows, seen_paths = {}, {}, {}
    for source_id, path, role, sha256, size, encoding, count in members:
        # v10 registers a member it did not import as an attachment with one
        # record; it is outside the data budgets the reader applies.
        attachment = role == feedback_import.ATTACHMENT_ROLE and archives.get(source_id) in feedback_import.ISOLATION_PROFILES
        if (source_id not in archives or not isinstance(path, str) or not path
                or len(path) > 65535 or "\\" in path or ":" in path
                or any(ord(char) < 32 or ord(char) == 127 for char in path)
                or any(part in ("", ".", "..") for part in path.split("/"))
                or not attachment and Path(path).suffix.lower() != ".csv"
                or not attachment and role not in feedback_import.ROLES
                or not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256)
                or size is None or size < 0 or not attachment and size > (feedback_import.EVIDENCE_MAX_MEMBER_BYTES if archives[source_id] in feedback_import.EVIDENCE_PROFILES else feedback_import.MAX_MEMBER_BYTES)
                or count is None or not 0 <= count <= feedback_import.max_records(archives[source_id])
                or attachment and count != 1
                or encoding not in (("binary",) if attachment else ("utf-8-sig", "gb18030"))):
            _invalid("反馈包成员元数据无效")
        if path in seen_paths.setdefault(source_id, set()):
            _invalid("反馈包成员路径重复")
        seen_paths[source_id].add(path)
        by_source.setdefault(source_id, []).append((path, 0 if attachment else size, 0 if attachment else count))
        member_rows[(source_id, path)] = (role, sha256, count)
    if set(by_source) != set(archives):
        _invalid("反馈包来源与成员不一致")
    for source_id, values in by_source.items():
        if (len(values) > (feedback_import.EVIDENCE_MAX_MEMBERS if archives[source_id] in feedback_import.EVIDENCE_PROFILES else feedback_import.MAX_MEMBERS)
                or sum(value[1] for value in values) > (feedback_import.EVIDENCE_MAX_EXPANDED_BYTES if archives[source_id] in feedback_import.EVIDENCE_PROFILES else feedback_import.MAX_EXPANDED_BYTES)
                or sum(value[2] for value in values) > feedback_import.max_records(archives[source_id])):
            _invalid("反馈包成员总量超出限制")
    linked_flows = {(source_id, row): (disposition, name or "", account or "",
                                     (payer_name or "", payer_account or "", payer_bank or ""),
                                     (payee_name or "", payee_account or "", payee_bank or ""), amount, currency)
                    for source_id, row, disposition, name, account, payer_name, payer_account, payer_bank,
                    payee_name, payee_account, payee_bank, amount, currency in check.execute(
                        "select s.source_id,s.source_row,s.disposition,f.self_name,f.self_account,"
                        "f.payer_name,f.payer_account,f.payer_bank,f.payee_name,f.payee_account,f.payee_bank,f.amount,f.currency "
                        "from flow_sources s join flows f on s.flow_id=f.id "
                        "join import_sources p on s.source_id=p.source_id where p.row_kind='archive_record'").fetchall()}
    positions, sequences, accepted, identity_refs, cancellations, known_facts = {}, {}, {}, [], {}, {}
    record_currencies = {}
    legacy_conflicts = []
    for source_id, number, path, source_row, key, disposition, reason, details_json in records:
        member = member_rows.get((source_id, path))
        if member is None:
            _invalid("反馈包记录引用了不存在的成员")
        role, member_hash, row_count = member
        if role == feedback_import.ATTACHMENT_ROLE:
            # A member v10 did not import: one record naming its reason.
            details = json.loads(details_json) if isinstance(details_json, str) and len(details_json) <= 1024 else None
            if (number is None or number != sequences.get(source_id, 0) + 1 or source_row != 1
                    or reason not in feedback_import.NOT_IMPORTED_REASONS
                    or disposition != ("auxiliary" if reason == "system_metadata" else "unresolved")
                    or details != feedback_import.attachment_details(reason)
                    or key != feedback_import.record_key(path, member_hash, 1)):
                _invalid("反馈包未导入成员记录无效")
            positions.setdefault((source_id, path), set()).add(source_row)
            sequences[source_id] = number
            continue
        legacy = archives[source_id] == feedback_import.IDENTITY_PROFILE
        currency_rule = archives[source_id] in feedback_import.CURRENCY_PROFILES
        cancellation_rule = archives[source_id] in feedback_import.CANCELLATION_PROFILES
        dispositions = ("review",) if legacy else ("non_monetary", "unresolved", *(('cancelled',) if cancellation_rule else ()))
        if (number is None or number != sequences.get(source_id, 0) + 1
                or source_row is None or not 2 <= source_row <= row_count + 1
                or disposition not in ("imported", "duplicate", "non_transaction", "auxiliary", "removed", *dispositions)
                or reason not in (*feedback_import.REASON_CODES, "flow_deleted")
                or (role == "transaction") == (disposition == "auxiliary")
                or (disposition in ("imported", "duplicate") and reason != "transaction_valid")
                or (disposition == "removed" and reason != "flow_deleted")
                or (disposition == "non_transaction" and reason not in {"feedback_only", "failed_transaction"})
                or (disposition == "auxiliary" and reason != "auxiliary_table")
                or (disposition == "non_monetary" and reason != "zero_amount")
                or ((disposition == "cancelled") != (reason == "matched_cancellation"))
                or (disposition in ("review", "unresolved") and reason in ("transaction_valid", "auxiliary_table", "feedback_only", "flow_deleted"))):
            _invalid("反馈包记录位置或处置无效")
        if source_row in positions.setdefault((source_id, path), set()):
            _invalid("反馈包成员记录位置重复")
        positions[(source_id, path)].add(source_row)
        sequences[source_id] = number
        if not isinstance(details_json, str) or len(details_json.encode("utf-8")) > 8192:
            _invalid("反馈包记录语义元数据过大或无效")
        details = json.loads(details_json)
        cancellation_fields = {"cancellation_policy", "cancellation_role", "paired_record_no",
                               "cancellation_witness_record_no"}
        detail_fields = feedback_import.DETAILS_FIELDS - (
            {"financial_effect", "validation_issues", "canonical_amount"} if legacy else {"review_reasons"})
        if not currency_rule:
            detail_fields -= feedback_import.CURRENCY_DETAILS_FIELDS
        if archives[source_id] in evidence_resolution.PROFILES:
            detail_fields |= {evidence_resolution.DETAIL_FIELD, "occurrence_scope", "evidence_family", "family_member_sha256"}
        if archives[source_id] in evidence_resolution.PROFILES and (not isinstance(details, dict) or any(not isinstance(details.get(field), str) or not re.fullmatch(r"[0-9a-f]{64}", details[field]) for field in ("evidence_family", "family_member_sha256"))):
            _invalid("身份证据逻辑来源指纹无效")
        if not isinstance(details, dict) or not set(details).issubset(detail_fields):
            _invalid("反馈包记录语义元数据无效")
        if feedback_limits.DETAIL_FIELD in details and (
                reason != "feedback_only" or legacy or feedback_limits.read(details[feedback_limits.DETAIL_FIELD]) is None):
            _invalid("查询超限说明与来源记录不一致")
        literal_status_policy = source_transaction_status.DETAIL_FIELD in details
        # v9/v10 read 交易是否成功 as tables do (D1/F4), the literal policy included.
        status_reading = archives[source_id] in feedback_import.SIGNED_PROFILES
        status = details.get("reported_status")

        def failed(value):
            return (table_status.status([(source_transaction_status.COLUMN, value, "code")]) == "not_happened"
                    if status_reading else source_transaction_status.explicitly_failed(value))
        if literal_status_policy:
            status_digest = {"reported_status_sha256", "reported_status_length"} & details.keys()
            if (details[source_transaction_status.DETAIL_FIELD] != source_transaction_status.POLICY
                    or archives[source_id] not in feedback_import.MICROSECOND_PROFILES
                    or role != "transaction" or reason in ({"feedback_only"} if status_reading else {"feedback_only", "unknown_status"})
                    or (status is None and status_digest != {"reported_status_sha256", "reported_status_length"})
                    or (status is not None and (status_digest or failed(status) != (reason == "failed_transaction")))):
                _invalid("反馈包原报状态与处置不一致")
        if reason == "failed_transaction" and (not (literal_status_policy or status_reading)
                                               or disposition != "non_transaction"
                                               or status_reading and status is not None and not failed(status)):
            _invalid("反馈包失败交易不能产生财务流水")
        if disposition != "cancelled" and set(details) & cancellation_fields:
            _invalid("非配对排除记录不能声明冲正关联")
        for field, value in details.items():
            if not isinstance(value, str) or len(value.encode("utf-8")) > (8192 if field == evidence_resolution.DETAIL_FIELD else 1024):
                _invalid("反馈包记录语义值无效")
            if field == evidence_resolution.DETAIL_FIELD:
                evidence = evidence_resolution.validate_evidence(value)
                if evidence["role"] != ("transaction" if role == "transaction" else "manifest" if role == "task" else role):
                    _invalid("反馈包身份声明与来源角色不一致")
            if field == "role" and value != role:
                _invalid("反馈包记录角色不一致")
            if field == "source_account_column" and value not in ("", "交易账号", "交易卡号"):
                _invalid("反馈包账号列元数据无效")
            if field == "source_columns" and value not in ("", "交易账号", "交易卡号", "交易账号,交易卡号"):
                _invalid("反馈包账号列元数据无效")
            if field == "event_type" and value not in ("reported", "reversal_text", "revocation_text", "reversal_revocation_text", "unknown_negative"):
                _invalid("反馈包事件语义无效")
            if field == "account_card_relation" and value not in ("both_present_equal", "both_present_distinct", "account_only", "card_only", "missing"):
                _invalid("反馈包账号关系元数据无效")
            if field in ("review_reasons", "validation_issues") and any(
                    code == "failed_transaction" or code not in feedback_import.REASON_CODES for code in value.split(",")):
                _invalid("反馈包待核查原因无效")
            if legacy and field == "review_reasons" and "own_identity_conflict" in value.split(","):
                if disposition != "review" or reason != "own_identity_conflict":
                    _invalid("旧版身份保护须保留明确冲突处置")
            if field.endswith("_sha256") and not re.fullmatch(r"[0-9a-f]{64}", value):
                _invalid("反馈包语义摘要无效")
            if field.endswith("_length") and (not re.fullmatch(r"[0-9]{1,10}", value) or int(value) > feedback_import.MAX_FIELD_BYTES):
                _invalid("反馈包语义长度无效")
            if field == "own_identity_record":
                if not re.fullmatch(r"[1-9][0-9]{0,8}", value):
                    _invalid("反馈包身份来源记录无效")
                identity_refs.append((source_id, int(value)))
        if currency_rule:
            currency_fields = set(details) & feedback_import.CURRENCY_DETAILS_FIELDS
            needs_currency = (role == "transaction" and disposition != "non_transaction"
                              and "invalid_currency" not in details.get("validation_issues", "").split(","))
            if needs_currency:
                expected_currency = feedback_import.currency_details(
                    details.get("source_currency"), cny_spellings=archives[source_id] in feedback_import.SPELLING_PROFILES)
                if expected_currency is None or any(details.get(field) != value for field, value in expected_currency.items()):
                    _invalid("反馈包币种规范化依据无效")
                record_currencies[source_id, number] = (details["source_currency"], details["canonical_currency"])
            elif currency_fields:
                _invalid("无有效交易币种的记录不能声明币种规范化")
        canonical_amount = _feedback_amount(details)
        if legacy and reason == "own_identity_conflict":
            if details.get("review_reasons") != "own_identity_conflict":
                _invalid("旧版身份保护须保留冲突原因")
            legacy_conflicts.append((path, member_hash))
        if not legacy:
            if "canonical_amount" in details and (canonical_amount is None or role != "transaction"
                    or not re.fullmatch(r"-?(?:0|[1-9][0-9]*)\.[0-9]{2}", details["canonical_amount"])):
                _invalid("反馈包规范金额无效")
            signed_original = (_feedback_amount(details, "signed_amount")
                               if reason != "failed_transaction" and "signed_amount" in details else None)
            if details.get("resolved_direction") is not None and (
                    archives[source_id] not in feedback_import.SIGNED_PROFILES or details["resolved_direction"] != "out"
                    or signed_original is None or signed_original >= 0):
                _invalid("反馈包按负号认定的方向无效")
            if (signed_original is not None and signed_original != canonical_amount
                    and not (details.get("resolved_direction") == "out" and signed_original.copy_abs() == canonical_amount)):
                _invalid("反馈包规范金额与原始金额不一致")
            effect = ("source_reported" if disposition in ("imported", "duplicate", "removed") else
                      "analysis_excluded" if disposition == "cancelled" else
                      "no_movement" if disposition == "non_monetary" else
                      "undetermined" if disposition == "unresolved" else "not_a_flow")
            if details.get("financial_effect", "not_a_flow" if role != "transaction" else None) != effect:
                _invalid("反馈包财务影响与自动处置不一致")
            if reason == "feedback_only" and (
                    details.get("signed_amount") != "" or details.get("source_direction") != ""
                    or any(field in details for field in ("signed_amount_sha256", "signed_amount_length",
                                                          "source_direction_sha256", "source_direction_length",
                                                          "validation_issues"))):
                _invalid("查询反馈记录不能包含交易金额、方向或未解决问题")
            if disposition == "auxiliary" and {field: value for field, value in details.items() if field not in {evidence_resolution.DETAIL_FIELD, "evidence_family", "family_member_sha256"}} != {"role": role}:
                _invalid("辅助记录只能保留其来源角色")
            issues = details.get("validation_issues", "").split(",")
            if disposition == "non_monetary" and (canonical_amount != Decimal("0.00") or "zero_amount" not in issues):
                _invalid("非金额记录须保留可验证的真实零金额")
            if disposition == "unresolved" and (issues[0] != reason or canonical_amount == Decimal("0.00")):
                _invalid("未解决记录须保留未确定的财务影响与原因")
            if disposition in ("imported", "duplicate", "removed") and (
                    canonical_amount is None or canonical_amount <= 0
                    or not literal_status_policy and not status_reading and details.get("reported_status") not in ("01", "1")
                    or status_reading and details.get("reported_status") and table_status.status(
                        [(source_transaction_status.COLUMN, details["reported_status"], "code")]) == "not_happened"
                    or "validation_issues" in details):
                _invalid("反馈包交易须保留正金额和明确的来源状态")
            if disposition in ("non_transaction", "auxiliary") and "canonical_amount" in details:
                _invalid("非交易记录不能声明规范交易金额")
            if disposition == "cancelled":
                if (details.get("cancellation_policy") != "paired-cancellation-v1"
                        or details.get("cancellation_role") not in ("original", "cancellation")
                        or any(not re.fullmatch(r"[1-9][0-9]{0,8}", details.get(field, ""))
                               for field in ("paired_record_no", "cancellation_witness_record_no"))
                        or canonical_amount is None or canonical_amount == 0
                        or details.get("reported_status") not in ("01", "1")
                        or details.get("source_direction") not in ("进", "入", "出")
                        or (canonical_amount > 0) != (details["cancellation_role"] == "original")
                        or (canonical_amount > 0 and "validation_issues" in details)
                        or (canonical_amount < 0 and details.get("validation_issues") not in (
                            "negative_reversal_text", "negative_revocation_text", "negative_reversal_revocation_text"))):
                    _invalid("冲正排除须保留有效配对规则、金额及来源状态")
                cancellations[source_id, number] = (path, details, canonical_amount)
        identity_hash = ""
        cancelled_original = disposition == "cancelled" and details["cancellation_role"] == "original"
        # A negative booked by its sign (feedback v9/v10) may have no flag.
        side = "出" if details.get("resolved_direction") == "out" else details.get("source_direction")
        if disposition in ("imported", "duplicate", "removed") or cancelled_original:
            identity_hash = details.get("own_identity_sha256")
            if (not isinstance(identity_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", identity_hash)
                    or side not in ("出", "进", "入")):
                _invalid("反馈包记录缺少有效的本方身份摘要")
            if disposition not in ("removed", "cancelled"):
                linked = linked_flows.get((source_id, number))
                if linked is None:
                    _invalid("反馈包身份摘要缺少流水来源")
                _, name, account, payer, payee, amount, currency = linked
                own_name, own_account, own_bank = payer if side == "出" else payee
                if disposition == "duplicate" and (name, account) != (own_name, own_account) and account in ("", own_account):
                    # As in ``_table_journals``: a first import that named no own account, or its holder otherwise.
                    unlike.add((source_id, path, source_row))
                    name, account = own_name, own_account
                    linked_flows[source_id, number] = (disposition, name, account, *linked[3:])
                if own_name != name or own_account != account:
                    _invalid("反馈包流水本方名称或账号与规范身份不一致")
                if not legacy and (amount is None or amount <= 0 or amount != canonical_amount):
                    _invalid("反馈包交易金额与来源金额不一致")
                if currency_rule and currency != details["canonical_currency"]:
                    _invalid("反馈包交易币种与规范币种不一致")
                expected_identity = hashlib.sha256(json.dumps(
                    [name, own_bank], ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
                if identity_hash != expected_identity:
                    _invalid("反馈包身份摘要与流水本方身份不一致")
        elif "own_identity_sha256" in details or "own_identity_record" in details:
            _invalid("非流水记录不能声明已解析的本方身份")
        expected_key = hashlib.sha256(json.dumps(
            [feedback_import.IDENTITY_PROFILE, path, member_hash, source_row, identity_hash],
            ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
        if key != expected_key:
            _invalid("反馈包记录键与成员或本方身份不一致")
        if disposition in ("imported", "duplicate"):
            accepted[(source_id, number)] = disposition
            known_facts.setdefault(key, []).append((linked_flows[source_id, number], side))
    for (source_id, path), (_, _, count) in member_rows.items():
        if len(positions.get((source_id, path), ())) != count:
            _invalid("反馈包成员记录数不闭合")
    record_lookup = {(source_id, number): (path, disposition, key)
                     for source_id, number, path, _row, key, disposition, *_ in records}
    for (source_id, number), (path, details, amount) in cancellations.items():
        paired_no = int(details["paired_record_no"])
        witness_no = int(details["cancellation_witness_record_no"])
        paired = cancellations.get((source_id, paired_no))
        witness = record_lookup.get((source_id, witness_no))
        if (len({number, paired_no, witness_no}) != 3 or paired is None
                or paired[0] != path or witness is None or witness[0] != path
                or member_rows[source_id, path][0] != "transaction"
                or paired[1].get("paired_record_no") != str(number)
                or paired[1].get("cancellation_witness_record_no") != str(witness_no)
                or paired[1].get("cancellation_role") == details["cancellation_role"]
                or paired[2].copy_negate() != amount
                or (paired[1]["source_direction"] == "出") != (details["source_direction"] == "出")
                or paired[1].get("source_account_column") != details.get("source_account_column")):
            _invalid("冲正排除配对须双向完整、同来源且等额异号")
        if archives[source_id] in feedback_import.CURRENCY_PROFILES:
            # v9/v10 pair by the canonical currency: CNY spellings and a blank
            # cell are one scope. Earlier versions also keep the written token.
            spelling = archives[source_id] in feedback_import.SPELLING_PROFILES
            scope_of = (lambda value: value and value[1]) if spelling else (lambda value: value)
            scope_currency = scope_of(record_currencies[source_id, number])
            if (scope_of(record_currencies.get((source_id, paired_no))) != scope_currency
                    or scope_of(record_currencies.get((source_id, witness_no))) != scope_currency):
                _invalid("冲正排除配对及见证记录须保留相同原始及规范币种")
        if details["cancellation_role"] == "original":
            # A package may retain older facts hidden by a v3/v4/v5 assessment.
            # Validate against those actual facts too, not just two mutually
            # consistent (but possibly forged) cancellation amounts.
            for linked, old_direction in known_facts.get(record_lookup[source_id, number][2], []):
                _, name, account, payer, payee, old_amount, old_currency = linked
                own_name, own_account, own_bank = payer if details["source_direction"] == "出" else payee
                identity = feedback_import.identity_digest(name, own_bank)
                if (old_amount != amount or (old_direction == "出") != (details["source_direction"] == "出")
                        or own_name != name or own_account != account
                        or (archives[source_id] in feedback_import.CURRENCY_PROFILES
                            and old_currency != details["canonical_currency"])
                        or identity != details["own_identity_sha256"]):
                    _invalid("冲正排除与保留原流水的金额、方向或身份不一致")
    cancellation_members = {(path, member_rows[source_id, path][1])
                            for (source_id, _), (path, _, _) in cancellations.items()}
    if any(member not in cancellation_members for member in legacy_conflicts):
        _invalid("旧版身份保护须引用同一交易成员的配对冲正历史")
    account_records = {(source_id, number) for source_id, number, path, *_ in records
                       if member_rows[(source_id, path)][0] == "account"}
    if any(reference not in account_records for reference in identity_refs):
        _invalid("反馈包身份来源引用了无效记录")
    links = {reference: values[0] for reference, values in linked_flows.items()}
    if links != accepted:
        _invalid("反馈包处置与流水来源不一致")


_TIERED_DETAILS = {table_tiered_headers.PROOF_FIELD, table_tiered_headers.LEAF_PROOF_FIELD,
                   table_tiered_headers.BINDING_FIELD, table_tiered_headers.DIRECTION_BINDING_FIELD}


class _TieredJournal:
    """Recover one worksheet's regions from its ordered physical records."""

    def __init__(self, member_digest, *, allow_groups=False):
        self.member_digest = member_digest
        self.allow_groups = allow_groups
        self.parent = None
        self.omitted_header = False
        self.has_evidence = False
        self.has_grouped_evidence = False
        self._reset_region()

    def _reset_region(self, header=None):
        self.header = header
        self.proof = None
        self.binding = None
        self.blocked = False

    def _start_header(self, row):
        self._reset_region(row)
        if self.parent is not None:
            if self.parent["parent_row"] + 1 != row:
                _invalid("两层表头上下行不相邻")
            self.proof, self.parent = self.parent, None
            self.blocked = self.proof["status"] != "verified"
            if not self.blocked:
                self.binding = table_tiered_headers.binding(self.member_digest, self.proof)

    def record(self, previous, row, reason, disposition, details):
        if row != previous + 1:
            if row != previous + 2 or self.omitted_header:
                _invalid("分层来源的物理记录次序或首表头缺口无效")
            self.omitted_header = True
            self._start_header(row - 1)
        if reason == "repeated_header":
            if not self.omitted_header:
                _invalid("重复表头之前缺少原始首表头")
            self._start_header(row)
        elif self.parent is not None:
            _invalid("分层表头父行之后缺少子表头")

        fields = _TIERED_DETAILS.intersection(details)
        binding = details.get(table_tiered_headers.BINDING_FIELD)
        if reason == table_tiered_headers.PARENT_REASON:
            proof = table_tiered_headers.checked_proof(details.get(table_tiered_headers.PROOF_FIELD),
                                                       version=None if self.allow_groups else 1)
            if (proof is None or proof["parent_row"] != row or disposition != "non_transaction"
                    or fields != {table_tiered_headers.PROOF_FIELD, table_tiered_headers.BINDING_FIELD}
                    or binding != table_tiered_headers.binding(self.member_digest, proof)
                    or table_direction_recheck.DETAIL_FIELD in details):
                _invalid("分层表头证明与物理父行或列依据不一致")
            self._reset_region()
            self.parent, self.has_evidence = proof, True
            self.has_grouped_evidence |= proof["version"] == 2
            return
        if table_tiered_headers.PROOF_FIELD in fields:
            _invalid("分层表头证明只能保存于父行")

        if table_tiered_headers.LEAF_PROOF_FIELD in fields:
            orphan = table_tiered_headers.checked_leaf_proof(details[table_tiered_headers.LEAF_PROOF_FIELD])
            if (orphan is None or orphan["source_row"] != row or reason != "ambiguous_region_header"
                    or disposition != "unresolved"
                    or fields != {table_tiered_headers.LEAF_PROOF_FIELD, table_tiered_headers.BINDING_FIELD}
                    or binding != table_tiered_headers.binding(self.member_digest, orphan)):
                _invalid("缺上层表头证明与物理位置不一致")
            self.has_evidence = True
            fields.clear()
        directed = table_direction_recheck.DETAIL_FIELD in details
        if reason == "ambiguous_region_header":
            self._reset_region()
            self.blocked = True
        if reason in {"blank_record", "preamble", "ambiguous_region_header"}:
            if fields or directed:
                _invalid("来源边界或空行不能携带区域解释依据")
            return

        effect_row = disposition in {"imported", "duplicate", "removed", "non_monetary"}
        if (self.blocked or self.header is None) and (effect_row or fields or directed):
            _invalid("未证明表头的区域不能赋予流水或方向依据")
        if (binding is not None and binding != self.binding
                or self.binding is not None and (effect_row or directed or reason == "repeated_header") and binding is None):
            _invalid("分层解释与本区域的表头或物理列证明不一致")
        direction_binding = details.get(table_tiered_headers.DIRECTION_BINDING_FIELD)
        if directed:
            encoded = details[table_direction_recheck.DETAIL_FIELD]
            if direction_binding != table_tiered_headers.binding(self.member_digest, [row, encoded]):
                _invalid("收付复判证明与原物理行列不一致")
        elif direction_binding is not None:
            _invalid("收付复判缺少对应证明")

    def finish(self, last_row):
        if self.parent is not None:
            if self.omitted_header or self.parent["parent_row"] != last_row:
                _invalid("分层表头父行之后缺少子表头")
            self._start_header(last_row + 1)


def _pdf_journals(check, paths):
    """PDF candidates can restore only with their source-only operation."""
    from . import pdf_import, pdf_text_observations

    profiles = {pdf_import.PROFILE: pdf_import, **dict.fromkeys(pdf_text_observations.PROFILES, pdf_text_observations)}
    sources = check.execute("select source_id,sha256,size_bytes,parser_version from import_sources where parser_version in (?,?,?)",
                            list(profiles)).fetchall()
    if not sources:
        return
    if not {*JOURNAL_PKG_COLS, "import_source_operations", "batches"}.issubset(paths):
        _invalid("PDF 来源缺少复核日志或导入操作")
    if check.execute("""select 1 from import_sources s
        left join import_source_operations o on o.source_id=s.source_id
        where s.parser_version in (?,?,?) and (o.source_id is null
            or exists(select 1 from flow_sources f where f.source_id=s.source_id)
            or exists(select 1 from flows f where o.active and f.batch_id=o.batch_id)
            or exists(select 1 from import_source_operations p where o.active and p.active
                      and p.batch_id=o.batch_id and p.source_id<>s.source_id)) limit 1""",
                     list(profiles)).fetchone():
        _invalid("PDF 复核来源不能含流水或共用导入批次")
    for source_id, digest, size, profile in sources:
        reader = profiles[profile]
        members = check.execute("""select member_path,role,sha256,size_bytes,encoding,row_count
            from import_members where source_id=? limit 2""", [source_id]).fetchall()
        if (len(members) != 1 or members[0][:5] != (pdf_import.MEMBER_PATH, "pdf", digest, size, "pdf")
                or members[0][5] is None or not 1 <= members[0][5] <= reader.MAX_ROWS):
            _invalid("PDF 来源成员或校验值无效")
        cursor = check.execute("""select record_no,member_path,source_row,record_key,disposition,reason_code,
                case when octet_length(encode(details_json))<=? then details_json end
            from import_records where source_id=? order by record_no limit ?""",
                               [reader.MAX_RECORD_BYTES, source_id, reader.MAX_ROWS + 1])

        try:
            if reader is pdf_import:
                def records():
                    while batch := cursor.fetchmany(64):
                        yield from batch

                count = reader.validate_journal(digest, records())
            else:
                rows = cursor.fetchall()
                restored = reader.replay_journal([json.loads(row[-1]) for row in rows], digest, size,
                                                 reader.MEMBER_PATH, profile=profile)
                fields = ("record_no", "member_path", "source_row", "record_key", "disposition", "reason_code")
                if any(row[:-1] != tuple(record[field] for field in fields)
                       for row, record in zip(rows, restored["records"], strict=True)):
                    raise ValueError("PDF observation journal position changed")
                count = len(rows)
        except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError, RecursionError):
            _invalid("PDF 候选位置或复核记录无效")
        if (count != members[0][5] or check.execute("""select 1 from import_source_operations o
            join batches b on b.id=o.batch_id where o.source_id=? and o.active
            and (b.mode is distinct from 'B' or b.rows_total is distinct from ?
                 or b.rows_skipped is distinct from ? or b.rows_imported is distinct from 0
                 or b.rows_dup is distinct from 0)""", [source_id, count, count]).fetchone()):
            _invalid("PDF 候选与导入批次计数不一致")



def _pdf_text_journals(check, paths):
    """Recover the frozen visible positions and reconciled PDF row facts."""
    from . import import_validation, pdf_text_import

    sources = check.execute("select source_id,sha256,size_bytes from import_sources where parser_version=?",
                            [pdf_text_import.PROFILE]).fetchall()
    if not sources:
        return
    if not {*JOURNAL_PKG_COLS, "flow_sources", "import_source_operations", "batches"}.issubset(paths):
        _invalid("文本账簿 PDF 缺少原页或入库日志")
    flow_fields = import_validation._STORED_FIELDS
    for source_id, digest, size in sources:
        members = check.execute("""select member_path,role,sha256,size_bytes,encoding,row_count
            from import_members where source_id=? limit 2""", [source_id]).fetchall()
        if (len(members) != 1 or members[0][:5] != (pdf_text_import.MEMBER_PATH, "pdf", digest, size, "pdf")
                or members[0][5] is None or not 1 <= members[0][5] <= pdf_text_import.MAX_ROWS):
            _invalid("文本账簿 PDF 的原页元数据无效")
        count = members[0][5]
        operations = check.execute("""select o.active,b.mode,b.rows_total from import_source_operations o
            left join batches b on b.id=o.batch_id where o.source_id=?""", [source_id]).fetchall()
        if len(operations) != 1 or operations[0][0] and operations[0][1:] != ("A", count):
            _invalid("文本账簿 PDF 的入库操作无效")
        active = operations[0][0]
        rows = check.execute("""select r.record_no,r.member_path,r.source_row,r.record_key,r.disposition,r.reason_code,
            case when octet_length(encode(r.details_json))<=2048 then r.details_json end,
            l.flow_id,l.disposition,""" + ",".join("f." + field for field in flow_fields) + """
            from import_records r left join flow_sources l on r.source_id=l.source_id and r.record_no=l.source_row
            left join flows f on f.id=l.flow_id where r.source_id=? order by r.record_no limit ?""",
            [source_id, pdf_text_import.MAX_ROWS + 1]).fetchall()
        if len(rows) != count:
            _invalid("文本账簿 PDF 的逐行证据不完整")
        try:
            plan = pdf_text_import.replay_journal([json.loads(row[6]) for row in rows], digest, size)
        except (KeyError, ValueError, TypeError, ArithmeticError, RecursionError):
            _invalid("文本账簿 PDF 的冻结原位或余额证据无效")
        for stored, expected, facts in zip(rows, plan["records"], plan["rows"], strict=True):
            number, member, position, key, disposition, reason, _, flow_id, link_disposition, *actual = stored
            if (number, member, position, key) != tuple(expected[field] for field in (
                    "record_no", "member_path", "source_row", "record_key")):
                _invalid("文本账簿 PDF 的页行坐标不一致")
            if disposition == "removed" and reason == "flow_deleted" and flow_id is None:
                continue
            if (not active or disposition not in ("imported", "duplicate") or reason != "transaction_valid"
                    or flow_id is None or link_disposition != disposition):
                _invalid("文本账簿 PDF 的来源链接无效")
            try:
                if import_validation._facts(dict(zip(flow_fields, actual))) != import_validation._facts(facts):
                    _invalid("文本账簿 PDF 的金额或交易事实与原页不一致")
            except (ValueError, TypeError, KeyError):
                _invalid("文本账簿 PDF 的交易事实无效")


def _verify_package_reference_fields(details, flow, source_id, known_columns, member_digest):
    from . import table_import
    from .services.import_posting_overlap import is_placeholder

    actual = flow["trade_no"]
    basis = details.get("trade_no_basis")
    if basis not in {"source_transaction_id", "none"} or bool(actual) != (basis == "source_transaction_id"):
        _invalid("已核编号用途不能以独立凭证回填交易号")
    try:
        fields = json.loads(details.get("source_field_evidence", "[]"))
    except ValueError:
        _invalid("编号用途缺少可信原列记录")
    if not isinstance(fields, list) or any(not isinstance(item, dict) for item in fields):
        _invalid("编号用途缺少可信原列记录")
    allowed = {"source_transaction_id": {"交易流水号"}, "independent_voucher_reference": {"凭证号", "凭证编号"}}
    columns, voucher = {}, None
    for item in fields:
        role, heading, index, raw = (item.get(name) for name in ("role", "column", "column_index", "raw"))
        if not isinstance(role, str) or role not in allowed:
            continue
        if (role in columns or not isinstance(heading, str) or table_import._norm(heading) not in allowed[role]
                or type(index) is not int or not 1 <= index <= 64 or index in columns.values()
                or not isinstance(raw, str)
                # A placeholder in the number's own column is booked as no number.
                or role == "source_transaction_id" and raw.strip() != (actual or "")
                and (actual or not is_placeholder(raw))):
            _invalid("编号用途与原列角色或保留交易号不一致")
        columns[role] = index
        if role == "independent_voucher_reference":
            voucher = raw.strip()
    if occurrence := details.get(table_import.VERIFIED_REFERENCE_OCCURRENCE):
        column, size, voucher_hash, _ = table_import.VERIFIED_REFERENCE_OCCURRENCE_FORMAT.fullmatch(occurrence).groups()
        column, size = int(column), int(size)
        canonical = table_import.flow_digest(flow)
        if voucher is None and details.get("source_field_evidence_limited") == "true" and (
                "source_transaction_id" in columns and column not in columns.values()):
            # The bounded journal can omit a long original value. Its physical
            # position, exact byte length and digest still bind this occurrence.
            expected = table_import.verified_voucher_binding(member_digest, canonical, column, size, voucher_hash)
            columns["independent_voucher_reference"] = column
        else:
            expected = (table_import.verified_voucher_occurrence(member_digest, canonical, column, voucher)
                        if voucher and column == columns.get("independent_voucher_reference") else None)
        if occurrence != expected:
            _invalid("独立凭证记录与原凭证或流水事实不一致")
    if columns.keys() != allowed.keys():
        if details.get("source_field_evidence_limited") != "true":
            _invalid("编号用途缺少主号或凭证原列")
        return
    positions = tuple(columns[role] for role in allowed)
    if known_columns.setdefault(source_id, positions) != positions:
        _invalid("同一原表的编号用途指向不同物理列")


# Journal rows read and sorted together when checking records in order.
ORDER_WINDOW = 16384


def _ordered_records(check, query):
    """Batches of the rows of ``query`` (import_records as r) in (source, record) order.

    Sorting whole journal rows at once needs memory for all their details,
    which a large case's journals exceed and the validation budget cannot
    spill. Sort only the keys, then read and sort one window of rows at a time.
    """
    bounds = check.execute("""select source_id,record_no from (
            select r.source_id,r.record_no,row_number() over (partition by r.source_id order by r.record_no) n
            from import_records r join import_sources s on s.source_id=r.source_id where s.row_kind='table_record')
        where (n-1) % ? = 0 order by source_id,record_no""", [ORDER_WINDOW]).fetchall()
    for index, (source_id, low) in enumerate(bounds):
        following = bounds[index + 1] if index + 1 < len(bounds) else None
        high = following[1] if following and following[0] == source_id else None
        yield check.execute(query + " and r.source_id=? and r.record_no>=?"
                            + (" and r.record_no<?" if high is not None else "") + " order by r.record_no",
                            [source_id, low] + ([high] if high is not None else [])).fetchall()


def _turned(flow, parties):
    """Whether ``flow`` pays the other way from ``parties``, its payer's and payee's stated accounts."""
    kept = flow["payer_account"] or "", flow["payee_account"] or ""
    return kept[0] != kept[1] and kept == (parties[1] or "", parties[0] or "")


def _table_journals(check, paths, unlike, sealed, kept_sides, *, readbacks):
    """Validate automatic-table journals independently of bank-feedback rules.

    A record's flow is the one its flow_sha256 names. Its parties are not derived from the declared cells
    again: an import may leave a side blank, fill it from another column or a line above the header, or read
    one of two numbers. A record whose declaration names another counterparty goes to ``unlike`` as
    (source, member, row) and refuses nothing; one that pays the other way does refuse. A ledger entry was made
    after all of that, so its flow must be the same in every field but what it leaves blank, a duplicate's
    holder, and the own side of a duplicate, which knows only its own table. A record with neither a ledger entry nor an
    identity declaration states no parties to compare. Against a digest worked out again on purpose no rule here
    is proof."""
    tables = check.execute("select source_id,parser_version,imported_at,sha256 from import_sources where row_kind='table_record'").fetchall()
    if not tables:
        return
    if not set(JOURNAL_PKG_COLS).issubset(paths):
        _invalid("自动表格来源缺少成员与记录日志")
    from . import table_import, table_archive, table_cancellations, table_contracts, source_ledger, bank_posting_pairs, source_transaction_status, source_column_use, retained_directions
    from . import import_validation
    from .services import trial_delayed_pair
    from . import pdf_text_observations
    source_profiles = {source_id: profile for source_id, profile, _time, _digest in tables}
    standalone_auxiliary, standalone_roles = {}, {}
    if table_import.STANDALONE_SOURCE_AUXILIARY_PROFILE in source_profiles.values():
        for source_id, filename, digest, mode, mapping, sheet in check.execute(
                "select source_id,filename,sha256,mode,mapping_json,sheet from import_sources where parser_version=?",
                [table_import.STANDALONE_SOURCE_AUXILIARY_PROFILE]).fetchall():
            if mode != "B" or sheet or json.loads(mapping) or Path(filename).suffix.lower() not in ("", ".csv"):
                _invalid("独立辅助资料不能声明资金映射或其他载体")
            standalone_auxiliary[source_id] = digest
    if table_import.SHORT_TAB_PREFIX_PROFILE in source_profiles.values():
        # Row 1 is the sole header. The final physical record is row_count+1;
        # neither it nor the two empty metadata columns can supply a number.
        for number_table in {"source_number_cells", "source_number_unnamed_cells"} & paths.keys():
            if check.execute(f"""select c.source_id from {number_table} c
                    join import_sources s on s.source_id=c.source_id
                    join import_members m on m.source_id=c.source_id and m.member_path=c.member_path
                    where s.parser_version=? group by c.source_id
                    having bool_or(c.header_row<>1 or c.source_row>m.row_count or c.column_index>c.header_width-2)
                        or min(c.header_width)<>max(c.header_width) limit 1""",
                    [table_import.SHORT_TAB_PREFIX_PROFILE]).fetchone():
                _invalid("末行缺格 TAB 的编号原格超出已核表区")
    # The cell reading version each table source records (readings layer):
    # only cell-reading-v7 writes joined summary bindings (review of 9874ead).
    from .services import import_posting_overlap
    cell_readings = {}
    instruction_readers = set()
    # A standalone table read by amount-sign reading v2 or later ran the
    # strict cancellation pairing on a copy (table_cancellations.resolve_strict):
    # its unresolved rows may keep that pairing's finding (review of 2668a06).
    strict_readers = set()
    from . import two_ended_reversals
    from . import reversal_support
    endpoint_readers, endpoint_pairs = set(), two_ended_reversals.Pairs()
    ledger_readers, former_readers, ledger_pairs = set(), set(), reversal_support.Pairs()
    scoped_readers, card_action_readers = set(), set()
    from .table_amount_sign import RECEIPT_KEY as AMOUNT_SIGN_KEY, STRICT_READINGS
    if SOURCE_READINGS_COL in {row[0] for row in check.execute("describe import_sources").fetchall()}:
        for source_id, value in check.execute(f"""select source_id,{SOURCE_READINGS_COL} from import_sources
                where row_kind='table_record' and {SOURCE_READINGS_COL} is not null""").fetchall():
            readings = json.loads(value)
            if import_posting_overlap.posting_identity_version(value) >= 28:
                instruction_readers.add(source_id)
            if reading := readings.get(table_import.CELL_READING_RECEIPT_KEY):
                cell_readings[source_id] = int(reading.rsplit("v", 1)[1])
            if readings.get(AMOUNT_SIGN_KEY) == "amount-sign-reading-v35":
                card_action_readers.add(source_id)
            if readings.get(AMOUNT_SIGN_KEY) in STRICT_READINGS:
                strict_readers.add(source_id)
            if readings.get("table_structure") in ("table-structure-reading-v36", "table-structure-reading-v37", "table-structure-reading-v38", "table-structure-reading-v39"):
                scoped_readers.add(source_id)
            if reversal_support.former(readings, source_profiles[source_id]):
                former_readers.add(source_id)
            if reversal_support.registered(readings, source_profiles[source_id]):
                ledger_readers.add(source_id)
            if two_ended_reversals.registered(readings, source_profiles[source_id]):
                endpoint_readers.add(source_id)
    operations = (dict(check.execute("select source_id,active from import_source_operations").fetchall())
                  if (ledger_readers or former_readers) and "import_source_operations" in paths else {})
    if operations and check.execute("""
            select 1 from import_records r join flow_sources s on s.source_id=r.source_id and s.source_row=r.record_no
            join flows f on f.id=s.flow_id join import_source_operations o on o.source_id=r.source_id
            where r.reason_code='reversal_pair' and contains(r.details_json,'"reversal_posting"')
              and s.disposition='imported' and f.batch_id is distinct from o.batch_id limit 1""").fetchone():
        _invalid("冲正原行的登记批次与流水不符")
    scoped_digests = {sid: digest for sid, _, _, digest in tables if sid in scoped_readers}
    has_secondary = False
    retired_endpoints = ({sid for sid, in check.execute("""select source_id from import_source_operations
        group by source_id having bool_and(not active)""").fetchall()} & (endpoint_readers | ledger_readers | former_readers)
        if (endpoint_readers or ledger_readers or former_readers) and "import_source_operations" in paths else set())
    if table_import.PREVIOUS_CSV_SOURCE_COLUMN_PROFILE in source_profiles.values():
        _invalid("旧来源用途尚未核定物理表区，请从同一原件重新预览")
    source_times = {source_id: time for source_id, _profile, time, _digest in tables}
    csv_tail_sources = {source_id: digest for source_id, profile, _time, digest in tables
                        if profile in {table_import.CSV_TAIL_SOURCE_PROFILE, table_import.CSV_REPORTED_PLACE_TAIL_PROFILE}}
    csv_physical_sources = {source_id: digest for source_id, profile, _time, digest in tables
                            if profile in {table_import.CSV_PHYSICAL_SOURCE_PROFILE, *table_import.CSV_REPORTED_HEADER_PROFILES,
                                           *table_import.CSV_COLUMN_USE_PROFILES}}
    csv_source_offsets = {}
    source_use_regions = {}
    direction_headings = {}
    material_account_columns = {}
    csv_tail_ordinary_sources = {source_id: digest for source_id, profile, _time, digest in tables
                                 if profile in table_import.CSV_TAIL_ORDINARY_PROFILES}
    short_header_bank_sources = {source_id: digest for source_id, profile, _time, digest in tables
                                 if profile in table_import.CSV_SHORT_HEADER_BANK_PROFILES}
    csv_tail_geometry = {**csv_tail_sources, **csv_tail_ordinary_sources, **short_header_bank_sources}
    reported_csv_sources = {source_id: (profile, digest) for source_id, profile, _time, digest in tables
                            if profile in table_import.DEPOSIT_AMOUNT_PROFILES | table_import.REPORTED_ENDPOINT_PROFILES}
    reported_csv_families = {}
    address_qualifications = {}
    scoped_address_sources = {source_id: digest for source_id, profile, _time, digest in tables
                              if profile in table_import.SCOPED_ADDRESS_FEEDBACK_PROFILES}
    measure_evidence = {}
    measure_feedback_sources = {source_id: digest for source_id, profile, _time, digest in tables
                                if profile == table_import.STANDALONE_MEASURE_FEEDBACK_PROFILE}
    deposit_sources = {source_id: digest for source_id, profile, _time, digest in tables
                       if profile == table_import.DEPOSIT_DIRECTION_TRIAL_PROFILE}
    deposit_csv_sources = {source_id: digest for source_id, profile, _time, digest in tables
                           if profile in table_import.DEPOSIT_CSV_TRIAL_PROFILES}
    deposit_mappings = {source_id: json.loads(mapping)["direction"] for source_id, mapping in check.execute(
        "select source_id,mapping_json from import_sources where parser_version=?",
        [table_import.DEPOSIT_DIRECTION_TRIAL_PROFILE]).fetchall()} if deposit_sources else {}
    reference_sources = {source_id: digest for source_id, profile, _time, digest in tables
                         if profile in table_import.VERIFIED_REFERENCE_PROFILES}
    tiered_sources = {source_id: digest for source_id, profile, _time, digest in tables if profile in table_import.TIERED_PROFILES}
    has_cancellation_profile = bool(table_archive.CANCELLATION_PROFILES.intersection(source_profiles.values()))
    # A duplicate link of these carriers (an ordinary table, an archive or a
    # folder member) may name its flow under the other date/clock separator.
    respelled_duplicate_profiles = table_import.SUPPORTED_PROFILES | table_archive.SUPPORTED_PROFILES

    for table, limit in (("import_members", table_archive.EVIDENCE_MAX_MEMBERS),
                         ("import_records", table_archive.EVIDENCE_MAX_RECORDS)):
        if check.execute(f"select 1 from {table} j join import_sources s on s.source_id=j.source_id where s.row_kind='table_record' group by j.source_id having count(*)>? limit 1", [limit]).fetchone():
            _invalid("自动表格日志总量超出限制")
    members = check.execute("""select m.source_id,m.member_path,m.role,m.sha256,m.size_bytes,m.encoding,m.row_count,s.size_bytes
        from import_members m join import_sources s on s.source_id=m.source_id
        where s.row_kind='table_record'""").fetchall()
    member_rows, by_source, xls_members, tiered_members = {}, {}, set(), {}
    pdf_member_sizes = {}
    for source_id, path, role, digest, size, encoding, count, source_size in members:
        if (not isinstance(path, str) or not path or len(path) > 65535
                or "\\" in path or ":" in path
                or any(ord(char) < 32 or ord(char) == 127 for char in path)
                or any(part in ("", ".", "..") for part in path.split("/"))
                or role not in (("table", "auxiliary", "attachment") if source_profiles[source_id] in evidence_resolution.PROFILES else ("table", "auxiliary"))
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)
                or size is None or not 0 <= size <= table_archive.MAX_MEMBER_BYTES
                or count is None or not 0 <= count <= table_import.MAX_RECORDS
                or encoding not in (("binary",) if role == "attachment" else ("utf-8-sig", "gb18030", "utf-16", "xlsx", "xls"))
                or encoding == "xls" and source_profiles[source_id] not in table_import.XLS_READER_PROFILES
                or source_profiles[source_id] in table_import.STANDALONE_XLS_PROFILES and encoding != "xls"
                or encoding == "xls" and source_profiles[source_id] in table_import.XLS_EVIDENCE_ARCHIVE_PROFILES
                   and table_import.archive_workbook_path(path) is None):
            _invalid("自动表格成员元数据无效")
        if encoding == "xls":
            xls_members.add((source_id, path))
        if source_id in tiered_sources:
            if encoding != "xlsx" or size != 0 or not re.fullmatch(r"worksheets/[0-9]{4}", path) or not 1 <= int(path[-4:]) <= table_import.MAX_SHEETS:
                _invalid("两层表头只适用于已定位的 XLSX 工作表")
            if role == "table":
                tiered_members[source_id, path] = _TieredJournal(
                    digest, allow_groups=source_profiles[source_id] == table_tiered_headers.GROUPED_PROFILE)
        if source_id in standalone_auxiliary and (
                path != "table.csv" or role != "auxiliary" or digest != standalone_auxiliary[source_id]
                or size != source_size or not 0 < size <= table_import.MAX_BYTES
                or encoding not in ("utf-8-sig", "gb18030", "utf-16") or not 1 <= count < table_import.MAX_RECORDS):
            _invalid("独立辅助资料成员与登记原件不符")
        if source_id in csv_tail_geometry and (
                path != "table.csv" or role != "table" or digest != csv_tail_geometry[source_id]
                or encoding not in ("utf-8-sig", "gb18030", "utf-16")
                or size != source_size or not 0 < size <= table_import.MAX_CSV_TAIL_SOURCE_BYTES
                or not 2 <= count < table_import.MAX_CSV_TAIL_SOURCE_ROWS):
            _invalid("末行缺格的CSV来源成员与已登记范围不一致")
        if source_id in csv_physical_sources and (
                path != "table.csv" or role != "table" or digest != csv_physical_sources[source_id]
                or encoding not in ("utf-8-sig", "gb18030", "utf-16")
                or size != source_size or not 0 < size <= table_import.MAX_BYTES
                or not 1 <= count <= table_import.MAX_RECORDS - (source_profiles[source_id] == table_import.CSV_PHYSICAL_SOURCE_PROFILE)):
            _invalid("列数不同的原表成员与已登记范围不一致")
        if source_id in scoped_address_sources and (
                path != "table.csv" or role != "auxiliary" or digest != scoped_address_sources[source_id]
                or encoding not in ("utf-8-sig", "gb18030", "utf-16")
                or size != source_size or not 0 < size <= table_import.MAX_CSV_TAIL_SOURCE_BYTES
                or not 1 <= count < table_import.MAX_CSV_TAIL_SOURCE_ROWS):
            _invalid("住宅联系反馈成员与登记原件不一致")
        if source_id in measure_feedback_sources and (
                path != "table.csv" or role != "auxiliary" or digest != measure_feedback_sources[source_id]
                or encoding not in ("utf-8-sig", "gb18030", "utf-16")
                or size != source_size or not 0 < size <= table_import.MAX_CSV_TAIL_SOURCE_BYTES
                or not 1 <= count < table_import.MAX_CSV_TAIL_SOURCE_ROWS):
            _invalid("银行措施反馈成员与登记原件不一致")
        if source_id in deposit_csv_sources and (
                path != "table.csv" or role != "table" or digest != deposit_csv_sources[source_id]
                or encoding not in ("utf-8-sig", "gb18030", "utf-16")
                or size != source_size or not 0 < size <= table_import.MAX_DEPOSIT_DIRECTION_BYTES
                or not (2 if source_id in deposit_sources else 1) <= count < table_import.MAX_DEPOSIT_DIRECTION_ROWS):
            _invalid("存取款字面依据与来源成员不一致")
        if source_id in reported_csv_sources:
            profile, original_digest = reported_csv_sources[source_id]
            if (path != "table.csv" or role != "table" or digest != original_digest
                    or size != source_size or encoding not in {"utf-8-sig", "gb18030", "utf-16"}):
                _invalid("已核证流水的来源成员与原始表格不一致")
            # Recompute the family fields with the normal import binder.
            record = {"member_path": path, "details": {}}
            evidence_resolution.bind_families({
                "profile": profile,
                "members": [{"member_path": path, "sha256": digest, "role": role}],
                "records": [record],
            })
            reported_csv_families[source_id] = record["details"]
        member_rows[source_id, path] = (role, digest, count)
        if Path(path).suffix.lower() == ".pdf":
            if role != "attachment":
                _invalid("归档 PDF 成员不能声明交易或辅助身份表")
            pdf_member_sizes[source_id, path] = size
        by_source.setdefault(source_id, []).append((size, count))
    if set(by_source) != {row[0] for row in tables}:
        _invalid("自动表格来源与成员不一致")
    for source_id, values in by_source.items():
        if source_id in csv_physical_sources and len(values) != 1:
            _invalid("列数不同的原表只能登记一个来源成员")
        modern = source_profiles[source_id] in evidence_resolution.PROFILES
        if (len(values) > (table_archive.EVIDENCE_MAX_MEMBERS if modern else table_archive.MAX_MEMBERS)
                or sum(size for size, _ in values) > (table_archive.EVIDENCE_MAX_EXPANDED_BYTES if modern else table_archive.MAX_EXPANDED_BYTES)
                or sum(count for _, count in values) > (table_archive.EVIDENCE_MAX_RECORDS if modern else table_import.MAX_RECORDS)):
            _invalid("自动表格成员总量超出限制")
    if check.execute("""select 1 from import_records r join import_sources s on s.source_id=r.source_id
            where s.row_kind='table_record' group by r.source_id,r.member_path,r.source_row
            having count(*)>1 limit 1""").fetchone():
        _invalid("自动表格成员记录位置重复")
    if check.execute("""select 1 from flow_sources f join import_sources s on s.source_id=f.source_id
            left join import_records r on r.source_id=f.source_id and r.record_no=f.source_row
            where s.row_kind='table_record' and (r.record_no is null
                or (s.parser_version not in (""" + source_ledger._profiles() + """) and
                    (r.disposition not in ('imported','duplicate') or r.disposition<>f.disposition))) limit 1""").fetchone():
        _invalid("自动表格流水来源与记录处置不一致")

    # The flows no record in the package says it wrote: the imports that did were withdrawn.
    unwritten = {flow for flow, in check.execute(
        "select flow_id from flow_sources group by flow_id having bool_and(disposition='duplicate')").fetchall()}
    flow_fields = tuple(field.strip() for field in ZONED_FLOW_COLS.split(",")
                        if field.strip() not in ("id", "batch_id"))
    # The flows whose clock a linked table proves: a record may hold such a flow at its day.
    clocked = {flow: stamp for flow, stamp, details in check.execute("""select f.flow_id,v.trade_time,r.details_json from import_records r
            join flow_sources f on f.source_id=r.source_id and f.source_row=r.record_no join flows v on v.id=f.flow_id
            where contains(r.details_json,?)""", [table_other_clocks.BASIS]).fetchall() if _proves_clock(details, stamp)}
    batches = _ordered_records(check, """select r.source_id,r.record_no,r.member_path,r.source_row,r.record_key,
            r.disposition,r.reason_code,r.details_json,f.disposition,f.flow_id,"""
            + ",".join(f"v.{field}" for field in flow_fields) + """
        from import_records r join import_sources s on s.source_id=r.source_id
        left join flow_sources f on f.source_id=r.source_id and f.source_row=r.record_no
        left join flows v on v.id=f.flow_id where s.row_kind='table_record'""")
    sequences, counts, evidence_records, known_facts, current_facts = {}, {}, {}, {}, {}
    header_regions, previous_source_rows, sheet_names = {}, {}, {}
    deposit_positions, deposit_terms = {}, {}
    reference_counts, reference_columns, reference_occurrences = {}, {}, {}
    physical_layouts, field_description_sources, pdf_observations = {}, set(), {}
    field_description_members, wrong_field_notes = set(), []
    third_sides = {}
    accepted = ("imported", "duplicate")
    dispositions = (*accepted, "unresolved", "non_monetary", "non_transaction", "auxiliary", "removed")
    for rows in batches:
        for values in rows:
            (source_id, number, path, source_row, key, disposition, reason,
             details_json, linked_disposition, flow_id, *facts) = values
            member = member_rows.get((source_id, path))
            if member is None:
                _invalid("自动表格记录引用了不存在的成员")
            role, member_digest, row_count = member
            tiered_rule = source_id in tiered_sources
            tiered_journal = tiered_members.get((source_id, path))
            cancellation_rule = source_profiles[source_id] in table_archive.CANCELLATION_PROFILES
            reason_codes = table_import.REASON_CODES | (frozenset(table_cancellations.REASONS)
                                                        if cancellation_rule or source_id in strict_readers
                                                        else frozenset())
            if source_profiles[source_id] in evidence_resolution.PROFILES:
                reason_codes |= frozenset(import_attachments.REASONS) | {table_archive.UNREADABLE_REASON}
                if role == "auxiliary":
                    reason_codes |= {trial_delayed_pair.COVERAGE_REASON}
            pdf_observed = reason in pdf_text_observations.DISPOSITIONS
            if pdf_observed:
                reason_codes |= {reason}
            if (source_id, path) not in xls_members and not tiered_rule:
                reason_codes -= {"invalid_cell_type"}
            if tiered_journal is None:
                reason_codes -= {table_tiered_headers.PARENT_REASON}
            record_dispositions = (*dispositions, *(('cancelled',) if cancellation_rule else ()))
            if (number is None or number != sequences.get(source_id, 0) + 1
                    or source_row is None or not 0 < source_row <= row_count + 1
                    or disposition not in record_dispositions
                    or reason not in (*reason_codes, "flow_deleted")):
                _invalid("自动表格记录位置或处置无效")
            if source_id in csv_tail_sources:
                if (source_row != number + 1 or flow_id is not None or (disposition, reason) not in {
                        ("unresolved", table_import.CSV_TAIL_SOURCE_REASON), ("non_transaction", "blank_record")}):
                    _invalid("末行缺格的CSV只能恢复原位置的来源记录")
            elif reason == table_import.CSV_TAIL_SOURCE_REASON:
                _invalid("末行缺格的CSV处置与来源规则不一致")
            if source_id in csv_physical_sources:
                profile = source_profiles[source_id]
                source_only = {("unresolved", table_import.CSV_PHYSICAL_SOURCE_REASON), ("non_transaction", "blank_record")}
                if profile in table_import.CSV_REPORTED_HEADER_PROFILES:
                    # The omitted physical header can follow a preserved preamble.
                    offset = source_row - number
                    before_header = offset == 0 and csv_source_offsets.get(source_id, 0) == 0
                    if not (before_header and reason in {"blank_record", "preamble"}
                            or offset == 1 and reason != "preamble"):
                        _invalid("来源记录与已核物理表头不相符")
                    csv_source_offsets[source_id] = offset
                    source_only.add(("auxiliary", "preamble"))
                else:
                    explicit_scope = profile == table_import.CSV_SOURCE_COLUMN_PROFILE
                    offset = csv_source_offsets.setdefault(source_id, source_row - number if explicit_scope else 1)
                if (offset not in (0, 1) or source_row != number + offset or flow_id is not None
                        or (disposition, reason) not in source_only):
                    _invalid("列数不同的原表仅可恢复物理来源记录")
            elif reason == table_import.CSV_PHYSICAL_SOURCE_REASON:
                _invalid("列数不同的CSV处置与来源规则不一致")
            if source_id in short_header_bank_sources:
                if (source_row != number + 1 or flow_id is not None or (disposition, reason) not in {
                        ("unresolved", table_import.CSV_SHORT_HEADER_BANK_REASON), ("non_transaction", "blank_record")}):
                    _invalid("列数不同的银行原栏仅可恢复原位置的来源记录")
            elif reason == table_import.CSV_SHORT_HEADER_BANK_REASON:
                _invalid("银行原栏处置与来源规则不一致")
            if reason == table_import.CSV_TAIL_INCOMPLETE_REASON and (
                    source_profiles[source_id] not in table_import.CSV_TAIL_COMPLETE_ROW_PROFILES
                    or disposition != "unresolved" or flow_id is not None):
                _invalid("末行缺格记录的处置与来源规则不一致")
            sequences[source_id] = number
            counts[source_id, path] = counts.get((source_id, path), 0) + 1
            # The first header is the one omitted journal row; later headers
            # are retained with their own disposition. A sequence declaration
            # cannot move an entry into another table region during a replay.
            previous_row = previous_source_rows.get((source_id, path), 0)
            if role == "table" and source_row == previous_row + 2:
                header_regions[source_id, path] = source_row - 1
            if reason == "repeated_header":
                header_regions[source_id, path] = source_row
            previous_source_rows[source_id, path] = source_row
            if key != table_import.record_key(path, member_digest, source_row):
                _invalid("自动表格记录键与成员或位置不一致")
            ledger_rule = source_profiles[source_id] in table_import.SOURCE_LEDGER_PROFILES
            if not isinstance(details_json, str) or len(details_json.encode("utf-8")) > (source_ledger.MAX_BYTES + 8192 if ledger_rule else 8192):
                _invalid("自动表格语义元数据过大或无效")
            details = json.loads(details_json)
            if flow_id in clocked and isinstance(details, dict):
                # The record joined the payment, or wrote it, while it stood at its day alone.
                dated = {**dict(zip(flow_fields, facts)), "trade_time": datetime.datetime.combine(clocked[flow_id].date(), datetime.time.min)}
                if import_validation.duplicate_digest_matches(details.get("flow_sha256"), dated, import_validation.stated_trade_numbers(details)):
                    facts[flow_fields.index("trade_time")] = dated["trade_time"]
            replay = None
            # Withdrawing a reopened observation retires its link just
            # like any other. Check the unchanged historical pair below.
            # Neither the stored disposition nor the operation is revived.
            if (source_id in retired_endpoints and disposition == "removed" and reason == "flow_deleted"
                    and linked_disposition is None and flow_id is None and isinstance(details, dict)
                    and (table_import.table_amount_sign.ENDS_FIELD in details or reversal_support.FIELD in details)):
                disposition, reason = "non_transaction", table_import.table_amount_sign.PAIRED
            if source_profiles[source_id] == table_import.SHORT_TAB_PREFIX_PROFILE:
                # One header, then every physical record. No other member,
                # substitution of the final record or financial link for it.
                last = number == row_count
                if (len(by_source[source_id]) != 1 or source_row != number + 1 or not isinstance(details, dict)
                        or details.get("sheet") != "" or details.get("source_row") != str(source_row)
                        or last != (reason == table_import.CSV_TAIL_INCOMPLETE_REASON)
                        or last and (details.get("validation_issues") != reason or source_ledger.FIELD in details
                                     or "source_field_evidence" in details or "source_time_evidence" in details)):
                    _invalid("末行缺格 TAB 的原行位置或待核范围不符")
            if pdf_observed:
                reference = source_id, path
                rows_seen = pdf_observations.setdefault(reference, [])
                size = pdf_member_sizes.get(reference, 0)
                family_fields = {"evidence_family", "family_member_sha256"}
                if (source_profiles[source_id] not in table_archive.EVIDENCE_PROFILES
                        or not 0 < size <= pdf_text_observations.MAX_BYTES
                        or not 1 <= row_count <= pdf_text_observations.MAX_ROWS
                        or source_row != len(rows_seen) + 1 or source_row > row_count
                        or disposition != pdf_text_observations.DISPOSITIONS[reason]
                        or flow_id is not None or linked_disposition is not None
                        or len(details_json.encode("utf-8")) > pdf_text_observations.MAX_RECORD_BYTES
                        or not isinstance(details, dict)
                        or (set(details) & family_fields) not in (set(), family_fields)
                        or any(not isinstance(details[field], str) or not re.fullmatch(r"[0-9a-f]{64}", details[field])
                               for field in family_fields if field in details)):
                    _invalid("归档 PDF 来源观察位置或处置无效")
                rows_seen.append((reason, {field: value for field, value in details.items() if field not in family_fields}))
                continue
            detail_fields = table_import.DETAILS_FIELDS
            if source_id in instruction_readers:
                detail_fields |= {"instruction_fields"}
            if source_id in standalone_auxiliary:
                reported = details.get("source_role") if isinstance(details, dict) else None
                if (not isinstance(reported, str) or reported not in table_import.STANDALONE_SOURCE_ROLES
                        or standalone_roles.setdefault(source_id, reported) != reported
                        or source_row != number + 1 or flow_id is not None or linked_disposition is not None
                        or (disposition, reason) not in {("auxiliary", "auxiliary_table"),
                                                       ("unresolved", "column_count_mismatch")}):
                    _invalid("独立辅助资料的来源角色、原行或处置不一致")
            if source_profiles[source_id] == table_import.CSV_PAIRED_MARKER_HEADER_PROFILE:
                from . import reported_headers

                detail_fields |= {"source_field_evidence"}
                if not isinstance(details, dict) or reported_headers.paired_marker_evidence(
                        details.get("source_field_evidence", "[]")) is None:
                    _invalid("两种原报标志的来源位置无效")
            account_material = source_profiles[source_id] in table_import.reported_account_material.PROFILES
            if account_material:
                detail_fields |= table_contracts.DETAILS_FIELDS | {"source_account_column"}
                if (not isinstance(details, dict) or path != "table.csv" or role != "auxiliary"
                        or len(by_source[source_id]) != 1 or source_row != number + 1
                        or details.get("source_role") != "account" or flow_id is not None or linked_disposition is not None
                        or (disposition, reason) not in {
                            ("auxiliary", "auxiliary_table"), ("unresolved", "account_material_scope_pending")}):
                    _invalid("账户资料原报账号与来源范围不一致")
                column = details.get("source_account_column")
                if disposition == "auxiliary":
                    if (not isinstance(column, str) or not re.fullmatch(r"[1-9][0-9]{0,3}", column)
                            or int(column) > table_import.MAX_COLUMNS
                            or material_account_columns.setdefault(source_id, column) != column):
                        _invalid("账户资料原报账号原列无效")
                elif column is not None:
                    _invalid("待核账户资料不能登记原报账号")
                if source_profiles[source_id] == table_import.reported_account_material.LISTING_PROFILE:
                    detail_fields |= {"source_field_evidence"}
                    fields = table_import.reported_account_material.listing_evidence(
                        details.get("source_field_evidence", "[]"))
                    if fields is None or [str(index) for index, field in fields.items()
                                          if field["role"] == table_import.reported_account_material.ACCOUNT] != (
                                              [column] if column is not None else []):
                        _invalid("原报账号与登记的原列不一致")
            if source_id in reported_csv_sources:
                expected_family = reported_csv_families[source_id]
                if not isinstance(details, dict) or any(details.get(k) != v for k, v in expected_family.items()):
                    _invalid("已核证流水的来源指纹与已登记成员不一致")
                detail_fields |= expected_family.keys()
            grouped_report = source_profiles[source_id] == table_import.STANDALONE_REPORTED_GROUPS_PROFILE
            scoped_client_report = source_profiles[source_id] == table_import.SCOPED_CLIENT_FEEDBACK_PROFILE
            if scoped_client_report:
                from . import client_feedback

                detail_fields |= {client_feedback.FIELD, table_archive.INTAKE_ROLE_DETAIL}
                if (role != "auxiliary" or path != "table.csv" or len(by_source[source_id]) != 1 or row_count != 1
                        or not 0 < size <= table_import.MAX_CSV_TAIL_SOURCE_BYTES
                        or source_row != 2 or flow_id is not None or linked_disposition is not None
                        or not isinstance(details, dict)
                        or not (scope := client_feedback.decode_verified(details.get(client_feedback.FIELD), source_row))
                        or (details.get("source_role"), disposition, reason) != client_feedback.outcome(scope)
                        or details.get("reason") != client_feedback.reason(scope)):
                    _invalid("客户反馈原栏、适用声明与来源处置不一致")
            if grouped_report:
                datum = table_import.REPORTED_PARTY_GROUPS_DETAIL
                detail_fields |= {datum}
                if (role != "auxiliary" or disposition != "auxiliary" or reason != "auxiliary_table"
                        or path != "table.csv" or len(by_source[source_id]) != 1 or not 1 <= row_count <= 31
                        or flow_id is not None or linked_disposition is not None or source_row != number + 1
                        or not isinstance(details, dict) or details.get("source_role") != "reported_party_fields"
                        or details.get("financial_effect") != "not_a_flow"
                        or not table_archive.valid_reported_party_scope(details.get(datum), details.get("reason"), source_row)):
                    _invalid("人员资料原栏、内容限定与来源处置不一致")
            if source_profiles[source_id] == table_import.REPORTED_PERSONNEL_FEEDBACK_PROFILE:
                from . import personnel_residence
                detail_fields |= {personnel_residence.FIELD}
                if (role != "auxiliary" or disposition != "auxiliary" or reason != "auxiliary_table"
                        or path != "table.csv" or len(by_source[source_id]) != 1
                        or not 1<=row_count<=5
                        or size > table_import.MAX_CSV_TAIL_SOURCE_BYTES or source_row != number + 1
                        or flow_id is not None or linked_disposition is not None
                        or not isinstance(details, dict) or details.get("source_role") != "client"
                        or details.get("financial_effect") != "not_a_flow"
                        or not isinstance(details.get(personnel_residence.FIELD),str)):
                    _invalid("人员资料来源原行或处置范围不一致")
                try:
                    address=json.loads(details[personnel_residence.FIELD])
                except (ValueError,TypeError):
                    _invalid("人员资料住址原答无效")
                if not table_archive.valid_personnel_record(address,details.get("reason"),source_row):
                    _invalid("人员资料住址原答与来源说明不一致")
            if source_profiles[source_id] in table_import.STANDALONE_ADDRESS_FEEDBACK_PROFILES:
                current_profile = source_profiles[source_id]
                complete_width = current_profile in table_import.COMPLETE_ADDRESS_FEEDBACK_PROFILES
                datum = table_import.REPORTED_ADDRESS_SCOPE_DETAIL
                detail_fields |= {datum}
                unresolved = disposition == "unresolved"
                expected_reason = "column_count_mismatch" if unresolved else "auxiliary_table"
                expected_effect = "undetermined" if unresolved else "not_a_flow"
                if (role != "auxiliary" or disposition not in ("auxiliary", "unresolved")
                        or reason != expected_reason or path != "table.csv" or len(by_source[source_id]) != 1
                        or not 1 <= row_count < table_import.MAX_CSV_TAIL_SOURCE_ROWS
                        or (not complete_width and size > table_import.MAX_CSV_TAIL_SOURCE_BYTES)
                        or flow_id is not None or linked_disposition is not None or source_row != number + 1
                        or not isinstance(details, dict) or details.get("source_role") != table_archive.RESIDENTIAL_FEEDBACK_ROLE
                        or table_archive.INTAKE_ROLE_DETAIL in details
                        or details.get("financial_effect") != expected_effect
                        or not table_archive.valid_standalone_address_scope(
                            details.get(datum), details.get("reason"), disposition, source_row, row_count + 1,
                            complete_width=complete_width,
                            document_reply=current_profile == table_import.REPORTED_DOCUMENT_FEEDBACK_PROFILE,
                            scoped_short=current_profile == table_import.SCOPED_SHORT_ADDRESS_FEEDBACK_PROFILE)):
                    _invalid("住宅联系反馈原栏、地址陈述范围与来源处置不一致")
                if source_id in scoped_address_sources:
                    scope=json.loads(details[datum])
                    address_qualifications.setdefault(source_id,{})[source_row]=(scope["scope_basis"],scope["scope_references"],scope.get("reported_document"))
            if source_profiles[source_id] == table_import.STANDALONE_MEASURE_FEEDBACK_PROFILE:
                from . import table_measure_feedback

                datum = table_measure_feedback.DETAIL_FIELD
                detail_fields |= {datum}
                if (role != "auxiliary" or disposition != "auxiliary" or reason != "auxiliary_table"
                        or path != "table.csv" or len(by_source[source_id]) != 1
                        or flow_id is not None or linked_disposition is not None or source_row != number + 1
                        or not isinstance(details, dict) or details.get("source_role") != "freeze"
                        or details.get("financial_effect") != "not_a_flow"
                        or not table_measure_feedback.valid_scope(
                            details.get(datum), details.get("reason"), source_row, row_count + 1)):
                    _invalid("银行措施反馈原栏与来源处置不一致")
                measure_evidence.setdefault(source_id,{})[source_row]=json.loads(details[datum])["evidence_cells"]
            if source_profiles[source_id] in {table_import.STANDALONE_SUBACCOUNT_PROFILE,
                                               table_import.REPORTED_SUBACCOUNT_FIELDS_PROFILE}:
                datum = table_import.SUBACCOUNT_RELATION_DETAIL
                detail_fields |= {datum}
                if (role != "auxiliary" or disposition != "auxiliary" or reason != "auxiliary_table"
                        or flow_id is not None or linked_disposition is not None or source_row != number + 1
                        or not isinstance(details, dict) or details.get("source_role") != "subaccount"
                        or details.get(datum) != table_import.SUBACCOUNT_MATERIAL_ONLY):
                    _invalid("子账户原报关系与来源处置不一致")
            if source_profiles[source_id] == table_import.CHECKED_SUBACCOUNT_PROFILE:
                datum = table_import.SUBACCOUNT_RELATION_DETAIL
                detail_fields |= {datum, "subaccount_source_columns"}
                coords = str(details.get("subaccount_source_columns", "")).split(",")
                if (len(coords) != 2 or not all(re.fullmatch(r"[1-9][0-9]?", c) and int(c)<=32 for c in coords)
                        or coords[0] == coords[1] or not str(details.get("reason","")).startswith(
                            f"R{source_row}C{coords[0]} 与 R{source_row}C{coords[1]}")
                        or path != "table.csv" or len(by_source[source_id]) != 1 or role != "auxiliary"
                        or disposition not in ("auxiliary", "unresolved") or flow_id is not None
                        or linked_disposition is not None or source_row != number + 1
                        or not isinstance(details, dict) or details.get("source_role") != "subaccount"
                        or details.get(datum) not in {table_import.SUBACCOUNT_MATERIAL_ONLY, "reported_parent_child_pair"}
                        or (details.get(datum) == "reported_parent_child_pair") != (
                            details.get("reason") == f"R{source_row}C{coords[0]} 与 R{source_row}C{coords[1]}"
                            " 的开户号与子账户号经本表全区核对，同一来源行配对；未认定现实或全局归属。")
                        or disposition == "auxiliary" and (reason != "auxiliary_table" or details.get("financial_effect") != "not_a_flow")
                        or disposition == "unresolved" and (reason != "subaccount_child_unproved" or details.get(datum) != table_import.SUBACCOUNT_MATERIAL_ONLY)):
                    _invalid("来源子账户原列核对与处置不一致")
            account_feedback = source_profiles[source_id] == table_import.STANDALONE_ACCOUNT_FEEDBACK_PROFILE
            if account_feedback:
                disposition_reasons = {("auxiliary", "auxiliary_table"),
                                       ("unresolved", "column_count_mismatch"),
                                       ("unresolved", "account_material_scope_pending")}
                detail_fields |= {"source_field_evidence"}
                if (role != "auxiliary" or path != "table.csv" or len(by_source[source_id]) != 1
                        or flow_id is not None or linked_disposition is not None or source_row != number + 1
                        or (disposition, reason) not in disposition_reasons
                        or not isinstance(details, dict) or details.get("source_role") != "account"
                        or (disposition == "auxiliary") != ("source_field_evidence" in details)
                        or (disposition == "auxiliary" and table_archive.account_feedback_evidence(
                            details["source_field_evidence"]) is None)):
                    _invalid("银行账户反馈原行或来源用途不一致")
            subaccount_profile = source_profiles[source_id]
            report_fields_profile = subaccount_profile == table_import.REPORTED_SUBACCOUNT_FIELDS_PROFILE
            if report_fields_profile or (subaccount_profile in {
                    table_import.STANDALONE_SUBACCOUNT_PROFILE, table_import.CHECKED_SUBACCOUNT_PROFILE,
            } and "source_field_evidence" in details):
                detail_fields |= {"source_field_evidence"}
                if (path != "table.csv" or len(by_source[source_id]) != 1 or not 1 <= row_count <= 31
                        or disposition != "auxiliary" or details.get("financial_effect") != "not_a_flow"
                        or not table_archive.valid_reported_subaccount_fields(details, check_report_reason=report_fields_profile)):
                    _invalid("子账户报告的原列角色或来源范围无效")
            if source_profiles[source_id] == table_archive.TRIAL_MEMBER_PROFILE:
                detail_fields |= {table_import.TRIAL_MEMBER_PROFILE_FIELD}
            if role == "auxiliary" and source_profiles[source_id] in (
                *table_archive.EVIDENCE_PROFILES, table_import.VOUCHER_REFERENCE_EVIDENCE_PROFILE,
            ):
                detail_fields |= {table_archive.INTAKE_ROLE_DETAIL}
            if isinstance(details, dict) and balance_chain.STATEMENT_FIELD in details:
                if (details.get(table_archive.INTAKE_ROLE_DETAIL) != "description"
                        or balance_chain.read_statement(details[balance_chain.STATEMENT_FIELD]) is None):
                    _invalid("说明的余额含义记录无效")
                detail_fields |= {balance_chain.STATEMENT_FIELD}
            if reason == table_archive.UNREADABLE_REASON:
                detail_fields |= {table_archive.RETENTION_DETAIL}
            if source_profiles[source_id] in table_import.CONFIRMED_LAYOUT_PROFILES:
                detail_fields |= {table_import.CONFIRMED_LAYOUT_FIELD, table_import.CONFIRMED_NOTE_FIELD}
            if ledger_rule:
                detail_fields |= {source_ledger.FIELD}
            if source_profiles[source_id] in bank_posting_pairs.PROFILES:
                detail_fields |= {bank_posting_pairs.FIELD}
            if source_profiles[source_id] in table_import.PRECISE_PROFILES:
                detail_fields |= {table_import.table_sign_declarations.DETAIL_FIELD}
            if source_profiles[source_id] == table_direction_recheck.PROFILE or tiered_journal is not None:
                detail_fields |= {table_direction_recheck.DETAIL_FIELD}
            if tiered_journal is not None:
                detail_fields |= _TIERED_DETAILS
            if source_profiles[source_id] in table_import.REFERENCE_ROLE_PROFILES:
                detail_fields |= table_import.FIELD_EVIDENCE_DETAILS
            if isinstance(details, dict) and source_column_use.TEXT_DETAIL in details:
                try:
                    _head, text_fields = source_column_use.read_text_detail(details[source_column_use.TEXT_DETAIL], source_row)
                except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
                    _invalid("说明原列用途与登记位置不符")
                if (source_column_use.joined(text_fields)
                        and cell_readings.get(source_id, 0) < source_column_use.JOINED_CELL_READING):
                    _invalid("拼接的说明原列依据须由单元格读法 v7 或更高写入")
                if source_profiles[source_id] not in table_import.SUPPORTED_PROFILES:
                    _invalid("说明原列用途超出已登记表格")
                detail_fields |= {source_column_use.TEXT_DETAIL}
            if (source_id in short_header_bank_sources
                    or source_profiles[source_id] in {table_import.CSV_REPORTED_PLACE_TAIL_PROFILE, *table_import.CSV_COLUMN_USE_PROFILES}):
                detail_fields |= table_import.FIELD_EVIDENCE_DETAILS
            if (source_profiles[source_id] in table_import.CSV_COLUMN_USE_PROFILES and isinstance(details, dict)
                    and source_column_use.DETAIL in details):
                try:
                    use = source_column_use.read_detail(details[source_column_use.DETAIL], table_import.MAX_COLUMNS)
                except (TypeError, ValueError, RecursionError):
                    _invalid("来源用途物理位置无效")
                if (not use or csv_source_offsets[source_id] != 1 or disposition != "unresolved"
                        or not use["region"][0] < source_row <= use["region"][1] <= row_count + 1
                        or source_use_regions.setdefault(source_id, use["region"]) != use["region"]):
                    _invalid("来源用途与已登记表区或记录不符")
                detail_fields |= {source_column_use.DETAIL}
            if (source_profiles[source_id] in table_import.CSV_DIRECTION_ROWS_PROFILES
                    and isinstance(details, dict) and retained_directions.DETAIL in details):
                try:
                    reported_direction = retained_directions.read_detail(
                        details[retained_directions.DETAIL],
                        scoped=source_profiles[source_id] != table_import.PREVIOUS_CSV_DIRECTION_ROWS_PROFILE)
                except (TypeError, ValueError, RecursionError):
                    _invalid("来源方向用途原位无效")
                column = reported_direction["header_column"]
                if (disposition != "unresolved" or source_row != number + 1
                        or details.get("financial_effect") != "undetermined"
                        or direction_headings.setdefault(source_id, column) != column):
                    _invalid("来源方向用途超出原表或资金边界")
                detail_fields |= {retained_directions.DETAIL}
            if source_profiles[source_id] in table_import.TIME_ROLE_PROFILES:
                detail_fields |= table_import.TIME_EVIDENCE_DETAILS
            if source_profiles[source_id] == table_import.TRADE_CLOCK_PRECISION_TRIAL_PROFILE:
                detail_fields |= {table_import.CORROBORATED_TRADE_CLOCK_FIELD}
            contract_rule = source_profiles[source_id] in table_import.CONTRACT_PROFILES
            if contract_rule:
                detail_fields |= table_contracts.DETAILS_FIELDS
            if (source_profiles[source_id] in table_import.SOURCE_LEDGER_PROFILES
                    or source_profiles[source_id] in table_import.CSV_DIRECT_ORIGINAL_PROFILES):
                detail_fields |= table_import.table_amount_sign.DETAILS_FIELDS
                sign = table_import.table_amount_sign
                questions = table_import.table_question_scope
                if isinstance(details, dict) and sign.CARD_ACTION_SIDE in details:
                    card_side = details[sign.CARD_ACTION_SIDE]
                    if (source_id not in card_action_readers or role != "table" or card_side not in ("in", "out")
                            or disposition not in (*accepted, "removed")
                            or disposition != "removed" and (flow_id is None or linked_disposition not in accepted
                                or sign.card_action_side(details, dict(zip(flow_fields, facts))) != card_side)):
                        _invalid("信用卡收付依据与登记读法、原金额或本方收付不符")
                if isinstance(details, dict) and not questions.DETAILS.isdisjoint(details):
                    if source_id not in scoped_readers or role != "table" or not questions.valid(details, source_row):
                        _invalid("原表待核问题的范围无效")
                    detail_fields |= questions.DETAILS
                replay = readbacks.pop((source_id, number), None)
                if replay and (role != "table" or not isinstance(details, dict)):
                    _invalid("冲正原件回读依据不属于原表")
                if role == "table" and isinstance(details, dict) and (replay or reversal_support.FIELD in details):
                    try:
                        if not sealed or source_id not in operations or (replay or flow_id is not None) and not operations[source_id]:
                            _invalid("冲正原行缺少对应的来源操作或校验依据")
                        if replay:
                            if source_id not in former_readers or source_id in retired_endpoints:
                                _invalid("冲正原件回读依据与原读法不符")
                            checked = reversal_support.with_readback(details, key, replay)
                        else:
                            if source_id not in ledger_readers:
                                _invalid("冲正原行依据与登记读法不符")
                            detail_fields |= {reversal_support.FIELD}
                            checked = details
                        if flow_id is not None and linked_disposition not in accepted:
                            _invalid("冲正原行的来源关联无效")
                        ledger_pairs.add(source_id, path, member_digest, source_row, number, disposition, reason, checked,
                                         link=flow_id, stored=dict(zip(flow_fields, facts)), header=header_regions.get((source_id, path)))
                    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError, RecursionError):
                        _invalid("冲正原行与本方账簿、收付方向或配对依据不符")
                if source_id in endpoint_readers and role == "table" and isinstance(details, dict):
                    detail_fields |= {sign.ENDS_BOOK, sign.ENDS_FIELD}
                    try:
                        if sign.ENDS_BOOK in details:
                            two_ended_reversals.read_book(details[sign.ENDS_BOOK])
                        if sign.ENDS_FIELD in details:
                            endpoint_pairs.add(source_id, path, member_digest, source_row, number,
                                               disposition, reason, details, link=flow_id)
                            if flow_id is not None:
                                original = two_ended_reversals._decode(details, source_row)
                                if (linked_disposition not in accepted or two_ended_reversals.print_identity(
                                        dict(zip(flow_fields, facts))) != two_ended_reversals.print_identity(original)):
                                    _invalid("已重新计入的冲正原行与流水不一致")
                    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError, RecursionError):
                        _invalid("冲正原行的两端、账簿或配对依据无效")
                if isinstance(details, dict) and any(field in details and not sign.valid_question(details[field])
                                                     for field in (sign.QUESTION, sign.PARTY_FIELD)):
                    _invalid("收付方向待决问题无效")
                if isinstance(details, dict) and sign.DIRECTION_ASKED_BY in details and not re.fullmatch(r"[1-9]\d{0,8}", str(details[sign.DIRECTION_ASKED_BY])):
                    _invalid("代为提问的原行无效")
                if isinstance(details, dict) and sign.USER_ANSWERS in details and not sign.valid_answers(details[sign.USER_ANSWERS]):
                    _invalid("用户对本表的回答无效")
                if isinstance(details, dict) and not row_amounts.valid(details):
                    _invalid("原行金额的问题或回答无效")
                if isinstance(details, dict) and sign.ANSWER in details and not sign.answered(details[sign.ANSWER]):
                    _invalid("用户指定的收付方向无效")
                if isinstance(details, dict) and sign.OPEN_ROW in details and sign.open_facts(details[sign.OPEN_ROW]) is None:
                    _invalid("收付方向未定的原行事实无效")
                if (isinstance(details, dict) and table_import.table_amount_sign.POSTING_FIELD in details
                        and table_import.table_amount_sign.read_posting(details[table_import.table_amount_sign.POSTING_FIELD]) is None):
                    _invalid("冲正行所写的事实无效")
            if source_profiles[source_id] in table_archive.REFERENCE_PROFILES | table_import.SOURCE_ROLE_PROFILES:
                detail_fields |= table_import.REFERENCE_DETAILS_FIELDS
            if source_id in reference_sources:
                detail_fields |= {table_import.VERIFIED_REFERENCE_DETAIL, table_import.VERIFIED_REFERENCE_OCCURRENCE}
            if cancellation_rule:
                detail_fields |= table_cancellations.DETAILS_FIELDS
            if source_profiles[source_id] in evidence_resolution.PROFILES:
                detail_fields |= {evidence_resolution.DETAIL_FIELD, "occurrence_scope", "evidence_family", "family_member_sha256"} | import_attachments.DETAILS_FIELDS
            elif source_profiles[source_id] in table_import.BANK_FEEDBACK39_WORKBOOK_PROFILES:
                # This ordinary workbook has a single physical ledger member.
                # These are source coordinates, not identity/event claims.
                family = hashlib.sha256(evidence_resolution._json(
                    ["logical-source-family-v1", [(path, member_digest, "table")]]).encode()).hexdigest()
                if (len(by_source[source_id]) != 1 or role != "table" or path != "worksheets/0001"
                        or not isinstance(details, dict)
                        or details.get("evidence_family") != family
                        or details.get("family_member_sha256") != hashlib.sha256(path.encode()).hexdigest()):
                    _invalid("银行工作簿成员指纹与原位置不一致")
                detail_fields |= {"evidence_family", "family_member_sha256"}
            if source_profiles[source_id] in event_resolution.PROFILES:
                detail_fields |= {event_resolution.DETAIL_FIELD, event_resolution.LEDGER_FIELD}
            if disposition in ("imported", "duplicate", "removed"):  # A withdrawn row keeps its journal.
                detail_fields |= {counterparty_copies.CARD}
            if (not isinstance(details, dict) or not set(details).issubset(detail_fields)
                    or any(not isinstance(value, str) or len(value.encode("utf-8")) > (
                        source_ledger.MAX_BYTES if field == source_ledger.FIELD else
                        table_tiered_headers.MAX_BYTES if field in _TIERED_DETAILS else
                        8192 if source_profiles[source_id]==table_import.REPORTED_PERSONNEL_FEEDBACK_PROFILE and field in ("personnel_residence_source","reason") else
                        8192 if source_id in scoped_address_sources and field in ("reason",table_import.REPORTED_ADDRESS_SCOPE_DETAIL) else
                        8192 if source_id in measure_feedback_sources and field in ("reason","reported_measure_feedback") else
                        client_feedback.MAX_EVIDENCE_BYTES if scoped_client_report and field == client_feedback.FIELD else
                        source_column_use.TEXT_DETAIL_LIMIT if field == source_column_use.TEXT_DETAIL else
                        table_import.table_amount_sign.POSTING_LIMIT if field in {
                            table_import.table_amount_sign.POSTING_FIELD, table_import.table_amount_sign.ENDS_FIELD,
                            reversal_support.FIELD} else
                        8192 if field in {table_import.table_question_scope.ALSO_OWNER, table_import.table_question_scope.ALSO_SCALE,
                                          evidence_resolution.DETAIL_FIELD, table_import.table_amount_sign.QUESTION, table_import.table_amount_sign.PARTY_FIELD, table_import.table_amount_sign.ANSWER} else 2048 if field in {bank_posting_pairs.FIELD, event_resolution.DETAIL_FIELD, table_import.table_sign_declarations.DETAIL_FIELD, "source_field_evidence", "source_time_evidence", source_column_use.DETAIL, retained_directions.DETAIL} else 1024)
                           for field, value in details.items())):
                _invalid("自动表格语义元数据无效")
            if "instruction_fields" in details_json:
                try:
                    basis = json.loads(details.get("table_structure_basis") or "{}")
                except ValueError:
                    _invalid("收付指令原栏依据无效")
                if not isinstance(basis, dict) or ("instruction_fields" in basis and "instruction_fields" in details):
                    _invalid("收付指令原栏依据重复或无效")
                fields = details.get("instruction_fields")
                if "instruction_fields" in basis:
                    fields = json.dumps(basis["instruction_fields"])
                if fields is not None and not import_posting_overlap.instruction_fields(fields):
                    _invalid("收付指令原栏依据无效")
            if printed_figures.FIELD in details and printed_figures.read(details[printed_figures.FIELD]) is None:
                _invalid("原件所印手续费或汇率的登记无效")
            if source_ledger.OWN_CARD_FIELD in details:
                try:
                    source_ledger.validate_own_card(details[source_ledger.OWN_CARD_FIELD])
                except ValueError:
                    _invalid("来源本方卡号无效")
                if source_ledger.FIELD in details:
                    _invalid("来源本方卡号与来源记账语义重复")
            if feedback_limits.DETAIL_FIELD in details and (
                    reason not in feedback_limits.REASONS or feedback_limits.read(details[feedback_limits.DETAIL_FIELD]) is None):
                _invalid("查询超限说明与来源记录不一致")
            adopted_reference = details.get(table_import.VERIFIED_REFERENCE_DETAIL)
            if (source_profiles[source_id] == table_import.CSV_TAIL_REFERENCE_PROFILE
                    and (path != "table.csv" or disposition in {"imported", "duplicate"} and adopted_reference is None)):
                _invalid("末行缺格的资金记录缺少同原表的编号用途核证")
            if adopted_reference is not None:
                source_digest = reference_sources[source_id]
                workbook_title = details.get("sheet")
                bound_member = (path == "table.csv" and member_digest == source_digest
                                or path == "worksheets/0001" and bool(workbook_title)
                                and member_digest == table_import.xlsx_member_digest(source_digest, 1, workbook_title))
                if (adopted_reference != table_import.VERIFIED_REFERENCE_POLICY or role != "table"
                        or len(by_source[source_id]) != 1 or not bound_member
                        or header_regions.get((source_id, path)) != 1 or source_row != number + 1
                        or source_row > 256 or details.get("trade_no_basis") == "legacy_voucher_fallback"):
                    _invalid("编号用途与来源物理表区或交易号依据不一致")
                reference_counts[source_id] = reference_counts.get(source_id, 0) + 1
            if (occurrence := details.get(table_import.VERIFIED_REFERENCE_OCCURRENCE)) is not None and (
                    adopted_reference is None or not table_import.VERIFIED_REFERENCE_OCCURRENCE_FORMAT.fullmatch(occurrence)
                    or path != "worksheets/0001" or details.get("trade_no_basis") != "none"):
                _invalid("独立凭证记录与空主号来源证明不一致")
            if (leaf_profile := details.get(table_import.TRIAL_MEMBER_PROFILE_FIELD)) is not None:
                workbook_path = table_import.archive_workbook_path(path)
                leaf_is_workbook = bool(workbook_path and workbook_path.lower().endswith(".xlsx"))
                if (leaf_profile not in table_import.TRIAL_TABLE_PROFILES
                        or leaf_profile == table_import.TRADE_CLOCK_PRECISION_TRIAL_PROFILE
                        or leaf_is_workbook != (leaf_profile in table_import.TRIAL_XLSX_PROFILES)
                        or not leaf_is_workbook and not path.lower().endswith(".csv")):
                    _invalid("目录叶成员来源规则与物理类型不一致")
            if table_import.CONFIRMED_LAYOUT_FIELD in details:
                if role != "table":
                    _invalid("已确认物理映射必须属于交易表")
                try:
                    layout = table_import.validate_confirmed_layout_detail(
                        details[table_import.CONFIRMED_LAYOUT_FIELD], header_regions.get((source_id, path)), source_row
                    )
                except (ValueError, TypeError):
                    _invalid("已确认物理映射与来源位置不一致")
                if disposition == "unresolved" and (
                    layout["policy"] != table_import.CONFIRMED_LAYOUT_EVIDENCE_POLICY or flow_id is not None
                    or not table_import.retained_split_conflict(disposition, reason, details)
                ):
                    _invalid("已确认物理映射的未决记录不符合受理规则")
                regions = physical_layouts.setdefault((source_id, path), {})
                header = layout["header_row"]
                prior, seen = regions.get(header, (layout, 0))
                if prior != layout:
                    _invalid("同一表区的已确认物理映射不一致")
                regions[header] = (layout, seen + 1)
            if tiered_rule:
                sheet_name = details.get("sheet")
                reference = source_id, path
                if reference not in sheet_names:
                    if (not sheet_name or member_digest != table_import.xlsx_member_digest(
                            tiered_sources[source_id], int(path[-4:]), sheet_name)):
                        _invalid("分层表头不属于已登记工作表")
                    sheet_names[reference] = sheet_name
                if sheet_name != sheet_names[reference] or details.get("source_row") != str(source_row):
                    _invalid("分层表头不属于已登记工作表或物理行")
            if tiered_journal is not None:
                tiered_journal.record(previous_row, source_row, reason, disposition, details)
                header_regions[source_id, path] = tiered_journal.header
            if (source_id in scoped_readers and (table_import.table_question_scope.ALSO_OWNER in details
                                                 or table_import.table_question_scope.ALSO_SCALE in details)):
                has_secondary = True
                if not table_import.table_question_scope.valid_position(
                        details, header_regions.get((source_id, path)), path, member_digest, scoped_digests[source_id]):
                    _invalid("原表待核问题的来源位置无效")
            ledger_entry = None
            if source_ledger.FIELD in details:
                try:
                    ledger_entry = source_ledger.validate(details[source_ledger.FIELD])
                except (ValueError, TypeError, KeyError):
                    _invalid("来源记账语义无效")
                if ledger_entry["policy"] == source_ledger.UNORIENTED_POLICY and source_profiles[source_id] not in table_import.UNORIENTED_PROFILES:
                    _invalid("未知方向来源记账与解析版本不符")
                if ledger_entry["policy"] == source_ledger.SOURCE_OBSERVATION_POLICY and source_profiles[source_id] not in table_import.SOURCE_OBSERVATION_PROFILES:
                    _invalid("原始观察与解析版本不符")
                if ledger_entry["header_scope"] != header_regions.get((source_id, path)):
                    _invalid("来源记账范围与来源表头不一致")
                # As below, only a duplicate link may name its flow under the
                # other date/clock separator.
                kept = dict(zip(flow_fields, facts))
                stated = ledger_entry["row"]
                if flow_id is not None and any((stated[field] or "") != (kept[field] or "") for field in _PARTIES):
                    # The import may fill what its entry leaves blank, not with the own number where the entry has
                    # it not; a duplicate's table may spell its holder otherwise.
                    own_side = {"out": "payer", "in": "payee"}.get(ledger_entry["direction"])
                    own_name = f"{own_side}_name" if disposition == "duplicate" else None
                    if any((stated[field] or "") != (kept[field] or "") and stated[field] and field != own_name for field in _PARTIES) or any(
                            (kept[f"{side}_account"] or "") != (stated[f"{side}_account"] or "")
                            and ((kept[f"{side}_account"] or "") == stated["self_account"]) != (side == own_side) for side in ("payer", "payee")):
                        _invalid("来源记账与保留原始分录不一致")
                    unlike.add((source_id, path, source_row))
                    stated = {**stated, **{field: kept[field] for field in _PARTIES}}
                if disposition == "duplicate" and any((stated[field] or "") != (kept[field] or "") for field in ("self_account", "self_name")):
                    # The flow keeps the own side its first import wrote, which this record does not know: none, its
                    # holder otherwise, a card, 现金, or (up to v0.1.17) the other end of the payment. With no record left
                    # that wrote it, a package of this program answers for any but the first and the last in its meta.json.
                    if (sealed and kept["self_account"] and kept["self_account"] != stated["self_account"] and flow_id in unwritten
                            and {kept["self_account"], stated["self_account"]} != {kept["payer_account"], kept["payee_account"]}):
                        third_sides[flow_id] = kept["self_account"]
                    unlike.add((source_id, path, source_row))
                    stated = {**stated, **{field: kept[field] for field in ("self_account", "self_name")}}
                if flow_id is not None and (ledger_entry["kind"] == "context"
                        or not (import_validation.duplicate_digest_matches(
                                    table_import.flow_digest(stated), kept,
                                    (stated.get("trade_no") or "",),
                                    respelled=source_profiles[source_id] in respelled_duplicate_profiles)
                                if disposition == "duplicate"
                                else table_import.flow_digest(stated)
                                == table_import.flow_digest(kept))
                        or any(stated[field] != kept.get(field, "")
                               for field in ("self_account", "self_name"))):
                    _invalid("来源记账与保留原始分录不一致")
            literal = ledger_entry.get("direction_literal") if ledger_entry is not None else None
            if source_id in deposit_sources:
                try:
                    fields = json.loads(details.get("source_field_evidence", "[]"))
                except (ValueError, RecursionError):
                    _invalid("存取款字面缺少原列依据")
                directions = [field for field in fields if isinstance(field, dict) and field.get("field") == "direction"] if isinstance(fields, list) else []
                if role != "table" or source_row != number + 1 or header_regions.get((source_id, path)) != 1 or len(directions) != 1:
                    _invalid("存取款字面缺少已登记的原行与方向列")
                [direction] = directions
                index, column, raw = (direction.get(field) for field in ("column_index", "column", "raw"))
                if (direction.get("role") != "direction" or column != deposit_mappings[source_id]
                        or type(index) is not int or not 1 <= index <= table_import.MAX_COLUMNS
                        or raw not in ("存款", "取款") or deposit_positions.setdefault(source_id, (index, column)) != (index, column)
                        or (flow_id is not None and ledger_entry is None)):
                    _invalid("存取款字面与已登记方向列不一致")
                if ledger_entry is not None and (raw != ledger_entry["source_direction"]
                        or (raw == "存款") != (literal is not None)
                        or literal is not None and (index, column) != (literal["column_index"], literal["column"])):
                    _invalid("存取款字面方向与原行证据不一致")
                deposit_terms.setdefault(source_id, set()).add(raw)
            elif literal is not None:
                _invalid("存款字面证据与来源解析版本不一致")
            if bank_posting_pairs.FIELD in details:
                try:
                    pair_contract = bank_posting_pairs.validate(details[bank_posting_pairs.FIELD])
                except (ValueError, TypeError, KeyError):
                    _invalid("银行双侧过账契约无效")
                try:
                    source_fields = json.loads(details.get("source_field_evidence", "[]"))
                except ValueError:
                    _invalid("银行双侧过账的来源字段依据无效")
                if not isinstance(source_fields, list) or any(not isinstance(item, dict)
                        or not isinstance(item.get("role"), str) or not isinstance(item.get("raw"), str) for item in source_fields):
                    _invalid("银行双侧过账的来源字段依据无效")
                if not pair_contract["independent_references"] and any(
                        item.get("role") == "independent_voucher_reference"
                        and bank_posting_pairs.independent_reference(item.get("raw")) for item in source_fields):
                    _invalid("独立凭证与银行双侧过账契约不一致")
                voucher = None
                if ledger_entry and details.get("trade_no_basis") == "legacy_voucher_fallback":
                    voucher = next((item["raw"].strip() for item in source_fields if item["role"] == "independent_voucher_reference"), None)
                    booked = ledger_entry["row"]["trade_no"]
                    if voucher is None and details.get("source_field_evidence_limited") == "true":
                        voucher = booked  # The bounded journal can omit the original cell.
                    else:
                        # A repeated row is booked under its posting's number and keeps its own beside it, also once
                        # an upgrade made it the row that imported the posting (upgrade_reread.own_retained_flows).
                        support = _duplicate_support(details)
                        if "trade_no" in support["not_adopted"] and support.get("own_number", voucher) == voucher:
                            voucher = booked
                if ledger_entry and ledger_entry["kind"] == "financial" and (
                        not bank_posting_pairs.states_booked_reference(pair_contract, ledger_entry["row"]["trade_no"], voucher)
                        or not bank_posting_pairs.states_counterparty_bank(pair_contract, ledger_entry["row"][
                            "payee_bank" if ledger_entry["direction"] == "out" else "payer_bank"])):
                    _invalid("银行双侧过账契约与来源事实不一致")
            if ("source_time_evidence" in details and not table_import.table_time_formats.validate_source_time_evidence(details["source_time_evidence"])):
                _invalid("来源时间依据无效")
            if table_import.CORROBORATED_TRADE_CLOCK_FIELD in details:
                clock = details[table_import.CORROBORATED_TRADE_CLOCK_FIELD]
                if (not table_import.validate_corroborated_trade_clock(clock, details.get("source_time_evidence"))
                        or flow_id is not None and str(dict(zip(flow_fields, facts))["trade_time"]) != clock):
                    _invalid("来源细时钟与保留时间依据不一致")
            if table_import.table_sign_declarations.DETAIL_FIELD in details:
                if not table_import.table_sign_declarations.validate_proof(
                        details[table_import.table_sign_declarations.DETAIL_FIELD],
                        scoped_legs=source_profiles[source_id] == table_import.BANK_COMPONENT_TRIAL_PROFILE,
                        member=path, source_row=source_row):
                    _invalid("金额符号来源声明无效")
            has_direction_heading = ledger_entry is not None and "direction_heading" in ledger_entry
            if table_direction_recheck.DETAIL_FIELD in details:
                scope = header_regions.get((source_id, path))
                try:
                    review = table_direction_recheck.validate(details[table_direction_recheck.DETAIL_FIELD], scope)
                except (ValueError, TypeError, KeyError, RecursionError):
                    _invalid("收付方向复判依据无效")
                verified = review["status"] == "verified"
                historical_conflict = (reason == "conflicting_field" and details.get("counterparty_basis")
                    in {table_import.HISTORY_CONFLICT_BASIS, table_import.ARCHIVE_HISTORY_CONFLICT_BASIS})
                valid_disposition = (disposition in (*accepted, "removed") and verified
                                     or disposition == "unresolved" and (not verified or historical_conflict))
                if role != "table" or source_row <= scope or not valid_disposition or has_direction_heading != verified:
                    _invalid("收付方向复判与来源处置不一致")
                if tiered_journal and tiered_journal.proof:
                    tier_columns = {claim[0] for claim in tiered_journal.proof["columns"]}
                    if any(column["column_index"] in tier_columns or column["column_index"] > tiered_journal.proof["width"]
                           for column in review["columns"]):
                        _invalid("收付复判列与分层表头已证明的列冲突")
                if verified and (ledger_entry["direction_heading"], ledger_entry["source_direction"], ledger_entry["direction"]) != (
                        review["columns"][0]["column"], review["columns"][0]["raw"], review["direction"]):
                    _invalid("收付方向复判与来源记账不一致")
            elif has_direction_heading:
                _invalid("来源收付标题缺少复判依据")
            if event_resolution.DETAIL_FIELD in details:
                event_resolution.validate_reference(details[event_resolution.DETAIL_FIELD])
                if role != "table" or disposition not in {"imported", "duplicate", "unresolved", "cancelled", "removed", "non_monetary"}:
                    _invalid("事件参考声明与来源处置不一致")
            if event_resolution.LEDGER_FIELD in details:
                ledger_evidence = event_resolution.validate_ledger(details[event_resolution.LEDGER_FIELD])
                if role != "table" or disposition not in {"imported", "duplicate", "unresolved", "cancelled", "removed"}:
                    _invalid("账本声明与来源处置不一致")
                if (ledger_evidence["posting_scope"] and
                        int(ledger_evidence["posting_scope"]) != header_regions.get((source_id, path))):
                    _invalid("记账顺序作用域与来源表头区域不一致")
            if source_profiles[source_id] in evidence_resolution.PROFILES and any(not isinstance(details.get(field), str) or not re.fullmatch(r"[0-9a-f]{64}", details[field]) for field in ("evidence_family", "family_member_sha256")):
                _invalid("身份证据逻辑来源指纹无效")
            if evidence_resolution.DETAIL_FIELD in details:
                evidence = evidence_resolution.validate_evidence(details[evidence_resolution.DETAIL_FIELD])
                expected_role = details.get("source_role") if role == "auxiliary" else "transaction"
                if evidence["role"] != expected_role:
                    _invalid("自动表格身份声明与来源角色不一致")
                if flow_id is not None:
                    original = dict(zip(flow_fields, facts))
                    ends = {side: item["account"] or item["card"] for side, item in evidence.get("endpoints", {}).items()}
                    if {"payer", "payee"} <= ends.keys() and _turned(original, (ends["payer"], ends["payee"])):
                        _invalid("身份声明与保留流水的收付方向不一致")
                    for side, item in evidence.get("endpoints", {}).items():
                        if side == "counter":
                            if (source_profiles[source_id] not in table_import.SOURCE_OBSERVATION_PROFILES
                                    or source_ledger.FIELD not in details or ledger_entry["direction"] != "unknown"):
                                _invalid("中性对方声明与来源观察不一致")
                            named = ledger_entry.get("counterparty", {})
                            same = not item["card"] and (
                                item["account"] == evidence_resolution.number_text(named.get("account", ""))
                                and all(item[key] == named.get(key, "") for key in ("name", "bank")))
                        else:
                            same = (item["account"] or item["card"]) == evidence_resolution.number_text(original.get(side + "_account") or "")
                        if not same:
                            unlike.add((source_id, path, source_row))
                            break
            # Auxiliary members can carry no money contract. Validate any
            # contract they do carry; table members keep the full requirement.
            if (contract_rule and role != "attachment"
                    and (role != "auxiliary" or table_contracts.DETAILS_FIELDS.intersection(details))
                    and not table_contracts.validate_details(details, disposition,
                        "repeated_header" if reason == table_tiered_headers.PARENT_REASON else reason)):
                _invalid("自动表格来源契约元数据无效")
            if ("trade_no_basis" in details and details["trade_no_basis"] not in (
                    "source_transaction_id", "legacy_voucher_fallback", "none")):
                _invalid("自动表格交易编号依据无效")
            if "source_row" in details and details["source_row"] != str(source_row):
                _invalid("自动表格语义位置与来源记录不一致")
            effect = ("source_reported" if disposition in (*accepted, "removed") else
                      "analysis_excluded" if disposition == "cancelled" else
                      "undetermined" if disposition == "unresolved" else
                      "no_movement" if disposition == "non_monetary" else "not_a_flow")
            if details.get("financial_effect") != effect:
                _invalid("自动表格财务影响与处置不一致")
            if (disposition in accepted and reason != "transaction_valid"
                    or disposition == "removed" and reason != "flow_deleted"
                    or (disposition == "cancelled") != (reason == "matched_cancellation")
                    or disposition == "non_monetary" and reason != "zero_amount"
                    or disposition == "non_transaction" and reason not in (
                        "blank_record", "repeated_header", "feedback_only", "failed_transaction", table_tiered_headers.PARENT_REASON,
                        table_import.table_amount_sign.PAIRED, table_import.table_status.LIMIT_CHANGE,
                        table_import.table_status.INSTRUCTION, table_import.table_status.LEFT_OUT,
                        table_import.table_structure_reading.FOOTER_REASON,
                        table_import.table_structure_reading.TOTAL_REASON,
                        table_import.table_structure_reading.SUMMARY_ROW_REASON,
                        table_import.table_structure_reading.UPPER_HEADER_REASON,
                        table_import.table_structure_reading.ROW_GROUP_REASON)
                    or disposition == "auxiliary" and reason not in ("preamble", "auxiliary_table", "non_business_attachment")
                    or disposition == "unresolved" and reason in (
                        "transaction_valid", "flow_deleted", "zero_amount", "blank_record",
                        "repeated_header", "preamble", "auxiliary_table", "feedback_only", "failed_transaction")):
                _invalid("自动表格原因与处置不一致")
            if (reason == "failed_transaction" and details.get("reported_status") != "explicit_failure"
                    or "reported_status" in details and details["reported_status"] not in (
                        "source_reported_success", "explicit_failure",
                        *( ("unknown",) if source_profiles[source_id] in table_import.PRECISE_PROFILES else () ))
                    or details.get("reported_status") == "explicit_failure" and reason != "failed_transaction"):
                _invalid("自动表格交易状态与处置不一致")
            if source_transaction_status.DETAIL_FIELD in details and (
                    details[source_transaction_status.DETAIL_FIELD] != source_transaction_status.POLICY
                    or source_profiles[source_id] not in table_import.PRECISE_PROFILES
                    or role != "table" or "reported_status" not in details):
                _invalid("自动表格原报状态范围或规则无效")
            auxiliary_disposition = (disposition == "auxiliary" and reason == "auxiliary_table"
                                     or disposition == "unresolved" and reason in (
                                         "row_width", "column_count_mismatch", trial_delayed_pair.COVERAGE_REASON))
            if source_profiles[source_id] == table_import.CHECKED_SUBACCOUNT_PROFILE and reason == "subaccount_child_unproved":
                auxiliary_disposition = disposition == "unresolved"
            if scoped_client_report and reason == client_feedback.SCOPE_REASON:
                auxiliary_disposition = disposition == "unresolved"
            if (account_material or account_feedback) and reason == "account_material_scope_pending":
                auxiliary_disposition = disposition == "unresolved"
            wrong_scope = details.get(table_import.CONFIRMED_NOTE_FIELD)
            if (wrong_scope is not None) != (reason == table_import.WRONG_FIELD_NOTE_ROW):
                _invalid("字段说明错址记录缺少原引用位置")
            if wrong_scope is not None:
                if (role != "auxiliary" or details.get("source_role") != "field_description"
                        or disposition != "unresolved" or flow_id is not None
                        or details.get("validation_issues") != reason):
                    _invalid("字段说明错址与来源处置不一致")
                try:
                    scope = table_import.validate_confirmed_note_scope(wrong_scope)
                except (ValueError, TypeError):
                    _invalid("字段说明错址的原引用位置无效")
                wrong_field_notes.append((source_id, path, scope))
                auxiliary_disposition = True
            field_description = (role == "auxiliary" and details.get("source_role") == "field_description"
                                 and source_profiles[source_id] in table_import.CONFIRMED_LAYOUT_PROFILES
                                 and (disposition == "auxiliary" and reason == "auxiliary_table"
                                      or wrong_scope is not None))
            if field_description:
                field_description_sources.add(source_id)
                if wrong_scope is None:
                    field_description_members.add((source_id, path))
            if role == "attachment":
                expected = ("non_business_attachment" if details.get("attachment_kind") == "finder_metadata"
                            or details.get("attachment_kind") == "system_metadata" and source_profiles[source_id] in table_archive.SUPPORTED_PROFILES
                            else "unsupported_attachment")
                if reason == table_archive.UNREADABLE_REASON:
                    policy = details.get(table_archive.RETENTION_DETAIL)
                    if (not (policy == table_archive.MEMBER_RETENTION_POLICY and source_profiles[source_id] in table_archive.EVIDENCE_PROFILES
                             and details.get("attachment_kind") in (".csv", ".tsv", ".txt", ".xls", ".xlsx")
                             or policy == table_archive.MEMBER_ISOLATION_POLICY and source_profiles[source_id] in table_archive.SUPPORTED_PROFILES
                             and details.get("attachment_kind") in table_archive.ISOLATED_MEMBER_KINDS)):
                        _invalid("不可读成员处置与来源版本不一致")
                    expected = table_archive.UNREADABLE_REASON
                if source_profiles[source_id] not in evidence_resolution.PROFILES or details.get("source_role") != "attachment" or reason != expected or disposition != ("auxiliary" if expected == "non_business_attachment" else "unresolved"):
                    _invalid("附件处置与保全记录不一致")
            if reason == table_archive.UNREADABLE_REASON and role != "attachment":
                _invalid("不可读记录必须对应原始附件")
            intake_role = details.get(table_archive.INTAKE_ROLE_DETAIL)
            if reason == trial_delayed_pair.COVERAGE_REASON and (
                    intake_role != trial_delayed_pair.ROLE or disposition != "unresolved" or source_row != 1 or row_count != 1):
                _invalid("清算对应表的覆盖缺口记录无效")
            if (intake_role is not None and (not isinstance(intake_role, str)
                    or intake_role not in table_archive.INTAKE_DECLARED_ROLES
                    or table_archive.INTAKE_DECLARED_ROLES[intake_role] != details.get("source_role"))):
                _invalid("材料声明用途与来源角色不符")
            if (role == "auxiliary" and not auxiliary_disposition
                    or role == "table" and reason == "auxiliary_table"
                    or role == "auxiliary" and not field_description and details.get("source_role") not in (
                        "account", "client", "manifest", "subaccount", "freeze",
                        *table_import.table_structure_reading.AUXILIARY_ROLES,
                        *(("reported_party_fields",) if grouped_report else ()),
                        *((table_archive.RESIDENTIAL_FEEDBACK_ROLE,) if source_profiles[source_id] in table_import.STANDALONE_ADDRESS_FEEDBACK_PROFILES else ()),
                        *(("description",) if intake_role in {"description", *trial_delayed_pair.DELAYED_ROLES,
                                                              trial_delayed_pair.SAME_INSTANT_ROLE} else ()))
                    or role not in ("auxiliary", "attachment") and "source_role" in details):
                _invalid("自动表格辅助来源角色不一致")
            issues = details.get("validation_issues")
            if (not contract_rule and (reason in table_contracts.VALIDATION_ISSUES
                    or table_contracts.VALIDATION_ISSUES.intersection((issues or "").split(",")))):
                _invalid("自动表格余额契约不属于该解析版本")
            if (details.get("counterparty_basis") == table_import.ROLE_CONFLICT_BASIS
                    and (source_profiles[source_id] not in table_import.ROLE_PROFILES or disposition != "unresolved"
                         or "conflicting_field" not in (issues or "").split(","))):
                _invalid("自动表格身份冲突标记无效")
            if (details.get("counterparty_basis") == table_import.HISTORY_CONFLICT_BASIS
                    and (source_profiles[source_id] not in table_import.SUPPORTED_PROFILES or disposition != "unresolved"
                         or "conflicting_field" not in (issues or "").split(","))):
                _invalid("自动表格历史冲突标记无效")
            if (details.get("counterparty_basis") == table_import.ARCHIVE_HISTORY_CONFLICT_BASIS
                    and (source_profiles[source_id] not in table_import.SUPPORTED_PROFILES | table_archive.SUPPORTED_PROFILES
                         or disposition != "unresolved" or reason != "conflicting_field"
                         or "conflicting_field" not in (issues or "").split(","))):
                _invalid("归档参与的历史冲突标记无效")
            if ("validation_basis" in details
                    and (details["validation_basis"] != table_import.FINANCIAL_CONFLICT_BASIS
                         or source_profiles[source_id] not in table_import.FINANCIAL_PROFILES or disposition != "unresolved"
                         or not table_import.FINANCIAL_VALIDATION_ISSUES.intersection((issues or "").split(",")))):
                _invalid("自动表格资金校验冲突标记无效")
            cancelled_negative = (disposition == "cancelled"
                                  and details.get("cancellation_role") == "cancellation"
                                  and issues == "negative_amount")
            if issues is not None and not cancelled_negative and (disposition != "unresolved" or not issues
                    or issues.split(",")[0] != reason
                    or any(issue not in reason_codes for issue in issues.split(","))):
                _invalid("自动表格未确定原因无效")
            digest = details.get("flow_sha256")
            cancelled_original = disposition == "cancelled" and details.get("cancellation_role") == "original"
            if disposition in (*accepted, "removed") or cancelled_original:
                if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    _invalid("自动表格交易缺少规范事实摘要")
            elif digest is not None:
                _invalid("非流水记录不能声明规范交易摘要")
            if disposition in accepted:
                flow = dict(zip(flow_fields, facts))
                if (linked_disposition != disposition or flow_id is None
                        or flow["amount"] is None or flow["amount"] <= 0
                        or flow["trade_time"] is None
                        # Only a duplicate link (an ordinary table, archive or
                        # folder member) may name its flow under the other
                        # date/clock separator.
                        # A duplicate may also name a flow whose transaction
                        # number is another placeholder (F77, duplicate
                        # reading v7): its field evidence states its own.
                        or not (import_validation.duplicate_digest_matches(
                                    digest, flow, import_validation.stated_trade_numbers(details),
                                    respelled=source_profiles[source_id] in respelled_duplicate_profiles)
                                if disposition == "duplicate"
                                else digest == table_import.flow_digest(flow))):
                    _invalid("自动表格流水与来源规范事实不一致")
                if adopted_reference is not None:
                    _verify_package_reference_fields(details, flow, source_id, reference_columns, member_digest)
                    if occurrence is not None and reference_occurrences.setdefault((source_id, flow_id), occurrence) != occurrence:
                        _invalid("不同独立凭证记录不能链接为同一流水")
                if has_cancellation_profile:
                    known_facts.setdefault(key, []).append((source_id, flow))
                if cancellation_rule:
                    current_facts[source_id, number] = flow
            elif flow_id is not None and not replay and not {table_import.table_amount_sign.ENDS_FIELD, reversal_support.FIELD}.intersection(details) and not (ledger_rule and ledger_entry
                    and ledger_entry["kind"] != "context" and role == "table"
                    and (ledger_entry["kind"] == "ledger" or cancelled_original)
                    and linked_disposition in accepted):
                _invalid("非有效交易记录不能关联分析流水")
            if cancellation_rule:
                evidence_records.setdefault(source_id, []).append({
                    "record_no": number, "member_path": path, "source_row": source_row,
                    "record_key": key, "disposition": disposition,
                    "reason_code": reason, "details": details,
                })
    if has_secondary:
        # Without originals, an independently recorded number cell can still
        # establish the width of this exact row. Leave absent widths unknown.
        for number_table in {"source_number_cells", "source_number_unnamed_cells"} & paths.keys():
            if check.execute(f"""with anchors as (
                    select source_id,member_path,source_row,
                           unnest(json_extract_string(details_json, ['$.table_question_also_account',
                                                                      '$.table_question_also_unit'])) as question
                    from import_records where contains(details_json, '"table_question_also_'))
                select 1 from {number_table} n join anchors a using (source_id,member_path,source_row)
                where a.question is not null and (
                    n.header_row <> cast(json_extract(a.question, '$.table') as bigint)
                    or n.header_width < list_max(json_extract(a.question, '$.cells[*].column')::bigint[]))
                limit 1""").fetchone():
                _invalid("原表待核问题的原格超出已登记表区")
    if sealed and _sides_digest(sorted(third_sides.items())) != kept_sides:
        _invalid("来源记账与保留原始分录不一致")
    if address_qualifications:
        from . import residential_scope_notes
        for source_id,entries in address_qualifications.items():
            documents=({row:item[2] for row,item in entries.items()}
                       if source_profiles[source_id]==table_import.REPORTED_DOCUMENT_FEEDBACK_PROFILE else None)
            links=residential_scope_notes.referenced_rows({row:item[0] for row,item in entries.items()},documents=documents)
            if links is None or any(links.get(row)!=item[1] for row,item in entries.items()):
                _invalid("住宅联系反馈的更正原位与整个登记表区不一致")
    if measure_evidence:
        from . import table_measure_feedback
        for records in measure_evidence.values():
            shared=[]
            for position,cells in records.items():
                for cell in cells:
                    if cell[0]==position and table_measure_feedback._is_shared(table_measure_feedback._analyse_cell(*cell)):
                        shared.append(cell)
                        if len(shared)>table_measure_feedback._MAX_FOREIGN_CELLS:
                            _invalid("措施说明作用表区超过登记范围")
            for position,cells in records.items():
                if [item for item in cells if item[0]!=position]!=sorted(item for item in shared if item[0]!=position):
                    _invalid("措施说明引用未覆盖相同登记表区的原陈述")
    if any(deposit_terms.get(source_id) != {"存款", "取款"} for source_id in deposit_sources):
        _invalid("存取款字面依据缺少同表区的原词对照")
    if any(sequences[source_id] != count for source_id, count in reference_counts.items()):
        _invalid("同一原表的编号用途未覆盖全部来源行")
    physical_layout_sources = {source_id for source_id, _ in physical_layouts}
    if not field_description_sources <= physical_layout_sources:
        _invalid("字段说明缺少同原件的已确认物理表区")
    for source_id, member_path, scope in wrong_field_notes:
        target = physical_layouts.get((source_id, scope["member_path"]), {}).get(scope["header_row"])
        if ((source_id, member_path) not in field_description_members or target is None
                or target[0]["policy"] != scope["policy"] or scope["target_row"] > target[0]["last_row"]):
            _invalid("字段说明错址不属于同原件已确认的数据区")
    if any(reference[0] in physical_layout_sources and values[0] == "table" and reference not in physical_layouts
           for reference, values in member_rows.items()):
        _invalid("已确认原件存在未登记物理映射的交易表")
    for member, regions in physical_layouts.items():
        boundaries = sorted(regions)
        for header, following in zip(boundaries, [*boundaries[1:], previous_source_rows[member] + 1]):
            layout, count = regions[header]
            if layout["last_row"] != following - 1 or count != following - header - 1:
                _invalid("已确认物理映射的表区末行或来源行数不闭合")
    if any(counts.get(reference, 0) != values[2] for reference, values in member_rows.items()):
        _invalid("自动表格成员记录数不闭合")
    try:
        endpoint_pairs.finish()
        ledger_pairs.finish()
    except ValueError:
        _invalid("冲正原行缺少另一端的配对依据")
    for reference, observations in pdf_observations.items():
        _, digest, count = member_rows[reference]
        if len(observations) != count:
            _invalid("归档 PDF 来源观察行数不闭合")
        try:
            restored = pdf_text_observations.replay_journal(
                [details for _, details in observations], digest, pdf_member_sizes[reference], reference[1], archive=True)
            if any(record["reason_code"] != reason for (reason, _), record in zip(observations, restored["records"], strict=True)):
                raise ValueError("archive PDF observation reason changed")
        except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError, RecursionError):
            _invalid("归档 PDF 来源观察原位无效")
    proved_sources = set()
    for (source_id, path), journal in tiered_members.items():
        journal.finish(previous_source_rows.get((source_id, path), 0))
        valid_proof = journal.has_grouped_evidence if journal.allow_groups else journal.has_evidence
        if valid_proof:
            proved_sources.add(source_id)
    if proved_sources != set(tiered_sources):
        _invalid("分层来源缺少实际表头边界证明")
    for source_id, records in evidence_records.items():
        try:
            table_cancellations.validate_evidence(records)
        except ValueError:
            _invalid("自动表格成对效果排除证据不闭合")
        for record in records:
            details = record["details"]
            if details.get("cancellation_policy") != table_cancellations.POLICY:
                continue
            if record["disposition"] == "cancelled":
                actual = []
                for previous_source, flow in known_facts.get(record["record_key"], ()):
                    previous_time, proof_time = source_times[previous_source], source_times[source_id]
                    later = (previous_time is not None and proof_time is not None
                             and previous_time > proof_time)
                    if details.get("cancellation_role") == "cancellation":
                        if not later:
                            _invalid("自动表格负向排除与保留历史流水冲突")
                        continue
                    matching = (details["flow_sha256"] == table_import.flow_digest(flow)
                                and details["cancellation_own_account_sha256"] == table_cancellations.hash_value(flow.get("self_account") or "")
                                and details["cancellation_own_name_sha256"] == table_cancellations.hash_value(flow.get("self_name") or ""))
                    # A later source can disclose a competing interpretation.
                    # Preserve that history: coverage reports its conflict and
                    # effective_flows only excludes facts matching this proof.
                    # Equal/missing operation times cannot establish that order.
                    if not later or matching:
                        actual.append(flow)
            else:
                # Witnesses and other observations describe this assessment's
                # linked flow. Other sources may retain different mappings of
                # that physical row without changing this proof's facts.
                linked = current_facts.get((source_id, record["record_no"]))
                actual = (linked,) if linked is not None else ()
            for flow in actual:
                _table_cancellation_flow(details, flow, table_cancellations, _not_adopted(record))


def _not_adopted(record):
    """The facts a duplicate states and was not booked under (import_reprints.adopt), its own observation retained."""
    details = record["details"]
    if record["disposition"] != "duplicate" or "cancellation_role" in details:
        return frozenset()
    return frozenset(_duplicate_support(details)["not_adopted"]) & {"trade_no", "self_account", "currency"}


def _duplicate_support(details):
    """What a repeated row keeps of its own cells (import_reprints.adopt); no fields where that is absent or malformed."""
    nothing = {"not_adopted": []}
    try:
        basis = json.loads(details.get("table_structure_basis") or "{}")
    except (TypeError, ValueError, RecursionError):
        return nothing
    support = basis.get("duplicate_support") if isinstance(basis, dict) else None
    fields = support.get("not_adopted") if isinstance(support, dict) else None
    if (not isinstance(fields, list) or not all(isinstance(field, str) for field in fields)
            or not re.fullmatch(r"[0-9a-f]{64}", str(support.get("observed_sha256")))):
        return nothing
    return support


def _table_cancellation_flow(details, flow, policy, not_adopted=frozenset()):
    """Bind slim source evidence to an actual flow authorized by its record role.

    Without a retained flow the original digest remains a historical commitment;
    a case package cannot establish the authenticity of an omitted source file.
    """
    from . import table_import

    own_account, own_name = flow.get("self_account") or "", flow.get("self_name") or ""
    account_hash = policy.hash_value(own_account)
    actual_time = flow["trade_time"].strftime("%Y-%m-%d %H:%M:%S.%f")
    primary_reference = (policy.hash_value(flow.get("trade_no") or "")
                         if details.get("trade_no_basis") == "source_transaction_id" else "")
    account_columns = ((details["cancellation_account_column"],)
                       if "cancellation_account_column" in details else policy.ACCOUNT_COLUMNS)
    actual_scopes = {policy.scope_digest(column, account_hash, flow["currency"])
                     for column in account_columns}
    # A negative the amount-sign reading booked (its signed cell retained) is
    # observed as written; the flow carries the direction that reading gave.
    signed_read = details["cancellation_movement"] == "negative" and "source_signed_amount" in details
    # The importer digests the source cell as written. A placeholder such as
    # "-" reads as no number (trade_no_basis "none", or the row's voucher as
    # "legacy_voucher_fallback"), so the flow cannot show the digested text;
    # such a row may carry it only while it pairs nothing and its flow has no
    # number, or only the voucher (whose digest it is not).
    basis, stated = details.get("trade_no_basis"), flow.get("trade_no") or ""
    unbound_placeholder = ("cancellation_role" not in details and details["cancellation_reference_sha256"] != ""
                           and (basis == "none" and not stated
                                or basis == "legacy_voucher_fallback" and stated
                                and details["cancellation_reference_sha256"] != policy.hash_value(stated)))
    # A row that prints a posting stated already is booked under the facts of that posting. What it observed itself
    # keeps its digests; it pairs nothing.
    if (details["cancellation_time"] != actual_time
            or details["cancellation_movement"] != "positive" and not signed_read
            or details["cancellation_scope_sha256"] not in actual_scopes and not {"self_account", "currency"} & not_adopted
            or details["cancellation_reference_sha256"] != primary_reference and not unbound_placeholder and "trade_no" not in not_adopted):
        _invalid("自动表格成员观察与保留流水事实不一致")
    if "cancellation_amount" not in details:
        return
    if signed_read:
        if (details.get("flow_sha256") != table_import.flow_digest(flow)
                or _feedback_amount(details, "cancellation_amount").copy_abs() != flow["amount"]
                or _feedback_amount(details, "cancellation_balance") != flow["balance"]
                or details["cancellation_currency"] != flow["currency"]
                or details["cancellation_own_account_sha256"] != account_hash):
            _invalid("自动表格成对效果排除与保留流水事实不一致")
        return
    direction = details["cancellation_direction"]
    side = "payer" if direction == "out" else "payee"
    if (details.get("flow_sha256") != table_import.flow_digest(flow)
            or _feedback_amount(details, "cancellation_amount") != flow["amount"]
            or _feedback_amount(details, "cancellation_balance") != flow["balance"]
            or details["cancellation_currency"] != flow["currency"]
            or direction not in ("in", "out")
            or own_account != (flow.get(f"{side}_account") or "")
            or own_name != (flow.get(f"{side}_name") or "")
            or details["cancellation_own_account_sha256"] != account_hash
            or details["cancellation_own_name_sha256"] != policy.hash_value(own_name)):
        _invalid("自动表格成对效果排除与保留流水事实不一致")


def _validation_memory():
    """The validation database's buffer budget, in bytes.

    At least 256 MiB; more while the machine has it to spare, as a long write
    may borrow (db.memory_headroom): a large case's journals need about 1 GiB
    and cannot spill. At most 2 GiB, the interactive budget of the case database.
    """
    spare = db.spare_memory()
    step = 256 * 1024**2
    return max(step, min(2 * 1024**3, spare // step * step))


def _listed_sources(meta, key, names, said):
    """The source ids that meta.json lists under ``key``."""
    listed = meta.pop(key, [])
    if not isinstance(listed, list) or not all(isinstance(source, str) for source in listed) \
            or len(set(listed)) != len(listed) or listed and "import_sources.parquet" not in names:
        _invalid(said)
    return listed


def _validate_package(content, directory, unlike=None, *, readbacks=None, judged=None, bare=None):
    """Validate and canonicalize every input before opening the database transaction."""
    source = io.BytesIO(content) if isinstance(content, (bytes, bytearray, memoryview)) else content
    source.seek(0, os.SEEK_END)
    if source.tell() > MAX_PACKAGE_BYTES:
        _invalid("压缩文件不能超过 512MiB")
    source.seek(0)
    try:
        with zipfile.ZipFile(source) as archive:
            infos = archive.infolist()
            if (len(infos) > MAX_PACKAGE_MEMBERS
                    or sum(item.file_size for item in infos) > MAX_PACKAGE_EXPANDED_BYTES):
                _invalid("ZIP 成员数量或展开大小超出处理范围")
            names = [item.filename for item in infos]
            if len(set(names)) != len(names):
                _invalid("ZIP 中有重复文件")
            allowed = {"meta.json", *(f"{t}.parquet" for t in _ALL_PKG_COLS)}
            for item in infos:
                name = item.filename
                limit = MAX_PACKAGE_META_BYTES if name == "meta.json" else MAX_PACKAGE_MEMBER_BYTES
                if not 0 <= item.file_size <= limit:
                    _invalid("ZIP 成员大小超出处理范围")
                if name not in allowed and not (name.startswith("photos/") and photo_name(name[7:])):
                    _invalid("包含格式之外的文件或路径")
                if item.is_dir() or item.flag_bits & 1 or (item.external_attr >> 16) & 0o170000 == 0o120000:
                    _invalid("不支持目录、加密文件或符号链接")
            if not {"meta.json", "flows.parquet"}.issubset(names):
                _invalid("缺少 meta.json / flows.parquet")
            with archive.open("meta.json") as member:
                meta = json.loads(member.read(MAX_PACKAGE_META_BYTES + 1).decode("utf-8"))
            exported = dict(meta) if isinstance(meta, dict) else {}
            if isinstance(meta, dict) and type(meta.get("format")) is int and meta["format"] > LATEST_FORMAT:
                _invalid("案件包版本较新，请升级程序后再导入")
            if not isinstance(meta, dict) or type(meta.get("format")) is not int or meta["format"] not in range(1, LATEST_FORMAT + 1):
                _invalid("不支持的格式版本")
            from . import reversal_support
            if reversal_support.META in meta and not {"import_records.parquet", "import_sources.parquet",
                                                       "import_source_operations.parquet"} <= set(names):
                _invalid("冲正原件回读依据缺少登记记录")
            listed_cards = meta.pop(LISTED_OWN_CARDS, [])
            if (not isinstance(listed_cards, list) or len(listed_cards) > MAX_LISTED_OWN_CARDS
                    or not all(map(_listed_own_card, listed_cards))
                    or len(set(map(tuple, listed_cards))) != len(listed_cards)):
                _invalid("本方卡号对照无效")
            judged_sources = _listed_sources(meta, JUDGED_BESIDE, names, "待重新核对的来源清单无效")
            told = WITHOUT_CELLS in meta or "import_identity_cells.parquet" in names
            bare_sources = _listed_sources(meta, WITHOUT_CELLS, names, "没有原格的来源清单无效")
            mirror_members = {f"{table}.parquet" for table in MIRROR_PKG_COLS} & set(names)
            same_side_members = {f"{table}.parquet" for table in SAME_SIDE_PKG_COLS} & set(names)
            trace_members = {f"{table}.parquet" for table in TRACE_PKG_COLS} & set(names)
            layers = _package_layers(meta, names, mirror_members, same_side_members, trace_members)
            readings_format = layers is not None and "readings" in layers
            if layers is not None:
                meta["format"] = meta.pop("base_format")
            elif meta["format"] in (8, 9):
                # Same-pair (8) and same-side (9) data over an ordinary base
                # format; every other rule below reads the base format unchanged.
                if type(meta.get("base_format")) is not int or meta["base_format"] not in (2, 3, 4, 5, 6, 7):
                    _invalid(f"格式 {meta['format']} 缺少有效的基础格式")
                if len(mirror_members) not in ((2,) if meta["format"] == 8 else (0, 2)):
                    _invalid("同笔认定表必须成对提供")
                decided = {f"{table}.parquet" for table in ("same_side_decisions", "same_side_decision_members")} & set(names)
                if meta["format"] == 8 and same_side_members or meta["format"] == 9 and (
                        not same_side_members or len(decided) == 1) or trace_members:
                    _invalid("同侧待核数据只属于格式 9，认定表须成对提供；追踪状态须声明为层")
                meta["format"] = meta["base_format"]
            elif mirror_members or same_side_members or trace_members or "base_format" in meta:
                _invalid("同笔认定表只属于格式 8，同侧待核数据只属于格式 9，追踪状态须声明为层")
            if layers is None and {f"{table}.parquet" for table in UNNAMED_PKG_COLS} & set(names):
                _invalid("无列名原格层须随声明提供")
            if layers is None and "canvas_drafts.parquet" in names:
                _invalid("画布内容层须随声明提供")
            if layers is None and "import_identity_cells.parquet" in names:
                _invalid("账号原格层须随声明提供")
            source_members = {f"{table}.parquet" for table in PROVENANCE_PKG_COLS} & set(names)
            if source_members and (meta["format"] not in (2, 3, 4, 5, 6, 7) or len(source_members) != 2):
                _invalid("来源追溯表必须在格式 2、3、4 中成对提供")
            journal_members = {f"{table}.parquet" for table in JOURNAL_PKG_COLS} & set(names)
            if journal_members and (len(journal_members) != 2 or len(source_members) != 2):
                _invalid("反馈包日志须与来源追溯表成对提供")
            if meta["format"] in (2, 3, 4, 5, 6, 7) and meta.get("source_files") != "not_included":
                _invalid("来源文件策略无效")
            if not isinstance(meta.get("name"), str) or not meta["name"].strip():
                _invalid("案件名无效")
            paths, photos, digests = {}, {}, {}
            for name in names:
                if not (name.endswith(".parquet") or name.startswith("photos/")):
                    continue
                path = directory / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as member, path.open("xb") as target:
                    digests[name] = _copied(member, target)
                if name.endswith(".parquet"):
                    paths[name[:-8]] = path
                else:
                    photos[name[7:]] = path
    except (zipfile.BadZipFile, UnicodeError, json.JSONDecodeError, RuntimeError, NotImplementedError, EOFError, zlib.error) as exc:
        _invalid(f"ZIP 或元数据损坏（{type(exc).__name__}）")

    try:
        with duckdb_engine.connect(config={"threads": 1, "memory_limit": f"{_validation_memory()}B", "temp_directory": ""}) as check:
            rows = sum(_parquet_row_count(check, path) for path in paths.values())
            if rows > MAX_PACKAGE_ROWS:
                _invalid("Parquet 总行数超出处理范围")
            for table, path in paths.items():
                cols = [c.strip() for c in (ZONED_FLOW_COLS if table == "flows" and meta["format"] == 7 else _ALL_PKG_COLS[table]).split(",")]
                actual = [r[0] for r in check.execute("describe select * from read_parquet(?)", [str(path)]).fetchall()]
                if table == "import_sources" and (SOURCE_READINGS_COL in actual) != readings_format:
                    _invalid("来源读法列须随读法层声明提供")
                if table == "import_sources" and readings_format:
                    cols.append(SOURCE_READINGS_COL)
                if len(actual) != len(cols) or set(actual) != set(cols):
                    _invalid(f"{table} 列不符合格式")
                _check_integer_columns(check, path, table, cols)
                if table in (*PROVENANCE_PKG_COLS, *JOURNAL_PKG_COLS):
                    integral_fields = tuple(field for field in cols if _TYPES.get(field) == "bigint")
                    for field in integral_fields:
                        if check.execute(f"select 1 from read_parquet(?) where {field} is null or not regexp_full_match(cast({field} as varchar),'[0-9]+') limit 1", [str(path)]).fetchone():
                            _invalid(f"{table} 整数字段无效")
                casts = ",".join(f"cast(\"{c}\" as {_TYPES.get(c, 'varchar')}) as \"{c}\"" for c in cols)
                if table == "flows" and meta["format"] != 7:
                    for field in ("trade_time_utc", "trade_time_original", "trade_time_offset"):
                        casts += f",cast(null as {_TYPES.get(field, 'varchar')}) as {field}"
                if table == "canvases":
                    # Snapshots are rewritten after validation. Other members are immutable.
                    check.execute(f"create table canvases as select {casts} from read_parquet(?)", [str(path)])
                else:
                    # Stream the typed member into the private canonical file once. Validate
                    # and restore exactly those bytes, without retaining all journals in RAM.
                    normalized = directory / f"validated-{table}.parquet"
                    if hasattr(check, "complete"):
                        check.complete()
                    member = check.sql(f"select {casts} from read_parquet(?)", params=[str(path)])
                    # A default row group of wide journal strings can exceed the whole budget.
                    member.write_parquet(str(normalized), row_group_size=PACKAGE_ROW_GROUP, compression="zstd")
                    check.read_parquet(str(normalized)).create_view(table)
                    paths[table] = normalized
                if table == "import_sources" and SOURCE_READINGS_COL in cols:
                    from .importer import valid_readings
                    for (value,) in check.execute(
                            f"select distinct {SOURCE_READINGS_COL} from import_sources where {SOURCE_READINGS_COL} is not null").fetchall():
                        try:
                            readings = json.loads(value)
                        except (TypeError, ValueError, RecursionError):
                            readings = None
                        if not valid_readings(readings):
                            _invalid("来源读法版本无效")
                if table == "flows":
                    from . import import_validation
                    for row in _query_package_rows(check, "select * from flows where trade_time_utc is not null or trade_time_original is not null or trade_time_offset is not null"):
                        try:
                            import_validation._facts(row)
                        except (ValueError, TypeError, KeyError):
                            _invalid("交易时间原文、壁钟、偏移与UTC不一致")
                key = ("id" if table in ("flows", "batches", "canvases")
                       else "flow_id,canvas_id" if table == "tracked_flows"
                       else "source_id" if table in ("import_sources", "evidence_sources", "import_source_operations")
                       else "source_id,source_row" if table == "flow_sources"
                       else "source_id,member_path" if table == "import_members"
                       else "source_id,record_no" if table == "import_records"
                       else "source_id,record_no" if table in CELL_PKG_COLS    # of each side
                       else "decision_id" if table in ("mirror_decisions", "same_side_decisions")
                       else "decision_id,flow_id,source_id,source_row" if table == "mirror_decision_members"
                       else "source_id,member_path,source_row,column_index"
                       if table in ("source_number_cells", "source_number_unnamed_cells")
                       else "source_id,member_path" if table in ("source_number_members", "source_number_unnamed")
                       else "decision_id,side,source_sha256,source_size,member_path,member_sha256,source_row"
                       if table == "same_side_decision_members" else "flow_id" if table == "trace_verifications"
                       else "canvas_id,anchor_id,direction" if table == "trace_pending"
                       else "canvas_id,flow_id" if table == "untracked_flows" else "canvas_id" if table == "canvas_drafts"
                       else "anchor_id,direction,chosen_id" if table == "trace_judgments"
                       else "canvas_id,anchor_id,direction" if table == "trace_requests"
                       else "policy" if table == "trace_status" else "batch_id" if table == "trace_unfinished"
                       else "cell,identity" if table == "trace_party_refusals" else "account")
                # Two rows a record, each side on its own: both at once do not fit the memory of a large case.
                for of in ("where side='self'", "where side is distinct from 'self'") if table in CELL_PKG_COLS else ("",):
                    if check.execute(f"select 1 from {table} {of} group by {key} having count(*) > 1 limit 1").fetchone():
                        _invalid(f"{table} 标识重复")
                required = key.split(",")
                if check.execute(f"select 1 from {table} where " + " or ".join(f"{c} is null" for c in required) + " limit 1").fetchone():
                    _invalid(f"{table} 标识为空")
                if "id" in required and check.execute(f"select 1 from {table} where id <= 0 limit 1").fetchone():
                    _invalid(f"{table} 标识无效")
            # Tracing state (the trace_state layer): every column present and well formed,
            # every record and canvas a record and canvas of the package. A
            # receipt or dot that names other original rows is judged on restore.
            canvases_known = "(select id from canvases)" if "canvases" in paths else "(select 0 where false)"
            trace_checks = {
                "trace_verifications": f"""select 1 from trace_verifications where flow_id is null or anchor_id is null
                    or verifier is null or source_sha256 is null or member_path is null or member_sha256 is null
                    or source_row is null or source_row < 1 or receipt_json is null or not json_valid(receipt_json)
                    or json_type(receipt_json) <> 'OBJECT' or flow_id not in (select id from flows)
                    or anchor_id <> 0 and anchor_id not in (select id from flows) limit 1""",
                "trace_pending": f"""select 1 from trace_pending where reason is null or direction not in ('source','target')
                    or candidate_ids is null or not json_valid(candidate_ids) or json_type(candidate_ids) <> 'ARRAY'
                    or identities is null or not json_valid(identities) or json_type(identities) <> 'OBJECT'
                    or anchor_id not in (select id from flows) or canvas_id <> 0 and canvas_id not in {canvases_known} limit 1""",
                "untracked_flows": f"""select 1 from untracked_flows where flow_id not in (select id from flows)
                    or canvas_id <> 0 and canvas_id not in {canvases_known} limit 1""",
                "trace_judgments": """select 1 from trace_judgments where direction not in ('source','target')
                    or state not in ('active','dormant') or judged_at is null
                    or anchor_identity is null or not json_valid(anchor_identity) or json_type(anchor_identity) <> 'ARRAY'
                    or chosen_identity is null or not json_valid(chosen_identity) or json_type(chosen_identity) <> 'ARRAY'
                    or anchor_id not in (select id from flows) limit 1""",
                "trace_status": """select 1 from trace_status where policy is null or stale is null
                    or (select count(*) from trace_status) > 1 limit 1""",
                "trace_unfinished": f"""select 1 from trace_unfinished where batch_id is null or accounts is null
                    or not json_valid(accounts) or json_type(accounts) <> 'ARRAY'
                    or batch_id <> 0 and batch_id not in {"(select id from batches)" if "batches" in paths else "(select 0 where false)"}
                    limit 1""",
                "trace_party_refusals": """select 1 from trace_party_refusals where not regexp_full_match(cell,'[0-9a-f]{64}:[0-9]+-[0-9]+')
                    or not json_valid(identity) or json_type(identity) <> 'ARRAY' or json_array_length(identity) <> 5
                    or json_extract_string(identity,'$[0]') <> 'row' limit 1""",
                "trace_requests": f"""select 1 from trace_requests where direction not in ('source','target')
                    or origin not in ('user','auto')
                    or drawn_ids is null or not json_valid(drawn_ids) or json_type(drawn_ids) <> 'ARRAY'
                    or anchor_id not in (select id from flows) or canvas_id <> 0 and canvas_id not in {canvases_known} limit 1""",
            }
            trace_checks["canvas_drafts"] = f"""select 1 from canvas_drafts where draft is null or not json_valid(draft)
                or json_type(draft) <> 'OBJECT' or length(draft) > {MAX_DRAFT_CHARACTERS}
                or canvas_id <> 0 and canvas_id not in {canvases_known} limit 1"""
            for table, query in trace_checks.items():
                if table in paths and check.execute(query).fetchone():
                    _invalid(f"{table} 内容无效")
            for listed, said in ((judged_sources, "待重新核对的来源清单无效"), (bare_sources, "没有原格的来源清单无效")):
                if listed and check.execute("select 1 from (select unnest(?::varchar[]) one) where one not in (select source_id from import_sources) limit 1",
                                            [listed]).fetchone():
                    _invalid(said)
            if bare is not None and "import_sources" in paths:
                from .services import upgrade_reread
                bare.extend(bare_sources if told else [source for source, in check.execute(
                    "select source_id from import_sources where parser_version in (select unnest(?::varchar[]))", [upgrade_reread.cell_readers()]).fetchall()])
            if judged is not None:
                judged.extend(judged_sources)
            if "import_identity_cells" in paths:
                columns = " or ".join(f"{column} not between 1 and 16384" for column in ("account_column", "card_column", "joined_column"))
                if check.execute(f"""select 1 from import_identity_cells where side not in ('self','counter') or {columns}
                        or others_json is null or not json_valid(others_json) or json_type(others_json)<>'ARRAY' limit 1""").fetchone():
                    _invalid("账号原格内容无效")
                if check.execute("""select 1 from (select unnest(from_json(others_json,'["JSON"]')) one from import_identity_cells
                        where others_json<>'[]') where json_type(one,'$.kind') is distinct from 'VARCHAR'
                            or json_type(one,'$.value') is distinct from 'VARCHAR'
                            or len(list_filter(json_extract(one,'$.*'),lambda said: json_type(said) in ('ARRAY','OBJECT')))>0 limit 1""").fetchone():
                    _invalid("账号原格内容无效")
                if check.execute("""select 1 from import_identity_cells c anti join import_records r
                        on r.source_id=c.source_id and r.record_no=c.record_no limit 1""").fetchone():
                    _invalid("账号原格引用无效")
            if "mirror_decisions" in paths:
                with_sources = "import_sources" in paths
                checks = [
                    """select 1 from mirror_decisions where verdict not in ('same','separate')
                        or actor not in ('user','model','rule')
                        or (supersedes is not null and supersedes not in (select decision_id from mirror_decisions)) limit 1""",
                    """select 1 from mirror_decision_members m where m.side not in ('payer','payee')
                        or m.decision_id not in (select decision_id from mirror_decisions)
                        or m.flow_id not in (select id from flows) limit 1""",
                    """select 1 from mirror_decisions d where (select count(distinct m.side) from mirror_decision_members m
                        where m.decision_id=d.decision_id) <> 2 limit 1""",
                    "select 1 from mirror_decisions group by seq having count(*) > 1 limit 1",
                    "select 1 from mirror_decisions where score_same is not null and (score_same < 0 or score_same > 100) limit 1",
                    "select 1 from mirror_decision_members where source_id<>''"
                        + (" and source_id not in (select source_id from import_sources)" if with_sources else "") + " limit 1",
                ]
                if any(check.execute(query).fetchone() for query in checks):
                    _invalid("同笔认定表引用无效")
            same_side_tables = {"source_number_cells", "source_number_members", *UNNAMED_PKG_COLS} & paths.keys()
            if same_side_tables and ("import_records" not in paths or "import_members" not in paths):
                _invalid("同侧编号原格须与来源日志一同提供")
            # Every same-side column is required but a decision's supersedes:
            # a comparison with NULL would pass the checks below (review item 8).
            for table in {**SAME_SIDE_PKG_COLS, **UNNAMED_PKG_COLS}.keys() & paths.keys():
                required = [column.strip() for column in {**SAME_SIDE_PKG_COLS, **UNNAMED_PKG_COLS}[table].split(",")
                            if column.strip() != "supersedes"]
                if check.execute(f"select 1 from {table} where " + " or ".join(f"{column} is null" for column in required)
                                 + " limit 1").fetchone():
                    _invalid(f"{table} 含空值")
            if "source_number_cells" in paths:
                # The kind of a cell is read from its heading on restore; a
                # heading outside the closed lists is no number cell.
                from .services import import_posting_overlap
                headings = [row[0] for row in check.execute("select distinct heading from source_number_cells").fetchall()]
                if any(not isinstance(name, str) or not (import_posting_overlap._issued(name)
                                                         or name in import_posting_overlap._ROW_ORDINAL)
                       for name in headings):
                    _invalid("同侧编号原格表头无效")
                if check.execute("""select 1 from source_number_cells c
                        where length(c.literal) not between 1 and 512 or c.source_row < 2 or c.header_row < 1
                          or c.header_row >= c.source_row or c.header_width not between 1 and 16384
                          or c.column_index not between 1 and c.header_width
                          or not exists(select 1 from import_records r where r.source_id=c.source_id
                                        and r.member_path=c.member_path and r.source_row=c.source_row)
                        limit 1""").fetchone():
                    _invalid("同侧编号原格引用无效")
            if "source_number_unnamed_cells" in paths:
                # Cells no heading names: their heading names the column only
                # (import_posting_overlap.unnamed_heading), the references as
                # for the number cells.
                if any(not isinstance(row[0], str) or not re.fullmatch(r"（无列名）C[1-9][0-9]{0,4}", row[0])
                       or row[0] != f"（无列名）C{row[1]}" for row in check.execute(
                            "select distinct heading,column_index from source_number_unnamed_cells").fetchall()):
                    _invalid("无列名原格表头无效")
                if check.execute("""select 1 from source_number_unnamed_cells c
                        where length(c.literal) not between 1 and 512 or c.source_row < 2 or c.header_row < 1
                          or c.header_row >= c.source_row or c.header_width not between 1 and 16384
                          or c.column_index not between 1 and c.header_width
                          or not exists(select 1 from import_records r where r.source_id=c.source_id
                                        and r.member_path=c.member_path and r.source_row=c.source_row)
                          or exists(select 1 from source_number_cells n where n.source_id=c.source_id
                                    and n.member_path=c.member_path and n.source_row=c.source_row
                                    and n.column_index=c.column_index)
                        limit 1""").fetchone():
                    _invalid("无列名原格引用无效")
            if "source_number_unnamed" in paths and check.execute("""select 1 from source_number_unnamed n
                    where not exists(select 1 from import_members m where m.source_id=n.source_id and m.member_path=n.member_path)
                    limit 1""").fetchone():
                _invalid("无列名原格的已读成员引用无效")
            if "source_number_members" in paths and check.execute("""select 1 from source_number_members n
                    where not exists(select 1 from import_members m where m.source_id=n.source_id and m.member_path=n.member_path)
                    limit 1""").fetchone():
                _invalid("同侧完整成员引用无效")
            if "same_side_decisions" in paths:
                checks = [
                    """select 1 from same_side_decisions d where d.verdict not in ('same','separate','open') or d.actor<>'user'
                        or d.scope not in ('pair','group') or d.scope='group' and d.verdict='same'
                        or length(d.policy) not between 1 and 128 or not regexp_full_match(d.decision_id,'[0-9a-f]{32}')
                        or (d.supersedes is not null and not exists(select 1 from same_side_decisions e
                            where e.decision_id=d.supersedes and e.seq<d.seq)) limit 1""",
                    "select 1 from same_side_decisions group by seq having count(*) > 1 limit 1",
                    "select 1 from same_side_decisions where supersedes is not null group by supersedes having count(*) > 1 limit 1",
                    """select 1 from same_side_decision_members m where m.side not in ('left','right','group') or m.source_row < 2
                        or m.source_size < 0 or not regexp_full_match(m.source_sha256,'[0-9a-f]{64}')
                        or not regexp_full_match(m.member_sha256,'[0-9a-f]{64}')
                        or m.decision_id not in (select decision_id from same_side_decisions)
                        or (m.flow_id <> 0 and m.flow_id not in (select id from flows)) limit 1""",
                    # A pair decision names two sides, left and right; a group
                    # decision names two rows or more, all of side "group".
                    """select 1 from same_side_decisions d where case when d.scope='pair'
                        then (select count(distinct m.side) filter (where m.side in ('left','right'))
                                <> 2 or count(*) filter (where m.side='group') > 0
                              from same_side_decision_members m where m.decision_id=d.decision_id)
                        else (select count(*) < 2 or count(*) filter (where m.side<>'group') > 0
                              from same_side_decision_members m where m.decision_id=d.decision_id) end limit 1""",
                    """select 1 from same_side_decision_members l join same_side_decision_members r
                        on r.decision_id=l.decision_id and l.side='left' and r.side='right'
                        and (l.source_sha256,l.source_size,l.member_path,l.member_sha256,l.source_row)
                          =(r.source_sha256,r.source_size,r.member_path,r.member_sha256,r.source_row) limit 1""",
                ]
                if "import_sources" not in paths or "import_members" not in paths or any(
                        check.execute(query).fetchone() for query in checks) or check.execute("""
                        select 1 from same_side_decision_members m where not exists(select 1 from import_sources s
                          join import_members im on im.source_id=s.source_id
                          where s.sha256=m.source_sha256 and s.size_bytes=m.source_size
                            and im.member_path=m.member_path and im.sha256=m.member_sha256) limit 1""").fetchone():
                    _invalid("同侧认定表引用无效")
            if "import_sources" in paths:
                for record in check.execute("select source_id, filename, sha256, size_bytes, mode, mapping_json, sheet, parser_version, row_kind, imported_at from import_sources").fetchall():
                    source_id, filename, sha256, size_bytes, mode, mapping_json, sheet, parser_version, row_kind, imported_at = record
                    mapping = json.loads(mapping_json) if isinstance(mapping_json, str) else None
                    suffix = Path(filename).suffix.lower() if isinstance(filename, str) else ""
                    from . import pdf_import, pdf_text_import, pdf_text_observations, table_import, table_archive
                    if suffix == ".dat" and parser_version in table_import.SUPPORTED_PROFILES:
                        suffix = ".txt"  # Read as text.
                    if suffix in {".xls", ".xlsx", ".xlsm", ".et", ".html", ".htm", ".docx", ".pdf"} and parser_version in table_import.SUPPORTED_PROFILES:
                        # Read by its leading bytes; the parser version records BIFF or XLSX.
                        suffix = ".xls" if parser_version in table_import.XLS_READER_PROFILES else ".xlsx"
                    pdf_profiles = {pdf_import.PROFILE: pdf_import, pdf_text_import.PROFILE: pdf_text_import,
                                    **dict.fromkeys(pdf_text_observations.PROFILES, pdf_text_observations)}
                    pdf_source = parser_version in pdf_profiles
                    table_source = (row_kind == "table_record" or parser_version in (
                        *table_import.SUPPORTED_PROFILES, *table_archive.SUPPORTED_PROFILES))
                    archive_source = (suffix == ".zip" or row_kind == "archive_record"
                                      or isinstance(parser_version, str) and parser_version.startswith("funds-trace-bank-feedback-"))
                    if pdf_source:
                        pdf_profile = pdf_profiles[parser_version]
                        source_format_valid = pdf_profile.valid_source(filename, size_bytes, mode, mapping, sheet, row_kind)
                    elif table_source:
                        # Uploads already default an empty suffix to CSV while
                        # preserving the original name. Admit only the exact
                        # single-text-member contract; full journal and fact
                        # validation below still applies.
                        suffixless_text = (row_kind == "table_record" and suffix == "" and sheet == ""
                                           and parser_version in table_import.SUPPORTED_PROFILES
                                           and parser_version not in table_import.STANDALONE_XLS_PROFILES
                                           and set(JOURNAL_PKG_COLS).issubset(paths))
                        if suffixless_text:
                            text_members = check.execute("""select member_path,role,sha256,size_bytes,encoding
                                from import_members where source_id=?""", [source_id]).fetchall()
                            suffixless_text = (len(text_members) == 1
                                               and text_members[0][0] == "table.csv"
                                               and text_members[0][1] in ("table", "auxiliary")
                                               and text_members[0][2] == sha256
                                               and text_members[0][3] == size_bytes
                                               and text_members[0][4] in ("utf-8-sig", "gb18030", "utf-16"))
                        source_format_valid = (row_kind == "table_record"
                                               and (parser_version not in {table_tiered_headers.PROFILE, *table_import.TRIAL_XLSX_PROFILES}
                                                    or suffix == ".xlsx")
                                               and (parser_version != table_import.CODED_BANK_CSV_TRIAL_PROFILE or suffix == ".csv")
                                               and ((suffix in rar_archive.ARCHIVE_SUFFIXES and parser_version in table_archive.SUPPORTED_PROFILES and sheet == ""
                                                     and (suffix == ".zip" or parser_version in table_import.NATIVE_OBSERVATION_PROFILES))
                                                    or (suffix in (".csv", ".tsv", ".txt", ".xlsx", ".xls")
                                                        and parser_version in table_import.SUPPORTED_PROFILES
                                                        and (parser_version not in table_import.STANDALONE_XLS_PROFILES or suffix == ".xls")
                                                        and (suffix in (".xlsx", ".xls")) == bool(sheet))
                                                    or suffixless_text))
                        if parser_version == table_import.SHORT_TAB_PREFIX_PROFILE:
                            source_format_valid = (source_format_valid and mode == "B" and sheet == ""
                                                   and (suffix in (".csv", ".tsv", ".txt") or suffixless_text)
                                                   and isinstance(mapping, dict)
                                                   and {"amount", "currency", "direction", "self_account", "counter_account"}
                                                   <= mapping.keys())
                        if parser_version == table_import.CSV_TAIL_SOURCE_PROFILE:
                            source_format_valid = (source_format_valid and mode == "B" and not mapping and not sheet
                                                   and (suffix == ".csv" or suffixless_text))
                        if parser_version in table_import.CSV_SHORT_HEADER_BANK_PROFILES | table_import.PHYSICAL_CSV_SOURCE_PROFILES:
                            source_format_valid = (source_format_valid and mode == "B" and not mapping and not sheet
                                                   and (suffix in (".csv", ".tsv", ".txt") or suffixless_text))
                        if parser_version in table_import.DEPOSIT_CSV_TRIAL_PROFILES:
                            direction = mapping.get("direction") if isinstance(mapping, dict) else None
                            source_format_valid = (source_format_valid and mode == "B" and not sheet
                                                   and (suffix == ".csv" or suffixless_text)
                                                   and isinstance(direction, str)
                                                   and table_import._norm(direction) in table_import.DEPOSIT_DIRECTION_HEADINGS)
                    elif archive_source:
                        source_format_valid = (suffix == ".zip" and row_kind == "archive_record"
                                               and parser_version in feedback_import.SUPPORTED_PROFILES
                                               and mode == "B" and mapping == feedback_import.MAPPING
                                               and sheet == "")
                    else:
                        source_format_valid = (suffix in (".csv", ".tsv", ".txt", ".xlsx", ".xls")
                                               and (suffix in (".xlsx", ".xls")) == bool(sheet)
                                               and row_kind in ("csv_record", "worksheet_row", "unknown")
                                               and not (row_kind == "worksheet_row" and suffix not in (".xlsx", ".xls"))
                                               and not (row_kind == "csv_record" and suffix in (".xlsx", ".xls")))
                    if (not isinstance(source_id, str) or not re.fullmatch(r"[0-9a-f]{12,32}", source_id)
                            or not isinstance(filename, str) or not filename.strip()
                            or not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256)
                            or size_bytes is None or size_bytes < 0 or mode not in ("A", "B")
                            or not isinstance(mapping, dict)
                            or any(k not in (table_import.mapping_fields(parser_version) if table_source else
                                           (*importer.MODE_FIELDS.get(mode, []), "_time2", "self_account", "self_name"))
                                   or not isinstance(v, str) or not v.strip() for k, v in mapping.items())
                            or (not table_source and not pdf_source and not importer._validate(mapping, mode))
                            or not isinstance(sheet, str) or not isinstance(parser_version, str) or not parser_version
                            or not source_format_valid
                            or imported_at is None):
                        _invalid("来源元数据无效")
                if check.execute("select 1 from flow_sources s left join import_sources p on s.source_id=p.source_id left join flows f on s.flow_id=f.id where p.source_id is null or f.id is null or s.source_row<=0 or s.source_row is null or s.disposition is null or s.disposition not in ('imported','duplicate') limit 1").fetchone():
                    _invalid("来源行或流水引用无效")
            cancellation_profiles = sorted(feedback_import.CANCELLATION_PROFILES)
            cancellation_supported = ",".join("?" for _ in cancellation_profiles)
            has_cancellations = bool(check.execute(
                f"select 1 from import_sources where parser_version in ({cancellation_supported}) limit 1",
                cancellation_profiles).fetchone()) if "import_sources" in paths else False
            has_tables = bool(check.execute("select 1 from import_sources where row_kind='table_record' limit 1").fetchone()) if "import_sources" in paths else False
            resolution_supported = ",".join("?" for _ in evidence_resolution.PROFILES)
            has_resolution = bool(check.execute(f"select 1 from import_sources where parser_version in ({resolution_supported}) limit 1", sorted(evidence_resolution.PROFILES)).fetchone()) if "import_sources" in paths else False
            if has_resolution:
                if "evidence_sources" not in paths:
                    _invalid("身份证据来源缺少导入操作关联")
                if check.execute("""select 1 from evidence_sources e left join import_sources s on s.source_id=e.source_id
                      left join batches b on b.id=e.batch_id
                      where s.source_id is null or e.active is null or (e.active and b.id is null) limit 1""").fetchone():
                    _invalid("身份证据导入操作引用无效")
                profiles = sorted(evidence_resolution.PROFILES)
                if check.execute(f"select 1 from import_sources s left join evidence_sources e on e.source_id=s.source_id where s.parser_version in ({resolution_supported}) and e.source_id is null limit 1", profiles).fetchone():
                    _invalid("身份证据来源未关联导入操作")
            elif "evidence_sources" in paths:
                _invalid("历史格式不能声明身份证据操作")
            has_operations = "import_source_operations" in paths
            if meta["format"] == 7 and "import_sources" in paths and not has_operations:
                _invalid("有来源的格式7须保留导入操作关联")
            if meta["format"] != 7 and has_operations != (meta["format"] == 6):
                _invalid("导入操作关联须使用格式6保留支持生命周期")
            if has_operations:
                if "import_sources" not in paths or "batches" not in paths:
                    _invalid("导入操作缺少来源或批次")
                if check.execute("""select 1 from import_source_operations o
                      left join import_sources s on s.source_id=o.source_id
                      left join batches b on b.id=o.batch_id
                      where s.source_id is null or o.active is null
                        or (o.active and b.id is null) or (not o.active and b.id is not null) limit 1""").fetchone():
                    _invalid("导入操作引用无效")
                if check.execute("""select 1 from flow_sources f join import_source_operations o using(source_id)
                      where not o.active limit 1""").fetchone():
                    _invalid("已撤回的导入操作仍含活动来源链接")
                if CONTENT_DIGEST in exported and check.execute("""select 1 from flows f
                      join import_source_operations o on o.batch_id=f.batch_id join import_sources s on s.source_id=o.source_id
                      where s.row_kind='table_record' and f.id not in (select flow_id from flow_sources) limit 1""").fetchone():
                    _invalid("导入批次里有流水没有来源记录")
                if has_resolution and check.execute("""select 1 from evidence_sources e
                      left join import_source_operations o using(source_id)
                      where o.source_id is null or o.active is distinct from e.active
                        or o.batch_id is distinct from e.batch_id limit 1""").fetchone():
                    _invalid("身份证据与导入操作关联不一致")
            if meta["format"] not in (6, 7) and has_resolution != (meta["format"] == 5):
                _invalid("身份证据规则须使用格式5保留完整语义")
            if meta["format"] not in (6, 7) and has_tables != (meta["format"] == 4 or meta["format"] == 5 and has_tables):
                _invalid("自动表格记录须使用格式4保留完整语义")
            if meta["format"] not in (6, 7) and not has_tables and not has_resolution and has_cancellations != (meta["format"] == 3):
                _invalid("配对冲正规则须使用格式3保留完整语义")
            if "import_sources" in paths:
                for table in JOURNAL_PKG_COLS:
                    if table in paths and check.execute(f"select 1 from {table} j left join import_sources s on s.source_id=j.source_id where s.source_id is null or s.row_kind not in ('archive_record','table_record','pdf_record','pdf_text_record','pdf_observation_record') limit 1").fetchone():
                        _invalid("记录日志引用了不存在或不支持的来源")
                unlike = set() if unlike is None else unlike
                _feedback_journals(check, paths, unlike)
                from . import reversal_support
                entries = reversal_support.package_entries(exported, paths, CONTENT_DIGEST)
                _table_journals(check, paths, unlike, CONTENT_DIGEST in exported, exported.get(OWN_SIDES_KEPT),
                                readbacks=entries)
                if entries:
                    _invalid("冲正原件回读依据找不到对应的记录")
                if readbacks is not None:
                    readbacks.extend(exported.get(reversal_support.META, []))
                _pdf_journals(check, paths)
                _pdf_text_journals(check, paths)
            from .services import materials
            source_ids={r[0] for r in check.execute('select source_id from import_sources').fetchall()} if meta.get('materials') is not None and 'import_sources' in paths else set()
            material_groups=materials.validate_package(meta.get('materials'),source_ids)
            if "batches" in paths and check.execute("select 1 from flows f left join batches b on f.batch_id=b.id where f.batch_id is not null and b.id is null limit 1").fetchone():
                _invalid("流水引用了不存在的批次")
            if "tracked_flows" in paths:
                if check.execute("select 1 from tracked_flows t left join flows f on t.flow_id=f.id where f.id is null limit 1").fetchone():
                    _invalid("追踪引用了不存在的流水")
                if "canvases" in paths:
                    bad_canvas = check.execute("select 1 from tracked_flows t left join canvases c on t.canvas_id=c.id where t.canvas_id<>0 and c.id is null limit 1").fetchone()
                else:
                    bad_canvas = check.execute("select 1 from tracked_flows where canvas_id<>0 limit 1").fetchone()
                if bad_canvas:
                    _invalid("追踪引用了不存在的画布")
            if "canvases" in paths:
                flow_ids = {row[0] for row in check.execute("select id from flows").fetchall()}
                for canvas_id, snapshot in check.execute("select id,snapshot from canvases").fetchall():
                    checked = _canvas_snapshot(snapshot, flow_ids)
                    check.execute("update canvases set snapshot=? where id=?", [checked, canvas_id])
            referenced = set()
            if "account_photos" in paths:
                for (name,) in check.execute("select fname from account_photos").fetchall():
                    if not photo_name(name):
                        _invalid("照片文件名无效")
                    referenced.add(name)
            if referenced != set(photos):
                _invalid("照片文件与账号照片记录不一致")
            if "canvases" in paths:
                path = directory / "validated-canvases.parquet"
                check.table("canvases").write_parquet(str(path))
                paths["canvases"] = path
    except duckdb.OutOfMemoryException:
        _invalid("校验内存不足，未写入案件")
    except (duckdb.Error, ValueError, TypeError, OverflowError) as exc:
        if disk_space.explain(exc):
            raise  # The package is not at fault.
        _invalid(f"Parquet 数据损坏、字段无效或超出处理预算（{type(exc).__name__}）")
    # Last, so that what is wrong with the content is named where a rule above can name it.
    if CONTENT_DIGEST in exported and exported[CONTENT_DIGEST] != _content_digest(exported, digests):
        _invalid("内容与导出时不一致，文件可能损坏、缺少内容或被改过")
    return meta["name"].strip(), paths, photos, material_groups, listed_cards


def import_package(content, progress=None):
    """Validate, then restore a package as one new case. ``progress(name)`` is told
    when validation, the write and the ledger rebuild begin, and
    ``progress("done", result)`` as soon as the case is committed (case_package_jobs).
    Which numbers are one ledger is read from the restored case after that, in
    transactions of its own (account_identity): until then the case counts each
    record as written."""
    result = _import_package(content, progress or (lambda name, result=None: None))
    from . import account_identity
    account_identity.read_now(result["case_id"])
    return result


def _import_package(content, progress):
    with tempfile.TemporaryDirectory(prefix="fundcase-import-") as tmp:
        progress("validating")
        unlike = set()
        readbacks, judged, bare = [], [], []
        name, paths, photos, material_groups, listed_cards = _validate_package(content, Path(tmp), unlike, readbacks=readbacks, judged=judged, bare=bare)
        progress("writing")
        photo_root = db.DATA_DIR / "photos"
        photo_root.mkdir(parents=True, exist_ok=True)
        # Stage on the destination filesystem; directory publication is one rename.
        with tempfile.TemporaryDirectory(prefix=".fundcase-", dir=photo_root) as stage:
            staged = Path(stage) / "photos"
            staged.mkdir()
            for filename, source in photos.items():
                shutil.copyfile(source, staged / filename)
            destination = None
            moved = False
            try:
                # Restoring a case rebuilds its whole ledger in this transaction,
                # as an import's final rebuild does: the same bounded headroom,
                # one worker, and the import join order for rows without statistics.
                from .services import upgrade_reread
                incoming = max(db.q_raw("select num_rows n from parquet_file_metadata(?)", [str(paths[table])])[0]["n"]
                               for table in ("flows", "flow_sources", "import_records") if table in paths)
                relieve = upgrade_reread.models_give_way(None, incoming=incoming) or True
                with db.memory_headroom("case_package_import", relieve=relieve), db.import_transaction(single_thread=True) as con:
                    existing = {r["name"] for r in db.q("select name from cases")}
                    final_name, suffix = name, 1
                    while final_name in existing:
                        final_name = f"{name}(导入{suffix})"
                        suffix += 1
                    new_cid = con.execute("insert into cases(name) values (?) returning id", [final_name]).fetchone()[0]
                    if listed_cards:
                        con.execute("insert into restored_own_cards select ?,unnest(?::varchar[]),unnest(?::varchar[])",
                                    [new_cid, *map(list, zip(*listed_cards))])
                    prefix = "pkg_" + uuid.uuid4().hex
                    mappings = {}
                    for table, sequence in (("batches", "batch_seq"), ("canvases", "canvas_seq"), ("flows", "flow_seq")):
                        mapping = f"{prefix}_{table}"
                        mappings[table] = mapping
                        if table in paths:
                            con.execute(f"create temp table {mapping} as select id old_id, nextval('{sequence}') new_id from read_parquet(?)", [str(paths[table])])
                        else:
                            con.execute(f"create temp table {mapping}(old_id bigint, new_id bigint)")
                    for table in ("batches", "canvases"):
                        if table in paths:
                            if table == "canvases":
                                flow_mapping = dict(con.execute(f"select old_id,new_id from {mappings['flows']}").fetchall())
                                rows = con.execute(f"select m.new_id,p.name,p.snapshot,p.updated_at from read_parquet(?) p join {mappings[table]} m on p.id=m.old_id", [str(paths[table])]).fetchall()
                                for canvas_id, canvas_name, snapshot, updated_at in rows:
                                    remapped = _canvas_snapshot(snapshot, flow_mapping, flow_mapping)
                                    con.execute("insert into canvases(id,case_id,name,snapshot,updated_at) values (?,?,?,?,?)", [canvas_id, new_cid, canvas_name, remapped, updated_at])
                                continue
                            cols = [c.strip() for c in CASE_PKG_COLS[table].split(",") if c.strip() != "id"]
                            con.execute(f"insert into {table}(id,case_id,{','.join(cols)}) select m.new_id,?,{','.join('p.'+c for c in cols)} from read_parquet(?) p join {mappings[table]} m on p.id=m.old_id", [new_cid, str(paths[table])])
                    available = {item[0] for item in con.execute("describe select * from read_parquet(?)", [str(paths["flows"])]).fetchall()}
                    cols = [c.strip() for c in ZONED_FLOW_COLS.split(",") if c.strip() in available and c.strip() not in ("id", "batch_id")]
                    con.execute(f"insert into flows(id,case_id,batch_id,{','.join(cols)}) select m.new_id,?,b.new_id,{','.join('p.'+c for c in cols)} from read_parquet(?) p join {mappings['flows']} m on p.id=m.old_id left join {mappings['batches']} b on p.batch_id=b.old_id", [new_cid, str(paths["flows"])])
                    if "tracked_flows" in paths:
                        con.execute(f"insert into tracked_flows(case_id,flow_id,canvas_id,tracked_at) select ?,f.new_id,case when p.canvas_id=0 then 0 else c.new_id end,p.tracked_at from read_parquet(?) p join {mappings['flows']} f on p.flow_id=f.old_id left join {mappings['canvases']} c on p.canvas_id=c.old_id", [new_cid, str(paths["tracked_flows"])])
                    for table in ("main_accounts", "account_ids", "account_photos", "focus_nodes"):
                        if table in paths:
                            cols = CASE_PKG_COLS[table]
                            con.execute(f"insert into {table}(case_id,{cols}) select ?,{cols} from read_parquet(?)", [new_cid, str(paths[table])])
                    if "import_sources" in paths:
                        mapping = f"{prefix}_sources"
                        mappings["import_sources"] = mapping
                        con.execute(f"create temp table {mapping} as select source_id old_id, replace(cast(uuid() as varchar),'-','') new_id from read_parquet(?)", [str(paths["import_sources"])])
                        cols = [c.strip() for c in PROVENANCE_PKG_COLS["import_sources"].split(",") if c.strip() != "source_id"]
                        if SOURCE_READINGS_COL in {r[0] for r in con.execute(
                                "describe select * from read_parquet(?)", [str(paths["import_sources"])]).fetchall()}:
                            cols.append(SOURCE_READINGS_COL)
                        con.execute(f"insert into import_sources(source_id,case_id,{','.join(cols)},origin) select m.new_id,?,{','.join('p.'+c for c in cols)},'package' from read_parquet(?) p join {mapping} m on p.source_id=m.old_id", [new_cid, str(paths["import_sources"])])
                        con.execute(f"insert into flow_sources(case_id,source_id,source_row,flow_id,disposition) select ?,s.new_id,p.source_row,f.new_id,p.disposition from read_parquet(?) p join {mapping} s on p.source_id=s.old_id join {mappings['flows']} f on p.flow_id=f.old_id", [new_cid, str(paths["flow_sources"])])
                        for table, fields in JOURNAL_PKG_COLS.items():
                            if table in paths:
                                cols = [field.strip() for field in fields.split(",") if field.strip() != "source_id"]
                                con.execute(f"insert into {table}(case_id,source_id,{','.join(cols)}) select ?,s.new_id,{','.join('p.'+field for field in cols)} from read_parquet(?) p join {mapping} s on p.source_id=s.old_id", [new_cid, str(paths[table])])
                        if "import_identity_cells" in paths:
                            cols = [field.strip() for field in CELL_PKG_COLS["import_identity_cells"].split(",")][1:]
                            con.execute(f"""insert into import_identity_cells(case_id,source_id,{','.join(cols)})
                                select ?,s.new_id,{','.join('p.'+field for field in cols)} from read_parquet(?) p join {mapping} s on p.source_id=s.old_id""",
                                        [new_cid, str(paths["import_identity_cells"])])
                        if readbacks:
                            source_mapping = dict(con.execute(f'select old_id,new_id from {mapping}').fetchall())
                            con.executemany("insert into reversal_readbacks values (?,?,?,?,?,?)",
                                            [(new_cid, source_mapping[source], *entry) for source, *entry in readbacks])
                        if judged:
                            source_mapping = dict(con.execute(f'select old_id,new_id from {mapping}').fetchall())
                            upgrade_reread.list_unjudged(new_cid, [source_mapping[source] for source in judged])
                        if bare:
                            con.execute(f"insert into restored_without_cells select ?,new_id from {mapping} where old_id in (select unnest(?::varchar[]))",
                                        [new_cid, bare])
                        if material_groups:
                            from .services import materials
                            source_mapping=dict(con.execute(f'select old_id,new_id from {mapping}').fetchall())
                            materials.restore(new_cid,material_groups,source_mapping)
                    if "evidence_sources" in paths:
                        con.execute(f"""insert into evidence_sources(case_id,source_id,batch_id,active)
                            select ?,s.new_id,b.new_id,p.active from read_parquet(?) p
                            join {mappings['import_sources']} s on s.old_id=p.source_id
                            left join {mappings['batches']} b on b.old_id=p.batch_id""", [new_cid,str(paths["evidence_sources"])])
                    # Format 5 already carries explicit operation evidence;
                    # older ordinary sources have no portable batch mapping.
                    operation_table = ("import_source_operations" if "import_source_operations" in paths
                                       else "evidence_sources" if "evidence_sources" in paths else None)
                    if operation_table:
                        con.execute(f"""insert into import_source_operations(case_id,source_id,batch_id,active)
                            select ?,s.new_id,b.new_id,p.active from read_parquet(?) p
                            join {mappings['import_sources']} s on s.old_id=p.source_id
                            left join {mappings['batches']} b on b.old_id=p.batch_id""", [new_cid,str(paths[operation_table])])
                    if "mirror_decisions" in paths:
                        # Decisions bind remapped records and sources; the
                        # rebuild below judges which still hold.
                        con.execute("""insert into mirror_decisions(case_id,decision_id,seq,verdict,actor,score_same,basis_json,
                                policy,created_at_utc,supersedes)
                            select ?,decision_id,seq,verdict,actor,score_same,basis_json,policy,created_at_utc,supersedes
                            from read_parquet(?)""", [new_cid, str(paths["mirror_decisions"])])
                        sources = mappings.get("import_sources")
                        con.execute(f"""insert into mirror_decision_members(case_id,decision_id,flow_id,side,source_id,source_row,
                                sha256,parser_version)
                            select ?,p.decision_id,f.new_id,p.side,{"coalesce(s.new_id,'')" if sources else "''"},p.source_row,
                                p.sha256,p.parser_version
                            from read_parquet(?) p join {mappings['flows']} f on p.flow_id=f.old_id
                            {f"left join {sources} s on s.old_id=p.source_id" if sources else ""}""",
                            [new_cid, str(paths["mirror_decision_members"])])
                    if "source_number_cells" in paths:
                        from .services import import_posting_overlap
                        rows = con.execute(f"""select s.new_id,p.member_path,p.source_row,p.header_row,p.header_width,
                                p.column_index,p.heading,p.literal
                            from read_parquet(?) p join {mappings['import_sources']} s on s.old_id=p.source_id""",
                            [str(paths["source_number_cells"])]).fetchall()
                        if rows:
                            con.execute("""insert into source_number_cells(case_id,source_id,member_path,source_row,header_row,
                                    header_width,column_index,heading,literal,kind)
                                select ?,unnest(?::varchar[]),unnest(?::varchar[]),unnest(?::bigint[]),unnest(?::bigint[]),
                                    unnest(?::bigint[]),unnest(?::integer[]),unnest(?::varchar[]),unnest(?::varchar[]),
                                    unnest(?::varchar[])""",
                                [new_cid, *map(list, zip(*rows)),
                                 ["issued" if import_posting_overlap._issued(row[6]) else "ordinal" for row in rows]])
                    if "source_number_members" in paths:
                        con.execute(f"""insert into source_number_members(case_id,source_id,member_path)
                            select ?,s.new_id,p.member_path from read_parquet(?) p
                            join {mappings['import_sources']} s on s.old_id=p.source_id""",
                            [new_cid, str(paths["source_number_members"])])
                    elif "import_records" in paths and "import_sources" in mappings:
                        # No number cell travelled: every member of a source whose
                        # readings say its commit read it whole was complete (the
                        # exporter carries members whenever one was not), so the
                        # restored case reads them as the case did (B1).
                        from .services import import_posting_overlap
                        readers = sorted(row[0] for row in con.execute(
                            "select source_id,readings_json from import_sources where case_id=? and readings_json is not null",
                            [new_cid]).fetchall()
                            if import_posting_overlap.posting_identity_version(row[1]) >= import_posting_overlap.UNNAMED_READ_IDENTITY)
                        if readers:
                            con.execute("""insert or ignore into source_number_members(case_id,source_id,member_path)
                                select distinct ?,r.source_id,r.member_path from import_records r
                                where r.case_id=? and r.source_id in (select unnest(?::varchar[]))
                                  and r.disposition in ('imported','duplicate')""", [new_cid, new_cid, readers])
                    if "source_number_unnamed" in paths:
                        # The unnamed_numbers layer: read marks and the cells.
                        con.execute(f"""insert into source_number_unnamed(case_id,source_id,member_path)
                            select ?,s.new_id,p.member_path from read_parquet(?) p
                            join {mappings['import_sources']} s on s.old_id=p.source_id""",
                            [new_cid, str(paths["source_number_unnamed"])])
                        con.execute(f"""insert into source_number_cells(case_id,source_id,member_path,source_row,header_row,
                                header_width,column_index,heading,literal,kind)
                            select ?,s.new_id,p.member_path,p.source_row,p.header_row,p.header_width,p.column_index,
                                p.heading,p.literal,'unnamed'
                            from read_parquet(?) p join {mappings['import_sources']} s on s.old_id=p.source_id""",
                            [new_cid, str(paths["source_number_unnamed_cells"])])
                    if "same_side_decisions" in paths:
                        # Decisions name original rows; the rebuild below finds
                        # the restored flows holding them.
                        con.execute("""insert into same_side_decisions(case_id,decision_id,seq,verdict,actor,policy,
                                created_at_utc,supersedes,scope)
                            select ?,decision_id,seq,verdict,actor,policy,created_at_utc,supersedes,scope from read_parquet(?)""",
                            [new_cid, str(paths["same_side_decisions"])])
                        con.execute(f"""insert into same_side_decision_members(case_id,decision_id,side,source_sha256,source_size,
                                member_path,member_sha256,source_row,flow_id)
                            select ?,p.decision_id,p.side,p.source_sha256,p.source_size,p.member_path,p.member_sha256,p.source_row,
                                coalesce(f.new_id,0)
                            from read_parquet(?) p left join {mappings['flows']} f on p.flow_id=f.old_id""",
                            [new_cid, str(paths["same_side_decision_members"])])
                    progress("rebuilding")
                    from . import source_ledger
                    source_ledger.refresh_index(con, new_cid)
                    if "import_sources" in paths:
                        evidence_resolution.rebuild(new_cid)
                        evidence_resolution.follow_node_aliases(new_cid)
                    event_resolution.rebuild(new_cid)
                    from . import analysis_snapshot
                    analysis_snapshot.invalidate(new_cid)
                    # Tracing state (the trace_state layer): receipts and dots are admitted
                    # only for records the restored case holds with the same
                    # original rows; a dot that does not match is decided again.
                    # A restore never puts a record on a canvas.
                    from .services import trace_review, tracing
                    if "canvas_drafts" in paths:
                        con.execute(f"""insert into canvas_drafts(case_id,canvas_id,draft,revision,updated_at)
                            select ?,case when p.canvas_id=0 then 0 else c.new_id end,p.draft,replace(cast(uuid() as varchar),'-',''),p.updated_at
                            from read_parquet(?) p left join {mappings['canvases']} c on c.old_id=p.canvas_id""", [new_cid, str(paths["canvas_drafts"])])
                    if "untracked_flows" in paths:
                        tracing.restore_removals(con, new_cid, paths["untracked_flows"], mappings["flows"], mappings["canvases"])
                    if "trace_verifications" in paths:
                        trace_review.restore_verifications(con, new_cid, paths["trace_verifications"], mappings["flows"])
                    if "trace_judgments" in paths:
                        tracing.restore_judgments(con, new_cid, paths["trace_judgments"], mappings["flows"])
                    if "trace_party_refusals" in paths:
                        tracing.restore_refusals(con, new_cid, paths["trace_party_refusals"])
                    if "trace_requests" in paths:
                        tracing.restore_requests(con, new_cid, paths["trace_requests"], mappings["flows"], mappings["canvases"])
                    if "trace_pending" in paths:
                        tracing.restore_pending(con, new_cid, paths["trace_pending"], mappings["flows"], mappings["canvases"])
                    # The restored dots and steps are the package's; the restore is no re-decision. A source
                    # that waited for one, owed a drawing or another rule version waits likewise.
                    tracing.restore_status(con, new_cid, paths, mappings["batches"])
                    for mapping in mappings.values():
                        con.execute(f"drop table {mapping}")
                    destination = photo_root / f"c{new_cid}"
                    if destination.exists():
                        raise OSError("新案件照片目录已存在")
                    if photos:
                        os.replace(staged, destination)
                        moved = True
                    count = con.execute("select count(*) from flows where case_id=?", [new_cid]).fetchone()[0]
                result = {"ok": True, "case_id": new_cid, "name": final_name, "flows": count}
            except BaseException as error:
                if moved:
                    os.replace(destination, staged)
                if isinstance(error, (MemoryError, duckdb.OutOfMemoryException)):
                    raise HTTPException(507, "恢复案件时内存不足，未写入案件。请关闭占用内存的其他应用"
                                             "（包括正在进行的智能判断或对话）后重试。") from error
                raise
            if unlike:
                rows = sorted({row for _source, _member, row in unlike})[:20]
                result["party_notes"] = len(unlike)
                diagnostics.record("package_parties_noted", rows=f"{len(unlike)}:{','.join(map(str, rows))}")
            # Committed, its photos published: told before the validation files
            # (gigabytes for a large case) are removed. A failure to tell it
            # changes neither the case nor its photos.
            try:
                progress("done", result)
            except Exception as error:  # noqa: BLE001 - the restore stands
                diagnostics.record("case_package_progress_failed", error=error, code="case_package_import")
            return result


def delete_package_case(case_id):
    from .services import imports, trial_review_receipts

    if case_id == 1:
        raise HTTPException(400, "默认案件不可删除")
    # Keep a restorable copy until database commit. Failed file removal rolls back
    # every table, and failed database commit restores the original photo bytes.
    with db._lock, tempfile.TemporaryDirectory(prefix="fundcase-delete-") as tmp:
        backup = Path(tmp) / "photos"
        photo_dir = db.DATA_DIR / "photos" / f"c{case_id}"
        had_photos = False
        try:
            with db.transaction() as con:
                require_case(case_id)
                if photo_dir.exists():
                    shutil.copytree(photo_dir, backup)
                    had_photos = True
                    with photo_files:
                        shutil.rmtree(photo_dir)
                deleted = con.execute("select count(*) from flows where case_id=?", [case_id]).fetchone()[0]
                con.execute("insert into import_file_gc(import_id,suffix,sha256,delete_after) select import_id,suffix,sha256,current_timestamp at time zone 'UTC' from import_sessions where case_id=? and source_state='retained' on conflict(import_id) do nothing", [case_id])
                for table in ("assumed_currencies", "posting_days", "lent_currencies", "reversal_readbacks", "import_intake_entries", "import_intake_files", "import_intake_sessions", "trace_pending", "trace_verifications", "untracked_flows", "trace_judgments", "trace_party_refusals", "counterparty_copies", "counterparty_own_prints", "same_side_own_prints", "trace_requests", "trace_status", "trace_unfinished", "restored_own_cards", "restored_without_cells", "mirror_chances", "own_transfers", "own_transfer_marks", "source_ledger_index", "source_index_marks", "flow_source_cards", "import_identity_cells", "canvas_drafts", "analysis_state", "event_projection_cache_state", "event_observation_cache", "event_state", "resolved_events", "event_members", "mirror_pairs", "mirror_fold_groups", "covered_payments", "mirror_waiting", "mirror_state", "mirror_card_aliases", "mirror_card_ends", "mirror_card_doubts", "account_spellings", "account_spelling_matches", "account_partials", "account_partial_matches", "ledger_identities", "ledger_identity_pairs", "ledger_leg_folds", "ledger_identity_state", "mirror_groups", "mirror_group_members", "mirror_decisions", "mirror_decision_members", "source_number_cells", "source_number_members", "source_number_unnamed", "same_side_state", "same_side_groups", "same_side_group_members", "same_side_group_pairs", "same_side_folds", "case_reversals", "same_side_decisions", "same_side_decision_members", "evidence_sources", "import_source_operations", "import_materials", "import_material_groups", "resolution_state", "resolution_revisions", "resolution_projection_versions", "resolution_entities", "resolved_endpoints", "resolution_subject_aliases", "card_accounts", "import_records", "import_members", "flow_sources", "import_sources", "import_sessions"):
                    con.execute(f"delete from {table} where case_id=?", [case_id])
                for table in CASE_PKG_TABLES:
                    con.execute(f"delete from {table} where case_id=?", [case_id])
                trial_review_receipts.delete_case(case_id)
                from .services.decisions import registry as decision_registry
                decision_registry.delete_case(con, case_id)
                from .services import upgrade_reread
                snapshots = upgrade_reread.forget_case(case_id)
                con.execute("delete from cases where id=?", [case_id])
        except BaseException:
            if had_photos:
                with photo_files:
                    shutil.copytree(backup, photo_dir, dirs_exist_ok=True)
            raise
        # The case is gone; remove its original uploads now rather than leave
        # them for a global run the desktop never makes. Outside the restore
        # block above: a failed removal stays queued for the next deletion or
        # cleanup and never undoes the deletion or restores its photos.
        try:
            imports.purge_deleted_case_uploads()
        except Exception:
            pass
        upgrade_reread.remove_folders(snapshots)
        try:
            from .services import import_intake_queue
            import_intake_queue.sweep()  # the kept copies of files this case had listed
        except Exception:
            pass
    return {"ok": True, "deleted_flows": deleted}


def _query_package_rows(connection, sql):
    cursor = connection.execute(sql)
    names = [item[0] for item in cursor.description]
    while rows := cursor.fetchmany(1024):
        for row in rows:
            yield dict(zip(names, row))
