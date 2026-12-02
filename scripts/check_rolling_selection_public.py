"""Recompute the 2005–2024 annual selection study directly from two French ZIPs.

The reference calculation uses the original decimal text and calendar years.
Only the integration check starts Finathink, in two disposable offline workspaces.
"""

import argparse
import base64
import calendar
import csv
import io
import json
import math
import re
import tempfile
from datetime import date
from decimal import Decimal, localcontext
from hashlib import sha256
from pathlib import Path
from statistics import NormalDist
from zipfile import ZipFile

PARENT_API = "/api/research/strategy-selection"
REPLAY_API = "/api/research/selection-replay"
FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/"
SOURCE_FILES = {
    "industry": "10_Industry_Portfolios_CSV.zip",
    "market": "F-F_Research_Data_Factors_CSV.zip",
}
INDUSTRIES = ("NoDur", "Durbl", "Manuf", "Enrgy", "HiTec", "Telcm", "Shops", "Hlth", "Utils", "Other")
MISSING = {Decimal("-99.99"), Decimal(-999)}
SETTINGS = {"lookback": 60, "holding": 12, "switch_bps": 10}
TOLERANCE = Decimal("1e-9")


def read_monthly(path, kind):
    if not 0 < path.stat().st_size <= 650_000:
        raise ValueError(f"Unexpected monthly ZIP size: {path}")
    payload = path.read_bytes()
    with ZipFile(io.BytesIO(payload)) as archive:
        member, = archive.infolist()
        if not member.filename.lower().endswith(".csv") or not 0 < member.file_size <= 650_000:
            raise ValueError(f"Expected one monthly CSV in {path}")
        raw = archive.read(member)

    lines = raw.decode("utf-8-sig").splitlines()
    header = re.fullmatch(r"This file was created using the (\d{6}) CRSP database\.", lines[0].strip())
    if not header:
        raise ValueError(f"Missing CRSP database vintage in {path}")
    columns = INDUSTRIES if kind == "industry" else ("Mkt-RF", "SMB", "HML", "RF")
    if kind == "industry":
        start = next(i + 1 for i, line in enumerate(lines)
                     if line.strip() == "Average Value Weighted Returns -- Monthly")
    else:
        start = next(i for i, line in enumerate(lines) if line.strip().startswith(",Mkt-RF,"))
    rows = csv.reader(lines[start:], skipinitialspace=True, strict=True)
    if tuple(cell.strip() for cell in next(rows)) != ("", *columns):
        raise ValueError(f"Unexpected monthly columns in {path}")
    monthly = {}
    for cells in rows:
        if not cells or not any(cell.strip() for cell in cells):
            break
        stamp = cells[0].strip()
        if not re.fullmatch(r"[0-9]{4}(?:0[1-9]|1[0-2])", stamp) or stamp in monthly:
            raise ValueError(f"Invalid or duplicate monthly key in {path}: {stamp}")
        values = {}
        for column, cell in zip(columns, cells[1:], strict=True):
            value = Decimal(cell.strip()) if cell.strip() else None
            if value is not None and not value.is_finite():
                raise ValueError(f"Non-finite return in {path}, {stamp}, {column}")
            values[column] = None if value in MISSING else value
        monthly[stamp] = values
    if not monthly or list(monthly) != sorted(monthly):
        raise ValueError(f"Expected chronological monthly observations in {path}")
    meta = {
        "url": FRENCH + "ftp/" + SOURCE_FILES[kind], "vintage": header[1],
        "zip_bytes": len(payload), "zip_sha256": sha256(payload).hexdigest(),
        "csv_member": member.filename, "csv_bytes": len(raw), "csv_sha256": sha256(raw).hexdigest(),
        "monthly_rows": len(monthly), "first_month": min(monthly), "last_month": max(monthly),
    }
    return monthly, meta


def months(first_year, last_year):
    return [f"{year:04}{month:02}" for year in range(first_year, last_year + 1)
            for month in range(1, 13)]


def month_end(stamp):
    year, month = int(stamp[:4]), int(stamp[4:])
    return date(year, month, calendar.monthrange(year, month)[1]).isoformat()


