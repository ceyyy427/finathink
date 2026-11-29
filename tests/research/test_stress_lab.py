import json
import os
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from urllib.parse import urlencode

import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication, create_server
from finahinking.p8_2.contracts import DatasetSnapshot, MarketObservation
from finahinking.research.lab_inputs import format_example
from finahinking.research.lab_notebook import (
    differences,
    recent_experiments,
    record_experiment,
    replay,
)
from finahinking.research.stress_lab import calculate
from finahinking.research.stress_lab_routes import API, BASE

DAY = datetime(2026, 1, 1, tzinfo=UTC)


def prices(times=31):
    rows = []
    for asset, hour in (("AAA", 9), ("FUND", 16)):
        for index in range(times):
            time = DAY + timedelta(days=index, hours=hour)
            close = [100, 80, 72][min(2, index)] if asset == "AAA" else 100
            rows.append(MarketObservation(asset, time, close, close, close, close,
                                          available_at=time + timedelta(minutes=5), suspended=False))
    return DatasetSnapshot("user-stock-and-etf", tuple(rows), mode="CAPTURED",
                           provenance={"asset_classes": {"AAA": "EQUITY", "FUND": "ETF"},
                                       "units": {"price_currency": "CNY", "volume_unit": "shares"},
                                       "adjustment": "RAW"})


def inputs(snapshot, *, first=(60, -20), second=(25, 4), cash=15, budget=5.5):
    return {"snapshot_ref": snapshot.fingerprint, "as_of": snapshot.as_of.isoformat(),
            "holdings": [
                {"instrument": asset, "weight_pct": weight, "shock_pct": shock}
                for asset, (weight, shock) in (("AAA", first), ("FUND", second))],
            "cash_pct": cash, "loss_budget_pct": budget}


def test_hand_calculated_tail_scenario_attribution_concentration_and_reverse():
    snapshot = prices()
    result = calculate(snapshot, inputs(snapshot))
    history, coverage = result["historical"], result["coverage"]
    # 30 return intervals. Two portfolio losses of 12 and 6 percent, followed by 28 zeros.
    assert coverage["return_intervals"] == 30 and coverage["common_dates"] == 31
    assert history["status"] == "AVAILABLE" and history["var_pct"] == pytest.approx(6)
    assert history["es_pct"] == pytest.approx((12 + .5 * 6) / 1.5)
    assert history["worst_interval"]["start"] == "2026-01-01"
    assert history["worst_interval"]["return_pct"] == pytest.approx(-12)
    assert (coverage["first_return_start"], coverage["last_return_end"]) == ("2026-01-01", "2026-01-31")
    scenario = result["scenario"]
    assert scenario["return_pct"] == -11
    assert [row["contribution_pct"] for row in scenario["attribution"]] == [-12, 1, 0]
    assert sum(row["contribution_pct"] for row in scenario["attribution"]) == scenario["return_pct"]
    assert scenario["budget_status"] == "OVER" and scenario["budget_headroom_pct"] == -5.5
    assert result["concentration"]["hhi"] == pytest.approx(.6 ** 2 + .25 ** 2 + .15 ** 2)
    assert result["concentration"]["class_weights_pct"] == {"EQUITY": 60, "ETF": 25, "CASH": 15}
    reverse = result["reverse_stress"]
    assert reverse["status"] == "REACHABLE" and reverse["required_scale"] == .5
    assert reverse["max_scale"] == 5 and reverse["max_loss_pct"] == 55
    assert [p["shock_pct"] for p in reverse["required_shocks"]] == [-10, 2]
    assert result["data_mode"] == "CAPTURED" and result["price_currency"] == "CNY"


