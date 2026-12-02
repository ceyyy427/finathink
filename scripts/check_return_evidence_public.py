"""Compare the public monthly return study against independent scientific libraries.

Pass the three original French ZIPs. The HTTP apps run offline in temporary workspaces.
The comparison environment requires numpy, pandas, scipy and statsmodels.
"""

import argparse
import base64
import csv
import hashlib
import io
import json
import statistics
import sys
import tempfile
import threading
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats

from finahinking.local_app import LocalAppConfig, LocalApplication, create_server

FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
SOURCES = {
    "legs": ("6_Portfolios_ME_Prior_12_2_CSV.zip", "SMALL LoPRIOR"),
    "momentum": ("F-F_Momentum_Factor_CSV.zip", "Mom"),
    "factors": ("F-F_Research_Data_5_Factors_2x3_CSV.zip", "Mkt-RF"),
}
START, END = "200001", "202412"
API = "/api/research/return-evidence"
ATOL, RTOL = 1e-10, 1e-9


def monthly_original(path, kind):
    if not 0 < path.stat().st_size <= 650_000:
        raise ValueError(f"Archive outside the expected size range: {path}")
    payload = path.read_bytes()
    with ZipFile(io.BytesIO(payload)) as archive:
        entry, = archive.infolist()
        if not 0 < entry.file_size <= 650_000:
            raise ValueError(f"Unexpected member size in {path}")
        member = entry.filename
        raw = archive.read(entry)
    document = raw.decode("utf-8-sig")
    records = csv.reader(io.StringIO(document))
    for header in records:
        if len(header) > 1 and header[1].strip() == SOURCES[kind][1]:
            break
    else:
        raise ValueError(f"Monthly header missing in {path}")
    table = {}
    for row in records:
        if not row or not row[0].strip():
            break
        month = row[0].strip()
        if len(month) != 6 or month in table:
            raise ValueError(f"Unexpected or duplicate month in {path}: {month}")
        table[month] = [float(x) for x in row[1:]]
    frame = pd.DataFrame.from_dict(table, orient="index", columns=[x.strip() for x in header[1:]])
    frame = frame.replace({-99.99: np.nan, -999: np.nan}).sort_index()
    meta = {"url": FRENCH + SOURCES[kind][0], "zip_bytes": len(payload),
            "zip_sha256": hashlib.sha256(payload).hexdigest(), "csv_member": member,
            "csv_bytes": len(raw), "csv_sha256": hashlib.sha256(raw).hexdigest(),
            "database_header": document.splitlines()[0].strip(), "monthly_rows": len(frame),
            "first_month": frame.index[0], "last_month": frame.index[-1]}
    return frame, meta


def paired_reference(active):
    n = len(active)
    lag, block, draws, seed = int(4 * (n / 100) ** (2 / 9)), round(n ** (1 / 3)), 2000, 1994
    fit = sm.OLS(active, np.ones(n)).fit(cov_type="HAC", cov_kwds={"maxlags": lag, "use_correction": False})
    # Reconstruct each path from its most recent geometric restart. Sampling uses the same
    # published PCG64 draws so differences reflect implementation, not simulation noise.
    rng = np.random.Generator(np.random.PCG64(seed))
    times = np.arange(n)[:, None]
    restarted_at = np.zeros((n, draws), dtype=int)
    offsets = np.empty_like(restarted_at)
    offsets[0] = rng.integers(n, size=draws)
    for t in range(1, n):
        restarted_at[t] = np.where(rng.random(draws) < 1 / block, t, 0)
        offsets[t] = rng.integers(n, size=draws) - t
    last_restart = np.maximum.accumulate(restarted_at, axis=0)
    indices = (times + np.take_along_axis(offsets, last_restart, axis=0)) % n
    means = active[indices].mean(axis=0)
    low, high = np.percentile(means, [2.5, 97.5])
    return {"paired_observations": n, "mean_active_pp": statistics.mean(active), "hac_lags": lag,
            "hac_se_pp": fit.bse[0], "hac_ci_low_pp": fit.conf_int()[0, 0],
            "hac_ci_high_pp": fit.conf_int()[0, 1], "block_length": block,
            "bootstrap_replications": draws, "bootstrap_se_pp": means.std(ddof=1),
            "bootstrap_ci_low_pp": low, "bootstrap_ci_high_pp": high}


