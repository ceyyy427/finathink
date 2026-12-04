"""Exercise the same drawable paths, records and controls in the app and offline."""

import json
import os
import re
from pathlib import Path

from finahinking.research.drawdown_page import API
from tests.browser.test_return_evidence_browser import engine
from tests.p7_5.test_phase5_browser import http_app

__all__ = ["engine", "http_app"]


def test_path_selection_downloads_and_independent_check(engine, http_app, tmp_path):
    name, browser = engine
    _, host = http_app
    mobile = name == "webkit"
    context = browser.new_context(viewport={"width": 390 if mobile else 1440, "height": 844 if mobile else 900},
                                  color_scheme="dark" if mobile else "light", reduced_motion="reduce", accept_downloads=True)
    images = Path(os.environ.get("FINATHINK_BROWSER_ARTIFACT_DIR", tmp_path)) / "drawdown-recovery"
    images.mkdir(parents=True, exist_ok=True)
    try:
        p = context.new_page()
        p.goto(host + "/research/capabilities?q=前高")
        p.get_by_role("link", name="亏得最深的一段，花了多久回到前高？").press("Enter")
        p.get_by_role("heading", name="模拟组合的回撤").wait_for()
        portfolio = p.get_by_role("radio", name="组合", exact=True)
        assert portfolio.is_checked()
        portfolio.focus()
        portfolio.press("ArrowRight")
        p.get_by_role("heading", name="模拟基准的回撤").wait_for()
        p.get_by_role("radio", name="基准", exact=True).press("ArrowRight")
        p.get_by_role("heading", name="相对财富的回撤").wait_for()
        assert p.get_by_role("radio", name="相对财富").is_checked()
        p.get_by_role("region", name="相对财富的回撤").get_by_text("查看每次回撤与恢复", exact=True).press("Enter")
        assert p.get_by_role("table", name="相对财富历次回撤").locator("tbody tr").count() == 2
        p.locator('label[for="dd-portfolio"]').click()
        assert p.get_by_role("heading", name="模拟组合的回撤").is_visible()
        assert p.get_by_text("25.53%", exact=True).first.is_visible()
        panel = p.get_by_role("region", name="模拟组合的回撤")
        assert panel.get_by_text("截至 2023-12-31", exact=True).is_visible()
        assert "12 个月" in panel.locator(".dd-follow").inner_text()
        assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        p.locator(".dd-head").evaluate("el => el.scrollIntoView({block:'start'})")
        p.screenshot(path=str(images / f"{name}-results.png"))

        for label, filename in (("下载离线报告 HTML", "full.html"), ("分享回撤摘要 HTML", "summary.html"),
                                ("下载回撤结果 JSON", "result.json")):
            with p.expect_download() as file:
                p.get_by_role("link", name=label).click()
            file.value.save_as(tmp_path / filename)
        doc = json.loads((tmp_path / "result.json").read_bytes())
        assert doc == p.request.get(host + API).json()
        p.get_by_text("复核回撤结果", exact=True).click()
        p.get_by_label("选择回撤结果 JSON 文件").set_input_files(tmp_path / "result.json")
        p.get_by_text("已载入 result.json。", exact=True).wait_for()
        p.get_by_role("button", name="独立复核").press("Enter")
        p.get_by_role("heading", name="复核一致", exact=True).wait_for()
        p.get_by_text("复核回撤结果", exact=True).click()
        assert not p.get_by_role("heading", name="复核一致", exact=True).is_visible()

        local = browser.new_context(java_script_enabled=False,
                                    viewport={"width": 390, "height": 844})
        try:
            # WebKit's context-wide offline flag blocks file:// navigation too.
            # Abort all network traffic while allowing local file reads.
            local.route(re.compile("^https?://"), lambda route: route.abort())
            report = local.new_page()
            for filename, title, curves in (("full.html", "回撤与恢复研究报告", 3), ("summary.html", "回撤与恢复摘要", 0)):
                report.goto((tmp_path / filename).as_uri())
                report.get_by_role("heading", name=title).wait_for()
                assert report.locator("svg").count() == curves
                assert report.locator("script,form,[src],link[rel=stylesheet]").count() == 0
                report.get_by_role("radio", name="组合", exact=True).press("ArrowRight")
                report.get_by_role("radio", name="基准", exact=True).press("ArrowRight")
                report.get_by_role("heading", name="相对财富的回撤").wait_for()
                assert report.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert report.get_by_text("核对逐期回撤", exact=True).count() == int(bool(curves))
                if curves:
                    report.get_by_text("核对逐期回撤", exact=True).click()
                    assert report.get_by_role("table", name="逐期回撤读数").locator("tbody tr").count() == 36
        finally:
            local.close()
    finally:
        context.close()


def test_user_table_gaps_and_origin_without_javascript(engine, http_app):
    _, browser = engine
    _, host = http_app
    context = browser.new_context(java_script_enabled=False, viewport={"width": 375, "height": 812})
    try:
        page = context.new_page()
        page.goto(host + "/research/capabilities?q=回吐")
        page.get_by_role("link", name="相对基准的领先优势，何时回吐最多？").click()
        assert page.get_by_role("radio", name="相对财富").is_checked()
        page.get_by_role("link", name="用自己的收益表研究").click()
        page.get_by_label("收益表 CSV 正文").fill(
            "date,portfolio,benchmark\n2024-01,5,1\n2024-02,-20,-5\n2024-05,2,1\n2024-06,-10,-4\n2024-07,25,10\n")
        page.get_by_label("收益表名称（可选）").fill("分段 <账本>")
        page.get_by_role("button", name="运行收益证据实验").press("Enter")
        page.get_by_role("link", name="查看这份收益的回撤与恢复").click()
        assert page.get_by_text("分段 <账本>", exact=True).is_visible()
        assert page.locator(".dd-portfolio .dd-line").count() == 2
        page.get_by_role("region", name="组合的回撤").get_by_text("查看每次回撤与恢复", exact=True).click()
        ledger = page.get_by_role("table", name="组合历次回撤")
        assert ledger.locator("tbody tr").count() == 2
        assert "资料中断" in ledger.locator("tbody tr").nth(0).inner_text()
        assert "已收复" in ledger.locator("tbody tr").nth(1).inner_text()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("link", name="查看原收益研究").click()
        page.get_by_role("heading", name="分段 <账本>").wait_for()
    finally:
        context.close()
