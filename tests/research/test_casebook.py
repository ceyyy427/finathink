"""Casebooks cross workspace boundaries as explicit, independently replayed user data."""

import json
import sqlite3
from contextlib import ExitStack, closing
from copy import deepcopy
from dataclasses import replace

import pytest

from finahinking.data.local_price_file import price_snapshot
from finahinking.local_app import LocalAppConfig, LocalApplication
from finahinking.research import casebook_format
from finahinking.research import lab_notebook as notebook
from finahinking.research.lab_inputs import format_example

BASE = '/research/casebook'
API = '/api' + BASE


@pytest.fixture
def apps(tmp_path):
    with ExitStack() as stack:
        def workspace(directory, principal='owner', session='desk'):
            root = tmp_path / directory
            root.mkdir(exist_ok=True)
            config = LocalAppConfig(db_path=str(root / 'workspace.sqlite3'), offline=True,
                                    principal_id=principal, session_id=session)
            return stack.enter_context(closing(LocalApplication(config)))
        yield workspace


def make_lineage(app):
    doc = format_example()
    doc['source_declaration'] = '本人获授权的股票与 ETF 收盘行情'
    snapshot = price_snapshot(doc, multi=True)
    app.research_service.snapshots.save(snapshot)
    base = {'snapshot_ref': snapshot.fingerprint, 'as_of': snapshot.as_of.isoformat()}
    holding = {'instrument': 'EQ-A', 'weight_pct': 64}
    position = {**base, 'holdings': [holding], 'cash_pct': 36}
    refs = {}
    cases = [('screen', {**base, 'lookback': 2}, None),
             ('forward', {**base, 'lookback': 2, 'period_count': 2, 'spacing_days': 1, 'holding_periods': 1}, 'screen'),
             ('stress', {**position, 'holdings': [{**holding, 'shock_pct': -9}], 'loss_budget_pct': 8}, 'screen'),
             ('benchmark', {**position, 'benchmark': 'ETF-A'}, 'stress'),
             ('diversification', position, 'benchmark')]
    for kind, raw, parent in cases:
        inputs, result = notebook.evaluate_result(kind, snapshot, raw)
        record = notebook.record_experiment(app, kind, inputs, result, source_ref=refs.get(parent))
        refs[kind] = record['experiment_ref']
    return snapshot, refs


def _post(app, action, **body):
    return app.route('POST', API + '/' + action, body={**body, '_csrf': app.csrf_token})


def _export(app, refs):
    status, media, package = _post(app, 'export', refs=refs, include_snapshot=True)
    assert status == 200 and media == 'application/json', package
    return package


def _package_hash(package):
    return notebook.digest({k: v for k, v in package.items() if k != 'package_sha256'})


def _record_hash(item):
    return notebook.digest({k: v for k, v in item.items() if k != 'experiment_ref'})


def _rebind_leaf(package, item):
    old = item['experiment_ref']
    item['experiment_ref'] = _record_hash(item)
    package['selected_refs'] = [item['experiment_ref'] if ref == old else ref for ref in package['selected_refs']]
    package['package_sha256'] = _package_hash(package)


def _state(app):
    return {str(path.relative_to(app.artifact_root)): path.stat().st_mtime_ns for path in app.artifact_root.rglob('*')}


