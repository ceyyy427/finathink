"""Independent numerical facts and bounded, model-selected explanations of a price window."""
import math

TASKS = {"price-direction": "两点收盘价比较", "window-explanation": "行情窗口解释"}
STATEMENTS = {
    "GAIN_WITH_PULLBACK": "期末高于期初，窗口内曾从高点回落。",
    "GAIN_WITHOUT_PULLBACK": "期末高于期初，所列收盘价未出现回撤。",
    "LOSS_WITH_PULLBACK": "期末低于期初，窗口内出现过从高点回落。",
    "FLAT_WITH_PULLBACK": "期末回到期初水平，期间出现过回撤。",
    "FLAT_WITHOUT_PULLBACK": "期末与期初持平，所列收盘价也未发生回撤。",
}
LIMITATIONS = {
    "CLOSES_ONLY": "窗口只包含收盘价，盘中更大的回落可能没有出现在这些记录中。",
    "WINDOW_ONLY": "观察只覆盖这段历史窗口，后续走势仍需独立材料。",
}
_REFS = [f"P{i}" for i in range(1, 9)]
_PAIR = {"type": "array", "items": {"type": "string", "enum": _REFS}, "minItems": 2, "maxItems": 2}
_FIELDS = {
    "statement": {"type": "string", "enum": list(STATEMENTS)},
    "return_pct": {"type": "number"}, "drawdown_pct": {"type": "number"},
    "return_refs": _PAIR,
    "drawdown_refs": {"type": "array", "items": {"type": "string", "enum": _REFS + ["NONE"]},
                      "minItems": 2, "maxItems": 2},
    "limitation": {"type": "string", "enum": list(LIMITATIONS)},
}
SCHEMA = {"type": "object", "properties": _FIELDS, "required": list(_FIELDS), "additionalProperties": False}
INSTRUCTION = (
    "You interpret a frozen historical price window. The source gives independent numeric metrics and price row IDs. "
    "Decide which statement describes BOTH the sign of the start-to-end return and any drawdown within the window. "
    "Select GAIN_WITH_PULLBACK, GAIN_WITHOUT_PULLBACK, LOSS_WITH_PULLBACK, FLAT_WITH_PULLBACK, or FLAT_WITHOUT_PULLBACK. "
    "Copy the two percent metrics and their supporting ordered pairs of source IDs. For zero drawdown cite NONE twice. "
    "Select a pertinent limitation: CLOSES_ONLY (no intraday prices) or WINDOW_ONLY (no future inference). "
    'Output one JSON object using exactly these keys: statement, return_pct, drawdown_pct, return_refs, '
    'drawdown_refs, limitation. Each refs field is an array of two strings. Do not output prose.'
)


def source_facts(rows):
    """Maximum close-to-close loss against a preceding running high; retain earliest tied interval."""
    peak = rows[0]
    largest = 0.0
    refs = ["NONE", "NONE"]
    for row in rows[1:]:
        if row["close"] > peak["close"]:
            peak = row
        drawdown = (peak["close"] - row["close"]) / peak["close"]
        if drawdown > largest:
            largest, refs = drawdown, [peak["ref"], row["ref"]]
    first, last = rows[0], rows[-1]
    change = (last["close"] - first["close"]) / first["close"] * 100
    if not math.isfinite(change):
        raise ValueError("该价格区间的百分比超过数值范围。")
    return {"return_pct": round(change, 4), "drawdown_pct": round(largest * 100, 4),
            "return_refs": [first["ref"], last["ref"]], "drawdown_refs": refs}


def _expected(rows, facts):
    start, end = rows[0]["close"], rows[-1]["close"]
    if end < start:
        return "LOSS_WITH_PULLBACK"
    sign = "GAIN" if end > start else "FLAT"
    pullback = "WITHOUT_PULLBACK" if facts["drawdown_refs"] == ["NONE", "NONE"] else "WITH_PULLBACK"
    return f"{sign}_{pullback}"


def verify_window(answer, material, receipt):
    if not isinstance(answer, dict) or set(answer) != set(_FIELDS):
        return "ANSWER_INVALID"
    if (not isinstance(answer["statement"], str) or answer["statement"] not in STATEMENTS
            or not isinstance(answer["limitation"], str) or answer["limitation"] not in LIMITATIONS):
        return "ANSWER_INVALID"
    for key in ("return_pct", "drawdown_pct"):
        if type(answer[key]) not in {int, float} or not math.isfinite(answer[key]):
            return "ANSWER_INVALID"
    for key in ("return_refs", "drawdown_refs"):
        refs = answer[key]
        if not isinstance(refs, list) or len(refs) != 2 or any(ref not in _REFS + ["NONE"] for ref in refs):
            return "ANSWER_INVALID"
    facts = source_facts(material["observations"])
    checks = {key: answer[key] == facts[key] for key in ("return_refs", "drawdown_refs")}
    for key in ("return_pct", "drawdown_pct"):
        checks[key] = math.isclose(answer[key], facts[key], rel_tol=0.0, abs_tol=0.00005)
    checks["statement"] = answer["statement"] == _expected(material["observations"], facts)
    checks["limitation"] = True
    receipt.update(model_explanation=answer, window_checks=checks, source_window=facts)
    return "MATCHED" if all(checks.values()) else "MISMATCH"
