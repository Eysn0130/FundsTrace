"""Current semantic coverage of imported feedback records, without changing history."""
import hashlib
import json

from . import db, table_import, table_archive, table_cancellation_links


def _table_cancellation_conflicts(case_id):
    """Retain the old v3 same-path historical-conflict computation."""
    gaps = set()
    proofs = db.q_raw("""select r.*,m.sha256 from import_records r
        join import_sources s on s.case_id=r.case_id and s.source_id=r.source_id
        join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
        where r.case_id=? and s.row_kind='table_record' and s.parser_version='funds-trace-table-archive-v3'
          and r.disposition='cancelled' and r.reason_code='matched_cancellation'""", [case_id])
    if not proofs:
        return gaps
    by_source = {}
    for record in proofs:
        record["details"] = json.loads(record["details_json"])
        by_source.setdefault(record["source_id"], {})[record["record_no"]] = record
    fields = ",".join("f." + key for key in (*table_import.STORED_FLOW_FIELDS, "self_account", "self_name"))
    conflicting = set()
    for previous in db.q_raw(f"""select distinct c.source_id proof_source_id,c.record_no proof_record_no,{fields}
        from import_records c
        join import_sources p on p.case_id=c.case_id and p.source_id=c.source_id
        join import_members cm on cm.case_id=c.case_id and cm.source_id=c.source_id and cm.member_path=c.member_path
        join import_records r on r.case_id=c.case_id and r.member_path=c.member_path and r.source_row=c.source_row
        join import_members rm on rm.case_id=r.case_id and rm.source_id=r.source_id
          and rm.member_path=r.member_path and rm.sha256=cm.sha256
        join flow_sources fs on fs.case_id=r.case_id and fs.source_id=r.source_id and fs.source_row=r.record_no
        join flows f on f.case_id=fs.case_id and f.id=fs.flow_id
        where c.case_id=? and p.row_kind='table_record' and p.parser_version='funds-trace-table-archive-v3'
          and c.disposition='cancelled' and c.reason_code='matched_cancellation'""", [case_id]):
        source_id, number = previous["proof_source_id"], previous["proof_record_no"]
        details = by_source[source_id][number]["details"]
        hash_value = lambda value: hashlib.sha256((value or "").encode()).hexdigest() if value else ""
        if details.get("cancellation_role") == "cancellation":
            conflicting.add((source_id, int(details["paired_record_no"])))
        elif (table_import.flow_digest(previous) != details.get("flow_sha256")
                or hash_value(previous["self_account"]) != details.get("cancellation_own_account_sha256")
                or hash_value(previous["self_name"]) != details.get("cancellation_own_name_sha256")):
            conflicting.add((source_id, number))
    for source_id, records in by_source.items():
        invalid = {number for source, number in conflicting if source == source_id}
        while True:
            revoked_legs = invalid | {int(records[number]["details"]["paired_record_no"]) for number in invalid}
            dependent = {number for number, record in records.items()
                         if record["details"].get("cancellation_role") == "original"
                         and int(record["details"]["cancellation_witness_record_no"]) in revoked_legs}
            if dependent <= invalid:
                break
            invalid |= dependent
        for number in invalid:
            for leg in (number, int(records[number]["details"]["paired_record_no"])):
                record = records[leg]
                gaps.add((record["member_path"], record["sha256"], record["source_row"]))
    return gaps


