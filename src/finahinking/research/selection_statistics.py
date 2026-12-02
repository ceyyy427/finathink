"""Benchmark-relative selection on a frozen family, then verification on untouched later periods."""

import calendar
import math

import numpy as np

from . import return_inference
from .lab_notebook import digest

REPLICATIONS = 1999
SEED = 2000
METHOD = "selection-evidence.v1"


def _month(stamp):
    return 12 * int(stamp[:4]) + int(stamp[5:7]) - 1


def _next_end(stamp):
    y, m0 = divmod(_month(stamp) + 1, 12)
    m = m0 + 1
    return f"{y:04}-{m:02}-{calendar.monthrange(y, m)[1]:02}"


def _training(inputs, rows):
    cutoff = inputs["train_end"]
    monthly = inputs["frequency"] == "monthly"
    clocked = any(row["available_at"] is not None for row in rows)
    runs, excluded, last = [], [], None
    for row in rows:
        stamp = row["available_at"]
        missing = [j for j, val in enumerate(row["values"]) if val is None]
        if clocked and (stamp is None or stamp[:10] > cutoff):
            reason = "undated" if stamp is None else "late"
        elif row["benchmark"] is None or missing:
            reason = "missing"
        else:
            reason = None
        if reason:
            excluded.append({"date": row["date"], "reason": reason, "missing_columns": missing,
                             "benchmark_missing": row["benchmark"] is None})
            last = None
            continue
        if last is None or row["break_before"] or monthly and _month(row["date"]) != _month(last) + 1:
            runs.append([])
        runs[-1].append([v - row["benchmark"] for v in row["values"]])
        last = row["date"]
    expected = _month(cutoff) - _month(rows[0]["date"]) + 1 if monthly else len(rows)
    return [np.asarray(run, dtype=float) for run in runs], excluded, expected, clocked


def _joint_null(runs, means, block):
    """Shared draw indices preserve cross-candidate dependence. Each run retains its length."""
    rng = np.random.Generator(np.random.PCG64(SEED))
    totals = np.zeros((REPLICATIONS, len(means)))
    for run in runs:
        n = len(run)
        centered = run - means
        idx = rng.integers(n, size=REPLICATIONS)
        totals += centered[idx]
        for _ in range(1, n):
            restart = rng.random(REPLICATIONS) < 1 / block
            start = rng.integers(n, size=REPLICATIONS)
            idx = np.where(restart, start, (idx + 1) % n)
            totals += centered[idx]
    return totals / sum(map(len, runs))


def _holm(pvalues):
    order = sorted(range(len(pvalues)), key=pvalues.__getitem__)
    adjusted = [1.] * len(order)
    previous = 0.
    for i, k in enumerate(order):
        previous = min(1., max(previous, (len(order) - i) * pvalues[k]))
        adjusted[k] = previous
    return adjusted


