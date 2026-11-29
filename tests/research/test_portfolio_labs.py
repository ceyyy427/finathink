import math
import os
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from finahinking.local_app import LocalAppConfig, LocalApplication, create_server
from finahinking.p8_2.contracts import DatasetSnapshot, MarketObservation
from finahinking.research import benchmark_lab, diversification_lab
from finahinking.research.lab_inputs import lab_sample
from finahinking.research.lab_notebook import (
    compare,
    digest,
    recent_experiments,
    record_experiment,
    replay,
)
from finahinking.research.portfolio_daily import PortfolioInputError
from finahinking.research.stress_lab import calculate as stress
from finahinking.research.stress_lab_routes import _defaults as stress_defaults

DAY = datetime(2026, 1, 5, 16, tzinfo=UTC)


def prices(series, *, day_offsets=None):
    rows = []
    for asset, closes in sorted(series.items()):
        for i, close in enumerate(closes):
            if close is None:
                continue
            stamp = DAY + timedelta(days=i if day_offsets is None else day_offsets[i])
            rows.append(MarketObservation(asset, stamp, close, close, close, close,
                                          available_at=stamp + timedelta(minutes=15), suspended=False))
    return DatasetSnapshot("my-frozen-portfolio", tuple(rows), mode="CAPTURED", provenance={
        "asset_classes": {a: "ETF" if a == "B" else "EQUITY" for a in series},
        "units": {"price_currency": "CNY", "volume_unit": "shares"}, "adjustment": "RAW"})


def inputs(snapshot, weights, *, benchmark=None):
    value = {"snapshot_ref": snapshot.fingerprint, "as_of": snapshot.as_of.isoformat(),
             "cash_pct": 100 - sum(weights.values()), "holdings": [
                 {"instrument": name, "weight_pct": w} for name, w in weights.items()]}
    if benchmark is not None:
        value["benchmark"] = benchmark
    return value


def test_benchmark_mean_compound_tracking_and_both_additive_attributions_by_hand():
    snapshot = prices({"A": [100, 110, 99], "B": [100, 100, 110]})
    raw = inputs(snapshot, {"B": 30, "A": 50}, benchmark="B")
    clean, result = benchmark_lab.evaluate(snapshot, raw)
    assert [r["instrument"] for r in clean["holdings"]] == ["A", "B"]
    assert benchmark_lab.calculate(snapshot, clean) == result
    assert result["data_mode"] == "CAPTURED" and result["price_basis"] == "RAW"
    assert result["summary"] == {
        "status": "AVAILABLE", "portfolio_mean_pct": 1.5, "benchmark_mean_pct": 5,
        "excess_mean_pct": -3.5, "tracking_error_pct": pytest.approx(17 / math.sqrt(2)), "sample_denominator": 1}
    assert result["coverage"]["segments"] == [
        {"start": "2026-01-05", "end": "2026-01-07", "return_intervals": 2, "portfolio_return_pct": 2.9,
         "benchmark_return_pct": 10, "excess_return_pct": -7.1}]
    assert [r["asset_class"] for r in result["attribution"]] == ["EQUITY", "ETF", "CASH"]
    assert [r["excess_contribution_pct"] for r in result["attribution"]] == [0, -3.5, 0]
    # Stock A earns +5 pp at NAV 1 and loses 5.25 pp at NAV 1.05.
    assert [r["portfolio_contribution_pct"] for r in result["latest_segment_attribution"]] == [-.25, 3.15, 0]
    for p, b, excess, rows in ((1.5, 5, -3.5, result["attribution"]),
                                (2.9, 10, -7.1, result["latest_segment_attribution"])):
        for target, field in ((p, "portfolio"), (b, "benchmark"), (excess, "excess")):
            assert sum(r[field + "_contribution_pct"] for r in rows) == pytest.approx(target)


