"""Comparable base-cost and 2x diagnostics for exploratory research only."""
from statistics import mean


def classify(groups, *, adequate, concentration_ok=True):
    if not adequate:
        return "INSUFFICIENT_EVENTS", "INSUFFICIENT_EVIDENCE"
    if not concentration_ok or any(mean(row["net"] for row in group) <= 0 or
                                   mean(row["delayed"] for row in group) <= 0 for group in groups):
        base = "FAILED_BASE_OR_NONCOST_ROBUSTNESS"
    else:
        base = "BASE_COST_RESEARCH_LEAD_NOT_VERIFIED"
    stress = ("POSITIVE_IN_ALL_SPLITS" if all(mean(row["double_cost"] for row in group) > 0
                                              for group in groups) else "COST_SENSITIVE")
    return base, stress
