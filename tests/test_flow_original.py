"""Run only through scripts/test.py and the repository TestClient fixtures."""
from decimal import Decimal
import time

from app import importer
from test_signed_amount_direction import _csv


def blank_flow(client, make_case, flow_row):
    cid = make_case('SYN missing ends')
    row = flow_row(payer_account='', payee_account='', payer_name='', payee_name='',
                   self_account='', self_name='', amount=Decimal('12.34'), currency='')
    importer.commit_rows('synthetic.csv', 'A', [row], case_id=cid)
    data = client.get(f'/api/flows?case_id={cid}&canvas_id=0').json()
    [entry] = data['rows']
    fid = entry['id']
    for side in ('payer', 'payee'):
        for review in ('false', 'true'):
            res = client.get(f'/api/context/{fid}?case_id={cid}&side={side}&review={review}')
            assert res.status_code == 422 and '该侧账号缺失' in res.text, res.text[:240]
    print('Both sides refused with and without review (422).', flush=True)
    return cid, fid, data


def binding(page):
    return {k: page[k] for k in ('case_id', 'canvas_id', 'analysis_revision', 'membership_digest')}


def _missing_ends(client, make_case, flow_row):
    cid, fid, page = blank_flow(client, make_case, flow_row)
    path = f'/api/flows/{fid}/original'
    answer = client.get(path, params=binding(page))
    print('Independent original read', answer.status_code, flush=True)
    assert answer.status_code == 200 and answer.json()['original'] is None
    return cid, [str(fid)]


def test_missing_ends(client, make_case, flow_row):
    _missing_ends(client, make_case, flow_row)


def _boundary(client, make_case, flow_row):
    """Minimal independent reproducer, including on the parent with no new API."""
    cid = make_case('SYN FT14 smoke')
    rows = [flow_row(trade_no=f'SYN-{i}', amount=Decimal('7.77'),
                     trade_time=f'2030-04-{1+i//60:02} 09:{i%60:02}:00') for i in range(501)]
    importer.commit_rows('synthetic.csv', 'A', rows, case_id=cid)
    ids = [str(i) for i in range(1, 502)]
    assert client.post('/api/track', json={'case_id': cid, 'flow_ids': ids}).status_code == 200
    return cid, ids


def test_boundary(client, make_case, flow_row):
    cid, ids = _boundary(client, make_case, flow_row)
    for page in (1, 2, 1):
        result = client.get("/api/flows", params={
            "case_id": cid, "canvas_id": 0, "tracked": 1, "ids": ",".join(reversed(ids)),
            "granularity": "events", "edge_order": True, "page": page, "size": 500,
        }).raise_for_status().json()
        assert result["total"] == 501
        assert [str(row["id"]) for row in result["rows"]] == ids[(page-1)*500:page*500]


def populate(client, cid):
    head = ['交易时间', '本方账号', '对方账号', '交易金额', '收付标志', '交易币种', '交易状态', '摘要']

    def line(i):
        return [f'2030-04-{1+i//60:02} 09:{i%60:02}:00.123456+08:00', '0000SYNA', '0000SYNB',
                '0.00' if i == 0 else '12.34' if i == 1 else '7.77', '出',
                '' if i == 0 else '001' if i == 2 else 'CNY', '处理中' if i == 1 else '成功', '合成<记录>']

    rows = [line(i if i not in (4, 500) else i-1) for i in range(1001)]
    base = f'/api/v1/cases/{cid}/imports'
    response = client.post(base+'/preview', files={'file': ('syn.csv', _csv(head, rows))})
    assert response.status_code == 200, response.text[:200]
    view = response.json()
    path = base+'/'+view['import_id']
    body = {'mode': view['mode'], 'mapping': view['mapping'], 'mark_accounts': []}
    if ready := view.get('ready_evidence') or view.get('layout_review'):
        body['ready_revision'] = ready['revision']
    res = client.post(path+'/commit', json=body)
    assert res.status_code == 200, res.text[:200]
    until = time.monotonic()+240
    while (job := client.get(path).json())['stage'] not in ('done', 'error') and time.monotonic() < until:
        time.sleep(.2)
    assert job['stage'] == 'done', str(job)[:350]
    print('Committed 1001 input rows', flush=True)
    return view['import_id']