def test_visibility_calendar_and_suspension_break_intervals_without_bridging():
    original = prices(9)
    cutoff = DAY + timedelta(days=6, hours=18)
    rows = []
    for row in original.observations:
        day = row.timestamp.day
        if row.instrument == "FUND":
            if day == 2:
                row = replace(row, available_at=cutoff + timedelta(days=15))
            if day == 4:
                row = replace(row, suspended=True)
        rows.append(row)
    snapshot = replace(original, observations=tuple(rows))
    values = {**inputs(snapshot), "as_of": cutoff.isoformat()}
    result = calculate(snapshot, values)
    coverage = result["coverage"]
    assert coverage["visible_dates"] == 7 and coverage["common_dates"] == 5
    assert coverage["return_intervals"] == 2 and coverage["skipped_intervals"] == 4
    assert (coverage["first_return_start"], coverage["last_return_end"]) == ("2026-01-05", "2026-01-07")
    assert coverage["by_instrument"][1] == {
        "instrument": "FUND", "visible_dates": 6, "usable_dates": 5, "suspended_dates": 1,
        "unknown_suspension_dates": 0, "first_usable_date": "2026-01-01", "last_usable_date": "2026-01-07",
    }
    assert result["historical"]["status"] == "INSUFFICIENT_HISTORY"
    assert result["historical"]["var_pct"] is None and result["historical"]["es_pct"] is None
    # Late publication, a future-only record, and a suspended mark cannot move today's receipt.
    changed = tuple(replace(row, high=100000, close=99999)
                    if row.timestamp > cutoff or row.available_at > cutoff or row.suspended else row
                    for row in rows)
    later = replace(snapshot, observations=changed)
    assert calculate(later, {**values, "snapshot_ref": later.fingerprint}) == result


def test_snapshot_boundary_caps_a_later_screen_clock_and_unknown_marks_are_visible_as_gaps():
    original = prices(8)
    boundary = DAY + timedelta(days=4, hours=20)
    snapshot = replace(original, as_of=boundary, observations=tuple(
        replace(row, suspended=None) if row.instrument == "AAA" and row.timestamp.day == 4 else row
        for row in original.observations))
    later = (DAY + timedelta(days=7, hours=20)).isoformat()
    result = calculate(snapshot, {**inputs(snapshot), "as_of": later})
    assert result["visibility_cutoff"] == boundary.isoformat()
    coverage = result["coverage"]
    assert coverage["last_common_date"] == "2026-01-05" and coverage["last_common_age_days"] == 3
    assert coverage["return_intervals"] == 2 and coverage["by_instrument"][0]["unknown_suspension_dates"] == 1
    assert result["historical"] == calculate(snapshot, inputs(snapshot))["historical"]


def test_individual_asset_floor_constrains_the_joint_scenario():
    snapshot = prices(2)
    values = inputs(snapshot, first=(10, -80), second=(80, -5), cash=10, budget=15)
    outcome = calculate(snapshot, values)["reverse_stress"]
    assert outcome["binding_instruments"] == ["AAA"]
    assert outcome["required_scale"] == outcome["max_scale"] == 1.25
    assert outcome["required_shocks"] == [{"instrument": "AAA", "shock_pct": -100.0},
                                           {"instrument": "FUND", "shock_pct": -6.25}]
    over = calculate(snapshot, {**values, "loss_budget_pct": 15.0001})["reverse_stress"]
    assert over["status"] == "BEYOND_ASSET_FLOOR" and over["max_loss_pct"] == 15
    assert not over["attainable"] and over["required_scale"] is None and over["required_shocks"] == []
    # An unheld security cannot bind the scaling direction.
    inactive = inputs(snapshot, first=(100, -5), second=(0, -100), cash=0, budget=100)
    boundary = calculate(snapshot, inactive)["reverse_stress"]
    assert boundary["required_scale"] == 20 and boundary["binding_instruments"] == ["AAA"]


