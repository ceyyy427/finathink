"""Match the two platform receipts and browser results to the wheel being published."""

import hashlib
import json
import struct
import sys
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

from check_install_upgrade import PREVIOUS_SHA256, PREVIOUS_VERSION


def check(directory):
    wheel, = directory.glob("finathink-*.whl")
    sha = hashlib.sha256(wheel.read_bytes()).hexdigest()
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
    with ZipFile(directory / "first-report-browser.zip") as archive:
        reports = ElementTree.fromstring(archive.read("browser-results.xml")).findall(".//testsuite")
        if archive.read("wheel.sha256").decode().strip() != sha:
            raise ValueError("Browser tests used a different wheel")
        viewports = set()
        for name in archive.namelist():
            if name.endswith(".png"):
                with archive.open(name) as image:
                    header = image.read(24)
                    if header[:8] == bytes.fromhex("89504e470d0a1a0a") and header[12:16] == b"IHDR":
                        viewports.add(struct.unpack(">II", header[16:24]))
        if not reports or not {(1440, 900), (1920, 1080), (375, 812)} <= viewports:
            raise ValueError("Missing first-use browser evidence")
        for suite in reports:
            if int(suite.get("tests")) <= 0 or any(int(suite.get(k)) for k in ("skipped", "errors", "failures")):
                raise ValueError("First-use browser regression did not pass")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
