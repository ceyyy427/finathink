"""Follow a frozen user file from the home page into a reproducible, offline report."""

import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.p7_5.test_phase4_browser import browser, observed_page
from tests.p7_5.test_phase5_browser import http_app

__all__ = ["browser", "http_app", "observed_page"]


def _matrix_from_home(page, base):
    assert page.goto(base + "/", wait_until="networkidle").ok
    entry = page.get_by_role("link", name="按研究问题查找能力", exact=True)
    entry.focus()
    assert entry.evaluate("el => el === document.activeElement")
    entry.press("Enter")
    assert page.get_by_role("heading", name="研究能力矩阵", level=1).is_visible()


def _filter(page, keyword, domain):
    page.get_by_label("研究问题或关键词").fill(keyword)
    page.get_by_label("研究领域").select_option(domain)
    page.get_by_role("button", name="查找能力").press("Enter")


def _fits(page, width):
    assert page.evaluate("document.documentElement.scrollWidth") <= width


@pytest.mark.parametrize("width,height", [(375, 812), (1440, 900), (1920, 1080)])
def test_matrix_keyboard_and_layout(http_app, observed_page, width, height):
    _, base = http_app
    page, artifacts, _ = observed_page
    page.set_viewport_size({"width": width, "height": height})
    page.emulate_media(reduced_motion="reduce")
    _matrix_from_home(page, base)
    _filter(page, "尾部", "risk")
    assert page.get_by_role("heading", name="组合风险", exact=True).is_visible()
    answers = page.locator("main .lab-capability")
    assert page.locator("main .lab-domain h2").all_inner_texts() == ["组合风险"]
    assert answers.get_by_role("link", name=re.compile("历史尾部损失")).is_visible()
    assert page.get_by_label("研究问题或关键词").input_value() == "尾部"
    _fits(page, width)
    page.screenshot(path=str(artifacts / f"capabilities-{width}.png"), full_page=True)
    _filter(page, "phase40-no-such-research-question", "risk")
    assert answers.count() == 0
    assert page.get_by_text("没有匹配的研究问题", exact=False).is_visible()
    assert page.get_by_role("link", name="重置", exact=True).is_visible()
    _fits(page, width)


def _example_document(page):
    # Start with the format actually offered to this installation's user.
    page.get_by_text("查看可复制的文件格式", exact=True).press("Enter")
    document = json.loads(page.locator(".lab-card pre").inner_text())
    dates = sorted({r["timestamp"] for r in document["records"]})[:4]
    document["records"] = [row for row in document["records"] if row["timestamp"] in dates]
    prices = {"EQUITY": (100, 110, 121, 133.1), "ETF": (100, 105, 95, 100)}
    for row in document["records"]:
        kind = document["asset_classes"][row["instrument"]]
        close = prices[kind][dates.index(row["timestamp"])]
        row.update(open=close, close=close, high=close + 1, low=close - 1,
                   volume=100 if kind == "EQUITY" else 10000)
        if "amount" in row:
            row["amount"] = row["volume"] * close
    document["source_declaration"] = "公开合成行情，用于浏览器档案验收"
    return document


def _expect_input_error(page, diagnostics, base, *, button, status, document):
    url = base + "/research/data-intake"
    expected_console = []

    def record_validation_message(message):
        if (message.type == "error" and message.location.get("url") == url and
                message.text.startswith(f"Failed to load resource: the server responded with a status of {status} ")):
            expected_console.append(message.text)

    page.on("console", record_validation_message)
    try:
        with page.expect_response(lambda reply: reply.url == url and reply.request.method == "POST") as response:
            page.get_by_role("button", name=button).press("Enter")
        assert response.value.status == status
        page.wait_for_load_state("networkidle")
        assert page.get_by_role("alert").is_visible()
        assert page.get_by_label("行情 JSON").input_value() == document
    finally:
        page.remove_listener("console", record_validation_message)
        # Chromium can log the intentional main-document 4xx. Keep every unrelated error.
        for message in expected_console:
            diagnostics["errors"].remove(message)


