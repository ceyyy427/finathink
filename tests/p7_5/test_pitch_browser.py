"""Use the public pitch form with both a keyboard and the native no-script fallback."""
import re

import pytest

from tests.p7_5.test_phase4_browser import browser, observed_page
from tests.p7_5.test_phase5_browser import http_app

__all__ = ["browser", "http_app", "observed_page"]


@pytest.mark.parametrize("observed_page", [{"java_script_enabled": True}, {"java_script_enabled": False}],
                         ids=["enhanced", "native"], indirect=True)
def test_freeze_observe_reopen_and_return_without_resubmitting(http_app, observed_page):
    _, base = http_app
    page, artifacts, _ = observed_page
    page.set_viewport_size({"width": 375, "height": 812})
    page.emulate_media(reduced_motion="reduce", color_scheme="dark")
    writes = []
    page.on("request", lambda r: writes.append(r.url) if r.method == "POST" and "/research/pitch" in r.url else None)
    assert page.goto(base + "/research/pitch").ok
    assert page.get_by_role("heading", name="Pitch 研究与五池验证").is_visible()
    form = page.get_by_role("form", name="形成研究 Pitch")
    form.get_by_text("调整观察日期、费用或个人选择").press("Enter")
    form.get_by_label("我的观察标的（可选）").fill("ETF-B")
    form.get_by_role("button", name="运行研究并核对五池").press("Enter")
    page.wait_for_url(re.compile(r"/research/pitch\?ref=[0-9a-f]{64}#pitch-results"))
    frozen = page.url
    assert page.get_by_role("heading", name="入选公式在留出期出现反证").is_visible()
    page.get_by_text("查看入池依据与到期明细").press("Enter")
    details = page.get_by_role("table", name="逐标的远期核对")
    assert details.get_by_text("待到期", exact=False).is_visible()
    assert details.get_by_text("已核对", exact=True).count() == 3
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.screenshot(path=str(artifacts / "phone-ledger.png"), full_page=True)
    assert page.reload().ok
    page.get_by_text("核对因子公式与训练、留出窗口").press("Enter")
    assert page.get_by_role("table", name="胜出公式的留出检验").is_visible()
    page.get_by_text("核对因子公式与训练、留出窗口").press("Enter")
    assert not page.get_by_role("table", name="胜出公式的留出检验").is_visible()
    page.set_viewport_size({"width": 1920, "height": 1080})
    page.emulate_media(color_scheme="light", reduced_motion="no-preference")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_role("link", name="继续研究更多因子").click()
    assert "/research/factor-suites" in page.url
    assert page.go_back().ok and page.url == frozen
    assert len(writes) == 1
