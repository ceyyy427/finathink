"""Exercise real local forms and cross-workbench evidence, including keyboard-only use."""
import re

import pytest

from finahinking.research.csv_intake import example
from tests.p7_5.test_phase4_browser import browser, observed_page
from tests.p7_5.test_phase5_browser import http_app

__all__ = ["browser", "http_app", "observed_page"]


@pytest.mark.parametrize("observed_page", [{"java_script_enabled": False}], indirect=True)
def test_ambiguity_stays_local_and_frozen_data_reaches_the_next_question(http_app, observed_page):
    _, base = http_app
    page, _, _ = observed_page
    page.goto(base + "/research/csv-intake")
    original, _ = example()
    csv = original.replace("标的代码", "我的证券", 1)
    field = page.get_by_role("textbox", name="CSV 行情")
    field.fill(csv)
    page.get_by_role("button", name="预览数据覆盖").press("Enter")
    assert page.get_by_role("status").filter(has_text="请指定标的代码").is_visible()
    assert field.input_value().splitlines() == csv.splitlines()
    assert page.locator("select:visible").count() == 1
    page.get_by_label("标的代码（必填）").select_option("我的证券")
    page.get_by_role("button", name="预览数据覆盖").press("Enter")
    assert page.get_by_role("heading", name="核对行情预览").is_visible()
    page.get_by_role("button", name="冻结这份预览").press("Enter")
    page.get_by_role("link", name="选择研究问题").press("Enter")
    snapshot = page.url.split("snapshot_ref=")[1]
    page.get_by_label("研究问题或关键词").fill("五池")
    page.get_by_role("button", name="查找能力").press("Enter")
    pitch = page.get_by_role("link", name=re.compile("一个研究想法如何形成 Pitch"))
    assert pitch.get_attribute("href") == "/research/pitch?snapshot_ref=" + snapshot
    page.get_by_role("link", name="重置", exact=True).press("Enter")
    assert page.url.endswith("?snapshot_ref=" + snapshot)
    pitch.press("Enter")
    assert page.url.endswith("/research/pitch?snapshot_ref=" + snapshot)


def test_maintenance_result_is_available_both_before_and_after_local_search(http_app, observed_page):
    from playwright.sync_api import expect

    _, base = http_app
    page, _, diagnostics = observed_page
    page.goto(base + "/library/methods")
    action = page.get_by_role("link", name="核对本机安装资料")
    assert action.get_attribute("href") == "/research/method-check"
    page.get_by_label("检索资料").fill("维护")
    page.get_by_role("button", name="检索", exact=True).click()
    expect(page.locator("[data-asset-status]")).to_contain_text("找到 1 项")
    action.click()
    assert page.get_by_role("heading", name="方法资料检查").is_visible()
    assert page.get_by_role("table").get_by_text("必需资料齐全", exact=True).count() >= 6
    assert not diagnostics["errors"]


@pytest.mark.parametrize("width,height", [(375, 812), (1440, 900), (1920, 1080)])
def test_drilldown_returns_to_the_same_teaching_evidence(http_app, observed_page, width, height):
    page, artifacts, diagnostics = observed_page
    _, base = http_app
    page.set_viewport_size({"width": width, "height": height})
    page.emulate_media(color_scheme="dark" if width == 375 else "light")
    page.goto(base + "/research/practice?lesson=investor&person=chenxiaoqun")
    page.get_by_role("button", name="用合成样例演算").press("Enter")
    page.wait_for_url("**/research/practice?ref=*#practice-result")
    lesson_url = page.url
    heading = page.get_by_role("heading", name="本次算出了什么")
    assert heading.is_visible()
    handoff = page.get_by_role("link", name="带着问题进入 Pitch")
    link = handoff.get_attribute("href")
    assert lesson_url.split("ref=")[1].split("#")[0] in link
    handoff.press("Enter")
    page.get_by_role("button", name="运行研究并核对五池").press("Enter")
    page.wait_for_url("**/research/pitch?ref=*#pitch-results")
    pitch_url = page.url
    page.reload()
    assert page.url == pitch_url and page.locator("#pitch-results").is_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.screenshot(path=str(artifacts / "practice-pitch.png"))
    page.go_back()
    page.go_back()
    assert page.url == lesson_url and heading.is_visible()
    assert not diagnostics["errors"]