def test_file_intake_comparison_replay_and_offline_download(http_app, observed_page, browser, tmp_path):
    _, base = http_app
    page, artifacts, diagnostics = observed_page
    width = 375
    page.set_viewport_size({"width": width, "height": 812})
    page.emulate_media(reduced_motion="reduce")
    replays = []
    page.on("request", lambda req: replays.append(req.url) if req.method == "POST" and
            urlsplit(req.url).path in ("/research/notebook", "/api/research/notebook/replay") else None)
    _matrix_from_home(page, base)
    _filter(page, "行情", "data")
    page.get_by_role("link", name="我手上这批行情够用吗？").press("Enter")
    assert page.get_by_role("heading", name="多标的行情导入", level=1).is_visible()
    document = _example_document(page)
    native = page.get_by_label("行情 JSON")
    preview = page.get_by_role("button", name="预览数据覆盖")
    freeze = page.get_by_role("button", name="冻结这份预览")
    broken = json.dumps({**document, "price_currency": "BAD"}, ensure_ascii=False, indent=2)
    native.fill(broken)
    _expect_input_error(page, diagnostics, base, button="预览数据覆盖", status=422, document=broken)
    assert freeze.count() == 0
    native.fill(json.dumps(document, ensure_ascii=False, indent=2))
    preview.press("Enter")
    assert page.get_by_role("heading", name="核对预览").is_visible()
    assert page.get_by_role("table", name="各标的数据覆盖").get_by_role("row").count() == 3
    first_preview = page.locator("input[name=preview_ref]").input_value()
    assert page.request.get(base + "/api/research/snapshots").json()["snapshots"] == []
    document["source_declaration"] += "，采用原始收盘价"
    amended = json.dumps(document, ensure_ascii=False, indent=2)
    native.fill(amended)
    assert freeze.is_disabled() and native.input_value() == amended
    stale = page.request.post(base + "/api/research/data-intake/freeze", headers={"Origin": base},
                              data={"_csrf": page.locator('[name="_csrf"]').input_value(),
                                    "document": document, "preview_ref": first_preview})
    assert stale.status == 409 and "重新预览" in stale.json()["error"]
    assert page.request.get(base + "/api/research/snapshots").json()["snapshots"] == []
    preview.press("Enter")
    ref = page.locator("input[name=preview_ref]").input_value()
    assert re.fullmatch("[a-f0-9]{64}", ref) and ref != first_preview
    freeze.press("Enter")
    assert page.get_by_role("heading", name="快照已冻结").is_visible()
    assert [s["snapshot_ref"] for s in page.request.get(base + "/api/research/snapshots").json()["snapshots"]] == [ref]
    _fits(page, width)
    page.screenshot(path=str(artifacts / "frozen-input-375.png"))

    page.get_by_role("link", name="选择研究问题").press("Enter")
    assert parse_qs(urlsplit(page.url).query)["snapshot_ref"] == [ref]
    assert page.get_by_text("2 个可见标的、4 个观测日、8 条可见记录", exact=False).is_visible()
    _filter(page, "ETF", "factor")
    screen = page.get_by_role("link", name="同一时点哪些股票或 ETF 值得继续研究？")
    assert screen.get_attribute("href") == "/research/screener?snapshot_ref=" + ref
    screen.press("Enter")
    assert page.get_by_label("冻结行情").input_value() == ref
    assert page.get_by_label("回看期数").input_value() == "3"
    page.get_by_role("button", name="运行筛选并保存").press("Enter")
    ranks = page.get_by_role("table", name="入围标的、因子原值和得分贡献").locator("tbody tr")
    assert ranks.count() == 2 and "EQ-A" in ranks.first.inner_text()
    assert float(ranks.first.locator("strong").inner_text()) == 80
    _fits(page, width)
    page.screenshot(path=str(artifacts / "ranked-screen-375.png"))
    first_ref = page.locator("input[name=from_screen]").input_value()
    original = page.request.get(base + "/api/research/notebook", params={"ref": first_ref}).json()
    assert original["inputs"]["snapshot_ref"] == ref
    second = page.request.post(base + "/api/research/screener", data={**original["inputs"],
        "_csrf": page.locator(".lab-form input[name=_csrf]").input_value(),
        "weights": {"momentum": 0, "volatility": 0, "liquidity": 100}})
    assert second.status == 201
    second_ref = second.json()["experiment_ref"]
    assert first_ref != second_ref
    page.get_by_role("link", name="在研究档案中查看、比较或复算").press("Enter")
    assert page.get_by_role("heading", name="研究实验档案", level=1).is_visible()
    page.get_by_label("第二份档案的完整指纹").fill(second_ref)
    page.get_by_role("button", name="逐项对比").press("Enter")
    comparison = page.locator("section").filter(has=page.get_by_role("heading", name="对比结果"))
    assert comparison.get_by_text("同类实验、同快照、同时点", exact=False).is_visible()
    score = comparison.get_by_role("row").filter(has_text="入围标的 / EQ-A / 综合得分")
    assert [float(value) for value in score.locator("td").all_inner_texts()[-3:]] == [80, 0, -80]
    assert replays == []
    _fits(page, width)
    comparison.get_by_role("heading", name="对比结果").scroll_into_view_if_needed()
    page.screenshot(path=str(artifacts / "compared-screens-375.png"))
    page.get_by_role("button", name="用冻结输入复算").press("Enter")
    receipt = page.locator("section[role=status]")
    assert receipt.get_by_role("heading", name="复算一致").is_visible()
    digests = receipt.locator("code").all_inner_texts()
    assert len(digests) == 2 and digests[0] == digests[1] and re.fullmatch("[a-f0-9]{64}", digests[0])
    assert replays == [base + "/research/notebook"]
    receipt.scroll_into_view_if_needed()
    page.screenshot(path=str(artifacts / "replayed-screen-375.png"))
    assert len(page.request.get(base + "/api/research/notebook").json()["experiments"]) == 2
    with page.expect_download() as event:
        page.get_by_role("link", name="下载离线 HTML").press("Enter")
    download = event.value
    assert download.suggested_filename == f"finathink-{first_ref[:12]}.html"
    saved = tmp_path / download.suggested_filename
    download.save_as(saved)
    offline = browser.new_context(offline=True, java_script_enabled=False, viewport={"width": width, "height": 812})
    try:
        external = []
        offline.on("request", lambda req: external.append(req.url) if urlsplit(req.url).scheme in {"http", "https"} else None)
        reader = offline.new_page()
        reader.goto(saved.as_uri(), wait_until="load")
        assert reader.get_by_role("heading", name="Finathink 研究档案").is_visible()
        assert reader.locator("dl code").all_inner_texts() == [first_ref, ref]
        reader.get_by_text("展开全部输入、数值、依据和方法版本", exact=True).press("Enter")
        exported = json.loads(reader.locator("details pre").inner_text())
        assert exported == {k: original[k] for k in ("inputs", "result")}
        _fits(reader, width)
        assert external == []
        reader.screenshot(path=str(artifacts / "detached-offline-375.png"))
        diagnostics["metrics"].update(snapshot=ref, experiments=[first_ref, second_ref],
                                      replay_sha256=digests[0], offline_network_requests=len(external))
    finally:
        offline.close()
