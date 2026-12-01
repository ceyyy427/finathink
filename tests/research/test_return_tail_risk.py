import json
import math
import random
from datetime import date, timedelta

import pytest

from finahinking.research.return_tail_risk import analyze


def _series(returns):
    first = date(2000, 1, 1)
    return [{"date": (first + timedelta(days=i)).isoformat(), "segment": 0, "portfolio": value}
            for i, value in enumerate(returns)]


def _score(returns, window, confidence):
    return analyze(_series(returns), frequency="observation", window=window, confidence=confidence)


def _from_breaches(indicators, window, confidence):
    # Each new loss record breaches any prior quantile; the fixed gain is always inside or tied.
    values = [0] * window + [-(i + 1) / len(indicators) * 50 if hit else 1 for i, hit in enumerate(indicators)]
    result = _score(values, window, confidence)
    assert [row["breach"] for row in result["rows"]] == indicators
    return result


def test_window_precedes_target_and_scored_prefix_is_invariant_to_future_data():
    values = [-3, 2, -1, 5, 6, -30, 2, 4]
    full = _score(values, 4, 0.75)["rows"]
    assert _score(values[:7], 4, 0.75)["rows"] == full[:3]
    assert full[0] == {
        "date": "2000-01-05", "segment": 0, "training_start": "2000-01-01",
        "training_end": "2000-01-04", "forecast_origin_date_utc": "2000-01-04",
        "timing_basis": "date_order_only", "realized_return_pct": 6, "realized_loss_pct": -6,
        "var_loss_pct": 1, "es_loss_pct": 3, "breach": False,
    }
    changed = _score([*values[:5], 40, *values[6:]], 4, 0.75)["rows"]
    assert changed[0] == full[0]
    assert (full[1]["var_loss_pct"], full[1]["es_loss_pct"]) == (-2, 1)
    assert (changed[1]["var_loss_pct"], changed[1]["es_loss_pct"]) == (-2, 1)
    assert full[1]["breach"] and not changed[1]["breach"]
    assert full[2]["es_loss_pct"] == 30 and changed[2]["es_loss_pct"] == 1


def test_gain_only_market_has_signed_negative_thresholds_and_strict_ties():
    for realization, expected_breach in ((1, False), (0.5, True)):
        result = _score([0.4, 1, 2, 5, realization], 4, 0.75)
        row = result["rows"][0]
        assert row["var_loss_pct"] == -1 and row["es_loss_pct"] == pytest.approx(-0.4)
        assert row["breach"] is expected_breach
        assert result["metrics"]["tie_count"] == int(realization == 1)


def test_es_uses_exact_fractional_boundary_mass_even_with_ties():
    result = _score([-10, -4, -4, 1, 1, -4], 5, 0.7)
    row = result["rows"][0]
    assert result["details"]["var_rank_ascending"] == 4
    assert result["details"]["es_tail_observations"] == 1.5
    assert row["var_loss_pct"] == 4
    assert row["es_loss_pct"] == 8  # (10 + half of one of the two 4s) / 1.5
    assert not row["breach"] and result["metrics"]["tie_count"] == 1


def test_fractional_constant_tail_mean_is_exactly_the_single_observed_loss():
    row = _score([-0.235] * 26, 25, 0.95)["rows"][0]
    assert row["es_loss_pct"] == row["var_loss_pct"] == 0.235


def test_subobservation_tail_exposes_its_minimum_rank_resolution():
    result = _score([-i for i in range(21)], 20, 0.99)
    row = result["rows"][0]
    assert row["var_loss_pct"] == row["es_loss_pct"] == 19
    assert result["details"]["continuous_iid_rank_breach_rate"] == pytest.approx(1 / 21)
    assert "历史最大损失" in result["summary"]


def test_decimal_order_statistic_boundaries_and_finite_window_rank_rate():
    result = _score([-i for i in range(1, 61)] + [-57], 60, 0.95)
    row = result["rows"][0]
    assert result["details"]["var_rank_ascending"] == 57
    assert result["details"]["es_tail_observations"] == 3
    assert (row["var_loss_pct"], row["es_loss_pct"], row["breach"]) == (57, 59, False)
    assert result["details"]["continuous_iid_rank_breach_rate"] == pytest.approx(4 / 61)
    # Floating multiplication gives 14.000000000000002 for these decimal settings.
    assert _score(range(26), 25, 0.56)["details"]["var_rank_ascending"] == 14