def test_whole_snapshot_but_only_scope_local_transitive_experiments_and_clean_replay(apps):
    owner, clean = apps('source'), apps('clean')
    snapshot, refs = make_lineage(owner)
    selected = [refs['forward'], refs['diversification']]
    package = _export(owner, selected)
    assert package == _export(owner, list(reversed(selected)))
    assert package['snapshot'] == snapshot.to_dict()
    assert {r['experiment_ref'] for r in package['experiments']} == set(refs.values())
    assert package['package_sha256'] == _package_hash(package)
    original = _state(clean)
    assert clean.route('GET', BASE)[0] == 200
    assert clean.route('GET', BASE + '?ref=' + refs['forward'])[0] == 404
    assert _state(clean) == original and clean._research_application is None
    status, _, receipt = _post(clean, 'verify', package=package)
    assert status == 200 and receipt['status'] == 'MATCH'
    assert _state(clean) == original and clean._research_application is None
    for row in receipt['experiments']:
        assert row['status'] == 'MATCH' and row['record_sha256'] == row['experiment_ref']
        assert row['archived_sha256'] == row['recomputed_sha256']
        assert row['differences'] == {'count': 0, 'items': [], 'truncated': False}
    status, _, restored = _post(clean, 'restore', package=package)
    assert status == 200 and set(restored['restored_refs']) == set(refs.values())
    assert clean._research_application is None
    for kind, ref in refs.items():
        record = notebook.get_experiment(clean, ref)
        assert record == notebook.get_experiment(owner, ref) and record['kind'] == kind
        assert notebook.replay(clean, ref)['recomputed_sha256'] == notebook.digest(record['result'])
    history = notebook.recent_experiments(clean)
    assert _post(clean, 'restore', package=package)[2] == restored
    assert notebook.recent_experiments(clean) == history
    assert _export(clean, selected) == package
    assert notebook.recent_experiments(apps('clean', session='other-desk')) == ([], False)


def test_single_leaf_closure_preview_and_consent_are_account_and_session_bound(apps):
    owner = apps('shared')
    _, refs = make_lineage(owner)
    leaf = refs['benchmark']
    status, _, preview = owner.route('GET', BASE + '?ref=' + leaf)
    assert status == 200
    for disclosure in ('1 份所选实验、2 份必要上游', '8 条观测', '本人获授权的股票与 ETF 收盘行情',
                       '现金 36%', 'EQ-A 64%', '2026-04-06', '2026-04-09', '我确认导出'):
        assert disclosure in preview
    package = _export(owner, [leaf])
    assert [item['kind'] for item in package['experiments']] == ['screen', 'stress', 'benchmark']
    assert not any(refs[k] in notebook.canonical(package) for k in ('forward', 'diversification'))
    for consent in (False, 1, 'true', None):
        assert _post(owner, 'export', refs=[leaf], include_snapshot=consent)[0] == 422
    for path in (BASE, API + '/export', API + '/verify', API + '/restore'):
        assert owner.route('POST', path, body={})[0] == 403
    assert owner.route('GET', API + '/restore')[0] == 405
    for outsider in (apps('shared', principal='second'), apps('shared', session='second')):
        assert leaf not in outsider.route('GET', BASE)[2]
        assert outsider.route('GET', BASE + '?ref=' + leaf)[0] == 404
        assert _post(outsider, 'export', refs=[leaf], include_snapshot=True)[0] == 404
    second_snapshot = replace(owner.research_service.snapshots.load(package['snapshot']['fingerprint']), dataset_id='different')
    owner.research_service.snapshots.save(second_snapshot)
    inputs, result = notebook.evaluate_result('screen', second_snapshot, {'lookback': 2})
    other = notebook.record_experiment(owner, 'screen', inputs, result)['experiment_ref']
    assert _post(owner, 'export', refs=[other, leaf], include_snapshot=True)[0] == 422


@pytest.mark.parametrize('repair_hashes', [False, True])
def test_hand_edited_result_shows_actual_hash_and_field_even_if_outside_digests_replaced(apps, repair_hashes):
    owner, recipient = apps('source'), apps('unopened')
    _, refs = make_lineage(owner)
    package = _export(owner, [refs['benchmark']])
    leaf = package['experiments'][-1]
    actual_result = deepcopy(leaf['result'])
    leaf['result']['summary']['portfolio_mean_pct'] += 7
    if repair_hashes:
        _rebind_leaf(package, leaf)
    original = _state(recipient)
    status, _, receipt = _post(recipient, 'verify', package=package)
    assert status == 200 and receipt['status'] == 'DIFFERENT'
    assert (receipt['package_sha256'] == receipt['recomputed_package_sha256']) is repair_hashes
    assert [r['status'] for r in receipt['experiments']] == ['MATCH', 'MATCH', 'DIFFERENT']
    row = receipt['experiments'][-1]
    assert row['archived_sha256'] == notebook.digest(leaf['result'])
    assert row['recomputed_sha256'] == notebook.digest(actual_result)
    assert row['differences']['items'][0]['field'] == ['summary', 'portfolio_mean_pct']
    assert row['differences']['items'][0]['delta'] == -7
    status, _, failed = _post(recipient, 'restore', package=package)
    assert status == 409 and 'restored_refs' not in failed and _state(recipient) == original


