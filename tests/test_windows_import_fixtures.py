"""Literal Windows acceptance fixtures use public APIs and portable package tables."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import zipfile

import pytest

from test_automatic_table_import import preview
from test_feedback_import_api import complete

ROOT = Path(__file__).absolute().parents[1]
SPEC = importlib.util.spec_from_file_location('windows_import_fixtures', ROOT / 'scripts/windows_import_fixtures.py')
fixtures = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixtures)


@pytest.fixture
def fixture_dir(tmp_path):
    output = tmp_path / 'format-fixtures'
    fixtures.generate(output)
    return output


def upload(client, cid, directory, file, name=None):
    view = preview(client, cid, (directory / file).read_bytes(), name or file)
    result = complete(client, cid, view)
    assert result['stage'] == 'done'
    return view, result


def public_package(client, cid, tmp_path):
    response = client.get(f'/api/cases/{cid}/export')
    assert response.status_code == 200
    package = tmp_path / 'synthetic.fundcase'
    package.write_bytes(response.content)
    return fixtures.inspect_package(package)


def test_generator_is_literal_reproducible_and_refuses_reuse(tmp_path):
    first, second = tmp_path / 'first', tmp_path / 'second'
    receipt = fixtures.generate(first)
    fixtures.generate(second)
    assert receipt['versions'] == {'openpyxl': '3.1.5', 'xlwt': '1.3.0', 'duckdb': '2.0.1'}
    for file in receipt['files']:
        assert (first / file['name']).read_bytes() == (second / file['name']).read_bytes()
        assert hashlib.sha256((first / file['name']).read_bytes()).hexdigest() == file['sha256']
    with zipfile.ZipFile(first / 'formats.zip') as package:
        assert package.namelist() == ['bank/container.zip']
        with zipfile.ZipFile(io.BytesIO(package.read('bank/container.zip'))) as nested:
            assert nested.namelist() == ['nested/renamed-transactions.csv']
            assert nested.read(nested.namelist()[0]) == (first / 'formats.csv').read_bytes()
    with pytest.raises(ValueError, match='empty'):
        fixtures.generate(first)


def test_public_four_formats_have_literal_money_identities_and_provenance(client, make_case, fixture_dir, tmp_path):
    cid = make_case('SYN Windows public four formats')
    sources = []
    for index, file in enumerate(('formats.csv', 'formats.xlsx', 'formats.xls', 'formats.zip')):
        view, job = upload(client, cid, fixture_dir, file)
        assert (job['result']['ok'], job['result']['rows_dup']) == ((3, 0) if index == 0 else (0, 3))
        sources.append(view['import_id'])
    package = public_package(client, cid, tmp_path)
    assert package['rawFlows'] == 3
    assert package['rawAmountTotals'] == [{'currency': 'CNY', 'amount': '125.48'}, {'currency': 'USD', 'amount': '4.56'}]
    assert sorted((row['trade_no'], row['payer_account'], row['payee_account'], row['amount'], row['currency'])
                  for row in package['tables']['flows']) == [
        ('SYN-F1', '000SYN-A', '000SYN-B', '123.45', 'CNY'),
        ('SYN-F2', '000SYN-B', '000SYN-A', '2.03', 'CNY'),
        ('SYN-F3', '000SYN-A', '000SYN-C', '4.56', 'USD')]
    for source_id in sources:
        report = client.get(f'/api/v1/cases/{cid}/sources/{source_id}/report').json()
        assert [row['source_row'] for row in report['items']] == [2, 3, 4]
    api_rows = client.get(f'/api/v1/cases/{cid}/flows').json()['items']
    assert sorted((row['trade_no'], row['trade_time']) for row in api_rows) == [
        ('SYN-F1', '2026-01-01 10:00:00'), ('SYN-F2', '2026-01-01 11:00:00'),
        ('SYN-F3', '2026-01-01 12:00:00')]
    assert len(package['tables']['import_sources']) == 4
    assert len(package['tables']['flow_sources']) == 12


@pytest.mark.parametrize('file,reasons', [
    ('regions.csv', ['transaction_valid', 'ambiguous_region_header', 'ambiguous_region_header', 'repeated_header', 'transaction_valid']),
    ('regions.xlsx', ['transaction_valid', 'ambiguous_region_header', 'ambiguous_region_header', 'repeated_header', 'transaction_valid']),
    ('typed-controls.xls', ['transaction_valid', 'formula_value', 'invalid_cell_type']),
])
def test_public_controls_preserve_reasons_and_do_not_poison_neighbors(client, make_case, fixture_dir, file, reasons):
    cid = make_case('SYN Windows public controls')
    view, job = upload(client, cid, fixture_dir, file)
    assert job['result']['ok'] == (1 if file.endswith('.xls') else 2)
    report = client.get(f'/api/v1/cases/{cid}/sources/{view["import_id"]}/report').json()
    assert [row['reason_code'] for row in report['items']] == reasons
    assert sum(row['disposition'] == 'unresolved' for row in report['items']) == 2
    if file.endswith('.xls'):
        assert client.get(f'/api/v1/cases/{cid}/flows').json()['items'][0]['payer_account'] == '00011112222333344445'


@pytest.mark.usefixtures('former_amount_sign_reading')  # Its oracle keeps the negatives as source observations (before 2026-12-04).
@pytest.mark.parametrize('current', [False, True])
@pytest.mark.parametrize('conflict', [False, True])
def test_public_chain_has_independent_literal_raw_and_effective_oracles(client, make_case, fixture_dir, tmp_path, monkeypatch, conflict, current):
    from app import table_archive, table_import
    from app.services import imports
    if not current:
        # Preserve the original five-row/40.00 raw-storage oracle on its
        # historical profile; current signed observations have a separate oracle.
        monkeypatch.setattr(imports, 'TABLE_PROFILE', table_import.ZONED_PROFILE)
        monkeypatch.setattr(table_archive, 'PROFILE', table_archive.ZONED_PROFILE)
    cid = make_case('SYN Windows public cancellation')
    prefix = 'chain-conflict' if conflict else 'chain'
    view = preview(client, cid, (fixture_dir / (prefix + '.csv')).read_bytes(), 'ordinary.csv')
    if conflict:
        result = client.post(f'/api/v1/cases/{cid}/imports/{view["import_id"]}/preview',
                             json={'mode': view['mode'], 'mapping': {**view['mapping'], 'summary': '商户名称'}})
        assert result.status_code == 200
        view = result.json()
    else:
        assert complete(client, cid, view)['stage'] == 'done'
    zipped, _ = upload(client, cid, fixture_dir, prefix + '.zip', 'nested.zip')
    before = client.get(f'/api/v1/cases/{cid}/sources/{zipped["import_id"]}/report').json()
    if conflict:
        assert complete(client, cid, view)['stage'] == 'done'
    assert client.get(f'/api/v1/cases/{cid}/sources/{zipped["import_id"]}/report').json() == before
    stats = client.get(f'/api/v1/cases/{cid}/stats').json()
    # Literal effective rows below are the ordinary transaction oracle. The
    # separate conditional event bounds remain unresolved for these records.
    effective = [('SYN-W1', '1.00'), ('SYN-XW1', '2.00')]
    if conflict:
        effective += [('SYN-P1', '10.00'), ('SYN-Q1', '20.00')]
    assert stats['flows'] == len(effective)
    from funds_assertions import unresolved_funds
    assert stats['funds'] == unresolved_funds(4 if conflict else 2, ('CNY', '33.00' if conflict else '3.00'))
    assert stats['accounts'] == 3
    from decimal import Decimal
    effective_amount = sum((Decimal(amount) for _, amount in effective), Decimal('0.00'))
    assert stats['amount_totals'] == [{'currency': 'CNY', 'amount': format(effective_amount, '.2f')}]
    observed = client.get(f'/api/v1/cases/{cid}/flows', params={'granularity': 'observations'}).json()['items']
    financial = [row for row in observed if not row['source_ledger']] if current else observed
    assert sorted((row['trade_no'], row['amount']) for row in financial) == sorted(effective)
    if current:
        # The standalone table.csv and ZIP bank/renamed.csv are distinct source
        # coordinates; their signed negative observations remain separate.
        assert len(observed) == 11
        assert sorted((row['trade_no'], row['amount']) for row in observed if row['amount'].startswith('-')) == sorted([
            ('SYN-P1', '-10.00'), ('SYN-Q1', '-20.00'), ('SYN-XP1', '-7.00')] * 2)
        _, replay = upload(client, cid, fixture_dir, prefix + '.zip', 'nested.zip')
        assert replay['result']['ok'] == 0
        repeated = client.get(f'/api/v1/cases/{cid}/flows', params={'granularity': 'observations'}).json()['items']
        assert {row['id'] for row in repeated} == {row['id'] for row in observed}
        assert client.get(f'/api/v1/cases/{cid}/stats').json()['amount_totals'] == stats['amount_totals']
    coverage = stats['import_coverage']
    assert (coverage['unresolved_records'], coverage['cancelled_records'], coverage['excluded_flows']) == ((7, 2, 1) if conflict else (0, 6, 6 if current else 3))
    package = public_package(client, cid, tmp_path)
    if current:
        assert package['rawFlows'] == (11 if conflict else 14)
        assert package['rawAmountTotals'] == [{'currency': 'CNY', 'amount': '-34.00' if conflict else '3.00'}]
    else:
        assert package['rawFlows'] == 5
        assert package['rawAmountTotals'] == [{'currency': 'CNY', 'amount': '40.00'}]
    expected_raw = [
        ('SYN-P1', '10.00', '90.00', 'SYN-A'), ('SYN-Q1', '20.00', '80.00', 'SYN-A'),
        ('SYN-W1', '1.00', '100.00', 'SYN-A'), ('SYN-XP1', '7.00', '193.00', 'SYN-X'), ('SYN-XW1', '2.00', '200.00', 'SYN-X')]

    if current:
        expected_raw += [('SYN-P1', '-10.00', '100.00', 'SYN-A'),
                         ('SYN-Q1', '-20.00', '100.00', 'SYN-A'),
                         ('SYN-XP1', '-7.00', '200.00', 'SYN-X')] * 2
        if not conflict:
            expected_raw += [('SYN-P1', '10.00', '90.00', 'SYN-A'),
                             ('SYN-Q1', '20.00', '80.00', 'SYN-A'),
                             ('SYN-XP1', '7.00', '193.00', 'SYN-X')]
    assert sorted((row['trade_no'], row['amount'], row['balance'], row['self_account'])
                  for row in package['tables']['flows']) == sorted(expected_raw)
    if current:
        restored = client.post('/api/cases/import', files={'file': ('chain.fundcase', (tmp_path / 'synthetic.fundcase').read_bytes())})
        assert restored.status_code == 200, restored.text
        current_stats = client.get(f"/api/v1/cases/{restored.json()['case_id']}/stats").json()
        assert current_stats['funds'] == stats['funds'] and current_stats['amount_totals'] == stats['amount_totals']


def test_public_suffixless_package_retains_source_and_replay_adds_zero(client, make_case, fixture_dir, tmp_path):
    cid = make_case('SYN Windows public suffixless')
    upload(client, cid, fixture_dir, 'ordinary')
    package = public_package(client, cid, tmp_path)
    source = package['tables']['import_sources'][0]
    assert source['filename'] == 'ordinary' and source['size_bytes'] == (fixture_dir / 'ordinary').stat().st_size
    assert source['sha256'] == hashlib.sha256((fixture_dir / 'ordinary').read_bytes()).hexdigest()
    assert source['parser_version'] == 'funds-trace-table-v69'
    assert package['tables']['import_records'][0]['member_path'] == 'table.csv'
    assert package['rawAmountTotals'] == [{'currency': 'USD', 'amount': '2.03'}]
    restored = client.post('/api/cases/import', files={'file': ('synthetic.fundcase', (tmp_path / 'synthetic.fundcase').read_bytes())})
    assert restored.status_code == 200
    _, repeated = upload(client, str(restored.json()['case_id']), fixture_dir, 'ordinary')
    assert repeated['result']['ok'] == 0


@pytest.mark.parametrize('evidence', [False, True])
@pytest.mark.parametrize('defect', ['duplicate', 'missing', 'extra', 'extra-parquet', 'version', 'source-files', 'oversized', 'live'])
def test_inspector_rejects_non_fixed_public_packages(tmp_path, defect, evidence):
    file = tmp_path / 'synthetic.fundcase'
    if defect == 'live':
        file.write_bytes(b'not a public zip package')
        with pytest.raises(zipfile.BadZipFile):
            fixtures.inspect_package(file)
        return
    with zipfile.ZipFile(file, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('meta.json', json.dumps({'format': 3 if defect == 'version' else 6,
            'source_files': 'included' if defect == 'source-files' else 'not_included'}))
        for table in (*fixtures.TABLES, 'import_source_operations'):
            if defect != 'missing' or table != 'flows':
                content = b'0' * (32 * 1024 * 1024 + 1) if defect == 'oversized' and table == 'flows' else b'not read if structural validation fails'
                archive.writestr(table + '.parquet', content)
        if evidence:
            archive.writestr('evidence_sources.parquet', b'fixed optional public evidence table')
        if defect == 'extra':
            archive.writestr('../fund.duckdb', b'not extracted')
        if defect == 'extra-parquet':
            archive.writestr('unexpected.parquet', b'not extracted')
        if defect == 'duplicate':
            with pytest.warns(UserWarning, match='Duplicate'):
                archive.writestr('flows.parquet', b'duplicate')
    with pytest.raises(ValueError):
        fixtures.inspect_package(file)


def _journal_counts(client, cid, source_id):
    from collections import Counter
    items = client.get(f'/api/v1/cases/{cid}/sources/{source_id}/report').json()['items']
    return dict(Counter(f"{row['disposition']}/{row['reason_code']}" for row in items))


@pytest.mark.parametrize('conflict', [False, True], ids=['cancellation-chain', 'late-conflict'])
def test_public_chain_under_the_current_amount_sign_reading(client, make_case, fixture_dir, tmp_path, conflict):
    """The installed formats smoke's cancellation-chain and late-conflict stages, read by the
    amount-sign reading new sessions use (a negative with its stated direction is a reversal);
    the former-reading oracle above stays. Expected values measured on main 6ba46197."""
    cid = make_case('SYN Windows public cancellation, current reading')
    prefix = 'chain-conflict' if conflict else 'chain'
    view = preview(client, cid, (fixture_dir / (prefix + '.csv')).read_bytes(), 'ordinary.csv')
    if conflict:
        result = client.post(f'/api/v1/cases/{cid}/imports/{view["import_id"]}/preview',
                             json={'mode': view['mode'], 'mapping': {**view['mapping'], 'summary': '商户名称'}})
        assert result.status_code == 200, result.text
        view = result.json()
    else:
        assert complete(client, cid, view)['stage'] == 'done'
    zipped, _ = upload(client, cid, fixture_dir, prefix + '.zip', 'nested.zip')
    assert zipped['table_summary']['cancelled'] == 6
    before = client.get(f'/api/v1/cases/{cid}/sources/{zipped["import_id"]}/report').json()
    if conflict:
        assert complete(client, cid, view)['stage'] == 'done'
    assert client.get(f'/api/v1/cases/{cid}/sources/{zipped["import_id"]}/report').json() == before
    stats = client.get(f'/api/v1/cases/{cid}/stats').json()
    assert stats['flows'] == 2
    assert stats['amount_totals'] == [{'currency': 'CNY', 'amount': '3.00'}]
    coverage = stats['import_coverage']
    if conflict:
        assert stats['accounts'] == 3
        assert (coverage['unresolved_records'], coverage['cancelled_records'], coverage['reversed_records'], coverage['excluded_flows']) == (5, 2, 6, 3)
        assert coverage['financial_interpretation_complete'] is False
        assert _journal_counts(client, cid, view['import_id']) == {
            'unresolved/conflicting_field': 1, 'non_transaction/reversal_pair': 6, 'duplicate/transaction_valid': 1}
        assert _journal_counts(client, cid, zipped['import_id']) == {
            'imported/transaction_valid': 2, 'cancelled/matched_cancellation': 6}
    else:
        assert (coverage['cancelled_records'], coverage['reversed_records'], coverage['excluded_flows']) == (6, 6, 3)
        assert _journal_counts(client, cid, view['import_id']) == {
            'imported/transaction_valid': 2, 'non_transaction/reversal_pair': 6}
        assert _journal_counts(client, cid, zipped['import_id']) == {
            'duplicate/transaction_valid': 2, 'cancelled/matched_cancellation': 6}
    # As the smoke reads them: the financial flows, not the reversal-pair source observations.
    effective = [row for row in client.get(f'/api/v1/cases/{cid}/flows', params={'page_size': 200}).json()['items']
                 if not row['source_ledger']]
    assert sorted((row['trade_no'], row['amount']) for row in effective) == [('SYN-W1', '1.00'), ('SYN-XW1', '2.00')]
    if conflict:
        package = public_package(client, cid, tmp_path)
        assert package['rawFlows'] == 8
        assert package['rawAmountTotals'] == [{'currency': 'CNY', 'amount': '3.00'}]
        restored = client.post('/api/cases/import', files={'file': ('chain.fundcase', (tmp_path / 'synthetic.fundcase').read_bytes())})
        assert restored.status_code == 200, restored.text
        restored_stats = client.get(f"/api/v1/cases/{restored.json()['case_id']}/stats").json()
        assert restored_stats['import_coverage']['unresolved_records'] == 5
        # The installed-program check reads the restored case and then imports
        # the archive again. The earlier unresolved entries stay tied to their
        # original sources. Counting, coverage and amounts must not change.
        from app import db, source_ledger
        child = restored.json()['case_id']
        _, job = upload(client, child, fixture_dir, 'chain-conflict.zip', 'nested.zip')
        assert job["result"]["ok"] == 0
        assert db.q_raw("select 1 from case_reversals where case_id=? and paired and flow_id is null",
                        [child])
        ledger = source_ledger.summary(child, include_rows=True)
        assert ledger["count"] and len(ledger["records"]) == ledger["count"]
        assert all(row["id"].isdigit() for row in ledger["records"])
        again = client.get(f"/api/v1/cases/{child}/stats").raise_for_status().json()
        assert again["import_coverage"]["unresolved_records"] == 5
        assert again["import_coverage"] == restored_stats["import_coverage"]
        assert again["accounts"] == restored_stats["accounts"] == 3
        assert again["flows"] == 2
        assert again["amount_totals"] == [{"currency": "CNY", "amount": "3.00"}]
        assert again["funds"] == restored_stats["funds"]
        assert again["certainty"] == restored_stats["certainty"]
