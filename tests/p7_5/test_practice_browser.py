"""Practice a real local file import, then reopen, verify and continue without retyping."""

from urllib.parse import parse_qs, urlsplit

from finahinking.research.practice_inputs import csv_text, sample
from finahinking.research.practice_page import API, BASE
from tests.p7_5.test_phase4_browser import browser, observed_page
from tests.p7_5.test_phase5_browser import http_app
from tests.research.test_practice import PORTFOLIOS, REFERENCE, zipped

__all__ = ["browser", "http_app", "observed_page"]


def test_open_two_french_files_in_reverse_order_undo_download_and_return(http_app, observed_page):
    _, base = http_app
    page, artifacts, _ = observed_page
    page.set_viewport_size({"width": 375, "height": 812})
    page.goto(base + BASE + "?lesson=momentum")
    page.get_by_text("直接使用 French 数据库的两张原表", exact=True).click()
    form = page.locator("[data-practice-library-files]")
    files = form.get_by_label("选择两份原始 ZIP 或 CSV")
    contents = [{"name": "unrelated-a.zip", "mimeType": "application/zip", "buffer": zipped(REFERENCE)},
                {"name": "unrelated-b.csv", "mimeType": "text/csv", "buffer": PORTFOLIOS.encode()}]
    submit = form.get_by_role("button", name="核对这两份原表")
    assert submit.is_disabled()
    files.set_input_files(contents)
    form.get_by_role("button", name="撤回文件选择").press("Enter")
    assert submit.is_disabled() and files.input_value() == ""
    files.set_input_files(contents)
    page.wait_for_function("!document.querySelector('[data-practice-library-files] button[type=submit]').disabled")
    submit.press("Enter")
    page.get_by_role("heading", name="本次算出了什么").wait_for()
    assert page.get_by_role("heading", name="本次算出了什么").is_visible()
    assert "#practice-result" in page.url
    ref = parse_qs(urlsplit(page.url).query)["ref"][0]
    item = page.request.get(base + API + "?ref=" + ref).json()
    assert item["source"] == "library" and item["result"]["metrics"]["within_rounding"] == 2
    assert "practice_ref=" + ref in page.get_by_role("link", name="带着问题进入 Pitch").get_attribute("href")
    with page.expect_download() as exported:
        page.get_by_role("link", name="下载完整输入与结果").click()
    assert exported.value.suggested_filename == "finathink-momentum-" + ref[:8] + ".json"
    page.get_by_role("link", name="全部实作").click()
    page.go_back()
    assert page.get_by_role("heading", name="本次算出了什么").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.screenshot(path=str(artifacts / "research-practice-phone.png"))


def test_custom_person_materials_work_without_js_and_handoff_keeps_disclosure_clock(http_app, browser):
    _, base = http_app
    context = browser.new_context(java_script_enabled=False)
    try:
        page = context.new_page()
        page.goto(base + BASE + "?lesson=investor&person=fengliu")
        page.get_by_text("用自己的材料", exact=True).click()
        rows = sample("investor")
        rows[0]["received_at"] = "2025-03-03T21:00:00+08:00"
        page.get_by_label("粘贴含表头的材料").fill(csv_text("investor", rows))
        page.get_by_role("button", name="用这份材料计算").press("Enter")
        assert "冯柳主题" in page.get_by_role("region", name="本次算出了什么").inner_text()
        page.get_by_role("link", name="用首条公开材料的时点研究事件").click()
        form = page.locator("details[open] form")
        assert form.locator("[name=published_at]").input_value() == "2025-03-03T08:00:00+00:00"
        assert form.locator("[name=received_at]").input_value() == "2025-03-03T13:00:00+00:00"
    finally:
        context.close()
