"""Run the return-evidence journey against the loopback server and standalone report."""

import csv
import io
import json
import os
import re
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from finahinking.research.return_evidence_page import API, BASE
from tests.p7_5.test_phase5_browser import http_app

__all__ = ["http_app"]


@pytest.fixture(scope="module", params=("chromium", "webkit"))
def engine(request):
    required = os.environ.get("FINATHINK_REQUIRE_BROWSER") == "1"
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        if required:
            pytest.fail("Playwright is required for the browser gate.")
        pytest.skip("Playwright is not installed")
    with sync_playwright() as playwright:
        try:
            browser = getattr(playwright, request.param).launch(headless=True)
        except Error as error:
            if required:
                pytest.fail(f"Unable to launch required {request.param}: {error}")
            pytest.skip(f"{request.param} unavailable")
        try:
            yield request.param, browser
        finally:
            browser.close()


def test_sample_open_download_independently_verify_and_read_offline(engine, http_app, tmp_path):
    name, browser = engine
    app, base = http_app
    mobile = name == "webkit"
    viewport = {"width": 390, "height": 844} if mobile else {"width": 1440, "height": 900}
    artifacts = Path(os.environ.get("FINATHINK_BROWSER_ARTIFACT_DIR", tmp_path)) / "return-evidence"
    artifacts.mkdir(parents=True, exist_ok=True)
    context = browser.new_context(viewport=viewport, device_scale_factor=1, accept_downloads=True)
    errors = []
    try:
        page = context.new_page()
        page.on("pageerror", lambda err: errors.append(str(err)))
        assert page.goto(base + BASE).ok
        assert all(page.locator("#" + anchor).count() == 1 for anchor in ("uncertainty", "attribution", "tail"))
        page.get_by_role("button", name="运行收益证据实验").press("Enter")
        page.get_by_role("heading", name="研究结果", exact=True).wait_for()
        assert urlsplit(page.url).fragment == "return-results"
        ref = parse_qs(urlsplit(page.url).query)["ref"][0]
        item = page.request.get(f"{base}{API}?ref={ref}").json()
        assert item["results"]["uncertainty"]["metrics"]["paired_observations"] == 300
        assert page.get_by_role("navigation", name="结果章节").get_by_role("link").count() == 3
        assert page.locator("#uncertainty .ret-band").count() == 2
        assert page.locator("#attribution tbody tr").count() == 6
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#return-results").evaluate("el => el.scrollIntoView({block:'start'})")
        shot = "webkit-mobile-results.png" if mobile else "chromium-desktop-results.png"
        page.screenshot(path=str(artifacts / shot))
        page.get_by_role("navigation", name="结果章节").get_by_role("link", name="尾部风险回测").click()
        risk = item["results"]["tail"]["metrics"]
        page.get_by_text(f"查看 {risk['forecast_count']} 期预测与实际损失", exact=True).click()
        table = page.get_by_role("table", name="逐期预测（最近在前）")
        assert table.locator("tbody tr").count() == risk["forecast_count"]
        assert table.locator("tbody tr").first.locator("td").first.inner_text() == item["results"]["tail"]["rows"][-1]["date"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

        with page.expect_download() as json_download:
            page.get_by_role("link", name="下载完整证据 JSON").click()
        json_path = tmp_path / "portable.json"
        json_download.value.save_as(json_path)
        assert json.loads(json_path.read_bytes()) == item
        with page.expect_download() as html_download:
            page.get_by_role("link", name="下载离线报告 HTML").click()
        offline_path = tmp_path / "returns.html"
        html_download.value.save_as(offline_path)
        assert app.csrf_token not in offline_path.read_text(encoding="utf-8")

        page.get_by_text("独立复核已导出的 JSON", exact=True).click()
        picker = page.get_by_label("选择证据 JSON 文件")
        picker.wait_for(state="visible")
        picker.set_input_files(json_path)
        page.get_by_text("已载入 portable.json。", exact=True).wait_for()
        page.get_by_role("button", name="重新计算并核对").press("Enter")
        page.get_by_role("heading", name="复核一致").wait_for()
        assert "发现 0 项差异" in page.locator("#return-verification").inner_text()

        offline = context.new_page()
        requested = []
        offline.on("request", lambda request: requested.append(request.url))
        # WebKit's offline switch also blocks native file URLs. Deny all network access
        # at the next page boundary while permitting the actual downloaded HTML file.
        offline.route(re.compile(r"^https?://"), lambda route: route.abort("internetdisconnected"))
        offline.goto(offline_path.as_uri())
        assert offline.get_by_role("heading", name="收益证据报告").is_visible()
        assert offline.locator("script, form, [src], link[rel=stylesheet]").count() == 0
        assert not any(s.startswith(("http:", "https:")) for s in requested)
        assert offline.evaluate("document.documentElement.scrollWidth <= innerWidth")
        if mobile:
            offline.screenshot(path=str(artifacts / "webkit-mobile-offline.png"))
        assert not errors, errors
    finally:
        context.close()


def test_pasted_returns_error_recovery_and_verification_with_javascript_disabled(engine, http_app):
    _, browser = engine
    _, base = http_app
    context = browser.new_context(java_script_enabled=False, viewport={"width": 390, "height": 844})
    try:
        page = context.new_page()
        page.goto(base + BASE)
        page.get_by_role("link", name="自己的收益表", exact=True).click()
        target = page.get_by_label("收益表 CSV 正文")
        invalid = "date,portfolio,benchmark\n2024-01,1,0\n2024-01,2,0\n"
        target.fill(invalid)
        page.get_by_role("button", name="运行收益证据实验").press("Enter")
        page.get_by_role("alert").wait_for()
        assert target.input_value() == invalid
        assert not page.get_by_label("选择本地收益 CSV").is_visible()

        text = page.request.get(base + API + "/example").text()
        target.fill(text)
        page.get_by_label("收益表名称（可选）").fill("组合 <B> & 同期基准")
        page.get_by_role("button", name="运行收益证据实验").press("Enter")
        page.get_by_role("heading", name="组合 <B> & 同期基准").wait_for()
        ref = parse_qs(urlsplit(page.url).query)["ref"][0]
        raw = page.request.get(f"{base}{API}?ref={ref}").text()
        page.get_by_text("独立复核已导出的 JSON", exact=True).click()
        page.get_by_label("证据 JSON 正文").fill(raw)
        page.get_by_role("button", name="重新计算并核对").press("Enter")
        page.get_by_role("heading", name="复核一致").wait_for(state="visible")
        page.get_by_role("button", name="复核并保存到此工作区").press("Enter")
        page.get_by_role("heading", name="研究结果", exact=True).wait_for()
        assert parse_qs(urlsplit(page.url).query)["ref"] == [ref]
        page.get_by_text("用同一份收益调整方法", exact=True).click()
        rerun = page.get_by_role("form", name="对冻结收益重新估计")
        rerun.get_by_label("HAC 最大滞后（期）").fill("0")
        rerun.get_by_role("button", name="按新参数复算").press("Enter")
        page.wait_for_url(lambda url: urlsplit(url).path == BASE and
                          parse_qs(urlsplit(url).query).get("ref") not in (None, [ref]))
        page.get_by_role("heading", name="研究结果", exact=True).wait_for()
        updated = parse_qs(urlsplit(page.url).query)["ref"][0]
        assert updated != ref
        changed = page.request.get(f"{base}{API}?ref={updated}").json()
        assert changed["provenance"]["parent_study_ref"] == ref
        assert changed["inputs"]["rows"] == json.loads(raw)["inputs"]["rows"]
        assert changed["results"]["uncertainty"]["metrics"]["hac_lags"] == 0
    finally:
        context.close()


def test_french_factor_zip_is_read_locally_and_alignment_is_visible(engine, http_app):
    _, browser = engine
    _, base = http_app
    context = browser.new_context()
    try:
        page = context.new_page()
        page.goto(base + BASE + "?source=table")
        sample = list(csv.DictReader(io.StringIO(page.request.get(base + API + "/example").text())))[:60]
        returns = io.StringIO()
        writer = csv.DictWriter(returns, ("date", "portfolio", "benchmark"), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sample)
        return_picker = page.get_by_label("选择本地收益 CSV")
        return_picker.wait_for(state="visible")
        return_picker.set_input_files({
            "name": "returns.csv", "mimeType": "text/csv", "buffer": returns.getvalue().encode(),
        })
        page.get_by_text("已读取 returns.csv，可以运行实验。", exact=True).wait_for()
        original = ["Monthly demonstration data", ",Mkt-RF,SMB,HML,RF"]
        original += [",".join((r["date"].replace("-", ""), *(r[k] for k in ("mkt_rf", "smb", "hml", "rf"))))
                     for r in sample[:-1]]
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zipped:
            zipped.writestr("factors.csv", "\n".join(original) + "\n")
        page.get_by_text("加入月度因子原表", exact=True).click()
        picker = page.get_by_label("选择一份因子 ZIP 或 CSV")
        picker.wait_for(state="visible")
        contents = {"name": "factors.zip", "mimeType": "application/zip", "buffer": archive.getvalue()}
        picker.set_input_files(contents)
        page.get_by_text("已载入 factors.zip。", exact=True).wait_for()
        page.get_by_role("button", name="撤回因子文件").press("Enter")
        assert picker.input_value() == "" and page.locator("[name=factor_file]").input_value() == ""
        picker.set_input_files(contents)
        page.get_by_text("已载入 factors.zip。", exact=True).wait_for()
        page.get_by_text("调整研究期间和方法", exact=True).click()
        page.get_by_label("收益计价币种（可选）").fill("CNY")
        page.get_by_role("button", name="运行收益证据实验").press("Enter")
        page.get_by_role("alert").wait_for()
        assert "美元" in page.get_by_role("alert").inner_text()
        assert page.locator("[name=factor_file]").input_value()
        assert page.get_by_label("收益计价币种（可选）").input_value() == "CNY"
        page.get_by_label("收益计价币种（可选）").fill("")
        page.get_by_role("button", name="运行收益证据实验").press("Enter")
        page.get_by_role("heading", name="研究结果", exact=True).wait_for()
        assert "59 期匹配，1 期缺少匹配" in page.locator("#return-results").inner_text()
        assert "假设组合收益也以美元计价" in page.locator("#return-results").inner_text()
        ref = parse_qs(urlsplit(page.url).query)["ref"][0]
        out = page.request.get(f"{base}{API}?ref={ref}").json()
        assert out["results"]["attribution"]["model"] == "ff3"
        assert out["results"]["attribution"]["metrics"]["n_obs"] == 59
        assert out["results"]["uncertainty"]["metrics"]["paired_observations"] == 60
    finally:
        context.close()


def test_saved_source_uses_records_and_keeps_the_handoff_without_javascript(engine, http_app):
    _, browser = engine
    _, base = http_app
    context = browser.new_context(java_script_enabled=False)
    try:
        page = context.new_page()
        page.goto(base + BASE + "?source=practice")
        assert page.get_by_role("link", name="打开动量实作").is_visible()
        assert page.get_by_role("button", name="运行收益证据实验").count() == 0
        page.get_by_role("link", name="打开动量实作").click()
        page.get_by_role("button", name="用合成样例演算").press("Enter")
        page.get_by_role("link", name="检验赢家组合的收益与风险").click()
        page.get_by_text("已带入动量实作记录", exact=False).wait_for(state="visible")
        ref = page.locator("[name=practice_ref]").get_attribute("value")
        assert len(ref) == 64
        assert page.locator("[name=practice_ref]").get_attribute("type") == "hidden"
        page.goto(base + BASE + "?source=practice")
        assert page.get_by_label("已保存的动量实作").input_value() == ref
        page.get_by_role("button", name="运行收益证据实验").press("Enter")
        page.get_by_role("heading", name="研究结果", exact=True).wait_for()
        assert "赢家组合相对输家组合" in page.locator("#return-results").inner_text()
        assert page.get_by_role("link", name="置信区间的定义").is_visible()
    finally:
        context.close()
