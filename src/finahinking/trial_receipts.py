"""Validate and count voluntarily shared, anonymous first-report observations."""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from . import __version__

SCHEMA = "finathink.first-report-trial.v1"
ID = re.compile(r"[0-9a-f]{32}")
VERSION = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")
DIGEST = re.compile(r"[0-9a-f]{64}")
DATA_MODES = ("SAMPLE", "SYNTHETIC", "CAPTURED")
BLOCKERS = {
    "download": "找不到或无法下载发行包",
    "install": "安装或依赖失败",
    "launch": "本地应用无法启动或打开",
    "snapshot": "数据导入或快照失败",
    "readiness": "输入检查未通过",
    "run": "任务无法提交或完成",
    "open-report": "无法打开完整报告",
    "instructions": "找不到下一步操作",
    "other": "其他阻断",
}
PREINSTALL_BLOCKERS = ("download", "install", "launch", "instructions", "other")
EDITS = {
    "none": "没有手工修改",
    "data": "修改过数据",
    "code": "修改过代码",
    "both": "数据和代码都修改过",
    "unknown": "我不确定",
}
FIELDS = {
    "schema", "release", "participant_id", "attempt_id", "participant_type", "consent", "source",
    "outcome", "blocker", "maintainer_edits", "data_mode", "publication_digest",
}


