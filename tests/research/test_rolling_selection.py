"""Calendar decisions, paired outcomes and the NAV cost equation on deterministic paths."""

import calendar
import csv
import io
import json
import math
from copy import deepcopy
from datetime import date, timedelta

import pytest

from finahinking.research.practice_inputs import PracticeInputError
from finahinking.research.rolling_selection import evaluate, normalize_settings
from finahinking.research.selection_study import create, extend


def month(i, year=2000):
    y, m = divmod(12 * year + i, 12)
    return date(y, m + 1, calendar.monthrange(y, m + 1)[1]).isoformat()


def row(i, a=1.0, b=0.0, benchmark=0.0, *, stamped=False):
    day = month(i)
    return {"date": day, "values": [a, b], "benchmark": benchmark, "break_before": False,
            "available_at": day + "T23:59:59.999999Z" if stamped else None}


def document(rows, names=("A", "B")):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["date", "benchmark", *names, "available_at"])
    for r in rows:
        writer.writerow([r["date"], r["benchmark"], *r["values"], r["available_at"]])
    return stream.getvalue()


def study(rows, cutoff=23, names=("A", "B")):
    return create({"csv": document(rows, names), "train_end": month(cutoff)})


def parent(rows, cutoff=23):
    # Supply just the frozen fields consumed by the replay for numerical boundary cases.
    return {"inputs": {"frequency": "monthly", "candidates": ["A", "B"],
                       "train_end": month(cutoff), "rows": rows},
            "results": {"training": {"selected": "A"}}}


def switch_rows():
    return ([row(i) for i in range(24)]
            + [row(i, 0.0, 3.0, 0.2) for i in range(24, 36)]
            + [row(i, 0.0, 2.0, 0.2) for i in range(36, 48)]
            + [row(i, 0.0, 1.0, 0.2) for i in range(48, 51)])


def test_settings_are_canonical_and_allow_fractional_cost():
    assert normalize_settings({}) == {"lookback": 60, "holding": 12, "switch_bps": 10.0}
    assert normalize_settings({"lookback": "240", "holding": "1", "switch_bps": "2.75"}) == {
        "lookback": 240, "holding": 1, "switch_bps": 2.75}
    assert normalize_settings({"lookback": 24, "holding": 24, "switch_bps": 1000})["switch_bps"] == 1000
    assert json.dumps(normalize_settings({"switch_bps": -0.0})) == json.dumps(normalize_settings({"switch_bps": 0}))


@pytest.mark.parametrize("settings", [
    None, [], {"extra": 1}, {"lookback": 23}, {"lookback": 241}, {"lookback": True},
    {"lookback": 60.0}, {"lookback": "6e1"}, {"holding": 0}, {"holding": 25},
    {"holding": 1.5}, {"holding": False}, {"switch_bps": None}, {"switch_bps": True},
    {"switch_bps": ""}, {"switch_bps": float("nan")}, {"switch_bps": "Infinity"},
    {"switch_bps": -0.01}, {"switch_bps": 1000.01},
])
def test_invalid_settings(settings):
    with pytest.raises(PracticeInputError):
        normalize_settings(settings)


