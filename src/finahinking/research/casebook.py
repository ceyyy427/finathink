"""Export one scope's experiment lineage and verify it from its own frozen data."""

from . import lab_notebook as notebook
from .casebook_format import (
    MAX_EXPERIMENTS,
    MAX_PACKAGE_BYTES,
    MAX_RECORD_BYTES,
    SCHEMA,
    CasebookError,
    ReviewChanged,
    check_record_data,
    check_size,
    check_snapshot,
)
from .lab_notebook import canonical, differences, digest, require_ref
from .lab_snapshot_picker import read_snapshot

_FIELDS = {"schema", "version", "package_sha256", "selected_refs", "snapshot", "experiments"}


def selected_refs(values):
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_EXPERIMENTS:
        raise CasebookError(f"请选择 1 至 {MAX_EXPERIMENTS} 份同一快照的实验。")
    refs = [require_ref(ref) for ref in values]
    if len(refs) != len(set(refs)):
        raise CasebookError("所选实验指纹重复，每份档案只需选择一次。")
    return sorted(refs)


def _lineage(refs, load):
    """Resolve only selected dependencies. Parents precede their children."""
    seen, pending, items = {}, set(), []

    def visit(ref):
        if ref in seen:
            return
        if ref in pending or len(seen) + len(pending) >= MAX_EXPERIMENTS:
            raise CasebookError("所选实验的来源存在循环，或连同上游超过 12 份。请缩小选择范围。")
        pending.add(ref)
        item = load(ref)
        parent = item.get("source_ref")
        if parent is not None:
            visit(require_ref(parent))
            notebook.validate_source(item["kind"], item["inputs"], seen[parent])
        pending.remove(ref)
        seen[ref] = item
        items.append(item)

    for ref in refs:
        visit(ref)
    return items


def _package_digest(package):
    return digest({key: value for key, value in package.items() if key != "package_sha256"})


def export_package(app, refs, *, include_snapshot):
    if include_snapshot is not True:
        raise CasebookError("请明确确认导出完整冻结行情、原始来源和所选实验的持仓及结果。")
    refs = selected_refs(refs)
    items = _lineage(refs, lambda ref: notebook.get_experiment(app, ref))
    snapshot_refs = {item["inputs"]["snapshot_ref"] for item in items}
    if len(snapshot_refs) != 1:
        raise CasebookError("一次只能带走一份冻结行情。请从同一快照的档案中选择实验。")
    snapshot = read_snapshot(app, snapshot_refs.pop())
    package = {"schema": SCHEMA, "version": 1, "selected_refs": refs,
               "snapshot": snapshot.to_dict(), "experiments": items}
    package["package_sha256"] = _package_digest(package)
    # This also admits normalized inputs and validates which result material can leave the source.
    _inspect(package, exporting=True)
    return package


def _typed_record(item):
    if not isinstance(item, dict) or "experiment_ref" not in item:
        raise CasebookError("每份包内实验都需要原始档案及实验指纹。")
    ref = require_ref(item["experiment_ref"])
    check_record_data(item)
    check_size(item, MAX_RECORD_BYTES, "单份实验档案超过 2 MB，请缩小实验范围。")
    actual = digest({key: val for key, val in item.items() if key != "experiment_ref"})
    # Admit the schema under its actual digest; a stale external claim is a visible difference.
    notebook.validate_record({**item, "experiment_ref": actual})
    return ref, actual


def _known_result_content(expected, actual):
    """Differences can change metrics, but cannot turn result rows into arbitrary attachments."""
    keys, texts = set(), set()

    def collect(node):
        if isinstance(node, dict):
            keys.update(node)
            for value in node.values():
                collect(value)
        elif isinstance(node, list):
            for value in node:
                collect(value)
        elif isinstance(node, str):
            texts.add(node)

    def check(node):
        if isinstance(node, dict):
            if node.keys() - keys:
                raise CasebookError("实验结果含当前研究方法未定义的字段。请检查档案中的附加内容。")
            for value in node.values():
                check(value)
        elif isinstance(node, list):
            for value in node:
                check(value)
        elif (isinstance(node, str) and node not in texts and
              (len(node) > 128 or not all(c.isalnum() or c in "._:+-" for c in node))):
            raise CasebookError("实验结果含当前方法未声明的说明文字。请使用原始研究档案。")

    collect(actual)
    check(expected)


