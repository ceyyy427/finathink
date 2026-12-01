import json
from datetime import date

import numpy as np
import pytest

from finahinking.research.return_attribution import MODELS, analyze

SLOPES = {"mkt_rf": 0.8, "smb": 0.15, "hml": -0.3, "rmw": 0.2, "cma": 0.55, "mom": -0.7}


def returns(factors, n=100, *, noise=False):
    rng = np.random.default_rng(7701)
    rows = []
    for i in range(n):
        row = {
            "date": date(2000 + i // 12, i % 12 + 1, 1).isoformat(),
            "segment": 0,
            "rf": 0.12 + 0.01 * (i % 12),
        }
        for factor in factors:
            row[factor] = float(rng.normal(0.4, 2.0))
        excess = 0.35 + sum(SLOPES[factor] * row[factor] for factor in factors)
        row["portfolio"] = row["rf"] + excess + (float(rng.normal(0, 0.7)) if noise else 0)
        rows.append(row)
    return rows


def by_term(result):
    return {row["term"]: row for row in result["rows"]}


@pytest.mark.parametrize("model", ["capm", "ff3", "carhart4", "ff5"])
def test_models_recover_known_exposures_in_the_original_units(model):
    factors = MODELS[model]
    source = returns(factors)
    report = analyze(source, frequency="monthly", model=model)
    assert report["status"] == "ok"
    assert report["model"] == analyze(source, frequency="monthly")["model"] == model
    terms = by_term(report)
    assert terms["alpha"]["estimate"] == pytest.approx(0.35)
    for term in factors:
        assert terms[term]["estimate"] == pytest.approx(SLOPES[term])
        expected = SLOPES[term] * np.mean([row[term] for row in source])
        assert terms[term]["mean_contribution_pp"] == pytest.approx(expected)
    m = report["metrics"]
    assert m["r_squared"] == pytest.approx(1.0)
    assert sum(row["mean_contribution_pp"] for row in terms.values()) == pytest.approx(
        m["mean_excess_pp"]
    )
    assert m["mean_rf_pp"] + m["mean_excess_pp"] == pytest.approx(m["mean_portfolio_pp"])
    assert m["reconciliation_error_pp"] == pytest.approx(0.0, abs=1e-13)
    assert report["diagnostics"]["rank"] == len(factors) + 1
    assert report["holdout"]["train_n"] == 80
    assert report["holdout"]["holdout_n"] == 20
    assert report["holdout"]["rmse_pp"] == pytest.approx(0.0, abs=1e-13)
    json.dumps(report, allow_nan=False)


def test_scales_alpha_and_contributions_preserving_unitless_slopes():
    rows = returns(MODELS["ff3"], noise=True)
    scaled = [
        {k: v * 10 if k not in ("date", "segment") else v for k, v in r.items()} for r in rows
    ]
    monthly = analyze(rows, frequency="monthly")
    report = analyze(scaled, frequency="observation")
    expected, actual = by_term(monthly), by_term(report)
    for term in expected:
        assert actual[term]["estimate"] == pytest.approx(
            expected[term]["estimate"] * (10 if term == "alpha" else 1)
        )
        assert actual[term]["mean_contribution_pp"] == pytest.approx(
            expected[term]["mean_contribution_pp"] * 10
        )
    assert report["metrics"]["holdout_rmse_pp"] == pytest.approx(
        monthly["metrics"]["holdout_rmse_pp"] * 10
    )
    assert report["metrics"]["r_squared"] == pytest.approx(monthly["metrics"]["r_squared"])


def test_holdout_dates_and_exposures_do_not_follow_future_returns_or_factor_coverage():
    original = returns(MODELS["ff3"], noise=True)
    changed = [dict(row) for row in original]
    for row in changed[80:]:
        row.update(rmw=12.5, cma=5.0, mom=3.0, portfolio=row["portfolio"] + 100)
    del changed[85]["hml"]
    first = analyze(original, frequency="monthly")
    second = analyze(changed, frequency="monthly")
    assert first["model"] == second["model"] == "ff3"
    a, b = first["holdout"], second["holdout"]
    assert a["train_coefficients"] == b["train_coefficients"]
    assert a["train_end"] == b["train_end"] == original[79]["date"]
    assert a["holdout_start"] == b["holdout_start"] == original[80]["date"]
    assert b["holdout_n"] == 19
    assert second["metrics"]["n_dropped"] == 1
    assert b["rmse_pp"] > 95
    assert a["rmse_pp"] < 2
    assert abs(first["metrics"]["alpha_pp"] - second["metrics"]["alpha_pp"]) > 10


def test_observations_disclosed_after_the_freeze_cannot_select_factors_or_train_betas():
    source = returns(MODELS["ff3"], noise=True)
    for row in source:
        row["available_at"] = row["date"] + "T09:00:00+00:00"
    source[10]["available_at"] = "2006-09-01T00:01:00+00:00"
    source[30]["available_at"] = None
    # This release is Sep 1 in its local offset, Aug 31 in UTC.
    source[79]["available_at"] = "2006-09-01T02:00:00+03:00"
    original = analyze(source, frequency="monthly")
    changed = [dict(row) for row in source]
    for i in (10, 30):
        changed[i].update(portfolio=1000, rmw=1000, cma=1000, mom=1000)
    revised = analyze(changed, frequency="monthly")
    holdout = revised["holdout"]
    assert revised["model"] == original["model"] == "ff3"
    assert holdout["train_coefficients"] == original["holdout"]["train_coefficients"]
    assert revised["metrics"]["holdout_rmse_pp"] == original["metrics"]["holdout_rmse_pp"]
    assert holdout["train_release_cutoff_date_utc"] == "2006-08-31"
    assert holdout["training_availability"] == "release_timestamps"
    assert holdout["train_excluded_late"] == holdout["train_excluded_undated"] == 1
    assert revised["metrics"]["train_n"] == 78
    assert revised["metrics"]["n_obs"] == 100
    retrospective = analyze(returns(MODELS["ff3"]), frequency="monthly")
    assert retrospective["holdout"]["training_availability"] == "date_order_only"


def test_single_late_archive_can_describe_all_periods_but_cannot_score_a_frozen_model():
    rows = returns(MODELS["ff5"])
    for row in rows:
        row["available_at"] = "2026-09-30T22:00:00Z"
    report = analyze(rows, frequency="monthly")
    assert report["status"] == "ok" and report["model"] == "ff5"
    assert report["diagnostics"]["selection_uses"] == "full_sample_description_only"
    assert report["holdout"]["status"] == "insufficient"
    assert report["holdout"]["reason"] == "no_training_model"
    assert report["metrics"]["train_n"] == 0
    assert report["metrics"]["holdout_rmse_pp"] is None


def test_known_late_factor_release_is_counted_even_when_the_portfolio_clock_is_unknown():
    rows = returns(MODELS["ff3"], n=20)
    for row in rows:
        row["factor_available_at"] = "2025-01-01T06:00:00Z"
    rows[0]["available_at"] = "2000-01-31T22:00:00Z"
    rows[0]["factor_available_at"] = None
    result = analyze(rows, frequency="monthly")
    assert result["status"] == "ok"
    assert result["holdout"]["training_availability"] == "release_timestamps"
    assert result["holdout"]["train_excluded_late"] == 15
    assert result["holdout"]["train_excluded_undated"] == 1
    assert result["holdout"]["train_coefficients"] == {}
    assert result["metrics"]["holdout_rmse_pp"] is None
    assert result["diagnostics"]["selection_uses"] == "full_sample_description_only"


def test_reconciles_and_matches_hand_computed_hac_without_crossing_gaps():
    rows = returns(("mkt_rf",), n=36, noise=True)
    rows[6]["rf"] = None
    del rows[14]  # Unrecorded calendar month.
    for row in rows[25:]:
        row["segment"] = 2
    result = analyze(rows, frequency="monthly")
    diagnostic = result["diagnostics"]
    assert diagnostic["missing_by_field"] == {"portfolio": 0, "rf": 1, "mkt_rf": 0}
    assert diagnostic["complete_blocks"] == 4
    valid = [row for row in rows if row["rf"] is not None]
    x = np.array([[1, row["mkt_rf"]] for row in valid])
    y = np.array([row["portfolio"] - row["rf"] for row in valid])
    bread = np.linalg.inv(x.T @ x)
    beta = bread @ x.T @ y
    scores = (y - x @ beta)[:, None] * x
    cov = scores.T @ scores
    # The four runs are Jan–Jun, Aug–Feb, Apr–Feb, and Mar onward.
    lengths = [6, 7, 11, 10]
    runs = np.repeat(np.arange(4), lengths)
    lags = diagnostic["hac_lags"]
    assert diagnostic["hac_pairs_by_lag"] == [
        sum(max(0, n - lag) for n in lengths) for lag in range(1, lags + 1)
    ]
    for i in range(len(valid)):
        for j in range(max(i - lags, 0), i):
            if runs[i] == runs[j]:
                cov += (1 - (i - j) / (lags + 1)) * (
                    np.outer(scores[i], scores[j]) + np.outer(scores[j], scores[i])
                )
    expected = np.sqrt(np.diag(bread @ cov @ bread) * len(valid) / (len(valid) - 2))
    assert [row["standard_error"] for row in result["rows"]] == pytest.approx(expected)


def test_missing_returns_never_use_benchmark_zero_rf_or_default_factor_values():
    rows = returns(MODELS["ff3"], noise=True)
    for row in rows:
        row.update(benchmark=row["mkt_rf"] + row["rf"], rf=None)
    result = analyze(rows, frequency="monthly", model="ff3")
    assert result["status"] == "unavailable" and result["rows"] == []
    assert result["diagnostics"]["missing_by_field"]["rf"] == len(rows)
    assert result["metrics"]["alpha_pp"] is None
    for row in rows:
        row["rf"] = 0.0
        del row["mkt_rf"]
    assert analyze(rows, frequency="monthly")["status"] == "unavailable"
    rows = returns(("mkt_rf", "smb"))
    assert analyze(rows, frequency="monthly", model="ff5")["status"] == "unavailable"
    assert analyze(rows, frequency="monthly")["model"] == "capm"
    for row in rows:
        row["hml"] = np.nan
    for row in rows[::2]:
        row["hml"] = row["smb"]
        row["smb"] = None
    no_overlap = analyze(rows, frequency="monthly", model="ff3")
    assert no_overlap["status"] == "insufficient"
    assert no_overlap["metrics"]["n_obs"] == 0
    json.dumps(no_overlap, allow_nan=False)


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("constant", "rank_deficient"),
        ("duplicate", "rank_deficient"),
        ("near_duplicate", "ill_conditioned"),
    ],
)
def test_withholds_unidentifiable_or_ill_conditioned_factor_estimates(kind, reason):
    rows = returns(MODELS["ff3"])
    for i, row in enumerate(rows):
        if kind == "constant":
            row["hml"] = 0.2
        else:
            row["hml"] = 2 * row["smb"] + (i % 2) * (1e-10 if kind == "near_duplicate" else 0)
    result = analyze(rows, frequency="monthly", model="ff3")
    assert analyze(rows, frequency="monthly")["model"] == "capm"
    assert result["model"] == "ff3"
    assert result["status"] == "insufficient" and result["rows"] == []
    assert result["diagnostics"]["reason"] == reason
    if kind == "near_duplicate":
        assert result["diagnostics"]["condition_number"] > result["diagnostics"]["condition_limit"]
    else:
        assert result["diagnostics"]["rank"] < result["diagnostics"]["parameters"]
    assert result["holdout"]["status"] == "insufficient"
    json.dumps(result, allow_nan=False)


