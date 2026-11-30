"""Source semantics of the answer in one registered opening-name column."""
import re

from app import table_archive, table_import
from . import reported_residence, subaccount_choice
from .cases import ServiceError

QUESTION = "按整张原件及该行，此处开户名称栏原答在来源层属于所报称谓、没有给出肯定名称的答复、仅为查询条件，还是该栏的内容用途仍不确定？"
OPTIONS = {
    "REPORTED_DESIGNATION": "该栏原报的称谓",
    "NO_AFFIRMATIVE_NAME": "来源明确未给出肯定名称",
    "QUERY_ONLY": "原文只作查询条件",
    "DEFER": "该栏的内容用途仍待核",
}


def packet(rows, number):
    full, _ = subaccount_choice.packet(rows,number)
    source = full.split("\n原据=",1)[1]
    return QUESTION+"\n空字符串为显式空格，null为物理缺位。本题仅问来源陈述。\n原据="+source, {
        "opening_reply":{"type":"choice","instructions":QUESTION,"criteria":dict(OPTIONS)}}


def interpretation(use):
    return {"query_response":"QUERY_ONLY","no_name_reported":"NO_AFFIRMATIVE_NAME",
            "no_opening_reported":"NO_AFFIRMATIVE_NAME","empty_response":"NO_AFFIRMATIVE_NAME",
            "co_referred_designation":"REPORTED_DESIGNATION","source_named_person":"REPORTED_DESIGNATION"}.get(use,"DEFER")


def supported(rows,number,code):
    row=rows[number-1]
    use=table_archive._opening_name_use(row[0],row[3],rows[0])
    rule=interpretation(use)
    if code=="REPORTED_DESIGNATION" and use in ("unverified_response","name_form_in_column"):
        # A short literal below the designation caption is a reason to read
        # it in a disagreement, never authority to register a personal name.
        return bool(re.fullmatch(r"[㐀-鿿]{2,4}",rows[number-1][0]))
    return code!="DEFER" and code==rule


class DesktopOpeningReplyScope(subaccount_choice.DesktopSubaccountScope):
    approval_key="opening-name-response"
    permitted_columns=(5,)

    def observe(self,binding,rows,fresh):
        return self.observe_choice(binding,rows,fresh,packet,"opening_reply",supported,
                                   reported_residence.original_witness)


def run(case_id,import_id,body,grant):
    if body.observe and body.proposal is not None:
        raise ServiceError(422,"opening_reply_preselection","原值观察不接受预选答复")
    def read():
        profile = table_import.STANDALONE_ADDRESS_FEEDBACK_PROFILE
        return reported_residence.read_report(case_id,import_id,body,profile,"opening_reply_last_row",
            lambda source, suffix: table_archive.direct_standalone_address_feedback(source, suffix, profile=profile), with_document=True)
    original=read()
    def fresh():
        current=read()
        if current!=original:
            raise ServiceError(409,"opening_reply_changed","来源或修订已变化")
        return current[:2]
    binding,rows,document=original
    scoped=document["reported_address_scopes"][body.source_row-2]
    if scoped["source_row"]!=body.source_row:
        raise ServiceError(409,"opening_reply_changed","所选原位与资料回执不一致")
    heads,review=[],None
    if body.observe:
        if grant is None:
            raise ServiceError(403,"opening_reply_not_authorized","该原件/修订未获模型观察授权")
        if scoped["opening_name_use"]!="unverified_response":
            raise ServiceError(409,"opening_reply_already_routed","本项已按来源角色给出处置")
        heads,review=grant.observe(binding,rows,fresh)
    _,rows=fresh()
    use=scoped["opening_name_use"]
    decision=interpretation(use)
    proposed=body.proposal
    if review is not None:
        proposed=review["choice"]
    elif heads and len({h["choice"] for h in heads})==1:
        proposed=heads[0]["choice"]
    return {"source_sha256":binding["sha256"],"revision":body.revision,"row":body.source_row,
            "first_calls":len(heads),"review_calls":int(review is not None),"proposals":heads,"review":review,
            "selected":proposed,"rule":decision,"reported_name_use":use,
            "verified_subject":proposed is not None and proposed==decision,
            "source_reported_natural_person":use=="source_named_person","actual_account_opening":"not_established"}
