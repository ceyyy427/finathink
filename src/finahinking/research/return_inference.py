"""Per-period inference for the arithmetic mean of paired simple return differences.

Newey and West (1987), doi:10.2307/1913610, eq. (5), with an intercept only.
Politis and Romano (1994), doi:10.1080/01621459.1994.10476870, sec. 2.
Each contiguous run is resampled at its original length. The minimum coverage
rules below are Finathink display safeguards, not coverage guarantees of either paper.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from datetime import date
from numbers import Integral, Real
from statistics import NormalDist
from typing import Any

import numpy as np

_CONFIDENCE = 0.95
_Z = NormalDist().inv_cdf((1 + _CONFIDENCE) / 2)
_MIN_PAIRED = 24
_MIN_COVERAGE = 0.80
_MIN_LAG_PAIR_FRACTION = 0.50
_MIN_FULL_BLOCKS = 8
_MIN_BLOCKS_PER_RUN = 2
_BOOTSTRAP_REPLICATIONS = 2000
_BOOTSTRAP_SEED = 1994


def _paired_runs(rows: Iterable[Mapping], frequency: str):
    """Validate the time axis and split at every missing pair or declared break."""
    runs: list[list[float]] = []
    run: list[float] | None = None
    first_period = previous_period = previous_segment = None
    reported = 0
    largest_leg = 0.0
    for row in rows:
        if not isinstance(row, Mapping):
            raise TypeError("每条记录须包含日期、连续段、组合收益和基准收益。")
        raw_date = row.get("date")
        try:
            day = date.fromisoformat(raw_date)
        except (TypeError, ValueError):
            raise ValueError("记录日期须为 YYYY-MM-DD。") from None
        if day.isoformat() != raw_date:
            raise ValueError("记录日期须为 YYYY-MM-DD。")
        monthly = frequency == "monthly"
        period = 12 * day.year + day.month if monthly else day.toordinal()
        if previous_period is not None and period <= previous_period:
            raise ValueError("每个观测期只可有一条记录，日期须严格递增。")
        segment = row.get("segment")
        if isinstance(segment, bool) or not isinstance(segment, Integral) or segment < 0:
            raise ValueError("每条记录须有非负整数连续段编号。")
        legs = (row.get("portfolio"), row.get("benchmark"))
        for value in legs:
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, Real) or not math.isfinite(value)
            ):
                raise ValueError("收益须为有限数值，缺失收益须留空。")
        if None in legs:
            run = None
        else:
            portfolio, benchmark = map(float, legs)
            active = portfolio - benchmark
            if not math.isfinite(active):
                raise ValueError("组合与基准的收益差超出数值范围。")
            if run is None or segment != previous_segment or (monthly and period != previous_period + 1):
                run = []
                runs.append(run)
            run.append(active)
            largest_leg = max(largest_leg, abs(portfolio), abs(benchmark))
        if first_period is None:
            first_period = period
        previous_period, previous_segment = period, segment
        reported += 1

    expected = reported
    if frequency == "monthly" and reported:
        expected = previous_period - first_period + 1
    return [np.array(run, dtype=float) for run in runs], reported, expected, 8 * math.ulp(largest_leg)


def _hac_se(runs, mean, lags, count):
    # Intercept sandwich: the uncorrected meat is divided by n squared.
    residuals = [run - mean for run in runs]
    meat = sum(float(run @ run) for run in residuals)
    for lag in range(1, lags + 1):
        weight = 1 - lag / (lags + 1)
        products = sum(float(run[lag:] @ run[:-lag]) for run in residuals if len(run) > lag)
        meat += 2 * weight * products
    return math.sqrt(max(0.0, meat)) / count


def _stationary_bootstrap(runs, count, block_length):
    """Politis–Romano transitions on paired differences, circular only inside one run."""
    rng = np.random.Generator(np.random.PCG64(_BOOTSTRAP_SEED))
    size = _BOOTSTRAP_REPLICATIONS
    totals = np.zeros(size)
    restart_probability = 1 / block_length
    for run in runs:
        length = len(run)
        index = rng.integers(length, size=size)
        totals += run[index]
        for _ in range(1, length):
            restart = rng.random(size) < restart_probability
            new_start = rng.integers(length, size=size)
            index = np.where(restart, new_start, (index + 1) % length)
            totals += run[index]
    means = totals / count
    low, high = np.quantile(means, [0.025, 0.975], method="linear")
    return float(means.std(ddof=1)), float(low), float(high)


def _method(method, label, source_url):
    return {
        "method": method, "label": label, "source_url": source_url, "status": "insufficient",
        "detail": "", "se_pp": None, "ci_low_pp": None, "ci_high_pp": None,
    }


def _store_interval(row, se, low, high, scale, detail):
    se, low, high = se * scale, low * scale, high * scale
    if not all(math.isfinite(value) for value in (se, low, high)) or se <= 0 or low >= high:
        row["detail"] = "样本或数值精度不足以区分区间端点。"
        return
    row.update(status="ok", se_pp=se, ci_low_pp=low, ci_high_pp=high, detail=detail)


def analyze(
    rows: Iterable[Mapping[str, Any]], *, frequency: str, lags: int | None = None,
    block_length: int | None = None,
) -> dict[str, Any]:
    """Estimate mean portfolio minus benchmark in percentage points per submitted unit."""
    hac = _method("newey_west", "Newey–West 均值区间", "https://doi.org/10.2307/1913610")
    bootstrap = _method(
        "stationary_bootstrap", "配对平稳区块自举", "https://doi.org/10.1080/01621459.1994.10476870",
    )
    try:
        if frequency not in ("monthly", "observation"):
            raise ValueError("频率须为 monthly 或 observation。")
        for value, minimum, message in (
            (lags, 0, "HAC 最大滞后须为非负整数。"),
            (block_length, 1, "平均区块长度须为正整数。"),
        ):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, Integral) or value < minimum
            ):
                raise ValueError(message)
        runs, reported, expected, precision = _paired_runs(rows, frequency)
    except (ValueError, TypeError, OverflowError) as error:
        for method in (hac, bootstrap):
            method.update(status="unavailable", detail=str(error))
        return {"status": "unavailable", "summary": str(error), "metrics": {}, "rows": [hac, bootstrap]}

    lengths = [len(run) for run in runs]
    count = sum(lengths)
    coverage = count / expected if expected else 0.0
    max_lag = int(lags) if lags is not None else math.floor(4 * (count / 100) ** (2 / 9))
    block = int(block_length) if block_length is not None else max(2, round(count ** (1 / 3)))
    lag_pairs = sum(max(0, length - max_lag) for length in lengths)
    full_blocks = sum(length // block for length in lengths)
    scale = max((float(np.abs(run).max()) for run in runs), default=0.0) or 1.0
    scaled = [run / scale for run in runs]
    mean = math.fsum(float(value) for run in scaled for value in run) / count if count else None
    mean_pp = mean * scale if count else None
    metrics = {
        "reported_observations": reported, "coverage_periods": expected,
        "paired_observations": count, "coverage_pct": 100 * coverage, "segments": len(runs),
        "mean_active_pp": mean_pp, "hac_lags": max_lag, "hac_pairs_at_max_lag": lag_pairs,
        "block_length": block, "nonoverlap_blocks": full_blocks, "bootstrap_replications": 0,
        "hac_se_pp": None, "hac_ci_low_pp": None, "hac_ci_high_pp": None,
        "bootstrap_se_pp": None, "bootstrap_ci_low_pp": None, "bootstrap_ci_high_pp": None,
    }
    settings = {
        "frequency": frequency, "confidence_level": _CONFIDENCE, "unit": "percentage_points",
        "hac_lag_rule": "specified" if lags is not None else "floor(4 * (n / 100) ** (2 / 9))",
        "hac_small_sample_correction": False, "minimum_paired_observations": _MIN_PAIRED,
        "minimum_coverage": _MIN_COVERAGE, "minimum_hac_lag_pair_fraction": _MIN_LAG_PAIR_FRACTION,
        "bootstrap_method": "paired-stationary-percentile.v1", "bootstrap_rng": "PCG64",
        "bootstrap_seed": _BOOTSTRAP_SEED, "bootstrap_replications": _BOOTSTRAP_REPLICATIONS,
        "block_length_rule": "specified" if block_length is not None else "max(2, round(n ** (1 / 3)))",
        "minimum_full_blocks": _MIN_FULL_BLOCKS, "minimum_blocks_per_segment": _MIN_BLOCKS_PER_RUN,
    }
    if not count:
        reason = "没有同一期有效的组合与基准收益。"
    elif count < _MIN_PAIRED:
        reason = f"仅有 {count} 个配对观测期，展示区间至少需要 {_MIN_PAIRED} 期。"
    elif coverage < _MIN_COVERAGE:
        reason = f"配对覆盖率为 {coverage:.1%}，展示区间至少需要 {_MIN_COVERAGE:.0%}。"
    elif all(math.isclose(float(run.min()), float(run.max()), rel_tol=0, abs_tol=precision) for run in runs):
        reason = "各连续段内的收益差恒定或变化小于输入精度，无法估计抽样波动。"
    else:
        reason = ""

    if reason:
        for method in (hac, bootstrap):
            method.update(status="insufficient" if count else "unavailable", detail=reason)
    else:
        if lag_pairs < _MIN_LAG_PAIR_FRACTION * count:
            hac["detail"] = f"第 {max_lag} 阶只有 {lag_pairs} 对段内观测，少于配对期数的一半。"
        else:
            se = _hac_se(scaled, mean, max_lag, count)
            _store_interval(
                hac, se, mean - _Z * se, mean + _Z * se, scale,
                f"Bartlett 权重，滞后 {max_lag} 期，最高阶有 {lag_pairs} 对段内观测。区间采用正态近似。",
            )
        if full_blocks < _MIN_FULL_BLOCKS or min(lengths) < _MIN_BLOCKS_PER_RUN * block:
            bootstrap["detail"] = (
                f"按平均块长 {block} 期共容纳 {full_blocks} 个完整无重叠块。"
                f"展示区间至少需 {_MIN_FULL_BLOCKS} 个，且每段至少 {_MIN_BLOCKS_PER_RUN} 个。"
            )
        else:
            se, low, high = _stationary_bootstrap(scaled, count, block)
            metrics["bootstrap_replications"] = _BOOTSTRAP_REPLICATIONS
            _store_interval(
                bootstrap, se, low, high, scale,
                f"各段各自循环抽取配对观测并保留原长度，平均块长 {block} 期。"
                f"{_BOOTSTRAP_REPLICATIONS} 个样本均值的第 2.5 和 97.5 百分位给出区间。",
            )
    for prefix, method in (("hac", hac), ("bootstrap", bootstrap)):
        for key in ("se_pp", "ci_low_pp", "ci_high_pp"):
            metrics[f"{prefix}_{key}"] = method[key]

    period_label = "月份" if frequency == "monthly" else "观测期"
    observed = f"在 {count} 个配对{period_label}中，组合相对基准的平均收益差为 {mean_pp:+.4g} 个百分点。" if count else ""
    if reason:
        summary = observed + reason
        status = "insufficient" if count else "unavailable"
    elif hac["status"] == bootstrap["status"] == "ok":
        if min(hac["ci_low_pp"], bootstrap["ci_low_pp"]) > 0:
            comparison = "两种 95% 区间均高于零。"
        elif max(hac["ci_high_pp"], bootstrap["ci_high_pp"]) < 0:
            comparison = "两种 95% 区间均低于零。"
        elif all(row["ci_low_pp"] <= 0 <= row["ci_high_pp"] for row in (hac, bootstrap)):
            comparison = "两种 95% 区间均含零。"
        else:
            comparison = "两种 95% 区间对零的位置判断不同。"
        summary, status = observed + comparison, "ok"
    else:
        missing = "、".join(row["label"] for row in (hac, bootstrap) if row["status"] != "ok")
        summary, status = observed + f"{missing}的样本支持不足。", "insufficient"
    return {
        "status": status, "summary": summary, "metrics": metrics, "rows": [hac, bootstrap],
        "settings": settings,
        "limitations": [
            "区间估计观察频率下的平均收益差，依赖段内近似平稳及弱依赖假设。",
            "段间协方差无法从缺失记录识别。滞后乘积限于段内，自举固定各段的样本权重。",
            "区块长度、滞后和展示门槛属于研究设置。调参、策略筛选与未来市场变化会影响解释。",
        ],
    }
