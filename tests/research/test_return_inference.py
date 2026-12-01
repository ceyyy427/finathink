"""Independent arithmetic, time-axis, and resampling checks for per-period mean inference."""

import json
import math

import pytest

from finahinking.research.return_inference import analyze


def monthly(active, segments=None, common=None):
    records = []
    for i, difference in enumerate(active):
        benchmark = common[i] if common is not None else (i % 7) - 3
        records.append({
            "date": f"{2000 + i // 12}-{i % 12 + 1:02d}-01",
            "segment": segments[i] if segments else 0,
            "portfolio": None if difference is None else benchmark + difference,
            "benchmark": benchmark, "mkt_rf": None,
        })
    return records


def test_hand_computed_bartlett_variance_of_a_paired_mean():
    out = analyze(monthly([-1, -1, 1, 1] * 6), frequency="monthly", lags=1, block_length=3)
    assert out["status"] == "ok"
    m = out["metrics"]
    # 24 squared residuals and 23 adjacent products summing to one. Bartlett weight 1/2.
    assert m["mean_active_pp"] == 0
    assert m["hac_pairs_at_max_lag"] == 23
    assert m["hac_se_pp"] == pytest.approx(5 / 24)
    assert m["hac_ci_low_pp"] == pytest.approx(-1.959963984540054 * 5 / 24)
    assert m["hac_ci_high_pp"] == pytest.approx(1.959963984540054 * 5 / 24)
    assert m["nonoverlap_blocks"] == 8
    assert out["settings"]["hac_small_sample_correction"] is False
    assert [r["status"] for r in out["rows"]] == ["ok", "ok"]
    json.dumps(out, allow_nan=False)


def test_serial_dependence_widens_both_mean_intervals_in_a_persistent_sample():
    rows = monthly(([-1] * 10 + [1] * 10) * 4)
    independent = analyze(rows, frequency="monthly", lags=0, block_length=1)["metrics"]
    dependent = analyze(rows, frequency="monthly", lags=4, block_length=5)["metrics"]
    assert independent["hac_se_pp"] == pytest.approx(math.sqrt(80) / 80)
    assert dependent["hac_se_pp"] > 1.7 * independent["hac_se_pp"]
    assert dependent["bootstrap_se_pp"] > 1.4 * independent["bootstrap_se_pp"]


@pytest.mark.parametrize("kind", ["segment", "missing_portfolio", "missing_benchmark", "absent_month"])
def test_lag_products_and_bootstrap_break_at_each_kind_of_gap(kind):
    values = [-1, -1, 1, 1] * 6
    marked = monthly(values, [0] * 12 + [1] * 12)
    records = monthly(values[:12] + [None] + values[12:])
    if kind == "segment":
        records = marked
    elif kind == "missing_benchmark":
        records[12].update(portfolio=3, benchmark=None)
    elif kind == "absent_month":
        del records[12]
    m = analyze(records, frequency="monthly", lags=1, block_length=3)["metrics"]
    assert m["segments"] == 2
    assert m["paired_observations"] == 24
    assert m["coverage_periods"] == (24 if kind == "segment" else 25)
    assert m["hac_pairs_at_max_lag"] == 22
    # Each run contributes one to its sum of adjacent residual products.
    assert m["hac_se_pp"] == pytest.approx(math.sqrt(26) / 24)
    reference = analyze(marked, frequency="monthly", lags=1, block_length=3)["metrics"]
    assert m["bootstrap_ci_low_pp"] == reference["bootstrap_ci_low_pp"]
    assert m["bootstrap_ci_high_pp"] == reference["bootstrap_ci_high_pp"]


def test_observation_frequency_uses_the_declared_sequence():
    data = monthly([-1, -1, 1, 1] * 6 + [1])
    del data[12]
    m = analyze(data, frequency="observation", lags=1, block_length=3)["metrics"]
    assert (m["coverage_periods"], m["segments"], m["hac_pairs_at_max_lag"]) == (24, 1, 23)