def regression_reference(winner, factors):
    market = factors[["Mkt-RF", "SMB", "HML", "RMW", "CMA"]].to_numpy()
    design = sm.add_constant(market)
    target = winner - factors["RF"].to_numpy()
    n = len(target)
    fit = sm.OLS(target, design).fit(cov_type="HAC", cov_kwds={
        "maxlags": int(4 * (n / 100) ** (2 / 9)), "use_correction": True})
    split = 4 * n // 5
    train = sm.OLS(target[:split], design[:split]).fit()
    error = target[split:] - train.predict(design[split:])
    terms = ("alpha", "mkt_rf", "smb", "hml", "rmw", "cma")
    return {"metrics": {"n_obs": n, "alpha_pp": fit.params[0], "r_squared": fit.rsquared,
                        "train_n": split, "holdout_n": n - split, "holdout_rmse_pp": np.sqrt(np.mean(error**2))},
            "holdout": {"mae_pp": np.abs(error).mean(), "mean_error_pp": error.mean(),
                        "r_squared_vs_train_mean": 1 - np.sum(error**2) / np.sum((target[split:] - target[:split].mean())**2)},
            "terms": {key: {"estimate": beta, "standard_error": se, "mean_contribution_pp": mean * beta}
                      for key, beta, se, mean in zip(terms, fit.params, fit.bse, design.mean(axis=0), strict=True)}}


def tail_reference(winner, window=60, confidence=0.95):
    loss = -winner
    windows = np.lib.stride_tricks.sliding_window_view(loss[:-1], window)
    var = np.quantile(windows, confidence, axis=1, method="inverted_cdf")
    # The variational ES identity at an empirical quantile counts fractional mass at atoms.
    es = var + np.maximum(windows - var[:, None], 0).mean(axis=1) / (1 - confidence)
    breach = loss[window:] > var
    n, hits = len(breach), int(breach.sum())
    q = 1 - confidence
    observed = np.array([n - hits, hits])
    expected = n * np.array([confidence, q])
    uc = stats.power_divergence(observed, expected, lambda_="log-likelihood")
    counts = np.zeros((2, 2), dtype=int)
    np.add.at(counts, (breach[:-1].astype(int), breach[1:].astype(int)), 1)
    independent = stats.chi2_contingency(counts, correction=False, lambda_="log-likelihood")
    expected_joint = counts.sum(axis=1)[:, None] * np.array([confidence, q])
    joint = stats.power_divergence(counts.ravel(), expected_joint.ravel(), ddof=1, lambda_="log-likelihood")
    metrics = {"forecast_count": n, "breach_count": hits, "breach_rate": hits / n,
               "expected_breach_count": n * q, "tie_count": int((loss[window:] == var).sum()),
               "transition_count": n - 1, "date_order_only_forecasts": n, "timestamp_checked_forecasts": 0,
               "latest_var_loss_pct": var[-1], "latest_es_loss_pct": es[-1],
               "kupiec_lr": uc.statistic, "kupiec_p_value": uc.pvalue if min(observed.min(), expected.min()) >= 5 else None,
               "coverage_exact_p_value": stats.binomtest(hits, n, q).pvalue, "independence_lr": independent.statistic,
               "independence_p_value": independent.pvalue if min(counts.min(), independent.expected_freq.min()) >= 5 else None,
               "conditional_coverage_lr": joint.statistic,
               "conditional_coverage_p_value": joint.pvalue if min(counts.min(), expected_joint.min()) >= 5 else None}
    return metrics, counts.ravel().tolist(), var, es, breach


