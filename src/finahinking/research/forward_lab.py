"""Rebuild point-in-time screen ranks and evaluate later raw-close observations."""

from collections import defaultdict
from math import fsum, isfinite, sqrt
from statistics import mean

import pandas as pd

from finahinking.data.panel_contracts import MAX_PANEL_ROWS
from finahinking.p8_2.contracts import DatasetSnapshot

from .screening_lab import METHOD as SCREEN_METHOD
from .screening_lab import ScreeningInputError, _instant, _integer, rank_visible
from .screening_lab import normalize_inputs as normalize_screen

METHOD = "point-in-time-screen-forward-close.v1"
DEFAULTS = {"period_count": 6, "spacing_days": 7, "holding_periods": 5, "group_size": 1}
CONTROLS = {
    "period_count": ("信号期数", 1, 24), "spacing_days": ("信号间隔（自然日）", 1, 365),
    "holding_periods": ("收盘到收盘的持有期数", 1, 60), "group_size": ("前后组各取名额", 1, 50),
}
MIN_IC_PAIRS = 3
MAX_SYMBOLS = 100


class ForwardInputError(ValueError):
    """A research input the user can correct."""


def normalize_inputs(snapshot, inputs):
    if not isinstance(snapshot, DatasetSnapshot) or not isinstance(inputs, dict):
        raise ForwardInputError("请选择冻结行情并填写信号、持有期和评估截止时点。")
    if len(snapshot.observations) > MAX_PANEL_ROWS:
        raise ForwardInputError(f"每次排名验证最多读取 {MAX_PANEL_ROWS} 条冻结行情，请缩小快照范围。")
    values = dict(inputs)
    requested_evaluation = values.pop("evaluation_as_of", "")
    try:
        controls = {key: _integer(values.pop(key, DEFAULTS[key]), label, low, high)
                    for key, (label, low, high) in CONTROLS.items()}
        rule = normalize_screen(snapshot, values)
        latest = pd.Timestamp(rule["as_of"])
        evaluation = (max(latest, snapshot.as_of.tz_convert("UTC")) if requested_evaluation == ""
                      else _instant(requested_evaluation))
    except ScreeningInputError as exc:
        raise ForwardInputError(str(exc)) from None
    if evaluation < latest:
        raise ForwardInputError("评估截止时点应等于或晚于最后一次信号截止时点。")
    return {**rule, **controls, "evaluation_as_of": evaluation.isoformat()}


def _label(daily, dates, required, raw):
    label = {"status": "observed", "issue_date": None, "valid_days": 0,
             "entry_close": None, "exit_close": None, "available_at": None, "return": None}
    if not raw:
        label["status"] = "unknown_price_basis"
        return label
    latest = None
    for index, day in enumerate(dates):
        bars = daily.get(day, ())
        if not bars:
            issue = "missing_at_evaluation"
        elif len(bars) != 1:
            issue = "multiple_daily_bars"
        elif bars[0].available_at < bars[0].timestamp:
            issue = "invalid_availability"
        elif bars[0].suspended is not False:
            issue = "suspended" if bars[0].suspended else "unknown_suspension"
        else:
            row = bars[0]
            if index == 0:
                label["entry_close"] = row.close
            if index == required - 1:
                label["exit_close"] = row.close
            latest = row.available_at if latest is None else max(latest, row.available_at)
            label["valid_days"] += 1
            continue
        if label["issue_date"] is None:
            label.update(status=issue, issue_date=day.isoformat())
    if label["issue_date"] is not None:
        return label
    if len(dates) < required:
        label["status"] = "not_matured"
        return label
    value = label["exit_close"] / label["entry_close"] - 1
    if not isfinite(value):
        label["status"] = "numeric_range"
        return label
    label["available_at"] = latest.tz_convert("UTC").isoformat()
    label["return"] = round(value, 12)
    return label