def _matrix(client, make_case):
    cid = make_case('SYN FT14 matrix')
    other = make_case('SYN isolation')
    source = populate(client, cid)
    # Independently enumerate the physical rows, not the drawer response.
    records = []
    for page in range(1, 7):
        data = client.get(f'/api/v1/cases/{cid}/imports/{source}/records?page_size=200&page={page}').json()
        records.extend(data['items'])
    assert [row['source_row'] for row in records] == list(range(2, 1003))
    ids = [row['flow_id'] for row in records]
    assert len(set(ids)) == 1001 and None not in ids
    print('Physical rows 2..1002 link to 1001 distinct flow IDs', flush=True)
    for count in (1001, 499, 500, 501):
        res = client.post('/api/canvases/from-flows', json={
            'case_id': cid, 'name': f'SYN-{count}', 'flow_ids': list(map(int, ids[:count])), 'snapshot': {}})
        assert res.status_code == 200, res.text[:200]
        canvas = res.json()['canvas_id']
        graph = client.get(f'/api/graph?case_id={cid}&canvas_id={canvas}').json()
        [edge] = graph['edges']
        assert set(map(str, edge['ids'])) == set(ids[:count])
        assert ids[1] in set(map(str, edge['direction_question']['ids']))
        query = dict(case_id=cid, canvas_id=canvas, analysis_revision=graph['analysis_revision'],
                     membership_digest=graph['membership_digest'], tracked=True)
        if count == 1001:
            for i in (0, 1, 3, 4, 498, 499, 500, 999, 1000):
                read = client.get(f'/api/flows/{ids[i]}/original', params=query)
                assert read.status_code == 200, read.text[:200]
                original = read.json()['original']
                assert original['source_row'] == i + 2
                assert original['cells'][3]['value'] == ('0.00' if i == 0 else '12.34' if i == 1 else '7.77')
            path = f'/api/flows/{ids[1]}/original'
            for change, expected in [({'case_id': other}, 404), ({'canvas_id': 0}, 404),
                                     ({'analysis_revision': '0'*32}, 409),
                                     ({'membership_digest': '0'*64}, 409), ({'position': 2}, 404)]:
                refused = client.get(path, params=query | change)
                assert refused.status_code == expected and '合成<记录>' not in refused.text
            print('Verified nine physical places, other case/canvas, revision, membership and range', flush=True)
        yield cid, count, ids[:count], canvas


def test_matrix(client, make_case):
    assert [n for _, n, _, _ in _matrix(client, make_case)] == [1001, 499, 500, 501]


def test_distinct_supports_and_damage(client, make_case):
    from test_trace_review_source_fallback import _shared_posting, _damage, _canvas
    cid = make_case('SYN two registered places')
    flow, sources, blobs = _shared_posting(client, cid)
    canvas = _canvas(client, cid, flow)
    graph = client.get(f'/api/graph?case_id={cid}&canvas_id={canvas}').json()
    query = dict(case_id=cid, canvas_id=canvas, analysis_revision=graph['analysis_revision'],
                 membership_digest=graph['membership_digest'], tracked=True)
    path = f"/api/flows/{flow['id']}/original"

    def read(pos):
        response = client.get(path, params=query | {'position': pos})
        assert response.status_code == 200 and response.headers['cache-control'] == 'no-store'
        assert response.json()['total'] == 2
        return response.json()['original']

    places = [read(i) for i in (1, 2)]
    assert {(p['filename'], p['source_row']) for p in places} == {('source-T.csv', 2), ('source-space.csv', 3)}
    assert all(p['cells'] for p in places)
    name = places[0]['filename']
    _damage(sources[name], blobs[name])
    assert read(1) == places[0] | {'cells': []}
    assert read(2) == places[1]
    print('Two retained places. Damaged place refused, second intact.', flush=True)


def test_long_selection_is_bound_and_keeps_chronology_on_both_sides_of_the_page(client,make_case,flow_row):
    cid, ids = _boundary(client,make_case,flow_row)
    graph=client.get("/api/graph",params={"case_id":cid,"canvas_id":0}).raise_for_status().json()
    body=dict(case_id=cid,canvas_id=0,flow_ids=list(reversed(ids)),size=500,
              analysis_revision=graph["analysis_revision"],membership_digest=graph["membership_digest"])
    route="/api/flows/edge-page"
    for page in (1,2,1):
        response=client.post(route,json=body|{"page":page})
        assert response.status_code==200,response.text[:160]
        assert response.headers["cache-control"]=="no-store"
        result=response.json()
        assert result["page"]==page and result["total"]==501
        assert [row["id"] for row in result["rows"]]==ids[(page-1)*500:page*500]
        old=client.get("/api/flows",params=dict(case_id=cid,canvas_id=0,tracked=1,ids=",".join(ids),
            size=500,page=page,edge_order=True)).raise_for_status().json()
        for row in old["rows"]:
            row["id"]=str(row["id"])
            row["observation_ids"]=list(map(str,row["observation_ids"]))
        assert result==old
    for diff,code in (({"membership_digest":"9"*64},409),({"analysis_revision":"9"*32},409),
                      ({"flow_ids":["0"]},422),({"flow_ids":["00007"]},422),({"flow_ids":[]},422),
                      ({"flow_ids":ids+["9223372036854775807"]},409),
                      ({"flow_ids":[str(12000000+n)for n in range(50000)]},409)):
        refused=client.post(route,json=body|diff)
        assert refused.status_code==code and "rows" not in refused.json()