def valid_id(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def validate_receipt(value):
    if not isinstance(value, dict) or set(value) != FIELDS or value["schema"] != SCHEMA:
        raise ValueError("回执版本或字段不符。请直接使用下载的原始 JSON。")
    if not isinstance(value["release"], str) or not VERSION.fullmatch(value["release"]):
        raise ValueError("回执缺少有效的发行版本。")
    if any(not valid_id(value[key]) for key in ("participant_id", "attempt_id")):
        raise ValueError("回执需要有效的匿名参与编号和尝试编号。")
    if value["participant_id"] == value["attempt_id"]:
        raise ValueError("参与编号和尝试编号必须分别生成。")
    kind = value["participant_type"]
    expected_consent = kind == "human"
    if kind not in ("human", "automation") or value["consent"] is not expected_consent:
        raise ValueError("真人试用须明确同意。自动化记录须单独标识。")
    if (value["source"] not in ("local-app", "preinstall-form")
            or not isinstance(value["maintainer_edits"], str) or value["maintainer_edits"] not in EDITS):
        raise ValueError("回执来源或维护者改动选项无效。")
    if value["outcome"] == "blocked":
        allowed = PREINSTALL_BLOCKERS if value["source"] == "preinstall-form" else BLOCKERS
        if (not isinstance(value["blocker"], str) or value["blocker"] not in allowed
                or value["publication_digest"] is not None or value["data_mode"] is not None):
            raise ValueError("阻断回执须选择发生的原因。")
    elif value["outcome"] == "report-opened":
        if (value["source"] != "local-app" or value["blocker"] is not None
                or value["data_mode"] not in DATA_MODES
                or not isinstance(value["publication_digest"], str)
                or not DIGEST.fullmatch(value["publication_digest"])):
            raise ValueError("完成回执须包含应用核验的已发布报告记录。")
    else:
        raise ValueError("回执缺少有效的首跑结果。")
    return value


def aggregate(receipts, roster=(), *, release=__version__):
    """The steward supplies one ID per independently confirmed, consenting person."""
    if not isinstance(release, str) or not VERSION.fullmatch(release):
        raise ValueError("发行版本应为三段数字。")
    registered = set()
    for participant in roster:
        if not valid_id(participant) or participant in registered:
            raise ValueError("确认名单中的每个匿名编号须有效且仅出现一次。")
        registered.add(participant)
    attempts, participant_types, reports = {}, {}, {}
    for receipt in receipts:
        validate_receipt(receipt)
        if receipt["release"] != release:
            raise ValueError("请按发行版本分组汇总，并用 --release 指定待核对版本。")
        participant, attempt = receipt["participant_id"], receipt["attempt_id"]
        if attempts.setdefault(attempt, receipt) != receipt:
            raise ValueError("同一尝试有冲突的回执，请与来源核对原件。")
        kind = receipt["participant_type"]
        if participant_types.setdefault(participant, kind) != kind:
            raise ValueError("同一编号同时标为真人和自动化，请核对来源。")
        publication = receipt["publication_digest"]
        if publication and reports.setdefault(publication, attempt) != attempt:
            raise ValueError("同一已发布报告被用于多个尝试，请核对来源。")

    by_human = defaultdict(list)
    blockers = Counter()
    for receipt in attempts.values():
        person = receipt["participant_id"]
        if receipt["participant_type"] == "human" and person in registered:
            by_human[person].append(receipt)
            if receipt["outcome"] == "blocked":
                blockers[receipt["blocker"]] += 1

    completed, independent = set(), set()
    for person, records in by_human.items():
        successes = [r for r in records if r["outcome"] == "report-opened"]
        if successes:
            completed.add(person)
        manual_edit = any(r["maintainer_edits"] in ("data", "code", "both") for r in records)
        if not manual_edit and any(r["maintainer_edits"] == "none" for r in successes):
            independent.add(person)

    return {
        "schema": "finathink.first-report-trial-summary.v1",
        "release": release,
        "status": "TARGET_MET" if len(by_human) >= 5 and len(independent) >= 4 else "PENDING",
        "evidence_basis": "目标只计入组织者逐一确认授权和原始回执的试用者。报告在参与者本机记录时校验，"
                          "是否打开和维护者改动由参与者陈述。导出的 JSON 无签名。",
        "authorized_participants": len(registered),
        "authorized_with_outcome": len(by_human),
        "authorized_without_outcome": sorted(registered - by_human.keys()),
        "completed_participants": len(completed),
        "completed_without_maintainer_edits": len(independent),
        "blocked_without_completion": len(by_human.keys() - completed),
        "authorized_blocked_attempts_by_reason": dict(sorted(blockers.items())),
        "unconfirmed_human_participants": sum(
            kind == "human" and person not in registered for person, kind in participant_types.items()),
        "automation_attempts": sum(r["participant_type"] == "automation" for r in attempts.values()),
        "attempts": [attempts[key] for key in sorted(attempts)],
    }


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("回执有重复的 JSON 字段。")
        result[key] = value
    return result


def _read_bounded(path, limit):
    with path.open("rb") as source:
        raw = source.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("文件超出匿名回执或名单的大小范围。")
    return raw.decode("utf-8-sig")


def _receipts_from_files(paths):
    for path in paths:
        document = json.loads(_read_bounded(path, 1_048_576), object_pairs_hook=_unique_fields)
        if isinstance(document, list):
            yield from document
        else:
            yield document


def main(argv=None):
    parser = argparse.ArgumentParser(description="汇总自愿分享的本地首跑回执（JSON）。")
    commands = parser.add_subparsers(dest="command", required=True)
    cmd = commands.add_parser("aggregate", help="按人去重，并保留每次阻断")
    cmd.add_argument("--release", default=__version__, help="要汇总的发行版本（默认为已安装版本）")
    cmd.add_argument("--roster", type=Path, help="已逐一确认自愿参与的真人匿名编号，每行一个")
    cmd.add_argument("receipts", type=Path, nargs="*", help="参与者自行分享的原始 JSON 文件")
    args = parser.parse_args(argv)
    try:
        roster = _read_bounded(args.roster, 65_536).splitlines() if args.roster else []
        summary = aggregate(_receipts_from_files(args.receipts), roster, release=args.release)
    except OSError:
        parser.exit(1, "无法读取回执或名单，请检查本地文件。\n")
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        parser.exit(1, "需要有效的 UTF-8 回执或名单。\n")
    except ValueError as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0
