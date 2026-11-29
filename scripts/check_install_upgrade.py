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
PREVIOUS_VERSION = "0.2.8"
PREVIOUS_SHA256 = "dc33cb2372f3e7bca9d5217e5dd31fceb046b974f1d8eb8857a1405944bdab21"
QUESTION = "截至所选日期，价格趋势与历史回撤如何？"
FIXTURE = ROOT / "tests/fixtures/first_report/synthetic_prices.json"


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


def check(wheel, previous, work):
    require(digest(previous.read_bytes()) == PREVIOUS_SHA256, "Prior wheel differs from the published v0.2.8 asset")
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
        after_upgrade = produce(app, "first-after-upgrade", document=document)
    current = work / "after-upgrade.zip"
    run([state, "backup", "--db", upgraded / "app.sqlite3", "--output", current], work)

    restores = {}
    for name, archive in [("previous_format", legacy), ("rollback", rollback), ("current", current)]:
        print(f"Verifying and reopening backup: {name}", flush=True)
        inspection = json.loads(run([state, "verify", "--archive", archive, "--json"], work))
        require(inspection["status"] == "verified" and inspection["file_count"] > 1, "Archive not verified")
        target = work / ("restore " + name)
        run([state, "restore", "--archive", archive, "--to", target], work)
        with local_app(python, target / "app.sqlite3") as app:
            restores[name] = check_history(app, old, connection)
            if name == "current":
                check_history(app, after_upgrade, connection)
                after_restore = produce(app, "first-after-restore")
    require(workspace_hashes(old_db.parent) == original, "Original workspace changed during upgrade or restore")
    benchmark = json.loads(run([python, "-I", ROOT / "scripts/benchmark_quant_knowledge.py", "--max-p95-ms", "750"], work))
    return {"schema": "finathink.install-acceptance.v1", "evidence_kind": "automated_public_synthetic",
            "platform": platform.system(), "architecture": platform.machine(), "python": platform.python_version(),
            "candidate": {**candidate, "wheel_sha256": digest(wheel.read_bytes())},
            "previous": {**previous_deps, "wheel_sha256": PREVIOUS_SHA256}, "first_reports": journeys,
            "upgrade": {"original_unchanged": True, "prior_report_sha256": old["report_sha256"],
                        "upgraded_report_sha256": upgraded_report, "restored_report_sha256": restores,
                        "saved_connection_verified": True, "after_upgrade": after_upgrade, "after_restore": after_restore},
            "search_benchmark": benchmark}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", required=True, type=Path)
    parser.add_argument("--previous-wheel", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="finathink-installed-") as directory:
        result = check(args.wheel.resolve(), args.previous_wheel.resolve(), Path(directory))
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{result['platform']}: {result['previous']['finathink']} → {result['candidate']['finathink']}, "
          "two first reports, upgrade and three restores verified")


if __name__ == "__main__":
    main()
