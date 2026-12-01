"""One-period historical VaR/ES forecasts and out-of-sample breach diagnostics."""

import math
from bisect import bisect_left, insort
from calendar import monthrange
from collections import deque
from collections.abc import Mapping, Sequence
from datetime import date
from fractions import Fraction
from numbers import Integral, Real

from .practice_inputs import PracticeInputError, instant

_DEFAULT_WINDOW = {"monthly": 60, "observation": 250}
_MAX_ROWS = 2000
_MAX_WINDOW = 1000
_MAX_RETURN_PCT = 1_000_000
_MIN_CELL = 5
_SOURCES = (
    ("Kupiec (1995), Techniques for Verifying the Accuracy of Risk Measurement Models, eq. 6",
     "https://fraser.stlouisfed.org/files/docs/publications/bog_feds/feds_1995-024.pdf"),
    ("Christoffersen (1998), Evaluating Interval Forecasts, §§3.2–3.3",
     "https://doi.org/10.2307/2527341"),
    ("Acerbi & Tasche (2002), On the Coherence of Expected Shortfall, eq. 3.3",
     "https://arxiv.org/abs/cond-mat/0104295"),
)


def _unavailable(reason):
    return {"status": "unavailable", "summary": reason, "metrics": {}, "rows": [],
            "details": {"reason": reason}}


def _period_end(key, monthly):
    if not isinstance(key, str) or len(key) not in ((7, 10) if monthly else (10,)):
        return None
    day = key + "-01" if len(key) == 7 else key
    try:
        parsed = date.fromisoformat(day)
    except ValueError:
        return None
    if parsed.isoformat() != day:
        return None
    return parsed.replace(day=monthrange(parsed.year, parsed.month)[1]) if monthly else parsed


def _portfolio_return(value):
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    if not -100 <= value <= _MAX_RETURN_PCT:
        return None
    return float(value)


def _fitted_log_likelihood(nonbreaches, breaches):
    total = nonbreaches + breaches
    return math.fsum(n * math.log(n / total) for n in (nonbreaches, breaches) if n)


def _exact_binomial_p(total, breaches, log_confidence, log_tail):
    """Two-sided iid binomial test ordered by outcome probability (including ties)."""
    def log_pmf(k):
        return (math.lgamma(total + 1) - math.lgamma(k + 1) - math.lgamma(total - k + 1)
                + k * log_tail + (total - k) * log_confidence)

    # At equal probability the lgamma subtractions can differ by a few ulps.
    cutoff = log_pmf(breaches) + 1e-10
    log_probabilities = (log_pmf(k) for k in range(total + 1))
    return min(1.0, math.fsum(math.exp(p) for p in log_probabilities if p <= cutoff))


def _test_state(total, estimable, smallest_cell):
    if not total:
        return {"status": "unavailable", "reason": "没有可计入该检验的观察。"}
    if not estimable:
        return {"status": "unavailable", "reason": "至少一种前期或后期状态缺失，无法比较两行转移概率。"}
    if smallest_cell < _MIN_CELL:
        return {"status": "descriptive", "reason": "至少一项实际或原假设期望计数小于 5，保留似然比，渐近 p 值留空。"}
    return {"status": "available", "reason": "列出渐近卡方 p 值。"}


def _coverage_tests(total, breaches, counts, confidence, tail):
    nonbreaches = total - breaches
    log_confidence = math.log(confidence)
    log_tail = math.log(tail)
    kupiec = _test_state(total, True, min(nonbreaches, breaches, total * confidence, total * tail))
    uc_lr = None
    exact_p = None
    if total:
        null_log_likelihood = nonbreaches * log_confidence + breaches * log_tail
        uc_lr = max(0.0, 2 * (_fitted_log_likelihood(nonbreaches, breaches) - null_log_likelihood))
        exact_p = _exact_binomial_p(total, breaches, log_confidence, log_tail)

    n00, n01, n10, n11 = counts
    transitions = sum(counts)
    from_zero, from_one = n00 + n01, n10 + n11
    to_zero, to_one = n00 + n10, n01 + n11
    estimable = min(from_zero, from_one, to_zero, to_one) > 0
    min_independent_cell = min(from_zero, from_one) * min(to_zero, to_one) / max(1, transitions)
    min_conditional_cell = min(from_zero, from_one) * min(confidence, tail)
    independent = _test_state(transitions, estimable, min(*counts, min_independent_cell))
    conditional = _test_state(transitions, estimable, min(*counts, min_conditional_cell))
    ind_lr = cc_lr = transition_uc_lr = None
    if transitions:
        pooled = _fitted_log_likelihood(to_zero, to_one)
        null = to_zero * log_confidence + to_one * log_tail
        transition_uc_lr = max(0.0, 2 * (pooled - null))
        if estimable:
            markov = _fitted_log_likelihood(n00, n01) + _fitted_log_likelihood(n10, n11)
            ind_lr = max(0.0, 2 * (markov - pooled))
            cc_lr = max(0.0, 2 * (markov - null))

    metrics = {
        "kupiec_lr": uc_lr,
        "kupiec_p_value": math.erfc(math.sqrt(uc_lr / 2)) if kupiec["status"] == "available" else None,
        "coverage_exact_p_value": exact_p,
        "independence_lr": ind_lr,
        "independence_p_value": math.erfc(math.sqrt(ind_lr / 2)) if independent["status"] == "available" else None,
        "conditional_coverage_lr": cc_lr,
        "conditional_coverage_p_value": math.exp(-cc_lr / 2) if conditional["status"] == "available" else None,
    }
    details = {
        "kupiec": {**kupiec, "observations": total, "degrees_of_freedom": 1},
        "independence": {**independent, "observations": transitions, "degrees_of_freedom": 1},
        "conditional_coverage": {**conditional, "observations": transitions, "degrees_of_freedom": 2,
                                 "transition_kupiec_lr": transition_uc_lr},
    }
    return metrics, details


