"""Follow the saved screening rule into its native ranked-return evidence."""

import pytest

from tests.p7_5.test_phase4_browser import browser, observed_page
from tests.p7_5.test_phase5_browser import http_app

__all__ = ["browser", "http_app", "observed_page"]


@pytest.mark.parametrize("width", [375, 1440])
def test_keyboard_rank_validation_drilldown_and_replay(http_app, observed_page, width):
    from playwright.sync_api import expect

    _, base = http_app
    page, artifacts, _ = observed_page
    page.set_viewport_size({"width": width, "height": 812})
    page.emulate_media(reduced_motion="reduce")
    page.goto(base + "/research/screener")
    page.get_by_role("button", name="准备合成样例").press("Enter")
    page.get_by_role("button", name="运行筛选并保存").press("Enter")
    page.wait_for_load_state("networkidle")
    entry = page.get_by_role("link", name="检验这套排名在后续窗口的表现")
    entry.focus()
    expect(entry).to_be_focused()
    entry.press("Enter")
    expect(page.get_by_role("heading", name="排名验证", exact=True)).to_be_visible()
    assert page.get_by_label("最后一次信号截止时点").get_attribute("readonly") is not None
    page.get_by_role("button", name="运行排名验证并保存").press("Enter")
    expect(page.get_by_role("heading", name="排名验证结果")).to_be_visible()
    expect(page.get_by_text("4 / 6 期可比较前后组", exact=True)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    detail = page.locator(".lab-results details").first
    detail.locator("summary").press("Enter")
    region = detail.get_by_role("region", name="各标的排名和后续收盘价，可横向滚动")
    region.focus()
    region.press("ArrowRight")
    expect(region).to_be_focused()
    expect(region.get_by_role("table")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.screenshot(path=str(artifacts / f"rank-validation-{width}.png"))
    page.get_by_role("link", name="在研究档案查看、比较或复算").press("Enter")
    page.get_by_role("button", name="用冻结输入复算").press("Enter")
    expect(page.get_by_role("heading", name="复算一致")).to_be_visible()
