"""Launch, inspect real inputs, run a spawned job and read its downloaded file disconnected."""
import json
import struct
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from finahinking.data.user_api_contracts import DataConnectionConfig
from tests.data.test_user_api import FakeTransport, response
from tests.p7_5.test_phase4_browser import browser, observed_page
from tests.p7_5.test_phase5_browser import http_app
from tests.research.test_first_report import FIXTURE, prices

__all__ = ["browser", "http_app", "observed_page"]


def state(page, value):
    expect(page.locator("[data-first-report]")).to_have_attribute("data-state", value, timeout=40000)


@pytest.mark.parametrize("width,height", [(1440, 900), (1920, 1080), (375, 812)])
def test_first_report_discoverable_keyboard_and_layout(http_app, observed_page, width, height):
    app, base = http_app
    page, artifacts, _ = observed_page
    page.set_viewport_size({"width": width, "height": height})
    page.emulate_media(reduced_motion="reduce")
    posts = []
    page.on("request", lambda req: posts.append(req.url) if req.method == "POST" else None)
    page.goto(base)
    link = page.get_by_role("link", name="生成第一份研究报告")
    link.focus()
    page.keyboard.press("Enter")
    state(page, "EMPTY")
    expect(page.get_by_role("heading", name="第一份研究报告", level=1)).to_be_visible()
    expect(page.locator("#start-submit")).to_be_disabled()
    assert not posts and app.research_service.list_jobs()["total"] == 0
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    capture = page.screenshot(path=str(artifacts / f"start-empty-{width}x{height}.png"), animations="disabled")
    assert struct.unpack(">II", capture[16:24]) == (width, height)
    summary = page.locator("#start-saved > summary")
    summary.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#start-no-connections")).to_be_visible()
    sample = page.locator("#start-sample")
    sample.focus()
    assert sample.evaluate("e => getComputedStyle(e).outlineStyle") == "solid"
    page.keyboard.press("Enter")
    state(page, "READY")
    expect(page.locator("#start-review-title")).to_be_focused()
    expect(page.locator("#start-origin")).to_contain_text("SAMPLE")
    expect(page.locator("#start-scope")).to_contain_text("60 条")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    capture = page.screenshot(path=str(artifacts / f"start-ready-{width}x{height}.png"), animations="disabled")
    assert struct.unpack(">II", capture[16:24]) == (width, height)
    assert app.research_service.list_jobs()["total"] == 0


@pytest.mark.parametrize("use_file", [False, True], ids=["offline-sample", "supplied-json"])
def test_download_standalone_offline_and_resume_without_resubmission(http_app, observed_page, tmp_path, use_file):
    app, base = http_app
    page, artifacts, _ = observed_page
    external = []
    page.on("request", lambda req: external.append(req.url) if not req.url.startswith(base + "/") else None)
    page.goto(base + "/start")
    if use_file:
        page.locator("#start-file").set_input_files(FIXTURE)
        page.locator("#start-import").click()
    else:
        page.locator("#start-sample").click()
    state(page, "READY")
    prepared_url = page.url
    ref = parse_qs(urlsplit(prepared_url).query)["snapshot"][0]
    if use_file:
        expect(page.locator("#start-declaration")).to_have_text(prices()["source_declaration"])
    else:
        expect(page.locator("#start-declaration")).to_contain_text("模拟行情")
    writes = []
    page.on("request", lambda req: writes.append(req.url) if req.method == "POST" else None)
    page.reload()
    state(page, "READY")
    assert not writes
    page.locator("#start-submit").click()
    state(page, "COMPLETED")
    job_id = parse_qs(urlsplit(page.url).query)["job"][0]
    job = app.research_service.get_job(job_id)
    assert job["attempts"] == 1 and job["model_config_ref"] == "offline"
    assert job["snapshot_ref"] == ref and job["data_mode"] == ("CAPTURED" if use_file else "SAMPLE")
    assert writes == [base + "/api/research/jobs"]
    page.reload()
    state(page, "COMPLETED")
    assert len(writes) == 1
    expect(page.locator("#start-origin")).to_contain_text(job["data_mode"])
    page.screenshot(path=str(artifacts / "report-ready.png"), full_page=True, animations="disabled")
    with page.expect_download() as transfer:
        page.locator("#start-download").click()
    download = transfer.value
    assert download.suggested_filename == "finathink-" + job["run_id"] + ".html"
    saved = tmp_path / download.suggested_filename
    download.save_as(saved)
    assert saved.read_bytes() == page.request.get(base + job["report_url"]).body()
    offline = page.context.browser.new_context(offline=True, java_script_enabled=False)
    try:
        file_page = offline.new_page()
        requests = []
        file_page.on("request", lambda req: requests.append(req.url))
        file_page.goto(saved.as_uri())
        expect(file_page.locator("[data-research-explanation]")).to_be_visible()
        expect(file_page.locator("body")).to_contain_text(job["instrument"])
        assert ref in file_page.content() and job["data_mode"] in file_page.content()
        if use_file:
            assert prices()["source_declaration"] in file_page.content()
            assert "local-json" in file_page.content()
        assert all(url.startswith("file:") for url in requests) and not external
        file_page.screenshot(path=str(artifacts / "download-offline.png"), animations="disabled")
    finally:
        offline.close()
    page.goto(prepared_url)
    state(page, "READY")
    page.locator("#start-submit").click()
    state(page, "COMPLETED")
    assert parse_qs(urlsplit(page.url).query)["job"] == [job_id]
    assert app.research_service.list_jobs()["total"] == 1


