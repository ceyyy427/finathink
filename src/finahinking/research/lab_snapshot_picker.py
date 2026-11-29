"""Read a bounded selection of verified snapshots for the two experiment forms."""

import os
import re
import stat
from heapq import nsmallest
from html import escape

from finahinking.data.snapshot_store import SnapshotStore

from .lab_notebook import require_ref

PICKER_LIMIT = 8
_FILENAME = re.compile(r"[0-9a-f]{64}\.json")


class SnapshotIntegrityError(ValueError):
    """The selected file exists but cannot supply its claimed frozen data."""


def _verified_file(store, ref):
    try:
        if not stat.S_ISREG((store.root / (ref + ".json")).lstat().st_mode):
            raise ValueError
        return store.load(ref)
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise SnapshotIntegrityError("所选快照未通过完整性校验。请从备份恢复这份行情，或重新导入。") from None


def read_snapshot(app, ref):
    ref = require_ref(ref)
    root = app.artifact_root / "snapshots"
    if not root.is_dir():
        raise FileNotFoundError
    return _verified_file(SnapshotStore(root), ref)


def snapshot_choices(app, selected=None):
    root = app.artifact_root / "snapshots"
    if not root.is_dir():
        return [], ""
    # Preserve fingerprint order without retaining all names or opening every payload.
    with os.scandir(root) as files:
        refs = nsmallest(PICKER_LIMIT + 1, (f.name[:-5] for f in files if _FILENAME.fullmatch(f.name)))
    more = len(refs) > PICKER_LIMIT
    refs = refs[:PICKER_LIMIT]
    current = selected.fingerprint if selected is not None else None
    if current is not None and current not in refs:
        refs = [current, *refs[:PICKER_LIMIT - 1]]
    choices, omitted = [], 0
    store = SnapshotStore(root)
    for ref in refs:
        try:
            snapshot = selected if ref == current else _verified_file(store, ref)
        except (OSError, SnapshotIntegrityError):
            omitted += 1
            continue
        choices.append({"snapshot_ref": ref, "dataset_id": snapshot.dataset_id, "mode": snapshot.mode,
                        "instruments": snapshot.instruments, "as_of": snapshot.as_of.tz_convert("UTC").isoformat()})
    notes = []
    if more:
        notes.append(f"列表每次最多读取 {PICKER_LIMIT} 份快照。")
    if omitted:
        notes.append(f"本次列表中有 {omitted} 份快照无法读取，已跳过。")
    return choices, "".join(notes)


def snapshot_lookup_form(path, note):
    if not note:
        return ""
    return (f'<p class="lab-note">{escape(note)}</p><details class="lab-card"><summary>按完整指纹载入快照</summary>'
            f'<form class="lab-form" action="{escape(path, quote=True)}" method="get">'
            '<label>快照完整指纹<input name="snapshot_ref" required pattern="[0-9a-f]{64}" minlength="64" '
            'maxlength="64" spellcheck="false"></label><button type="submit">按指纹载入</button></form></details>')
