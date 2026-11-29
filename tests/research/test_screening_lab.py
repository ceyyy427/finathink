from dataclasses import replace
from math import sqrt

import pandas as pd
import pytest

from finahinking.p8_2.contracts import DatasetSnapshot, MarketObservation
from finahinking.research.screening_lab import ScreeningInputError, calculate

DATES = tuple(pd.date_range("2026-01-05T16:00:00Z", periods=3))
CUTOFF = "2026-01-07T17:00:00Z"
PARAMS = {"lookback": 2, "as_of": CUTOFF}
LIQUIDITY = {"momentum": 0, "volatility": 0, "liquidity": 1}


def bars(code, prices=(100, 110, 121), amounts=(999, 20, 40)):
    return [MarketObservation(code, date, price, price, price, price, volume=10,
                              amount=amount, available_at=date + pd.Timedelta(minutes=15), suspended=False)
            for date, price, amount in zip(DATES, prices, amounts, strict=True)]


def frozen(rows=None, *, units=None, classes=None, adjustment="RAW", as_of="2026-01-20T18:00:00Z"):
    if rows is None:
        rows = bars("A") + bars("B") + bars("C", (100, 120, 90), (999, 100, 120))
    return DatasetSnapshot("hand-screen", tuple(sorted(rows, key=lambda row: (row.instrument, row.timestamp))),
                           mode="SAMPLE", as_of=as_of,
                           provenance={"asset_classes": classes if classes is not None else {"A": "EQUITY", "B": "ETF", "C": "EQUITY"},
                                       "units": units if units is not None else {"price_currency": "CNY", "volume_unit": "shares"},
                                       "adjustment": adjustment})


def test_hand_calculated_ties_percentiles_contributions_and_changed_weights():
    snapshot = frozen()
    result = calculate(snapshot, PARAMS)
    a, b, c = result["rows"]
    assert [entry["instrument"] for entry in (a, b, c)] == ["A", "B", "C"]
    assert [entry["rank"] for entry in (a, b, c)] == [1, 1, 3]
    assert a["metrics"] == pytest.approx({"momentum": 0.21, "volatility": 0, "liquidity": 30})
    assert c["metrics"] == pytest.approx({"momentum": -0.1, "volatility": 0.45 / sqrt(2), "liquidity": 110})
    assert a["percentiles"] == {"momentum": 75, "volatility": 75, "liquidity": 25}
    assert a["contributions"] == {"momentum": 37.5, "volatility": 22.5, "liquidity": 5}
    assert [entry["score"] for entry in result["rows"]] == [65, 65, 20]
    assert all(sum(row["contributions"].values()) == pytest.approx(row["score"]) for row in result["rows"])
    assert result["worked_example"]["instrument"] == "A"
    evidence = result["worked_example"]["observations"]
    assert [row["turnover"] for row in evidence] == [None, 20, 40]
    assert [row["close"] for row in evidence] == [100, 110, 121]
    assert evidence[1]["return"] == pytest.approx(0.1)
    changed = calculate(snapshot, {**PARAMS, "weights": LIQUIDITY})
    assert changed["rows"][0]["instrument"] == "C"
    assert changed["rows"][0]["score"] == 100
    assert changed["rows"][0]["metrics"] == {"momentum": None, "volatility": None, "liquidity": 110}
    assert changed["window"]["required_days"] == 2


