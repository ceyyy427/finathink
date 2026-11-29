"""Carry an actual downloaded file between independent loopback workspaces."""

import json

import pytest

from finahinking.local_app import LocalAppConfig
from finahinking.research.lab_notebook import canonical, recent_experiments
from tests.p7_5.test_phase4_browser import browser, observed_page
from tests.p7_5.test_phase5_browser import http_app, serve
from tests.research.test_casebook import BASE, make_lineage

__all__ = ['browser', 'http_app', 'observed_page']


@pytest.mark.parametrize('observed_page', [{'java_script_enabled': True}, {'java_script_enabled': False}],
                         ids=['local-file', 'text-fallback'], indirect=True)
def test_native_download_verify_before_restore_at_phone_width(http_app, observed_page, tmp_path):
    owner, source = http_app
    _, refs = make_lineage(owner)
    page, artifacts, _ = observed_page
    page.set_viewport_size({'width': 375, 'height': 812})
    assert page.goto(source + BASE, wait_until='networkidle').ok
    for kind in ('forward', 'diversification'):
        check = page.locator(f'input[name=ref][value="{refs[kind]}"]')
        check.press('Space')
        assert check.is_checked()
    page.get_by_role('button', name='预览导出范围').press('Enter')
    assert page.get_by_role('heading', name='核对将带走的内容').is_visible()
    assert page.get_by_role('table', name='随包带走的全部标的与日期').locator('tbody tr').count() == 2
    assert page.get_by_text('2 份所选实验、3 份必要上游', exact=False).is_visible()
    consent = page.locator('[name=include_snapshot]')
    assert not consent.is_checked() and not consent.evaluate('e => e.checkValidity()')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    consent.press('Space')
    with page.expect_download() as transfer:
        page.get_by_role('button', name='下载研究包 JSON').press('Enter')
    assert transfer.value.suggested_filename.endswith('.json')
    downloaded = tmp_path / 'whole-case.json'
    transfer.value.save_as(downloaded)
    data = downloaded.read_text(encoding='utf-8')
    package = json.loads(data)
    api_export = page.request.post(source + '/api' + BASE + '/export', data={
        'refs': [refs['forward'], refs['diversification']], 'include_snapshot': True, '_csrf': owner.csrf_token})
    assert api_export.ok and api_export.headers['content-type'] == 'application/json'
    assert api_export.body() == canonical(package).encode('utf-8') == downloaded.read_bytes()
    assert len(package['experiments']) == 5 and package['snapshot']['provenance']['source_declaration'] == '本人获授权的股票与 ETF 收盘行情'

    recipient_config = LocalAppConfig(db_path=str(tmp_path / 'other' / 'workspace.sqlite'), offline=True)
    with serve(recipient_config) as (recipient, target):
        assert page.goto(target + BASE, wait_until='networkidle').ok
        picker = page.get_by_label('选择本机研究包')
        if picker.is_visible():
            picker.set_input_files(downloaded)
            page.get_by_text('已载入文件，可以独立复核。').wait_for()
            assert page.get_by_role('button', name='独立复核研究包').evaluate('e => e === document.activeElement')
        else:
            page.get_by_label('研究包 JSON').fill(data)
        page.get_by_role('button', name='独立复核研究包').press('Enter')
        assert page.get_by_role('heading', name='独立复核一致').is_visible()
        assert page.locator('#case-receipt h3').count() == 5
        fingerprints = page.get_by_role('table', name='SHA-256 内容校验')
        assert fingerprints.locator('thead th').all_inner_texts() == ['对象', '文件声明指纹', '实际内容指纹']
        assert fingerprints.locator('tbody code').all_inner_texts() == [
            package['package_sha256'], package['package_sha256'], package['snapshot']['fingerprint'], package['snapshot']['fingerprint']]
        assert fingerprints.locator('tr > :first-child').evaluate_all('''cells => cells.every(cell => {
          const range = document.createRange(); range.selectNodeContents(cell);
          return new Set([...range.getClientRects()].map(rect => Math.round(rect.top))).size === 1;
        })''')
        fingerprints.screenshot(path=str(artifacts / 'case-digests-375.png'))
        assert recent_experiments(recipient) == ([], False)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.get_by_role('button', name='确认导入已复核的 5 份实验').press('Enter')
        assert page.get_by_role('heading', name='研究包已导入').is_visible()
        assert {r['experiment_ref'] for r in recent_experiments(recipient)[0]} == set(refs.values())