def test_month_gap_missing_value_and_segment_change_reset_history_and_hit_transitions():
    dates = ["2021-01", "2021-02", "2021-03", "2021-04", "2021-06", "2021-07", "2021-08",
             "2021-09", "2021-10", "2021-11", "2021-12", "2022-01", "2022-02", "2022-03", "2022-04"]
    values = [2, 1, 0, -1, 4, 4, 4, None, 1, 1, -1, 1, 1, -2, 1]
    rows = [{"date": day, "segment": int(day >= "2022"), "portfolio": value, "benchmark": None}
            for day, value in zip(dates, values, strict=True)]
    result = analyze(rows, frequency="monthly", window=2)
    assert [(row["date"], row["training_start"]) for row in result["rows"]] == [
        ("2021-03", "2021-01"), ("2021-04", "2021-02"), ("2021-08", "2021-06"),
        ("2021-12", "2021-10"), ("2022-03", "2022-01"), ("2022-04", "2022-02"),
    ]
    assert result["metrics"]["missing_observations"] == 1
    assert [row["breach"] for row in result["rows"]] == [True, True, False, True, True, False]
    assert result["details"]["transition_counts"] == {"n00": 0, "n01": 0, "n10": 1, "n11": 1}


@pytest.mark.parametrize("unusable", [None, math.nan, math.inf, -math.inf, "99", True, 10**900, -101])
def test_unusable_portfolio_breaks_window_without_zero_filling(unusable):
    result = _score([1, 1, 1, unusable, 1, 1, 1], 2, 0.95)
    assert [row["date"] for row in result["rows"]] == ["2000-01-03", "2000-01-07"]
    assert result["metrics"]["transition_count"] == 0
    assert result["metrics"]["missing_observations"] == 1
    json.dumps(result, allow_nan=False)


def test_observation_frequency_uses_supplied_segments_for_irregularly_spaced_data():
    rows = [{"date": day, "segment": 1, "portfolio": 1}
            for day in ["2019-08-30", "2019-09-03", "2019-10-01"]]
    assert analyze(rows, frequency="observation", window=2)["metrics"]["forecast_count"] == 1


def test_known_binomial_and_transition_likelihoods_match_independent_oracle():
    result = _from_breaches(([0] * 6 + [1] * 3 + [0, 1]) * 10, 4, 0.75)
    metrics, tests = result["metrics"], result["details"]["tests"]
    assert (metrics["forecast_count"], metrics["breach_count"]) == (110, 40)
    assert result["details"]["transition_counts"] == {"n00": 50, "n01": 20, "n10": 19, "n11": 20}
    # SciPy power_divergence(lambda_='log-likelihood'), chi2_contingency(correction=False,
    # lambda_='log-likelihood'), and binomtest generated these independent reference values.
    for key, expected in {
        "kupiec_lr": 6.973048774534174, "kupiec_p_value": 0.008274639761567922,
        "independence_lr": 5.499205712852566, "independence_p_value": 0.019025113366165167,
        "conditional_coverage_lr": 12.806096238372948,
        "conditional_coverage_p_value": 0.0016565003595232365,
        "coverage_exact_p_value": 0.007976774855803784,
    }.items():
        assert metrics[key] == pytest.approx(expected, rel=1e-11)
    assert tests["kupiec"]["observations"] == 110
    assert tests["independence"]["observations"] == tests["conditional_coverage"]["observations"] == 109
    assert all(test["status"] == "available" for test in tests.values())
    assert metrics["conditional_coverage_lr"] == pytest.approx(
        tests["conditional_coverage"]["transition_kupiec_lr"] + metrics["independence_lr"])


def test_clustered_breaches_reject_independence_despite_nominal_overall_rate():
    clustered = ([0] * 90 + [1] * 10) * 12
    dispersed = clustered.copy()
    random.Random(141).shuffle(dispersed)
    runs = _from_breaches(clustered, 20, 0.9)["metrics"]
    mixed = _from_breaches(dispersed, 20, 0.9)["metrics"]
    assert runs["breach_rate"] == mixed["breach_rate"] == 0.1
    assert runs["kupiec_lr"] == pytest.approx(0, abs=1e-10)
    assert runs["kupiec_lr"] == mixed["kupiec_lr"]
    assert runs["independence_p_value"] < 1e-20 and runs["conditional_coverage_p_value"] < 1e-20
    assert mixed["independence_p_value"] > 0.05


def test_all_ties_or_all_exceptions_produce_finite_coverage_and_unidentified_dependence():
    for hits, result in ((0, _score([0] * 55, 10, 0.95)),
                         (45, _from_breaches([1] * 45, 10, 0.95))):
        metrics, tests = result["metrics"], result["details"]["tests"]
        assert metrics["forecast_count"] == 45 and metrics["breach_count"] == hits
        assert metrics["tie_count"] == 45 - hits
        assert metrics["kupiec_lr"] == pytest.approx(-2 * 45 * math.log(0.05 if hits else 0.95))
        assert tests["kupiec"]["status"] == "descriptive" and metrics["kupiec_p_value"] is None
        assert tests["independence"]["status"] == tests["conditional_coverage"]["status"] == "unavailable"
        assert metrics["independence_lr"] is None and metrics["conditional_coverage_lr"] is None
        assert 0 <= metrics["coverage_exact_p_value"] <= 1
        if hits:
            assert metrics["coverage_exact_p_value"] == pytest.approx(0.05**45, rel=1e-11, abs=0.0)
        json.dumps(result, allow_nan=False)