def _group(members, labels):
    returns = [labels[symbol] for symbol in members if labels[symbol] is not None]
    return {"members": members, "labeled": len(returns),
            "mean_return": mean(returns) if members and len(returns) == len(members) else None}


def _groups(rows, size):
    # Membership is fixed by the full signal cross-section, before looking at labels.
    top, bottom = [], []
    if len(rows) < 2 * size:
        status = "insufficient_ranks"
    elif rows[size - 1]["score"] == rows[-size]["score"]:
        status = "overlapping_ties"
    else:
        status = "formed"
        top = [row["instrument"] for row in rows if row["score"] >= rows[size - 1]["score"]]
        bottom = [row["instrument"] for row in rows if row["score"] <= rows[-size]["score"]]
    labels = {row["instrument"]: row["label"]["return"] for row in rows}
    return {"status": status, "top": _group(top, labels), "bottom": _group(bottom, labels)}


def _rank_ic(rows):
    pairs = [(row["score"], row["label"]["return"]) for row in rows if row["label"]["return"] is not None]
    if len(pairs) < MIN_IC_PAIRS:
        return None, "insufficient_pairs"
    scores, returns = zip(*pairs)
    if len(set(scores)) == 1:
        return None, "constant_scores"
    if len(set(returns)) == 1:
        return None, "constant_returns"
    center = (len(pairs) + 1) / 2
    x = (pd.Series(scores).rank(method="average") - center).tolist()
    y = (pd.Series(returns).rank(method="average") - center).tolist()
    numerator = fsum(a * b for a, b in zip(x, y))
    denominator = sqrt(fsum(a * a for a in x) * fsum(b * b for b in y))
    return round(numerator / denominator, 12), "defined"


def _period(screen, evaluated, calendars, params):
    signal_day = pd.Timestamp(screen["as_of"]).date()
    symbols = [row["instrument"] for row in screen["rows"]]
    required = params["holding_periods"] + 1
    # Only the instruments actually ranked then may supply the label calendar.
    # A published suspension still establishes an observed session for its peers.
    dates = sorted({day for symbol in symbols for day in calendars.get(symbol, ()) if day > signal_day})[:required]
    raw = screen["units"]["adjustment"] == "RAW"
    rows = [{"instrument": row["instrument"], "rank": row["rank"], "score": row["score"],
             "signal_available_at": row["window_available_at"],
             "label": _label(evaluated[row["instrument"]], dates, required, raw)}
            for row in screen["rows"]]
    groups = _groups(rows, params["group_size"])
    top, bottom = (groups[key]["mean_return"] for key in ("top", "bottom"))
    spread = round(top - bottom, 12) if top is not None and bottom is not None else None
    ic, ic_status = _rank_ic(rows)
    if not rows:
        status = "no_ranks"
    elif not raw:
        status = "unknown_price_basis"
    elif len(dates) < required:
        status = "not_matured"
    elif groups["status"] != "formed":
        status = groups["status"]
    else:
        status = "comparable" if spread is not None else "incomplete_groups"
    day_text = [day.isoformat() for day in dates]
    return {"signal_as_of": screen["as_of"], "signal_cutoff": screen["visibility_cutoff"],
            "signal_window": screen["window"], "status": status,
            "holding_window": {"dates": day_text, "required_days": required,
                               "entry_date": day_text[0] if dates else None,
                               "exit_date": day_text[-1] if len(dates) == required else None},
            "coverage": {**screen["coverage"], "labeled": sum(row["label"]["return"] is not None for row in rows)},
            "rows": rows, "excluded": [{key: row[key] for key in ("instrument", "reason_code", "reason")}
                                        for row in screen["excluded"]],
            "groups": groups, "spread": spread, "hit": spread > 0 if spread is not None else None,
            "rank_ic": ic, "ic_status": ic_status}


