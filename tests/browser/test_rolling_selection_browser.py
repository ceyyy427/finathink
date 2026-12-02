"""Run the rolling workbench via keyboard, downloaded files, and a second independent workspace."""

import json
import os
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from finahinking.local_app import LocalAppConfig
from finahinking.research.selection_replay_page import API, BASE
from tests.browser.test_return_evidence_browser import engine
from tests.p7_5.test_phase5_browser import http_app, serve

__all__ = ["engine", "http_app"]


def test_annual_decisions_net_risk_and_portable_reports(engine, http_app, tmp_path):
    name, browser = engine
    _, host = http_app
    mobile = name == "webkit"
    context = browser.new_context(viewport={"width": 390 if mobile else 1440, "height": 844 if mobile else 900},
                                  accept_downloads=True, color_scheme="dark" if mobile else "light", reduced_motion="reduce")
    images = Path(os.environ.get("FINATHINK_BROWSER_ARTIFACT_DIR", tmp_path)) / "rolling-selection"
    images.mkdir(parents=True, exist_ok=True)
    try:
        page = context.new_page()
        page.goto(host + "/research/capabilities?q=重选")
        page.get_by_role("link", name="定期重选，能比一直持有最初的方案更好吗？").click()
        page.get_by_role("button", name="运行滚动重选").press("Enter")
        page.get_by_role("heading", name="三个合成策略与同一基准").wait_for()
        assert urlsplit(page.url).fragment == "replay-results"
        ref = parse_qs(urlsplit(page.url).query)["ref"][0]
        assert page.get_by_role("table", name="每次重选的依据与持有区间").locator("tbody tr").count() == 5
        assert "950.877" in page.locator("#switch-cost").inner_text()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#replay-results").evaluate("el => el.scrollIntoView({block:'start'})")
        page.screenshot(path=str(images / f"{name}-results.png"))
        page.get_by_text("查看逐月收益与费用", exact=True).click()
        assert page.get_by_role("table", name="逐月持有与收益").locator("tbody tr").count() == 60
        for label, filename in (("下载完整报告 HTML", "complete.html"), ("分享决策摘要 HTML", "summary.html"),
                                ("下载复算档案 JSON", "portable.json")):
            with page.expect_download() as download:
                page.get_by_role("link", name=label).click()
            download.value.save_as(tmp_path / filename)
        portable = json.loads((tmp_path / "portable.json").read_bytes())
        assert portable["study_ref"] == ref
        off = context.new_page()
        off.route(re.compile("^https?://"), lambda route: route.abort())
        for filename, title in (("complete.html", "滚动重选研究报告"), ("summary.html", "滚动重选决策摘要")):
            off.goto((tmp_path / filename).as_uri())
            off.get_by_role("heading", name=title).wait_for()
            assert off.locator("script,form,[src],link[rel=stylesheet]").count() == 0
            assert off.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert off.get_by_text("查看逐月收益与费用", exact=True).count() == int(filename == "complete.html")
        page.get_by_role("link", name="检验计费后重选相对固定持有的收益与风险").click()
        page.get_by_role("button", name="运行收益证据实验").press("Enter")
        page.get_by_role("heading", name="定期重选相对固定持有").wait_for()
        returns_ref = parse_qs(urlsplit(page.url).query)["ref"][0]
        downstream = page.request.get(host + "/api/research/return-evidence?ref=" + returns_ref).json()
        assert downstream["provenance"]["replay_ref"] == ref
        assert downstream["results"]["uncertainty"]["metrics"]["paired_observations"] == 60
    finally:
        context.close()

    with serve(LocalAppConfig(db_path=str(tmp_path / "recipient" / "local.sqlite"), offline=True)) as (_, target):
        receiver = browser.new_context()
        try:
            page = receiver.new_page()
            page.goto(target + BASE)
            page.get_by_text("复核或恢复滚动档案", exact=True).click()
            picker = page.get_by_label("选择滚动研究 JSON 文件")
            picker.wait_for(state="visible")
            picker.set_input_files(tmp_path / "portable.json")
            page.get_by_text("已载入 portable.json。", exact=True).wait_for()
            page.get_by_role("button", name="独立复核", exact=True).press("Enter")
            page.get_by_role("heading", name="复核一致", exact=True).wait_for()
            assert page.request.get(target + API).json()["recent"] == []
            page.get_by_role("button", name="复核并存入当前工作区").press("Enter")
            page.get_by_role("heading", name="三个合成策略与同一基准").wait_for()
            assert parse_qs(urlsplit(page.url).query)["ref"] == [ref]
            page.get_by_text("用同一份资料调整规则", exact=True).click()
            page.get_by_label("每次实际换选的成本（基点）").fill("0")
            page.get_by_role("button", name="按新规则复算").press("Enter")
            page.wait_for_url(lambda url: urlsplit(url).path == BASE and parse_qs(urlsplit(url).query).get("ref") not in (None, [ref]))
            changed = page.request.get(target + API + "?" + urlsplit(page.url).query).json()
            assert changed["parent"] == portable["parent"] and changed["settings"]["switch_bps"] == 0
        finally:
            receiver.close()


def test_user_csv_error_recovery_and_append_without_javascript(engine, http_app):
    _, browser = engine
    _, host = http_app
    context = browser.new_context(java_script_enabled=False, viewport={"width": 375, "height": 812})
    try:
        page = context.new_page()
        page.goto(host + BASE + "?source=table")
        csv = page.get_by_label("候选月收益 CSV 正文")
        invalid = "日期,基准,仅一列\n2020-01,0,1"
        csv.fill(invalid)
        page.get_by_role("button", name="运行滚动重选").press("Enter")
        page.get_by_role("alert").wait_for()
        assert "2 至 20" in page.get_by_role("alert").inner_text() and csv.input_value() == invalid
        raw = page.request.get(host + "/api/research/strategy-selection/example").text().splitlines()
        csv.fill("\n".join(raw[:61]))
        page.get_by_role("button", name="运行滚动重选").press("Enter")
        page.get_by_text("首个决策日后还没有收益。", exact=False).wait_for()
        first = parse_qs(urlsplit(page.url).query)["ref"][0]
        later = page.get_by_label("后续月收益 CSV 正文")
        later.fill("\n".join([raw[0], *raw[61:73]]))
        page.get_by_role("button", name="保留规则并追加").press("Enter")
        page.get_by_text("从相同的 100 单位本金出发，期末剩多少？", exact=True).wait_for()
        ref = parse_qs(urlsplit(page.url).query)["ref"][0]
        assert ref != first and page.request.get(host + API + "?ref=" + first).json()["results"]["summary"]["status"] == "pending"
        item = page.request.get(host + API + "?ref=" + ref).json()
        assert item["results"]["summary"]["paired"] == 12 and item["parent"]["provenance"]["extensions"][0]["periods"] == 12
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    finally:
        context.close()
