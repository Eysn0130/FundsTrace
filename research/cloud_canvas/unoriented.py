"""Synthetic workbench only. Expose a verified original for a posting with no
payer or payee. There is no side from which to open a native context review.
This read creates no review, nearby transactions, account interpretation or
decision. Both the manifest and the underlying reader belong to FundsTrace.
"""

from fastapi import HTTPException, Query
from fastapi.responses import JSONResponse


def mount_original(app):
    from app import db, main
    from app.services import trace_review

    @app.get('/lab/unoriented/{flow_id}', include_in_schema=False)
    def original(
        flow_id: str,
        case_id: int = Query(..., ge=1, le=2**63 - 1),
        canvas_id: int = Query(..., ge=0, le=2**63 - 1),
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

        before = admit()
        # The native reader verifies the original's digest, encoding, layout
        # and physical position. Never stream a file or accept a client path.
        verified = trace_review._readable_original(case_id, [before[1]])
        if not verified or not verified[2]:
            raise HTTPException(409, '原件或原行目前无法核对')
        if before != admit():
            raise HTTPException(409, '来源位置已更新')
        locator, _, cells = verified
        return JSONResponse(
            {
                'case_id': str(case_id),
                'canvas_id': str(canvas_id),
                'flow_id': flow_id,
                'resolution': {'revision': before[0]},
                'analysis_revision': analysis_revision,
                'membership_digest': membership_digest,
                'source_id': source_id,
                'record_no': record_no,
                'sha256': locator['sha256'],
                'parser_version': locator['parser_version'],
                'disposition': locator['disposition'],
                **trace_review._original_display(locator),
                'column_count': len(cells),
                'cells': cells,
            },
            headers={'Cache-Control': 'no-store'},
        )