def test_future_publication_and_new_future_only_symbol_leave_entire_pit_result_unchanged():
    snapshot = frozen()
    late = replace(bars("A")[0], timestamp="2026-01-07T16:30:00Z", available_at="2026-01-08T02:00:00Z")
    future = replace(bars("A")[0], timestamp="2026-01-08T01:00:00Z", available_at="2026-01-07T16:45:00Z")
    unknown = replace(bars("NEVER_VISIBLE")[1], available_at=None)
    new = replace(bars("FUTURE_ONLY")[1], available_at="2026-01-09T09:00:00Z")
    extended = frozen([*snapshot.observations, late, future, unknown, new],
                      classes={**snapshot.provenance["asset_classes"], "FUTURE_ONLY": "ETF", "NEVER_VISIBLE": "ETF"})
    assert snapshot.fingerprint != extended.fingerprint
    assert calculate(extended, PARAMS) == calculate(snapshot, PARAMS)
    explicit = calculate(extended, {**PARAMS, "instruments": ["A", "FUTURE_ONLY", "NEVER_VISIBLE", "ABSENT"]})
    assert {row["reason_code"] for row in explicit["excluded"]} == {"no_visible_prices"}
    assert all(row["asset_class"] == "UNKNOWN" for row in explicit["excluded"])
    assert [entry["instrument"] for entry in explicit["rows"]] == ["A"]


def test_shared_dates_staleness_historical_halts_and_unknown_status_are_explained():
    groups = {code: bars(code) for code in ("A", "GAP", "HALT", "PAST_HALT", "NO_STATUS", "NO_CLASS", "DUP", "OLD", "BAD_CLOCK")}
    groups["GAP"].pop(1)
    groups["HALT"][-1] = replace(groups["HALT"][-1], suspended=True)
    groups["PAST_HALT"][1] = replace(groups["PAST_HALT"][1], suspended=True)
    groups["NO_STATUS"][-1] = replace(groups["NO_STATUS"][-1], suspended=None)
    groups["DUP"].append(replace(groups["DUP"][0], timestamp="2026-01-05T10:00:00Z"))
    groups["OLD"] = [replace(groups["OLD"][0], timestamp="2025-12-28T16:00:00Z", available_at="2025-12-28T16:15:00Z")]
    groups["BAD_CLOCK"][0] = replace(groups["BAD_CLOCK"][0], available_at="2026-01-01T16:15:00Z")
    snapshot = frozen([row for group in groups.values() for row in group], classes={code: "EQUITY" for code in groups if code != "NO_CLASS"})
    result = calculate(snapshot, PARAMS)
    assert [row["instrument"] for row in result["rows"]] == ["A"]
    assert result["rows"][0]["score"] == 50
    reasons = {item["instrument"]: item["reason_code"] for item in result["excluded"]}
    assert reasons == {"GAP": "incomplete_window", "HALT": "suspended", "PAST_HALT": "window_suspension",
                       "NO_STATUS": "unknown_suspension", "NO_CLASS": "unknown_asset_class",
                       "DUP": "multiple_daily_bars", "OLD": "stale_price", "BAD_CLOCK": "invalid_availability"}
    assert result["coverage"] == {"universe": 9, "eligible": 1, "excluded": 8}
    gap = next(row for row in result["excluded"] if row["instrument"] == "GAP")
    assert (gap["window_days"], result["window"]["required_days"]) == (2, 3)


def test_reported_amount_proxy_units_and_zero_weight_missing_factor():
    a = bars("A", amounts=(None, 80, None))
    reported = bars("B")
    result = calculate(frozen(a + reported), {**PARAMS, "weights": LIQUIDITY})
    proxy = result["rows"][0]
    assert proxy["instrument"] == "A"
    assert proxy["metrics"]["liquidity"] == 645  # (80 + 121 * 10) / 2
    assert proxy["liquidity_sources"] == {"reported": 1, "close_times_volume": 1}
    assert [row["turnover_source"] for row in result["worked_example"]["observations"]] == ["reported", "close_times_volume"]
    no_volume = frozen(a + reported, units={"price_currency": "CNY", "volume_unit": "UNKNOWN"}, adjustment="UNKNOWN")
    fallback = calculate(no_volume, {**PARAMS, "weights": LIQUIDITY})
    assert fallback["rows"][0]["instrument"] == "B"
    assert fallback["excluded"][0]["reason_code"] == "missing_turnover"
    assert {row["reason_code"] for row in calculate(no_volume, PARAMS)["excluded"]} == {"unknown_price_basis"}
    no_currency = frozen(a + reported, units={"price_currency": "UNKNOWN", "volume_unit": "shares"})
    assert {row["reason_code"] for row in calculate(no_currency, PARAMS)["excluded"]} == {"unknown_currency"}
    momentum = calculate(no_currency, {**PARAMS, "weights": {"momentum": 1, "volatility": 0, "liquidity": 0}})
    assert momentum["coverage"]["eligible"] == 2


