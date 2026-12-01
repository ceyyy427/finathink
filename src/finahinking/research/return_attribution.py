"""Time-series attribution of simple portfolio returns to observed factor returns."""

from calendar import monthrange
from collections.abc import Mapping, Sequence
from datetime import date
from itertools import pairwise
from math import isfinite

import numpy as np

from .practice_inputs import instant

# Auto selection uses factor availability in the training window, before seeing
# the holdout. The order is fixed and does not depend on fit or performance.
MODELS = {
    "ff5": ("mkt_rf", "smb", "hml", "rmw", "cma"),
    "carhart4": ("mkt_rf", "smb", "hml", "mom"),
    "ff3": ("mkt_rf", "smb", "hml"),
    "capm": ("mkt_rf",),
}
_FIELDS = ("portfolio", "rf", "mkt_rf", "smb", "hml", "rmw", "cma", "mom")
_LABELS = {
    "alpha": "截距 α",
    "mkt_rf": "市场超额收益",
    "smb": "规模",
    "hml": "价值",
    "rmw": "盈利能力",
    "cma": "投资",
    "mom": "动量",
}
_MODEL_LABELS = {
    "ff5": "Fama–French 五因子",
    "carhart4": "Carhart 四因子",
    "ff3": "Fama–French 三因子",
    "capm": "CAPM",
}
_REASONS = {
    "too_few": "完整观测数不足以估计全部系数并保留残差自由度",
    "rank_deficient": "因子含常数列或线性相关，无法分别识别敞口",
    "ill_conditioned": "因子近似共线，敞口估计对微小扰动过于敏感",
    "numeric_range": "数值超出可稳定计算的范围",
    "no_holdout": "留出期没有因子和组合均完整的观测",
    "no_training_model": "截止训练期末，可用资料尚不能确定因子模型",
}
_CONDITION_LIMIT = 1e8


def _numeric(value):
    if value is None or isinstance(value, (bool, np.bool_)):
        return np.nan
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return np.nan
    return number if isfinite(number) else np.nan


def _calendar(rows, frequency):
    dates = [r["date"] for r in rows]
    parsed = [date.fromisoformat(d + "-01" if len(d) == 7 else d) for d in dates]
    months = np.array([d.year * 12 + d.month for d in parsed], dtype=int)
    times = months if frequency == "monthly" else np.array([d.toordinal() for d in parsed])
    if np.any(np.diff(times) <= 0):
        raise ValueError("归因输入的日期须唯一且按时间递增，月频每月仅可有一行。")
    segments = [r["segment"] for r in rows]
    breaks = np.array([True] + [a != b for a, b in pairwise(segments)], dtype=bool)
    if frequency == "monthly":
        breaks[1:] |= np.diff(months) != 1
    return dates, parsed, np.cumsum(breaks[: len(rows)])


def _training_availability(rows, parsed, split, frequency):
    """Freeze on the last calendar training date, before considering factor coverage."""
    freeze = parsed[split - 1] if split else None
    if freeze and frequency == "monthly":
        freeze = freeze.replace(day=monthrange(freeze.year, freeze.month)[1])
    # A separately joined factor archive has its own release clock. Missing
    # clock values are distinct from the absence of a separate factor source.
    releases = [
        (row.get("available_at"), row["factor_available_at"])
        if "factor_available_at" in row
        else (row.get("available_at"),)
        for row in rows[:split]
    ]
    documented = any(any(clocks) for clocks in releases)
    eligible = np.zeros(len(rows), dtype=bool)
    late = unknown = 0
    if documented:
        for i, clocks in enumerate(releases):
            if any(
                instant(stamp, "归因训练行可用时间").date() > freeze for stamp in clocks if stamp
            ):
                late += 1
            elif not all(clocks):
                unknown += 1
            else:
                eligible[i] = True
    else:
        eligible[:split] = True
    return eligible, {
        "training_availability": "release_timestamps" if documented else "date_order_only",
        "train_release_cutoff_date_utc": freeze.isoformat() if freeze else None,
        "train_excluded_late": late,
        "train_excluded_undated": unknown,
    }


