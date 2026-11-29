from dataclasses import replace
from math import sqrt

import pandas as pd
import pytest

from finahinking.p8_2.contracts import DatasetSnapshot, MarketObservation
from finahinking.research import forward_lab
from finahinking.research.screening_lab import calculate as screen

DATES = tuple(pd.date_range("2026-01-05T16:00:00Z", periods=7))
CUTOFF = "2026-01-07T16:15:00Z"
EVALUATION = "2026-01-09T16:15:00Z"
MOMENTUM = {"momentum": 1, "volatility": 0, "liquidity": 0}
RULE = {"as_of": CUTOFF, "lookback": 2, "weights": MOMENTUM}
PARAMS = {**RULE, "evaluation_as_of": EVALUATION, "period_count": 1,
          "spacing_days": 1, "holding_periods": 1, "group_size": 1}
PRICES = {"A": (80, 90, 100, 50, 60, 60, 60), "B": (100, 110, 125, 80, 80, 80, 80),
          "C": (100, 100, 100, 120, 96, 96, 96), "D": (100, 90, 80, 100, 90, 90, 90)}


def snapshot(prices=PRICES, *, changes=None, extras=(), adjustment="RAW", as_of="2026-01-12T18:00:00Z"):
    changes = changes or {}
    rows = []
    for symbol, series in prices.items():
        for index, (stamp, price) in enumerate(zip(DATES, series)):
            bar = MarketObservation(symbol, stamp, price, price, price, price, volume=100, amount=1000,
                                    available_at=stamp + pd.Timedelta(minutes=15), suspended=False)
            update = changes.get((symbol, index), {})
            if update is not None:
                rows.append(replace(bar, **update))
    rows.extend(extras)
    return DatasetSnapshot("forward-hand-example", tuple(sorted(rows, key=lambda row: (row.instrument, row.timestamp))),
                           as_of=as_of, mode="SAMPLE", provenance={"adjustment": adjustment,
                           "asset_classes": {row.instrument: "ETF" if row.instrument == "B" else "EQUITY" for row in rows},
                           "units": {"price_currency": "CNY", "volume_unit": "shares"}})


def test_hand_calculated_tied_ranks_next_close_returns_ic_and_group_spread():
    frozen = snapshot()
    clean, result = forward_lab.evaluate(frozen, PARAMS)
    assert clean["snapshot_ref"] == frozen.fingerprint
    assert forward_lab.calculate(frozen, clean) == result
    assert result["method_version"] == forward_lab.METHOD
    assert result["units"] == {"price_currency": "CNY", "adjustment": "RAW", "return": "ratio", "spread": "ratio"}
    assert len(result["periods"]) == 1
    period = result["periods"][0]
    assert period["signal_window"] == {"dates": ["2026-01-05", "2026-01-06", "2026-01-07"], "required_days": 3}
    assert period["holding_window"] == {"dates": ["2026-01-08", "2026-01-09"], "required_days": 2,
                                        "entry_date": "2026-01-08", "exit_date": "2026-01-09"}
    rows = period["rows"]
    assert [(r["instrument"], r["rank"]) for r in rows] == [("A", 1), ("B", 1), ("C", 3), ("D", 4)]
    assert [r["label"]["return"] for r in rows] == [0.2, 0, -0.2, -0.1]
    assert [(r["label"]["entry_close"], r["label"]["exit_close"]) for r in rows] == [
        (50, 60), (80, 80), (120, 96), (100, 90)]
    assert period["groups"]["top"] == {"members": ["A", "B"], "labeled": 2, "mean_return": .1}
    assert period["groups"]["bottom"] == {"members": ["D"], "labeled": 1, "mean_return": -.1}
    assert period["rank_ic"] == pytest.approx(3.5 / sqrt(4.5 * 5))
    assert period["spread"] == .2 and period["hit"] is True and period["status"] == "comparable"
    assert result["summary"] == {"period_count": 1, "comparable_periods": 1, "hits": 1, "hit_rate": 1.0,
                                 "mean_spread": .2, "ic_periods": 1, "mean_rank_ic": period["rank_ic"],
                                 "ranked_samples": 4, "labeled_samples": 4}


