"""Observed drawdowns, segment boundaries and recovery lengths on frozen returns."""

import json
import random
from copy import deepcopy
from datetime import date, timedelta
from decimal import localcontext
from fractions import Fraction

import pytest

from finahinking.research.drawdown_paths import evaluate
from finahinking.research.practice_inputs import PracticeInputError


def rows(portfolio, benchmark=None):
    if benchmark is None:
        benchmark = [0] * len(portfolio)
    return [{"date": (date(2020, 1, 1) + timedelta(days=i)).isoformat(), "portfolio": p, "benchmark": b}
            for i, (p, b) in enumerate(zip(portfolio, benchmark, strict=True))]


def series(track, key):
    return [point[key] for point in track["points"]]


def test_initial_capital_latest_peak_earliest_trough_and_tied_worst():
    panel = rows([-20, 0, 25, 0, -20, 25, -10])
    track = evaluate(panel, "observation")["tracks"]["portfolio"]
    assert series(track, "depth_pct") == [20, 20, 0, 0, 20, 0, 10]
    first, second, last = track["episodes"]
    assert first == {"segment": 1, "peak": None, "start": "2020-01-01", "trough": "2020-01-01",
                     "end": "2020-01-03", "recovered": "2020-01-03", "depth_pct": 20,
                     "to_trough": 1, "from_trough": 2, "periods": 3, "underwater_periods": 2, "status": "recovered"}
    assert second["peak"] == "2020-01-04" and second["trough"] == "2020-01-05"
    assert last["status"] == "open" and last["from_trough"] is None and last["recovered"] is None
    assert track["worst"] == first
    assert track["summary"] == {"observations": 7, "valid": 7, "segments": 1, "episode_count": 3,
                                "underwater_periods": 4, "max_depth_pct": 20, "longest_periods": 3,
                                "recovered_count": 2, "open_count": 1, "interrupted_count": 0}


def test_same_calendar_different_available_legs_and_no_synthetic_recovery_at_a_gap():
    panel = rows([10, -20, None, 25, 0], [0, 0, -15, None, 2])
    tracks = evaluate(panel, "observation")["tracks"]
    assert series(tracks["portfolio"], "depth_pct") == [0, 20, None, 0, 0]
    assert series(tracks["benchmark"], "depth_pct") == [0, 0, 15, None, 0]
    relative = tracks["relative"]
    assert series(relative, "depth_pct") == pytest.approx([0, 20, None, None, 100 * (1 - 1 / 1.02)])
    assert series(relative, "segment") == [1, 1, None, None, 2]
    assert relative["worst"]["status"] == "interrupted"
    assert relative["worst"]["end"] == "2020-01-02" and relative["worst"]["recovered"] is None


def test_month_gap_explicit_normalized_boundaries_and_observation_clock():
    panel = [{"date": d, "portfolio": p, "benchmark": 0, "segment": segment, "break_before": restart}
             for d, p, segment, restart in (
                 ("2020-01-31", -10, 0, False), ("2020-03-31", -20, 0, False), ("2020-04-30", -25, 1, False),
                 ("2020-05-31", 5, 1, True), ("2020-06-30", 0, 1, False))]
    monthly = evaluate(panel, "monthly")["tracks"]["portfolio"]
    assert series(monthly, "segment") == [1, 2, 3, 4, 4]
    assert series(monthly, "depth_pct") == [10, 20, 25, 0, 0]
    assert monthly["summary"]["interrupted_count"] == 3
    assert monthly["worst"]["peak"] is None
    observations = evaluate(panel, "observation")["tracks"]["portfolio"]
    assert series(observations, "segment") == [1, 1, 2, 3, 3]
    assert observations["worst"]["depth_pct"] == 28 and observations["worst"]["periods"] == 2


def test_relative_is_compounded_ratio_and_resets_only_after_recovery():
    panel = rows([20, 0, -25, 50], [10, 20, 0, -20])
    relative = evaluate(panel, "observation")["tracks"]["relative"]
    assert series(relative, "depth_pct") == pytest.approx([0, 100/6, 37.5, 0])
    assert relative["worst"]["peak"] == panel[0]["date"]
    assert relative["worst"]["to_trough"] == 2 and relative["worst"]["from_trough"] == 1
    assert relative["worst"]["recovered"] == panel[3]["date"]


def test_zero_benchmark_stays_undefined_across_a_missing_portfolio_then_a_new_segment_begins():
    panel = rows([-5, -100, None, 10, -10, 5], [0, -100, 40, 40, 0, 0])
    panel[-2]["break_before"] = True
    tracks = evaluate(panel, "observation")["tracks"]
    assert series(tracks["relative"], "status") == [
        "observed", "zero_benchmark", "zero_benchmark", "zero_benchmark", "observed", "observed"]
    assert series(tracks["benchmark"], "depth_pct") == [0, 100, 100, 100, 0, 0]
    assert tracks["relative"]["episodes"][0]["status"] == "interrupted"
    assert tracks["relative"]["worst"]["status"] == "open"