def test_changed_snapshot_is_actually_recomputed_and_no_result_or_snapshot_is_imported(apps):
    owner, other = apps('source'), apps('target')
    _, refs = make_lineage(owner)
    package = _export(owner, [refs['screen']])
    quote = package['snapshot']['observations'][1]
    quote['open'] = quote['close'] = quote['high'] = 375.0
    original = _state(other)
    status, _, receipt = _post(other, 'verify', package=package)
    assert status == 200 and receipt['snapshot_ref'] != receipt['recomputed_snapshot_ref']
    assert receipt['experiments'][0]['status'] == 'DIFFERENT'
    assert receipt['experiments'][0]['archived_sha256'] != receipt['experiments'][0]['recomputed_sha256']
    assert _post(other, 'restore', package=package)[0] == 409
    assert _state(other) == original


@pytest.mark.parametrize('tamper', ['missing_source', 'extra', 'wrong_parent_kind', 'duplicate_record', 'noncanonical',
                                    'wrong_snapshot', 'executable', 'private_path', 'secret', 'unknown_metadata', 'wrapper', 'not_unique_refs'])
def test_schema_lineage_private_material_and_canonical_input_fail_without_writes(apps, tamper):
    owner, other = apps('source'), apps('target')
    _, refs = make_lineage(owner)
    package = _export(owner, [refs['benchmark']])
    leaf = package['experiments'][-1]
    if tamper == 'missing_source':
        package['experiments'].pop(0)
    elif tamper == 'extra':
        package['experiments'].append(notebook.get_experiment(owner, refs['forward']))
    elif tamper == 'wrong_parent_kind':
        leaf['source_ref'] = refs['screen']
    elif tamper == 'duplicate_record':
        package['experiments'].append(deepcopy(leaf))
    elif tamper == 'noncanonical':
        leaf['inputs']['cash_pct'] = int(leaf['inputs']['cash_pct'])
    elif tamper == 'wrong_snapshot':
        leaf['inputs']['snapshot_ref'] = 'b' * 64
    elif tamper == 'executable':
        leaf['result']['script'] = 'print(3)'
    elif tamper == 'private_path':
        package['snapshot']['observations'][0]['source'] = 'source=/Users/researcher/private-file'
    elif tamper == 'secret':
        package['snapshot']['provenance']['source_declaration'] = 'Bearer test-secret-value'
    elif tamper == 'unknown_metadata':
        package['snapshot']['provenance']['notes'] = 'other account'
    elif tamper == 'wrapper':
        package['restored_refs'] = [refs['forward']]
    else:
        package['selected_refs'] *= 2
    original = _state(other)
    assert _post(other, 'verify', package=package)[0] == 422
    assert _post(other, 'restore', package=package)[0] == 422
    assert _state(other) == original


def test_failing_local_admission_rolls_back_earlier_archives(apps):
    owner, recipient = apps('source'), apps('target')
    _, refs = make_lineage(owner)
    package = _export(owner, [refs['diversification']])
    # An existing corrupted destination row can be found only after checking earlier ancestors.
    _, to_corrupt = make_lineage(recipient)
    with closing(sqlite3.connect(recipient.artifact_root / 'research-experiments.sqlite3')) as conn, conn:
        conn.execute('DELETE FROM experiments WHERE ref != ?', (to_corrupt['diversification'],))
        conn.execute("UPDATE experiments SET payload='{}'")
    old_history = notebook.recent_experiments(recipient)
    assert _post(recipient, 'verify', package=package)[2]['status'] == 'MATCH'
    assert _post(recipient, 'restore', package=package)[0] == 422
    assert notebook.recent_experiments(recipient) == old_history