def _fit(x, y):
    """Fit OLS in centered/scaled coordinates, then restore original units."""
    n, k = x.shape
    p = k + 1
    diagnostics = {
        "rank": None,
        "parameters": p,
        "residual_df": None,
        "condition_number": None,
        "condition_limit": _CONDITION_LIMIT,
        "condition_basis": "centered_unit_variance_factors_with_intercept",
        "reason": None,
    }
    if n <= p:
        diagnostics["reason"] = "too_few"
        return diagnostics, None, None
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            means = x.mean(axis=0)
            constant = np.ptp(x, axis=0) == 0
            centered = x - means
            peaks = np.where(constant, 1.0, np.max(np.abs(centered), axis=0))
            z = centered / peaks
            z[:, constant] = 0.0
            unit_scales = np.where(constant, 1.0, np.sqrt(np.mean(z**2, axis=0)))
            z /= unit_scales
            scales = peaks * unit_scales
            design = np.column_stack((np.ones(n), z))
            u, singular, vt = np.linalg.svd(design, full_matrices=False)
            tolerance = singular[0] * max(n, p) * np.finfo(float).eps
            rank = int(np.count_nonzero(singular > tolerance))
            diagnostics.update(rank=rank, residual_df=n - rank)
            if rank < p:
                diagnostics["reason"] = "rank_deficient"
                return diagnostics, None, None
            condition = float(singular[0] / singular[-1])
            diagnostics["condition_number"] = condition
            if condition > _CONDITION_LIMIT:
                diagnostics["reason"] = "ill_conditioned"
                return diagnostics, None, None
            inverse = (vt.T / singular) @ u.T
            inverse[1:] /= scales[:, None]
            inverse[0] -= means @ inverse[1:]
            y_mean = y.mean()
            slopes = inverse[1:] @ (y - y_mean)
            coef = np.r_[y_mean - means @ slopes, slopes]
            if not np.isfinite(coef).all() or not np.isfinite(inverse).all():
                raise FloatingPointError
    except (FloatingPointError, np.linalg.LinAlgError):
        diagnostics["reason"] = "numeric_range"
        return diagnostics, None, None
    return diagnostics, coef, inverse


def _hac(inverse, residuals, blocks):
    """Bartlett sandwich diagonal, using only pairs in the same contiguous run."""
    n, p = inverse.shape[1], inverse.shape[0]
    lag_count = min(n - 1, int(4 * (n / 100) ** (2 / 9)))
    influence = inverse.T * residuals[:, None]
    sizes = np.max(np.abs(influence), axis=0)
    influence /= np.where(sizes == 0, 1.0, sizes)
    diagonal = np.sum(influence**2, axis=0)
    pairs = []
    for lag in range(1, lag_count + 1):
        joined = blocks[lag:] == blocks[:-lag]
        pairs.append(int(joined.sum()))
        cross = np.sum(influence[lag:][joined] * influence[:-lag][joined], axis=0)
        diagonal += 2 * (1 - lag / (lag_count + 1)) * cross
    errors = sizes * np.sqrt(np.maximum(0.0, diagonal * n / (n - p)))
    return errors, {
        "covariance": "Newey–West / Bartlett",
        "hac_lags": lag_count,
        "hac_pairs_by_lag": pairs,
        "hac_small_sample_factor": n / (n - p),
        "complete_blocks": int(np.unique(blocks).size),
    }


def _date_bounds(dates, indices):
    return (dates[indices[0]], dates[indices[-1]]) if len(indices) else (None, None)


def _identifiable_model(raw, observed, eligible):
    """Check joint data availability and factor design; never rank by return or fit."""
    assessed = {}
    for key, factors in MODELS.items():
        positions = [_FIELDS.index(field) for field in factors]
        complete = eligible & observed[:, [0, 1, *positions]].all(axis=1)
        n = int(complete.sum())
        reason = "too_few"
        if n > len(factors) + 1:
            diagnostic, _, _ = _fit(raw[complete][:, positions], np.zeros(n))
            reason = diagnostic["reason"]
        assessed[key] = {"complete_rows": n, "reason": reason}
        if reason is None:
            return key, assessed
    return None, assessed


def _rms(values):
    scale = float(np.max(np.abs(values)))
    return scale * float(np.sqrt(np.mean((values / scale) ** 2))) if scale else 0.0


def _mean_finite(values):
    with np.errstate(over="ignore"):
        value = float(values.mean())
    return value if isfinite(value) else float(np.sum(values / len(values)))


def _r_squared(errors, baseline):
    reference = _rms(baseline)
    if not reference:
        return None
    ratio = _rms(errors) / reference
    value = 1.0 - ratio * ratio
    return value if isfinite(value) else None