def test_signal_book_is_point_in_time_and_every_period_matches_standalone_screen(monkeypatch):
    normal = snapshot()
    duplicate = replace(normal.observations[0], timestamp="2026-01-06T10:00:00Z",
                        available_at="2026-01-08T18:00:00Z")
    bad_clock = replace(duplicate, instrument="BAD", timestamp="2026-01-10T15:00:00Z",
                        available_at="2026-01-06T10:00:00Z")
    future_symbol = replace(duplicate, instrument="FUTURE", available_at="2026-01-12T09:00:00Z")
    frozen = snapshot(extras=[duplicate, bad_clock, future_symbol],
                      changes={("B", 2): {"available_at": "2026-01-08T07:00:00Z"}, ("D", 0): {"available_at": None}})
    original = forward_lab.rank_visible
    compared = []

    def audit(provenance, mode, rule, effective, visible):
        for symbol, daily in visible.items():
            assert symbol not in {"BAD", "FUTURE"}
            for bars in daily.values():
                assert bars == sorted(bars, key=lambda row: row.timestamp)
                assert all(max(row.timestamp, row.available_at) <= effective for row in bars)
        actual = original(provenance, mode, rule, effective, visible)
        assert set(rule).isdisjoint({*forward_lab.CONTROLS, "evaluation_as_of"})
        assert actual == screen(frozen, rule)
        compared.append(effective)
        return actual

    monkeypatch.setattr(forward_lab, "rank_visible", audit)
    params = {**PARAMS, "as_of": "2026-01-09T16:15:00Z", "evaluation_as_of": "2026-01-11",
              "period_count": 5}
    result = forward_lab.calculate(frozen, params)
    assert len(compared) == 5 and compared == sorted(compared)
    late_day = result["periods"][2]
    assert late_day["excluded"] == [{"instrument": "B", "reason_code": "incomplete_window",
                                    "reason": "比较窗口需要 3 个观测日，此标的覆盖 2 个。"},
                                   {"instrument": "D", "reason_code": "incomplete_window",
                                    "reason": "比较窗口需要 3 个观测日，此标的覆盖 2 个。"}]


def test_late_and_never_published_labels_cannot_move_signal_members_or_reveal_future_quotes():
    changes = {("A", 4): {"available_at": "2026-01-11T10:00:00Z"}}
    frozen = snapshot(changes=changes)
    early = forward_lab.calculate(frozen, PARAMS)["periods"][0]
    removed = snapshot(changes={("A", 4): None})
    assert early == forward_lab.calculate(removed, PARAMS)["periods"][0]
    assert early["groups"]["top"] == {"members": ["A", "B"], "labeled": 1, "mean_return": None}
    label = early["rows"][0]["label"]
    assert label["status"] == "missing_at_evaluation" and label["issue_date"] == "2026-01-09"
    assert label["exit_close"] is None and label["return"] is None
    assert early["status"] == "incomplete_groups" and early["hit"] is None and early["spread"] is None
    assert early["coverage"]["labeled"] == 3
    late = forward_lab.calculate(frozen, {**PARAMS, "evaluation_as_of": "2026-01-11T10:00:00Z"})["periods"][0]
    assert late["rows"][0]["label"]["available_at"] == "2026-01-11T10:00:00+00:00"
    assert late["groups"]["top"]["members"] == early["groups"]["top"]["members"]
    assert late["spread"] == .2 and late["coverage"]["labeled"] == 4
    pending = forward_lab.calculate(frozen, {**PARAMS, "evaluation_as_of": "2026-01-08"})["periods"][0]
    assert pending["status"] == "not_matured" and pending["holding_window"]["exit_date"] is None
    assert {r["label"]["status"] for r in pending["rows"]} == {"not_matured"}
    clamped = forward_lab.calculate(snapshot(as_of="2026-01-08T18:00:00Z"), PARAMS)
    assert clamped["evaluation_cutoff"] == "2026-01-08T18:00:00+00:00" and clamped["periods"] == [pending]


def test_invisible_symbol_and_post_evaluation_data_cannot_create_extra_sessions_or_change_results():
    normal = snapshot()
    later = replace(normal.observations[0], instrument="FUTURE_ONLY", timestamp="2026-01-07T23:59:59Z",
                    available_at="2026-01-10T09:00:00Z")
    never = replace(later, instrument="NEVER", available_at=None)
    added = snapshot(extras=[later, never])
    assert added.fingerprint != normal.fingerprint
    assert forward_lab.calculate(added, PARAMS) == forward_lab.calculate(normal, PARAMS)
    explicit = forward_lab.calculate(added, {**PARAMS, "instruments": ["FUTURE_ONLY", "A", "NEVER"]})["periods"][0]
    assert [row["instrument"] for row in explicit["rows"]] == ["A"]
    assert {row["reason_code"] for row in explicit["excluded"]} == {"no_visible_prices"}
    for sel, members in [("ETF", {"B"}), ("EQUITY", {"A", "C", "D"})]:
        selected = forward_lab.calculate(added, {**PARAMS, "asset_class": sel})["periods"][0]
        assert {r["instrument"] for r in selected["rows"]} == members