def test_total_loss_cannot_recover_with_later_returns():
    tracks = evaluate(rows([-100, 1000, 15]), "observation")["tracks"]
    for name in ("portfolio", "relative"):
        track = tracks[name]
        assert series(track, "depth_pct") == [100, 100, 100]
        assert track["worst"]["status"] == "open" and track["worst"]["trough"] == "2020-01-01"


def test_flat_and_unavailable_have_distinct_summaries():
    tracks = evaluate(rows([0, 3, 0], [None, None, None]), "observation")["tracks"]
    assert tracks["portfolio"]["worst"] is None and tracks["portfolio"]["summary"]["max_depth_pct"] == 0.0
    assert tracks["portfolio"]["summary"]["longest_periods"] == 0
    for track in (tracks["relative"], tracks["benchmark"]):
        assert track["summary"]["segments"] == 0 and track["summary"]["valid"] == 0
        assert track["summary"]["max_depth_pct"] is None and track["summary"]["longest_periods"] is None


def test_very_deep_distinct_troughs_stay_ordered_after_both_round_to_100_percent():
    panel = rows([-99.99999999999999, -99.99999999999999, -50, 10])
    track = evaluate(panel, "observation")["tracks"]["portfolio"]
    assert series(track, "depth_pct")[1:] == [100, 100, 100]
    assert track["worst"]["trough"] == panel[2]["date"]


def test_tiny_observable_loss_survives_decimal_context_and_huge_gains_do_not_overflow():
    panel = rows([1_000_000] * 1000 + [-5e-324] + [0] * 999)
    with localcontext() as context:
        context.prec = 5
        result = evaluate(panel, "observation")
        assert context.prec == 5
    track = result["tracks"]["portfolio"]
    assert track["worst"]["depth_pct"] == 5e-324 and track["worst"]["periods"] == 1000
    assert track["worst"]["peak"] == panel[999]["date"]
    json.dumps(result, allow_nan=False)


def test_all_points_against_independent_exact_wealth_and_high_water_marks():
    rng = random.Random(7181)
    panel = rows([rng.randrange(-50, 55) for _ in range(200)], [rng.randrange(-25, 25) for _ in range(200)])
    original = deepcopy(panel)
    tracks = evaluate(panel, "observation")["tracks"]
    assert original == panel
    for name, track in tracks.items():
        portfolio = benchmark = high = Fraction(1)
        expected = []
        for row in panel:
            portfolio *= Fraction(100 + row["portfolio"], 100)
            benchmark *= Fraction(100 + row["benchmark"], 100)
            value = {"portfolio": portfolio, "benchmark": benchmark, "relative": portfolio / benchmark}[name]
            high = max(high, value)
            expected.append(float(100 * (1 - value / high)))
        assert series(track, "depth_pct") == pytest.approx(expected, abs=1e-12)
        assert track["summary"]["max_depth_pct"] == pytest.approx(max(expected), abs=1e-12)
        assert track["summary"]["underwater_periods"] == sum(v > 0 for v in expected)


@pytest.mark.parametrize("field,value", [("portfolio", -101), ("benchmark", float("nan")), ("date", "bad")])
def test_invalid_returns_or_dates_fail_before_reporting(field, value):
    panel = rows([0, 2])
    panel[-1][field] = value
    with pytest.raises(PracticeInputError):
        evaluate(panel, "observation")


def test_calendar_must_increase_and_frequency_must_be_explicit():
    panel = rows([0, 2])
    with pytest.raises(PracticeInputError):
        evaluate(panel[::-1], "observation")
    with pytest.raises(PracticeInputError):
        evaluate(panel, "auto")


def test_benchmark_gap_cannot_recapitalize_an_observed_zero_portfolio():
    panel = rows([-100, 40, 10, -100, 30, None, -10, 20], [20, None, 5, 6, 8, 3, 0, 0])
    tracks = evaluate(panel, "observation")["tracks"]
    relative = tracks["relative"]
    assert series(relative, "status") == ["observed", "missing", "zero_portfolio_base", "zero_portfolio_base",
                                           "zero_portfolio_base", "missing", "observed", "observed"]
    assert series(relative, "depth_pct") == [100, None, None, None, None, None, 10, 0]
    assert series(tracks["portfolio"], "depth_pct") == [100, 100, 100, 100, 100, None, 10, 0]
    assert relative["episodes"][0]["status"] == "interrupted"
    assert relative["episodes"][1]["status"] == "recovered"


def test_relative_cannot_start_from_zero_even_if_first_benchmark_observation_arrives_late():
    panel = rows([-100, 0, 10, -50], [None, 5, 0, 0])
    panel[-1]["break_before"] = True
    relative = evaluate(panel, "observation")["tracks"]["relative"]
    assert series(relative, "status") == ["missing", "zero_portfolio_base", "zero_portfolio_base", "observed"]
    assert relative["summary"]["valid"] == 1 and relative["summary"]["max_depth_pct"] == 50
