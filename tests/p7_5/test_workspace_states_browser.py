"""Exercise reversible workspace states through the same HTML bundle users install."""

import json
import time
from datetime import UTC, datetime, timedelta
from statistics import median

import pytest

from tests.p7_5.test_phase4_browser import browser, http_app, observed_page

__all__ = ["browser", "http_app", "observed_page"]


@pytest.mark.parametrize("width", [390, 1440, 1920])
def test_keyboard_search_dark_mode_and_draft_survive_interruptions(http_app, observed_page, width):
    from playwright.sync_api import expect

    _, base = http_app
    page, artifacts, _ = observed_page
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(base, wait_until="networkidle")
    page.emulate_media(color_scheme="dark")
    page.keyboard.press("Tab")
    skip = page.get_by_role("link", name="跳到主要内容")
    expect(skip).to_be_focused()
    assert skip.evaluate(r"""el => {
        const style = getComputedStyle(el);
        const luminance = rgb => rgb.match(/\d+/g).slice(0, 3).map(Number)
          .map(v => v / 255).map(v => v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4)
          .reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0);
        const a = luminance(style.color), b = luminance(style.backgroundColor);
        return (Math.max(a, b) + .05) / (Math.min(a, b) + .05) >= 4.5;
    }""")
    draft = page.locator("#overview-question")
    draft.fill("观察公告日之后的成交量")
    page.keyboard.press("Control+k")
    search = page.locator("[data-shell-search-input]")
    search.fill("数据接口")
    search.press("ArrowDown")
    expect(page.locator("[data-shell-search-results] a").first).to_be_focused()
    page.keyboard.press("ArrowUp")
    expect(search).to_be_focused()
    page.keyboard.press("Control+k")
    expect(draft).to_be_focused()
    page.keyboard.press("Control+k")
    expect(search).to_have_value("数据接口")
    page.mouse.click(4, 4)
    expect(draft).to_be_focused()
    expect(draft).to_have_value("观察公告日之后的成交量")

    page.emulate_media(color_scheme="dark", reduced_motion="reduce")
    assert page.evaluate("getComputedStyle(document.documentElement).colorScheme") == "dark"
    expect(page.locator("[data-finathink-overview]")).to_have_attribute("data-animation", "reduced")
    page.wait_for_function("""() => {
        const chart=document.querySelector('[data-finathink-overview]')._finathinkOverviewChart;
        const color=getComputedStyle(document.body).getPropertyValue('--text-secondary').trim();
        return chart.getOption().animation === false && chart.getOption().xAxis[0].axisLabel.color === color;
    }""")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.screenshot(path=str(artifacts / f"system-dark-{width}.png"))

    # Enter opens the actual matching route, including at mobile widths.
    page.keyboard.press("Control+k")
    search.press("Enter")
    page.wait_for_url("**/settings/data-connections")
    expect(page.get_by_role("main")).to_be_visible()


def test_waiting_or_recovering_from_error_keeps_the_knowledge_open(http_app, observed_page):
    from playwright.sync_api import expect

    _, base = http_app
    page, _, _ = observed_page
    page.goto(base + "/knowledge", wait_until="networkidle")
    query = page.locator("[data-knowledge-search] [name=q]")
    tiles = page.locator("[data-knowledge-results] .knowledge-tile")
    original = tiles.first.inner_text()
    pending = []
    pattern = "**/api/knowledge/search?*"
    page.route(pattern, lambda route: pending.append(route))
    query.fill("回撤")
    query.press("Enter")
    expect(page.locator("[data-knowledge-status]")).to_have_attribute("data-feedback", "loading")
    expect(tiles.first).to_have_text(original.replace("\n", " "), use_inner_text=True)
    assert pending
    pending[0].fulfill(status=200, content_type="application/json", body="{}")
    expect(page.locator("[data-knowledge-status]")).to_have_attribute("data-feedback", "error")
    expect(tiles.first).to_be_visible()
    expect(query).to_have_value("回撤")
    page.unroute(pattern)
    page.get_by_role("button", name="重新检索").click()
    expect(page.locator("[data-knowledge-status]")).to_have_attribute("data-feedback", "ready")
    expect(query).to_be_focused()
    expect(page.get_by_role("link", name="回撤、峰值与修复", exact=True)).to_be_visible()