def test_input_loading_invalid_file_blocked_and_retry_never_substitutes_sample(http_app, observed_page):
    app, base = http_app
    page, artifacts, _ = observed_page
    page.goto(base + "/start")
    upload = page.locator("#start-file")
    upload.set_input_files({"name": "broken.json", "mimeType": "application/json", "buffer": b"not json"})
    page.locator("#start-import").click()
    state(page, "ERROR")
    expect(page.locator("#start-error")).to_be_focused()
    expect(page.locator("#start-error")).to_contain_text("无法解析")
    assert not app.research_service.snapshots.list_snapshots()
    page.screenshot(path=str(artifacts / "file-error.png"), full_page=True, animations="disabled")
    short = prices()
    short["records"] = short["records"][:2]
    upload.set_input_files({"name":"short.json", "mimeType":"application/json", "buffer":json.dumps(short).encode()})
    page.locator("#start-import").click()
    state(page, "BLOCKED")
    expect(page.locator("#start-checks")).to_contain_text("至少需要 4 条")
    expect(page.locator("#start-submit")).to_be_disabled()
    held = []
    page.route("**/api/research/readiness", lambda route: held.append(route))
    upload.set_input_files(FIXTURE)
    page.locator("#start-import").click()
    state(page, "CHECKING")
    assert held and page.locator("#start-review").get_attribute("aria-busy") == "true"
    page.screenshot(path=str(artifacts / "checking.png"), full_page=True, animations="disabled")
    held[0].fulfill(status=200, content_type="application/json", body="{}")
    state(page, "ERROR")
    page.unroute("**/api/research/readiness")
    page.locator("#start-refresh").click()
    state(page, "READY")
    assert all(s.mode == "CAPTURED" for s in app.research_service.snapshots.list_snapshots())
    assert app.research_service.list_jobs()["total"] == 0


def test_lost_submit_reply_recovers_same_job_and_saved_interface_fetch_is_explicit(http_app, observed_page, monkeypatch):
    app, base = http_app
    page, _, _ = observed_page
    doc = prices()
    endpoint = "https://feed.example/prices"
    monkeypatch.setattr("finahinking.data.user_api._default_resolver", lambda *_: ("93.184.216.34",))
    config = DataConnectionConfig("local-feed", "已保存的试验行情", endpoint, None, "no_auth",
        {key: key for key in doc["records"][0]}, records_path="data", source_declaration=doc["source_declaration"])
    app._data_connections.save(config)
    transport = FakeTransport([response({"data": doc["records"]}, url=endpoint)])
    app._data_transport = transport
    page.goto(base + "/start")
    page.locator("#start-saved > summary").click()
    page.locator("#start-connection").select_option("local-feed")
    page.locator("#start-symbol").fill("DEMO35")
    page.locator('[name=start]').fill("2026-01-02")
    page.locator('[name=end]').fill("2026-01-13")
    assert not transport.calls
    page.get_by_text("声明价格和成交量口径", exact=True).click()
    page.locator('[name=price_currency]').select_option("USD")
    page.locator('[name=volume_unit]').select_option("shares")
    page.locator('[name=adjustment]').select_option("RAW")
    page.locator("#start-capture").click()
    state(page, "READY")
    expect(page.locator("#start-origin")).to_contain_text("数据接口")
    snap, = app.research_service.snapshots.list_snapshots()
    declaration = doc["source_declaration"]
    metadata = "价格币种 USD · 成交量 shares · 价格口径 RAW · 取得时间 " + snap.provenance["retrieved_at"]
    for reopening in (False, True):
        if reopening:
            page.reload()
            state(page, "READY")
        expect(page.locator("#start-declaration")).to_have_text(declaration)
        expect(page.locator("#start-conventions")).to_have_text(metadata)
        expect(page.locator("#start-fingerprint")).to_have_text(snap.fingerprint)
    assert len(transport.calls) == 1 and app.research_service.list_jobs()["total"] == 0

    def discard_reply(route):
        assert route.fetch().status == 202
        route.fulfill(status=200, content_type="application/json", body="{}")
    page.route("**/api/research/jobs", discard_reply)
    page.locator("#start-submit").click()
    state(page, "ERROR")
    assert app.research_service.list_jobs()["total"] == 1
    page.unroute("**/api/research/jobs")
    page.reload()
    state(page, "READY")
    page.locator("#start-submit").click()
    state(page, "COMPLETED")
    assert app.research_service.list_jobs()["total"] == 1 and len(transport.calls) == 1