def _first_changed_value(before, after, path):
    if isinstance(before, dict) and isinstance(after, dict) and before.keys() == after.keys():
        for key in sorted(before):
            if canonical(before[key]) != canonical(after[key]):
                return _first_changed_value(before[key], after[key], [*path, key])
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        for index, (a, b) in enumerate(zip(before, after)):
            if canonical(a) != canonical(b):
                return _first_changed_value(a, b, [*path, str(index)])
    return {"field": path, "change": "changed", "before": before, "after": after}


def _result_differences(expected, actual):
    result = differences(expected, actual, limit=25)
    if not result["count"]:
        # Named-row comparison intentionally ignores permutations (and Python equates 0 with 0.0).
        # A byte-level mismatch still gets its first differing stored field in the receipt.
        result = {"count": 1, "items": [_first_changed_value(expected, actual, [])], "truncated": True}
    for row in result["items"]:
        for side in ("before", "after"):
            value = row[side]
            if isinstance(value, (dict, list)) and len(canonical(value)) > 512:
                row[side] = {"entries": len(value), "sha256": digest(value)}
    return result


def _inspect(package, *, exporting=False):
    if (not isinstance(package, dict) or set(package) != _FIELDS or package["schema"] != SCHEMA
            or type(package["version"]) is not int or package["version"] != 1):
        raise CasebookError("需要完整的 Finathink v1 研究包。请核对文件类型、版本及字段。")
    claimed = require_ref(package["package_sha256"])
    refs = selected_refs(package["selected_refs"])
    raw_items = package["experiments"]
    if not isinstance(raw_items, list) or not 1 <= len(raw_items) <= MAX_EXPERIMENTS:
        raise CasebookError("包内应有 1 至 12 份所选及上游实验。")
    check_size(package, MAX_PACKAGE_BYTES, "研究包超过 8 MiB。请缩小选择范围。")
    computed = _package_digest(package)
    snapshot, actual_snapshot = check_snapshot(package["snapshot"])
    expected_snapshot = package["snapshot"]["fingerprint"]
    records, record_hashes = {}, {}
    for item in raw_items:
        ref, actual = _typed_record(item)
        if ref in records or item["inputs"]["snapshot_ref"] != expected_snapshot:
            raise CasebookError("实验重复或引用了另一份行情。每个实验都必须绑定包内唯一快照。")
        records[ref], record_hashes[ref] = item, actual
    try:
        items = _lineage(refs, records.__getitem__)
    except KeyError as exc:
        raise CasebookError("包内缺少所选实验或必要的上游档案。请从来源工作区重新导出。") from exc
    if len(items) != len(records):
        raise CasebookError("包内出现未选择且与上游来源无关的实验。请核对导出范围。")

    rows = []
    for item in items:
        ref, kind, archive = item["experiment_ref"], item["kind"], item["result"]
        # When snapshot bytes were edited, replay against their actual identity, while retaining the mismatch.
        inputs = {**item["inputs"], "snapshot_ref": actual_snapshot}
        clean, replayed = notebook.evaluate_result(kind, snapshot, inputs)
        if canonical(clean) != canonical(inputs):
            raise CasebookError("实验输入未按原研究方法规范化。请从档案重新导出。")
        before, after = digest(archive), digest(replayed)
        changes = {"count": 0, "items": [], "truncated": False}
        if before != after:
            if exporting:
                _known_result_content(archive, replayed)
            changes = _result_differences(archive, replayed)
        match = before == after and ref == record_hashes[ref] and expected_snapshot == actual_snapshot
        rows.append({"experiment_ref": ref, "kind": kind, "source_ref": item.get("source_ref"),
                     "status": "MATCH" if match else "DIFFERENT", "record_sha256": record_hashes[ref],
                     "archived_sha256": before, "recomputed_sha256": after, "differences": changes})
    all_match = claimed == computed and all(row["status"] == "MATCH" for row in rows)
    receipt = {"status": "MATCH" if all_match else "DIFFERENT", "package_sha256": claimed,
               "recomputed_package_sha256": computed, "snapshot_ref": expected_snapshot,
               "recomputed_snapshot_ref": actual_snapshot, "experiments": rows}
    return receipt, snapshot, items


def verify_package(package):
    return _inspect(package)[0]


def restore_package(app, package, *, reviewed_sha256=None):
    receipt, snapshot, items = _inspect(package)
    if reviewed_sha256 is not None and reviewed_sha256 != receipt["recomputed_package_sha256"]:
        raise ReviewChanged("文件与上次复核不同。请先复核当前文件，再确认导入。")
    if receipt["status"] == "MATCH":
        receipt["restored_refs"] = notebook.restore_experiments(app, snapshot, items)
    return receipt
