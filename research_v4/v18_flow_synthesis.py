"""Finite technical × observed fund-flow experiment, not a financial claim."""
import math

from radar.ledger import digest

VERSION = "EAR.flow-synthesis.v1"
# BIST has no verified local flow series here. Use a labeled global risk proxy,
# not Turkish fund flows. Likewise IBIT is context for crypto, not altcoin flow.
PROXY = {"CRYPTO": "IBIT", "US": "IWM", "BIST": "SGOV"}
ARMS = ("observed", "positive", "negative")
KEYS = {f"flow_v1_{symbol}_{arm}" for symbol in PROXY.values() for arm in ARMS}


def flags(macro, seen):
    """Only attach to new first-seen observations; zero is not an outflow."""
    if macro.get("status") != "DATED_CONTEXT" or not 0 <= seen-macro["seen"] <= 7*86_400_000:
        return {}
    out = {}
    for symbol in sorted(set(PROXY.values())):
        flow = macro.get("provenance", {}).get(symbol, {}).get("flow_net_usd_m")
        if type(flow) not in (int, float) or not math.isfinite(flow):
            continue
        for arm, value in zip(ARMS, (True, flow > 0, flow < 0)):
            out[f"flow_v1_{symbol}_{arm}"] = value
    return out


def plans(market, specs, cohort, *, make_rule, rule_id):
    """Three arms share the same technical setup and observed-flow population."""
    tf = "15m" if market == "CRYPTO" else "1d"
    for direction, close, reaction, operator, threshold in (
        ("UP", "upper_close", "compression_release_up", "above", .02),
        ("DOWN", "lower_close", "compression_release_down", "below", -.02),
    ):
        setups = {"quiet_volume_z": [("quiet", True), ("volume_z2", True), (close, True)],
                  "compression_release": [(reaction, True)]}
        for key, spec in sorted(specs.items()):
            if (spec.get("family"), spec.get("frame"), spec.get("window"),
                spec.get("operator"), spec.get("threshold")) == (
                    "rolling_vwap_distance", tf, 20, operator, threshold):
                setups["compression_vwap20"] = [(reaction, True), (key, True)]
                break
        for setup, terms in setups.items():
            for arm in ARMS:
                proxy = PROXY[market]
                rule = make_rule(market, direction, terms + [(f"flow_v1_{proxy}_{arm}", True)])
                yield {"rule_id": rule_id(rule), "rule": rule, "cohort": cohort,
                       "dataset": digest([VERSION, proxy, setup, arm, rule]),
                       "stats": {}, "setup": setup, "arm": arm, "proxy": proxy}
