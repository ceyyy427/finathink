"""Exercise the public wheels and console tools from workspaces outside the checkout."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
PREVIOUS_VERSION = "0.4.5"
PREVIOUS_SHA256 = "ddcf4c86543cde837c8a97b55ac14ac459a7f374f10ee7e1a7e83b087b7a78d0"
QUESTION = "截至所选日期，价格趋势与历史回撤如何？"
FIXTURE = ROOT / "tests/fixtures/first_report/synthetic_prices.json"
SELECTION_API = "/api/research/strategy-selection"
ROLLING_API = "/api/research/selection-replay"
RETURN_API = "/api/research/return-evidence"
DRAWDOWN_API = "/api/research/drawdown-recovery"
# Depth, peak, trough and recovery calculated independently by Decimal compounding of
# the published v0.4.5 synthetic portfolios, benchmarks and monthly wealth ratios.
EXPECTED_DRAWDOWNS = {
    "return": {
        "portfolio": [34.43774609, "2008-01-31", "2008-11-30", "2011-05-31"],
        "benchmark": [30.47944043, "2002-06-30", "2005-12-31", "2007-02-28"],
        "relative": [43.58471897, "2000-08-31", "2019-07-31", None],
    },
    "rolling": {
        "portfolio": [29.29289410, "2018-08-31", "2019-09-30", None],
        "benchmark": [34.82900352, "2018-08-31", "2019-09-30", None],
        "relative": [0.34092515, "2019-04-30", "2019-06-30", "2019-09-30"],
    },
}
EXPECTED_RETURN_SAMPLE = {
    "paired_observations": 300, "active_mean_pp": -0.10288206,
    "model": "ff5", "train_n": 240, "holdout_n": 60,
    "alpha_pp": -0.13552601, "holdout_rmse_pp": 1.71568882,
    "forecasts": 240, "breaches": 15,
}
ROLLING_SAMPLE_SETTINGS = {"lookback": 60, "holding": 12, "switch_bps": 10}
ROLLING_UPGRADE_SETTINGS = {"lookback": 36, "holding": 6, "switch_bps": 25}
# Independent compounding of the published synthetic monthly panel, rounded to eight places.
EXPECTED_ROLLING_SAMPLE = {
    "fixed": "趋势", "clock": "available_at_cutoff", "status": "complete",
    "folds": 5, "qualified_folds": 5, "expected": 60, "paired": 60, "coverage": 1, "switches": 1,
    "gross_return_pct": 30.75955713, "net_return_pct": 30.62879757,
    "fixed_return_pct": 18.32593785, "benchmark_return_pct": 46.18798081, "break_even_bps": 950.87652117,
}
EXPECTED_ROLLING_UPGRADE = {
    "fixed": "趋势", "clock": "available_at_cutoff", "status": "complete",
    "folds": 8, "qualified_folds": 8, "expected": 48, "paired": 48, "coverage": 1, "switches": 2,
    "gross_return_pct": 24.83767102, "net_return_pct": 24.21426290,
    "fixed_return_pct": 14.67235374, "benchmark_return_pct": 43.60145624, "break_even_bps": 415.78528830,
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def run(args, cwd):
    return subprocess.run(args, cwd=cwd, check=True, timeout=300, text=True,
                          stdout=subprocess.PIPE).stdout.strip()


def install(python, wheel, work):
    run([python, "-I", "-m", "pip", "--disable-pip-version-check", "install", "--upgrade", wheel], work)
    run([python, "-I", "-m", "pip", "check"], work)
    probe = """import json, sys, pathlib, importlib.metadata as m, finahinking