@pytest.mark.parametrize("restore", ["browser-back", "persisted-event"])
def test_return_to_active_job_without_another_post(http_app, observed_page, restore):
    from tests.research.test_application_service import wait_for

    app, base = http_app
    page, _, _ = observed_page
    service = app.research_service
    service.close()  # Keep the job queued until the page has left or suspended its checks.
    writes = []
    page.on("request", lambda r: writes.append(r.url) if r.method == "POST" else None)
    page.goto(base + "/start")
    page.locator("#start-sample").click()
    state(page, "READY")
    page.locator("#start-submit").click()
    state(page, "RUNNING")
    job = parse_qs(urlsplit(page.url).query)["job"][0]
    if restore == "browser-back":
        page.goto(base + "/health")
    else:
        # Chrome can evict no-store documents. Exercise a retained DOM's lifecycle
        # explicitly as well, without changing production headers or issuing a reload.
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}))")
    service.start()
    assert wait_for(service, job)["status"] == "completed"
    count = len(writes)
    if restore == "browser-back":
        page.go_back(wait_until="commit")
    else:
        state(page, "RUNNING")
        page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}))")
    state(page, "COMPLETED")
    assert len(writes) == count and service.list_jobs()["total"] == 1
    expect(page.locator("#start-download")).to_be_visible()


def test_source_controls_wait_for_handlers_after_trial_navigation(http_app, observed_page):
    app, base = http_app
    page, _, _ = observed_page
    page.set_viewport_size({"width": 375, "height": 812})
    app._data_connections.save(DataConnectionConfig("prices", "已保存接口", "https://feed.example/prices",
                                                   None, "no_auth", {"close": "px"}))
    page.goto(base + "/start/trial")
    trial = page.locator("input[name=trial]").input_value()
    person = page.get_by_label("匿名参与编号").input_value()
    assert page.request.post(base + "/start/trial/enroll", data={"_csrf": app.csrf_token, "trial": trial,
        "participant": person, "kind": "automation", "consent": False}).ok
    page.goto(base + "/start/trial?trial=" + trial)
    pending, posts = [], []
    page.route("**/assets/finathink-research.js", lambda route: pending.append(route))
    page.on("request", lambda request: posts.append(request.url) if request.method == "POST" else None)
    page.get_by_role("link", name="进入本次首跑指南").click(no_wait_after=True)
    sample = page.get_by_role("button", name="准备内置样例")
    expect(sample).to_be_visible()
    assert pending
    try:
        assert sample.is_disabled()
        for control in ("#start-file", "#start-import", "#start-symbol", "#start-capture", "#start-submit"):
            assert page.locator(control).is_disabled()
        expect(page.locator("#start-status")).to_contain_text("正在加载")
        assert not posts and not app.research_service.snapshots.list_snapshots()
    finally:
        pending[0].continue_()
    sample.click()
    state(page, "READY")
    assert [urlsplit(url).path for url in posts] == ["/api/research/snapshots/sample", "/api/research/readiness"]
    expect(page.locator("#start-submit")).to_be_enabled()
    assert parse_qs(urlsplit(page.url).query)["trial"] == [trial] and app.research_service.list_jobs()["total"] == 0