def test_benchmark_invested_in_itself_and_cash_or_unheld_benchmark():
    snapshot = prices({"A": [100, 110, 99], "B": [100, 100, 110]})
    identical = benchmark_lab.calculate(snapshot, inputs(snapshot, {"B": 100}, benchmark="B"))
    assert identical["summary"]["tracking_error_pct"] == identical["summary"]["excess_mean_pct"] == 0
    assert identical["coverage"]["segments"][0]["excess_return_pct"] == 0
    cash = benchmark_lab.calculate(snapshot, inputs(snapshot, {}, benchmark="B"))
    assert cash["summary"]["portfolio_mean_pct"] == 0 and cash["summary"]["excess_mean_pct"] == -5
    assert cash["summary"]["tracking_error_pct"] == pytest.approx(10 / math.sqrt(2))
    assert cash["attribution"][0]["instrument"] == "B" and cash["attribution"][0]["weight_pct"] == 0
    assert cash["attribution"][1]["instrument"] == "CASH/CNY" and cash["attribution"][1]["weight_pct"] == 100
    assert cash["coverage"]["segments"][0]["excess_return_pct"] == -10


def test_late_suspended_missing_and_unconfirmed_weekdays_break_compounding():
    data = {"A": [100, 110, 900, 95, None, 50, 55], "B": [100, 120, 500, 90, None, 40, 44],
            "C": [50, 51, 52, 53, 54, 55, 56]}
    original = prices(data)
    cutoff = DAY + timedelta(days=7, hours=1)
    rows = []
    for row in original.observations:
        if row.instrument == "B" and row.timestamp.day == 7:
            row = replace(row, available_at=cutoff + timedelta(days=2))
        if row.instrument == "A" and row.timestamp.day == 8:
            row = replace(row, suspended=True)
        rows.append(row)
    snapshot = replace(original, observations=tuple(rows), as_of=cutoff)
    values = {**inputs(snapshot, {"A": 60, "B": 30}), "as_of": (cutoff + timedelta(days=2)).isoformat()}
    a = benchmark_lab.calculate(snapshot, {**values, "benchmark": "B"})
    d = diversification_lab.calculate(snapshot, values)
    assert a["visibility_cutoff"] == cutoff.isoformat()
    for result in (a, d):
        c = result["coverage"]
        assert c["visible_dates"] == 7 and c["common_dates"] == 4
        assert c["intervals"] == [["2026-01-05", "2026-01-06"], ["2026-01-10", "2026-01-11"]]
        assert c["skipped_intervals"] == 4 and c["by_instrument"][0]["suspended_dates"] == 1
    assert [s["portfolio_return_pct"] for s in a["coverage"]["segments"]] == [12, 9]
    assert a["latest_segment_attribution"][0]["portfolio_contribution_pct"] == 6
    changed_rows = tuple(replace(r, high=9999, close=9999) if r.suspended or r.available_at > cutoff else r for r in rows)
    changed = replace(snapshot, observations=changed_rows)
    assert benchmark_lab.calculate(changed, {**values, "benchmark": "B", "snapshot_ref": changed.fingerprint}) == a
    # Thursday to the following Monday crosses an unobserved Friday; the next
    # Friday to Monday spans only a regular weekend. Never merge the two.
    sparse = prices({"A": [100, 101, 150, 160, 176]}, day_offsets=[2, 3, 7, 11, 14])
    result = benchmark_lab.calculate(sparse, inputs(sparse, {"A": 100}, benchmark="A"))
    coverage = result["coverage"]
    assert coverage["intervals"] == [["2026-01-07", "2026-01-08"], ["2026-01-16", "2026-01-19"]]
    assert coverage["unconfirmed_calendar_intervals"] == 2 and coverage["max_interval_calendar_days"] == 3
    assert len(coverage["segments"]) == 2


def test_latest_visible_observation_per_utc_day_and_unknown_status():
    s = prices({"A": [10, 20, 30, 45], "B": [100, 110, 121, 121]})
    noon = replace(s.observations[0], timestamp=DAY - timedelta(hours=2),
                   available_at=DAY - timedelta(hours=1), low=1, open=1, close=1)
    rows = (noon, *s.observations)
    rows = tuple(replace(r, suspended=None) if r.instrument == "A" and r.timestamp.day == 7 else r for r in rows)
    s = replace(s, observations=rows)
    r = benchmark_lab.calculate(s, inputs(s, {"A": 100}, benchmark="B"))
    assert r["summary"]["portfolio_mean_pct"] == 100 and r["summary"]["tracking_error_pct"] is None
    assert r["summary"]["status"] == "ONE_INTERVAL" and r["coverage"]["by_instrument"][0]["unknown_suspension_dates"] == 1
    # A benchmark entirely unavailable as of the research clock can produce no returns.
    late = replace(s, observations=tuple(replace(r, available_at=None) if r.instrument == "B" else r for r in rows))
    r = benchmark_lab.calculate(late, inputs(late, {"A": 100}, benchmark="B"))
    assert r["summary"]["status"] == "NO_COMMON_INTERVALS"
    assert r["summary"]["excess_mean_pct"] is None and r["latest_segment_attribution"] == []


