"""Peak, trough and recovery on contiguous sequences of simple percentage returns."""

from decimal import Context, Decimal, localcontext

from .practice_inputs import PracticeInputError
from .return_panel import FREQUENCIES, MAX_ROWS, period, return_value

ONE = Decimal(1)
HUNDRED = Decimal(100)
# Retain even subnormal binary64 input percentages. Guard the last 20 digits
# against rounding from multiplying up to 2,000 gross factors in different orders.
_PRECISION = 400
_ROUNDOFF = Decimal("1e-380")
_PAR = (ONE, ONE)


def _compare(left, right):
    """Compare two wealth ratios without rounding either one to a displayed depth."""
    x, y = left[0] * right[1], right[0] * left[1]
    if abs(x - y) <= max(x, y) * _ROUNDOFF:
        return 0
    return 1 if x > y else -1


def _gross(row, key):
    value = return_value(key, row.get(key))
    return None if value is None else ONE + Decimal(str(value)) / HUNDRED


def _observations(rows, frequency):
    previous_date = previous_month = previous_segment = None
    portfolio_zero = benchmark_zero = False
    observations = []
    for row in rows:
        day = period(row["date"], frequency)
        if previous_date is not None and day <= previous_date:
            raise PracticeInputError("冻结的收益日期须严格递增。")
        month = day.year * 12 + day.month
        boundary = (row.get("break_before", False) or previous_segment != row.get("segment")
                    or frequency == "monthly" and previous_month is not None and month != previous_month + 1)
        portfolio, benchmark = _gross(row, "portfolio"), _gross(row, "benchmark")
        if boundary or portfolio is None:
            portfolio_zero = False
        if boundary or benchmark is None:
            benchmark_zero = False
        if benchmark == 0:
            benchmark_zero = True
        observations.append((day.isoformat(), boundary, portfolio, benchmark, portfolio_zero, benchmark_zero))
        if portfolio == 0:
            portfolio_zero = True
        previous_date, previous_month, previous_segment = day, month, row.get("segment")
    return observations


def _factor(track, portfolio, benchmark, benchmark_zero):
    if track == "relative":
        if benchmark_zero:
            return None, "zero_benchmark"
        if portfolio is None or benchmark is None:
            return None, "missing"
        return (portfolio, benchmark), "observed"
    gross = portfolio if track == "portfolio" else benchmark
    return ((gross, ONE), "observed") if gross is not None else (None, "missing")


def _scan_segment(segment, observations, ending, points, episodes):
    """Within one segment, numerator/denominator track wealth since its latest peak."""
    numerator, denominator = _PAR
    trough_ratio = worst_ratio = _PAR
    worst = episode = peak_date = None
    peak_step = 0
    for step, (day, factor) in enumerate(observations, start=1):
        numerator *= factor[0]
        denominator *= factor[1]
        ratio = (numerator, denominator)
        if _compare(ratio, _PAR) >= 0:
            depth = 0.0
            if episode is not None:
                episode.update(end=day, recovered=day, status="recovered", periods=step - peak_step,
                               from_trough=step - peak_step - episode["to_trough"])
                episode = None
            numerator, denominator = _PAR
            peak_step, peak_date = step, day
        else:
            depth = float((denominator - numerator) * HUNDRED / denominator)
            if episode is None:
                episode = {"segment": segment, "peak": peak_date, "start": day, "trough": day,
                           "to_trough": step - peak_step, "depth_pct": depth, "status": ending,
                           "recovered": None, "from_trough": None}
                episodes.append(episode)
                trough_ratio = ratio
            elif _compare(ratio, trough_ratio) < 0:
                episode.update(trough=day, to_trough=step - peak_step, depth_pct=depth)
                trough_ratio = ratio
            episode.update(end=day, periods=step - peak_step, underwater_periods=step - peak_step)
            if _compare(trough_ratio, worst_ratio) < 0:
                worst, worst_ratio = episode, trough_ratio
        points.append({"date": day, "segment": segment, "depth_pct": depth, "status": "observed"})
    return worst, worst_ratio


def _track(observations, name):
    points, episodes, segment_rows = [], [], []
    valid = segments = 0
    worst, worst_ratio = None, _PAR

    def finish(status):
        nonlocal worst, worst_ratio, segments
        if segment_rows:
            segments += 1
            candidate, ratio = _scan_segment(segments, segment_rows, status, points, episodes)
            if _compare(ratio, worst_ratio) < 0:
                worst, worst_ratio = candidate, ratio
            segment_rows.clear()

    for day, boundary, portfolio, benchmark, portfolio_zero_before, benchmark_zero in observations:
        factor, status = _factor(name, portfolio, benchmark, benchmark_zero)
        if boundary or factor is None:
            finish("interrupted")
        if name == "relative" and factor is not None and not segment_rows and portfolio_zero_before:
            # The old zero numerator survived a benchmark gap. A new paired stretch has
            # no positive initial relative wealth against which to measure a drawdown.
            factor, status = None, "zero_portfolio_base"
        if factor is None:
            points.append({"date": day, "segment": None, "depth_pct": None, "status": status})
        else:
            valid += 1
            segment_rows.append((day, factor))
    finish("open")
    summary = {"observations": len(points), "valid": valid, "segments": segments, "episode_count": len(episodes),
               "underwater_periods": sum(e["underwater_periods"] for e in episodes),
               "max_depth_pct": worst["depth_pct"] if worst is not None else (0.0 if valid else None),
               "longest_periods": max((e["periods"] for e in episodes), default=0 if valid else None)}
    for status in ("recovered", "open", "interrupted"):
        summary[status + "_count"] = sum(e["status"] == status for e in episodes)
    return {"points": points, "episodes": episodes, "worst": worst, "summary": summary}


def evaluate(rows, frequency):
    """Measure each path on its available returns. All durations count observed periods."""
    if frequency not in FREQUENCIES or not isinstance(rows, list) or len(rows) > MAX_ROWS:
        raise PracticeInputError("请使用不超过 2,000 期的冻结月度或逐期收益。")
    with localcontext(Context(prec=_PRECISION)):
        observations = _observations(rows, frequency)
        return {"tracks": {key: _track(observations, key) for key in ("portfolio", "benchmark", "relative")}}