def test_known_switch_is_charged_once_on_entering_wealth_and_paths_use_identical_months():
    s = study(switch_rows())
    raw = deepcopy(s)
    settings = {"lookback": 24, "holding": 12, "switch_bps": 25}
    replay = evaluate(s, settings)
    assert replay == evaluate(s, settings) and s == raw
    summary, folds, periods = (replay[k] for k in ("summary", "folds", "periods"))
    assert summary["status"] == "complete" and summary["fixed"] == "A"
    assert summary["folds"] == summary["qualified_folds"] == 3
    assert summary["expected"] == summary["paired"] == 27 and summary["coverage"] == 1
    assert summary["clock"] == "retrospective" and summary["switches"] == 1
    assert [f["cutoff"] for f in folds] == [month(i) for i in (23, 35, 47)]
    assert [f["winner"] for f in folds] == ["A", "B", "B"]
    assert [f["switch"] for f in folds] == ["initial", "changed", "unchanged"]
    assert [f["mean_active_pp"] for f in folds] == [1.0, 1.4, 2.3]
    assert folds[-1]["hold_end"] == month(59) and summary["last"] == month(50)
    assert [p["date"] for p in periods] == [month(i) for i in range(24, 51)]
    assert [p["fold"] for p in periods] == [1] * 12 + [2] * 12 + [3] * 3
    assert all(p["paired"] and p["status"] == "observed" for p in periods)
    assert [p["date"] for p in periods if p["switch"]] == [month(36)]
    assert [p["cost_bps"] for p in periods] == [0] * 12 + [25] + [0] * 14
    assert periods[12]["net_pct"] == pytest.approx(100 * (0.9975 * 1.02 - 1))
    growth = 1.02 ** 12 * 1.01 ** 3
    assert summary["gross_return_pct"] == pytest.approx(100 * (growth - 1))
    assert summary["net_return_pct"] == pytest.approx(100 * (growth * 0.9975 - 1))
    assert summary["fixed_return_pct"] == 0
    assert summary["benchmark_return_pct"] == pytest.approx(100 * (1.002 ** 27 - 1))
    assert summary["break_even_bps"] == pytest.approx(10_000 * (1 - 1 / growth))
    assert summary["break_even_reason"] == "solved"
    zero_cost = evaluate(s, {**settings, "switch_bps": 0})
    assert zero_cost["folds"] == folds
    assert zero_cost["summary"]["switches"] == 1 and zero_cost["periods"][12]["switch"]
    assert zero_cost["summary"]["net_return_pct"] == summary["gross_return_pct"]
    assert zero_cost["summary"]["break_even_bps"] == summary["break_even_bps"]


def test_future_returns_and_future_stamps_do_not_rewrite_prior_decisions_or_known_periods():
    rows = [row(i) for i in range(27)]
    original = study(rows)
    settings = {"lookback": 24, "holding": 6}
    before = evaluate(original, settings)
    later = [row(i, -10, 500, stamped=True) for i in range(27, 42)]
    after = evaluate(extend(original, document(later)), settings)
    assert before["folds"] == after["folds"][:1]
    assert before["periods"] == after["periods"][:3]
    assert after["folds"][0]["clock"] == "retrospective"
    assert after["folds"][1]["clock"] == "available_at_cutoff"
    assert after["folds"][1]["common"] == 3 and after["folds"][1]["winner"] is None
    assert after["summary"]["clock"] == "mixed"
    assert after == evaluate(study(rows + later), settings)


def test_origin_clock_filters_common_family_at_utc_day_end_and_later_admits_matured_data():
    rows = [row(i, stamped=True) for i in range(32)]
    cutoff = date.fromisoformat(month(29))
    tomorrow = (cutoff + timedelta(days=1)).isoformat()
    rows[5]["available_at"] = None
    rows[10]["available_at"] = tomorrow + "T00:00:00Z"
    rows[12]["values"][1] = None
    rows[13]["benchmark"] = None
    rows[29]["available_at"] = tomorrow + "T01:30:00+02:00"  # 23:30 UTC on the cutoff.
    del rows[17]
    replay = evaluate(study(rows, 29), {"lookback": 30, "holding": 1})
    first, second = replay["folds"]
    assert first["train_start"] == month(0) and first["cutoff"] == month(29)
    assert first["expected"] == 30 and first["common"] == 25 and first["coverage"] == 25 / 30
    assert first["excluded"] == {"absent": 1, "missing": 2, "late": 1, "undated": 1}
    assert first["winner"] == second["winner"] == "A" and second["common"] == 26
    assert not second["excluded"]["late"]
    assert replay["summary"]["clock"] == "available_at_cutoff"


def test_clock_persists_after_earliest_stamped_row_leaves_the_trailing_window():
    rows = [row(i, stamped=i == 0) for i in range(40)]
    fold = evaluate(parent(rows, 38), {"lookback": 24})["folds"][0]
    assert fold["clock"] == "available_at_cutoff"
    assert fold["common"] == 0 and fold["excluded"]["undated"] == 24 and fold["winner"] is None