def test_rank_in_holdout_training_cannot_be_repaired_by_future_factors():
    rows = returns(MODELS["ff3"])
    for row in rows[:80]:
        row["smb"] = row["hml"]
    report = analyze(rows, frequency="monthly", model="ff3")
    assert report["status"] == "ok"
    assert report["holdout"]["reason"] == "rank_deficient"
    assert report["holdout"]["train_coefficients"] == {}
    assert report["metrics"]["holdout_rmse_pp"] is None


def test_small_samples_and_constant_excess_are_defined_in_strict_json():
    assert analyze([], frequency="monthly")["status"] == "insufficient"
    result = analyze(returns(MODELS["ff3"], n=4), frequency="monthly", model="ff3")
    assert result["status"] == "insufficient" and result["diagnostics"]["reason"] == "too_few"
    rows = returns(MODELS["capm"], n=10)
    for row in rows:
        row["portfolio"] = row["rf"] + 0.25
    result = analyze(rows, frequency="observation")
    assert result["status"] == "ok"
    assert result["metrics"]["alpha_pp"] == pytest.approx(0.25)
    assert result["metrics"]["r_squared"] is None
    assert result["holdout"]["r_squared_vs_train_mean"] is None
    json.dumps(result, allow_nan=False)


def test_tiny_finite_returns_retain_dimensionless_r_squared_and_scaled_errors():
    rows = returns(MODELS["capm"], n=50, noise=True)
    scaled = [
        {
            **row,
            "portfolio": 1e-200 * row["portfolio"],
            "rf": 1e-200 * row["rf"],
            "mkt_rf": 1e-200 * row["mkt_rf"],
        }
        for row in rows
    ]
    base, tiny = [analyze(values, frequency="monthly") for values in (rows, scaled)]
    assert tiny["status"] == "ok"
    assert tiny["metrics"]["r_squared"] == pytest.approx(base["metrics"]["r_squared"])
    assert tiny["metrics"]["holdout_rmse_pp"] / 1e-200 == pytest.approx(
        base["metrics"]["holdout_rmse_pp"]
    )
    assert tiny["rows"][0]["standard_error"] / 1e-200 == pytest.approx(
        base["rows"][0]["standard_error"]
    )
    assert tiny["rows"][1]["standard_error"] == pytest.approx(base["rows"][1]["standard_error"])
    json.dumps(tiny, allow_nan=False)


