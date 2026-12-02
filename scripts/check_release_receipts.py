"""Match the two platform receipts and browser results to the wheel being published."""

import hashlib
import json
import struct
import sys
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from check_install_upgrade import EXPECTED_RETURN_SAMPLE, PREVIOUS_SHA256, PREVIOUS_VERSION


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
        platforms.append((labs, case, receipt["prior_lab_results"], methods, return_comparison, selection))
    if platforms[0] != platforms[1]:
        raise ValueError("Frozen lab inputs, per-asset results or offline HTML differ between platforms")
    with ZipFile(directory / "first-report-browser.zip") as archive:
        reports = ElementTree.fromstring(archive.read("browser-results.xml")).findall(".//testsuite")
        if archive.read("wheel.sha256").decode().strip() != sha:
            raise ValueError("Browser tests used a different wheel")
        viewports, case_viewports, pitch_viewports = set(), set(), set()
        return_viewports, selection_views = {}, {}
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