def break_even(gross, fixed, switches):
    """Solve for a charge that produces the same terminal wealth, by bisection."""
    if not min(gross, fixed):
        return None, "wipeout"
    if not switches:
        return None, "no_switches"
    if gross < fixed:
        return None, "already_behind"
    if gross == fixed:
        return Decimal(0), "at_parity"
    low, high = Decimal(0), Decimal(10_000)
    for _ in range(100):
        mid = (low + high) / 2
        if gross * (1 - mid / 10_000) ** switches > fixed:
            low = mid
        else:
            high = mid
    return (low + high) / 2, "solved"


def reference(industries, factors):
    market = {}
    for stamp in months(2000, 2024):
        group = industries[stamp]
        excess, rf = factors[stamp]["Mkt-RF"], factors[stamp]["RF"]
        if None in group.values() or excess is None or rf is None:
            raise ValueError(f"The public case needs ten returns and the market in {stamp}")
        market[stamp] = excess + rf

    folds, periods = [], []
    fixed = previous = None
    with localcontext(prec=48):
        for year in range(2005, 2025):
            train = months(year - 5, year - 1)
            hold = months(year, year)
            scores = {
                name: round(sum(industries[t][name] - market[t] for t in train) / len(train), 12)
                for name in INDUSTRIES
            }
            best = max(scores.values())
            tied = sorted(name for name, score in scores.items() if score == best)
            winner = tied[0]
            if fixed is None:
                fixed = winner
            changed = previous is not None and winner != previous
            fold = len(folds) + 1
            folds.append({
                "fold": fold, "cutoff": month_end(train[-1]), "train_start": month_end(train[0]),
                "expected": len(train), "common": len(train), "coverage": Decimal(1),
                "excluded": {"absent": 0, "undated": 0, "late": 0, "missing": 0},
                "clock": "retrospective", "winner": winner, "mean_active_pp": best, "tied": tied,
                "hold_start": month_end(hold[0]), "hold_end": month_end(hold[-1]),
                "switch": "initial" if previous is None else "changed" if changed else "unchanged",
            })
            for t in hold:
                switch = changed and t == hold[0]
                fee = Decimal(SETTINGS["switch_bps"] if switch else 0)
                gross = industries[t][winner]
                net = 100 * ((1 - fee / 10_000) * (1 + gross / 100) - 1)
                periods.append({
                    "date": month_end(t), "fold": fold, "winner": winner, "switch": switch,
                    "cost_bps": fee, "gross_pct": gross, "net_pct": net,
                    "fixed_pct": industries[t][fixed], "benchmark_pct": market[t],
                    "paired": True, "status": "observed",
                })
            previous = winner

        wealth = {leg: math.prod(1 + row[leg + "_pct"] / 100 for row in periods)
                  for leg in ("gross", "net", "fixed", "benchmark")}
        switches = sum(row["switch"] for row in periods)
        threshold, reason = break_even(wealth["gross"], wealth["fixed"], switches)
        summary = {
            "status": "complete", "fixed": fixed, "clock": "retrospective", "folds": len(folds),
            "first": periods[0]["date"], "last": periods[-1]["date"], "overflow_tracks": [],
            "qualified_folds": len(folds), "switches": switches, "expected": len(periods),
            "paired": len(periods), "coverage": Decimal(1), "break_even_bps": threshold,
            "break_even_reason": reason,
            **{leg + "_return_pct": 100 * (value - 1) for leg, value in wealth.items()},
        }
    return {"summary": summary, "folds": folds, "periods": periods}


def check_fields(actual, expected, group, label, max_errors):
    for key, target in expected.items():
        value = actual[key]
        if isinstance(target, Decimal) and type(value) in (int, float):
            difference = abs(Decimal(str(value)) - target)
            if difference.is_finite() and difference <= TOLERANCE:
                field = f"{group}.{key}"
                max_errors[field] = max(max_errors.get(field, Decimal(0)), difference)
                continue
        elif type(value) is type(target) and value == target:
            continue
        raise ValueError(f"{group}[{label}].{key}: observed {value!r}, expected {target!r}")


def compare_results(actual, expected, max_errors):
    check_fields(actual["summary"], expected["summary"], "summary", "all", max_errors)
    for table, identifier in (("folds", "cutoff"), ("periods", "date")):
        for observed, target in zip(actual[table], expected[table], strict=True):
            check_fields(observed, target, table, target[identifier], max_errors)