def test_auto_prefers_identifiable_factors_when_rmw_and_cma_never_overlap():
    rows = returns(MODELS["ff3"], n=250)
    for i, row in enumerate(rows):
        row["rmw" if i % 2 else "cma"] = float(i % 11)
    auto = analyze(rows, frequency="monthly")
    assert auto["model"] == "ff3"
    assert auto["metrics"]["train_n"] == 200
    assert auto["diagnostics"]["training_model_checks"]["ff5"] == {
        "complete_rows": 0,
        "reason": "too_few",
    }
    explicit = analyze(rows, frequency="monthly", model="ff5")
    assert explicit["model"] == "ff5"
    assert explicit["metrics"]["n_obs"] == 0 and explicit["status"] == "insufficient"


def test_unrepresentable_holdout_extrapolation_is_withheld_in_strict_json():
    rows = returns(MODELS["capm"], n=10)
    for i, row in enumerate(rows):
        row.update(
            rf=0, mkt_rf=(i % 3 - 1) * 1e-305 if i < 8 else 1e5, portfolio=1000 + 100 * (i % 3 - 1)
        )
    result = analyze(rows, frequency="monthly", model="capm")
    assert result["status"] == "ok"
    assert result["holdout"]["reason"] == "numeric_range"
    assert result["metrics"]["holdout_rmse_pp"] is None
    json.dumps(result, allow_nan=False)


def test_model_priority_and_time_contract_are_explicit():
    rows = returns(SLOPES)
    assert analyze(rows, frequency="monthly")["model"] == "ff5"
    assert analyze(rows, frequency="monthly", model="carhart4")["model"] == "carhart4"
    with pytest.raises(ValueError, match="模型"):
        analyze(rows, frequency="monthly", model="stepwise")
    with pytest.raises(ValueError, match="频率"):
        analyze(rows, frequency="yearly")
    rows[0]["date"] = rows[1]["date"]
    with pytest.raises(ValueError, match="唯一"):
        analyze(rows, frequency="monthly")