def test_roundoff_in_equal_weights_preserves_the_exact_total_loss_boundary():
    original = prices(2)
    third = tuple(replace(row, instrument="THIRD") for row in original.observations if row.instrument == "AAA")
    snapshot = replace(original, observations=original.observations + third,
                       provenance={**original.provenance, "asset_classes": {
                           **original.provenance["asset_classes"], "THIRD": "EQUITY"}})
    for share in (100 / 3, 33.33333333333333):
        values = {**inputs(snapshot), "cash_pct": 0, "loss_budget_pct": 100, "holdings": [
            {"instrument": asset, "weight_pct": share, "shock_pct": -100} for asset in snapshot.instruments]}
        result = calculate(snapshot, values)
        assert result["scenario"]["return_pct"] == -100 and result["scenario"]["budget_status"] == "AT"
        assert result["reverse_stress"]["required_scale"] == 1 and result["reverse_stress"]["max_loss_pct"] == 100


def test_all_cash_positive_and_zero_sensitivity_have_explicit_outcomes():
    snapshot = prices(2)
    cash = {**inputs(snapshot), "holdings": [], "cash_pct": 100}
    result = calculate(snapshot, cash)
    assert result["historical"]["status"] == "CASH_ONLY" and result["historical"]["es_pct"] == 0
    assert result["coverage"]["return_intervals"] == 0
    assert result["concentration"]["hhi"] == 1 and result["scenario"]["return_pct"] == 0
    assert result["reverse_stress"]["status"] == "ZERO_SENSITIVITY"
    neutral = inputs(snapshot, first=(50, -10), second=(50, 10), cash=0)
    assert calculate(snapshot, neutral)["reverse_stress"]["status"] == "ZERO_SENSITIVITY"
    gain = inputs(snapshot, first=(50, 25), second=(50, -10), cash=0)
    assert calculate(snapshot, gain)["reverse_stress"]["status"] == "NON_LOSS_DIRECTION"
    zero = calculate(snapshot, {**gain, "loss_budget_pct": 0})["reverse_stress"]
    assert zero["status"] == "ZERO_BUDGET" and zero["required_scale"] == 0 and zero["attainable"]


def test_comparing_portfolios_keeps_the_currency_and_securities_matched_by_identity():
    snapshot = prices(3)
    before = calculate(snapshot, inputs(snapshot))
    after = calculate(snapshot, inputs(snapshot, first=(75, -20), second=(0, 4), cash=25))
    changes = differences(before["scenario"]["attribution"], after["scenario"]["attribution"])
    changed = {tuple(item["field"]): item for item in changes["items"]}
    assert changed[("CASH/CNY", "weight_pct")]["delta"] == 10
    assert changed[("AAA", "weight_pct")]["delta"] == 15
    assert changed[("FUND",)]["change"] == "removed"


@pytest.mark.parametrize("field,value", [
    ("cash_pct", 25), ("cash_pct", True), ("cash_pct", "15"), ("loss_budget_pct", -1),
    ("loss_budget_pct", 101), ("loss_budget_pct", float("nan")), ("loss_budget_pct", float("inf")),
    ("as_of", "2026-01-01"), ("as_of", "now"), ("as_of", "2026-02-30T16:00Z"),
    ("snapshot_ref", "0" * 64), ("holdings", {}), ("extra", "unexpected"),
])
def test_strict_input_units_numbers_identity_and_time(field, value):
    snapshot = prices(3)
    with pytest.raises(ValueError):
        calculate(snapshot, {**inputs(snapshot), field: value})


def test_wrong_class_price_basis_units_duplicate_unpublished_and_invalid_shocks():
    original = prices(3)
    for metadata in [
        {"asset_classes": {"AAA": "FUTURE", "FUND": "ETF"}},
        {"units": {"price_currency": "UNKNOWN", "volume_unit": "shares"}},
        {"units": {"price_currency": ["USD", "CNY"], "volume_unit": "shares"}},
        {"adjustment": "UNKNOWN"},
    ]:
        snapshot = replace(original, provenance={**original.provenance, **metadata})
        with pytest.raises(ValueError):
            calculate(snapshot, inputs(snapshot))
    values = inputs(original)
    first, second = values["holdings"]
    for field, value in [("instrument", "OUTSIDE"), ("instrument", "FUND"), ("shock_pct", -100.01),
                         ("shock_pct", "5%"), ("weight_pct", -4), ("weight_pct", False)]:
        with pytest.raises(ValueError):
            calculate(original, {**values, "holdings": [{**first, field: value}, second]})
    unpublished = replace(original, observations=tuple(
        replace(row, available_at=None) if row.instrument == "FUND" else row
        for row in original.observations))
    with pytest.raises(ValueError, match="没有已公开"):
        calculate(unpublished, inputs(unpublished))