def _holdout(x, y, indices, dates, split, eligible, terms):
    train = eligible[indices]
    test = indices >= split
    train_start, train_end = _date_bounds(dates, indices[train])
    test_start, test_end = _date_bounds(dates, indices[test])
    diagnostics, coef, _ = _fit(x[train], y[train])
    result = {
        "status": "insufficient",
        "reason": diagnostics["reason"],
        "train_n": int(train.sum()),
        "holdout_n": int(test.sum()),
        "train_start": train_start,
        "train_end": train_end,
        "holdout_start": test_start,
        "holdout_end": test_end,
        "train_calendar_n": split,
        "holdout_calendar_n": len(dates) - split,
        "train_calendar_end": dates[split - 1] if split else None,
        "holdout_calendar_start": dates[split] if split < len(dates) else None,
        "train_coefficients": {},
        "train_diagnostics": diagnostics,
        "rmse_pp": None,
        "mae_pp": None,
        "mean_error_pp": None,
        "r_squared_vs_train_mean": None,
        "method": "按原始日期前 80% 拟合，再用固定系数与留出期同期已实现因子解释收益。",
    }
    if coef is None:
        return result
    result["train_coefficients"] = dict(zip(terms, map(float, coef)))
    if not test.any():
        result["reason"] = "no_holdout"
        return result
    target = y[test]
    with np.errstate(over="ignore", invalid="ignore"):
        errors = target - (coef[0] + x[test] @ coef[1:])
    if not np.isfinite(errors).all():
        result["reason"] = "numeric_range"
        return result
    historical_mean = y[train].mean()
    baseline = target - historical_mean
    # Equal target and reference mean can differ in the last bit after summing.
    scale = max(float(np.max(np.abs(target))), abs(float(historical_mean)))
    nonzero_baseline = np.max(np.abs(baseline)) > 8 * np.finfo(float).eps * scale
    result.update(
        status="ok",
        reason=None,
        rmse_pp=_rms(errors),
        mae_pp=_mean_finite(np.abs(errors)),
        mean_error_pp=_mean_finite(errors),
        r_squared_vs_train_mean=_r_squared(errors, baseline) if nonzero_baseline else None,
    )
    return result