def analyze(rows, *, frequency, window=None, confidence=0.95):
    """Forecast from each previous complete window, then score its next observed return.

    Monthly dates accept YYYY-MM or YYYY-MM-DD. Observation dates use YYYY-MM-DD.
    The portfolio return is in percentage points, and loss is its signed negative.
    """
    if not isinstance(frequency, str) or frequency not in _DEFAULT_WINDOW:
        return _unavailable("频率须为 monthly 或 observation。")
    if window is None:
        window = _DEFAULT_WINDOW[frequency]
    if isinstance(window, bool) or not isinstance(window, Integral) or not 2 <= window <= _MAX_WINDOW:
        return _unavailable(f"历史窗口须为 2 至 {_MAX_WINDOW} 之间的整数。")
    if isinstance(confidence, bool) or not isinstance(confidence, Real) or not 0 < confidence < 1:
        return _unavailable("置信水平须为 0 与 1 之间的有限数值。")
    if (not isinstance(rows, Sequence) or isinstance(rows, (str, bytes))
            or len(rows) > _MAX_ROWS):
        return _unavailable(f"收益资料须为最多 {_MAX_ROWS} 期的有序记录。")

    window, confidence = int(window), float(confidence)
    if not 0 < confidence < 1:
        return _unavailable("置信水平无法表示为 0 与 1 之间的有限浮点数。")
    # The decimal confidence supplied by the caller decides exact order-statistic boundaries.
    probability = Fraction(str(confidence))
    tail_probability = 1 - probability
    tail = float(tail_probability)
    mass = tail_probability * window
    whole = int(mass)
    fraction = float(mass - whole)
    rank = math.ceil(probability * window)
    history = deque()
    sorted_losses = []
    scores = []
    counts = [0, 0, 0, 0]  # offsets 2 * previous_breach + current_breach
    previous_breach = previous_end = previous_segment = None
    clock_seen = False
    verified_timing = withheld_unknown = withheld_late = 0
    valid = missing = breaches = ties = 0
    monthly = frequency == "monthly"

    for index, row in enumerate(rows, 1):
        if not isinstance(row, Mapping):
            return _unavailable(f"第 {index} 行缺少日期和分段信息。")
        key, segment = row.get("date"), row.get("segment")
        end = _period_end(key, monthly)
        if end is None or (previous_end is not None and end <= previous_end):
            return _unavailable(f"第 {index} 行日期无效、重复或未按时间递增。")
        if (isinstance(segment, bool) or not isinstance(segment, Integral)
                or not 0 <= int(segment) <= 2**53 - 1):
            return _unavailable(f"第 {index} 行分段编号须为安全范围内的非负整数。")
        segment = int(segment)
        value = _portfolio_return(row.get("portfolio"))
        stamp = row.get("available_at")
        released = None
        if stamp is not None and stamp != "":
            try:
                released = instant(stamp, "收益可用时间").date()
            except PracticeInputError:
                return _unavailable(f"第 {index} 行收益可用时间须为含时区的时间戳。")
            if released < end:
                return _unavailable(f"第 {index} 行收益可用日期早于该期结束。")
        origin = previous_end
        gap = (monthly and origin is not None
               and (end.year - origin.year) * 12 + end.month - origin.month != 1)
        if value is None or segment != previous_segment or gap:
            history.clear()
            sorted_losses.clear()
            previous_breach = None
        previous_segment, previous_end = segment, end
        if value is None:
            missing += 1
            continue
        valid += 1
        loss = -value
        if len(history) == window:
            # A disclosure clock applies from the first dated return in the observed prefix.
            # Check the entire window at this origin: a late release may become usable later.
            dates = [item[2] for item in history] if clock_seen else []
            if clock_seen and None in dates:
                withheld_unknown += 1
                previous_breach = None
            elif clock_seen and max(dates) > origin:
                withheld_late += 1
                previous_breach = None
            else:
                verified_timing += clock_seen
                var = sorted_losses[rank - 1]
                # Integrate exactly the worst tail mass, including any fractional atom at VaR.
                es = var
                if whole:
                    average = math.fsum([*sorted_losses[window - whole:], fraction * var]) / float(mass)
                    # An empirical tail mean lies in its support, including an all-tied tail.
                    es = min(sorted_losses[-1], max(var, average))
                breach = loss > var
                breaches += breach
                ties += loss == var
                if previous_breach is not None:
                    counts[2 * previous_breach + breach] += 1
                previous_breach = breach
                scores.append({
                    "date": key, "segment": segment, "training_start": history[0][0],
                    "training_end": history[-1][0], "forecast_origin_date_utc": origin.isoformat(),
                    "timing_basis": "release_timestamps" if clock_seen else "date_order_only",
                    "realized_return_pct": value, "realized_loss_pct": loss,
                    "var_loss_pct": var, "es_loss_pct": es, "breach": breach,
                })
            _, outgoing_loss, _ = history.popleft()
            sorted_losses.pop(bisect_left(sorted_losses, outgoing_loss))
        insort(sorted_losses, loss)
        history.append((key, loss, released))
        clock_seen |= released is not None

    total = len(scores)
    test_metrics, tests = _coverage_tests(total, breaches, counts, confidence, tail)
    metrics = {
        "window": window, "confidence": confidence, "valid_observations": valid,
        "missing_observations": missing, "warmup_observations": valid - total - withheld_unknown - withheld_late,
        "withheld_late": withheld_late, "withheld_unknown": withheld_unknown,
        "timestamp_checked_forecasts": verified_timing, "date_order_only_forecasts": total - verified_timing,
        "forecast_count": total, "breach_count": breaches, "tie_count": ties,
        "breach_rate": breaches / total if total else None,
        "expected_breach_rate": tail, "expected_breach_count": total * tail,
        "transition_count": sum(counts), "latest_var_loss_pct": scores[-1]["var_loss_pct"] if total else None,
        "latest_es_loss_pct": scores[-1]["es_loss_pct"] if total else None, **test_metrics,
    }
    details = {
        "frequency": frequency, "loss_unit": "损失为收益的相反数，单位为百分点。全为盈利时 VaR 和 ES 可以为负。",
        "availability_rule": "预测起点为前一期末 UTC 自然日结束。此前已出现披露时间时，窗口内须各期都有时间且均已披露。缺少时点优先计入时点不明，未发布计入延迟。全无披露时点的窗口按日期回顾，逐行标明依据。",
        "forecast_horizon": "每次仅取同一连续区段内此前完整窗口的收益，预测并核对紧接的一期。",
        "var_method": "历史损失升序排列，取首个使经验累计概率达到置信水平的损失。",
        "var_rank_ascending": rank, "es_tail_observations": float(mass),
        "es_method": "对最坏的尾部概率质量求平均，边界观测按占比计权，相同损失共用同一边界值。",
        "breach_rule": "实际损失严格大于预测 VaR 计一次超限，等于阈值单独计数。",
        "continuous_iid_rank_breach_rate": (window + 1 - rank) / (window + 1),
        "coverage_basis": "名义超限率等于 1 减置信水平。有限窗口的顺序统计量在连续独立同分布下有自己的超限率，相同损失也会影响频率。",
        "transition_counts": dict(zip(("n00", "n01", "n10", "n11"), counts, strict=True)),
        "transition_basis": "0 表示界内，1 表示超限。每个连续区段的首次预测仅计入总体覆盖，条件覆盖与独立性共用其后的相邻转移。",
        "tests": tests,
        "inference_basis": "此处仅在各实际及原假设期望计数至少为 5 时展示渐近卡方 p 值。二项精确双侧 p 值按结果概率排序，假设各期独立且超限概率等于名义值。",
        "scope": "覆盖检验评价 VaR 超限，ES 是同一窗口的事前尾部均值预测。",
        "sources": [{"title": title, "url": url} for title, url in _SOURCES],
    }
    if total:
        summary = (f"{total} 次样本外预测中有 {breaches} 次 VaR 超限（{breaches / total:.1%}），"
                   f"名义超限率为 {tail:.1%}。")
        if mass < 1:
            summary += "窗口尾部不足一个观测的质量，VaR 与 ES 都取历史最大损失。"
        if ties:
            summary += f"另有 {ties} 次恰好等于阈值。"
        if tests["independence"]["status"] != "available":
            summary += "相邻转移样本稀疏，独立性推断受限。"
        else:
            summary += f"一阶独立性检验 p 值为 {metrics['independence_p_value']:.3g}。"
        if verified_timing < total:
            summary += f"其中 {total - verified_timing} 期按收益日期回顾，缺少逐期披露凭据。"
        if withheld_late or withheld_unknown:
            summary += f"另有 {withheld_late + withheld_unknown} 期因披露延迟或时点不明而缺少预测。"
        status = "ok"
    elif withheld_late or withheld_unknown:
        summary = f"{withheld_late + withheld_unknown} 个完整历史窗口在预测起点存在披露延迟或时点不明，缺少可核对的预测。"
        status = "unavailable"
    elif missing and not valid:
        summary, status = "没有可用的有限组合收益。", "unavailable"
    else:
        summary, status = f"至少需要同一区段连续 {window + 1} 期有效收益，才能核对一次样本外预测。", "insufficient"
    return {"status": status, "summary": summary, "metrics": metrics, "rows": scores, "details": details}
