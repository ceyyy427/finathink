"""Independently recompute the US ten-industry trial from two original local French ZIPs."""

import argparse
import base64
import hashlib
import io
import json
import tempfile
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd
from check_return_evidence_public import FRENCH, http_workspace, paired_reference
from statsmodels.stats.multitest import multipletests

API = "/api/research/strategy-selection"


def read_table(path, industry):
    raw_zip = path.read_bytes()
    if len(raw_zip) > 650_000:
        raise ValueError("Expected an original monthly ZIP under 650 kB")
    with ZipFile(io.BytesIO(raw_zip)) as z:
        entry, = z.infolist()
        if entry.file_size > 650_000:
            raise ValueError("Expected a monthly CSV under 650 kB")
        data = z.read(entry)
    lines = data.decode("utf-8-sig").splitlines()
    if industry:
        start = next(i for i, line in enumerate(lines) if line.strip() == "Average Value Weighted Returns -- Monthly") + 1
    else:
        start = next(i for i, line in enumerate(lines) if line.startswith(",Mkt-RF,"))
    end = next(i for i in range(start+1, len(lines)) if not lines[i].strip())
    table = pd.read_csv(io.StringIO("\n".join(lines[start:end])), index_col=0, na_values=[-99.99, -999.])
    table.index = pd.PeriodIndex(table.index.astype(str), freq="M")
    if not table.index.is_unique or not table.index.is_monotonic_increasing:
        raise ValueError("Duplicate or unordered official month")
    name = "10_Industry_Portfolios_CSV.zip" if industry else "F-F_Research_Data_Factors_CSV.zip"
    meta = {"url": FRENCH + name, "zip_bytes": len(raw_zip), "zip_sha256": hashlib.sha256(raw_zip).hexdigest(),
            "csv_bytes": len(data), "csv_sha256": hashlib.sha256(data).hexdigest(), "header": lines[0],
            "first": str(table.index[0]), "last": str(table.index[-1]), "months": len(table)}
    return table, meta


def reference(training):
    # Rebuild circular block paths from the most recent restart time. Multiplicities
    # times the uncentered return matrix are an independent way to obtain every mean.
    n, m = training.shape
    draws, block = 1999, round(n ** (1/3))
    rng = np.random.Generator(np.random.PCG64(2000))
    t = np.arange(n)[:, None]
    epoch = np.zeros((n, draws), dtype=int)
    offset = np.empty_like(epoch)
    offset[0] = rng.integers(n, size=draws)
    for i in range(1, n):
        epoch[i] = np.where(rng.random(draws) < 1/block, i, 0)
        offset[i] = rng.integers(n, size=draws) - i
    path = (t + np.take_along_axis(offset, np.maximum.accumulate(epoch, axis=0), axis=0)) % n
    counts = np.array([np.bincount(col, minlength=n) for col in path.T])
    observed = training.mean(axis=0)
    null = (counts @ training.to_numpy()) / n - observed.to_numpy()
    def tail(sample, value):
        return (1 + int(np.sum(np.maximum(0., sample) >= max(0., value) - 1e-12))) / (1 + draws)
    global_p = tail(null.max(axis=1), observed.max())
    raw = [tail(null[:,j], observed.iloc[j]) for j in range(m)]
    holm = multipletests(raw, method="holm")[1]
    stats = {key: {"name": key, "mean_active_pp": observed[key], "raw_p": raw[j], "holm_p": holm[j]}
             for j, key in enumerate(training.columns)}
    return observed.idxmax(), global_p, stats