def test_long_observation_table_updates_only_the_selected_row(http_app, observed_page):
    from playwright.sync_api import expect

    _, base = http_app
    page, artifacts, diagnostics = observed_page
    first = datetime(2020, 1, 1, tzinfo=UTC)
    rows = [
        {"id": f"observation-{i}", "time": (first + timedelta(days=i)).isoformat(), "open": 12,
         "high": 14, "low": 11, "close": 12 + i % 2, "volume": 808, "features": {}, "events": []}
        for i in range(2048)
    ]
    payload = {"schema_version": 1, "dataset": {"id": "test-observations", "fingerprint": "f" * 64}, "points": rows}
    page.route("**/api/research/series", lambda route: route.fulfill(json=payload))
    page.goto(base + "/research", wait_until="networkidle")
    points = page.locator("[data-research-point-table] [data-point-id]")
    expect(points).to_have_count(len(rows))
    measured = page.evaluate("""async () => {
      await document.fonts.ready;
      const table = document.querySelector('[data-research-point-table]');
      const rows = [...table.querySelectorAll('[data-point-id]')];
      const frame = () => new Promise(resolve => requestAnimationFrame(resolve));
      const idle = [], active = [], work = [];
      let now = await frame(), prior;
      for (let i=0; i<24; i++) { prior=now; now=await frame(); idle.push(now-prior); }
      for (let i=0; i<48; i++) {
        prior=now; now=await frame(); active.push(now-prior);
        const started=performance.now(); rows[37*i+1].click(); work.push(performance.now()-started);
      }
      return {idle, active, work, expected:rows[37*47+1].dataset.pointId};
    }""")
    selected = page.locator('[data-research-point-table] [aria-current="true"]')
    expect(selected).to_have_count(1)
    expect(selected).to_have_attribute("data-point-id", measured["expected"])
    assert "808" in page.locator("[data-research-inspector]").inner_text()

    def p95(values):
        return round(sorted(values)[int(.95 * (len(values) - 1))], 2)

    timings = {"observations": len(rows), "idle_median_ms": round(median(measured["idle"]), 2),
               "idle_p95_ms": p95(measured["idle"]), "active_p95_ms": p95(measured["active"]),
               "selection_p95_ms": p95(measured["work"])}
    diagnostics["metrics"]["observations"] = timings
    (artifacts / "motion-frames.json").write_text(json.dumps(
        {"schema_version": 1, "journey": "observation-selection", "summary": timings,
         "frames_ms": {"idle": measured["idle"], "active": measured["active"]}, "selection_ms": measured["work"]},
        indent=2), encoding="utf-8")
    assert timings["selection_p95_ms"] < 16.7, timings
    assert timings["active_p95_ms"] <= max(50, 3 * timings["idle_p95_ms"]), timings


def test_mobile_drawer_never_covers_first_paint_and_returns_in_dark_mode(http_app, observed_page):
    from playwright.sync_api import expect

    _, base = http_app
    page, _, diagnostics = observed_page
    page.set_viewport_size({"width": 375, "height": 812})
    page.emulate_media(color_scheme="dark", reduced_motion="no-preference")
    page.add_init_script("""window.hydrationFrames = [];
      function sample() {
        const root = document.querySelector('[data-shell-enhanced=true]');
        if (root) {
          const nav=root.querySelector('#shell-navigation');
          window.hydrationFrames.push({visible:getComputedStyle(nav).visibility, right:nav.getBoundingClientRect().right});
        }
        if (window.hydrationFrames.length < 18) requestAnimationFrame(sample);
      }
      requestAnimationFrame(sample);""")
    page.goto(base, wait_until="networkidle")
    page.wait_for_function("hydrationFrames.length >= 18")
    frames = page.evaluate("hydrationFrames")
    assert all(frame["visible"] == "hidden" and frame["right"] <= 0 for frame in frames), frames
    drawer = page.locator("#shell-navigation")
    opener = page.get_by_role("button", name="展开导航")
    opener.click()
    expect(drawer.get_by_role("button", name="关闭导航")).to_be_focused()
    assert drawer.evaluate("el => getComputedStyle(el).backgroundColor") == "rgb(32, 44, 37)"
    page.keyboard.press("Escape")
    expect(opener).to_be_focused()
    diagnostics["metrics"]["drawer_hydration_frames"] = frames


