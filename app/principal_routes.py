"""Read-only, revision-bound conditional principal attribution and export."""
from datetime import datetime
from html import escape
import json
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from typing import Literal

from . import analysis_snapshot, case_derivation, db, ledger_navigation, principal_ledger, transaction_time

router = APIRouter(prefix="/api/analysis/principal", tags=["principal"])


class LedgerConditions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    coverage: Literal["unknown", "complete_declared"] = "unknown"
    no_overdraft: bool = False
    funds_available: bool = False
    opening_balance: str | None = Field(default=None, max_length=40)
    balance_kind: Literal["unknown", "post_book"] = "unknown"

    @field_validator("opening_balance")
    @classmethod
    def exact_money(cls, value):
        if value is not None:
            if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]{1,2})?", value):
                raise ValueError("期初余额须为非负十进制字符串，最多两位小数")
            principal_ledger.units(value)
        return value


class PrincipalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str = Field(pattern=r"^[1-9][0-9]{0,9}$")
    account: str = Field(min_length=1, max_length=512)
    currency: str = Field(min_length=1, max_length=32)
    start: str = Field(max_length=32)
    end: str = Field(max_length=32)
    source_flow_id: str = Field(pattern=r"^[1-9][0-9]*$", max_length=20)
    target_flow_ids: list[str] = Field(min_length=1, max_length=20)
    expected_revision: str | None = Field(default=None, max_length=64)
    conditions: LedgerConditions = Field(default_factory=LedgerConditions)

    @model_validator(mode="after")
    def valid_interval(self):
        start, end = transaction_time.bound(self.start), transaction_time.bound(self.end)
        if (start.tzinfo is None) != (end.tzinfo is None) or start > end:
            raise ValueError("区间须有序，两个边界须同为无区时间或同带显式偏移")
        if len(set(self.target_flow_ids)) != len(self.target_flow_ids) or any(
                not re.fullmatch(r"[1-9][0-9]{0,19}", item) for item in self.target_flow_ids):
            raise ValueError("目标流水ID须为不重复的正整数字符串")
        return self


def calculate(body):
    with db._lock, ledger_navigation.one_reading():
        revision = analysis_snapshot.revision(int(body.case_id), body.expected_revision)
        value = principal_ledger.calculate(int(body.case_id), body)
        if "conditions" in body.model_fields_set:
            # F33: conditions a user changes are recomputed beside the evidence default.
            value["user_declared"] = principal_ledger.calculate_declared(int(body.case_id), body)
        return {"case_id": body.case_id, "revision": revision, "allocation_policy": "exact-source-share-v1", **value}


@router.post("")
def run(body: PrincipalIn):
    case_derivation.refuse_report(int(body.case_id))
    return calculate(body)


class NetworkAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(min_length=1,max_length=512)
    conditions: LedgerConditions = Field(default_factory=LedgerConditions)


class NetworkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    case_id: str = Field(pattern=r"^[1-9][0-9]{0,9}$")
    currency: str = Field(min_length=1,max_length=32)
    start: str = Field(max_length=32)
    end: str = Field(max_length=32)
    source_flow_id: str = Field(pattern=r"^[1-9][0-9]*$",max_length=20)
    target_flow_ids: list[str] = Field(min_length=1,max_length=20)
    accounts: list[NetworkAccount] = Field(min_length=1,max_length=20)
    boundary: Literal["unknown","terminal_no_return_declared"] = "unknown"
    expected_revision: str | None = Field(default=None,max_length=64)

    @model_validator(mode="after")
    def valid_network(self):
        # Reuse the identical interval/ID boundary, without loading any facts.
        PrincipalIn(case_id=self.case_id,account=self.accounts[0].account,currency=self.currency,
                    start=self.start,end=self.end,source_flow_id=self.source_flow_id,target_flow_ids=self.target_flow_ids)
        if len({item.account for item in self.accounts}) != len(self.accounts):
            raise ValueError("每个账务账户只能声明一次")
        return self


def calculate_network(body, *, trial_originals=False):
    from . import principal_multihop
    with db._lock, ledger_navigation.one_reading():
        revision = analysis_snapshot.revision(int(body.case_id),body.expected_revision)
        return {"case_id": body.case_id, "revision": revision,
                **principal_multihop.calculate(int(body.case_id), body, trial_originals=trial_originals)}


@router.post("/network")
def run_network(body: NetworkIn, request: Request):
    case_derivation.refuse_report(int(body.case_id))
    return calculate_network(body, trial_originals=getattr(request.app.state, "desktop_model_trial", None) is not None)


@router.post("/network/export")
def export_network(body: NetworkIn, request: Request):
    if body.expected_revision is None:
        raise HTTPException(422,"导出须提供已分析结果的修订")
    case_derivation.refuse_report(int(body.case_id))
    return export_snapshot(calculate_network(
        body, trial_originals=getattr(request.app.state, "desktop_model_trial", None) is not None))


@router.post("/export")
def export(body: PrincipalIn):
    if body.expected_revision is None:
        raise HTTPException(422, "导出须提供已分析结果的修订")
    case_derivation.refuse_report(int(body.case_id))
    return export_snapshot(calculate(body))


def export_snapshot(value):
    value = transaction_time.written_times(value)
    unsettled = next((item["message"] for item in value.get("assessment", ()) if item["condition"] == "books_compared"), "")
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    # A self-contained exact snapshot shared by table and graph annotations.
    # HTML escaping prevents account or source text becoming active content.
    rows = "".join("<tr>" + "".join(f"<td>{escape(str(target.get(key, '')))}</td>"
                   for key in ("id", "amount", "min", "max", "fifo")) + "</tr>" for target in value["targets"])
    content = ("<!doctype html><html lang='zh-CN'><meta charset='utf-8'><title>条件来源份额</title>"
               "<h1>条件来源份额</h1><p>结果是在已记录账面模型下的条件范围与 FIFO 规则分配；现实账本覆盖及资金可用性缺口仍见下文，不认证真实资金来源。"
               "多账户模型在资金首次离开所选账户集合时停止归属，不推断边界外回流。独立上界不可相加；FIFO 为规则结果，不是来源证明。</p>"
               f"{f'<p>{escape(unsettled)}。</p>' if unsettled else ''}"
               f"<p>状态：{escape(value['status'])} · 修订：{escape(value['revision'])}</p>"
               "<table><thead><tr><th>出账ID</th><th>交易金额</th><th>最小来源份额</th><th>最大来源份额</th><th>FIFO</th></tr></thead>"
               f"<tbody>{rows}</tbody></table><h2>约束、缺口与完整分配见证</h2><pre>{escape(payload)}</pre></html>")
    return Response(content, media_type="text/html; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="principal-attribution.html"'})