def test_unusable_quotes_cannot_shift_the_window_for_other_instruments():
    normal = bars("A") + bars("B")
    params = {**PARAMS, "as_of": "2026-01-08T18:00:00Z"}
    baseline = calculate(frozen(normal), params)
    extra = [replace(bars("HALT")[0], timestamp="2026-01-08T16:00:00Z", available_at="2026-01-08T17:00:00Z", suspended=True),
             replace(bars("CLOCK")[0], timestamp="2026-01-08T16:00:00Z", available_at="2026-01-08T10:00:00Z")]
    result = calculate(frozen(normal + extra, classes={"A": "EQUITY", "B": "ETF", "HALT": "EQUITY", "CLOCK": "EQUITY"}), params)
    assert result["window"] == baseline["window"] and result["rows"] == baseline["rows"]
    assert {row["reason_code"] for row in result["excluded"]} == {"suspended", "invalid_availability"}


def test_equivalent_growth_paths_tie_and_normalized_full_score_stays_at_100():
    equivalent = frozen(bars("A") + bars("B", (99, 108.9, 119.79)))
    result = calculate(equivalent, PARAMS)
    assert [row["score"] for row in result["rows"]] == [50, 50]
    winner = frozen(bars("A", amounts=(100, 300, 500)) + bars("B", (100, 120, 90)))
    result = calculate(winner, {**PARAMS, "weights": {"momentum": 1, "volatility": 1, "liquidity": 4}})
    assert [row["score"] for row in result["rows"]] == [100, 0]


def test_type_and_coverage_and_utc_cutoff_are_explicit():
    snapshot = frozen()
    etfs = calculate(snapshot, {**PARAMS, "asset_class": "ETF", "as_of": "2026-01-07"})
    assert etfs["rows"][0]["instrument"] == "B"
    assert [row["reason_code"] for row in etfs["excluded"]] == ["class_filter", "class_filter"]
    assert etfs["as_of"] == "2026-01-07T23:59:59.999999999+00:00"
    exact = calculate(snapshot, {**PARAMS, "as_of": "2026-01-07T18:14:59+02:00"})
    assert exact["coverage"]["eligible"] == 0
    assert exact["window"]["dates"][-1] == "2026-01-06"
    frozen_early = frozen(as_of="2026-01-06T17:00:00Z")
    limited = calculate(frozen_early, PARAMS)
    assert limited["visibility_cutoff"] == "2026-01-06T17:00:00+00:00"
    assert limited["window"]["dates"] == ["2026-01-05", "2026-01-06"]
    late = calculate(snapshot, {**PARAMS, "as_of": "2026-02-01", "max_age_days": 3})
    assert {row["reason_code"] for row in late["excluded"]} == {"stale_price"}


@pytest.mark.parametrize("invalid", [{"weights": {"momentum": 0, "volatility": 0, "liquidity": 0}},
                                     {"weights": {**LIQUIDITY, "liquidity": float("nan")}},
                                     {"weights": {**LIQUIDITY, "volatility": -1}},
                                     {"weights": {**LIQUIDITY, "volatility": True}},
                                     {"weights": {"liquidity": 1}}, {"as_of": "today"},
                                     {"as_of": "2026-01-07T16:01:00"}, {"lookback": True}, {"lookback": 1},
                                     {"max_age_days": -1}, {"snapshot_ref": "0" * 64},
                                     {"instruments": ["A", "A"]}, {"asset_class": "stock"}, {"other": 3}])
def test_invalid_parameters_cannot_silently_select_a_different_calculation(invalid):
    with pytest.raises(ScreeningInputError):
        calculate(frozen(), {**PARAMS, **invalid})