def test_common_minimum_and_full_requested_calendar_denominator_both_apply():
    rows = [row(i) for i in range(25)]
    s = study(rows)
    edge = evaluate(s, {"lookback": 30})["folds"][0]
    assert edge["common"] == 24 and edge["coverage"] == 0.8 and edge["winner"] == "A"
    short = evaluate(s, {"lookback": 31})["folds"][0]
    assert short["expected"] == 31 and short["common"] == 24 and short["winner"] is None
    assert short["mean_active_pp"] is None and short["tied"] == []
    rows = [row(i, b=None if i == 20 else 0.0) for i in range(37)]
    below_min = evaluate(study(rows, 35), {"lookback": 24})["folds"][0]
    assert below_min["coverage"] == 23 / 24 and below_min["winner"] is None


def test_rounded_mean_ties_choose_the_parent_name_order():
    rows = [row(i, 1.0000000000004, 1.0) for i in range(25)]
    s = study(rows, names=("a", "Z"))
    training = s["results"]["training"]
    first = evaluate(s, {"lookback": 24})["folds"][0]
    assert first["tied"] == training["tied"] == ["Z", "a"]
    assert first["winner"] == training["selected"] == "Z"
    assert first["mean_active_pp"] == 1.0


def test_missing_months_unqualified_folds_and_unknown_reentry_keep_their_dates():
    rows = [row(i) if i < 24 else row(i, 0.0, 2.0) for i in range(66)]
    rows[24]["values"][1] = None  # Not held in this fold, but removes a joint training row later.
    rows[61]["values"][0] = None
    rows[62]["benchmark"] = None
    rows[63]["values"][1] = None
    del rows[25]
    replay = evaluate(study(rows), {"lookback": 24, "holding": 12})
    summary, folds, periods = (replay[k] for k in ("summary", "folds", "periods"))
    assert [f["winner"] for f in folds] == ["A", None, None, "B"]
    assert [f["switch"] for f in folds] == ["initial", "unselected", "unselected", "unknown"]
    assert [p["date"] for p in periods] == [month(i) for i in range(24, 66)]
    assert periods[0]["paired"] and periods[1]["status"] == "missing"
    assert all(periods[1][k] is None for k in ("net_pct", "gross_pct", "fixed_pct", "benchmark_pct"))
    skipped = periods[12]
    assert skipped["status"] == "unselected" and skipped["fixed_pct"] == skipped["benchmark_pct"] == 0
    assert skipped["gross_pct"] is skipped["net_pct"] is skipped["cost_bps"] is None
    reentry = periods[36]
    assert reentry["winner"] == "B" and reentry["status"] == "unknown_switch" and not reentry["switch"]
    assert reentry["gross_pct"] == 2 and reentry["cost_bps"] is reentry["net_pct"] is None
    assert [p["status"] for p in periods[37:]] == ["missing"] * 3 + ["observed"] * 2
    assert periods[37]["net_pct"] == 2 and periods[37]["fixed_pct"] is None
    assert summary["status"] == summary["break_even_reason"] == "incomplete"
    assert summary["expected"] == 42 and summary["paired"] == 13 and summary["switches"] == 0
    assert all(summary[k] is None for k in ("gross_return_pct", "net_return_pct", "fixed_return_pct",
                                           "benchmark_return_pct", "break_even_bps"))


def test_fixed_parent_uses_all_original_training_and_first_choice_never_pays_a_fee():
    rows = ([row(i, 5, 0) for i in range(24)]
            + [row(i, 0, 1) for i in range(24, 48)]
            + [row(i, 1, 2) for i in range(48, 52)])
    replay = evaluate(study(rows, 47), {"lookback": 24, "switch_bps": 1000})
    summary, folds, periods = (replay[k] for k in ("summary", "folds", "periods"))
    assert summary["fixed"] == "A" and folds[0]["winner"] == "B"
    assert folds[0]["switch"] == "initial" and all(p["cost_bps"] == 0 for p in periods)
    assert summary["gross_return_pct"] == summary["net_return_pct"] == pytest.approx(100 * (1.02 ** 4 - 1))
    assert summary["fixed_return_pct"] == pytest.approx(100 * (1.01 ** 4 - 1))
    assert summary["break_even_bps"] is None and summary["break_even_reason"] == "no_switches"


