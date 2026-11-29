"""Compare a fixed-weight portfolio with one chosen security on identical intervals."""

from decimal import Decimal, localcontext

from .portfolio_daily import (
    ASSUMPTIONS,
    CALCULATION_CONTEXT,
    HUNDRED,
    ZERO,
    as_number,
    average,
    prepare,
)

VERSION = "portfolio-benchmark.v1"


def _attribution(sample, benchmark, portfolio_contributions, benchmark_contribution):
    rows = []
    for asset, weight in sample.weights.items():
        p = portfolio_contributions[asset]
        b = benchmark_contribution if asset == benchmark else ZERO
        rows.append({"instrument": asset, "asset_class": sample.classes[asset],
                     "weight_pct": as_number(weight * HUNDRED), "benchmark_weight_pct": 100.0 if asset == benchmark else 0.0,
                     "portfolio_contribution_pct": as_number(p), "benchmark_contribution_pct": as_number(b) if p is not None else None,
                     "excess_contribution_pct": as_number(p - b) if p is not None else None})
    return rows


def _compound_segments(sample, benchmark):
    # Rebase both portfolios to 1 at each observed break. Only the latest
    # segment needs a second set of asset-level contributions for the report.
    offset = 0
    last_attribution = []
    segments = sample.coverage["segments"]
    for segment in segments:
        latest = segment is segments[-1]
        contributions = dict.fromkeys(sample.weights, ZERO)
        p_total = b_total = ZERO
        count = segment["return_intervals"]
        for i in range(offset, offset + count):
            p_start = 1 + p_total / HUNDRED
            b_start = 1 + b_total / HUNDRED
            if latest:
                for asset, weight in sample.weights.items():
                    contributions[asset] += p_start * weight * sample.returns_pct[asset][i]
            p_total += p_start * sample.portfolio_pct[i]
            b_total += b_start * sample.returns_pct[benchmark][i]
        segment.update(portfolio_return_pct=as_number(p_total), benchmark_return_pct=as_number(b_total),
                       excess_return_pct=as_number(p_total - b_total))
        if latest:
            last_attribution = _attribution(sample, benchmark, contributions, b_total)
        offset += count
    return last_attribution


def evaluate(snapshot, inputs):
    with localcontext(CALCULATION_CONTEXT):
        clean, sample = prepare(snapshot, inputs, benchmark=True)
        benchmark = clean["benchmark"]
        b_returns = sample.returns_pct[benchmark]
        active = [p - b for p, b in zip(sample.portfolio_pct, b_returns)]
        n = len(active)
        excess_mean = average(active)
        tracking = None
        if n >= 2:
            tracking = (sum(((value - excess_mean) ** 2 for value in active), ZERO) / Decimal(n - 1)).sqrt()
        portfolio_contributions = {asset: weight * average(sample.returns_pct[asset]) if n else None
                                   for asset, weight in sample.weights.items()}
        benchmark_mean = average(b_returns)
        summary = {"status": "AVAILABLE" if n >= 2 else "ONE_INTERVAL" if n else "NO_COMMON_INTERVALS",
                   "portfolio_mean_pct": as_number(average(sample.portfolio_pct)),
                   "benchmark_mean_pct": as_number(benchmark_mean), "excess_mean_pct": as_number(excess_mean),
                   "tracking_error_pct": as_number(tracking), "sample_denominator": n - 1 if n >= 2 else None}
        latest_attribution = _compound_segments(sample, benchmark)
        result = {**sample.result_header(snapshot, VERSION), "benchmark": benchmark, "summary": summary,
                  "attribution": _attribution(sample, benchmark, portfolio_contributions, benchmark_mean),
                  "latest_segment_attribution": latest_attribution,
                  "assumptions": [*ASSUMPTIONS,
                      "每段组合收益等于各持仓期初权重乘该段收益之和。超额为组合收益减基准收益，用百分点表示。跟踪误差为各段超额的样本标准差，分母为段数减一，至少需要两段。",
                      "各标的平均收益乘以组合或基准权重，得到相应的平均贡献。基准在自选证券上的权重为 100%。两列逐项相减，再加总即为样本平均超额。",
                      "连续段内从同一起始净值逐段复利。每项累积贡献为各区间期初对应净值乘权重和证券收益后加总。报价缺口两侧分别起算。",
                  ]}
        return clean, result


def calculate(snapshot, inputs):
    return evaluate(snapshot, inputs)[1]
