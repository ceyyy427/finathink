"""Complete-case sample covariance, correlation and Euler volatility allocation."""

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

VERSION = "portfolio-diversification.v1"
# A cancellation smaller than the source quotes' practical float precision
# must not turn a perfect hedge into an enormous, apparently finite ratio.
HEDGE_TOLERANCE = Decimal("1e-14")


def _covariance(left, right):
    return sum((x * y for x, y in zip(left, right)), ZERO) / (len(left) - 1)


def evaluate(snapshot, inputs):
    with localcontext(CALCULATION_CONTEXT):
        clean, sample = prepare(snapshot, inputs)
        assets = list(sample.weights)
        cash = f"CASH/{sample.currency}"
        n = len(sample.portfolio_pct)
        covariance = {asset: dict.fromkeys(assets) for asset in assets}
        vol = dict.fromkeys(assets)
        vol[cash] = ZERO
        covariance_to_portfolio = dict.fromkeys(assets)
        covariance_to_portfolio[cash] = ZERO
        portfolio_vol = weighted_vol = None
        status = "INSUFFICIENT_INTERVALS"
        if len(assets) == 1:
            portfolio_vol = weighted_vol = ZERO
            status = "CASH_ONLY"
        if n >= 2:
            centered = {}
            for asset, values in sample.returns_pct.items():
                mean = average(values)
                centered[asset] = [v - mean for v in values]
            for i, asset in enumerate(assets):
                for other in assets[i:]:
                    cov = _covariance(centered[asset], centered[other])
                    covariance[asset][other] = covariance[other][asset] = cov
                vol[asset] = covariance[asset][asset].sqrt()
            weighted_vol = sum((weight * vol[a] for a, weight in sample.weights.items()), ZERO)
            # Centering before weighting preserves precision at near-perfect
            # cancellation and avoids taking a square root of a negative roundoff.
            portfolio_centered = [sum((w * centered[a][i] for a, w in sample.weights.items()), ZERO)
                                  for i in range(n)]
            portfolio_vol = _covariance(portfolio_centered, portfolio_centered).sqrt()
            covariance_to_portfolio = {a: _covariance(centered[a], portfolio_centered) for a in assets}
            if portfolio_vol <= weighted_vol * HEDGE_TOLERANCE:
                portfolio_vol = ZERO
            status = "AVAILABLE" if portfolio_vol else "ZERO_PORTFOLIO_VOLATILITY"

        matrix = []
        attribution = []
        for asset, weight in sample.weights.items():
            row = []
            for other in assets:
                if vol[asset] and vol[other]:
                    coefficient = covariance[asset][other] / (vol[asset] * vol[other])
                    row.append(as_number(max(-1, min(1, coefficient))))
                else:
                    row.append(None)
            matrix.append(row)
            contribution = None
            if vol[asset] == ZERO:
                contribution = ZERO
            elif portfolio_vol:
                contribution = weight * covariance_to_portfolio[asset] / portfolio_vol
            attribution.append({"instrument": asset, "asset_class": sample.classes[asset], "weight_pct": as_number(weight * HUNDRED),
                                "standalone_volatility_pct": as_number(vol[asset]),
                                "covariance_with_portfolio_pct2": as_number(covariance_to_portfolio[asset]),
                                "volatility_contribution_pct": as_number(contribution),
                                "contribution_share_pct": as_number(contribution / portfolio_vol * HUNDRED)
                                if portfolio_vol else None})
        summary = {"status": status, "portfolio_volatility_pct": as_number(portfolio_vol),
                   "weighted_standalone_volatility_pct": as_number(weighted_vol),
                   "diversification_ratio": as_number(weighted_vol / portfolio_vol) if portfolio_vol else None,
                   "sample_denominator": n - 1 if n >= 2 else None}
        result = {**sample.result_header(snapshot, VERSION), "summary": summary,
                  "attribution": attribution, "correlation": {"instruments": assets, "matrix": matrix},
                  "covariance_pct2": [[as_number(covariance[a][b]) for b in assets] for a in assets],
                  "assumptions": [*ASSUMPTIONS,
                      "所有相关、协方差与波动使用相同的有效区间及样本分母 n−1，至少需要两段。收益用百分数，协方差单位为百分点平方。",
                      "组合波动等于固定权重组合收益的样本标准差。分散比率等于各权重乘单项波动之和除以组合波动。",
                      "各项 Euler 波动贡献为权重 × 与组合的协方差 ÷ 组合波动。负贡献表示该项抵消了其他持仓的波动。组合波动为正时，各贡献之和等于组合波动。",
                      "现金的假设收益和单项波动为零。任何零方差项的相关系数均无定义。组合波动为零时，分散比率及波动占比无定义。",
                      "完全对冲时，有自身波动的证券无法分配 Euler 贡献。组合波动不超过加权单项波动的 10⁻¹⁴ 时按数值零处理。ETF 按整只基金计量。",
                  ]}
        return clean, result


def calculate(snapshot, inputs):
    return evaluate(snapshot, inputs)[1]