def test_correlation_euler_and_negative_contribution_use_one_sample_covariance():
    snapshot = prices({"A": [100, 110, 99], "B": [100, 95, 99.75]})
    raw = inputs(snapshot, {"A": 60, "B": 40})
    clean, result = diversification_lab.evaluate(snapshot, raw)
    assert diversification_lab.calculate(snapshot, clean) == result
    corr = result["correlation"]
    assert corr["instruments"] == ["A", "B", "CASH/CNY"]
    assert corr["matrix"] == [[1, -1, None], [-1, 1, None], [None, None, None]]
    assert result["covariance_pct2"] == [[200, -100, 0], [-100, 50, 0], [0, 0, 0]]
    s, rows = result["summary"], result["attribution"]
    assert s["sample_denominator"] == 1 and s["portfolio_volatility_pct"] == pytest.approx(4 * math.sqrt(2))
    assert s["weighted_standalone_volatility_pct"] == pytest.approx(8 * math.sqrt(2)) and s["diversification_ratio"] == 2
    assert [r["volatility_contribution_pct"] for r in rows] == pytest.approx([6 * math.sqrt(2), -2 * math.sqrt(2), 0])
    assert [r["contribution_share_pct"] for r in rows] == pytest.approx([150, -50, 0])
    assert sum(r["volatility_contribution_pct"] for r in rows) == pytest.approx(s["portfolio_volatility_pct"])


def test_perfect_positive_hedge_flat_cash_and_insufficient_samples_have_distinct_outcomes():
    same = prices({"A": [100, 110, 99], "B": [100, 105, 99.75], "Z": [100, 100, 100]})
    r = diversification_lab.calculate(same, inputs(same, {"A": 30, "B": 40, "Z": 10}))
    assert r["correlation"]["matrix"][0] == [1, 1, None, None]
    assert r["summary"]["diversification_ratio"] == 1
    assert r["attribution"][2]["standalone_volatility_pct"] == r["attribution"][2]["volatility_contribution_pct"] == 0
    different = prices({"A": [100, 110, 99], "B": [100, 90, 99]})
    r = diversification_lab.calculate(different, inputs(different, {"A": 50, "B": 50}))
    assert r["summary"]["status"] == "ZERO_PORTFOLIO_VOLATILITY"
    assert r["summary"]["diversification_ratio"] is None and r["summary"]["portfolio_volatility_pct"] == 0
    assert r["attribution"][0]["volatility_contribution_pct"] is None and r["correlation"]["matrix"][0][1] == -1
    flat = diversification_lab.calculate(same, inputs(same, {"Z": 100}))
    assert flat["summary"]["status"] == "ZERO_PORTFOLIO_VOLATILITY" and flat["summary"]["weighted_standalone_volatility_pct"] == 0
    assert flat["correlation"]["matrix"] == [[None, None], [None, None]]
    cash = diversification_lab.calculate(same, inputs(same, {}))
    assert cash["summary"]["status"] == "CASH_ONLY" and cash["summary"]["portfolio_volatility_pct"] == 0
    assert cash["correlation"] == {"instruments": ["CASH/CNY"], "matrix": [[None]]}
    assert cash["attribution"][0]["volatility_contribution_pct"] == 0 and cash["coverage"]["return_intervals"] == 0
    short = prices({"A": [100, 110]})
    x = diversification_lab.calculate(short, inputs(short, {"A": 100}))
    assert x["summary"]["status"] == "INSUFFICIENT_INTERVALS" and x["summary"]["portfolio_volatility_pct"] is None
    assert x["correlation"]["matrix"][0][0] is None


@pytest.mark.parametrize("field,invalid", [
    ("cash_pct", True), ("cash_pct", "100"), ("cash_pct", -1), ("cash_pct", math.nan),
    ("holdings", [{"instrument": "A", "weight_pct": 1}] * 21),
    ("holdings", [{"instrument": "A", "weight_pct": 50}, {"instrument": "A", "weight_pct": 50}]),
    ("holdings", [{"instrument": "A", "weight_pct": 50, "shock_pct": 5}]),
    ("holdings", [{"instrument": "OUT", "weight_pct": 100}]), ("holdings", [{"instrument": "A", "weight_pct": -1}]),
    ("as_of", "2026-01-06"), ("as_of", "2026-02-30T16:00Z"), ("snapshot_ref", "0" * 64),
    ("benchmark", "OUT"), ("benchmark", True), ("foo", 5)])
