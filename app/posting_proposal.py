"""Independently verify a nominated original reference before changing its use."""
import re
from . import table_import as table

OUTSIDE = "outside_posting_review"
# A reference number and an amount/status are not interchangeable.
_REFERENCE_HEADERS = {"交易流水号","银行交易流水号","业务流水号","日志号","传票号","凭证号","商户代码","终端号"}
_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{1,95}")
_PREFIX = re.compile(r"[A-Za-z0-9_]+")


def selected_choice(context, row):
    if "choices" in context:
        return context["choices"].get(str(row), "")
    return context.get("choice", "") if context.get("target") == row else ""


def corroborated(headers, row, column):
    """Return the physical evidence for the entire nominated description.

    Accepted shape: an original identifier, a named native reference field,
    and that independent field's complete value. Losing a qualifier or
    matching a second free-text memo never certifies this relation.
    """
    if not 1<=column<=min(len(row),len(headers)):
        return None
    note=str(row[column-1]).strip()
    fragment=_PREFIX.match(note)
    if not fragment or not any(c.isdecimal() for c in fragment[0]):
        return None
    rest = note[fragment.end():]
    names = [table._norm(h) for h in headers]
    fields = {i: str(row[i-1]).strip() for i,name in enumerate(names,1)
              if i <= len(row) and i != column and name in _REFERENCE_HEADERS
              and names.count(name) == 1 and _CODE.fullmatch(str(row[i-1]).strip())}
    prefix = [i for i,v in fields.items() if v == fragment[0]]
    if len(prefix) != 1:
        return None
    for index,val in fields.items():
        if index != prefix[0] and val != fragment[0] and any(
                rest == names[index-1]+sep+val for sep in ("=","：",":","-")):
            return [column,prefix[0],index]
    return None


def scoped(plan, context, sheets):
    selected=set(context["rows"])
    if (len(sheets)!=1 or sheets[0]["path"]!="table.csv" or sheets[0]["sha256"]!=context["sha"]
            or plan["mode"]!="B" or len(plan["documents"])!=1 or plan["documents"][0]["header_rows"]!=[1]
            or len(plan["records"])!=context["extent"][0]-1 or len(sheets[0]["rows"][0])!=context["extent"][1]
            or plan.get("cancellations") or plan.get("cancelled_rows")):
        raise table.TableImportError("原件不属于本次登记的单表行范围")
    # Keep the original row ordinals and the complete source journal. Only
    # the requested physical positions can produce financial observations.
    selected_numbers=set()
    chosen={}
    for rec in plan["records"]:
        number=rec["source_row"]
        if number in selected:
            selected_numbers.add(rec["record_no"])
            if number in context.get("balance_witness_targets",()) and rec["reason_code"]=="unknown_status":
                from . import posting_balance_witness
                witness = posting_balance_witness.inspect(sheets[0]["rows"], number)
                rec["details"]["reason"] = rec["details"].get("reason","") + " " + witness["reason"]
            choice = selected_choice(context, number)
            if choice:
                applied = ((choice=="DEFER" and rec["disposition"]=="unresolved")
                           or (choice.startswith("BOOK_C") and rec["disposition"]=="accepted")
                           or (choice.startswith("VETO_C") and rec["reason_code"]=="failed_transaction"))
                if applied:
                    reason = rec["details"].get("reason") or table.REASONS[rec["reason_code"]]
                    rec["details"]["reason"] = reason+" 本次原行提案已按活动原件独立核证。"
            chosen[str(number)]={"reason":rec["reason_code"],"disposition":rec["disposition"],"evidence":rec["details"].get("reason","")}
        elif rec["disposition"]=="accepted" or "source_ledger_evidence" in rec["details"]:
            # Non-monetary source observations can also create navigable
            # ledger entries at confirmation. Apply the same owner row scope.
            former_reason = table.REASONS.get(rec["reason_code"], rec["reason_code"])
            keep = {"sheet","source_row",*table.table_contracts.DETAILS_FIELDS,
                    *table.FIELD_EVIDENCE_DETAILS,*table.TIME_EVIDENCE_DETAILS}
            details = {k:v for k,v in rec["details"].items() if k in keep}
            details.update(source_row=str(number),financial_effect="undetermined",
                           reason=table.REASONS[OUTSIDE]+" 原行处置："+former_reason,validation_issues=OUTSIDE)
            rec.update(disposition="unresolved",reason_code=OUTSIDE,details=details)
    if set(map(int,chosen))!=selected:
        raise table.TableImportError("核对范围内有原行未登记")
    # Keep only comparison witnesses for the authorized financial facts.
    # They never enter the write set or the model's source packet.
    selected_facts={table._row_key(r) for r in plan["rows"] if r["_source_row"] in selected_numbers}
    plan["_unselected_card_witnesses"]=[r for r in plan["rows"] if r["_source_row"] not in selected_numbers
                                        and table._row_key(r) in selected_facts]
    plan["rows"][:]=[r for r in plan["rows"] if r["_source_row"] in selected_numbers]
    hold=plan.get(table.SOURCE_POSTING_HOLDS_KEY)
    if hold:
        hold["held"]=[r for r in hold["held"] if r[0] in selected_numbers]
        if not hold["held"]:del plan[table.SOURCE_POSTING_HOLDS_KEY]
    plan["documents"][0]["posting_review_rows"]=sorted(selected)
    plan["_posting_selected_results"]=chosen
