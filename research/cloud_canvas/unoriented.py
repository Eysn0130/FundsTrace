"""Synthetic workbench only. Expose a verified original for a posting with no
payer or payee. There is no side from which to open a native context review.
This read creates no review, nearby transactions, account interpretation or
decision. Both the manifest and the underlying reader belong to FundsTrace.
"""

from threading import Lock
from time import monotonic
from uuid import uuid4

from fastapi import Depends, Header, HTTPException, Query
from fastapi.responses import JSONResponse


def mount_original(app):
    from app import db, main
    from app.services import trace_review

    # Different canvases can have the same ordered membership digest, and
    # returning to the same canvas can have the same digest and revisions.
    # Bind one proposed read to its exact registration and opening generation.
    # No review is granted. Keep no file, article, parsed value or UI action.
    pending = {}
    gate = Lock()
    no_store = {'Cache-Control': 'no-store'}

    def scope(
        flow_id: str,
        case_id: int = Query(..., ge=1, le=2**63 - 1),
        canvas_id: int = Query(..., ge=0, le=2**63 - 1),
        case_generation: int = Query(..., ge=0, le=2**53 - 1),
        canvas_generation: int = Query(..., ge=0, le=2**53 - 1),
        analysis_revision: str = Query(..., pattern=r'^[0-9a-f]{32}$'),
        membership_digest: str = Query(..., pattern=r'^[0-9a-f]{64}$'),
        resolution_revision: str = Query('', max_length=128),
        source_id: str = Query(..., pattern=r'^[0-9a-f]{12,32}$'),
        record_no: int = Query(..., ge=1, le=2**63 - 1),
    ):
        if not (
            flow_id.isascii()
            and flow_id.isdecimal()
            and len(flow_id) <= 19
            and flow_id[0] != '0'
            and int(flow_id) < 2**63
        ):
            raise HTTPException(422, '流水编号无效')

        def admit():
            result = main.flows(
                ids=flow_id,
                case_id=case_id,
                tracked=1,
                canvas_id=canvas_id,
                page=1,
                size=50,
                account_exact=False,
                granularity='observations',
            )
            resolution = (result.get('resolution') or {}).get('revision')
            if (
                result['analysis_revision'] != analysis_revision
                or result['membership_digest'] != membership_digest
                or (resolution or '') != resolution_revision
            ):
                raise HTTPException(409, '画布或账本已更新')
            if result['total'] != 1 or len(result['rows']) != 1:
                raise HTTPException(404, '流水不在当前画布')
            row = result['rows'][0]
            if (
                str(row['id']) != flow_id
                or row.get('payer_account')
                or row.get('payee_account')
                or (row.get('source_ledger') or {}).get('direction') != 'unknown'
            ):
                raise HTTPException(422, '仅可核对没有付款或收款账号的方向未知来源观察')
            with db._lock:
                locators = trace_review._locators(case_id, [int(flow_id)], every_source=True)
            matches = [
                locator
                for locator in locators
                if str(locator['flow_id']) == flow_id
                and locator['source_id'] == source_id
                and locator['record_no'] == record_no
            ]
            if len(matches) != 1:
                raise HTTPException(404, '该观察未登记此原行')
            return resolution, matches[0]

        fields = dict(
            case_id=str(case_id),
            canvas_id=str(canvas_id),
            flow_id=flow_id,
            case_generation=case_generation,
            canvas_generation=canvas_generation,
            analysis_revision=analysis_revision,
            resolution={'revision': resolution_revision or None},
            membership_digest=membership_digest,
            source_id=source_id,
            record_no=record_no,
        )
        return fields, admit

    def registration(locator):
        return {
            key: locator[key]
            for key in (
                'sha256',
                'parser_version',
                'member_path',
                'source_row',
                'disposition',
                'filename',
                'sheet',
            )
        }

    @app.post('/lab/unoriented/{flow_id}/bind', include_in_schema=False)
    def bind(read=Depends(scope)):
        fields, admit = read
        _, locator = admit()
        claim = {**fields, **registration(locator)}
        handle = uuid4().hex
        with gate:
            now = monotonic()
            for key in list(pending):
                if pending[key][0] <= now:
                    del pending[key]
            if len(pending) >= 64:
                del pending[next(iter(pending))]
            pending[handle] = (now + 90, claim)
        return JSONResponse({**claim, 'read_id': handle}, headers=no_store)

    @app.get('/lab/unoriented/{flow_id}', include_in_schema=False)
    def original(
        read=Depends(scope), read_id: str = Header(..., alias='X-Canvas-Original', pattern=r'^[0-9a-f]{32}$')
    ):
        fields, admit = read
        with gate:
            bound = pending.pop(read_id, None)
        if not bound or bound[0] <= monotonic() or any(bound[1].get(k) != v for k, v in fields.items()):
            raise HTTPException(409, '原行读取已结束或绑定已变更')
        before = admit()
        if bound[1] != {**fields, **registration(before[1])}:
            raise HTTPException(409, '来源位置已更新')
        # The native reader verifies the original's digest, encoding, layout
        # and physical position. Never stream a file or accept a client path.
        verified = trace_review._readable_original(int(fields['case_id']), [before[1]])
        if not verified or not verified[2]:
            raise HTTPException(409, '原件或原行目前无法核对')
        if before != admit():
            raise HTTPException(409, '来源位置已更新')
        cells = verified[2]
        return JSONResponse({**bound[1], 'column_count': len(cells), 'cells': cells}, headers=no_store)