def _header_resolution_pairs(case_id):
    """Discharge only the two closed, source-bound header corrections.

    An admitted v9/v10/v11/v12/v13/v14/v15/v16/v17 interpretation of the identical physical record must have
    precisely the old mapping with that one misclassified complete column
    moved to direction for the v7/v8 defect. The v11 English unit declaration
    correction requires identical mappings and an unknown-to-known factor on
    the same mapped monetary header from v7-v10. Neither proof clears other
    financial issues, role/history conflicts, or any previous source record.
    """
    # Return source pairs only: neither per-record details nor resolved row IDs
    # cross into Python or become individual SQL parameters for large files.
    candidates = db.q_raw("""select distinct s.source_id old_source_id,n.source_id new_source_id,
                s.mapping_json old_mapping,n.mapping_json new_mapping,
                s.parser_version old_profile,n.parser_version new_profile
        from import_sources s
        join import_members m on m.case_id=s.case_id and m.source_id=s.source_id
        join import_members nm on nm.case_id=m.case_id and nm.member_path=m.member_path and nm.sha256=m.sha256
        join import_sources n on n.case_id=nm.case_id and n.source_id=nm.source_id
          and n.parser_version in ('funds-trace-table-v9','funds-trace-table-v10','funds-trace-table-v11','funds-trace-table-v12','funds-trace-table-v13','funds-trace-table-v14','funds-trace-table-v15','funds-trace-table-v16','funds-trace-table-v17','funds-trace-table-v18','funds-trace-table-v19','funds-trace-table-v20','funds-trace-table-v21','funds-trace-table-v22','funds-trace-table-v23','funds-trace-table-v24','funds-trace-table-v25','funds-trace-table-v26','funds-trace-table-v27','funds-trace-table-v28','funds-trace-table-v29','funds-trace-table-v30','funds-trace-table-v31','funds-trace-table-v32','funds-trace-table-v33','funds-trace-table-v34','funds-trace-table-v35','funds-trace-table-v36','funds-trace-table-v37','funds-trace-table-v38','funds-trace-table-v39','funds-trace-table-v40','funds-trace-table-v41','funds-trace-table-v42','funds-trace-table-v43','funds-trace-table-v44','funds-trace-table-v45','funds-trace-table-v46','funds-trace-table-v47','funds-trace-table-v48','funds-trace-table-v49','funds-trace-table-v50','funds-trace-table-v51','funds-trace-table-v52','funds-trace-table-v53','funds-trace-table-v54','funds-trace-table-v57','funds-trace-table-v69','funds-trace-table-v158','funds-trace-table-v110','funds-trace-table-v95','funds-trace-table-v96','funds-trace-table-v97','funds-trace-table-v98','funds-trace-table-v87','funds-trace-table-v94','funds-trace-table-v72','funds-trace-table-v75','funds-trace-table-v78','funds-trace-table-v186','funds-trace-table-v66','funds-trace-table-v63','funds-trace-table-v60','funds-trace-table-v55','funds-trace-table-v58','funds-trace-table-v70','funds-trace-table-v73','funds-trace-table-v76','funds-trace-table-v79','funds-trace-table-v187','funds-trace-table-v67','funds-trace-table-v64','funds-trace-table-v61','funds-trace-table-v56','funds-trace-table-v59','funds-trace-table-v71','funds-trace-table-v74','funds-trace-table-v77','funds-trace-table-v80','funds-trace-table-v188','funds-trace-table-v68','funds-trace-table-v65','funds-trace-table-v62')
          and (n.parser_version not in ('funds-trace-table-v18','funds-trace-table-v22','funds-trace-table-v25','funds-trace-table-v28','funds-trace-table-v31','funds-trace-table-v34','funds-trace-table-v37','funds-trace-table-v43','funds-trace-table-v46','funds-trace-table-v49','funds-trace-table-v52','funds-trace-table-v55','funds-trace-table-v58','funds-trace-table-v70','funds-trace-table-v73','funds-trace-table-v76','funds-trace-table-v79','funds-trace-table-v187','funds-trace-table-v67','funds-trace-table-v64','funds-trace-table-v61') or ends_with(lower(n.filename),'.xls'))
          and n.row_kind='table_record' and n.mode=s.mode
        where s.case_id=? and s.row_kind='table_record'
          and s.parser_version in ('funds-trace-table-v7','funds-trace-table-v8',
                                   'funds-trace-table-v9','funds-trace-table-v10')""", [case_id])
    resolved, mappings = set(), {}
    aliases = {"expense_amt": table_import._norm("debit/credit indicator"),
               "income_amt": table_import._norm("credit/debit indicator")}
    for record in candidates:
        pair = (record["old_mapping"], record["new_mapping"], record["old_profile"], record["new_profile"])
        if pair not in mappings:
            old, new = (json.loads(value) for value in pair[:2])
            proof = None
            if isinstance(old, dict) and isinstance(new, dict):
                # v13 adds only this previously ignored bank-name column.
                # Its presence must not revoke an otherwise identical closed
                # direction/unit proof. Row admission, source identity and the
                # old diagnostic constraints are still checked below in SQL.
                comparable = new
                bank_column = new.get("counter_bank")
                if (record["new_profile"] in table_import.BANK_NAME_PROFILES
                        and "counter_bank" not in old and isinstance(bank_column, str)
                        and table_import._norm(bank_column) == "交易对方账号开户行"):
                    comparable = {key: value for key, value in new.items() if key != "counter_bank"}
                if record["old_profile"] in {"funds-trace-table-v7", "funds-trace-table-v8"}:
                    for field, alias in aliases.items():
                        column = old.get(field)
                        if (isinstance(column, str) and table_import._norm(column) == alias
                                and old.get("direction", column) == column):
                            expected = {key: value for key, value in old.items() if key != field}
                            expected["direction"] = column
                            if comparable == expected:
                                proof = "direction"
                                break
                if record["new_profile"] in table_import.UNIT_DECLARATION_PROFILES and old == comparable:
                    for field in ("amount", "income_amt", "expense_amt", "balance", "balance_before"):
                        column = old.get(field)
                        if not isinstance(column, str):
                            continue
                        old_base, old_factor, _ = table_import._header_parts(column, record["old_profile"])
                        new_base, new_factor, _ = table_import._header_parts(column, record["new_profile"])
                        if old_base == new_base and old_factor is None and new_factor in table_import._UNIT.values():
                            proof = "unit"
                            break
            mappings[pair] = proof
        if mappings[pair]:
            resolved.add((record["old_source_id"], record["new_source_id"], mappings[pair]))
    return resolved


_SHEET = r"regexp_matches(m.member_path,'(^|/)worksheets/[0-9]{4}$')"


def _unread(records, attachment):
    """2 for the one record that stands for a file that could not be read, 1 for a row of a table under unknown headings."""
    return (f"case when {records}.disposition<>'unresolved' then 0 when {attachment} then 2 "
            f"when {records}.reason_code='unknown_table' then 1 else 0 end")


def unread_by_batch(case_id):
    """{batch: (files not read, sheets not read, how many files its skipped rows count as one, system files too)} where there are any."""
    return {row["batch_id"]: (row["files"], row["sheets"], row["kept"]) for row in db.q_raw(f"""
        with unread as (
          select r.source_id,r.member_path,min({_unread('r', "m.role='attachment'")}) kind,min(r.reason_code) reason,bool_or({_SHEET}) sheet
          from import_records r join import_members m on m.case_id=r.case_id and m.source_id=r.source_id and m.member_path=r.member_path
          where r.case_id=? and (m.role='attachment' or exists (select 1 from import_records f where f.case_id=r.case_id
            and f.source_id=r.source_id and f.member_path=r.member_path and f.reason_code='unknown_table'))
          group by all having kind>0 or reason='non_business_attachment')
        select o.batch_id,count(*) filter (where u.kind>0 and not u.sheet) files,count(*) filter (where u.kind>0 and u.sheet) sheets,
          count(*) filter (where u.reason in ('{table_archive.UNREADABLE_REASON}','unsupported_attachment','non_business_attachment')) kept
        from unread u join import_source_operations o on o.case_id=? and o.source_id=u.source_id and o.active
        group by o.batch_id""", [case_id] * 2)}


def _left_out(case_id):
    """How many printed rows of the files that stand are no payment now: (the halves of a reversal pair, payments the
    original says failed), beside the rows a cancellation reference settles. One row printed again in an equal file is one.

    The pair one file showed may have been opened again by another: a row that counts is not left out. Few rows are
    asked for, and the flows of those alone: a large case cannot hold its effective view beside its journal."""
    from . import table_amount_sign
    standing = """from import_records r left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
        where r.case_id=? and coalesce(o.active,true)"""
    paired = f"r.disposition='non_transaction' and r.reason_code='{table_amount_sign.PAIRED}'"

    def count(opened):
        return db.q_raw(f"""with halves as (
            select r.source_id,r.record_no,r.member_path,r.source_row,f.flow_id
            {standing.replace("where", "left join flow_sources f on f.case_id=r.case_id and f.source_id=r.source_id and f.source_row=r.record_no where")}
              and {paired}
        ), rows as (
            select source_id,member_path,source_row,false failed from halves group by all
              having not coalesce(bool_or(flow_id in (select unnest(?::bigint[]))),false)
            union select r.source_id,r.member_path,r.source_row,false {standing}
              and r.disposition<>'unresolved' and exists (select 1 from case_reversals x where x.case_id=r.case_id and x.source_id=r.source_id and x.record_no=r.record_no and x.paired)
            union all select r.source_id,r.member_path,r.source_row,true {standing}
              and r.disposition='non_transaction' and r.reason_code='failed_transaction'
            union all select r.source_id,r.member_path,r.source_row,null {standing} and r.disposition='cancelled'
        ), places as (
            select r.member_path,r.source_row,coalesce(m.sha256,r.source_id) content,bool_or(r.failed is null) referred,
              coalesce(bool_or(r.failed),false) failed
            from rows r left join import_members m on m.case_id=? and m.source_id=r.source_id and m.member_path=r.member_path group by all
        ) select count(*) filter (where not referred and not failed) paired,count(*) filter (where not referred and failed) failed,
            (select list(distinct flow_id) filter (where flow_id is not null) from halves) held from places""",
                        [case_id, opened, case_id, case_id, case_id, case_id])[0]

    found = count([])
    if not found["held"]:
        return found
    counted = db.q_raw("select id from case_source_effective_flows(?) where id in (select unnest(?::bigint[]))", [case_id, found["held"]])
    return count([row["id"] for row in counted]) if counted else found


