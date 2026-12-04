"""Derive a reproducible underwater history from the exact observations in a frozen study."""

from . import drawdown_paths, return_archive, selection_replay_study
from .casebook_format import check_size, parse_json
from .lab_notebook import digest, require_ref
from .practice_inputs import PracticeInputError
from .return_panel import period
from .study_verification import compare_results

SCHEMA = "finathink.drawdown-recovery.v1"
METHOD = "drawdown-paths.v1"
MAX_BYTES = 6_000_000


def _sample():
    # Monthly simple returns in percent. The fixed numbers keep the teaching example portable.
    portfolio = [2, 3, -4, -10, 5, 4, 8, 0, 2, 1, -2, 3,
                 5, -7, -9, -12, 6, 2, -4, 3, 4, 5, 6, 7,
                 2, 1, -5, -2, 6, 4, 1, 0, -8, 2, 1, 3]
    benchmark = [1, 2, -2, -6, 4, 3, 4, 1, 1, 2, -1, 2,
                 3, -4, -5, -8, 5, 1, -2, 2, 3, 4, 5, 4,
                 1, 2, -3, -1, 4, 2, 2, 1, -5, 1, 2, 3]
    return [{"date": period(f"{2021 + i // 12}-{i % 12 + 1:02}", "monthly").isoformat(),
             "portfolio": p, "benchmark": b, "segment": 0}
            for i, (p, b) in enumerate(zip(portfolio, benchmark, strict=True))]


def build(app, params):
    if not params:
        kind, frequency, rows = "sample", "monthly", _sample()
        ref = digest(rows)
        title, mode, clock = "三年合成月收益", "synthetic", "教学样例"
        portfolio, benchmark = "模拟组合", "模拟基准"
    elif params.keys() == {"return_ref"}:
        kind, ref = "return", require_ref(params["return_ref"])
        item = return_archive.read(app, ref)
        inp, p = item["inputs"], item["provenance"]
        frequency, rows, title, mode = inp["frequency"], inp["rows"], p["title"], p["data_mode"]
        cutoff = p["coverage"].get("as_of")
        clock = "资料截止 " + cutoff if cutoff else "按冻结收益记录回顾"
        portfolio, benchmark = (("计费后重选", "固定持有") if p["source"] == "rolling" else ("组合", "基准"))
    elif params.keys() == {"replay_ref"}:
        kind, ref = "rolling", require_ref(params["replay_ref"])
        item = selection_replay_study.archive.read(app, ref)
        parent = item["parent"]
        p = parent["provenance"]
        frequency = "monthly"
        periods = item["results"]["periods"]
        if not periods:
            raise PracticeInputError("还没有首个持有月。请在原研究追加收益后查看回撤。")
        boundaries = {r["date"] for r in parent["inputs"]["rows"] if r["break_before"]}
        rows = [{"date": r["date"], "portfolio": r["net_pct"], "benchmark": r["fixed_pct"],
                 "break_before": r["date"] in boundaries} for r in periods]
        mode = "mixed" if p["extensions"] else {"sample": "synthetic", "french": "library", "table": "user"}[p["source"]]
        clock = {"retrospective": "历史回顾", "available_at_cutoff": "选取候选时按资料可用时间筛选",
                 "mixed": "各训练窗口的披露口径不同"}[item["results"]["summary"]["clock"]]
        title, portfolio, benchmark = p["title"], "计费后重选", "固定持有"
    else:
        raise PracticeInputError("请使用一份收益档案或滚动重选档案。")
    source = {"kind": kind, "ref": ref, "title": title, "frequency": frequency, "start": rows[0]["date"],
              "end": rows[-1]["date"], "data_mode": mode, "portfolio_label": portfolio,
              "benchmark_label": benchmark, "clock": clock}
    identity = {"schema": SCHEMA, "method_version": METHOD, "source": source}
    return {**identity, "study_ref": digest(identity), **drawdown_paths.evaluate(rows, frequency)}


def verify(app, document):
    if isinstance(document, str):
        if len(document.encode()) > MAX_BYTES:
            raise PracticeInputError("请提交不超过 6 MB 的回撤结果 JSON。")
        document = parse_json(document)
    if (not isinstance(document, dict) or set(document) != {"schema", "method_version", "source", "study_ref", "tracks"}
            or document["schema"] != SCHEMA or document["method_version"] != METHOD
            or not isinstance(document["source"], dict) or not isinstance(document["tracks"], dict)):
        raise PracticeInputError("请选择工作台导出的回撤结果 JSON。")
    check_size(document, MAX_BYTES, "回撤结果文件超过 6 MB。")
    kind, ref = document["source"].get("kind"), require_ref(document["source"].get("ref"))
    if kind not in ("sample", "return", "rolling"):
        raise PracticeInputError("请核对回撤文件里的来源类型。")
    params = {} if kind == "sample" else {"return_ref" if kind == "return" else "replay_ref": ref}
    actual = build(app, params)
    if document["source"] != actual["source"] or document["study_ref"] != actual["study_ref"]:
        raise PracticeInputError("研究编号或来源说明与原档案不一致。")
    return actual, compare_results(actual["study_ref"], METHOD, document["tracks"], actual["tracks"], rel_tol=0, abs_tol=0)