def test_bootstrap_preserves_pairs_segment_weights_and_versioned_repeatability():
    active = [-1, -1, 1, 1] * 6 + [-3, 2, 1, 2] * 12
    segments = [0] * 24 + [1] * 48
    base = analyze(monthly(active, segments), frequency="monthly", block_length=4)
    assert analyze(monthly(active, segments), frequency="monthly", block_length=4) == base
    # Varying common risk cancels, and the weighted change in regime means is zero.
    shifted = [value + (20 if i < 24 else -10) for i, value in enumerate(active)]
    common = [100 * ((i % 13) - 6) for i in range(len(active))]
    out = analyze(monthly(shifted, segments, common), frequency="monthly", block_length=4)
    for key in ("mean_active_pp", "bootstrap_se_pp", "bootstrap_ci_low_pp", "bootstrap_ci_high_pp"):
        assert out["metrics"][key] == pytest.approx(base["metrics"][key], abs=2e-14)
    assert base["settings"]["bootstrap_method"].endswith(".v1")
    assert base["settings"]["bootstrap_seed"] == 1994
    assert base["metrics"]["bootstrap_replications"] == 2000


@pytest.mark.parametrize("values", [[], [None] * 32, [2] * 40, [0.1] * 36, [0, 1] * 6])
def test_short_missing_and_constant_differences_keep_mean_separate_from_inference(values):
    out = analyze(monthly(values), frequency="monthly")
    valid = [v for v in values if v is not None]
    assert out["status"] == ("insufficient" if valid else "unavailable")
    m = out["metrics"]
    if valid:
        assert m["mean_active_pp"] == pytest.approx(sum(valid) / len(valid))
    else:
        assert m["mean_active_pp"] is None
    assert m["hac_ci_low_pp"] is m["bootstrap_ci_high_pp"] is None
    assert m["bootstrap_replications"] == 0
    json.dumps(out, allow_nan=False)


def test_constant_within_each_segment_does_not_turn_regime_shifts_into_replications():
    records = monthly([0] * 32 + [4] * 32, [0] * 32 + [1] * 32)
    out = analyze(records, frequency="monthly", lags=4, block_length=4)
    assert out["status"] == "insufficient"
    assert out["metrics"]["mean_active_pp"] == 2
    assert all(r["ci_low_pp"] is None for r in out["rows"])


def test_short_segments_and_unsupported_lags_have_independent_availability():
    data = monthly([-1, 1] * 16, [0] + [1] * 31)
    out = analyze(data, frequency="monthly", lags=2, block_length=3)
    assert out["status"] == "insufficient"
    assert [row["status"] for row in out["rows"]] == ["ok", "insufficient"]
    assert out["metrics"]["bootstrap_replications"] == 0
    out = analyze(monthly([-1, 1] * 16), frequency="monthly", lags=24, block_length=3)
    assert [row["status"] for row in out["rows"]] == ["insufficient", "ok"]
    assert out["metrics"]["hac_lags"] == 24
    assert out["metrics"]["hac_se_pp"] is None
    # A long block would give many bootstrap draws from very little independent history.
    out = analyze(monthly([-1, 1] * 16), frequency="monthly", lags=2, block_length=10)
    assert out["metrics"]["nonoverlap_blocks"] == 3
    assert out["metrics"]["bootstrap_ci_low_pp"] is None


def test_sparse_calendar_coverage_withholds_inference_even_with_many_pairs():
    records = monthly([-1, 1] * 15 + [None] * 30)
    out = analyze(records, frequency="monthly")
    assert out["status"] == "insufficient"
    assert out["metrics"]["coverage_pct"] == 50
    assert out["metrics"]["mean_active_pp"] == 0
    assert all(row["ci_low_pp"] is None for row in out["rows"])


@pytest.mark.parametrize("kind", ["same_month", "reverse", "invalid_date", "bool", "infinity", "segment"])
def test_invalid_sample_cannot_duplicate_periods_or_leak_nonfinite_results(kind):
    rows = monthly([-1, 1] * 18)
    if kind == "same_month":
        rows[1]["date"] = "2000-01-31"
    elif kind == "reverse":
        rows.reverse()
    elif kind == "invalid_date":
        rows[1]["date"] = "2000-02-30"
    elif kind == "bool":
        rows[1]["portfolio"] = True
    elif kind == "infinity":
        rows[1]["portfolio"] = float("inf")
    else:
        rows[1]["segment"] = None
    out = analyze(rows, frequency="monthly")
    assert out["status"] == "unavailable"
    assert all(row["ci_low_pp"] is None for row in out["rows"])
    json.dumps(out, allow_nan=False)


@pytest.mark.parametrize("options", [
    {"frequency": "daily"}, {"frequency": "monthly", "lags": True},
    {"frequency": "monthly", "lags": -1}, {"frequency": "monthly", "block_length": 0},
])
def test_invalid_settings_are_reported_without_a_fallback_estimate(options):
    out = analyze(monthly([-1, 1] * 15), **options)
    assert out["status"] == "unavailable"
    assert all(row["status"] == "unavailable" for row in out["rows"])
