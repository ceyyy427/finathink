"""Public selection metadata shared by first capture, snapshot lists and resumed research."""
from datetime import datetime

from finahinking.data.units import snapshot_units

from .contracts import _unsafe_public_text


def _source(snapshot):
    mode = snapshot.mode
    provenance = snapshot.provenance
    if mode == "SAMPLE" and provenance.get("provider") == "finathink.fixture":
        return ["内置合成样例 · SAMPLE", "随应用提供的模拟行情，仅用于熟悉报告。"]
    if mode in {"SAMPLE", "SYNTHETIC"}:
        return [f"合成行情 · {mode}", "这组模拟行情仅用于实验。"]
    label = "已保存的行情快照"
    if mode == "CAPTURED":
        label = "用户导入的 JSON" if provenance.get("provider") == "local-json" else "用户保存的数据接口"
    declaration = provenance.get("source_declaration")
    note = declaration if (isinstance(declaration, str) and len(declaration) <= 500 and
                           declaration.isprintable() and not _unsafe_public_text(declaration)) else ""
    return [f"{label} · {mode}", note]


def snapshot_summary(snapshot, *, include_source=False):
    summary = {"snapshot_ref": snapshot.fingerprint, "instruments": list(snapshot.instruments),
               "record_count": len(snapshot.observations), "mode": snapshot.mode, "as_of": snapshot.as_of.isoformat(),
               "pit_status": "AVAILABLE" if snapshot.pit_available() else "UNKNOWN"}
    if not include_source:
        return summary
    provenance = snapshot.provenance
    try:
        units = snapshot_units(provenance.get("units"))
    except (TypeError, ValueError):
        units = {}
    adjustment = provenance.get("adjustment")
    retrieved = provenance.get("retrieved_at")
    try:
        if not isinstance(retrieved, str) or len(retrieved) > 48 or datetime.fromisoformat(retrieved).utcoffset() is None:
            retrieved = None
    except ValueError:
        retrieved = None
    return {**summary, "source": _source(snapshot),
            "conventions": {**units, "adjustment": adjustment if adjustment in ("RAW", "UNKNOWN") else "UNKNOWN",
                            "retrieved_at": retrieved}}