def train(inputs):
    cutoff, names = inputs["train_end"], inputs["candidates"]
    rows = [r for r in inputs["rows"] if r["date"] <= cutoff]
    runs, excluded, expected, clocked = _training(inputs, rows)
    lengths = [len(run) for run in runs]
    n = sum(lengths)
    freeze = digest({"method": METHOD, **inputs, "rows": rows})
    block = max(2, round(n ** (1 / 3)))
    counts = sum(length // block for length in lengths)
    ranking = []
    result = {"freeze_ref": freeze, "cutoff": cutoff, "periods": n, "expected": expected, "submitted": len(rows),
              "coverage": n / expected, "run_lengths": lengths, "excluded": excluded,
              "clock": "available_at_cutoff" if clocked else "retrospective",
              "ranking": ranking, "selected": None, "tied": [], "reality_check_p": None, "detail": "",
              "block": block, "full_blocks": counts, "replications": 0, "seed": SEED}
    if not n:
        result["detail"] = "没有一期能在训练截止前同时比较全部候选与基准。"
        return result
    flat = np.concatenate(runs)
    means = np.array([math.fsum(flat[:, j]) / n for j in range(len(names))])
    # Rounding defines the published tie rule, shared by every platform.
    by_mean = sorted(range(len(names)), key=lambda j: (-round(means[j].item(), 12), names[j]))
    for j in by_mean:
        ranking.append({"name": names[j], "mean_active_pp": round(means[j].item(), 12), "raw_p": None, "holm_p": None})
    if n < 24 or n / expected < .8:
        result["detail"] = "先补齐至少 24 个共同训练期及 80% 覆盖率，再冻结入选方案。"
        return result
    result["selected"] = ranking[0]["name"]
    result["tied"] = [row["name"] for row in ranking if row["mean_active_pp"] == ranking[0]["mean_active_pp"]]
    if counts < 8 or min(lengths) < 2 * block:
        result["detail"] = f"按 {block} 期块长需容纳至少 8 个完整块，每个连续段至少 2 个。"
        return result
    # A constant nonzero spread has no identifiable within-run sampling variance.
    scale = max(1., abs(flat).max().item())
    fixed = np.all([np.ptp(run, axis=0) <= 8 * math.ulp(scale) for run in runs], axis=0)
    if np.all(fixed) or np.any(fixed & np.any(flat != 0, axis=0)):
        result["detail"] = "候选的段内波动不足以估计整组抽样误差。请核对固定收益差或重复基准。"
        return result
    bootstrap = _joint_null(runs, means, block)
    # Include the benchmark (zero) in both maxima for the one-sided positive-part test.
    # An ulp-scale tolerance counts mathematically equal draws as ties.
    tol = 16 * math.ulp(scale)
    def probability(draws, observed):
        exceed = np.count_nonzero(np.maximum(0., draws) >= max(0., observed) - tol)
        return (1 + int(exceed)) / (REPLICATIONS + 1)

    result["reality_check_p"] = probability(bootstrap.max(axis=1), means.max())
    raw = [probability(bootstrap[:, j], means[j]) for j in range(len(names))]
    adjusted = _holm(raw)
    for row, j in zip(ranking, by_mean, strict=True):
        row.update(raw_p=raw[j], holm_p=adjusted[j])
    result.update(replications=REPLICATIONS, detail="已按整组候选共同重抽训练期，并逐项校正多重比较。")
    return result


def selected_rows(inputs, selected, *, include_boundary=False):
    if selected is None:
        return []
    k = inputs["candidates"].index(selected)
    later = [{"date": row["date"], "portfolio": row["values"][k], "benchmark": row["benchmark"],
             "available_at": row["available_at"], "break_before": row["break_before"]}
            for row in inputs["rows"] if row["date"] > inputs["train_end"]]
    if later and include_boundary and inputs["frequency"] == "monthly":
        boundary = _next_end(inputs["train_end"])
        if boundary != later[0]["date"]:
            later.insert(0, {"date": boundary, "benchmark": None, "portfolio": None, "break_before": False, "available_at": None})
    return later


def evaluate(inputs):
    training = train(inputs)
    winner = training["selected"]
    later = selected_rows(inputs, winner)
    if not winner or not later:
        dates = [row["date"] for row in inputs["rows"] if row["date"] > inputs["train_end"]]
        expected = (_month(dates[-1]) - _month(inputs["train_end"]) if dates and inputs["frequency"] == "monthly" else len(dates))
        return {"training": training, "holdout": {"status": "pending" if winner else "unselected",
                "submitted": len(dates), "first": dates[0] if dates else None, "last": dates[-1] if dates else None,
                "periods": 0, "expected": expected, "mean_active_pp": None, "hac_ci_pp": None, "bootstrap_ci_pp": None,
                "summary": "等待冻结候选的后续收益。" if winner else f"已提交 {len(dates)} 个后续观测。先补齐训练资料并冻结候选，才能评估留出表现。"}}
    observed = len(later)
    first, last = later[0]["date"], later[-1]["date"]
    # A leading empty month keeps coverage from silently starting with the first successful return.
    if inputs["frequency"] == "monthly" and _next_end(inputs["train_end"]) != first:
        later = selected_rows(inputs, winner, include_boundary=True)
    segment = 0
    for row in later:
        segment += int(row["break_before"])
        row["segment"] = segment
    answer = return_inference.analyze(later, frequency=inputs["frequency"])
    metrics = answer["metrics"]
    def interval(method):
        low, high = metrics[method + "_ci_low_pp"], metrics[method + "_ci_high_pp"]
        return [low, high] if low is not None else None

    holdout = {"status": answer["status"], "submitted": observed, "first": first, "last": last,
               "periods": metrics["paired_observations"], "expected": metrics["coverage_periods"],
               "mean_active_pp": metrics["mean_active_pp"], "hac_ci_pp": interval("hac"),
               "bootstrap_ci_pp": interval("bootstrap"), "summary": answer["summary"]}
    return {"training": training, "holdout": holdout}