def check_panel(inputs, industries, factors, max_errors):
    names = inputs["candidates"]
    if names != sorted(INDUSTRIES) or inputs["train_end"] != "2004-12-31":
        raise ValueError("Unexpected candidate family or training cutoff in the archived parent")
    for stamp, row in zip(months(2000, 2024), inputs["rows"], strict=True):
        actual = dict(zip(names, row["values"], strict=True), date=row["date"], market=row["benchmark"])
        expected = {**industries[stamp], "date": month_end(stamp),
                    "market": factors[stamp]["Mkt-RF"] + factors[stamp]["RF"]}
        check_fields(actual, expected, "source_panel", stamp, max_errors)


def check_handoff(document, periods, max_errors):
    rows = document["inputs"]["rows"]
    for row, target in zip(rows, periods, strict=True):
        expected = {"date": target["date"], "portfolio": target["net_pct"], "benchmark": target["fixed_pct"]}
        check_fields(row, expected, "return_evidence", target["date"], max_errors)
    active = [row["net_pct"] - row["fixed_pct"] for row in periods]
    mean = sum(active) / len(active)
    lags = math.floor(4 * (len(active) / 100) ** (2 / 9))
    # A Bartlett covariance equals a sum of squared overlapping residual sums,
    # padding both ends with zero to give each observed residual equal weight.
    width = lags + 1
    padding = [Decimal(0)] * lags
    residuals = padding + [value - mean for value in active] + padding
    squares = sum(sum(residuals[i:i + width]) ** 2 for i in range(len(residuals) - width + 1))
    se = (squares / width).sqrt() / len(active)
    margin = Decimal(str(NormalDist().inv_cdf(0.975))) * se
    expected = {"paired_observations": len(active), "mean_active_pp": mean, "hac_lags": lags,
                "hac_se_pp": se, "hac_ci_low_pp": mean - margin, "hac_ci_high_pp": mean + margin}
    metrics = document["results"]["uncertainty"]["metrics"]
    check_fields(metrics, expected, "return_evidence", "all", max_errors)
    return metrics