def test_input_shape_limits_and_currency_security_declaration(field, invalid):
    s = prices({"A": [100, 110]})
    with pytest.raises(ValueError):
        benchmark_lab.calculate(s, {**inputs(s, {"A": 100}, benchmark="A"), field: invalid})


def test_benchmark_and_holdings_both_require_raw_prices_currency_and_declared_classes():
    s = prices({"A": [100, 110], "B": [100, 101]})
    for provenance in ({"asset_classes": {"A": "EQUITY", "B": "INDEX"}}, {"asset_classes": {}},
                       {"adjustment": "UNKNOWN"}, {"units": {"price_currency": "UNKNOWN", "volume_unit": "shares"}},
                       {"units": {"price_currency": ["CNY", "USD"], "volume_unit": "shares"}}):
        bad = replace(s, provenance={**s.provenance, **provenance})
        with pytest.raises(PortfolioInputError):
            benchmark_lab.calculate(bad, inputs(bad, {"A": 100}, benchmark="B"))
        with pytest.raises(PortfolioInputError):
            diversification_lab.calculate(bad, inputs(bad, {"B": 100}))
    overflow = prices({"A": [1e-300, 1e300]})
    with pytest.raises(PortfolioInputError, match="数值范围"):
        benchmark_lab.calculate(overflow, inputs(overflow, {"A": 100}, benchmark="A"))
    s = lab_sample()
    assert digest(stress(s, stress_defaults(s, sample=True))) == "9d38386c6ecbce742df366460f554ad36dce61fb5c7039ac2d63a69767cf7ccd"


@pytest.fixture
def app(tmp_path):
    app = LocalApplication(LocalAppConfig(db_path=str(tmp_path / "portfolio.sqlite")))
    yield app
    app.close()


def test_native_get_no_write_json_csrf_lineage_scope_and_weight_variants(app):
    token = {"_csrf": app.csrf_token}
    files = set(app.artifact_root.rglob("*"))
    for lab in ("benchmark", "diversification"):
        base = "/research/" + lab
        assert app.route("GET", base)[0] == 200 and app.route("GET", "/api" + base)[0] == 405
        assert app.route("POST", "/api" + base + "/sample", body={})[0] == 403
        assert app.route("POST", "/api" + base + "/sample", body={**token, "x": 3})[0] == 422
    assert set(app.artifact_root.rglob("*")) == files
    s = lab_sample()
    app.research_service.snapshots.save(s)
    origin_inputs = stress_defaults(s, sample=True)
    origin = record_experiment(app, "stress", origin_inputs, stress(s, origin_inputs))
    ref = origin["experiment_ref"]
    case_path = "/research/benchmark?from_experiment=" + ref
    status, _, native = app.route("GET", case_path)
    assert status == 200 and 'name="source_ref"' in native and "自选基准比较结果" not in native
    assert app.route("GET", case_path + "&snapshot_ref=" + s.fingerprint)[0] == 422
    assert app.route("GET", "/research/benchmark?snapshot_ref=" + s.fingerprint)[0] == 200
    assert len(recent_experiments(app)[0]) == 1
    for lab in ("benchmark", "diversification"):
        api = "/api/research/" + lab
        status, _, sample = app.route("POST", api + "/sample", body=token)
        assert status == 200 and sample["mode"] == "SAMPLE"
        body = {**token, **sample["inputs"], "source_ref": ref}
        assert app.route("POST", api, body={**body, "as_of": "2026-01-05T16:15:00Z"})[0] == 422
        assert app.route("POST", api, body={**body, "snapshot_ref": "0" * 64})[0] == 422
        assert app.route("POST", api, body={**body, "source_ref": "f" * 64})[0] == 404
        assert app.route("POST", api, body={**body, "cash_pct": "20"})[0] == 422
        status, _, case = app.route("POST", api, body=body)
        assert status == 201 and case["source_ref"] == ref
        ref = case["experiment_ref"]
        assert app.route("POST", api, body=body)[2]["experiment_ref"] == ref
        assert replay(app, ref)["status"] == "MATCH"
    assert len(recent_experiments(app)[0]) == 3
    status, _, page = app.route("GET", "/research/benchmark?from_experiment=" + ref)
    assert status == 200 and '<option value="ETF-A" selected>' in page
    changed = {**body, "source_ref": ref, "holdings": [{"instrument": "EQ-A", "weight_pct": 20}], "cash_pct": 80}
    status, _, variant = app.route("POST", "/api/research/diversification", body=changed)
    assert status == 201 and compare(case, variant)["comparable"]
    loaded = app.route("GET", "/research/benchmark?from_experiment=" + variant["experiment_ref"])
    assert loaded[0] == 200 and '<option value="ETF-A" selected>' in loaded[2]
    other = LocalApplication(replace(app.config, principal_id="other-account", session_id="other-session"))
    try:
        assert other.route("GET", case_path)[0] == 404
        assert other.route("POST", "/api/research/diversification", body={**changed, "_csrf": other.csrf_token})[0] == 404
    finally:
        other.close()


