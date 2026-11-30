"""Public browser journeys spanning intake, a saved rule, its portfolio and a portable case."""

import json

import pytest

from finahinking.local_app import LocalAppConfig
from tests.p7_5.test_phase4_browser import browser, observed_page
from tests.p7_5.test_phase5_browser import http_app, serve

__all__ = ["browser", "http_app", "observed_page"]


@pytest.mark.parametrize("observed_page", [{"java_script_enabled": False}], indirect=True)
def test_csv_without_javascript(http_app, observed_page):
    _, base = http_app
    page, _, _ = observed_page
    assert page.goto(base + "/research/data-intake").ok
    page.get_by_role("link", name="从 CSV 文件映射列名并导入").press("Enter")
    page.get_by_role("link", name="试用中文列名样例").press("Enter")
    page.get_by_role("button", name="预览数据覆盖").press("Enter")
    assert page.get_by_role("heading", name="核对行情预览").is_visible()
    page.get_by_role("button", name="冻结这份预览").press("Enter")
    page.get_by_role("link", name="用这份行情筛选标的").press("Enter")
    assert page.get_by_label("冻结行情").input_value()


@pytest.mark.parametrize("width,height", [(375, 812), (1440, 900), (1920, 1080)])
def test_research_case_from_user_actions(http_app, observed_page, tmp_path, width, height):
    _, base = http_app
    page, artifacts, diagnostics = observed_page
    page.set_viewport_size({"width": width, "height": height})
    page.emulate_media(reduced_motion="reduce")

    def fits():
        assert page.evaluate("document.documentElement.scrollWidth") <= width, page.url

    assert page.goto(base + "/research/screener").ok
    page.get_by_role("button", name="准备合成样例").click()
    page.locator('form[action*="#screen-results"] button[type=submit]').click()
    screen_link = page.get_by_role("link", name="在研究档案中查看、比较或复算").get_attribute("href")
    page.get_by_role("link", name="检验这套排名在后续窗口的表现").click()
    page.wait_for_url("**/research/rank-validation?from_screen=*")
    page.get_by_role("button", name="运行排名验证并保存").click()
    assert page.get_by_role("heading", name="排名验证结果").is_visible()
    fits()
    forward = page.get_by_role("link", name="在研究档案查看、比较或复算").get_attribute("href").split("ref=")[1]
    assert page.goto(base + screen_link).ok
    page.get_by_role("link", name="检验入围持仓").click()
    page.get_by_role("button", name="运行压力实验").click()
    page.get_by_role("link", name="与指定基准比较").click()
    page.get_by_label("自选基准", exact=True).select_option("ETF-A")
    page.get_by_role("button", name="运行基准比较", exact=True).click()
    assert page.locator("#portfolio-result").is_visible()
    fits()
    page.get_by_role("link", name="用同一持仓做持仓分散化诊断").click()
    page.wait_for_url("**/research/diversification?from_experiment=*")
    page.get_by_role("button", name="运行分散化诊断").click()
    assert page.locator("#portfolio-result").is_visible()
    fits()
    page.get_by_role("link", name="查看本次实验档案").click()
    page.get_by_role("link", name="打包这项研究").click()
    page.locator(f'input[name=ref][value="{forward}"]').check()
    page.get_by_role("button", name="预览导出范围").click()
    page.locator('[name=include_snapshot]').check()
    with page.expect_download() as downloaded:
        page.get_by_role("button", name="下载研究包 JSON").click()
    file = tmp_path / downloaded.value.suggested_filename
    downloaded.value.save_as(file)
    package = json.loads(file.read_bytes())
    assert len(package["experiments"]) == 5 and len(package["selected_refs"]) == 2
    with serve(LocalAppConfig(db_path=str(tmp_path / "clean" / "second.db"), offline=True)) as (_, other):
        assert page.goto(other + "/research/casebook").ok
        upload = page.locator("#case-import input[type=file]")
        upload.wait_for(state="visible")
        upload.set_input_files(file)
        from playwright.sync_api import expect
        expect(page.locator('[name=package]')).not_to_have_value("")
        page.get_by_role("button", name="独立复核研究包").click()
        assert page.locator("[data-case-restore]").is_visible()
        fits()
        page.locator("#case-receipt").scroll_into_view_if_needed()
        page.screenshot(path=str(artifacts / "research-case.png"))
        page.locator("[data-case-restore]").click()
        assert page.locator("#case-receipt").is_visible()
        assert len(page.request.get(other + "/api/research/notebook").json()["experiments"]) == 5
    assert not diagnostics["errors"]


def test_invalid_csv_file_can_be_repaired_by_pasting(http_app, observed_page):
    _, base = http_app
    page, _, _ = observed_page
    page.goto(base + "/research/csv-intake?example=1")
    csv = page.locator('[name=csv]').input_value()
    page.get_by_role("button", name="预览数据覆盖").click()
    page.get_by_role("heading", name="核对行情预览").wait_for()
    file = page.locator('[data-lab-file]')
    file.wait_for(state="visible")
    file.set_input_files({"name": "prices.csv", "mimeType": "text/csv", "buffer": bytes([0xFE])})
    page.locator("[data-lab-file]:invalid").wait_for()
    assert page.get_by_role("button", name="冻结这份预览").is_disabled()
    assert page.locator('[name=csv]').input_value() == csv
    page.get_by_role("button", name="撤回文件选择").click()
    assert page.get_by_role("button", name="冻结这份预览").is_enabled()
    file.set_input_files({"name": "prices.csv", "mimeType": "text/csv", "buffer": bytes([0xFE])})
    page.locator('[data-lab-file]:invalid').wait_for()
    page.locator('[name=csv]').fill(csv)
    page.get_by_role("button", name="预览数据覆盖").click()
    assert page.get_by_role("heading", name="核对行情预览").is_visible()
    assert page.get_by_role("button", name="冻结这份预览").is_enabled()
