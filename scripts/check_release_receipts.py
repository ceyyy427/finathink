"""Match the two platform receipts and browser results to the wheel being published."""

import hashlib
import json
import math
import struct
import sys
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from check_install_upgrade import (
    EXPECTED_DRAWDOWNS,
    EXPECTED_RETURN_SAMPLE,
    EXPECTED_ROLLING_SAMPLE,
    EXPECTED_ROLLING_UPGRADE,
    PREVIOUS_SHA256,
    PREVIOUS_VERSION,
    ROLLING_SAMPLE_SETTINGS,
    ROLLING_UPGRADE_SETTINGS,
    rolling_metrics,
)


def check_public_rolling(directory):
    receipt = json.loads((directory / "finathink-rolling-selection-public.json").read_bytes())
    report = (directory / "finathink-rolling-selection-report.html").read_bytes()
    if (receipt.get("schema") != "finathink.rolling-selection-public-check.v1" or receipt.get("status") != "passed"
            or receipt["offline_report_sha256"] != hashlib.sha256(report).hexdigest()
            or receipt["study_ref"].encode() not in report or receipt["settings"] != ROLLING_SAMPLE_SETTINGS):
        raise ValueError("Public rolling report and receipt differ in scope, study or settings")
    if b"<script" in report.lower() or "逐月持有与收益".encode() in report:
        raise ValueError("Public rolling report includes scripts or the individual monthly ledger")
    source_hashes = {"industry": "cee051709825e60cc38f2aff01c2dec52265aa7ea4a1fefa023a2c8114a5166e",
                     "market": "b03d39e4bb253dda0f14893db3b78e64b40b8d6549a0fc0fd4111dae84c98618"}
    if any(receipt["sources"][k]["zip_sha256"] != sha for k, sha in source_hashes.items()):
        raise ValueError("Public rolling study uses a different French data vintage")
    summary = receipt["summary"]
    totals = {"gross_return_pct": 756.8320607775743, "net_return_pct": 750.0013476663904,
              "fixed_return_pct": 289.7403117995310, "benchmark_return_pct": 635.9577640823447,
              "break_even_bps": 937.7726695087959}
    if ((summary["fixed"], summary["clock"], summary["folds"], summary["switches"], summary["paired"]) !=
            ("Enrgy", "retrospective", 20, 8, 240) or len(receipt["decisions"]) != 20
            or any(not math.isclose(summary[key], value, abs_tol=1e-9, rel_tol=0) for key, value in totals.items())):
        raise ValueError("Public rolling selections, costs or compounded results have changed")
    reference = receipt["independent_comparison"]
    clean = receipt["clean_replay"]
    restore_checks = ("verified", "verify_left_archive_empty", "restored", "reopened",
                      "full_report_byte_identical_after_restore", "summary_report_byte_identical_after_restore")
    if ((reference["source_return_cells_checked"], reference["folds_checked"], reference["periods_checked"]) != (3300, 20, 240)
            or not 0 <= reference["max_abs_error"] <= reference["absolute_tolerance"] <= 1e-9
            or clean["difference_count"] != 0 or clean["restored_pair_count"] != 240
            or not all(clean.get(k) is True for k in restore_checks)):
        raise ValueError("Public rolling study lacks complete independent arithmetic and clean restoration")
    if ({"parent", "inputs", "periods", "rows"} & receipt.keys()
            or any(set(d) != {"cutoff", "winner", "mean_active_pp", "switch"} for d in receipt["decisions"])):
        raise ValueError("The public rolling receipt includes source rows outside its aggregate scope")


