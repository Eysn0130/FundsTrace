"""TOP20 ranks ordinary selected transactions and retains conflicted sources."""
from datetime import datetime, timedelta
from urllib.parse import quote

import pytest

from test_event_import import csv_rows, transaction
from test_folder_evidence import accepted


def entry(peer, index, event, own, *, amount='100.00'):
    return transaction(own, **{'付款账号': 'SYN-A', '收款账号': peer,
        '交易流水号': f'SYN-PRIMARY-{index}-{event}-{own}', '交易金额': amount,
        '交易时间': (datetime(2026, 1, 1, 10) + timedelta(seconds=index * 2 + event)).isoformat(' '),
        '跨账簿事件参考号': f'SYN-EVENT-{index}-{event}', '记账顺序号': str(index * 2 + event + 1)})


@pytest.mark.parametrize('surface', ['legacy', 'registry'])
def test_top_counterparties_rank_canonical_counts_before_limit_and_retain_conflicted_sources(client, make_case, surface):
    cid = make_case('Synthetic TOP20 transaction selection')
    rows = [entry(f'SYN-P{i:02d}', i, event, own)
            for i in range(20) for event in range(2) for own in ('SYN-A', f'SYN-P{i:02d}')]
    rows += [entry('SYN-Z', 30, event, 'SYN-A', amount='1.00') for event in range(3)]
    accepted(client, cid, [('ledger.csv', csv_rows(rows))], scope_bank=None)
    stats = client.get(f'/api/v1/cases/{cid}/stats').json()
    assert stats['flows'] == 43 and stats['amount_totals'] == [{'currency': 'CNY', 'amount': '4003.00'}]
    assert stats['event_summary']['confirmed_events'] == 40
    page = client.get(f'/api/v1/cases/{cid}/flows', params={'granularity': 'observations', 'page_size': 200}).json()
    assert page['total'] == len(page['items']) == 83
    account_key = next(row['payer_account'] for row in page['items'] if row['raw_payer_account'] == 'SYN-A')
    counterparties = {row['raw_payee_account']: row['payee_account'] for row in page['items']}
    assert len(counterparties) == 21

    def profile():
        path = f'/api/accounts/{quote(account_key, safe="")}/profile' if surface == 'legacy' else '/api/account-registry/profile'
        response = client.get(path, params={'case_id': cid, 'account': account_key})
        assert response.status_code == 200, response.text
        return response.json()

    data = profile()
    top = data['top_counterparties']
    assert len(top) == 20 and top[0]['acct'] == counterparties['SYN-Z']
    assert (top[0]['out_cnt'], top[0]['out_amt'], top[0]['out_observation_count']) == (3, '3.00', 3)
    assert all((row['out_cnt'], row['out_amt'], row['out_observation_count']) == (2, '200.00', 4) for row in top[1:])

    accepted(client, cid, [('conflict.csv', csv_rows([entry('SYN-P00', 0, 0, 'SYN-A', amount='101.00')]))], scope_bank=None)
    stats = client.get(f'/api/v1/cases/{cid}/stats').json()
    # 39 unaffected events + 3 single observations + 3 conflicted source rows.
    assert stats['flows'] == 45 and stats['amount_totals'] == [{'currency': 'CNY', 'amount': '4204.00'}]
    assert stats['event_summary']['conflict_entries'] == 3
    assert stats['event_summary']['confirmed_events'] == stats['funds']['confirmed_event_count'] == 39
    assert stats['funds']['totals'][0]['amount'] is None
    assert client.get(f'/api/v1/cases/{cid}/flows', params={'granularity': 'observations'}).json()['total'] == 84
    top = profile()['top_counterparties']
    assert len(top) == 20
    assert [row['acct'] for row in top[:2]] == [counterparties['SYN-P00'], counterparties['SYN-Z']]
    assert (top[0]['out_cnt'], top[0]['out_amt'], top[0]['out_observation_count']) == (4, '401.00', 5)
    assert (top[1]['out_cnt'], top[1]['out_amt'], top[1]['out_observation_count']) == (3, '3.00', 3)
    assert all((row['out_cnt'], row['out_amt'], row['out_observation_count']) == (2, '200.00', 4) for row in top[2:])


def test_an_account_named_two_ways_equally_often_always_shows_the_same_name(client, database, make_case):
    from test_funds_projection import flow
    cid = make_case('Synthetic tied account names')
    names = ['合成戊', '合成丙', '合成甲', '合成丁', '合成乙']
    for number in range(1, 11):
        flow(database, cid, number)
        database.x('update flows set payer_name=? where case_id=? and id=?', [names[number % 5], cid, number])
    for _ in range(3):
        value = client.get('/api/accounts/SYN-A/profile', params={'case_id': cid}).json()
        assert value['cnt'] == 10 and value['name'] == min(names)
