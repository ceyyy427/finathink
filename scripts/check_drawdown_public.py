"""Reproduce the ten-industry drawdowns from both source ZIPs using exact rational wealth."""

import argparse
import json
from fractions import Fraction
from hashlib import sha256
from itertools import accumulate, groupby
from math import isfinite
from operator import mul
from pathlib import Path
from tempfile import TemporaryDirectory

from check_installed_journey import http_workspace
from check_rolling_selection_public import REPLAY_API, read_monthly, reference
from check_rolling_selection_public import run as check_rolling

API = "/api/research/drawdown-recovery"


def paths(periods):
    portfolio = [1 + Fraction(r["net_pct"]) / 100 for r in periods]
    benchmark = [1 + Fraction(r["fixed_pct"]) / 100 for r in periods]
    def wealth(factors):
        return list(accumulate(factors, mul, initial=Fraction(1)))
    a, b = wealth(portfolio), wealth(benchmark)
    return {"portfolio": a, "benchmark": b, "relative": [x / y for x, y in zip(a, b, strict=True)]}


def check_path(track, dates, wealth):
    peaks = list(accumulate(wealth, max))
    depths = [100 * (1 - v / high) for v, high in zip(wealth, peaks, strict=True)]
    points = track["points"]
    if ([p["date"] for p in points] != dates[1:]
            or any(p["status"] != "observed" or type(p["segment"]) is not int or p["segment"] != 1
                   or not isfinite(p["depth_pct"]) or not 0 <= p["depth_pct"] <= 100 for p in points)):
        raise ValueError("The reported path must cover every monthly endpoint.")
    largest = max(abs(p["depth_pct"] - float(v)) for p, v in zip(points, depths[1:], strict=True))
    events = []
    for below, indices in groupby(range(1, len(wealth)), key=lambda i: depths[i] > 0):
        if not below:
            continue
        run = list(indices)
        start, trough = run[0], max(run, key=depths.__getitem__)
        next_i = run[-1] + 1
        recovered = next_i < len(wealth)
        end = next_i if recovered else run[-1]
        events.append({"peak": dates[start - 1], "start": dates[start], "trough": dates[trough],
                       "recovered": dates[end] if recovered else None, "end": dates[end],
                       "depth_pct": float(depths[trough]), "periods": end - start + 1,
                       "underwater_periods": len(run), "to_trough": trough - start + 1,
                       "from_trough": end - trough if recovered else None,
                       "status": "recovered" if recovered else "open", "segment": 1})
    for actual, exact in zip(track["episodes"], events, strict=True):
        largest = max(largest, abs(actual["depth_pct"] - exact["depth_pct"]))
        if {**actual, "depth_pct": exact["depth_pct"]} != exact:
            raise ValueError("Episode dates, status or duration differ from the independently identified run.")
    worst = max(events, key=lambda e: e["depth_pct"])
    measurements = {"observations": len(depths) - 1, "valid": len(depths) - 1, "segments": 1,
                    "episode_count": len(events), "underwater_periods": sum(d > 0 for d in depths),
                    "recovered_count": sum(e["status"] == "recovered" for e in events),
                    "open_count": sum(e["status"] == "open" for e in events), "interrupted_count": 0,
                    "longest_periods": max(e["periods"] for e in events)}
    if any(track["summary"].get(k) != v for k, v in measurements.items()):
        raise ValueError("Coverage, durations or counts differ from the observed underwater periods.")
    largest = max(largest, abs(track["summary"]["max_depth_pct"] - worst["depth_pct"]),
                  abs(track["worst"]["depth_pct"] - worst["depth_pct"]))
    if {**track["worst"], "depth_pct": worst["depth_pct"]} != worst or largest > 1e-9:
        raise ValueError(f"Path or largest drawdown differs by {largest} percentage points.")
    return largest


def run(industry, market, local_report=None):
    rolling, _, archive = check_rolling(industry, market)
    sectors, _ = read_monthly(industry, "industry")
    factors, _ = read_monthly(market, "market")
    periods = reference(sectors, factors)["periods"]
    dates = [None, *(p["date"] for p in periods)]
    query = "?replay_ref=" + archive["study_ref"]
    with TemporaryDirectory() as folder:
        with http_workspace(Path(folder) / "source" / "work.sqlite") as (_, get, post):
            post(REPLAY_API + "/restore", {"document": archive})
            result = json.loads(get(API + query))
            summary = get(API + "/report" + query + "&view=summary")
            full_report = get(API + "/report" + query)
        with http_workspace(Path(folder) / "clean" / "work.sqlite") as (_, get, post):
            post(REPLAY_API + "/restore", {"document": archive})
            receipt = post(API + "/verify", {"document": result})
            if (not receipt["matches"] or receipt["difference_count"] or get(API + "/report" + query) != full_report
                    or get(API + "/report" + query + "&view=summary") != summary):
                raise ValueError("The clean workspace changed the report or results.")
    errors = [check_path(result["tracks"][key], dates, values) for key, values in paths(periods).items()]
    if local_report:
        local_report.write_bytes(full_report)
    return {"schema": "finathink.drawdown-public-check.v1", "status": "passed",
            "source_ref": archive["study_ref"], "study_ref": result["study_ref"], "sources": rolling["sources"],
            "observations": len(periods), "checked_points": len(periods) * 3, "max_abs_error_pp": max(errors),
            "ending_depth_pct": {k: t["points"][-1]["depth_pct"] for k, t in result["tracks"].items()},
            "tracks": {key: {"summary": t["summary"], "worst": t["worst"]} for key, t in result["tracks"].items()},
            "clean_replay": {"verified": True, "checked": receipt["checked"], "difference_count": 0, "report_identical": True},
            "offline_report_sha256": sha256(summary).hexdigest()}, summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("industry", "market", "output", "report"):
        parser.add_argument("--" + key, type=Path, required=True)
    parser.add_argument("--local-report", type=Path)
    args = parser.parse_args()
    result, html = run(args.industry, args.market, args.local_report)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    args.report.write_bytes(html)