@pytest.mark.parametrize("route,button_text", [
    ("/research/pitch", "运行研究并核对五池"),
    ("/research/practice?lesson=momentum", "用合成样例演算"),
], ids=["pitch", "practice"])
def test_pending_native_post_responds_once_and_restores_on_back(http_app, observed_page, route, button_text):
    from urllib.parse import parse_qs

    from playwright.sync_api import expect

    _, base = http_app
    page, _, _ = observed_page
    page.goto(base + route, wait_until="networkidle")
    button = page.get_by_role("button", name=button_text, exact=True)
    expect(button).to_be_enabled()
    # Make the button own the CSRF field. A disabled or replaced submitter
    # would omit this value from the real POST and fail server validation.
    button.evaluate("""button => {
      const form = button.form, csrf = form.querySelector('[name=_csrf]');
      csrf.disabled = true; button.name = csrf.name; button.value = csrf.value;
      form.addEventListener('submit', () => requestAnimationFrame(() => {
        let duplicatePrevented = false;
        document.addEventListener('submit', e => { duplicatePrevented = e.defaultPrevented; }, {once:true});
        form.requestSubmit(button);
        requestAnimationFrame(() => requestAnimationFrame(() => {
          sessionStorage.setItem('test-native-wait', JSON.stringify({
            submitting: form.dataset.submitting, busy: button.getAttribute('aria-busy'),
            visual: getComputedStyle(button,'::after').content,
            note: form.querySelector('.native-submit-status').textContent,
            namePreserved: new FormData(form,button).get('_csrf') === csrf.value,
            duplicatePrevented
          }));
        }));
      }), {once:true});
    }""")
    writes = []
    pattern = "**" + route.split("?")[0] + "*"

    def slow_post(request):
        if request.request.method == "POST":
            writes.append(parse_qs(request.request.post_data).get("_csrf"))
            # Simulate a slow native POST while Chromium keeps painting the old document.
            time.sleep(.8)
        request.continue_()

    page.route(pattern, slow_post)
    button.click()
    page.wait_for_url("**/*ref=*")
    measured = page.evaluate("JSON.parse(sessionStorage.getItem('test-native-wait'))")
    assert measured and measured["submitting"] == "true" and measured["busy"] == "true"
    assert "正在核对" in measured["visual"] and measured["note"] == "正在核对…"
    assert measured["namePreserved"] and measured["duplicatePrevented"] and len(writes) == 1 and writes[0]
    assert page.get_by_role("main").is_visible()
    page.go_back()
    expect(page.get_by_role("button", name=button_text, exact=True)).to_be_enabled()
    assert page.locator('form[data-submitting=true]').count() == 0
    assert len(writes) == 1


def test_escape_releases_a_slow_submission_and_keeps_the_question(http_app, observed_page):
    from playwright.sync_api import expect

    _, base = http_app
    page, _, _ = observed_page
    page.goto(base + "/research/pitch", wait_until="networkidle")
    form = page.get_by_role("form", name="形成研究 Pitch")
    button = form.get_by_role("button", name="运行研究并核对五池")
    question = form.locator("[name=question]")
    original = question.input_value()

    def stop_while_loading(request):
        # The native browser is still showing the current document here.
        page.keyboard.press("Escape")
        request.abort()

    page.route("**/research/pitch", stop_while_loading)
    button.click(no_wait_after=True)
    expect(page.locator(".native-submit-visible")).to_have_text("已停止等待。")
    expect(question).to_have_value(original)
    assert form.get_attribute("data-submitting") is None
    expect(button).to_be_enabled()