def import_coverage(case_id, *, known_excluded=None):
    """Count each physical source occurrence once using its strongest evaluation.

    Supported v5 evaluations supersede v4 and v3; v3 evaluations supersede v2, and v2 supersedes v1, regardless
    of the order in which different versions were imported. Table archive v3
    supersedes archive v2 and v1, then ordinary table v17 through v5 evaluations.
    Within one rule version the newest assessment wins, including explicit
    removal. Unsupported evaluations take precedence and remain uncertain even
    when marked imported or removed: an older application cannot interpret
    their disposition semantics. A supported own-identity conflict or explicit
    table identity-layout conflict or financial-validation conflict remains
    a gap even across archive evaluations:
    reimporting an earlier identity or deleting a flow is not evidence that the
    competing identity was resolved. Only a future supported resolution rule
    may discharge that gap. The bounded v9/v10/v11/v12/v13/v14/v15/v16/v17 whole-direction-header correction
    discharges only its proven v7/v8 diagnostic, and v11 discharges only proven
    v7-v10 English-unit-header diagnostics. Disclosure never rewrites
    source history. This describes imported feedback sources only, not whether
    a bank supplied every transaction or amounts are settlement net.
    """
    def read_coverage(conflicts, resolution_pairs):
        conflict_values = ("values " + ",".join("(?,?,?)" for _ in conflicts) if conflicts else
                           "select null::varchar,null::varchar,null::bigint where false")
        pair_values = ("values " + ",".join("(?,?,?)" for _ in resolution_pairs) if resolution_pairs else
                       "select null::varchar,null::varchar,null::varchar where false")
        return db.q_raw(f"""
            with recursive {table_cancellation_links.ctes(scoped=True)},
              conflicts(member_path,sha256,source_row) as (
                {conflict_values}
                union select distinct p.member_path,p.sha256,p.source_row
                from a02_positions p join a02_invalid i on i.case_id=p.case_id
                  and i.proof_source_id=p.proof_source_id and i.original_no=p.original_no
                where p.position_role in ('original','cancellation')
              ),
              resolution_pairs(old_source_id,new_source_id,proof) as ({pair_values}),
              resolved as (
                select distinct r.source_id,r.record_no
                from resolution_pairs p
                join import_records r on r.source_id=p.old_source_id and r.case_id=?
                join import_members m on m.case_id=r.case_id and m.source_id=r.source_id
                  and m.member_path=r.member_path
                join import_records nr on nr.case_id=r.case_id and nr.source_id=p.new_source_id
                  and nr.member_path=r.member_path and nr.source_row=r.source_row
                join import_members nm on nm.case_id=nr.case_id and nm.source_id=nr.source_id
                  and nm.member_path=nr.member_path and nm.sha256=m.sha256
                where r.disposition='unresolved' and r.reason_code='unknown_unit'
                  and json_extract_string(r.details_json,'$.validation_basis')=?
                  and ((p.proof='direction' and json_extract_string(r.details_json,'$.validation_issues') in (
                    'unknown_unit','unknown_unit,missing_direction'))
                    or (p.proof='unit' and json_extract_string(r.details_json,'$.validation_issues') in (
                    'unknown_unit','unknown_unit,missing_amount')))
                  and nr.disposition in ('imported','duplicate','removed')
                  -- A worksheet region proof cannot stand in for the old source-wide mapping.
                  and json_extract_string(nr.details_json,'$.tiered_header_binding') is null
                  and json_extract_string(nr.details_json,'$.tiered_direction_binding') is null
              ), sources as materialized (
              -- What a source's parser version says of its records, and which source of a row is believed first.
              select source_id,parser_version,unsupported_rule,row_number() over (
                order by unsupported_rule desc,priority desc,imported_at desc nulls last,source_id desc) standing
              from (select s.source_id,s.parser_version,s.imported_at,
                case when s.parser_version in ('funds-trace-bank-feedback-v1',
                                              'funds-trace-bank-feedback-v2',
                                              'funds-trace-bank-feedback-v3',
                                              'funds-trace-bank-feedback-v4',
                                              'funds-trace-bank-feedback-v5','funds-trace-bank-feedback-v6','funds-trace-bank-feedback-v7','funds-trace-bank-feedback-v8','funds-trace-bank-feedback-v9','funds-trace-bank-feedback-v10','funds-trace-bank-feedback-v11','funds-trace-bank-feedback-v12',
                                              'funds-trace-table-v5',
                                              'funds-trace-table-v6',
                                              'funds-trace-table-v7',
                                              'funds-trace-table-v8',
                                              'funds-trace-table-v9',
                                              'funds-trace-table-v10',
                                              'funds-trace-table-v11',
                                              'funds-trace-table-v12',
                                              'funds-trace-table-v13',
                                              'funds-trace-table-v14',
                                              'funds-trace-table-v15',
                                              'funds-trace-table-v16',
                                              'funds-trace-table-v17',
                                              'funds-trace-table-v18','funds-trace-table-v19','funds-trace-table-v20','funds-trace-table-v21','funds-trace-table-v22','funds-trace-table-v23','funds-trace-table-v24','funds-trace-table-v25','funds-trace-table-v26','funds-trace-table-v27','funds-trace-table-v28','funds-trace-table-v29','funds-trace-table-v30','funds-trace-table-v31','funds-trace-table-v32','funds-trace-table-v33','funds-trace-table-v34','funds-trace-table-v35','funds-trace-table-v36','funds-trace-table-v37','funds-trace-table-v38','funds-trace-table-v39','funds-trace-table-v40','funds-trace-table-v41','funds-trace-table-v42','funds-trace-table-v43','funds-trace-table-v44','funds-trace-table-v45','funds-trace-table-v46','funds-trace-table-v47','funds-trace-table-v48','funds-trace-table-v49','funds-trace-table-v50','funds-trace-table-v51','funds-trace-table-v52','funds-trace-table-v53','funds-trace-table-v54','funds-trace-table-v57','funds-trace-table-v69','funds-trace-table-v158','funds-trace-table-v110','funds-trace-table-v95','funds-trace-table-v96','funds-trace-table-v97','funds-trace-table-v98','funds-trace-table-v87','funds-trace-table-v94','funds-trace-table-v72','funds-trace-table-v75','funds-trace-table-v78','funds-trace-table-v186','funds-trace-table-v66','funds-trace-table-v63','funds-trace-table-v60','funds-trace-table-v55','funds-trace-table-v58','funds-trace-table-v70','funds-trace-table-v73','funds-trace-table-v76','funds-trace-table-v79','funds-trace-table-v187','funds-trace-table-v67','funds-trace-table-v64','funds-trace-table-v61','funds-trace-table-v56','funds-trace-table-v59','funds-trace-table-v71','funds-trace-table-v74','funds-trace-table-v77','funds-trace-table-v80','funds-trace-table-v188','funds-trace-table-v68','funds-trace-table-v65','funds-trace-table-v62',
                                              'funds-trace-table-archive-v1',
                                              'funds-trace-table-archive-v2',
                                              'funds-trace-table-archive-v3',
                                              'funds-trace-table-archive-v4','funds-trace-table-archive-v5','funds-trace-table-archive-v6','funds-trace-table-archive-v7','funds-trace-table-archive-v8','funds-trace-table-archive-v9','funds-trace-table-archive-v10','funds-trace-table-archive-v11','funds-trace-table-archive-v12','funds-trace-table-archive-v13','funds-trace-table-archive-v14','funds-trace-table-archive-v15','funds-trace-table-archive-v16','funds-trace-table-archive-v17','funds-trace-table-archive-v18','funds-trace-table-archive-v19','funds-trace-table-archive-v20','funds-trace-table-archive-v21','funds-trace-table-archive-v22','funds-trace-table-archive-v23','funds-trace-table-archive-v24','funds-trace-table-archive-v25','funds-trace-table-archive-v26','funds-trace-table-archive-v27','funds-trace-table-archive-v28','funds-trace-table-archive-v29','funds-trace-table-archive-v30','funds-trace-table-archive-v31','funds-trace-table-archive-v32','funds-trace-table-archive-v33','funds-trace-table-archive-v34','funds-trace-table-archive-v35','funds-trace-table-archive-v36','funds-trace-table-archive-v37','funds-trace-table-archive-v38','funds-trace-table-archive-v39','funds-trace-table-archive-v40','funds-trace-table-archive-v41','funds-trace-table-archive-v42','funds-trace-table-archive-v43','funds-trace-table-archive-v44','funds-trace-table-archive-v45','funds-trace-table-archive-v48','funds-trace-table-archive-v57','funds-trace-table-archive-v60','funds-trace-table-archive-v61','funds-trace-table-archive-v62','funds-trace-table-archive-v63','funds-trace-table-archive-v66','funds-trace-table-archive-v64','funds-trace-table-archive-v67','funds-trace-table-archive-v65','funds-trace-table-archive-v68','funds-trace-table-archive-v69','funds-trace-table-archive-v54','funds-trace-table-archive-v51','funds-trace-table-archive-v46','funds-trace-table-archive-v49','funds-trace-table-archive-v58','funds-trace-table-archive-v55','funds-trace-table-archive-v52','funds-trace-table-archive-v47','funds-trace-table-archive-v50','funds-trace-table-archive-v59','funds-trace-table-archive-v56','funds-trace-table-archive-v53')
                  and (s.parser_version not in ('funds-trace-table-v18','funds-trace-table-v22','funds-trace-table-v25','funds-trace-table-v28','funds-trace-table-v31','funds-trace-table-v34','funds-trace-table-v37','funds-trace-table-v43','funds-trace-table-v46','funds-trace-table-v49','funds-trace-table-v52','funds-trace-table-v55','funds-trace-table-v58','funds-trace-table-v70','funds-trace-table-v73','funds-trace-table-v76','funds-trace-table-v79','funds-trace-table-v187','funds-trace-table-v67','funds-trace-table-v64','funds-trace-table-v61') or ends_with(lower(s.filename),'.xls'))
                  then false else true end as unsupported_rule,
                case s.parser_version
                    when 'funds-trace-bank-feedback-v3' then 3
                    when 'funds-trace-bank-feedback-v4' then 4
                    when 'funds-trace-bank-feedback-v5' then 4.5
                    when 'funds-trace-bank-feedback-v6' then 4.75
                    when 'funds-trace-bank-feedback-v7' then 4.875
                    when 'funds-trace-bank-feedback-v8' then 4.9375
                    when 'funds-trace-bank-feedback-v9' then 4.96875
                    when 'funds-trace-bank-feedback-v10' then 4.984375
                    when 'funds-trace-bank-feedback-v11' then 4.9921875
                    when 'funds-trace-bank-feedback-v12' then 4.99609375
                    when 'funds-trace-table-v5' then 5
                    when 'funds-trace-table-v6' then 5.5
                    when 'funds-trace-table-v7' then 5.75
                    when 'funds-trace-table-v8' then 5.875
                    when 'funds-trace-table-v9' then 5.9375
                    when 'funds-trace-table-v10' then 5.96875
                    when 'funds-trace-table-v11' then 5.984375
                    when 'funds-trace-table-v12' then 5.9921875
                    when 'funds-trace-table-v13' then 5.99609375
                    when 'funds-trace-table-v14' then 5.998046875
                    when 'funds-trace-table-v15' then 5.9990234375
                    when 'funds-trace-table-v16' then 5.99951171875
                    when 'funds-trace-table-v17' then 5.999755859375
                    when 'funds-trace-table-v18' then 5.9998779296875
                    when 'funds-trace-table-v19' then 5.99993896484375
                    when 'funds-trace-table-v20' then 5.999969482421875
                    when 'funds-trace-table-v21' then 5.9999847412109375
                    when 'funds-trace-table-v22' then 5.999992370605469
                    when 'funds-trace-table-v23' then 5.999996185302734
                    when 'funds-trace-table-v24' then 5.999998092651367
                    when 'funds-trace-table-v25' then 5.999999046325684
                    when 'funds-trace-table-v26' then 5.999999523162842
                    when 'funds-trace-table-v27' then 5.999999761581421
                    when 'funds-trace-table-v28' then 5.99999988079071
                    when 'funds-trace-table-v29' then 5.999999940395355
                    when 'funds-trace-table-v30' then 5.999999970197678
                    when 'funds-trace-table-v31' then 5.999999985098839
                    when 'funds-trace-table-v32' then 5.999999992549419
                    when 'funds-trace-table-v33' then 5.999999996274710
                    when 'funds-trace-table-v34' then 5.999999998137355
                    when 'funds-trace-table-v35' then 5.999999999068678
                    when 'funds-trace-table-v36' then 5.999999999534339
                    when 'funds-trace-table-v37' then 5.999999999767169
                    when 'funds-trace-table-v38' then 5.999999999883585
                    when 'funds-trace-table-v39' then 5.999999999941792
                    when 'funds-trace-table-v40' then 5.999999999970896
                    when 'funds-trace-table-v41' then 5.999999999985448
                    when 'funds-trace-table-v42' then 5.999999999992724
                    when 'funds-trace-table-v43' then 5.999999999996362
                    when 'funds-trace-table-v44' then 5.999999999998181
                    when 'funds-trace-table-v45' then 5.9999999999990905
                    when 'funds-trace-table-v46' then 5.999999999999545
                    when 'funds-trace-table-v47' then 5.999999999999773
                    when 'funds-trace-table-v48' then 5.999999999999886
                    when 'funds-trace-table-v49' then 5.999999999999943
                    when 'funds-trace-table-v50' then 5.999999999999972
                    when 'funds-trace-table-v51' then 5.999999999999973
                    when 'funds-trace-table-v52' then 5.999999999999974
                    when 'funds-trace-table-v53' then 5.999999999999975
                    when 'funds-trace-table-v54' then 8.9999999999991
                    when 'funds-trace-table-v55' then 8.9999999999992
                    when 'funds-trace-table-v56' then 8.9999999999993
                    when 'funds-trace-table-v57' then 9.9999999999991
                    when 'funds-trace-table-v58' then 9.9999999999992
                    when 'funds-trace-table-v59' then 9.9999999999993
                    when 'funds-trace-table-v60' then 10.9999999999991
                    when 'funds-trace-table-v72' then 13.99999999999915
                    when 'funds-trace-table-v75' then 13.99999999999916
                    when 'funds-trace-table-v78' then 13.99999999999917
                    when 'funds-trace-table-v186' then 13.99999999999918
                    when 'funds-trace-table-v69' then 13.9999999999991
                    when 'funds-trace-table-v158' then 13.9999999999991
                    when 'funds-trace-table-v110' then 13.9999999999991
                    when 'funds-trace-table-v87' then 13.99999999999911
                    when 'funds-trace-table-v94' then 13.99999999999912
                    when 'funds-trace-table-v95' then 13.99999999999913
                    when 'funds-trace-table-v96' then 13.99999999999914
                    when 'funds-trace-table-v97' then 13.999999999999145
                    when 'funds-trace-table-v98' then 13.999999999999148
                    when 'funds-trace-table-v66' then 12.9999999999991
                    when 'funds-trace-table-v63' then 11.9999999999991
                    when 'funds-trace-table-v61' then 10.9999999999992
                    when 'funds-trace-table-v73' then 13.99999999999925
                    when 'funds-trace-table-v76' then 13.99999999999926
                    when 'funds-trace-table-v79' then 13.99999999999927
                    when 'funds-trace-table-v187' then 13.99999999999928
                    when 'funds-trace-table-v70' then 13.9999999999992
                    when 'funds-trace-table-v67' then 12.9999999999992
                    when 'funds-trace-table-v64' then 11.9999999999992
                    when 'funds-trace-table-v62' then 10.9999999999993
                    when 'funds-trace-table-v74' then 13.99999999999935
                    when 'funds-trace-table-v77' then 13.99999999999936
                    when 'funds-trace-table-v80' then 13.99999999999937
                    when 'funds-trace-table-v188' then 13.99999999999938
                    when 'funds-trace-table-v71' then 13.9999999999993
                    when 'funds-trace-table-v68' then 12.9999999999993
                    when 'funds-trace-table-v65' then 11.9999999999993
                    when 'funds-trace-table-archive-v1' then 6
                    when 'funds-trace-table-archive-v2' then 7
                    when 'funds-trace-table-archive-v3' then 8
                    when 'funds-trace-table-archive-v4' then 8.5
                    when 'funds-trace-table-archive-v5' then 8.75
                    when 'funds-trace-table-archive-v6' then 8.875
                    when 'funds-trace-table-archive-v7' then 8.9375
                    when 'funds-trace-table-archive-v8' then 8.96875
                    when 'funds-trace-table-archive-v9' then 8.984375
                    when 'funds-trace-table-archive-v10' then 8.9921875
                    when 'funds-trace-table-archive-v11' then 8.99609375
                    when 'funds-trace-table-archive-v12' then 8.998046875
                    when 'funds-trace-table-archive-v13' then 8.9990234375
                    when 'funds-trace-table-archive-v14' then 8.99951171875
                    when 'funds-trace-table-archive-v15' then 8.999755859375
                    when 'funds-trace-table-archive-v16' then 8.9998779296875
                    when 'funds-trace-table-archive-v17' then 8.99993896484375
                    when 'funds-trace-table-archive-v18' then 8.999969482421875
                    when 'funds-trace-table-archive-v19' then 8.999984741210938
                    when 'funds-trace-table-archive-v20' then 8.999992370605469
                    when 'funds-trace-table-archive-v21' then 8.999996185302734
                    when 'funds-trace-table-archive-v22' then 8.999998092651367
                    when 'funds-trace-table-archive-v23' then 8.999999046325684
                    when 'funds-trace-table-archive-v24' then 8.999999523162842
                    when 'funds-trace-table-archive-v25' then 8.999999761581421
                    when 'funds-trace-table-archive-v26' then 8.999999880790711
                    when 'funds-trace-table-archive-v27' then 8.999999940395355
                    when 'funds-trace-table-archive-v28' then 8.999999970197678
                    when 'funds-trace-table-archive-v29' then 8.999999985098839
                    when 'funds-trace-table-archive-v30' then 8.99999999254942
                    when 'funds-trace-table-archive-v31' then 8.99999999627471
                    when 'funds-trace-table-archive-v32' then 8.999999998137355
                    when 'funds-trace-table-archive-v33' then 8.999999999068677
                    when 'funds-trace-table-archive-v34' then 8.999999999534339
                    when 'funds-trace-table-archive-v35' then 8.99999999976717
                    when 'funds-trace-table-archive-v36' then 8.999999999883585
                    when 'funds-trace-table-archive-v37' then 8.999999999941792
                    when 'funds-trace-table-archive-v38' then 8.999999999970896
                    when 'funds-trace-table-archive-v39' then 8.999999999985448
                    when 'funds-trace-table-archive-v40' then 8.999999999992724
                    when 'funds-trace-table-archive-v41' then 8.999999999996362
                    when 'funds-trace-table-archive-v42' then 8.999999999997
                    when 'funds-trace-table-archive-v43' then 8.999999999998
                    when 'funds-trace-table-archive-v44' then 8.999999999999
                    when 'funds-trace-table-archive-v45' then 8.9999999999991
                    when 'funds-trace-table-archive-v46' then 8.9999999999992
                    when 'funds-trace-table-archive-v47' then 8.9999999999993
                    when 'funds-trace-table-archive-v48' then 9.9999999999991
                    when 'funds-trace-table-archive-v49' then 9.9999999999992
                    when 'funds-trace-table-archive-v50' then 9.9999999999993
                    when 'funds-trace-table-archive-v51' then 10.9999999999991
                    when 'funds-trace-table-archive-v60' then 14.9999999999991
                    when 'funds-trace-table-archive-v61' then 14.9999999999992
                    when 'funds-trace-table-archive-v62' then 14.9999999999993
                    when 'funds-trace-table-archive-v63' then 14.9999999999994
                    when 'funds-trace-table-archive-v66' then 14.9999999999997
                    when 'funds-trace-table-archive-v64' then 14.9999999999995
                    when 'funds-trace-table-archive-v67' then 14.9999999999998
                    when 'funds-trace-table-archive-v65' then 14.9999999999996
                    when 'funds-trace-table-archive-v68' then 14.9999999999999
                    when 'funds-trace-table-archive-v69' then 14.99999999999991
                    when 'funds-trace-table-archive-v57' then 12.9999999999991
                    when 'funds-trace-table-archive-v54' then 11.9999999999991
                    when 'funds-trace-table-archive-v52' then 10.9999999999992
                    when 'funds-trace-table-archive-v58' then 12.9999999999992
                    when 'funds-trace-table-archive-v55' then 11.9999999999992
                    when 'funds-trace-table-archive-v53' then 10.9999999999993
                    when 'funds-trace-table-archive-v59' then 12.9999999999993
                    when 'funds-trace-table-archive-v56' then 11.9999999999993
                    when 'funds-trace-bank-feedback-v2' then 2
                    when 'funds-trace-bank-feedback-v1' then 1 else 9 end as priority
              from import_sources s where s.case_id=? and s.row_kind in ('archive_record','table_record'))
            ), places as materialized (
              select m.source_id,m.member_path,m.sha256,dense_rank() over (order by m.member_path,m.sha256) place,m.role='attachment' attachment,{_SHEET} sheet
              from import_members m join sources s on s.source_id=m.source_id where m.case_id=?
            ), conflicting as (
              select distinct p.place,c.source_row from conflicts c join places p on p.member_path=c.member_path and p.sha256=c.sha256
            ), unresolved as (
              -- The details of a large case are gigabytes: only these records' are asked for.
              select r.source_id,r.record_no,json_extract_string(try_cast(r.details_json as json),'$.counterparty_basis') counterparty_basis,
                json_extract_string(try_cast(r.details_json as json),'$.validation_basis') validation_basis
              from import_records r semi join sources s on s.source_id=r.source_id
              where r.case_id=? and r.disposition='unresolved'
            ), source_classifications as (
              select p.place,r.source_row,r.record_no,r.source_id,r.disposition,s.standing,
                {_unread('r', 'p.attachment')} as unread,
                case when s.parser_version in ('funds-trace-bank-feedback-v1',
                                                  'funds-trace-bank-feedback-v2',
                                                  'funds-trace-bank-feedback-v3','funds-trace-bank-feedback-v4','funds-trace-bank-feedback-v5','funds-trace-bank-feedback-v6','funds-trace-bank-feedback-v7','funds-trace-bank-feedback-v8','funds-trace-bank-feedback-v9','funds-trace-bank-feedback-v10','funds-trace-bank-feedback-v11','funds-trace-bank-feedback-v12')
                              and r.reason_code='own_identity_conflict'
                            or s.parser_version in ({table_cancellation_links._profiles(table_archive.CANCELLATION_PROFILES)})
                              and r.reason_code='cancellation_historical_conflict'
                            or s.parser_version in ('funds-trace-table-v6','funds-trace-table-v7','funds-trace-table-v8','funds-trace-table-v9','funds-trace-table-v10','funds-trace-table-v11','funds-trace-table-v12','funds-trace-table-v13','funds-trace-table-v14','funds-trace-table-v15','funds-trace-table-v16','funds-trace-table-v17','funds-trace-table-v18','funds-trace-table-v19','funds-trace-table-v20','funds-trace-table-v21','funds-trace-table-v22','funds-trace-table-v23','funds-trace-table-v24','funds-trace-table-v25','funds-trace-table-v26','funds-trace-table-v27','funds-trace-table-v28','funds-trace-table-v29','funds-trace-table-v30','funds-trace-table-v31','funds-trace-table-v32','funds-trace-table-v33','funds-trace-table-v34','funds-trace-table-v35','funds-trace-table-v36','funds-trace-table-v37','funds-trace-table-v38','funds-trace-table-v39','funds-trace-table-v40','funds-trace-table-v41','funds-trace-table-v42','funds-trace-table-v43','funds-trace-table-v44','funds-trace-table-v45','funds-trace-table-v46','funds-trace-table-v47','funds-trace-table-v48','funds-trace-table-v49','funds-trace-table-v50','funds-trace-table-v51','funds-trace-table-v52','funds-trace-table-v53','funds-trace-table-v54','funds-trace-table-v57','funds-trace-table-v69','funds-trace-table-v158','funds-trace-table-v110','funds-trace-table-v95','funds-trace-table-v96','funds-trace-table-v97','funds-trace-table-v98','funds-trace-table-v87','funds-trace-table-v94','funds-trace-table-v72','funds-trace-table-v75','funds-trace-table-v78','funds-trace-table-v186','funds-trace-table-v66','funds-trace-table-v63','funds-trace-table-v60','funds-trace-table-v55','funds-trace-table-v58','funds-trace-table-v70','funds-trace-table-v73','funds-trace-table-v76','funds-trace-table-v79','funds-trace-table-v187','funds-trace-table-v67','funds-trace-table-v64','funds-trace-table-v61','funds-trace-table-v56','funds-trace-table-v59','funds-trace-table-v71','funds-trace-table-v74','funds-trace-table-v77','funds-trace-table-v80','funds-trace-table-v188','funds-trace-table-v68','funds-trace-table-v65','funds-trace-table-v62')
                              and r.disposition='unresolved'
                              and u.counterparty_basis in (?,?)
                            or s.parser_version in ('funds-trace-table-v5','funds-trace-table-v6','funds-trace-table-v7','funds-trace-table-v8','funds-trace-table-v9','funds-trace-table-v10','funds-trace-table-v11','funds-trace-table-v12','funds-trace-table-v13','funds-trace-table-v14','funds-trace-table-v15','funds-trace-table-v16','funds-trace-table-v17','funds-trace-table-v18','funds-trace-table-v19','funds-trace-table-v20','funds-trace-table-v21','funds-trace-table-v22','funds-trace-table-v23','funds-trace-table-v24','funds-trace-table-v25','funds-trace-table-v26','funds-trace-table-v27','funds-trace-table-v28','funds-trace-table-v29','funds-trace-table-v30','funds-trace-table-v31','funds-trace-table-v32','funds-trace-table-v33','funds-trace-table-v34','funds-trace-table-v35','funds-trace-table-v36','funds-trace-table-v37','funds-trace-table-v38','funds-trace-table-v39','funds-trace-table-v40','funds-trace-table-v41','funds-trace-table-v42','funds-trace-table-v43','funds-trace-table-v44','funds-trace-table-v45','funds-trace-table-v46','funds-trace-table-v47','funds-trace-table-v48','funds-trace-table-v49','funds-trace-table-v50','funds-trace-table-v51','funds-trace-table-v52','funds-trace-table-v53','funds-trace-table-v54','funds-trace-table-v57','funds-trace-table-v69','funds-trace-table-v158','funds-trace-table-v110','funds-trace-table-v95','funds-trace-table-v96','funds-trace-table-v97','funds-trace-table-v98','funds-trace-table-v87','funds-trace-table-v94','funds-trace-table-v72','funds-trace-table-v75','funds-trace-table-v78','funds-trace-table-v186','funds-trace-table-v66','funds-trace-table-v63','funds-trace-table-v60','funds-trace-table-v55','funds-trace-table-v58','funds-trace-table-v70','funds-trace-table-v73','funds-trace-table-v76','funds-trace-table-v79','funds-trace-table-v187','funds-trace-table-v67','funds-trace-table-v64','funds-trace-table-v61','funds-trace-table-v56','funds-trace-table-v59','funds-trace-table-v71','funds-trace-table-v74','funds-trace-table-v77','funds-trace-table-v80','funds-trace-table-v188','funds-trace-table-v68','funds-trace-table-v65','funds-trace-table-v62','funds-trace-table-archive-v1','funds-trace-table-archive-v2','funds-trace-table-archive-v3','funds-trace-table-archive-v4','funds-trace-table-archive-v5','funds-trace-table-archive-v6','funds-trace-table-archive-v7','funds-trace-table-archive-v8','funds-trace-table-archive-v9','funds-trace-table-archive-v10','funds-trace-table-archive-v11','funds-trace-table-archive-v12','funds-trace-table-archive-v13','funds-trace-table-archive-v14','funds-trace-table-archive-v15','funds-trace-table-archive-v16','funds-trace-table-archive-v17','funds-trace-table-archive-v18','funds-trace-table-archive-v19','funds-trace-table-archive-v20','funds-trace-table-archive-v21','funds-trace-table-archive-v22','funds-trace-table-archive-v23','funds-trace-table-archive-v24','funds-trace-table-archive-v25','funds-trace-table-archive-v26','funds-trace-table-archive-v27','funds-trace-table-archive-v28','funds-trace-table-archive-v29','funds-trace-table-archive-v30','funds-trace-table-archive-v31','funds-trace-table-archive-v32','funds-trace-table-archive-v33','funds-trace-table-archive-v34','funds-trace-table-archive-v35','funds-trace-table-archive-v36','funds-trace-table-archive-v37','funds-trace-table-archive-v38','funds-trace-table-archive-v39','funds-trace-table-archive-v40','funds-trace-table-archive-v41','funds-trace-table-archive-v42','funds-trace-table-archive-v43','funds-trace-table-archive-v44','funds-trace-table-archive-v45','funds-trace-table-archive-v48','funds-trace-table-archive-v57','funds-trace-table-archive-v60','funds-trace-table-archive-v61','funds-trace-table-archive-v62','funds-trace-table-archive-v63','funds-trace-table-archive-v66','funds-trace-table-archive-v64','funds-trace-table-archive-v67','funds-trace-table-archive-v65','funds-trace-table-archive-v68','funds-trace-table-archive-v69','funds-trace-table-archive-v54','funds-trace-table-archive-v51','funds-trace-table-archive-v46','funds-trace-table-archive-v49','funds-trace-table-archive-v58','funds-trace-table-archive-v55','funds-trace-table-archive-v52','funds-trace-table-archive-v47','funds-trace-table-archive-v50','funds-trace-table-archive-v59','funds-trace-table-archive-v56','funds-trace-table-archive-v53')
                              and r.disposition='unresolved'
                              and r.reason_code='conflicting_field'
                              and u.counterparty_basis=?
                         then 1 else 0 end as direct_conflict,
                case when s.parser_version in ('funds-trace-table-v7','funds-trace-table-v8','funds-trace-table-v9','funds-trace-table-v10','funds-trace-table-v11','funds-trace-table-v12','funds-trace-table-v13','funds-trace-table-v14','funds-trace-table-v15','funds-trace-table-v16','funds-trace-table-v17','funds-trace-table-v18','funds-trace-table-v19','funds-trace-table-v20','funds-trace-table-v21','funds-trace-table-v22','funds-trace-table-v23','funds-trace-table-v24','funds-trace-table-v25','funds-trace-table-v26','funds-trace-table-v27','funds-trace-table-v28','funds-trace-table-v29','funds-trace-table-v30','funds-trace-table-v31','funds-trace-table-v32','funds-trace-table-v33','funds-trace-table-v34','funds-trace-table-v35','funds-trace-table-v36','funds-trace-table-v37','funds-trace-table-v38','funds-trace-table-v39','funds-trace-table-v40','funds-trace-table-v41','funds-trace-table-v42','funds-trace-table-v43','funds-trace-table-v44','funds-trace-table-v45','funds-trace-table-v46','funds-trace-table-v47','funds-trace-table-v48','funds-trace-table-v49','funds-trace-table-v50','funds-trace-table-v51','funds-trace-table-v52','funds-trace-table-v53','funds-trace-table-v54','funds-trace-table-v57','funds-trace-table-v69','funds-trace-table-v158','funds-trace-table-v110','funds-trace-table-v95','funds-trace-table-v96','funds-trace-table-v97','funds-trace-table-v98','funds-trace-table-v87','funds-trace-table-v94','funds-trace-table-v72','funds-trace-table-v75','funds-trace-table-v78','funds-trace-table-v186','funds-trace-table-v66','funds-trace-table-v63','funds-trace-table-v60','funds-trace-table-v55','funds-trace-table-v58','funds-trace-table-v70','funds-trace-table-v73','funds-trace-table-v76','funds-trace-table-v79','funds-trace-table-v187','funds-trace-table-v67','funds-trace-table-v64','funds-trace-table-v61','funds-trace-table-v56','funds-trace-table-v59','funds-trace-table-v71','funds-trace-table-v74','funds-trace-table-v77','funds-trace-table-v80','funds-trace-table-v188','funds-trace-table-v68','funds-trace-table-v65','funds-trace-table-v62') and r.disposition='unresolved'
                              and u.validation_basis=?
                         then 1 else 0 end as header_conflict
              from import_records r
              join sources s on s.source_id=r.source_id
              join places p on p.source_id=r.source_id and p.member_path=r.member_path
              left join unresolved u on u.source_id=r.source_id and u.record_no=r.record_no
              where r.case_id=?
            ), classified as (
              select r.place,r.source_row,r.record_no,r.standing,r.unread,
                case when n.record_no is not null then 'resolved_cancellation' else r.disposition end disposition,
                case when r.direct_conflict=1 or r.header_conflict=1 and h.record_no is null
                          or c.source_row is not null then 1 else 0 end row_conflict
              from source_classifications r
              left join conflicting c on c.place=r.place and c.source_row=r.source_row
              left join resolved h on h.source_id=r.source_id and h.record_no=r.record_no
              left join a02_resolved_negative n on n.case_id=? and n.source_id=r.source_id and n.record_no=r.record_no
            ), assessed as (
              select max(row_conflict) identity_conflict,arg_min(disposition,(standing,record_no)) disposition,min(standing) standing,
                place,arg_min(unread,(standing,record_no)) unread
              from classified group by place,source_row
            ), evaluations as (
              select a.disposition,a.identity_conflict,a.place,a.unread,s.parser_version,s.unsupported_rule from assessed a join sources s using(standing)
            ), missing as (
              -- What a withdrawn import left out is no longer missing from the case.
              select p.place,bool_or(p.sheet) sheet from places p
              semi join (select place from evaluations group by place having min(unread)>0) u using(place)
              left join import_source_operations o on o.case_id=? and o.source_id=p.source_id
              group by p.place having bool_or(coalesce(o.active,true))
            )
            select count(*) filter (where parser_version in ({table_cancellation_links._profiles(table_archive.CANCELLATION_PROFILES)}) and disposition='cancelled') table_proofs,
                   count(*) filter (where unsupported_rule or identity_conflict=1
                                          or disposition in ('review','unresolved')) unresolved_records,
                   count(*) filter (where not unsupported_rule and identity_conflict=0
                                          and disposition='non_monetary') non_monetary_records,
                   count(*) filter (where not unsupported_rule and identity_conflict=0
                                          and disposition='cancelled') cancelled_records,
                   count(*) filter (where unread=2) unread_file_records,
                   (select count(*) from missing where not sheet) unread_files,(select count(*) from missing where sheet) unread_sheets,
                   ? excluded_flows
            from evaluations
        """, [case_id] + [value for key in conflicts for value in key] + [value for key in resolution_pairs for value in key]
              + [case_id, table_import.FINANCIAL_CONFLICT_BASIS, case_id, case_id, case_id, table_import.ROLE_CONFLICT_BASIS,
              table_import.HISTORY_CONFLICT_BASIS, table_import.ARCHIVE_HISTORY_CONFLICT_BASIS,
              table_import.FINANCIAL_CONFLICT_BASIS, case_id, case_id, case_id, excluded])[0]
    from . import source_ledger, table_amount_sign
    with db.read_lock():
        # Counted apart: beside the classified records, the projected flows of a large case exceed its budget.
        excluded = source_ledger.excluded_count(case_id) if known_excluded is None else known_excluded
        resolution_pairs = _header_resolution_pairs(case_id)
        row = read_coverage(set(), resolution_pairs)
        # A table that was not read beside rows that count: no record of its own says so, the receipt of the import does.
        # A restored case has no receipt: there the question that each row beside the table keeps says it.
        apart = db.q_raw("""select (select count(*) from event_members m join effective_flows f
                on f.case_id=m.case_id and f.id=m.flow_id where m.case_id=? and m.status='conflict') event_conflicts,
              exists (select 1 from import_sessions i left join import_source_operations o on o.case_id=i.case_id and o.source_id=i.import_id
                where i.case_id=? and i.stage='done' and coalesce(o.active,true)
                  and len(json_extract(i.result_json,'$.table_summary.unread_regions[*].columns'))>0)
              or exists (select 1 from import_records r left join import_source_operations o on o.case_id=r.case_id and o.source_id=r.source_id
                where r.case_id=? and coalesce(o.active,true) and contains(r.details_json,?)
                  and r.source_id not in (select import_id from import_sessions where case_id=? and import_id is not null)) beside""",
            [case_id, case_id, case_id, table_amount_sign.OTHER_TABLE_REASON, case_id])[0]
        left_out = _left_out(case_id)
        if row["table_proofs"]:
            conflicts = _table_cancellation_conflicts(case_id)
            if conflicts:
                row = read_coverage(conflicts, resolution_pairs)
    return {"scope": "source_reported_flows",
            "unresolved_records": row["unresolved_records"],
            "non_monetary_records": row["non_monetary_records"],
            "cancelled_records": row["cancelled_records"], "excluded_flows": row["excluded_flows"],
            **{key: count for key, count in (("reversed_records", left_out["paired"]), ("failed_records", left_out["failed"])) if count},
            # Files and sheets that were not read; a file kept as one unresolved record is among those too.
            **{key: row[key] for key in ("unread_files", "unread_sheets", "unread_file_records") if row[key]},
            "financial_interpretation_complete": row["unresolved_records"] == 0 and apart["event_conflicts"] == 0 and not apart["beside"]}
