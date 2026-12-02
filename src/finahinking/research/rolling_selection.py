"""Walk-forward selection on the monthly calendar of a frozen candidate study."""

import calendar
import math
from datetime import date

from .practice_inputs import PracticeInputError, count, instant, number
from .return_panel import MAX_ROWS
from .selection_statistics import _month

DEFAULTS = {"lookback": 60, "holding": 12, "switch_bps": 10.0}


def normalize_settings(values):
    if not isinstance(values, dict) or set(values) - DEFAULTS.keys():
        raise PracticeInputError("滚动设置只接受回看月数、持有月数和每次换选成本。")
    settings = {**DEFAULTS, **values}
    cost = number(settings["switch_bps"], "每次换选成本（基点）", minimum=0, maximum=1000)
    return {
        "lookback": count(settings["lookback"], "回看月数", 24, 240),
        "holding": count(settings["holding"], "持有月数", 1, 24),
        "switch_bps": cost or 0.0,
    }


def _month_end(month):
    # A requested window may extend past the first or last representable year.
    month = min(max(month, date.min.year * 12), date.max.year * 12 + 11)
    year, offset = divmod(month, 12)
    last_day = calendar.monthrange(year, offset + 1)[1]
    return date(year, offset + 1, last_day).isoformat()


def _decision(names, by_month, releases, origin, lookback):
    start = origin - lookback + 1
    cutoff = _month_end(origin)
    excluded = {"absent": 0, "undated": 0, "late": 0, "missing": 0}
    common = []
    for month in range(start, origin + 1):
        row = by_month.get(month)
        if row is None:
            excluded["absent"] += 1
        elif releases and month not in releases:
            excluded["undated"] += 1
        elif releases and releases[month] > cutoff:
            excluded["late"] += 1
        elif row["benchmark"] is None or None in row["values"]:
            excluded["missing"] += 1
        else:
            common.append(row)

    n = len(common)
    tied, best = [], None
    if n >= 24 and 5 * n >= 4 * lookback:
        scores = {
            name: round(math.fsum(r["values"][j] - r["benchmark"] for r in common) / n, 12)
            for j, name in enumerate(names)
        }
        best = max(scores.values())
        tied = sorted(name for name, score in scores.items() if score == best)
    return {
        "cutoff": cutoff, "train_start": _month_end(start), "expected": lookback, "common": n,
        "coverage": n / lookback, "excluded": excluded,
        "clock": "available_at_cutoff" if releases else "retrospective",
        "winner": tied[0] if tied else None, "mean_active_pp": best, "tied": tied,
    }


def _switch_state(fold, previous, winner):
    if winner is None:
        return "unselected"
    if fold == 1:
        return "initial"
    if previous is None:
        return "unknown"
    return "unchanged" if previous == winner else "changed"


def _period(month, row, fold, first, winner_index, fixed_index, switch_bps):
    gross = row["values"][winner_index] if row is not None and winner_index is not None else None
    fixed = row["values"][fixed_index] if row is not None else None
    benchmark = row["benchmark"] if row is not None else None
    changed = first and fold["switch"] == "changed"
    unknown = first and fold["switch"] == "unknown"
    fee = switch_bps if changed else 0.0
    if winner_index is None or unknown:
        fee = None
    # Equivalent to (1 - fee / 10,000) * (1 + gross / 100), applied to entering NAV.
    net = None if fee is None or gross is None else gross - (100 + gross) * (fee / 10_000)
    if winner_index is None:
        status = "unselected"
    elif None in (gross, fixed, benchmark):
        status = "missing"
    elif unknown:
        status = "unknown_switch"
    else:
        status = "observed"
    return {
        "date": _month_end(month), "fold": fold["fold"], "winner": fold["winner"],
        "switch": changed, "cost_bps": fee, "gross_pct": gross, "net_pct": net,
        "fixed_pct": fixed, "benchmark_pct": benchmark, "paired": status == "observed",
        "status": status,
    }


def _log_factor(pct):
    if pct == -100:
        return -math.inf
    if pct < -50:
        # Preserve the residual wealth of representable returns very close to a total loss.
        return math.log((100 + pct) / 100)
    return math.log1p(pct / 100)


def _total_pct(log_wealth):
    try:
        result = 100 * math.expm1(log_wealth)
    except OverflowError:
        return None
    return result if math.isfinite(result) else None


def _log_advantage(gross, fixed):
    # Log of the monthly wealth ratio. This preserves tiny spreads even on large returns.
    if gross >= fixed:
        return math.log1p((gross - fixed) / (100 + fixed))
    return -math.log1p((fixed - gross) / (100 + gross))


