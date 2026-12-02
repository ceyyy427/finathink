"""Exercise the native forms, extension, bridge, and downloaded evidence on both engines."""

import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from finahinking.research.selection_page import API, BASE
from tests.browser.test_return_evidence_browser import engine
from tests.p7_5.test_phase5_browser import http_app

__all__ = ["engine", "http_app"]


def test_freeze_extend_and_open_offline_report(engine, http_app, tmp_path):
    browser_name, browser = engine
    _, host = http_app
    mobile = browser_name == "webkit"
    context = browser.new_context(viewport={"width": 390 if mobile else 1440, "height": 844 if mobile else 900},
                                  color_scheme="dark" if mobile else "light", reduced_motion="reduce", accept_downloads=True)
    screenshots = Path(os.environ.get("FINATHINK_BROWSER_ARTIFACT_DIR", tmp_path)) / "strategy-selection"
    screenshots.mkdir(exist_ok=True, parents=True)
    try:
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(host + "/research/capabilities?q=Holm")
        page.get_by_role("link", name="试过多个策略，第一名的优势还有多强？").click()
        page.get_by_role("button", name="比较并冻结入选方案").press("Enter")
        page.get_by_text("冻结选择 · 趋势", exact=True).wait_for()
        assert urlsplit(page.url).fragment == "selection-results"
        assert page.get_by_role("table", name="训练期全部候选").locator("tbody tr").count() == 3
        assert "0.087" in page.locator("#family").inner_text()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#selection-results").evaluate("el => el.scrollIntoView({block:'start'})")
        page.screenshot(path=str(screenshots / f"{browser_name}-results.png"))
        with page.expect_download() as html:
            page.get_by_role("link", name="下载离线报告 HTML").click()
        local = tmp_path / "selection-report.html"
        html.value.save_as(local)

        with page.expect_download() as out:
            page.get_by_role("link", name="下载冻结证据 JSON").click()
        portable = tmp_path / "selection.json"
        out.value.save_as(portable)
        original = json.loads(portable.read_text(encoding="utf-8"))
        page.get_by_text("追加后续收益", exact=True).click()
        page.get_by_label("后续收益 CSV 正文").fill("日期,基准,均衡,趋势,防守\n2020-01,1,0,2,3")
        page.get_by_role("button", name="固定原选择并追加").press("Enter")
        page.get_by_text(re.compile("已追加 1 次")).wait_for()
        ref = parse_qs(urlsplit(page.url).query)["ref"][0]
        later = page.request.get(f"{host}{API}?ref={ref}").json()
        assert later["results"]["training"] == original["results"]["training"]
        assert later["results"]["holdout"]["periods"] == 25
        page.get_by_role("link", name="用入选方案的留出期继续研究收益与风险").click()
        page.get_by_role("button", name="运行收益证据实验").press("Enter")
        page.get_by_role("heading", name="入选方案 · 趋势的留出期").wait_for()

        page.goto(host + BASE)
        page.get_by_text("复核导出档案", exact=True).click()
        picker = page.get_by_label("选择冻结证据 JSON 文件")
        picker.wait_for(state="visible")
        picker.set_input_files(portable)
        page.get_by_text("已载入 selection.json。", exact=True).wait_for()
        page.get_by_role("button", name="重新计算并核对").press("Enter")
        page.get_by_role("heading", name="复核一致").wait_for(state="visible")

        offline = context.new_page()
        offline.route(re.compile(r"^https?://"), lambda route: route.abort())
        offline.goto(local.as_uri())
        assert offline.get_by_role("heading", name="候选策略比较报告").is_visible()
        assert offline.get_by_text("冻结选择 · 趋势", exact=True).is_visible()
        offline.get_by_text("查阅原表与统计方法", exact=True).click()
        assert offline.get_by_role("link", name="整组比较 · White（2000）").is_visible()
        assert offline.locator("script,form,[src],link[rel=stylesheet]").count() == 0
        assert offline.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert not errors
    finally:
        context.close()


def test_fileless_accessible_recovery_without_javascript(engine, http_app):
    _, browser = engine
    _, host = http_app
    context = browser.new_context(java_script_enabled=False, viewport={"width": 375, "height": 812})
    try:
        p = context.new_page()
        p.goto(host + BASE + "?source=table")
        bad = "日期,基准,策略甲\n2025-01,1,2"
        p.get_by_label("候选收益 CSV 正文").fill(bad)
        p.get_by_role("button", name="比较并冻结入选方案").press("Enter")
        assert "2 至 20" in p.get_by_role("alert").inner_text()
        assert p.get_by_label("候选收益 CSV 正文").input_value() == bad
        p.get_by_label("候选收益 CSV 正文").fill(p.request.get(host + API + "/example").text())
        p.get_by_role("button", name="比较并冻结入选方案").press("Enter")
        p.get_by_text("冻结选择 · 趋势", exact=True).wait_for(state="visible")
    finally:
        context.close()


def test_upload_two_original_format_archives_from_knowledge_entry(engine, http_app, tmp_path):
    """Exercise two real file pickers with tiny synthetic French-format originals."""
    from zipfile import ZipFile

    from finahinking.research.selection_inputs import INDUSTRIES

    _, browser = engine
    _, host = http_app
    header = "This file was created using the 202609 CRSP database.\n"
    industries = [header, "Average Value Weighted Returns -- Monthly", "," + ",".join(INDUSTRIES)]
    market = [header, ",Mkt-RF,SMB,HML,RF"]
    for i in range(60):
        month = f"{2010 + i // 12}{i % 12 + 1:02}"
        industries.append(",".join([month, *(str((j * 7 + i * 3) % 17 / 5) for j in range(10))]))
        market.append(f"{month},.3,0,0,.1")
    context = browser.new_context(accept_downloads=True)
    try:
        p = context.new_page()
        p.goto(host + "/knowledge/items/overfitting")
        p.get_by_role("link", name="用全部候选检验挑选第一名的影响").click()
        p.get_by_role("link", name="美国十行业原表").click()
        for key, field, lines in (("industry", "行业原表", industries), ("market", "市场因子原表", market)):
            file = tmp_path / f"{key}.zip"
            with ZipFile(file, "w") as z:
                z.writestr(key + ".csv", "\n".join(lines) + "\n\n")
            picker = p.get_by_label(f"选择{field}文件")
            picker.wait_for(state="visible")
            picker.set_input_files(file)
            p.get_by_text(f"已载入 {key}.zip。", exact=True).wait_for()
        p.get_by_role("button", name="比较并冻结入选方案").click()
        p.get_by_role("heading", name="美国十行业组合与市场基准").wait_for()
        assert p.get_by_role("table", name="训练期全部候选").locator("tbody tr").count() == 10
        ref = parse_qs(urlsplit(p.url).query)["ref"][0]
        study = p.request.get(host + API + "?ref=" + ref).json()
        assert study["provenance"]["vintages"] == {"industry": "202609", "market": "202609"}
        assert study["results"]["training"]["periods"] == 48 and study["results"]["holdout"]["periods"] == 12
    finally:
        context.close()