class FormParser(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.values = {}
        self.links = []
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "input" and values.get("name"):
            self.values.setdefault(values["name"], values.get("value", ""))
        if tag == "a" and values.get("href"):
            self.links.append(values["href"])


@pytest.fixture
def app(tmp_path):
    app = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "stress.sqlite")))
    yield app
    app.close()


def test_native_and_json_sample_run_and_exact_notebook_replay(app):
    before = set(app.artifact_root.rglob("*"))
    assert app.route("GET", BASE)[0] == 200
    assert set(app.artifact_root.rglob("*")) == before and recent_experiments(app)[0] == []
    assert app.route("POST", API + "/sample", body={})[0] == 403
    token = {"_csrf": app.csrf_token}
    assert app.route("GET", API)[0] == 405
    assert app.route("POST", API + "/sample", body={**token, "unexpected": 1})[0] == 422
    status, _, sample = app.route("POST", API + "/sample", body=token)
    assert status == 200 and sample["mode"] == "SAMPLE"
    assert not recent_experiments(app)[0]
    status, _, sample_page = app.route("POST", BASE, body={**token, "action": "sample"})
    assert status == 200 and "公开合成样例" in sample_page and not recent_experiments(app)[0]
    form = FormParser(sample_page).values
    status, _, page = app.route("POST", BASE, body=form)
    assert status == 200 and "含现金 HHI" in page and "多大的冲击会触及预算" in page
    assert "历史数据覆盖" in page and "原始收盘价" in page
    saved = recent_experiments(app)[0]
    assert len(saved) == 1 and f'/research/notebook?ref={saved[0]["experiment_ref"]}' in FormParser(page).links
    body = {**sample["inputs"], **token}
    status, _, receipt = app.route("POST", API, body=body)
    assert status == 201 and receipt["experiment_ref"] == saved[0]["experiment_ref"]
    assert receipt["kind"] == "stress" and replay(app, receipt["experiment_ref"])["status"] == "MATCH"
    form["cash_pct"] = "21"
    status, _, failed = app.route("POST", BASE, body=form)
    assert status == 422 and 'role="alert"' in failed and FormParser(failed).values["cash_pct"] == "21.0"
    assert app.route("POST", API, body={**body, "cash_pct": "20"})[0] == 422
    assert len(recent_experiments(app)[0]) == 1


def test_screener_handoff_is_read_only_and_limited_to_the_actual_candidates(app):
    snapshot = prices(3)
    app.research_service.snapshots.save(snapshot)
    as_of = "2026-01-02T18:00:00+00:00"
    screen = record_experiment(app, "screen", {"snapshot_ref": snapshot.fingerprint, "as_of": as_of},
                               {"rows": [{"instrument": "FUND"}, {"instrument": "AAA"}]})
    ref = screen["experiment_ref"]
    def enter(assets=()):
        return app.route("GET", BASE + "?" + urlencode([("from_screen", ref), *(("instrument", a) for a in assets)]))
    status, _, page = enter(["AAA"])
    assert status == 200 and "等权预填" in page and "组合压力结果" not in page
    assert '从这份快照另选研究日期' in page and f'name="as_of" value="{as_of}" readonly' in page
    form = FormParser(page).values
    assert form["snapshot_ref"] == snapshot.fingerprint and form["as_of"] == as_of
    invalid = app.route("POST", BASE, body={**form, "as_of": "2026-01-01T18:00:00Z"})
    assert invalid[0] == 422 and "继承实验需要沿用" in invalid[2]
    assert float(form["weight.AAA"]) == 100 and float(form["weight.FUND"]) == 0
    both = FormParser(enter()[2]).values
    assert float(both["weight.AAA"]) == float(both["weight.FUND"]) == 50
    assert enter(["OTHER"])[0] == 422 and enter(["AAA", "AAA"])[0] == 422
    assert app.route("GET", BASE + "?from_screen=incorrect")[0] == 422
    assert app.route("GET", BASE + "?from_screen=" + "f" * 64)[0] == 404
    assert len(recent_experiments(app)[0]) == 1