@pytest.mark.parametrize(("fixed", "rolling", "reason", "threshold"), [
    (0.0, 0.0, "at_parity", 0.0), (0.0, -1.0, "already_behind", None),
    (0.0, -100.0, "wipeout", None), (-100.0, 2.0, "wipeout", None),
    (-100.0, -100.0, "wipeout", None),
])
def test_break_even_limits_and_wipeouts(fixed, rolling, reason, threshold):
    rows = switch_rows()[:37]
    rows[-1] = row(36, fixed, rolling)
    summary = evaluate(parent(rows), {"lookback": 24})["summary"]
    assert summary["switches"] == 1 and summary["status"] == "complete"
    assert summary["break_even_reason"] == reason and summary["break_even_bps"] == threshold
    if fixed == -100:
        assert summary["fixed_return_pct"] == -100
    if rolling == -100:
        assert summary["gross_return_pct"] == summary["net_return_pct"] == -100


def test_break_even_resolves_a_one_ulp_return_spread_even_if_benchmark_wipes_out():
    rows = switch_rows()[:37]
    fixed = math.nextafter(1_000_000.0, 0.0)
    rows[-1] = row(36, fixed, 1_000_000.0, -100.0)
    summary = evaluate(parent(rows), {"lookback": 24})["summary"]
    assert summary["benchmark_return_pct"] == -100 and summary["break_even_reason"] == "solved"
    assert summary["break_even_bps"] == pytest.approx(10_000 * (1_000_000.0 - fixed) / 1_000_100, abs=1e-25)


def test_overflowing_paths_are_json_safe_and_a_later_total_loss_is_exact():
    rows = [row(i) for i in range(24)] + [row(i, 1_000_000, 0, 1_000_000) for i in range(24, 140)]
    replay = evaluate(parent(rows), {"lookback": 24})
    summary = replay["summary"]
    assert summary["status"] == "complete" and summary["paired"] == 116
    assert summary["overflow_tracks"] == ["gross", "net", "fixed", "benchmark"]
    assert all(summary[k + "_return_pct"] is None for k in summary["overflow_tracks"])
    json.dumps(replay, allow_nan=False)
    rows[-1] = row(139, -100, 0, 1_000_000)
    summary = evaluate(parent(rows), {"lookback": 24})["summary"]
    assert summary["gross_return_pct"] == summary["fixed_return_pct"] == summary["net_return_pct"] == -100
    assert summary["overflow_tracks"] == ["benchmark"] and summary["break_even_reason"] == "wipeout"


def test_requires_monthly_parent_winner_and_bounds_the_calendar_before_expanding_gaps():
    s = parent([row(i) for i in range(24)])
    pending = evaluate(s, {})
    assert pending["periods"] == pending["folds"] == []
    assert pending["summary"]["status"] == pending["summary"]["break_even_reason"] == "pending"
    assert pending["summary"]["first"] is pending["summary"]["last"] is None
    invalid = deepcopy(s)
    invalid["inputs"]["frequency"] = "observation"
    with pytest.raises(PracticeInputError, match="月度"):
        evaluate(invalid, {})
    invalid = deepcopy(s)
    invalid["results"]["training"]["selected"] = None
    with pytest.raises(PracticeInputError, match="冻结"):
        evaluate(invalid, {})
    s["inputs"]["rows"].append(row(23 + 2000))
    allowed = evaluate(s, {"holding": 24, "lookback": 24})
    assert len(allowed["periods"]) == allowed["summary"]["expected"] == 2000
    s["inputs"]["rows"][-1] = row(23 + 2001)
    with pytest.raises(PracticeInputError, match="2,000"):
        evaluate(s, {})


@pytest.mark.parametrize(("year", "start", "end"), [(1, 0, 12), (9999, 0, 11)])
def test_requested_window_respects_iso_calendar_boundaries(year, start, end):
    rows = [row(i) for i in range(end + 1)]
    for i, r in enumerate(rows):
        r["date"] = month(i, year)
    s = parent(rows)
    s["inputs"]["train_end"] = month(start, year)
    replay = evaluate(s, {"lookback": 240, "holding": 24})
    fold = replay["folds"][0]
    assert date.fromisoformat(fold["train_start"]) <= date.fromisoformat(fold["cutoff"])
    assert date.fromisoformat(fold["hold_end"]) >= date.fromisoformat(replay["periods"][-1]["date"])
    assert fold["expected"] == 240 and fold["common"] == 1