def test_sparse_two_state_sequence_retains_computable_lr_and_omits_asymptotic_p_values():
    result = _from_breaches([0, 1, 0, 0, 0, 1], 4, 0.9)
    tests, metrics = result["details"]["tests"], result["metrics"]
    for test in ("kupiec", "independence", "conditional_coverage"):
        assert tests[test]["status"] == "descriptive"
        assert metrics[test + "_lr"] is not None and metrics[test + "_p_value"] is None
    assert metrics["coverage_exact_p_value"] == pytest.approx(0.114265)


@pytest.mark.parametrize("kwargs", [
    {"frequency": "daily"}, {"frequency": []}, {"window": 1}, {"window": 2.5}, {"window": True},
    {"window": 1001}, {"confidence": math.nan}, {"confidence": math.inf}, {"confidence": True},
    {"confidence": 0}, {"confidence": 1}, {"confidence": "0.95"},
])
def test_invalid_parameters_return_clean_unavailable(kwargs):
    result = analyze(_series([0, 1]), **{"frequency": "monthly", **kwargs})
    assert result["status"] == "unavailable" and not result["rows"]
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("rows", [
    [{}] * 2001, [None], [{"date": "2022-02-30", "segment": 0}],
    [{"date": "2019-01", "segment": 0}, {"date": "2019-01-31", "segment": 1}],
    [{"date": "2021-02", "segment": 1}, {"date": "2020-02", "segment": 1}],
    [{"date": "2022-01-01", "segment": False}], [{"date": "2022-01-01", "segment": 10**80}],
])
def test_noncanonical_rows_are_unavailable(rows):
    result = analyze(rows, frequency="monthly")
    assert result["status"] == "unavailable" and result["rows"] == []
    json.dumps(result, allow_nan=False)


def test_defaults_and_incomplete_windows_expose_no_forecast():
    for frequency, window in (("monthly", 60), ("observation", 250)):
        result = analyze([], frequency=frequency)
        assert result["status"] == "insufficient" and result["metrics"]["window"] == window
        assert result["metrics"]["latest_var_loss_pct"] is None
        assert result["metrics"]["coverage_exact_p_value"] is None
    assert _score([1, 2, 3], 3, 0.9)["status"] == "insufficient"
    assert _score([None, math.nan], 2, 0.95)["status"] == "unavailable"


def test_disclosure_clock_withholds_late_windows_and_restarts_transitions_when_known():
    rows = _series([3, 2, 1, 0, -1, -2, -3])
    for row in rows:
        row["available_at"] = row["date"] + "T22:00:00+00:00"
    # January 3's loss is disclosed on January 5 UTC, too late for Jan 4 and Jan 5 forecasts.
    rows[2]["available_at"] = "2000-01-04T23:30:00-02:00"
    result = analyze(rows, frequency="observation", window=3)
    assert [r["date"] for r in result["rows"]] == ["2000-01-06", "2000-01-07"]
    assert result["rows"][0]["training_start"] == "2000-01-03"
    assert all(r["timing_basis"] == "release_timestamps" for r in result["rows"])
    assert result["metrics"]["withheld_late"] == result["metrics"]["timestamp_checked_forecasts"] == 2
    assert result["metrics"]["transition_count"] == 1
    assert result["metrics"]["warmup_observations"] == 3


def test_one_frozen_release_date_withholds_the_entire_historical_forecast_record():
    rows = _series(range(10))
    for row in rows:
        row["available_at"] = "2000-01-10T22:00:00Z"
    result = analyze(rows, frequency="observation", window=3)
    assert result["status"] == "unavailable" and result["rows"] == []
    assert result["metrics"]["withheld_late"] == 7


def test_new_disclosure_clock_preserves_older_retrospective_rows_and_flags_missing_times():
    rows = _series(range(10))
    for row in rows[4:]:
        row["available_at"] = row["date"] + "T20:00:00Z"
    result = analyze(rows, frequency="observation", window=2)
    assert result["rows"][:3] == analyze(rows[:5], frequency="observation", window=2)["rows"]
    assert result["metrics"]["date_order_only_forecasts"] == 3
    assert result["metrics"]["withheld_unknown"] == 1
    assert result["metrics"]["timestamp_checked_forecasts"] == 4
    assert result["metrics"]["transition_count"] == 5
    assert result["rows"][3]["timing_basis"] == "release_timestamps"


@pytest.mark.parametrize("stamp", ["2000-01-02T12:00:00", "1999-12-31T23:59:59Z", "bad"])
def test_invalid_timestamp_cannot_be_treated_as_an_undated_observation(stamp):
    rows = _series([1, 2, 3])
    rows[0]["available_at"] = stamp
    assert analyze(rows, frequency="observation", window=2)["status"] == "unavailable"