def check_rolling_install(receipt, sample, sample_sha):
    upgrade = receipt["upgrade"]
    previous_ref = upgrade["prior_selection_ref"]
    if (len(previous_ref) != 64 or len(upgrade["prior_selection_freeze_ref"]) != 64
            or upgrade["upgraded_selection_ref"] != previous_ref
            or upgrade["restored_selection_refs"] != dict.fromkeys(("previous_format", "rollback", "current"), previous_ref)):
        raise ValueError("The previous wheel's candidate study did not reproduce through upgrade and restoration")
    rolling = receipt["rolling_selection"]
    local_report = rolling["offline_report_sha256"]
    if (rolling["selection_ref"] != previous_ref or rolling["settings"] != ROLLING_UPGRADE_SETTINGS
            or rolling["summary"] != EXPECTED_ROLLING_UPGRADE or len(local_report) != 64
            or rolling["backup_report_sha256"] != local_report):
        raise ValueError("Rolling replay from the upgraded candidate or its restored report differs")
    local, transported = rolling["independent_replay"], rolling["transported"]
    if (local["study_ref"] != rolling["study_ref"] or local["offline_report_sha256"] != local_report
            or transported["study_ref"] != sample["study_ref"] or transported["sha256"] != sample_sha
            or (local["handoff_paired"], local["paired_after_append"]) != (48, 49)
            or (transported["handoff_paired"], transported["paired_after_append"]) != (60, 61)
            or len(transported["offline_report_sha256"]) != 64
            or any(proof["parent_values_checked"] <= 0 or proof["rolling_values_checked"] <= 0 for proof in (local, transported))
            or any(proof.get(key) is not True for proof in (local, transported)
                   for key in ("verified", "verify_left_archive_empty", "restored_and_reopened"))):
        raise ValueError("Installed wheel did not independently verify and restore both rolling documents")
    return upgrade["prior_selection_freeze_ref"], rolling["summary"], transported


def check_public_drawdown(directory):
    receipt = json.loads((directory / "finathink-drawdown-public.json").read_bytes())
    report = (directory / "finathink-drawdown-report.html").read_bytes()
    upstream = json.loads((directory / "finathink-rolling-selection-public.json").read_bytes())
    if (receipt.get("schema") != "finathink.drawdown-public-check.v1" or receipt.get("status") != "passed"
            or receipt["source_ref"] != upstream["study_ref"] or receipt["sources"] != upstream["sources"]
            or len(receipt["study_ref"]) != 64
            or receipt["offline_report_sha256"] != hashlib.sha256(report).hexdigest()
            or receipt["study_ref"].encode() not in report):
        raise ValueError("Public drawdown report differs from the checked study or source")
    if b"<script" in report.lower() or b"<svg" in report.lower() or "逐期回撤读数".encode() in report:
        raise ValueError("Published drawdown summary includes executable content or point-by-point paths")
    reference = {
        "portfolio": [57.73504998, "2021-11-30", "2022-12-31", "2024-12-31"],
        "benchmark": [64.74297878, "2014-06-30", "2020-03-31", "2022-03-31"],
        "relative": [79.73839096, "2020-10-31", "2022-12-31", None],
    }
    for kind, expected in reference.items():
        track = receipt["tracks"][kind]
        worst = track["worst"]
        if (set(track) != {"worst", "summary"} or track["summary"]["valid"] != 240
                or [round(worst["depth_pct"], 8), worst["peak"], worst["trough"], worst["recovered"]] != expected):
            raise ValueError("Public drawdown summary differs from the independently compounded ten-industry history")
    clean = receipt["clean_replay"]
    if (receipt["observations"] != 240 or receipt["checked_points"] != 720
            or not 0 <= receipt["max_abs_error_pp"] <= 1e-8
            or set(receipt["tracks"]) != {"portfolio", "benchmark", "relative"}
            or clean["verified"] is not True or clean["checked"] < 720 or clean["difference_count"] != 0
            or clean["report_identical"] is not True):
        raise ValueError("Public drawdown paths lack independent observation and restore checks")


def check_drawdown_install(receipt, return_ref, rolling_ref):
    evidence = receipt["drawdown_recovery"]
    shared = {}
    for group in ("previous_wheel", "transported"):
        for kind, n in (("return", 300), ("rolling", 60)):
            path = evidence[group][kind]
            if (path["worst"] != EXPECTED_DRAWDOWNS[kind] or path["periods"] != n
                    or path["verified_fields"] < n * 3
                    or any(len(path[k]) != 64 for k in ("study_ref", "source_ref", "offline_sha256"))):
                raise ValueError("Drawdown periods, depth or recovery dates differ from the reference")
            if group == "transported":
                if path["source_ref"] != (return_ref if kind == "return" else rolling_ref):
                    raise ValueError("Cross-host drawdown verification used a different build-host export")
                shared[kind] = path
    originals = {kind: path["offline_sha256"] for kind, path in evidence["previous_wheel"].items()}
    if evidence["restores"] != dict.fromkeys(("previous_format", "rollback", "current"), originals):
        raise ValueError("An upgraded or restored drawdown report changed")
    return shared