def run(industry_path, market_path):
    from check_installed_journey import http_workspace

    industries, industry_source = read_monthly(industry_path, "industry")
    factors, market_source = read_monthly(market_path, "market")
    sources = {"industry": industry_source, "market": market_source}
    expected = reference(industries, factors)
    max_errors = {}
    body = {"source": "french", "start": "2000-01", "train_end": "2004-12", "end": "2024-12",
            "industry_file": base64.b64encode(industry_path.read_bytes()).decode("ascii"),
            "market_file": base64.b64encode(market_path.read_bytes()).decode("ascii")}
    with tempfile.TemporaryDirectory(prefix="finathink-rolling-public-") as temp:
        folder = Path(temp)
        with http_workspace(folder / "source" / "app.sqlite3") as (_, get, post):
            parent = post(PARENT_API, body)
            selection_ref = parent["study_ref"]
            freeze_ref = parent["results"]["training"]["freeze_ref"]
            check_panel(parent["inputs"], industries, factors, max_errors)
            if parent["provenance"]["files"] != {k: v["csv_sha256"] for k, v in sources.items()}:
                raise ValueError("Archived CSV fingerprints differ from the original ZIP members")
            replay = post(REPLAY_API, {"selection_ref": selection_ref, **SETTINGS})
            ref = replay["study_ref"]
            if replay["parent"] != parent or replay["provenance"]["freeze_ref"] != freeze_ref:
                raise ValueError("Replay does not embed the original frozen selection")
            if replay["provenance"]["selection_ref"] != selection_ref or replay["settings"] != SETTINGS:
                raise ValueError("Unexpected source or replay settings")
            if json.loads(get(REPLAY_API + "?ref=" + ref)) != replay:
                raise ValueError("Reopened replay differs from the study returned by POST")
            compare_results(replay["results"], expected, max_errors)
            full_url = REPLAY_API + "/report?ref=" + ref
            full_report = get(full_url)
            full_html = full_report.decode("utf-8")
            monthly_cells = r"<tr>\s*<td>\s*(\d{4}-\d{2})\s*</td>"
            if re.findall(monthly_cells, full_html) != [r["date"][:7] for r in expected["periods"]]:
                raise ValueError("Full local report is missing expected monthly ledger rows")
            report_url = full_url + "&view=summary"
            report = get(report_url)
            html = report.decode("utf-8")
            if "<html" not in html or "default-src 'none'" not in html or "<script" in html.lower():
                raise ValueError("Expected a standalone HTML summary")
            if any(fold["cutoff"] not in html for fold in expected["folds"]):
                raise ValueError("Public summary is missing annual decisions")
            if re.search(monthly_cells, html):
                raise ValueError("Public summary includes individual monthly rows")

        with http_workspace(folder / "receiver" / "app.sqlite3") as (_, get, post):
            def empty_workspace():
                return all(not json.loads(get(path))["recent"] for path in (PARENT_API, REPLAY_API))

            if not empty_workspace():
                raise ValueError("Receiver must start with empty parent and replay archives")
            check = post(REPLAY_API + "/verify", {"document": replay})
            if not check["matches"] or check["difference_count"] or not empty_workspace():
                raise ValueError("Clean verification failed or wrote into the receiver")
            if post(REPLAY_API + "/restore", {"document": replay}) != replay:
                raise ValueError("Restore changed the self-contained document")
            if json.loads(get(REPLAY_API + "?ref=" + ref)) != replay:
                raise ValueError("Restored study changed on reopening")
            if get(report_url) != report:
                raise ValueError("Summary report bytes changed after restore")
            if get(full_url) != full_report:
                raise ValueError("Full report bytes changed after restore")
            handoff = post("/api/research/return-evidence", {"replay_ref": ref})
            provenance = handoff["provenance"]
            if (provenance["replay_ref"], provenance["selection_ref"], provenance["selection_freeze_ref"]) != (
                ref, selection_ref, freeze_ref
            ):
                raise ValueError("Downstream return evidence lost its source identifiers")
            metrics = check_handoff(handoff, expected["periods"], max_errors)

    decisions = [{key: fold[key] for key in ("cutoff", "winner", "mean_active_pp", "switch")}
                 for fold in expected["folds"]]
    receipt = {
        "schema": "finathink.rolling-selection-public-check.v1", "status": "passed",
        "sources": sources,
        "window": {"start": "2000-01", "first_cutoff": "2004-12", "end": "2024-12",
                   "first_hold": "2005-01", "last_hold": "2024-12", "source_months": 300},
        "settings": SETTINGS, "study_ref": ref, "selection_ref": selection_ref, "freeze_ref": freeze_ref,
        "summary": expected["summary"], "decisions": decisions,
        "independent_comparison": {
            "method": "Original CSV decimals, explicit calendar-year windows, 48-digit Decimal compounding, bisection for equal terminal wealth",
            "source_return_cells_checked": len(parent["inputs"]["rows"]) * (len(INDUSTRIES) + 1),
            "folds_checked": len(decisions), "periods_checked": len(expected["periods"]),
            "absolute_tolerance": TOLERANCE, "max_abs_error": max(max_errors.values()),
            "max_abs_error_by_field": max_errors,
        },
        "clean_replay": {
            "verified": True, "verify_left_archive_empty": True, "restored": True, "reopened": True,
            "checked": check["checked"], "difference_count": check["difference_count"],
            "parent_checked": check["parent_checked"], "replay_checked": check["replay_checked"],
            "restored_pair_count": metrics["paired_observations"],
            "net_minus_fixed_monthly_mean_pp": metrics["mean_active_pp"],
            "net_minus_fixed_hac_lags": metrics["hac_lags"],
            "net_minus_fixed_monthly_hac95_pp": [metrics["hac_ci_low_pp"], metrics["hac_ci_high_pp"]],
            "full_report_byte_identical_after_restore": True,
            "summary_report_byte_identical_after_restore": True,
        },
        "offline_report_sha256": sha256(report).hexdigest(),
    }
    return receipt, report, replay


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--industry", type=Path, required=True)
    parser.add_argument("--market", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="Compact verified JSON receipt")
    parser.add_argument("--report", type=Path, required=True, help="Standalone aggregate HTML report")
    parser.add_argument("--archive", type=Path, help="Optional local study JSON with all source rows")
    args = parser.parse_args()
    receipt, report, archive = run(args.industry, args.market)
    args.report.write_bytes(report)
    args.output.write_text(json.dumps(receipt, default=float, ensure_ascii=False, allow_nan=False, indent=2)
                           + "\n", encoding="utf-8")
    if args.archive:
        args.archive.write_text(json.dumps(archive, ensure_ascii=False, allow_nan=False, indent=2)
                                + "\n", encoding="utf-8")
