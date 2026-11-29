"""Browser downloads for failed installations and enrolled local first reports."""
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from finahinking import __version__
from finahinking.trial_receipts import aggregate, validate_receipt
from tests.p7_5.test_phase4_browser import browser, http_app, observed_page
from tests.research.test_first_report import FIXTURE

__all__ = ["browser", "http_app", "observed_page"]


def test_preinstall_form_works_offline_and_retries_keep_the_same_person(browser):
    context = browser.new_context(viewport={"width": 375, "height": 812}, offline=True)
    try:
        page = context.new_page()
        calls = []
        page.on("request", lambda request: calls.append(request.url))
        form = (Path(__file__).resolve().parents[2] / "scripts" / "first_report_blocker.html").as_uri()
        page.goto(form)
        assert not page.get_by_role("checkbox").is_checked()
        page.get_by_label("你停在哪一步？").select_option("install")
        page.locator("#edits").select_option("unknown")
        page.get_by_role("button", name="生成本次匿名回执").click()
        expect(page.get_by_role("checkbox")).to_be_focused()
        expect(page.get_by_role("link", name="下载本次匿名回执 JSON")).to_have_count(0)

        page.goto(form + "?participant_type=automation")
        person = page.get_by_label("匿名参与编号").input_value()
        results = []
        for reason in ("install", "launch"):
            page.get_by_label("你停在哪一步？").select_option(reason)
            page.locator("#edits").select_option("none")
            page.get_by_role("button", name="生成本次匿名回执").click()
            expect(page.get_by_role("heading", name="匿名阻断回执已生成")).to_be_focused()
            with page.expect_download() as event:
                page.get_by_role("link", name="下载本次匿名回执 JSON").click()
            value = validate_receipt(json.loads(event.value.path().read_bytes()))
            assert value["participant_id"] == person and value["blocker"] == reason
            assert value["source"] == "preinstall-form" and value["release"] == __version__
            assert value["participant_type"] == "automation" and value["consent"] is False
            results.append(value)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.get_by_role("button", name="使用同一编号记录新尝试").click()
        result = aggregate(results, [person])
        assert result["automation_attempts"] == 2 and result["authorized_with_outcome"] == 0
        assert all(url.startswith(("file:", "blob:")) for url in calls)
    finally:
        context.close()


@pytest.mark.parametrize("http_app", [False], indirect=True)
@pytest.mark.parametrize("mode", ["SAMPLE", "CAPTURED"])
def test_enrolled_guide_opens_real_report_and_exports_only_its_local_receipt(http_app, observed_page, mode):
    app, base = http_app
    page, _, _ = observed_page
    page.set_viewport_size({"width": 375, "height": 812})
    page.goto(base + "/start")
    page.get_by_role("link", name="自愿记录首次试用").click()
    expect(page.get_by_role("heading", name="自愿记录首份报告试用")).to_be_visible()
    page.get_by_role("button", name="同意并开始试用").click()
    expect(page.get_by_role("checkbox")).to_be_focused()
    assert not (app.artifact_root / "first-report-trials.sqlite3").exists()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    trial = page.locator("input[name=trial]").input_value()
    person = page.get_by_label("匿名参与编号").input_value()
    body = {"trial": trial, "participant": person, "_csrf": app.csrf_token,
            "kind": "automation", "consent": False}
    assert page.request.post(base + "/start/trial/enroll", data=body).ok
    page.goto(base + "/start/trial?trial=" + trial)
    page.get_by_role("link", name="进入本次首跑指南").click()
    if mode == "CAPTURED":
        page.get_by_label("日频行情文件").set_input_files(FIXTURE)
        page.get_by_role("button", name="导入并检查文件").click()
    else:
        page.get_by_role("button", name="准备内置样例").click()
    page.get_by_role("button", name="生成离线报告").click()
    expect(page.get_by_role("link", name="打开报告", exact=True)).to_be_visible(timeout=45000)
    query = parse_qs(urlsplit(page.url).query)
    assert query["trial"] == [trial] and re.fullmatch(r"job-[a-f0-9]{32}", query["job"][0])
    page.get_by_role("link", name="记录试用结果或阻断").click()
    report = page.get_by_role("link", name="打开本次完整报告")
    expect(report).to_be_visible()
    with page.expect_response(lambda response: response.url.endswith("/report/complete")) as loaded:
        report.click()
    assert loaded.value.ok
    page.go_back()
    page.get_by_label("从安装到这次结果，维护者是否为你手工修改过数据或代码？").select_option("none")
    page.get_by_role("button", name="我已打开完整报告，保存完成结果").click()
    expect(page.get_by_role("heading", name="已记录报告完成")).to_be_visible()
    expect(page.get_by_text("自动化验证回执，单独统计。")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    for link, batch in [("下载本次匿名回执 JSON", False), ("下载本参与编号在此版本的全部已记录结果", True)]:
        with page.expect_download() as event:
            page.get_by_role("link", name=link).click()
        document = json.loads(event.value.path().read_bytes())
        record = validate_receipt(document[0] if batch else document)
        assert record["participant_id"] == person and record["attempt_id"] == trial
        assert record["participant_type"] == "automation" and record["outcome"] == "report-opened"
        assert record["data_mode"] == mode
        assert aggregate([record])["authorized_with_outcome"] == 0