def compare(actual, expected, label):
    result = {}
    for key, target in expected.items():
        value = actual[key]
        if target is None:
            if value is not None:
                raise ValueError(f"{label}.{key} should be unavailable")
        else:
            np.testing.assert_allclose(value, target, rtol=RTOL, atol=ATOL, err_msg=f"{label}.{key}")
        result[key] = {"archived": value, "reference": None if target is None else float(target)}
    return result


@contextmanager
def http_workspace(folder):
    app = LocalApplication(LocalAppConfig(db_path=str(folder / "app.sqlite3"), offline=True))
    server = create_server(app, host="127.0.0.1", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        def request(path, body=None):
            data = None if body is None else json.dumps({"_csrf": app.csrf_token, **body}).encode()
            req = Request(f"http://127.0.0.1:{server.server_port}{path}", data=data,
                          headers={"Content-Type": "application/json", "Accept": "application/json"})
            try:
                response = urlopen(req, timeout=45)
            except HTTPError as error:
                raise RuntimeError(f"{req.get_method()} {path}: {error.code} {error.read().decode()}") from error
            with response:
                if response.headers.get_content_type() == "application/json":
                    return json.load(response)
                return response.read().decode("utf-8")
        yield request
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        app.close()


def run(paths):
    frames, sources = {}, {}
    for kind, path in paths.items():
        frames[kind], sources[kind] = monthly_original(path, kind)
    legs = frames["legs"].loc[START:END]
    factors = frames["factors"].reindex(legs.index)
    if len(legs) != 300 or legs.isna().any().any() or factors.isna().any().any():
        raise ValueError("The specified reference interval requires 300 complete months")
    winner = legs[["SMALL HiPRIOR", "BIG HiPRIOR"]].mean(axis=1).to_numpy()
    loser = legs[["SMALL LoPRIOR", "BIG LoPRIOR"]].mean(axis=1).to_numpy()
    active = winner - loser
    published_mom = frames["momentum"]["Mom"].reindex(legs.index).to_numpy()
    inference = paired_reference(active)
    attribution = regression_reference(winner, factors)
    risk, transitions, var, es, breach = tail_reference(winner)
    uploads = {name: base64.b64encode(path.read_bytes()).decode() for name, path in paths.items()}
    with tempfile.TemporaryDirectory(prefix="finathink-public-returns-") as temp:
        with http_workspace(Path(temp) / "source") as request:
            practice = request("/api/research/practice", {"lesson": "momentum", "source": "library",
                                "file_a": uploads["legs"], "file_b": uploads["momentum"]})
            study = request(API, {"source": "practice", "practice_ref": practice["practice_ref"],
                            "factor_file": uploads["factors"], "start": "2000-01", "end": "2024-12"})
            archived = request(API + "?ref=" + study["study_ref"])
            if archived != study:
                raise RuntimeError("HTTP archive read differs from the newly created study")
        with http_workspace(Path(temp) / "empty") as verify_request:
            verify = verify_request(API + "/verify", {"document": archived})
            if verify["matches"] is not True:
                raise RuntimeError("Clean-workspace recomputation disagrees")
    if archived["provenance"].get("price_currency") != "USD":
        raise ValueError("The US French portfolio should retain its USD return basis")
    original_hashes = archived["provenance"]["original_sha256"]
    if (original_hashes["portfolios_sha256"] != sources["legs"]["csv_sha256"]
            or original_hashes["reference_sha256"] != sources["momentum"]["csv_sha256"]
            or archived["provenance"]["factor_table"]["csv_sha256"] != sources["factors"]["csv_sha256"]):
        raise ValueError("Archived source hashes differ from the original members")
    inputs = archived["inputs"]["rows"]
    np.testing.assert_allclose([r["portfolio"] for r in inputs], winner, atol=ATOL, rtol=RTOL)
    np.testing.assert_allclose([r["benchmark"] for r in inputs], loser, atol=ATOL, rtol=RTOL)
    for field, column in zip(("mkt_rf", "smb", "hml", "rmw", "cma", "rf"), factors.columns, strict=True):
        np.testing.assert_allclose([r[field] for r in inputs], factors[column], atol=ATOL, rtol=RTOL)
    results = archived["results"]
    inf, attr, tail = results["uncertainty"], results["attribution"], results["tail"]
    if (inf["settings"]["bootstrap_seed"], attr["model"], tail["metrics"]["confidence"]) != (1994, "ff5", .95):
        raise ValueError("Reference expected the default seed, factor model and risk confidence")
    columns = {"var_loss_pct": var, "es_loss_pct": es, "realized_loss_pct": -winner[60:]}
    max_errors = {}
    for label, expected in columns.items():
        actual = np.array([r[label] for r in tail["rows"]])
        np.testing.assert_allclose(actual, expected, atol=ATOL, rtol=RTOL, err_msg=label)
        max_errors[label] = float(np.max(np.abs(actual - expected)))
    np.testing.assert_array_equal([r["breach"] for r in tail["rows"]], breach)
    dates = [s[:4] + "-" + s[4:] for s in legs.index]
    np.testing.assert_array_equal([r["date"][:7] for r in tail["rows"]], dates[60:])
    np.testing.assert_array_equal([r["training_start"][:7] for r in tail["rows"]], dates[:-60])
    np.testing.assert_array_equal([r["training_end"][:7] for r in tail["rows"]], dates[59:-1])
    expected_transitions = dict(zip(("n00", "n01", "n10", "n11"), transitions, strict=True))
    if expected_transitions != tail["details"]["transition_counts"]:
        raise ValueError("Transition counts differ")
    checks = {"uncertainty": compare(inf["metrics"], inference, "uncertainty"),
              "attribution": compare(attr["metrics"], attribution["metrics"], "attribution"),
              "holdout": compare(attr["holdout"], attribution["holdout"], "holdout"),
              "factor_terms": {r["term"]: compare(r, attribution["terms"][r["term"]], r["term"]) for r in attr["rows"]},
              "tail": compare(tail["metrics"], risk, "tail")}
    max_mom_gap = float(np.abs(active - published_mom).max())
    if not np.isfinite(max_mom_gap) or max_mom_gap > .015 + ATOL:
        raise ValueError("Momentum recreation exceeds the rounded source precision")
    return {"schema": "finathink.return-evidence-public-check.v1", "status": "passed",
            "sources": sources, "source_csv_hashes_matched": 3, "frozen_input_columns_compared": 8,
            "study_period": {"first_month": dates[0], "last_month": dates[-1], "months": len(legs)},
            "practice_ref": practice["practice_ref"], "study_ref": archived["study_ref"],
            "input_ref": archived["provenance"]["input_ref"], "method_version": archived["method_version"],
            "study_schema": archived["schema"], "model": attr["model"], "checks": checks,
            "price_currency": archived["provenance"]["price_currency"], "return_unit": "percentage_points",
            "practice_months": practice["result"]["metrics"], "study_mom_max_rounding_difference_pp": max_mom_gap,
            "bootstrap": {"generator": "PCG64", "seed": 1994, "replications": 2000, "confidence": .95},
            "risk": {"window": 60, "confidence": .95, "transition_counts": expected_transitions,
                     "matched_breach_indicators": len(breach), "max_absolute_row_errors_pp": max_errors,
                     "tests": {k: v["status"] for k, v in tail["details"]["tests"].items()}},
            "http": ["POST /api/research/practice", "POST " + API, "GET " + API + "?ref=<study_ref>",
                     "POST " + API + "/verify (separate empty workspace)"], "clean_verification": verify,
            "environment": {"python": sys.version.split()[0], **{p: version(p) for p in ("numpy", "pandas", "scipy", "statsmodels")}},
            "comparison_tolerances": {"relative": RTOL, "absolute": ATOL}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in SOURCES:
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    receipt = json.dumps(run({k: getattr(args, k) for k in SOURCES}), ensure_ascii=False,
                         indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(receipt, encoding="utf-8")
    else:
        print(receipt, end="")