def test_mobile_keyboard_no_js_pair_round_trip_and_replay(app):
    playwright = pytest.importorskip("playwright.sync_api")
    server = create_server(app, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with playwright.sync_playwright() as pw:
            try:
                browser = pw.chromium.launch()
            except playwright.Error:
                if os.environ.get("FINATHINK_REQUIRE_BROWSER") == "1":
                    raise
                pytest.skip("Chromium is unavailable")
            try:
                page = browser.new_page(java_script_enabled=False, viewport={"width": 360, "height": 780})
                page.goto(f"http://127.0.0.1:{server.server_address[1]}/research/stress")
                page.get_by_role("button", name="准备合成样例").click()
                page.get_by_role("button", name="运行压力实验").click()
                page.locator('a[href^="/research/benchmark?from_experiment="]').focus()
                page.keyboard.press("Enter")
                assert len(recent_experiments(app)[0]) == 1 and page.locator('[name="as_of"]').get_attribute("readonly") is not None
                assert page.get_by_role("combobox", name="自选基准", exact=True).input_value() == ""
                page.get_by_label("自选基准", exact=True).select_option("ETF-B")
                page.get_by_role("button", name="运行基准比较").click()
                page.get_by_role("heading", name="自选基准比较结果").wait_for()
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                page.get_by_role("link", name="用同一持仓做持仓分散化诊断").click()
                assert len(recent_experiments(app)[0]) == 2
                page.get_by_label("EQ-A 持仓权重百分数").fill("60")
                page.locator('[name="cash_pct"]').fill("10")
                page.get_by_role("button", name="运行分散化诊断").focus()
                page.keyboard.press("Enter")
                page.get_by_role("heading", name="持仓分散化诊断结果").wait_for()
                assert page.get_by_role("table", name="同一组区间上的收益相关").is_visible()
                assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
                page.get_by_role("link", name="用同一持仓做自选基准比较").click()
                assert page.get_by_label("自选基准", exact=True).input_value() == "ETF-B"
                assert float(page.locator('[name="cash_pct"]').input_value()) == 10
                assert len(recent_experiments(app)[0]) == 3
                page.get_by_role("button", name="运行基准比较").click()
                page.get_by_role("link", name="查看本次实验档案").click()
                page.get_by_role("button", name="用冻结输入复算").click()
                page.get_by_role("heading", name="复算一致").wait_for()
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_comparing_changed_assets_aligns_both_matrix_axes():
    snapshot = lab_sample()
    def experiment(assets):
        raw = inputs(snapshot, dict.fromkeys(assets, 50))
        raw["as_of"] = snapshot.as_of.isoformat()
        clean, result = diversification_lab.evaluate(snapshot, raw)
        return {"kind": "diversification", "version": 1, "experiment_ref": digest(clean),
                "inputs": clean, "result": result}

    first = experiment(["EQ-A", "EQ-B"])
    second = experiment(["EQ-B", "EQ-C"])
    changed = compare(first, second)
    assert changed["comparable"]
    matrix = [row for row in changed["results"]["items"] if row["field"][0] in ("correlation", "covariance_pct2")]
    assert matrix and all(row["change"] in ("added", "removed") and "delta" not in row for row in matrix)
    assert any("EQ-A" in row["field"] for row in matrix)
    assert any("EQ-C" in row["field"] for row in matrix)