assert pathlib.Path(finahinking.__file__).resolve().is_relative_to(pathlib.Path(sys.prefix).resolve())
assert finahinking.__version__ == m.version('finathink')
print(json.dumps({k: m.version(k) for k in ('finathink', 'numpy', 'pandas')}))
"""
    return json.loads(run([python, "-I", "-c", probe], work))


class ReportAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.external = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        resource = values.get("src")
        if tag == "link" and "stylesheet" in values.get("rel", "").split():
            resource = values.get("href")
        if resource and not resource.startswith(("data:", "#")):
            self.external.append(tag)


class Client:
    def __init__(self, url):
        self.url = url
        self.opener = build_opener(ProxyHandler({}))
        page = self.request("/research/jobs").decode()
        self.token = re.search(r'data-run-csrf[^>]+value="([^"]+)"', page).group(1)

    def request(self, path, payload=None):
        require(path.startswith("/") and not path.startswith("//"), "Expected a local product route")
        data = None if payload is None else json.dumps({**payload, "_csrf": self.token}).encode()
        req = Request(self.url + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with self.opener.open(req, timeout=30) as response:
                return response.read()
        except HTTPError as exc:
            raise RuntimeError(f"{path} returned {exc.code}: {exc.read(600).decode()}") from exc

    def json(self, path, payload=None):
        return json.loads(self.request(path, payload))


@contextmanager
def local_app(python, db):
    db.parent.mkdir(exist_ok=True, parents=True)
    # Start as a normal first-time user without model tokens, proxy settings or editable imports.
    runtime = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL") if k in os.environ}
    runtime["PYTHONUNBUFFERED"] = "1"
    with tempfile.TemporaryFile(mode="w+b") as server_log:
        process = subprocess.Popen([python.with_name("finathink"), "--offline", "--port", "0", "--db", db],
                                   cwd=db.parent, stdout=server_log, stderr=subprocess.STDOUT,
                                   env=runtime, start_new_session=True)
        try:
            deadline = time.monotonic() + 60
            while process.poll() is None and time.monotonic() < deadline:
                log = os.pread(server_log.fileno(), 16384, 0)
                match = re.search(rb"app listening on (http://127\.0\.0\.1:\d+)\s", log)
                if match:
                    break
                time.sleep(.1)
            else:
                raise RuntimeError("App did not start: " + os.pread(server_log.fileno(), 4000, 0).decode())
            yield Client(match.group(1).decode())
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise RuntimeError("App did not shut down after its research completed")


def produce(client, key, *, document=None, first_use=False):
    question = QUESTION
    if first_use:
        guide = client.request("/start").decode()
        require('id="start-sample"' in guide and 'id="start-file"' in guide, "First-use choices missing")
        prompt = re.search(r'<p class="first-question">([^<]+)</p>', guide)
        require(prompt is not None, "Missing first-use research question")
        question = unescape(prompt.group(1))
        require(client.json("/api/research/jobs")["total"] == 0, "Opening the guide submitted a job")
    if document is None:
        endpoint = "/api/research/snapshots/sample" + ("?view=first-report" if first_use else "")
        snap = client.json(endpoint, {"instrument": "AAA"})
        expected_mode = "SAMPLE"
    else:
        snap = client.json("/api/research/snapshots/import-local", {"document": document})
        expected_mode = "CAPTURED"
        require(snap["record_count"] == len(document["records"]), "Imported row count changed")
    require(snap["mode"] == expected_mode, "Wrong input provenance")
    if first_use:
        origin = snap["source"]
        require(len(origin) == 2 and expected_mode in origin[0] and origin[1], "Guide lacks precise source metadata")
        if document is not None:
            require(origin[1] == document["source_declaration"], "Guide lost the supplied declaration")
    inputs = {"snapshot_ref": snap["snapshot_ref"], "instrument": snap["instruments"][0],
              "as_of": snap["as_of"][:10], "model_config_ref": "offline", "question": question}
    readiness = client.json("/api/research/readiness", inputs)
    require(readiness["can_submit"], "Readiness rejected inputs")
    submission = {**inputs, "idempotency_key": "first-report-v1-" + readiness["input_digest"] if first_use else key}
    job = client.json("/api/research/jobs", submission)
    require(client.json("/api/research/jobs", submission)["job_id"] == job["job_id"], "Duplicate first report")
    deadline = time.monotonic() + 90
    while job["status"] not in {"completed", "cancelled", "failed"} and time.monotonic() < deadline:
        time.sleep(.2)
        job = client.json("/api/research/jobs/" + job["job_id"])
    require(job["status"] == "completed" and job["report_status"] == "AVAILABLE", "Missing first report")
    if first_use:
        require(job["job_id"] in client.request("/start?job=" + job["job_id"]).decode(), "Guide lost the report on reload")
    html = client.request(job["report_url"])
    require(snap["snapshot_ref"].encode() in html and b"Content-Security-Policy" in html, "Report lost evidence")
    assets = ReportAssets()
    rendered = html.decode()
    assets.feed(rendered)
    if document is not None:
        require(document["source_declaration"] in unescape(rendered), "Report lost the supplied provenance")
    require(not assets.external, "Offline report requires an external resource")
    return {"job_id": job["job_id"], "snapshot_ref": snap["snapshot_ref"], "mode": snap["mode"],
            "records": snap["record_count"], "report_sha256": digest(html)}


def check_history(client, old, config):
    job = client.json("/api/research/jobs/" + old["job_id"])
    require(job["status"] == "completed" and job["snapshot_ref"] == old["snapshot_ref"], "History changed")
    require(digest(client.request(job["report_url"])) == old["report_sha256"], "Archived report changed")
    require(client.json("/api/data/connections") == config, "Saved connection changed")
    snapshots = client.json("/api/research/snapshots")["snapshots"]
    require(any(s["snapshot_ref"] == old["snapshot_ref"] for s in snapshots), "Archived input missing")
    return old["report_sha256"]


def workspace_hashes(path):
    return {p.relative_to(path).as_posix(): digest(p.read_bytes())
            for p in sorted(path.rglob("*")) if p.is_file()}


def exercise_labs(client):
    """Drive the installed HTTP routes using public synthetic prices only."""
    matrix = client.json("/api/research/capability-matrix")
    routes = sorted({row["href"] for row in matrix["capabilities"]})
    require(matrix["total"] >= 21 and len(matrix["domains"]) >= 7, "Capability inventory is incomplete")
    for route in routes:
        require(b'<main ' in client.request(route), "Capability route did not open its workspace")
    form = client.json("/api/research/data-intake/example")
    preview = client.json("/api/research/data-intake/preview", {"document": form})
    require(preview["frozen"] is False and len(preview["coverage"]) == 2, "Input preview lost coverage")
    frozen = client.json("/api/research/data-intake/freeze", {"document": form, "preview_ref": preview["snapshot_ref"]})
    require(frozen["frozen"] and frozen["mode"] == "CAPTURED", "User data did not freeze")
    sample = client.json("/api/research/screener/sample", {})
    first = client.json("/api/research/screener", sample["inputs"])
    require(len(first["result"]["rows"]) == 6 and sample["record_count"] == 540, "Frozen sample lost assets")
    second = client.json("/api/research/screener", {**sample["inputs"], "weights": {"momentum": 0, "volatility": 1, "liquidity": 0}})
    diff = client.json("/api/research/notebook?ref=" + first["experiment_ref"] + "&compare=" + second["experiment_ref"])
    require(diff["comparable"] and diff["results"]["count"] and diff["inputs"]["count"], "Weight change produced no comparison")
    pair = [r["instrument"] for r in first["result"]["rows"][:2]]
    positions = [{"instrument": asset, "weight_pct": weight, "shock_pct": shock}
                 for asset, weight, shock in zip(pair, (50, 30), (-10, -20))]
    require(b'<form' in client.request("/research/stress?from_screen=" + first["experiment_ref"]
                                       + "&instrument=" + pair[0] + "&instrument=" + pair[1]), "Screen handoff failed")
    stress = client.json("/api/research/stress", {"snapshot_ref": sample["snapshot_ref"], "as_of": sample["as_of"],
                         "holdings": positions, "cash_pct": 20, "loss_budget_pct": 22})
    result = stress["result"]
    require(result["scenario"]["return_pct"] == -11 and result["reverse_stress"]["required_scale"] == 2
            and result["historical"]["status"] == "AVAILABLE", "Portfolio values differ from hand calculation")
    refs = {"screen": first["experiment_ref"], "alternate": second["experiment_ref"], "stress": stress["experiment_ref"]}
    portable = client.request("/research/notebook/export?ref=" + refs["stress"])
    assets = ReportAssets()
    assets.feed(portable.decode())
    require(refs["stress"].encode() in portable and not assets.external, "Notebook export is not self-contained")
    return {"matrix_entries": matrix["total"], "workbench_routes": len(routes), "sample_ref": sample["snapshot_ref"],
            "captured_ref": frozen["snapshot_ref"], "experiment_refs": refs, "screened_assets": 6,
            "scenario_return_pct": result["scenario"]["return_pct"], "reverse_scale": result["reverse_stress"]["required_scale"],
            "historical_intervals": result["coverage"]["return_intervals"], "result_changes": diff["results"]["count"],
            "offline_html_sha256": digest(portable)}


def verify_lab_restore(client, labs):
    hashes = {}
    for kind, ref in labs["experiment_refs"].items():
        result = client.json("/api/research/notebook/replay", {"ref": ref})
        require(result["status"] == "MATCH" and result["archived_sha256"] == result["recomputed_sha256"]
                and result["snapshot_ref"] == labs["sample_ref"] and result["differences"]["count"] == 0,
                "Restored experiment did not reproduce")
        hashes[kind] = result["recomputed_sha256"]
    export = client.request("/research/notebook/export?ref=" + labs["experiment_refs"]["stress"])
    require(digest(export) == labs["offline_html_sha256"], "Restored offline report changed")
    return hashes


def research_case(client, labs):
    """Use installed public routes to create two branches with a shared upstream screen."""
    prefix = "/api/research/"
    source = labs["experiment_refs"]["screen"]
    csv = client.request(prefix + "csv-intake/example").decode()
    form = client.json(prefix + "data-intake/example")
    detected = client.json(prefix + "csv-intake/columns", {"csv": csv})
    draft = {"csv": csv, "mapping": detected["mapping"],
             "metadata": {key: value for key, value in form.items() if key not in {"records", "asset_classes"}}}
    preview = client.json(prefix + "csv-intake/preview", draft)
    frozen = client.json(prefix + "csv-intake/freeze", {**draft, "preview_ref": preview["preview_ref"]})
    require(frozen["frozen"] and frozen["snapshot_ref"] == labs["captured_ref"], "CSV and JSON disagree")
    forward = client.json(prefix + "rank-validation", {"source_ref": source})
    stress = client.json(prefix + "stress", {**client.json(prefix + "stress/sample", {})["inputs"], "source_ref": source})
    benchmark = client.json(prefix + "benchmark", {**client.json(prefix + "benchmark/sample", {})["inputs"],
                            "source_ref": stress["experiment_ref"]})
    diversification = client.json(prefix + "diversification", {**client.json(prefix + "diversification/sample", {})["inputs"],
                                  "source_ref": benchmark["experiment_ref"]})
    ranks = forward["result"]["summary"]
    require((ranks["period_count"], ranks["comparable_periods"], ranks["hits"]) == (6, 4, 3),
            "Unexpected point-in-time validation coverage")
    b, d = benchmark["result"], diversification["result"]
    require(b["coverage"]["return_intervals"] == d["coverage"]["return_intervals"] == 89
            and round(b["summary"]["tracking_error_pct"], 7) == 0.2220929
            and round(d["summary"]["diversification_ratio"], 7) == 1.4376257,
            "Benchmark or diversification disagrees with the fixed portfolio")
    leaves = [forward["experiment_ref"], diversification["experiment_ref"]]
    package = client.json(prefix + "casebook/export", {"refs": leaves, "include_snapshot": True})
    expected = {source, *(row["experiment_ref"] for row in (forward, stress, benchmark, diversification))}
    require({row["experiment_ref"] for row in package["experiments"]} == expected
            and set(package["selected_refs"]) == set(leaves), "Selected research has the wrong ancestors")
    return package, {"package_sha256": package["package_sha256"], "snapshot_ref": labs["sample_ref"],
                     "csv_json_snapshot_ref": frozen["snapshot_ref"], "selected": len(leaves),
                     "rank_windows": ranks["period_count"], "rank_mature_windows": ranks["comparable_periods"],
                     "rank_hits": ranks["hits"], "common_intervals": b["coverage"]["return_intervals"],
                     "tracking_error_pct": b["summary"]["tracking_error_pct"],
                     "diversification_ratio": d["summary"]["diversification_ratio"]}


def reopen_case(client, package):
    prefix = "/api/research/"
    body = {"package": package}
    hashes = {}
    require(not client.json(prefix + "notebook")["experiments"], "Cross-workspace destination was not empty")
    mismatch_package = json.loads(json.dumps(package))
    mismatch_package["package_sha256"] = "0" * 64
    different = client.json(prefix + "casebook/verify", {"package": mismatch_package})
    require(different["status"] == "DIFFERENT", "Changed package digest did not surface")
    verified = client.json(prefix + "casebook/verify", body)
    require(verified["status"] == "MATCH" and verified["package_sha256"] == verified["recomputed_package_sha256"]
            and not client.json(prefix + "notebook")["experiments"], "Independent verification modified the workspace")
    for row in verified["experiments"]:
        require(row["status"] == "MATCH" and row["archived_sha256"] == row["recomputed_sha256"]
                and row["differences"]["count"] == 0, "Independent experiment replay disagrees")
        hashes[row["kind"]] = row["recomputed_sha256"]
    refs = {row["experiment_ref"] for row in verified["experiments"]}
    for _ in range(2):
        restored = client.json(prefix + "casebook/restore", body)
        require(set(restored["restored_refs"]) == refs, "Restore omitted a selected record or ancestor")
    require({row["experiment_ref"] for row in client.json(prefix + "notebook")["experiments"]} == refs,
            "Repeat restore introduced unrelated experiments")
    for row in verified["experiments"]:
        ref = row["experiment_ref"]
        require(client.json(prefix + "notebook/replay", {"ref": ref})["recomputed_sha256"] == hashes[row["kind"]]
                and ref.encode() in client.request("/research/notebook/export?ref=" + ref), "Reopened result changed")
    return hashes


def exercise_research_methods(client):
    methods = client.json("/api/research/method-check")
    require(methods["status"] == "VERIFIED" and methods["workflow"] == "github-maintainer",
            "Installed method dependencies failed integrity verification")
    results = {}
    references = {}
    for lesson in ("momentum", "sma", "event", "holdings", "investor"):
        study = client.json("/api/research/practice", {"lesson": lesson, "source": "sample"})
        reopened = client.json("/api/research/practice?ref=" + study["practice_ref"])
        require(reopened == study and study["source"] == "sample", "Saved exercise changed on reopen")
        results[lesson] = study["result"]["metrics"]
        references[lesson] = study["practice_ref"]
    filing = client.json("/api/research/practice", {"lesson": "holdings", "source": "public"})
    rows = filing["result"]["rows"]
    interview = client.json("/api/research/practice", {"lesson": "investor", "person": "fengliu", "source": "public"})
    public_example = {"balances": [row["quantity"] for row in rows], "change_shares": rows[-1]["delta_shares"],
                      "reports_with_flows": filing["result"]["metrics"]["reported_flows"],
                      "interview_attribution": interview["result"]["rows"][0]["grade"]}
    pitch = client.json("/api/research/pitch", {"practice_ref": study["practice_ref"], "user_instrument": "EQ-A"})
    observed = client.json("/api/research/pitch/observe", {"pitch_ref": pitch["pitch_ref"]})
    loaded = client.json("/api/research/pitch?ref=" + pitch["pitch_ref"])
    require(loaded == pitch and pitch["observation"] == observed, "Reopened pitch or observation changed")
    require(pitch["practice"]["practice_ref"] == study["practice_ref"] and pitch["paper_only"],
            "Research exercise did not reach the paper decision")
    summary = {"methods_ref": methods["manifest_ref"], "files_checked": len(methods["files"]),
            "lessons": results, "public_facts": public_example, "clock": pitch["clock"], "validation": pitch["validation"]["status"],
            "pools": {pool["origin"]: [r["instrument"] for r in pool["members"]] for pool in pitch["pools"]},
            "horizons": observed["horizons"], "pending": sum(r["status"] == "not_matured" for r in observed["rows"]),
            "observed": sum(r["status"] == "observed" for r in observed["rows"])}
    return summary, references, pitch


def exercise_selection(client):
    item = client.json(SELECTION_API, {"source": "sample"})
    train, held = item["results"]["training"], item["results"]["holdout"]
    require((train["selected"], train["periods"], train["reality_check_p"], held["periods"]) ==
            ("趋势", 96, .087, 24), "Installed strategy selection differs from the frozen example")
    extra = "日期,基准,均衡,趋势,防守\n2020-01,1,0,2,3"
    later = client.json(SELECTION_API + "/extend", {"study_ref": item["study_ref"], "csv": extra})
    require(later["results"]["training"] == train and later["results"]["holdout"]["periods"] == 25,
            "Appending a new observation changed the in-sample selection")
    return later, {"freeze_ref": train["freeze_ref"], "winner": train["selected"], "family_p": train["reality_check_p"],
                   "training_periods": train["periods"], "holdout_periods": later["results"]["holdout"]["periods"]}


def verify_archived_selection(client, historical):
    ref = historical["study_ref"]
    saved = client.json(SELECTION_API + "?ref=" + ref)
    require(saved == historical, "The candidate study written by the previous wheel changed")
    verified = client.json(SELECTION_API + "/verify", {"document": saved})
    require(verified["matches"] is True and verified["study_ref"] == ref, "Historical candidate selection did not reproduce")
    return ref


def rolling_metrics(study):
    values = study["results"]["summary"]
    return {k: round(values[k], 8) if isinstance(values[k], float) else values[k] for k in EXPECTED_ROLLING_SAMPLE}


def rolling_report_hash(client, study):
    report = client.request(ROLLING_API + "/report?ref=" + study["study_ref"])
    assets = ReportAssets()
    assets.feed(report.decode())
    require(study["study_ref"].encode() in report and not assets.external, "Rolling replay report lost its offline evidence")
    return digest(report)


def restore_rolling(client, study):
    require(not client.json(ROLLING_API)["recent"], "Rolling archive must start empty for independent replay")
    previous_parents = client.json(SELECTION_API)["recent"]
    body = {"document": study}
    ref = study["study_ref"]
    verified = client.json(ROLLING_API + "/verify", body)
    require(verified["matches"] is True and verified["study_ref"] == ref and verified["difference_count"] == 0
            and verified["parent_checked"] > 0 and verified["replay_checked"] > 0, "Portable rolling results did not reproduce")
    require(not client.json(ROLLING_API)["recent"] and client.json(SELECTION_API)["recent"] == previous_parents,
            "Read-only rolling verification modified the destination archives")
    require(client.json(ROLLING_API + "/restore", body) == study and client.json(ROLLING_API + "?ref=" + ref) == study,
            "Restored rolling selection replay differs from the exported document")
    returns = client.json(RETURN_API, {"replay_ref": ref})
    p = returns["provenance"]
    require((p["replay_ref"], p["selection_ref"], p["selection_freeze_ref"]) ==
            (ref, study["provenance"]["selection_ref"], study["provenance"]["freeze_ref"]),
            "Downstream return evidence lost the restored rolling study's source")
    expected = [(row["date"], row["net_pct"], row["fixed_pct"]) for row in study["results"]["periods"]]
    observed = [(row["date"], row["portfolio"], row["benchmark"]) for row in returns["inputs"]["rows"]]
    paired = returns["results"]["uncertainty"]["metrics"]["paired_observations"]
    require(observed == expected and paired == study["results"]["summary"]["paired"],
            "Downstream returns differ from the net rolling and fixed study paths")
    extra = "日期,基准,均衡,趋势,防守,可用时间\n2020-01,1,0,2,3,2020-01-31T22:00:00Z"
    extended = client.json(ROLLING_API + "/extend", {"replay_ref": ref, "csv": extra})
    added = extended["results"]
    require(extended["settings"] == study["settings"] and extended["study_ref"] != ref
            and extended["provenance"]["freeze_ref"] == study["provenance"]["freeze_ref"]
            and added["folds"][:-1] == study["results"]["folds"] and added["periods"][:-1] == study["results"]["periods"]
            and added["summary"]["paired"] == paired + 1 and client.json(ROLLING_API + "?ref=" + ref) == study,
            "Appending the next available month changed a past decision or its archived returns")
    return {"study_ref": ref, "verified": True, "verify_left_archive_empty": True, "restored_and_reopened": True,
            "parent_values_checked": verified["parent_checked"], "rolling_values_checked": verified["replay_checked"],
            "handoff_paired": paired, "paired_after_append": added["summary"]["paired"],
            "offline_report_sha256": rolling_report_hash(client, study)}


def exercise_return_evidence(client):
    study = client.json(RETURN_API, {"source": "sample"})
    results = study["results"]
    require(set(results) == {"uncertainty", "attribution", "tail"}
            and all(method["status"] == "ok" for method in results.values()),
            "Installed return evidence did not compute all three methods")
    paired, attr, tail = (results[k]["metrics"] for k in ("uncertainty", "attribution", "tail"))
    measured = {
        "paired_observations": paired["paired_observations"], "active_mean_pp": round(paired["mean_active_pp"], 8),
        "model": results["attribution"]["model"], "train_n": attr["train_n"], "holdout_n": attr["holdout_n"],
        "alpha_pp": round(attr["alpha_pp"], 8), "holdout_rmse_pp": round(attr["holdout_rmse_pp"], 8),
        "forecasts": tail["forecast_count"], "breaches": tail["breach_count"],
    }
    require(measured == EXPECTED_RETURN_SAMPLE, "Installed return evidence differs from the fixed sample")
    require(client.json(RETURN_API + "?ref=" + study["study_ref"]) == study,
            "Reopened return study differs from the saved one")
    return study, {**measured, "study_ref": study["study_ref"], "input_ref": study["provenance"]["input_ref"]}


def verify_return_evidence(client, study):
    verification = client.json(RETURN_API + "/verify", {"document": study})
    require(verification["matches"] is True, "Portable return evidence did not reproduce")
    return True


def check_drawdown(client, kind, source_ref):
    key = "return_ref" if kind == "return" else "replay_ref"
    query = f"?{key}={source_ref}"
    document = client.json(DRAWDOWN_API + query)
    require(document["source"]["ref"] == source_ref and document["source"]["kind"] == kind,
            "Drawdown report used the wrong parent archive")
    periods = 300 if kind == "return" else 60
    tracks = document["tracks"]
    worst = {}
    for label in EXPECTED_DRAWDOWNS[kind]:
        path = tracks[label]
        require(len(path["points"]) == periods and path["summary"]["valid"] == periods,
                "Drawdown calculation lost an observation")
        e = path["worst"]
        worst[label] = [round(e["depth_pct"], 8), e["peak"], e["trough"], e["recovered"]]
    require(worst == EXPECTED_DRAWDOWNS[kind], "Installed drawdowns differ from the independent reference")
    verified = client.json(DRAWDOWN_API + "/verify", {"document": document})
    require(verified["matches"] is True and verified["difference_count"] == 0 and verified["checked"] >= periods * 3,
            "Drawdown results did not reproduce from the archived observations")
    report = client.request(DRAWDOWN_API + "/report" + query)
    assets = ReportAssets()
    assets.feed(report.decode())
    require(not assets.external and document["study_ref"].encode() in report,
            "Offline drawdown report lost the study fingerprint or requires external assets")
    return {"source_ref": source_ref, "study_ref": document["study_ref"], "periods": periods, "worst": worst,
            "verified_fields": verified["checked"], "offline_sha256": digest(report)}


def check(wheel, previous, work, return_example=None, selection_example=None, rolling_example=None):
    require(digest(previous.read_bytes()) == PREVIOUS_SHA256, f"Prior wheel differs from the published v{PREVIOUS_VERSION} asset")
    work = work.resolve()
    env = work / "fresh-environment"
    old_env = work / "upgrade-environment"
    for venv in (env, old_env):
        run([sys.executable, "-I", "-m", "venv", venv], work)
    python = env / "bin/python"
    old_python = old_env / "bin/python"
    print("Installing candidate and published baseline in fresh environments", flush=True)
    candidate = install(python, wheel, work)
    previous_deps = install(old_python, previous, work)
    require(previous_deps["finathink"] == PREVIOUS_VERSION, "Wrong previous version")
    require(candidate["finathink"] != PREVIOUS_VERSION, "Candidate must differ from baseline")
    document = json.loads(FIXTURE.read_text(encoding="utf-8"))
    journeys = {}
    for kind, source in [("offline_sample", None), ("supplied_file", document)]:
        print(f"Producing first report: {kind}", flush=True)
        with local_app(python, work / kind / "app.sqlite3") as app:
            journeys[kind] = produce(app, kind, document=source, first_use=True)
    require(journeys["offline_sample"]["snapshot_ref"] != journeys["supplied_file"]["snapshot_ref"],
            "Two routes reused the same inputs")

    old_db = work / "old workspace" / "private.db"
    print("Creating historical report and connection with the previous wheel", flush=True)
    with local_app(old_python, old_db) as app:
        app.json("/api/data/connections", {"connection_id": "journey-feed", "display_name": "Install trial",
                 "base_url": "https://example.test/prices", "auth_mode": "no_auth",
                 "field_mapping": {"instrument": "ticker", "timestamp": "time", "close": "price"}})
        connection = app.json("/api/data/connections")
        require(len(connection["connections"]) == 1, "Prior version did not persist a connection")
        old = produce(app, "archive-on-prior-wheel")
        historical_returns, _ = exercise_return_evidence(app)
        historical_selection = app.json(SELECTION_API, {"source": "sample", "train_end": "2015-12"})
        historical_training = historical_selection["results"]["training"]
        require(historical_training["periods"] == 72 and historical_selection["results"]["holdout"]["periods"] == 48,
                "Previous wheel did not freeze the historical candidate selection at the supplied date")
        old_selection_ref = verify_archived_selection(app, historical_selection)
        historical_rolling = app.json(ROLLING_API, {"source": "sample"})
        require(rolling_metrics(historical_rolling) == EXPECTED_ROLLING_SAMPLE, "Previous wheel rolling baseline changed")
        prior_labs = exercise_labs(app)
        prior_hashes = verify_lab_restore(app, prior_labs)
    legacy = work / "previous-format.zip"
    run([old_python.with_name("finathink-state"), "backup", "--db", old_db, "--output", legacy], work)
    original = workspace_hashes(old_db.parent)
    require(install(old_python, wheel, work) == candidate, "In-place wheel upgrade differs from clean install")
    state = old_python.with_name("finathink-state")
    upgraded = work / "new workspace"
    rollback = work / "rollback.zip"
    print("Upgrading the historical workspace", flush=True)
    result = json.loads(run([state, "upgrade", "--db", old_db, "--backup", rollback, "--to", upgraded, "--json"], work))
    require(result["status"] == "upgraded" and Path(result["db"]) == upgraded / "app.sqlite3", "Wrong upgrade result")
    with local_app(old_python, upgraded / "app.sqlite3") as app:
        upgraded_report = check_history(app, old, connection)
        prior_study = app.json(RETURN_API + "?ref=" + historical_returns["study_ref"])
        require(prior_study == historical_returns and verify_return_evidence(app, prior_study),
                "The previous public wheel's return evidence changed during upgrade")
        drawdown = {"previous_wheel": {
            "return": check_drawdown(app, "return", historical_returns["study_ref"]),
            "rolling": check_drawdown(app, "rolling", historical_rolling["study_ref"]),
        }, "restores": {}, "transported": {}}
        upgraded_selection_ref = verify_archived_selection(app, historical_selection)
        rolling = app.json(ROLLING_API, {"selection_ref": old_selection_ref, **ROLLING_UPGRADE_SETTINGS})
        require(rolling["parent"] == historical_selection and rolling["provenance"]["selection_ref"] == old_selection_ref
                and rolling["settings"] == ROLLING_UPGRADE_SETTINGS, "Rolling replay lost its previous-wheel parent or settings")
        measured = rolling_metrics(rolling)
        require(measured == EXPECTED_ROLLING_UPGRADE, "Archived candidate rolling replay differs from the fixed reference")
        rolling_receipt = {"study_ref": rolling["study_ref"], "selection_ref": old_selection_ref,
                           "settings": rolling["settings"], "summary": measured, "offline_report_sha256": rolling_report_hash(app, rolling)}
        after_upgrade = produce(app, "first-after-upgrade", document=document)
        require(verify_lab_restore(app, prior_labs) == prior_hashes, "Prior-wheel experiments changed on upgrade")
        labs = exercise_labs(app)
        package, case = research_case(app, labs)
        methods, lesson_refs, saved_pitch = exercise_research_methods(app)
        return_study, return_receipt = exercise_return_evidence(app)
        selection, selection_receipt = exercise_selection(app)
    with local_app(python, work / "independent-case" / "app.sqlite3") as app:
        case["results"] = reopen_case(app, package)
        rolling_receipt["independent_replay"] = restore_rolling(app, rolling)
        require(rolling_receipt["independent_replay"]["offline_report_sha256"] == rolling_receipt["offline_report_sha256"],
                "Independent rolling restore changed its offline report")
        require(app.json(SELECTION_API + "/restore", {"document": selection}) == selection,
                "Clean installation failed to recompute and restore selection")
        linked = app.json(RETURN_API, {"selection_ref": selection["study_ref"]})
        selection_receipt["handoff_periods"] = linked["results"]["uncertainty"]["metrics"]["paired_observations"]
        require(selection_receipt["handoff_periods"] == 25, "Selected holdout bridge lost source observations")
        return_receipt["independent_replay"] = verify_return_evidence(app, return_study)
        if selection_example is not None:
            encoded = selection_example.read_bytes()
            transported_selection = json.loads(encoded)
            require(transported_selection["results"]["training"]["freeze_ref"] == selection_receipt["freeze_ref"]
                    and app.json(SELECTION_API + "/restore", {"document": transported_selection}) == transported_selection,
                    "The build-host candidate comparison did not reproduce on this installation")
            selection_receipt.update(transported_ref=transported_selection["study_ref"], transported_sha256=digest(encoded))
        if return_example is not None:
            exported_bytes = return_example.read_bytes()
            transported = json.loads(exported_bytes)
            require(transported["provenance"]["input_ref"] == return_receipt["input_ref"],
                    "Build-host example differs from the installed sample inputs")
            require(app.json(RETURN_API + "/restore", {"document": transported}) == transported,
                    "Original Linux return panel did not restore")
            drawdown["transported"]["return"] = check_drawdown(app, "return", transported["study_ref"])
            return_receipt.update(transported_ref=transported["study_ref"], transported_sha256=digest(exported_bytes),
                                  transported_replay=verify_return_evidence(app, transported))
    if rolling_example is not None:
        payload = rolling_example.read_bytes()
        transported = json.loads(payload)
        require(transported["parent"]["provenance"]["source"] == "sample" and transported["settings"] == ROLLING_SAMPLE_SETTINGS
                and rolling_metrics(transported) == EXPECTED_ROLLING_SAMPLE, "Build-host rolling example differs from the fixed sample")
        with local_app(python, work / "independent-rolling-example" / "app.sqlite3") as app:
            rolling_receipt["transported"] = {**restore_rolling(app, transported), "sha256": digest(payload)}
            drawdown["transported"]["rolling"] = check_drawdown(app, "rolling", transported["study_ref"])
    current = work / "after-upgrade.zip"
    run([state, "backup", "--db", upgraded / "app.sqlite3", "--output", current], work)

    restores = {}
    historical_selection_restores = {}
    for name, archive in [("previous_format", legacy), ("rollback", rollback), ("current", current)]:
        print(f"Verifying and reopening backup: {name}", flush=True)
        inspection = json.loads(run([state, "verify", "--archive", archive, "--json"], work))
        require(inspection["status"] == "verified" and inspection["file_count"] > 1, "Archive not verified")
        target = work / ("restore " + name)
        run([state, "restore", "--archive", archive, "--to", target], work)
        with local_app(python, target / "app.sqlite3") as app:
            restored_paths = {kind: check_drawdown(app, kind, original_path["source_ref"])
                              for kind, original_path in drawdown["previous_wheel"].items()}
            require(restored_paths == drawdown["previous_wheel"], "Restored drawdown report or its observed path changed")
            drawdown["restores"][name] = {kind: path["offline_sha256"] for kind, path in restored_paths.items()}
            restores[name] = check_history(app, old, connection)
            historical_selection_restores[name] = verify_archived_selection(app, historical_selection)
            require(verify_lab_restore(app, prior_labs) == prior_hashes, "Prior-wheel experiments changed on restore")
            if name == "current":
                check_history(app, after_upgrade, connection)
                after_restore = produce(app, "first-after-restore")
                labs["restored_results"] = verify_lab_restore(app, labs)
                for lesson, reference in lesson_refs.items():
                    practice = app.json("/api/research/practice?ref=" + reference)
                    require(practice["result"]["metrics"] == methods["lessons"][lesson]
                            and practice["practice_ref"] == reference, "Restored exercise evidence changed")
                require(app.json("/api/research/pitch?ref=" + saved_pitch["pitch_ref"]) == saved_pitch,
                        "Restored pitch, membership or latest observation changed")
                methods["restored_lessons"] = sorted(lesson_refs)
                methods["restored_pitch"] = True
                saved_selection = app.json(SELECTION_API + "?ref=" + selection["study_ref"])
                require(saved_selection == selection, "Candidate selection changed after workspace restore")
                selection_receipt["restored"] = app.json(SELECTION_API + "/verify", {"document": saved_selection})["matches"]
                require(selection_receipt["restored"], "Restored strategy selection no longer reproduces")
                saved_rolling = app.json(ROLLING_API + "?ref=" + rolling["study_ref"])
                require(saved_rolling == rolling and app.json(ROLLING_API + "/verify", {"document": saved_rolling})["matches"] is True,
                        "Rolling selection could not be reopened and reproduced after workspace restoration")
                rolling_receipt["backup_report_sha256"] = rolling_report_hash(app, saved_rolling)
                require(rolling_receipt["backup_report_sha256"] == rolling_receipt["offline_report_sha256"],
                        "The restored workspace's rolling report changed")
                restored = app.json(RETURN_API + "?ref=" + return_study["study_ref"])
                require(restored == return_study, "Restored return inputs or results changed")
                return_receipt["restored_replay"] = verify_return_evidence(app, restored)
    require(workspace_hashes(old_db.parent) == original, "Original workspace changed during upgrade or restore")
    benchmark = json.loads(run([python, "-I", ROOT / "scripts/benchmark_quant_knowledge.py", "--max-p95-ms", "750"], work))
    return {"schema": "finathink.install-acceptance.v1", "evidence_kind": "automated_public_synthetic",
            "platform": platform.system(), "architecture": platform.machine(), "python": platform.python_version(),
            "candidate": {**candidate, "wheel_sha256": digest(wheel.read_bytes())},
            "previous": {**previous_deps, "wheel_sha256": PREVIOUS_SHA256}, "first_reports": journeys,
            "upgrade": {"original_unchanged": True, "prior_report_sha256": old["report_sha256"],
                        "upgraded_report_sha256": upgraded_report, "restored_report_sha256": restores,
                        "prior_selection_ref": old_selection_ref, "upgraded_selection_ref": upgraded_selection_ref,
                        "prior_selection_freeze_ref": historical_training["freeze_ref"], "restored_selection_refs": historical_selection_restores,
                        "saved_connection_verified": True, "after_upgrade": after_upgrade, "after_restore": after_restore},
            "research_labs": labs, "prior_lab_results": prior_hashes, "research_case": case,
            "research_methods": methods, "return_evidence": return_receipt, "strategy_selection": selection_receipt,
            "rolling_selection": rolling_receipt, "drawdown_recovery": drawdown, "search_benchmark": benchmark}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", required=True, type=Path)
    parser.add_argument("--previous-wheel", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--selection-example", type=Path, help="restore the exact selection exported on the build host")
    parser.add_argument("--rolling-example", type=Path, help="independently replay and restore the rolling study exported on the build host")
    parser.add_argument("--return-example", type=Path, help="verify the original study exported on the build host")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="finathink-installed-") as directory:
        result = check(args.wheel.resolve(), args.previous_wheel.resolve(), Path(directory), args.return_example,
                       args.selection_example, args.rolling_example)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{result['platform']}: {result['previous']['finathink']} → {result['candidate']['finathink']}, "
          "two first reports, upgrade and three restores verified")


if __name__ == "__main__":
    main()