def test_mobile_native_screen_handoff_and_sparse_personal_snapshot(app):
    playwright = pytest.importorskip("playwright.sync_api")
    server = create_server(app, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    address = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with playwright.sync_playwright() as api:
            try:
                browser = api.chromium.launch()
            except playwright.Error:
                if os.environ.get("FINATHINK_REQUIRE_BROWSER") == "1":
                    raise
                pytest.skip("Chromium is unavailable")
            try:
                page = browser.new_page(java_script_enabled=False, viewport={"width": 390, "height": 844})
                page.goto(address + "/research/screener")
                page.get_by_role("button", name="准备合成样例").click()
                as_of = datetime.fromisoformat(page.locator('[name="as_of"]').input_value())
                later = (as_of + timedelta(days=1)).isoformat()
                page.locator('[name="as_of"]').fill(later)
                page.get_by_role("button", name="运行筛选并保存").click()
                for checkbox in page.locator('input[name="instrument"]').all():
                    checkbox.set_checked(checkbox.input_value() in ("EQ-A", "ETF-A"))
                before = len(recent_experiments(app)[0])
                page.get_by_role("button", name="将所选标的带入组合实验").focus()
                page.keyboard.press("Enter")
                page.get_by_role("heading", name="持仓与情景").wait_for()
                assert page.locator('[name="as_of"]').input_value() == later
                assert len(recent_experiments(app)[0]) == before
                for asset in ("EQ-A", "ETF-A"):
                    assert float(page.get_by_label(f"{asset} 持仓权重百分数", exact=True).input_value()) == 50
                page.get_by_label("EQ-A 持仓权重百分数", exact=True).fill("60")
                page.get_by_label("ETF-A 持仓权重百分数", exact=True).fill("20")
                page.get_by_label("EQ-A 假设涨跌百分数", exact=True).fill("-80")
                page.get_by_label("ETF-A 假设涨跌百分数", exact=True).fill("-5")
                page.locator('[name="cash_pct"]').fill("20")
                page.locator('[name="loss_budget_pct"]').fill("61.25")
                page.get_by_role("button", name="运行压力实验").click()
                assert "-49%" in page.locator(".lab-facts").inner_text()
                assert "1.25 倍" in page.locator("#stress-reverse").locator("..").inner_text()
                assert "1 个日历日" in page.locator(".lab-results").inner_text()
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                page.get_by_role("link", name="查看本次实验档案").click()
                page.get_by_role("button", name="用冻结输入复算").click()
                page.get_by_role("heading", name="复算一致").wait_for()

                document = format_example()
                document["records"] = [row for row in document["records"]
                                       if not (row["instrument"] == "ETF-A" and row["timestamp"][:10] == "2026-04-07")]
                page.goto(address + "/research/data-intake")
                page.get_by_label("行情 JSON").fill(json.dumps(document, ensure_ascii=False))
                page.get_by_role("button", name="预览数据覆盖").click()
                page.get_by_role("button", name="冻结这份预览").click()
                page.get_by_role("link", name="检验持仓风险").click()
                for asset in ("EQ-A", "ETF-A"):
                    page.get_by_label(f"{asset} 持仓权重百分数", exact=True).fill("50")
                    page.get_by_label(f"{asset} 假设涨跌百分数", exact=True).fill("-10")
                page.locator('[name="cash_pct"]').fill("0")
                page.get_by_role("button", name="运行压力实验").click()
                result = page.locator(".lab-results").inner_text()
                assert "CAPTURED" in result and "共取得 1 段收益" in result and "跳过 2 段" in result
                assert "样本不足" in result and "-10%" in result
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