def check(directory):
    wheel, = directory.glob("finathink-*.whl")
    sha = hashlib.sha256(wheel.read_bytes()).hexdigest()
    return_file = (directory / "finathink-return-evidence-example.json").read_bytes()
    return_sha = hashlib.sha256(return_file).hexdigest()
    return_study = json.loads(return_file)
    selection_example = (directory / "finathink-strategy-selection-example.json").read_bytes()
    sample = json.loads(selection_example)
    if sample["provenance"]["source"] != "sample" or sample["results"]["training"]["selected"] != "趋势":
        raise ValueError("Expected the build-host synthetic candidate selection")
    selection_sha = hashlib.sha256(selection_example).hexdigest()
    rolling_file = (directory / "finathink-rolling-selection-example.json").read_bytes()
    rolling_sample = json.loads(rolling_file)
    if (rolling_sample["parent"]["provenance"]["source"] != "sample"
            or rolling_sample["provenance"]["selection_ref"] != rolling_sample["parent"]["study_ref"]
            or rolling_sample["settings"] != ROLLING_SAMPLE_SETTINGS or rolling_metrics(rolling_sample) != EXPECTED_ROLLING_SAMPLE):
        raise ValueError("Expected the synthetic rolling example produced by the build-host wheel")
    rolling_sha = hashlib.sha256(rolling_file).hexdigest()
    check_public_rolling(directory)
    check_public_drawdown(directory)
    selection_public = json.loads((directory / "finathink-strategy-selection-public.json").read_text(encoding="utf-8"))
    report_hash = hashlib.sha256((directory / "finathink-strategy-selection-report.html").read_bytes()).hexdigest()
    if (selection_public.get("offline_report_sha256") != report_hash or selection_public.get("status") != "passed" or not selection_public["clean_verification"]["matches"]
            or not selection_public["restored_and_handed_off"] or len(selection_public["ranking"]) != 10):
        raise ValueError("Public strategy selection lacks independent verification or its ten-candidate family")
    model_path = directory / "finathink-model-access-receipts.json"
    model = json.loads(model_path.read_text(encoding="utf-8"))
    if (model.get("data") != "PUBLIC_SYNTHETIC" or model.get("schema_version") != "model-access-check.v1"
            or model.get("finathink_version") != wheel.name.split("-")[1]):
        raise ValueError("Published model evidence has the wrong scope or version")
    cases = {(r["channel"], r["task"]): r for r in model["receipts"]}
    for channel, task in (("local-openai", "price-direction"), ("local-deepseek", "price-direction"),
                          ("local-openai", "window-explanation")):
        row = cases[channel, task]
        if (row["status"] != "MATCHED" or row["http_status"] != 200 or not row["inference_completed"]
                or not row["inference_post_dispatched"] or row["official_account_verified"]
                or not row["on_disk_weights"]["sha256_verified"] or len(row["weight_sha256"]) != 64):
            raise ValueError("Missing measured model execution or weight verification")
    window = cases["local-openai", "window-explanation"]
    if (set(window["window_checks"]) != {"statement", "return_pct", "drawdown_pct", "return_refs", "drawdown_refs", "limitation"}
            or not all(window["window_checks"].values())):
        raise ValueError("The measured window explanation did not match its frozen evidence")
    for channel in ("openai-official", "deepseek-official"):
        row = cases[channel, None]
        if (row["action"] != "probe" or row["inference_post_dispatched"] or row["official_account_verified"]
                or not row["endpoint_reached"] or not row["tls_verified"] or not row["http_status"]):
            raise ValueError("Anonymous official connectivity and account inference must be distinguished")
    platforms = []
    for label, system in (("macos", "Darwin"), ("linux", "Linux")):
        receipt = json.loads((directory / f"install-{label}.json").read_text(encoding="utf-8"))
        if receipt["schema"] != "finathink.install-acceptance.v1" or receipt["evidence_kind"] != "automated_public_synthetic":
            raise ValueError(f"{label} has an unexpected evidence type")
        if receipt["previous"]["finathink"] != PREVIOUS_VERSION or receipt["previous"]["wheel_sha256"] != PREVIOUS_SHA256:
            raise ValueError(f"{label} did not install the pinned public baseline")
        benchmark = receipt["search_benchmark"]
        if (benchmark["schema_version"] != "quant-catalog-benchmark.v1" or benchmark["objects"] != 10_000
                or benchmark["queries"] != 30 or not 0 <= benchmark["warm_p95_ms"] <= 750):
            raise ValueError(f"{label} is missing a passing catalog search benchmark")
        if receipt["platform"] != system or receipt["candidate"]["wheel_sha256"] != sha:
            raise ValueError(f"{label} receipt does not match its platform or wheel")
        journeys = receipt["first_reports"]
        if (journeys["offline_sample"]["mode"], journeys["supplied_file"]["mode"]) != ("SAMPLE", "CAPTURED"):
            raise ValueError(f"{label} is missing distinct sample and supplied-file journeys")
        upgrade = receipt["upgrade"]
        original = upgrade["prior_report_sha256"]
        if (not upgrade["original_unchanged"] or not upgrade["saved_connection_verified"]
                or upgrade["upgraded_report_sha256"] != original
                or upgrade["restored_report_sha256"] != dict.fromkeys(("previous_format", "rollback", "current"), original)):
            raise ValueError(f"{label} does not confirm all historical report copies")
        if receipt["candidate"]["finathink"] != wheel.name.split("-")[1]:
            raise ValueError(f"{label} version does not match the wheel")
        labs = receipt["research_labs"]
        if (labs["matrix_entries"] < 32 or labs["workbench_routes"] < 24 or labs["screened_assets"] != 6 or labs["historical_intervals"] != 89
                or labs["scenario_return_pct"] != -11 or labs["reverse_scale"] != 2 or not labs["result_changes"]
                or set(labs["restored_results"]) != {"screen", "alternate", "stress"}):
            raise ValueError(f"{label} did not reproduce the expected quantitative experiments")
        case = receipt["research_case"]
        kinds = {"screen", "stress", "forward", "benchmark", "diversification"}
        if (set(case["results"]) != kinds or case["selected"] != 2 or case["rank_mature_windows"] != 4
                or case["rank_hits"] != 3 or case["common_intervals"] != 89
                or case["snapshot_ref"] != labs["sample_ref"] or case["csv_json_snapshot_ref"] != labs["captured_ref"]
                or receipt["prior_lab_results"] != labs["restored_results"]):
            raise ValueError(f"{label} is missing independent research-case or previous-wheel evidence")
        methods = receipt["research_methods"]
        courses = methods["lessons"]
        if (set(courses) != {"momentum", "sma", "event", "holdings", "investor"}
                or courses["momentum"]["within_rounding"] != 2 or courses["sma"]["fills"] != 2
                or courses["event"]["gap_excess_pp"] != 9 or courses["event"]["car_pp"] != 0
                or courses["holdings"]["reported_flows"] != 1 or courses["investor"]["named_primary"] != 0
                or methods["public_facts"] != {"balances": [427000000, 385950050], "change_shares": -41049950,
                                               "reports_with_flows": 0, "interview_attribution": "具名访谈原件"}
                or methods["validation"] != "contradicted" or methods["clock"] != "SYNTHETIC_REPLAY"
                or methods["pools"] != {"AUTO_SCAN": [], "QUANT_BASELINE": ["ETF-B"], "USER": ["EQ-A"],
                                        "MODEL": [], "PUBLIC_METHOD": []}
                or methods["horizons"] != [1, 5, 20, 60] or methods["pending"] != 2 or methods["observed"] != 6
                or methods["restored_lessons"] != sorted(courses) or not methods["restored_pitch"]):
            raise ValueError(f"{label} is missing worked research methods and forward observations")
        returns = receipt["return_evidence"]
        if (any(returns.get(k) != value for k, value in EXPECTED_RETURN_SAMPLE.items())
                or not returns.get("study_ref") or returns.get("independent_replay") is not True
                or returns.get("input_ref") != return_study["provenance"]["input_ref"]
                or returns.get("transported_ref") != return_study["study_ref"]
                or returns.get("transported_sha256") != return_sha or returns.get("transported_replay") is not True
                or returns.get("restored_replay") is not True):
            raise ValueError(f"{label} did not reproduce and restore the quantitative return evidence")
        # Each host also freezes its own exact floats, whose last bits may vary.
        return_comparison = {key: value for key, value in returns.items() if key != "study_ref"}
        selection = receipt["strategy_selection"]
        if selection.get("transported_sha256") != selection_sha or selection.get("transported_ref") != sample["study_ref"]:
            raise ValueError(f"{label} could not verify and restore the published candidate-selection example")
        if (selection["winner"], selection["training_periods"], selection["family_p"], selection["holdout_periods"],
                selection["handoff_periods"], selection["restored"]) != ("趋势", 96, .087, 25, 25, True):
            raise ValueError(f"{label} did not freeze, append, restore and hand off the selection trial")
        rolling_comparison = check_rolling_install(receipt, rolling_sample, rolling_sha)
        paths = check_drawdown_install(receipt, return_study["study_ref"], rolling_sample["study_ref"])
        platforms.append((labs, case, receipt["prior_lab_results"], methods, return_comparison, selection, rolling_comparison, paths))
    if platforms[0] != platforms[1]:
        raise ValueError("Frozen lab inputs, per-asset results or offline HTML differ between platforms")
    with ZipFile(directory / "first-report-browser.zip") as archive:
        reports = ElementTree.fromstring(archive.read("browser-results.xml")).findall(".//testsuite")
        if archive.read("wheel.sha256").decode().strip() != sha:
            raise ValueError("Browser tests used a different wheel")
        viewports, case_viewports, pitch_viewports = set(), set(), set()
        return_viewports, selection_views, rolling_views, drawdown_views = {}, {}, {}, {}
        for name in archive.namelist():
            if name.endswith(".png"):
                with archive.open(name) as image:
                    header = image.read(24)
                    if header[:8] == bytes.fromhex("89504e470d0a1a0a") and header[12:16] == b"IHDR":
                        dimensions = struct.unpack(">II", header[16:24])
                        viewports.add(dimensions)
                        if name.endswith("/research-case.png"):
                            case_viewports.add(dimensions)
                        if name.endswith("/practice-pitch.png"):
                            pitch_viewports.add(dimensions)
                        if name.startswith("strategy-selection/"):
                            selection_views[name.split("/")[-1]] = dimensions
                        if name.startswith("drawdown-recovery/"):
                            drawdown_views[name.removeprefix("drawdown-recovery/")] = dimensions
                        if name.startswith("rolling-selection/"):
                            rolling_views[name.removeprefix("rolling-selection/")] = dimensions
                        if name.startswith("return-evidence/"):
                            return_viewports[name.split("/")[-1]] = dimensions
        if not reports or not {(1440, 900), (1920, 1080), (375, 812)} <= viewports:
            raise ValueError("Missing first-use browser evidence")
        if not {(1440, 900), (1920, 1080), (375, 812)} <= case_viewports:
            raise ValueError("Missing research-case browser evidence")
        if not {(1440, 900), (1920, 1080), (375, 812)} <= pitch_viewports:
            raise ValueError("Missing teaching-to-Pitch browser evidence")
        if selection_views.get("chromium-results.png") != (1440, 900) or selection_views.get("webkit-results.png") != (390, 844):
            raise ValueError("Strategy selection is missing its installed desktop or phone evidence")
        if (rolling_views.get("chromium-results.png") != (1440, 900) or rolling_views.get("webkit-results.png") != (390, 844)
                or not any("test_rolling_selection_browser" in test.get("classname", "") for suite in reports for test in suite.iter("testcase"))):
            raise ValueError("Rolling selection is missing its installed desktop or phone browser evidence")
        if (drawdown_views.get("chromium-results.png") != (1440, 900) or drawdown_views.get("webkit-results.png") != (390, 844)
                or not any("test_drawdown_browser" in t.get("classname", "") for suite in reports for t in suite.iter("testcase"))):
            raise ValueError("Drawdown recovery lacks installed desktop and phone browser evidence")
        required_return_views = {"chromium-desktop-results.png": (1440, 900),
                                 "webkit-mobile-results.png": (390, 844), "webkit-mobile-offline.png": (390, 844)}
        if any(return_viewports.get(name) != size for name, size in required_return_views.items()):
            raise ValueError("Missing return evidence desktop, mobile or offline browser evidence")
        frame_file, = (name for name in archive.namelist() if name.endswith("/motion-frames.json"))
        motion = json.loads(archive.read(frame_file))
        if (motion["journey"] != "observation-selection" or motion["summary"]["observations"] != 2048
                or len(motion["frames_ms"]["active"]) != 48 or len(motion["frames_ms"]["idle"]) != 24
                or len(motion["selection_ms"]) != 48):
            raise ValueError("Missing measured observation-selection frame timings")
        for suite in reports:
            if int(suite.get("tests")) <= 0 or any(int(suite.get(k)) for k in ("skipped", "errors", "failures")):
                raise ValueError("First-use browser regression did not pass")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
