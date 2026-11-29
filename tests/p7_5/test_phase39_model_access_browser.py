"""Exercise the native research-material selection and one authorized inference offline."""
import json

import pytest

from finahinking.research import model_access_channels as wire
from finahinking.research.model_access_routes import BASE
from tests.p7_5.test_phase4_browser import browser
from tests.p7_5.test_phase5_browser import http_app
from tests.research.test_model_access import completion, mock_local

__all__ = ["browser", "http_app"]


@pytest.mark.parametrize("width", [375, 1440])
def test_native_model_form_preview_submit_and_reopen_receipt(browser, http_app, monkeypatch, width):
    _, base = http_app
    calls = mock_local(monkeypatch, key="local-deepseek", answer="DOWN")
    context = browser.new_context(viewport={"width": width, "height": 850}, reduced_motion="reduce")
    try:
        page = context.new_page()
        external = []
        page.on("request", lambda req: external.append(req.url) if not req.url.startswith(base + "/") else None)
        page.goto(base + BASE)
        assert page.get_by_role("heading", name="模型接入", level=1).is_visible()
        assert not calls
        page.get_by_label("快照中的标的").select_option("SYNTH-B")
        page.get_by_role("button", name="预览该标的").press("Enter")
        assert page.get_by_role("table", name="本次比较的两条行情").inner_text().count("90.0") == 1
        assert not calls
        page.get_by_label("本机通道").select_option("local-deepseek")
        button = page.get_by_role("button", name="运行一次本机推理")
        button.focus()
        assert button.evaluate("el => getComputedStyle(el).outlineStyle") == "solid"
        button.press("Enter")
        receipt = page.locator('[data-model-status="MATCHED"]')
        assert receipt.get_by_text("下跌", exact=True).count() == 2
        receipt.get_by_text("查看调用凭据", exact=True).press("Enter")
        assert receipt.get_by_text("deepseek-r1:1.5b", exact=True).first.is_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert page.get_by_role("button", name="授权并请求官方模型").is_disabled()
        page.goto(base + BASE)
        assert page.locator('[data-model-status="MATCHED"]').count() == 1
        assert len(calls) == 2 and not external
    finally:
        context.close()


def test_window_task_native_form_keeps_cutoff_and_distinguishes_model_explanation(browser, http_app, monkeypatch):
    _, base = http_app
    channel = wire.CHANNELS["local-openai"]
    received = []

    def local(method, path, payload=None):
        if method == "GET":
            return 200, {"models": [{"name": channel.model, "digest": channel.manifest}]}
        received.append(json.loads(payload["messages"][1]["content"]))
        answer = {"statement": "GAIN_WITH_PULLBACK", "return_pct": 12, "drawdown_pct": 25,
                  "return_refs": ["P1", "P6"], "drawdown_refs": ["P2", "P3"], "limitation": "CLOSES_ONLY"}
        result = completion(channel.model)
        result["choices"][0]["message"]["content"] = json.dumps(answer)
        return 200, result

    monkeypatch.setattr(wire, "_loopback", local)
    page = browser.new_page(viewport={"width": 390, "height": 844})
    try:
        page.goto(base + BASE)
        page.get_by_label("研究任务").select_option("window-explanation")
        page.get_by_label("研究截止时点").fill("2026-01-06")
        page.get_by_role("button", name="预览任务材料").press("Enter")
        assert page.get_by_role("table", name="本次解释的价格窗口").get_by_role("row").count() == 7
        assert not received
        page.get_by_role("button", name="运行一次本机推理").press("Enter")
        block = page.locator('[data-model-status="MATCHED"]')
        assert block.get_by_role("heading", name="模型选出的窗口解释").is_visible()
        assert "峰谷引用通过" in block.inner_text() and "25%" in block.inner_text()
        assert len(received) == 1
        assert page.get_by_label("研究截止时点").input_value().startswith("2026-01-06T23:59:59")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    finally:
        page.close()