def run(industry, market, exports=None):
    groups, a = read_table(industry, True)
    factors, b = read_table(market, False)
    idx = pd.period_range("2000-01", "2024-12", freq="M")
    active = groups.reindex(idx).sub((factors["Mkt-RF"] + factors["RF"]).reindex(idx), axis=0)
    if active.shape != (300, 10) or active.isna().any().any():
        raise ValueError("Reference case requires ten complete US industry portfolios and a market return for all 300 months")
    winner, family, by_name = reference(active.iloc[:240])
    h = paired_reference(active.iloc[240:][winner].to_numpy())
    body = {"source": "french", "start": "2000-01", "train_end": "2019-12", "end": "2024-12",
            "industry_file": base64.b64encode(industry.read_bytes()).decode(),
            "market_file": base64.b64encode(market.read_bytes()).decode()}
    with tempfile.TemporaryDirectory(prefix="finathink-selection-public-") as folder:
        work = Path(folder)
        with http_workspace(work / "source") as send:
            item = send(API, body)
            ref = item["study_ref"]
            if send(API + "?ref=" + ref) != item:
                raise ValueError("Archived document changed")
            t, held = item["results"]["training"], item["results"]["holdout"]
            if (t["selected"], t["periods"], t["replications"], t["clock"], held["periods"]) != (winner, 240, 1999, "retrospective", 60):
                raise ValueError("Unexpected winner, evidence clock or row counts")
            np.testing.assert_allclose(t["reality_check_p"], family, atol=1e-12, rtol=0.)
            for row in t["ranking"]:
                target = by_name[row["name"]]
                for key in ("mean_active_pp", "raw_p", "holm_p"):
                    np.testing.assert_allclose(row[key], target[key], atol=1e-10, rtol=1e-9)
            np.testing.assert_allclose(held["mean_active_pp"], h["mean_active_pp"], atol=1e-10)
            for method in ("hac", "bootstrap"):
                np.testing.assert_allclose(held[method + "_ci_pp"], [h[method + "_ci_low_pp"], h[method + "_ci_high_pp"]],
                                           atol=1e-10, rtol=1e-9)
            html = send(API + "/report?ref=" + ref)
            if "公用事业" not in html or "<script" in html:
                raise ValueError("Incomplete standalone report")
        with http_workspace(work / "receiver") as send:
            check = send(API + "/verify", {"document": item})
            if (not check["matches"] or send(API)["recent"] or
                    send(API + "/restore", {"document": item}) != item):
                raise ValueError("Independent clean replay or restore differs")
            downstream = send("/api/research/return-evidence", {"selection_ref": ref})
            if downstream["provenance"]["selection_freeze_ref"] != t["freeze_ref"]:
                raise ValueError("Downstream lost its frozen source")
            np.testing.assert_allclose(downstream["results"]["uncertainty"]["metrics"]["mean_active_pp"], held["mean_active_pp"])
    if exports:
        exports.mkdir(parents=True, exist_ok=True)
        (exports / "Finathink-十行业候选比较.html").write_text(html, encoding="utf-8")
        (exports / "Finathink-十行业候选比较.json").write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"schema": "finathink.strategy-selection-public-check.v1", "status": "passed", "sources": {"industries": a, "market": b},
            "window": {"first": "2000-01", "train_end": "2019-12", "last": "2024-12", "training": 240, "holdout": 60},
            "study_ref": ref, "freeze_ref": t["freeze_ref"], "clock": t["clock"], "selected": winner,
            "reality_check_p": family, "ranking": t["ranking"], "holdout": held, "clean_verification": check,
            "reference": {"resampling": "PCG64 restart-time paths, frequency counts multiplied by raw return matrix",
                          "holm": "statsmodels.stats.multitest.multipletests", "holdout_hac": "statsmodels.OLS",
                          "replications": 1999, "block": t["block"], "seed": t["seed"], "absolute_tolerance": 1e-10},
            "restored_and_handed_off": True, "offline_report_sha256": hashlib.sha256(html.encode()).hexdigest()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--industry", type=Path, required=True)
    parser.add_argument("--market", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--exports", type=Path)
    args = parser.parse_args()
    receipt = run(args.industry, args.market, args.exports)
    args.output.write_text(json.dumps(receipt, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
