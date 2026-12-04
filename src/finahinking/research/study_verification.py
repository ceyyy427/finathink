"""Compare independently recomputed evidence, with bounded differences for display."""

import math

REL_TOL, ABS_TOL = 1e-9, 1e-10


def compare_results(study_ref, version, expected_results, actual, *, rel_tol=REL_TOL, abs_tol=ABS_TOL):
    checked = count = 0
    mismatches = []
    absent = object()

    def compare(expected, recalculated, path):
        nonlocal checked, count
        if isinstance(expected, dict) and isinstance(recalculated, dict):
            for key in sorted(expected.keys() | recalculated.keys()):
                compare(expected.get(key, absent), recalculated.get(key, absent), f"{path}.{key}")
            return
        if isinstance(expected, list) and isinstance(recalculated, list):
            for i in range(max(len(expected), len(recalculated))):
                compare(expected[i] if i < len(expected) else absent, recalculated[i] if i < len(recalculated)
                        else absent, f"{path}[{i}]")
            return
        checked += 1
        if type(expected) in (float, int) and type(recalculated) in (float, int):
            # Counts and identifiers may arrive as 1.0, but must match the recomputed integer exactly.
            matches = (expected == recalculated if type(recalculated) is int
                       else math.isclose(expected, recalculated, rel_tol=rel_tol, abs_tol=abs_tol))
        else:
            matches = type(expected) is type(recalculated) and expected == recalculated
        if not matches:
            count += 1
            if len(mismatches) < 25:
                mismatches.append({"path": path, "expected": None if expected is absent else expected,
                                   "actual": None if recalculated is absent else recalculated})
    compare(expected_results, actual, "results")
    return {"study_ref": study_ref, "matches": count == 0, "checked": checked,
            "difference_count": count, "differences": mismatches, "relative_tolerance": rel_tol,
            "absolute_tolerance": abs_tol, "method_version": version}