def test_suspension_anywhere_in_holding_window_missing_status_duplicate_and_bad_time_are_explicit():
    bars = snapshot().observations
    duplicate = replace(bars[0], instrument="D", timestamp="2026-01-09T10:00:00Z",
                        available_at="2026-01-09T10:01:00Z")
    frozen = snapshot(changes={("A", 4): {"suspended": True}, ("B", 4): {"suspended": None},
                               ("C", 4): {"available_at": "2026-01-07T10:00:00Z"}}, extras=[duplicate])
    params = {**PARAMS, "evaluation_as_of": "2026-01-10", "holding_periods": 2}
    period = forward_lab.calculate(frozen, params)["periods"][0]
    assert period["holding_window"]["exit_date"] == "2026-01-10"
    assert [(row["label"]["status"], row["label"]["valid_days"]) for row in period["rows"]] == [
        ("suspended", 2), ("unknown_suspension", 2), ("invalid_availability", 2), ("multiple_daily_bars", 2)]
    assert period["coverage"]["labeled"] == 0
    assert period["spread"] is None and period["rank_ic"] is None
    no_raw = snapshot(adjustment="UNKNOWN")
    result = forward_lab.calculate(no_raw, {**PARAMS, "weights": {"momentum": 0, "volatility": 0, "liquidity": 1}})
    assert result["periods"][0]["coverage"]["eligible"] == 4
    assert {row["label"]["status"] for row in result["periods"][0]["rows"]} == {"unknown_price_basis"}
    assert result["summary"]["mean_spread"] is None


def test_tie_across_both_groups_constant_ranks_and_small_ic_samples_have_distinct_states():
    equal_scores = snapshot({symbol: (*PRICES["A"][:3], *series[3:]) for symbol, series in PRICES.items()})
    period = forward_lab.calculate(equal_scores, PARAMS)["periods"][0]
    assert period["status"] == "overlapping_ties" and period["groups"]["top"]["members"] == []
    assert period["ic_status"] == "constant_scores" and period["rank_ic"] is None
    equal_returns = snapshot({symbol: (*series[:3], 100, 110, 110, 110) for symbol, series in PRICES.items()})
    flat = forward_lab.calculate(equal_returns, PARAMS)
    period = flat["periods"][0]
    assert period["spread"] == 0 and period["hit"] is False and flat["summary"]["hit_rate"] == 0
    assert period["ic_status"] == "constant_returns" and period["rank_ic"] is None
    sparse = forward_lab.calculate(snapshot(), {**PARAMS, "instruments": ["A", "D"], "group_size": 2})
    assert sparse["periods"][0]["status"] == "insufficient_ranks"
    assert sparse["periods"][0]["ic_status"] == "insufficient_pairs"
    assert sparse["summary"]["hit_rate"] is None and sparse["summary"]["mean_rank_ic"] is None
    empty = forward_lab.calculate(snapshot(), {**PARAMS, "lookback": 100})["periods"][0]
    assert empty["status"] == "no_ranks" and empty["coverage"] == {"universe": 4, "eligible": 0, "excluded": 4, "labeled": 0}


def test_equal_labels_share_average_ranks():
    exits = {"A": 110, "B": 110, "C": 100, "D": 90}
    frozen = snapshot({symbol: (*series[:3], 100, exits[symbol], 100, 100) for symbol, series in PRICES.items()})
    period = forward_lab.calculate(frozen, PARAMS)["periods"][0]
    assert [row["label"]["return"] for row in period["rows"]] == [.1, .1, 0, -.1]
    assert period["rank_ic"] == 1 and period["ic_status"] == "defined"


@pytest.mark.parametrize("invalid", [{"evaluation_as_of": "2026-01-06"}, {"evaluation_as_of": "bad"},
                                     {"evaluation_as_of": None}, {"period_count": 25}, {"period_count": True},
                                     {"spacing_days": 0}, {"holding_periods": 61}, {"group_size": 0},
                                     {"unknown": 1}, {"snapshot_ref": "f" * 64}, {"weights": {"momentum": 1}}])
def test_invalid_controls_are_rejected(invalid):
    with pytest.raises(forward_lab.ForwardInputError):
        forward_lab.calculate(snapshot(), {**PARAMS, **invalid})


def test_oversized_signal_universe_can_be_narrowed_explicitly():
    frozen = snapshot({f"asset-{i:03d}": PRICES["A"] for i in range(101)})
    with pytest.raises(forward_lab.ForwardInputError, match="100 个标的"):
        forward_lab.calculate(frozen, PARAMS)
    clean, result = forward_lab.evaluate(frozen, {**PARAMS, "instruments": "asset-002, asset-001"})
    assert clean["instruments"] == ["asset-001", "asset-002"]
    assert result["periods"][0]["coverage"]["universe"] == 2