def analyze(rows: Sequence[Mapping], *, frequency: str, model: str = "auto") -> dict:
    """Explain same-date portfolio excess returns. All returns are percentage points.

    The top-level coefficients describe the full, aligned sample. Separately,
    the chronological holdout freezes an earlier model before scoring later
    exposures using the realized returns of their contemporaneous factors.
    """
    if frequency not in ("monthly", "observation"):
        raise ValueError("归因频率须为 monthly 或 observation。")
    if model != "auto" and model not in MODELS:
        raise ValueError("归因模型须为 auto、capm、ff3、carhart4 或 ff5。")
    dates, parsed, calendar_blocks = _calendar(rows, frequency)
    raw = np.array(
        [[_numeric(row.get(key)) for key in _FIELDS] for row in rows], dtype=float
    ).reshape(len(rows), len(_FIELDS))
    observed = np.isfinite(raw)
    split = max(int(bool(rows)), 4 * len(rows) // 5)
    eligible, timing = _training_availability(rows, parsed, split, frequency)
    selected = model
    selection = "explicit"
    assessed = {}
    if model == "auto":
        selected, assessed = _identifiable_model(raw, observed, eligible)
        selection = "training_factor_availability"
        if selected is None:
            selected, _ = _identifiable_model(raw, observed, np.ones(len(rows), dtype=bool))
            selection = "full_sample_description_only"
        if selected is None:
            # Identify which declared model lacks data, even on a short sample.
            declared = {key for key, exists in zip(_FIELDS, observed.any(axis=0)) if exists}
            selected = next(
                (key for key, cols in MODELS.items() if declared.issuperset(cols)), None
            )
    factors = MODELS.get(selected, MODELS["capm"])
    terms = ("alpha", *factors)
    fields = ("portfolio", "rf", *factors)
    positions = [_FIELDS.index(key) for key in fields]
    good = observed[:, positions].all(axis=1)
    indices = np.flatnonzero(good)
    values = raw[good][:, positions]
    x = values[:, 2:]
    y = values[:, 0] - values[:, 1]
    missing = {key: int((~observed[:, i]).sum()) for key, i in zip(fields, positions)}
    diagnostics, coef, inverse = _fit(x, y)
    sample_start, sample_end = _date_bounds(dates, indices)
    diagnostics.update(
        input_rows=len(rows),
        complete_rows=len(indices),
        required_fields=list(fields),
        missing_by_field=missing,
        auto_priority=list(MODELS),
        selection_uses=selection,
        training_model_checks=assessed,
        sample_start=sample_start,
        sample_end=sample_end,
    )
    holdout = _holdout(x, y, indices, dates, split, eligible, terms)
    holdout.update(timing)
    if selection == "full_sample_description_only":
        holdout["reason"] = "no_training_model"
    metrics = {
        "n_obs": len(indices),
        "n_dropped": len(rows) - len(indices),
        "alpha_pp": None,
        "r_squared": None,
        "mean_portfolio_pp": None,
        "mean_rf_pp": None,
        "mean_excess_pp": None,
        "mean_fitted_pp": None,
        "mean_residual_pp": None,
        "reconciliation_error_pp": None,
        "train_n": holdout["train_n"],
        "holdout_n": holdout["holdout_n"],
        "holdout_rmse_pp": holdout["rmse_pp"],
    }
    result = {
        "status": "insufficient",
        "summary": "",
        "model": selected,
        "factors": list(factors) if selected else [],
        "frequency": frequency,
        "metrics": metrics,
        "rows": [],
        "diagnostics": diagnostics,
        "holdout": holdout,
    }
    absent = [key for key in fields if missing[key] == len(rows)]
    if len(rows) and (absent or selected is None):
        diagnostics["reason"] = "missing_fields" if absent else "no_training_factors"
        reason = "整段样本缺少 " + "、".join(absent) if absent else "训练期缺少市场超额收益 mkt_rf"
        result.update(status="unavailable", summary=reason + "，无法估计指定因子敞口。")
        return result
    if coef is None:
        result["summary"] = _REASONS[diagnostics["reason"]] + "。"
        return result

    fitted = coef[0] + x @ coef[1:]
    residuals = y - fitted
    # A missing factor row must not turn its neighbours into consecutive periods.
    breaks = (np.diff(indices) != 1) | (np.diff(calendar_blocks[indices]) != 0)
    blocks = np.cumsum(np.r_[True, breaks])
    with np.errstate(over="ignore", invalid="ignore"):
        errors, hac = _hac(inverse, residuals, blocks)
    if not np.isfinite(errors).all():
        diagnostics["reason"] = "numeric_range"
        result["summary"] = _REASONS["numeric_range"] + "。"
        return result
    diagnostics.update(hac)
    contributions = np.r_[coef[0], x.mean(axis=0) * coef[1:]]
    centered = y - y.mean()
    constant_target = np.ptp(y) <= 8 * np.finfo(float).eps * np.max(np.abs(y))
    diagnostics["constant_response"] = bool(constant_target)
    metrics.update(
        alpha_pp=float(coef[0]),
        mean_portfolio_pp=float(values[:, 0].mean()),
        mean_rf_pp=float(values[:, 1].mean()),
        mean_excess_pp=float(y.mean()),
        mean_fitted_pp=float(fitted.mean()),
        mean_residual_pp=float(residuals.mean()),
        reconciliation_error_pp=float(y.mean() - contributions.sum() - residuals.mean()),
        r_squared=None if constant_target else _r_squared(residuals, centered),
    )
    result["rows"] = [
        {
            "term": term,
            "label": _LABELS[term],
            "estimate": float(beta),
            "standard_error": float(se),
            "estimate_unit": "百分点/期" if term == "alpha" else "倍",
            "mean_contribution_pp": float(contribution),
        }
        for term, beta, se, contribution in zip(terms, coef, errors, contributions)
    ]
    period = "月" if frequency == "monthly" else "期"
    score = (
        f"留出期 {holdout['holdout_n']} 期的归因误差 RMSE 为 {holdout['rmse_pp']:.3f} 个百分点。"
        if holdout["status"] == "ok"
        else f"留出检验未完成，{_REASONS[holdout['reason']]}。"
    )
    result.update(
        status="ok",
        summary=f"{_MODEL_LABELS[selected]} 归因覆盖 {len(y)} 期，"
        f"全样本截距为每{period} {coef[0]:.3f} 个百分点。{score}",
    )
    return result
