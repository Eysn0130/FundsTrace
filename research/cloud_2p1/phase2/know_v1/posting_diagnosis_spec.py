"""Public consistency controls only. No test here supplies an enrolled application."""
from copy import deepcopy
from dataclasses import replace

from ... import books
from .. import fresh, settlement
from ..engine import require
from . import incident_ledger_spec as public, posting_diagnosis as study


def example(*, fold=False, missing=False):
    rival = replace(books.Q, stamp="2026-03-05 10:00:06", serial="SYN-TX-000002",
                    ref="SYN-REF-000002", balance="24.68", currency="" if missing else "CNY")
    sample,answer,proof,first,cold = public.payment(gap=not fold, rival=rival)
    checks = ["cold","stale_withdraw","withdraw","cold_remaining","withdraw_all"]
    if fold:
        checks += ["rollback","stale","rebuild","complete_census"]
    proof["checks"] = checks
    item = dict(status=answer["status"], answer=answer, receipt=proof,
                normalized_sha256=fresh.digest(fresh.binary(answer)),
                actor="rule" if fold else None, checks=checks+[settlement.LAST])
    return sample,item,[first,cold,deepcopy(proof)]


def original_cell(column, replacement, **settings):
    """All references bind the changed public example, with the original posting amounts."""
    sample, item, stages = example(**settings)
    left, right = sample.bodies
    rows = right.decode().splitlines()
    cells = rows[-1].split(",")
    cells[column-1] = replacement
    rows[-1] = ",".join(cells)
    revised = ("\n".join(rows)+"\n").encode()
    source = replace(sample, bodies=(left,revised))
    hashed = fresh.digest(revised)
    for proof in (item["receipt"],stages[-1]):
        proof["sources"][1] = hashed
    stages[0]["sources"][1]["digest"] = hashed
    for entry in stages[0]["observed"]["rows"].values():
        ref, = entry["sources"]
        if ref["source_id"] == 2:
            ref["sha256"] = hashed
    return source,item,stages


def tests():
    denials,retained = 0,0
    def reject(control):
        nonlocal denials
        try:
            study.inspect(*control)
        except ValueError:
            denials += 1
        else:
            raise AssertionError("unsafe literal comparison accepted")

    for fold in (False,True):
        result = study.inspect(*example(fold=fold))
        require(result["v1_passed"] == 1 and result["literal_rows"] == 3
                and result["folded"] == int(fold) and not result["additional_actions"], "unexpected authority")
    for column in (9,10,11,13,14):
        for value in ("","unrecognized"):
            for missing in (False,True):
                changed = original_cell(column,value,missing=missing)
                row = study.physical(changed[0])[1][-1]
                require(row[column-1] == value, "invented default")
                result = study.inspect(*changed)
                require(result["v1_refused"] == result["v1_template_failure"] ==
                        result["template_mismatch_rows"] == 1 and result["observations"] == 3
                        and result["retained"] == 3 and result["surviving_first_withdrawal"] == 2
                        and result["missing_units"] == result["unexplained_cny_positions"] ==
                        result["still_unbound_after_first"] == int(missing)
                        and not (result["v1_passed"] or result["folded"] or result["additional_actions"]
                                 or result["unresolved_check"]), "lost refusal or discrepancy")
                retained += 1
            reject(original_cell(column,value,fold=True))
    for field,value in ((1,"2026-03-05"),(2,"other"),(3,"other"),(4,"借"),
                        (5,"12.35"),(6,"24.69"),(7,"USD"),(8,"repeated")):
        reject(original_cell(field,value))
    for key,value in (("amount","12.35"),("currency","USD"),("balance","24.69"),
                      ("raw_self_account","other"),("raw_payee_account","other"),
                      ("trade_no","unrelated"),("mirror_role","folded"),("mirror_peer_id","1")):
        sample,entry,stages = original_cell(10,"")
        stages[0]["observed"]["rows"]["3"][key] = value
        reject((sample,entry,stages))
    for key,value in (("sha256","a"*64),("source_row",1),("source_available",False),("source_id",1)):
        sample,entry,stages = original_cell(9,"")
        stages[0]["observed"]["rows"]["3"]["sources"][0][key] = value
        reject((sample,entry,stages))
    sample,entry,stages = original_cell(13,"")
    stages[0]["observed"]["rows"].pop("3")
    reject((sample,entry,stages))
    sample,entry,stages = original_cell(14,"")
    stages[1]["remaining"][0]["amount"] = "24.67"
    reject((sample,entry,stages))
    sample,entry,stages = original_cell(11,"")
    entry["actor"] = "rule"
    reject((sample,entry,stages))
    sample,entry,stages = original_cell(9,"")
    stages[2]["totals"][0]["amount"] = "37.03"
    reject((sample,entry,stages))
    require((denials,retained) == (34,20), "incomplete diagnostics")
    return denials,retained


if __name__ == "__main__":
    print("RESULT",*tests())