def evaluate(snapshot, inputs):
    """Freeze the full rule, then score each historical cutoff using only its visible bars."""
    params = normalize_inputs(snapshot, inputs)
    last_signal = pd.Timestamp(params["as_of"])
    snapshot_cutoff = snapshot.as_of.tz_convert("UTC")
    evaluation_cutoff = min(pd.Timestamp(params["evaluation_as_of"]), snapshot_cutoff)
    try:
        signals = [last_signal - pd.Timedelta(days=params["spacing_days"] * offset)
                   for offset in reversed(range(params["period_count"]))]
        if signals[0].year < 1:
            raise ValueError
    except (ValueError, OverflowError):
        raise ForwardInputError("最早信号日期超出可计算范围，请缩短期数或信号间隔。") from None

    evaluated = defaultdict(lambda: defaultdict(list))
    calendars = defaultdict(set)
    published = []
    selected = set(params["instruments"])
    for row in snapshot.available_observations(evaluation_cutoff):
        if selected and row.instrument not in selected:
            continue
        day = row.timestamp.tz_convert("UTC").date()
        evaluated[row.instrument][day].append(row)
        if row.available_at >= row.timestamp:
            calendars[row.instrument].add(day)
        ready = max(row.timestamp, row.available_at)
        if ready <= last_signal:
            published.append((ready, day, row))
    published.sort(key=lambda item: item[0])
    visible = defaultdict(lambda: defaultdict(list))
    screen_inputs = {key: value for key, value in params.items() if key not in CONTROLS and key != "evaluation_as_of"}
    next_bar = 0
    periods = []
    for signal in signals:
        cutoff = min(signal, snapshot_cutoff)
        out_of_order = set()
        while next_bar < len(published) and published[next_bar][0] <= cutoff:
            _, day, row = published[next_bar]
            bars = visible[row.instrument][day]
            bars.append(row)
            if len(bars) > 1 and bars[-2].timestamp > row.timestamp:
                out_of_order.add((row.instrument, day))
            next_bar += 1
        for symbol, day in out_of_order:
            visible[symbol][day].sort(key=lambda bar: bar.timestamp)
        if len(visible) > MAX_SYMBOLS:
            raise ForwardInputError(f"单期最多验证 {MAX_SYMBOLS} 个标的，请在自选标的中缩小范围。")
        rule = {**screen_inputs, "as_of": signal.isoformat()}
        screen = rank_visible(snapshot.provenance, snapshot.mode, rule, cutoff, visible)
        periods.append(_period(screen, evaluated, calendars, params))
    spreads = [period["spread"] for period in periods if period["spread"] is not None]
    ics = [period["rank_ic"] for period in periods if period["rank_ic"] is not None]
    hits = sum(value > 0 for value in spreads)
    summary = {"period_count": len(periods), "comparable_periods": len(spreads), "hits": hits,
               "hit_rate": hits / len(spreads) if spreads else None,
               "mean_spread": mean(spreads) if spreads else None, "ic_periods": len(ics),
               "mean_rank_ic": mean(ics) if ics else None,
               "ranked_samples": sum(period["coverage"]["eligible"] for period in periods),
               "labeled_samples": sum(period["coverage"]["labeled"] for period in periods)}
    return params, {"method_version": METHOD, "screen_method_version": SCREEN_METHOD, "data_mode": snapshot.mode,
                    "as_of": params["as_of"], "evaluation_as_of": params["evaluation_as_of"],
                    "snapshot_as_of": snapshot_cutoff.isoformat(), "evaluation_cutoff": evaluation_cutoff.isoformat(),
                    "return_basis": "raw_close_to_close", "min_ic_pairs": MIN_IC_PAIRS,
                    "units": {"price_currency": screen["units"]["price_currency"],
                              "adjustment": screen["units"]["adjustment"], "return": "ratio", "spread": "ratio"},
                    "summary": summary, "periods": periods}


def calculate(snapshot, inputs):
    """Reproduce an archived validation using only the frozen data and its inputs."""
    return evaluate(snapshot, inputs)[1]