def test_object_limits_and_native_json_duplicate_keys(apps, monkeypatch):
    owner, other = apps('source'), apps('target')
    _, refs = make_lineage(owner)
    package = _export(owner, [refs['screen']])
    original = _state(other)
    for field, replacement in [('experiments', package['experiments'] * 13), ('selected_refs', ['a' * 64] * 13)]:
        assert _post(other, 'verify', package={**package, field: replacement})[0] == 422
    raw = notebook.canonical(package).replace('"version":1', '"version":1,"version":1', 1)
    status, _, message = other.route('POST', BASE, body={'_csrf': other.csrf_token, 'action': 'verify', 'package': raw})
    assert status == 422 and '重复字段' in message
    for name in ('MAX_RECORD_BYTES', 'MAX_PACKAGE_BYTES'):
        with monkeypatch.context() as patch:
            patch.setattr('finahinking.research.casebook.' + name, 100)
            assert _post(other, 'verify', package=package)[0] == 422
    monkeypatch.setattr(casebook_format, 'MAX_SNAPSHOT_BYTES', 100)
    assert _post(other, 'verify', package=package)[0] == 422 and _state(other) == original
    assert json.loads(notebook.canonical(package)) == package


def test_native_export_and_restore_are_bound_to_exact_reviewed_content(apps):
    owner, clean = apps('source'), apps('clean')
    _, refs = make_lineage(owner)
    first = _export(owner, [refs['forward']])
    second = _export(owner, [refs['diversification']])
    native = {'_csrf': owner.csrf_token, 'refs': refs['forward'], 'action': 'export', 'include_snapshot': 'true'}
    assert owner.route('POST', BASE, body=native)[0] == 422
    assert owner.route('POST', BASE, body={**native, 'preview_sha256': second['package_sha256']})[0] == 409
    status, mime, raw = owner.route('POST', BASE, body={**native, 'preview_sha256': first['package_sha256']})
    assert (status, mime, raw) == (200, 'application/vnd.finathink.case+json', notebook.canonical(first))
    original = _state(clean)
    save = {'_csrf': clean.csrf_token, 'action': 'restore', 'package': notebook.canonical(second)}
    assert clean.route('POST', BASE, body=save)[0] == 422
    status, _, page = clean.route('POST', BASE, body={**save, 'reviewed_sha256': first['package_sha256']})
    assert status == 409 and '上次复核不同' in page and _state(clean) == original


def test_busy_destination_does_not_publish_the_incoming_snapshot(apps, monkeypatch):
    owner, other = apps('source'), apps('destination')
    source, refs = make_lineage(owner)
    package = _export(owner, [refs['screen']])
    different = replace(source, dataset_id='pre-existing-destination')
    inputs, result = notebook.evaluate_result('screen', different, {'snapshot_ref': different.fingerprint})
    notebook.record_experiment(other, 'screen', inputs, result)
    db = other.artifact_root / 'research-experiments.sqlite3'
    connect = sqlite3.connect
    with closing(connect(db)) as reader:
        reader.execute('BEGIN')
        reader.execute('SELECT count(*) FROM experiments').fetchone()
        def quick_connect(path, *args, **kwargs):
            return connect(path, *args, **{**kwargs, 'timeout': 0.05})
        monkeypatch.setattr(sqlite3, 'connect', quick_connect)
        assert _post(other, 'restore', package=package)[0] == 503
        assert not (other.artifact_root / 'snapshots' / (source.fingerprint + '.json')).exists()
    assert _post(other, 'restore', package=package)[0] == 200
