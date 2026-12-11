"""Exact negative research memory; never treat missing data as a failure."""
NEGATIVE_REASONS=frozenset(("FALSE_ALARMS","MISSED_EVENTS","COST_OR_CONTROL_FAILURE"))
POLICY="EAR.negative-memory.v1"

def retired(attempt):
    """Retire an already measured exact rule under the current rule identity.

    The archive remains authoritative. Missing, thin, or unmeasured evidence
    must remain eligible. A different causal rule has a different identity.
    """
    if not attempt:
        return False
    stats=attempt.get("stats") or {}
    return (stats.get("reason") in NEGATIVE_REASONS
            and type(stats.get("valid")) is int and stats["valid"]>0
            and bool(attempt.get("dataset")))