def _break_even(switches, periods, log_wealth):
    if log_wealth["gross"] == -math.inf or log_wealth["fixed"] == -math.inf:
        return None, "wipeout"
    if not switches:
        return None, "no_switches"
    advantage = math.fsum(_log_advantage(p["gross_pct"], p["fixed_pct"]) for p in periods)
    if advantage < 0:
        return None, "already_behind"
    if advantage == 0:
        return 0.0, "at_parity"
    return -10_000 * math.expm1(-advantage / switches), "solved"


def _summary(folds, periods, fixed, switch_bps):
    expected = len(periods)
    paired = sum(p["paired"] for p in periods)
    switches = sum(p["switch"] for p in periods)
    clocks = {fold["clock"] for fold in folds}
    clock = "mixed" if len(clocks) > 1 else next(iter(clocks), "pending")
    status = "pending" if not expected else "complete" if paired == expected else "incomplete"
    result = {
        "status": status, "clock": clock, "fixed": fixed, "folds": len(folds),
        "qualified_folds": sum(f["winner"] is not None for f in folds), "switches": switches,
        "first": periods[0]["date"] if periods else None, "last": periods[-1]["date"] if periods else None,
        "expected": expected, "paired": paired, "coverage": paired / expected if expected else 0.0,
        "gross_return_pct": None, "net_return_pct": None, "fixed_return_pct": None,
        "benchmark_return_pct": None, "overflow_tracks": [],
        "break_even_bps": None, "break_even_reason": status,
    }
    if status != "complete":
        return result
    gross_logs = [_log_factor(p["gross_pct"]) for p in periods]
    log_wealth = {
        "gross": math.fsum(gross_logs),
        "net": math.fsum([*gross_logs, switches * math.log1p(-switch_bps / 10_000)]),
        "fixed": math.fsum(_log_factor(p["fixed_pct"]) for p in periods),
        "benchmark": math.fsum(_log_factor(p["benchmark_pct"]) for p in periods),
    }
    for track, value in log_wealth.items():
        total = _total_pct(value)
        result[track + "_return_pct"] = total
        if total is None:
            result["overflow_tracks"].append(track)
    result["break_even_bps"], result["break_even_reason"] = _break_even(switches, periods, log_wealth)
    return result


def evaluate(parent_study, settings):
    """Replay a verified candidate study, using its full-training winner as the comparator."""
    settings = normalize_settings(settings)
    inputs = parent_study["inputs"]
    if inputs["frequency"] != "monthly":
        raise PracticeInputError("滚动回放需要月度候选收益；请选用月频的候选比较研究。")
    names = inputs["candidates"]
    fixed = parent_study["results"]["training"]["selected"]
    if fixed not in names:
        raise PracticeInputError("原研究需要先冻结一个入选候选，才能作为固定对照回放。")
    indices = {name: j for j, name in enumerate(names)}
    rows = inputs["rows"]
    split, last = _month(inputs["train_end"]), _month(rows[-1]["date"])
    if last - split > MAX_ROWS:
        raise PracticeInputError("训练截止后的回放跨度最多 2,000 个日历月，请缩短原研究范围。")

    by_month = {_month(row["date"]): row for row in rows}
    folds, periods = [], []
    releases = {}
    history_end = 0
    previous = None
    holding = settings["holding"]
    for fold_number, origin in enumerate(range(split, last, holding), start=1):
        cutoff = _month_end(origin)
        # Only inspect availability metadata once its observation month has entered history.
        while history_end < len(rows) and rows[history_end]["date"] <= cutoff:
            row = rows[history_end]
            if row["available_at"] is not None:
                released = instant(row["available_at"], "整行最晚可用时间")
                releases[_month(row["date"])] = released.date().isoformat()
            history_end += 1
        fold = _decision(names, by_month, releases, origin, settings["lookback"])
        winner = fold["winner"]
        fold.update(fold=fold_number, switch=_switch_state(fold_number, previous, winner),
                    hold_start=_month_end(origin + 1), hold_end=_month_end(origin + holding))
        folds.append(fold)
        for month in range(origin + 1, min(origin + holding, last) + 1):
            periods.append(_period(month, by_month.get(month), fold, month == origin + 1,
                                   indices.get(winner), indices[fixed], settings["switch_bps"]))
        previous = winner
    return {"summary": _summary(folds, periods, fixed, settings["switch_bps"]),
            "folds": folds, "periods": periods}
