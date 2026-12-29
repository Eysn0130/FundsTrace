"""Generate a mixed node, an aggregate edge and a high-degree node in one
synthetic case. Named fixture IDs are bound only from native observation reads.
The disjoint background has a known directed ring and four additional links.
"""

from datetime import datetime, timedelta
from decimal import Decimal

import httpx
from fastapi.responses import HTMLResponse

from lab import HERE
from terminal_lab import fixture
from workbench import mount


def install(app):
    mount(app, all_tools=True)

    @app.get('/lab/ledger-control', include_in_schema=False)
    def control():
        # Baseline graph, input, renderer, layout and full JS index. The
        # identical corrected reader and precision guard are needed for a
        # like-for-like workload past 500 and on account-only entries.
        html = (HERE.parents[1] / 'static/index.html').read_text()
        scripts = ''.join(
            f'<script src="/lab/assets/{name}"></script>'
            for name in ('exact.js', 'unoriented.js', 'drill.js')
        )
        assert html.count('</body>') == 1
        return HTMLResponse(
            html.replace('</body>', scripts + '</body>'), headers={'Cache-Control': 'no-store'}
        )


def prepare(url, n, size):
    from app import db

    accounts, records = fixture(url, size - 3)
    from test_counterparty_terminals import HEADER, statement
    from test_source_ledger import add_source
    from test_event_graph import track

    # Each group has size payments. The hub has size different targets.
    def account(i):
        return f'62220000{i:08d}'

    rows = []
    declared = {}
    for label, root in [('edge', 1000), ('fan', 2000)]:
        for i in range(size):
            own = account(root)
            target = account(1001 if label == 'edge' else 2001 + i)
            tag = f'SYN-LOAD-{label}-{i:04d}'
            stamp = datetime(2026, 6, 1) + timedelta(seconds=len(rows))
            raw = [
                str(stamp),
                own,
                '合成' + label,
                target,
                '目标' + str(target[-4:]),
                '出',
                format(Decimal(i + 1) / 100, '.2f'),
                ('CNY', 'EUR')[i % 2],
                tag,
            ]
            declared[tag] = (len(rows) + 2, dict(zip(HEADER.split(','), raw, strict=True)), label)
            rows.append(raw)

    names = {}
    added = []
    with httpx.Client(base_url=url, timeout=240) as client:
        add_source(client, 1, statement(*rows), 'synthetic-load.csv', timeout=300)
        total = len(records) + 1 + len(rows)
        for page in range(1, 1 + (total + 499) // 500):
            response = client.get(
                '/api/flows', params=dict(case_id=1, granularity='observations', size=500, page=page)
            )
            response.raise_for_status()
            data = response.json()
            assert data['total'] == total, (data['total'], total)
            for row in data['rows']:
                if not row['summary'].startswith('SYN-LOAD-'):
                    continue
                key = str(row['id'])
                pos, source, kind = declared.pop(row['summary'])
                assert key not in records
                for side, field in [('payer', '本方账号'), ('payee', '对方账号')]:
                    number = source[field]
                    resolved = row[side + '_account']
                    assert (row.get('raw_' + side + '_account') or resolved) == number
                    assert resolved and names.setdefault(number, resolved) == resolved
                assert source['交易金额'] == row['amount'] and source['交易币种'] == row['currency']
                records[key] = dict(
                    tag=row['summary'],
                    origin=pos,
                    fields=source,
                    who=[kind],
                    row=[row[k] for k in ('payer_account', 'payee_account', 'amount', 'currency', 'summary')],
                )
                added.append(dict(id=key))
        assert not declared and len(added) == 2 * size
        track(client, 1, added)
    assert len(set(names.values())) == len(names) == size + 3
    accounts.update(edge=names[account(1000)], target=names[account(1001)], fan=names[account(2000)])
    peers = [names[account(2001 + i)] for i in range(size)]
    number = n - size - 8
    assert number >= 8
    # The primary fixture has five accounts and three links. The aggregate
    # and fan add size+3 accounts and size+1 links. Four extra ring links
    # put the number of relationships at exactly n as well.
    db.x(
        """insert into flows(id,case_id,trade_no,trade_time,payer_account,payee_account,
      self_account,amount,currency,summary)
      select 700000+i,1,'SYN-RING-'||i,timestamp '2026-03-01'+i*interval 1 second,
      'R'||(i%?), 'R'||((i+case when i>=? then 2 else 1 end)%?), 'R'||(i%?),0.07,'CNY','Synthetic ring '||i
      from range(0,?) t(i)""",
        [number, number, number, number, number + 4],
    )
    db.x(
        "insert into tracked_flows(case_id,flow_id,canvas_id) select 1,700000+i,0 from range(0,?) t(i)",
        [number + 4],
    )
    return accounts, records, peers, number


def oracle(accounts, records, peers, number, leaf):
    accounts['leaf'] = leaf
    node_ids = set(accounts.values()) | set(peers) | {'R' + str(i) for i in range(number)}
    assert len(node_ids) == number + len(peers) + 8
    edges = {}

    def add(src, dst, key, unit, value):
        ids, units = edges.setdefault((src, dst), (set(), {}))
        assert key not in ids and src in node_ids and dst in node_ids
        ids.add(key)
        units[unit] = units.get(unit, Decimal(0)) + Decimal(value)

    for key, row in records.items():
        src, dst, amount, unit, tag = row['row']
        if tag == 'SYN-NAME':
            dst = leaf
        if src and dst:
            add(src, dst, key, unit, amount)
    for i in range(number + 4):
        add(
            'R' + str(i % number),
            'R' + str((i + (2 if i >= number else 1)) % number),
            str(700000 + i),
            'CNY',
            '0.07',
        )
    assert len(edges) == len(node_ids)
    return node_ids, edges
